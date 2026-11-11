"""Bounded public article transport with recorded ordinary redirects.

This is a new route contract. Historical refused/redirected captures are immutable.
Only observed URLs under fixed news hosts are followed; no login or retry logic.
"""
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener, ProxyHandler

from backend.adapters.xueqiu_source import NoRedirect
from backend.collection.ai_labor_probe import MAX_BYTES, REFUSALS, digest, now, parse_body, write_json

ARTICLE_HOSTS=('finance.eastmoney.com','stock.eastmoney.com','biz.eastmoney.com',
               'hk.eastmoney.com','bank.eastmoney.com','insurance.eastmoney.com')
REDIRECTS={301,302,303,307,308}

def approved_url(value, *, allow_search=False):
    if not isinstance(value,str) or re.search(r'[\x00-\x20\x7f]',value):return None
    try:
        p=urlsplit(value)
        if p.scheme not in {'http','https'} or p.username is not None or p.password is not None or p.fragment or p.port not in (None,443):return None
        article=p.hostname in ARTICLE_HOSTS and re.fullmatch(r'/a/\d{15,24}\.html',p.path) and not p.query
        search=allow_search and p.scheme=='https' and p.hostname=='search-api-web.eastmoney.com' and p.path=='/search/jsonp'
        if not (article or search):return None
        return 'https://'+p.hostname+p.path+('?' +p.query if search and p.query else '')
    except ValueError:return None

def article_code(url):return urlsplit(url).path.rsplit('/',1)[-1].removesuffix('.html')

