"""Bounded original search-response and ContentBody capture; no borrowed SDK cookies."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlencode,urlsplit
from urllib.request import Request,build_opener

from backend.collection.store import CN,now
from backend.adapters.xueqiu_source import NoRedirect


def read_jsonp(text):
    match=re.fullmatch(r'\s*narrativeCallback\(([\s\S]*)\)\s*;?\s*',text)
    data=json.loads(match.group(1) if match else text)
    if isinstance(data,dict) and (data.get('error') or data.get('errors')):raise ValueError('Provider error response')
    rows=(data.get('result') or {}).get('cmsArticleWebOld') if isinstance(data,dict) else None
    if not isinstance(rows,list):raise ValueError('Unknown search schema; not empty evidence')
    return rows


def clean_search(value):
    from bs4 import BeautifulSoup
    return BeautifulSoup(value or '', 'html.parser').get_text().strip()


def source_time(value):
    try:
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}',str(value)):return None
        return datetime.strptime(value,'%Y-%m-%d %H:%M:%S').replace(tzinfo=CN).isoformat()
    except (ValueError,TypeError):return None


def article_url(value,code):
    if not isinstance(value,str):return None
    u=urlsplit(value)
    if u.scheme not in {'http','https'} or u.hostname!='finance.eastmoney.com' or u.username or u.password or u.port not in (None,443) or u.query or u.fragment:
        return None
    if u.path!='/a/'+code+'.html':return None
    return 'https://finance.eastmoney.com'+u.path


def parse_article(raw,search_time):
    from bs4 import BeautifulSoup
    encoding='gb18030' if re.search(br'charset=["\s]*(gb2312|gbk)',raw[:5000],re.I) else 'utf8'
    soup=BeautifulSoup(raw.decode(encoding),'html.parser');node=soup.select_one('#ContentBody')
    if node is None:raise ValueError('No article ContentBody')
    for unwanted in node.select('script,style'):unwanted.decompose()
    body='\n'.join(s.strip() for s in node.get_text('\n').splitlines() if s.strip())
    if not 1<=len(body)<=100000:raise ValueError('Missing/oversized article text')
    time_node=soup.select_one('.time')
    display=time_node.get_text(' ',strip=True) if time_node else None
    page_time=None
    for fmt in ('%Y年%m月%d日 %H:%M','%Y-%m-%d %H:%M'):
        try:
            if display:page_time=datetime.strptime(display,fmt).replace(tzinfo=CN)
        except ValueError:pass
    match=None
    if search_time and page_time:
        dt=datetime.fromisoformat(search_time)
        match=dt.replace(second=0,microsecond=0)==page_time
    return {'body':body,'body_hash':sha256(body.encode()).hexdigest(),'published_at':None if match is False else search_time,
        'page_publication_display':display,'page_search_minute_matches':match,
        'publication_basis':'search_provider_full_second_AsiaShanghai_assumption_plus_page_minute_check',
        'body_complete':False,'quote_eligible':False,'body_scope':'captured_ContentBody_text_images_links_edit_history_not_certified',
        'parser_version':'em_ContentBody_bs4_text_v0.1'}


class PublicNewsClient:
    def __init__(self,private_dir,max_requests):
        self.private=Path(private_dir);self.private.mkdir(parents=True,exist_ok=True)
        self.maximum=max_requests;self.requests=[];self.stopped=None;self.opener=build_opener(NoRedirect())

    def fetch(self,url,operation):
        u=urlsplit(url)
        valid=(u.hostname=='search-api-web.eastmoney.com' and u.path=='/search/jsonp') or (u.hostname=='finance.eastmoney.com' and re.fullmatch(r'/a/\d{15,24}\.html',u.path))
        if u.scheme!='https' or not valid or u.username or u.password or u.port not in (None,443):raise ValueError('Unapproved public news destination')
        if self.stopped or len(self.requests)>=self.maximum:return None,{'status':self.stopped or 'request_budget_exhausted','captured_at':now()}
        r={'sequence':len(self.requests)+1,'operation':operation,'requested_at':now(),'status':'transport_error_no_retry','http_status':None}
        raw=b''
        try:
            try:
                with self.opener.open(Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'application/javascript,application/json,text/html,*/*'}),timeout=12) as response:
                    r['http_status']=response.status;raw=response.read(4_000_001)
            except HTTPError as e:
                r['http_status']=e.code;raw=e.read(4_000_001)
            if len(raw)>4_000_000:r['status']='response_size_exceeded';raw=raw[:4_000_000]
            elif r['http_status']==200:r['status']='ok'
            else:r['status']={401:'auth_required',403:'access_denied',429:'rate_limited'}.get(r['http_status'],'redirect_not_followed' if 300<=r['http_status']<400 else 'http_error_no_retry')
        except Exception as e:r['error_type']=type(e).__name__
        r.update(captured_at=now(),bytes=len(raw),response_sha256=sha256(raw).hexdigest(),private_response_file=f'{r["sequence"]:03d}.raw')
        (self.private/r['private_response_file']).write_bytes(raw);self.requests.append(r)
        if r['status']!='ok':self.stopped=r['status']
        return (raw if r['status']=='ok' else None),r

    def search(self,keyword,page,size):
        param={'uid':'','keyword':keyword,'type':['cmsArticleWebOld'],'client':'web','clientType':'web','clientVersion':'curr',
            'param':{'cmsArticleWebOld':{'searchScope':'default','sort':'time','pageIndex':page,'pageSize':size,'preTag':'','postTag':''}}}
        return self.fetch('https://search-api-web.eastmoney.com/search/jsonp?'+urlencode({'cb':'narrativeCallback','param':json.dumps(param,ensure_ascii=False)}),'search_page_'+str(page))