class NewsClientV03:
    def __init__(self,root,directory,*,max_requests,transport=None,clock=None):
        self.root=Path(root);self.directory=Path(directory);self.maximum=max_requests
        self.transport=transport;self.clock=clock or now;self.requests=[];self.stopped=None
        self.hold=self.root/'.private-social/ai-labor-probe/refusal_hold.json'
        self.directory.mkdir(parents=True,exist_ok=True)
        self.opener=build_opener(ProxyHandler({}),NoRedirect())

    def _persist(self):write_json(self.directory/'requests.json',self.requests)

    def get(self,url,operation,*,allow_search=False):
        normalized=approved_url(url,allow_search=allow_search)
        if not normalized or normalized!=url:raise ValueError('Request must be an approved normalized observed URL')
        if self.stopped or self.hold.exists():
            return None,{'status':'not_attempted_shared_refusal_hold','attempted':False,'captured_at':None,'decided_at':self.clock()}
        if len(self.requests)>=self.maximum:
            return None,{'status':'not_attempted_budget_exhausted','attempted':False,'captured_at':None,'decided_at':self.clock()}
        rec={'sequence':len(self.requests)+1,'url':url,'operation':operation,'attempted':True,
             'requested_at':self.clock(),'captured_at':None,'http_status':None,'status':'request_in_progress',
             'location_observed':None,'content_type_reported':None,'last_modified_reported':None}
        self.requests.append(rec);self._persist();raw=b'';caught=None
        try:
            if self.transport is not None:
                value=self.transport(url,operation=operation)
                if isinstance(value,bytes):status,raw,headers=200,value,{}
                elif len(value)==2:status,raw=value;headers={}
                else:status,raw,headers=value
                if not isinstance(raw,bytes):raise TypeError('Response must be bytes')
                headers={str(k).lower():v for k,v in headers.items()}
            else:
                try:
                    with self.opener.open(Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'text/html,application/json,*/*'}),timeout=15) as response:
                        status=response.status;raw=response.read(MAX_BYTES+1)
                        headers={str(k).lower():v for k,v in response.headers.items()}
                except HTTPError as exc:
                    status=exc.code;raw=exc.read(MAX_BYTES+1)
                    headers={str(k).lower():v for k,v in exc.headers.items()}
            rec.update(http_status=int(status),location_observed=headers.get('location'),
                       content_type_reported=headers.get('content-type'),last_modified_reported=headers.get('last-modified'))
            rec['status']='response_size_exceeded' if len(raw)>MAX_BYTES else 'ok' if status==200 else REFUSALS.get(status,'redirect_observed' if status in REDIRECTS else 'http_error_no_retry')
        except BaseException as exc:
            rec.update(status='interrupted' if not isinstance(exc,Exception) else 'transport_error_no_retry',error_type=type(exc).__name__)
            if not isinstance(exc,Exception):caught=exc
        finally:
            rec.update(captured_at=self.clock(),response_sha256=digest(raw),bytes=len(raw),
                       response_may_be_truncated=len(raw)>MAX_BYTES,private_response_file=f"raw/{rec['sequence']:03d}.raw")
            path=self.directory/rec['private_response_file'];path.parent.mkdir(parents=True,exist_ok=True)
            with path.open('xb') as handle:handle.write(raw)
            if rec['http_status'] in REFUSALS:
                self.stopped=rec['status']
                write_json(self.hold,{'active':True,'held_at':self.clock(),'host':urlsplit(url).hostname,
                         'status':rec['status'],'http_status':rec['http_status'],'request_url':url,
                         'reason':'Provider refusal; all fixed article/search hosts stopped, no automatic retry or rotation'})
            self._persist()
        if caught:raise caught
        return (raw if rec['status']=='ok' else None),rec

    def fetch_article(self,observed_url,provider_times,*,max_hops=2):
        current=approved_url(observed_url)
        result={'observed_source_url':observed_url,'requested_source_url':current,'final_url':None,
                'source_listing_times':list(provider_times),'request_sequences':[],'redirect_chain':[],
                'body_text':'','body_hash':digest(b''),'body_chars':0,'body_complete':False,'quote_eligible':False,
                'available_at':None,'captured_at':None,'published_at':None,'edited_at':None,
                'edit_time_status':'unknown_not_inferred','body_fetch_status':'not_attempted_route_unsupported',
                'article_identity_review_status':'pending','max_redirect_hops':max_hops}
        if not current:return result
        seen=set()
        for hop in range(max_hops+1):
            if current in seen:result['body_fetch_status']='redirect_loop_preserved';break
            seen.add(current)
            raw,rec=self.get(current,'body:'+article_code(result['requested_source_url'])+':hop'+str(hop))
            result['captured_at']=rec['captured_at']
            if rec.get('sequence'):result['request_sequences'].append(rec['sequence'])
            if rec.get('http_status') in REDIRECTS:
                location=rec.get('location_observed')
                # urljoin strips some controls before approved_url can see them.
                # Validate the literal observed Location first, then resolve it.
                target=approved_url(urljoin(current,location)) if isinstance(location,str) and not re.search(r'[\x00-\x20\x7f]',location) else None
                result['redirect_chain'].append({'from':current,'location_observed':location,'approved_target':target,
                     'request_sequence':rec.get('sequence'),'http_status':rec['http_status'],'observed_at':rec['captured_at']})
                if not target:result['body_fetch_status']='redirect_target_outside_fixed_routes_or_missing';break
                if hop==max_hops:result['body_fetch_status']='redirect_hop_budget_exhausted';break
                current=target;continue
            if raw is None:result['body_fetch_status']=rec['status'];break
            result.update(final_url=current,available_at=rec['captured_at'],body_raw_sha256=rec['response_sha256'])
            changed=article_code(current)!=article_code(result['requested_source_url'])
            result.update(source_article_code=article_code(result['requested_source_url']),
                          destination_article_code=article_code(current),redirected_article_code_changed=changed)
            try:
                parsed=parse_body(raw,[] if changed else provider_times,captured_at=rec['captured_at'])
                result.update(parsed,body_fetch_status='captured_text_completeness_unverified')
                result['publication_scope']='destination_page_publication' if changed else 'source_listing_and_page_minute_comparison'
                result['source_listing_minute_independently_verified']=False if changed else parsed['search_page_minute_matches']
                result['time_alignment_status']='redirect_target_date_separate_from_source_listing_date' if changed else 'source_listing_vs_page_checked'
            except (ValueError,UnicodeDecodeError,TypeError,AttributeError) as exc:
                result.update(body_fetch_status='article_parse_failed_no_retry',body_parse_error_type=type(exc).__name__)
            break
        return result
