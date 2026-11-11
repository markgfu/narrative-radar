"""Explicit retrospective date-stratified rank sample, never formal daily data.

Binary location assumes the supplier's advertised descending time order between
unobserved pages. Every observed page and the final adjacent-page re-observation
are retained. An inaccessible empty far page is not historical exhaustion.
"""
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener, ProxyHandler

from backend.adapters.xueqiu_source import NoRedirect
from backend.collection.ai_labor_daily import _run_id
from backend.collection.ai_labor_probe import (CN, MAX_BYTES, REFUSALS, _search_url, digest, now,
                                              parse_body, serialized, time_chronology, write_json)
from backend.collection.news import clean_search, read_jsonp, source_time
from backend.collection.news_transport_v03 import ARTICLE_HOSTS, REDIRECTS, article_code

HASH='c9a5ce673d65aaddde10f4a8353f1bdac87f1e130e3c0818f1302c73ef6bb3cd'
VERSION='ai-labor-retrospective-stratified-rank-v1'
CONTRACT='config/ai_labor_history_v01.json'
BASE='.private-social/ai-labor-history'
HOSTS=(*ARTICLE_HOSTS,'auto.eastmoney.com')


def load_contract(root,path=None):
    value=json.loads((Path(path) if path else Path(root)/CONTRACT).read_text(encoding='utf8'))
    core=dict(value)
    if core.pop('contract_sha256_excluding_this_field',None)!=HASH or digest(serialized(core))!=HASH:
        raise ValueError('History contract mismatch; no acquisition permitted')
    return value


def article_url(value):
    if not isinstance(value,str) or re.search(r'[\x00-\x20\x7f]',value):return None
    try:
        p=urlsplit(value)
        if (p.scheme not in {'http','https'} or p.hostname not in HOSTS or p.username is not None or
                p.password is not None or p.port not in (None,443) or p.query or p.fragment or
                not re.fullmatch(r'/a/\d{15,24}\.html',p.path)):return None
        return 'https://'+p.hostname+p.path
    except ValueError:return None


def _envelope(raw):
    text=raw.decode('utf8');rows=read_jsonp(text)
    match=re.fullmatch(r'\s*narrativeCallback\(([\s\S]*)\)\s*;?\s*',text)
    value=json.loads(match.group(1) if match else text)
    if not isinstance(value,dict) or value.get('code',0)!=0 or value.get('bizCode') not in (None,'',0):
        raise ValueError('Provider error envelope is not empty evidence')
    return rows,{k:v for k,v in value.items() if k!='result'}


class HistoryClient:
    def __init__(self,root,directory,contract,*,transport=None,clock=None):
        self.root=Path(root);self.directory=Path(directory);self.contract=contract
        self.transport=transport;self.clock=clock or now;self.requests=[]
        self.hold=self.root/'.private-social/ai-labor-probe/refusal_hold.json'
        self.opener=build_opener(ProxyHandler({}),NoRedirect())
        write_json(self.directory/'requests.json',[])

    def get(self,url,operation):
        search=re.fullmatch(r'search:(history-[1-4]):([1-9]\d*):(discovery|boundary_recheck)',operation)
        body=re.fullmatch(r'body:(\d{15,24}):hop([0-2])',operation)
        if search:
            q=next(q for q in self.contract['queries'] if q['query_id']==search[1]);page=int(search[2])
            if page>512 or url!=_search_url(q['keyword'],page):raise ValueError('Unfrozen history search route')
            used=sum(r['operation'].startswith('search:'+q['query_id']+':') for r in self.requests)
            exhausted=used>=64
        elif body:
            if article_url(url)!=url or article_code(url)!=body[1]:raise ValueError('Body URL/code mismatch')
            exhausted=sum(r['operation'].startswith('body:') for r in self.requests)>=420
        else:raise ValueError('Unfrozen history operation')
        if self.hold.exists() or exhausted or len(self.requests)>=676:
            return None,{'attempted':False,'captured_at':None,'status':'not_attempted_shared_refusal_hold' if self.hold.exists() else 'not_attempted_budget_exhausted'}
        rec={'sequence':len(self.requests)+1,'url':url,'operation':operation,'attempted':True,
             'requested_at':self.clock(),'captured_at':None,'http_status':None,'status':'request_in_progress',
             'location_observed':None,'content_type_reported':None,'last_modified_reported':None}
        self.requests.append(rec);write_json(self.directory/'requests.json',self.requests);raw=b'';caught=None
        try:
            if self.transport is not None:
                value=self.transport(url,operation=operation)
                if isinstance(value,bytes):status,raw,headers=200,value,{}
                elif len(value)==2:status,raw=value;headers={}
                else:status,raw,headers=value
                if not isinstance(raw,bytes):raise TypeError('Response must be bytes')
            else:
                try:
                    with self.opener.open(Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'text/html,application/javascript,application/json,*/*'}),timeout=15) as response:
                        status,raw,headers=response.status,response.read(MAX_BYTES+1),dict(response.headers)
                except HTTPError as exc:status,raw,headers=exc.code,exc.read(MAX_BYTES+1),dict(exc.headers)
            headers={str(k).lower():v for k,v in headers.items()}
            rec.update(http_status=int(status),location_observed=headers.get('location'),
                       content_type_reported=headers.get('content-type'),last_modified_reported=headers.get('last-modified'))
            rec['status']='response_size_exceeded' if len(raw)>MAX_BYTES else 'ok' if status==200 else REFUSALS.get(status,'redirect_observed' if status in REDIRECTS else 'http_error_no_retry')
        except BaseException as exc:
            rec.update(status='transport_error_no_retry' if isinstance(exc,Exception) else 'interrupted',error_type=type(exc).__name__)
            if not isinstance(exc,Exception):caught=exc
        finally:
            rec.update(captured_at=self.clock(),bytes=len(raw),response_sha256=digest(raw),
                       response_may_be_truncated=len(raw)>MAX_BYTES,private_response_file=f"raw/{rec['sequence']:03d}.raw")
            path=self.directory/rec['private_response_file'];path.parent.mkdir(parents=True,exist_ok=True)
            with path.open('xb') as handle:handle.write(raw)
            if rec['http_status'] in REFUSALS:
                self.hold.parent.mkdir(parents=True,exist_ok=True)
                try:
                    with self.hold.open('xb') as handle:handle.write(serialized({'active':True,'held_at':self.clock(),'host':urlsplit(url).hostname,
                        'status':rec['status'],'http_status':rec['http_status'],'request_url':url,'reason':'Shared provider refusal, no retry/proxy/rotation'}))
                except FileExistsError:pass
            write_json(self.directory/'requests.json',self.requests)
        if caught:raise caught
        return (raw if rec['status']=='ok' else None),rec

    def body(self,url,times):
        current=article_url(url);code=article_code(current)
        result={'requested_source_url':current,'final_url':None,'body_text':'','body_hash':digest(b''),'body_chars':0,
                'body_complete':False,'quote_eligible':False,'published_at':None,'publication_precision':'unknown',
                'captured_at':None,'available_at':None,'edited_at':None,'edit_time_status':'unknown_not_inferred',
                'request_sequences':[],'redirect_chain':[],'body_fetch_status':'not_attempted','redirected_article_code_changed':False}
        seen=set()
        for hop in range(3):
            if current in seen:result['body_fetch_status']='redirect_loop_preserved';break
            seen.add(current);raw,rec=self.get(current,f'body:{code}:hop{hop}')
            result['captured_at']=rec['captured_at']
            if rec.get('sequence'):result['request_sequences'].append(rec['sequence'])
            if rec.get('http_status') in REDIRECTS:
                loc=rec.get('location_observed');target=article_url(urljoin(current,loc)) if isinstance(loc,str) and not re.search(r'[\x00-\x20\x7f]',loc) else None
                if target and article_code(target)!=code:target=None
                result['redirect_chain'].append({'from':current,'location_observed':loc,'approved_target':target,'request_sequence':rec['sequence'],'http_status':rec['http_status']})
                if not target:result['body_fetch_status']='redirect_outside_frozen_same_code_route';break
                if hop==2:result['body_fetch_status']='redirect_hop_budget_exhausted';break
                current=target;continue
            if raw is None:result['body_fetch_status']=rec['status'];break
            result.update(final_url=current,available_at=rec['captured_at'],body_raw_sha256=rec['response_sha256'])
            try:result.update(parse_body(raw,times,captured_at=rec['captured_at']),body_fetch_status='captured_text_completeness_unverified')
            except (ValueError,UnicodeDecodeError,TypeError,AttributeError) as exc:
                result.update(body_fetch_status='article_parse_failed_no_retry',body_parse_error_type=type(exc).__name__)
            break
        return result


def _page(raw,rec,q,page,phase):
    value={'query_id':q['query_id'],'keyword':q['keyword'],'page':page,'phase':phase,'request_sequence':rec.get('sequence'),
           'captured_at':rec.get('captured_at'),'status':rec['status'],'valid':False,'rows':[],'metadata':None}
    if raw is None:return value
    try:
        items,metadata=_envelope(raw);value['metadata']=metadata
        for rank,item in enumerate(items,1):
            row=item if isinstance(item,dict) else {};code=row.get('code');known=isinstance(code,str) and bool(re.fullmatch(r'\d{15,24}',code))
            link=article_url(row.get('url'));stamp=source_time(row.get('date'))
            value['rows'].append({'row_id':f"{q['query_id']}:p{page}:s{rec['sequence']}:r{rank}",
                'query_id':q['query_id'],'keyword':q['keyword'],'page':page,'rank_in_page':rank,'provider_rank':(page-1)*10+rank,
                'request_sequence':rec['sequence'],'phase':phase,'raw_row':item,'raw_row_sha256':digest(serialized(item)),
                'raw_response_sha256':rec['response_sha256'],'canonical_id':'em:'+code if known else None,
                'title':clean_search(row.get('title') if isinstance(row.get('title'),str) else ''),
                'publisher_reported':clean_search(row.get('mediaName') if isinstance(row.get('mediaName'),str) else ''),
                'observed_url':row.get('url'),'approved_url':link,'listing_url_code_conflict':bool(known and link and article_code(link)!=code),
                'provider_publication_raw':row.get('date'),'provider_publication_at':stamp,'captured_at':rec['captured_at'],
                'provider_publication_chronology':time_chronology(stamp,rec['captured_at'])})
        stamps=[r['provider_publication_at'] for r in value['rows']]
        if len(items)>10:raise ValueError('Oversized search page retained')
        if any(t is None for t in stamps):raise ValueError('Unknown page time cannot locate historical boundary')
        if any(a<b for a,b in zip(stamps,stamps[1:])):raise ValueError('Page time order violated')
        if any(r['provider_publication_chronology']['future_minute_conflict'] is True for r in value['rows']):raise ValueError('Future reported publication')
        ids=[r['canonical_id'] for r in value['rows'] if r['canonical_id']]
        if len(ids)!=len(set(ids)):raise ValueError('Duplicate supplier ID within page')
        value.update(valid=True,status='captured' if items else 'empty_inaccessible_not_exhaustion')
    except (ValueError,TypeError,UnicodeDecodeError,AttributeError) as exc:
        value.update(status='invalid_page_preserved',error_type=type(exc).__name__)
    return value


def _ordered(pages):
    previous=None;seen=set();empty_seen=False
    for p in sorted(pages,key=lambda x:x['page']):
        if not p['valid']:return False
        rows=p['rows']
        if not rows:empty_seen=True;continue # Inaccessible bound, never proof of exhaustion.
        if empty_seen:return False
        if previous and previous['rows'][-1]['provider_publication_at']<rows[0]['provider_publication_at']:return False
        ids={r['canonical_id'] for r in rows if r['canonical_id']}
        if seen & ids:return False
        seen|=ids;previous=p
    return True


def _choose(day,pages,boundary):
    """Pure rank rule on one located page plus its observed adjacent pages."""
    lower=day+'T00:00:00+08:00';upper=(date.fromisoformat(day)+timedelta(days=1)).isoformat()+'T00:00:00+08:00'
    current=pages.get(boundary);previous=pages.get(boundary-1) if boundary>1 else None
    used=[boundary-1,boundary] if boundary>1 else [boundary]
    fail=lambda why:{'verified_search_sample':False,'reason':why,'selected_row_ids':[],'selected_ids':[],'boundary_pages':used}
    if not current or not current['valid'] or not current['rows']:return fail('boundary_missing_or_inaccessible_not_zero')
    if current['rows'][-1]['provider_publication_at']>=upper:return fail('page_cap_does_not_reach_upper_date_boundary')
    if boundary>1 and (not previous or not previous['valid'] or not previous['rows'] or previous['rows'][-1]['provider_publication_at']<upper):
        return fail('preceding_date_boundary_not_verified')
    if not _ordered([p for p in [previous,current] if p]):return fail('adjacent_order_or_duplicate_failure')
    rows=list(current['rows']);eligible=[r for r in rows if lower<=r['provider_publication_at']<upper]
    if len(eligible)<5 and not any(r['provider_publication_at']<lower for r in rows):
        if boundary>=512:return fail('page_cap_before_quota_or_lower_date_boundary')
        following=pages.get(boundary+1);used.append(boundary+1)
        if not following or not following['valid'] or not following['rows']:return fail('quota_or_lower_boundary_unverified_empty_not_exhaustion')
        if not _ordered([current,following]):return fail('adjacent_order_or_duplicate_failure')
        rows+=following['rows'];eligible=[r for r in rows if lower<=r['provider_publication_at']<upper]
    if len(eligible)<5 and not any(r['provider_publication_at']<lower for r in rows):return fail('quota_or_nonempty_lower_date_boundary_not_verified')
    selected=eligible[:5]
    if any(not r['canonical_id'] or r['listing_url_code_conflict'] for r in selected):return fail('bad_ID_in_predeclared_rank_no_replacement')
    return {'verified_search_sample':True,'reason':'fixed_latest_returned_rank_quota' if len(selected)==5 else 'verified_nonempty_older_date_shortage',
            'selected_row_ids':[r['row_id'] for r in selected],'selected_ids':[r['canonical_id'] for r in selected],'boundary_pages':used}


class History:
    def __init__(self,root,contract,*,transport=None,clock=None):
        self.root=Path(root);self.contract=contract;self.transport=transport;self.clock=clock or now

    def collect(self,run_id):
        _run_id(run_id);claim=self.root/BASE/'claims'/f'{HASH}.json'
        if claim.exists():
            old=json.loads(claim.read_text(encoding='utf8'));return {**read_saved(self.root,old['run_id']),'same_contract_receipt_reused':True,'new_network_requests':0}
        self.directory=self.root/BASE/'runs'/run_id;self.directory.mkdir(parents=True,exist_ok=False)
        claim.parent.mkdir(parents=True,exist_ok=True)
        with claim.open('xb') as handle:handle.write(serialized({'run_id':run_id,'contract_sha256':HASH,'claimed_at':self.clock()}))
        write_json(self.directory/'frozen_contract.json',self.contract)
        self.result={'schema_version':VERSION,'run_id':run_id,'contract_sha256':HASH,'started_at':self.clock(),'completed_at':None,
                     'status':'running','retrospective':True,'eligible_daily_point':False,'documents':[],'cells':[],
                     'search_pages':[],'search_rows':[],'requests':[],'private_run_dir':str(self.directory),
                     'model_calls':0,'production_writes':0,'same_contract_receipt_reused':False,'sampling_assumptions':self.contract['sampling_assumptions'],
                     'publication_start':self.contract['publication_start'],'publication_end':self.contract['publication_end'],
                     'queries':self.contract['queries'],'days':list(reversed(self.contract['days_descending'])),
                     'cohort_documents_constructed':False}
        for name,path in SOURCE_FILES.items():
            raw=path.read_bytes();target=self.directory/'source'/name;target.parent.mkdir(parents=True,exist_ok=True)
            with target.open('xb') as handle:handle.write(raw)
            self.result.setdefault('capture_source_sha256',{})[name]=digest(raw)
        self.client=HistoryClient(self.root,self.directory,self.contract,transport=self.transport,clock=self.clock)
        self.cache={};self._persist()
        try:
            for q in self.contract['queries']:self._query(q)
            self._documents();self._persist()
            for doc in self.result['documents']:
                if doc['body_fetch_status']!='queued':continue
                doc.update(self.client.body(doc['url'],doc['provider_publication_times']))
                if doc['provider_publication_time_conflict']:
                    doc.update(published_at=None,publication_precision='unknown',publication_time_conflict=True)
                self._persist()
            self.result['status']='blocked_persistent_refusal_hold' if self.client.hold.exists() else 'completed_history_sample_review_pending'
        except BaseException as exc:
            self.result.update(status='interrupted_partial_preserved' if not isinstance(exc,Exception) else 'unexpected_error_partial_preserved',error_type=type(exc).__name__)
            self.result['completed_at']=self.clock();self._persist()
            if not isinstance(exc,Exception):raise
        self.result['completed_at']=self.clock();self._persist()
        return read_saved(self.root,run_id)

    def _persist(self):
        for cell in self.result['cells']:
            cell.update(complete=cell['verified_search_sample'],status='complete' if cell['verified_search_sample'] else 'gap',
                        reasons=[] if cell['verified_search_sample'] else [cell['reason']],
                        boundary_pages=cell['discovery']['boundary_pages'])
        self.result['requests']=self.client.requests
        write_json(self.directory/'result.json',self.result)
        write_json(self.directory/'receipt.json',{'run_id':self.result['run_id'],'contract_sha256':HASH,
            'result_sha256':digest(serialized(self.result)),'saved_at':self.clock()})

    def _fetch(self,q,page,phase='discovery'):
        key=(q['query_id'],page)
        if phase=='discovery' and key in self.cache:return self.cache[key]
        raw,rec=self.client.get(_search_url(q['keyword'],page),f"search:{q['query_id']}:{page}:{phase}")
        value=_page(raw,rec,q,page,phase);self.result['search_pages'].append(value)
        self.result['search_rows'].extend(deepcopy(value['rows']));self._persist()
        if phase=='discovery':self.cache[key]=value
        return value

    def _query(self,q):
        discoveries=[]
        self._fetch(q,1);self._fetch(q,512)
        for day in self.contract['days_descending']:
            upper=(date.fromisoformat(day)+timedelta(days=1)).isoformat()+'T00:00:00+08:00'
            lo,hi=1,512;failure=None
            while lo<hi:
                mid=(lo+hi)//2;p=self._fetch(q,mid)
                if not p['valid']:failure=p['status'];break
                if not p['rows'] or p['rows'][-1]['provider_publication_at']<upper:hi=mid
                else:lo=mid+1
            if failure:
                choice={'verified_search_sample':False,'reason':failure,'selected_row_ids':[],'selected_ids':[],'boundary_pages':[]}
            else:
                self._fetch(q,lo)
                if lo>1:self._fetch(q,lo-1)
                pages={page:v for (qid,page),v in self.cache.items() if qid==q['query_id']}
                choice=_choose(day,pages,lo)
                if lo+1 in choice['boundary_pages'] and lo<512 and lo+1 not in pages:
                    self._fetch(q,lo+1);pages={page:v for (qid,page),v in self.cache.items() if qid==q['query_id']};choice=_choose(day,pages,lo)
                if not _ordered(list(pages.values())):choice.update(verified_search_sample=False,reason='observed_global_order_or_ID_repeat_failure',selected_row_ids=[],selected_ids=[])
            cell={'query_id':q['query_id'],'keyword':q['keyword'],'target_date':day,'boundary_page':lo,
                  'discovery':choice,'recheck':None,'verified_search_sample':False,'selected_row_ids':[],'selected_ids':[],'reason':'awaiting_final_boundary_recheck'}
            self.result['cells'].append(cell);discoveries.append(cell);self._persist()
        # One explicit final re-observation of each required adjacent page;
        # cached across this query's cells. Never relocate after a changed rank.
        rechecks={}
        needed=sorted({p for c in discoveries if c['discovery']['verified_search_sample'] for p in c['discovery']['boundary_pages']})
        for page in needed:rechecks[page]=self._fetch(q,page,'boundary_recheck')
        observed_ok=_ordered([v for (qid,p),v in self.cache.items() if qid==q['query_id']]) and _ordered(list(rechecks.values()))
        for cell in discoveries:
            original=cell['discovery']
            if not original['verified_search_sample']:
                cell['reason']=original['reason'];continue
            final=_choose(cell['target_date'],rechecks,cell['boundary_page']);cell['recheck']=final
            stable=observed_ok and final['verified_search_sample'] and final['selected_ids']==original['selected_ids']
            cell.update(verified_search_sample=stable,reason='verified_rank_sample_with_explicit_nonatomic_assumption' if stable else 'final_boundary_or_top5_ID_changed_gap_no_retry',
                        selected_row_ids=final['selected_row_ids'] if stable else [],selected_ids=final['selected_ids'] if stable else [])
        self._persist()

    def _documents(self):
        rows={r['row_id']:r for r in self.result['search_rows']};grouped={}
        selected={rid for c in self.result['cells'] for rid in c['selected_row_ids']}
        for row in self.result['search_rows']:
            row['sample_role']='cohort_selected' if row['row_id'] in selected else 'not_selected_by_predeclared_rank_rule'
        for cell in self.result['cells']:
            for rank,rid in enumerate(cell['selected_row_ids'],1):
                row=rows[rid];entry=grouped.setdefault(row['canonical_id'],{'rows':[],'memberships':[]})
                entry['rows'].append(row);entry['memberships'].append({'query_id':cell['query_id'],'keyword':cell['keyword'],
                    'target_date':cell['target_date'],'rank_in_day':rank,'row_id':rid})
        if len(grouped)>140:raise ValueError('Frozen unique body budget exceeded')
        for identifier,entry in grouped.items():
            rows=entry['rows'];urls=list(dict.fromkeys(r['approved_url'] for r in rows if r['approved_url']));times=[r['provider_publication_at'] for r in rows]
            identity_ok=len(urls)==1 and article_code(urls[0])==identifier.removeprefix('em:')
            self.result['documents'].append({'id':identifier,'title':rows[0]['title'],'row_ids':[r['row_id'] for r in rows],
                'cohort_memberships':entry['memberships'],'sample_days':sorted({m['target_date'] for m in entry['memberships']}),
                'publisher_labels_reported':sorted({r['publisher_reported'] for r in rows}),'publisher_verified':False,
                'observed_urls':[r['observed_url'] for r in rows],'url':urls[0] if identity_ok else None,
                'identity_status':'stable_supplier_listing_id' if identity_ok else 'unresolved_listing_identity_or_route',
                'provider_publication_times':times,'provider_publication_time_conflict':len({t[:16] for t in times})>1,
                'first_candidate_available_at':min(r['captured_at'] for r in rows),'body_text':'','body_hash':digest(b''),'body_chars':0,
                'body_complete':False,'published_at':None,'publication_precision':'unknown','captured_at':None,'available_at':None,
                'edited_at':None,'edit_time_status':'unknown_not_inferred','body_fetch_status':'queued' if identity_ok else 'not_attempted_route_or_identity_unresolved',
                'metric_eligible':False,'eligible_daily_point':False})
        self.result['cohort_documents_constructed']=True


SOURCE_FILES={name:Path(__file__).with_name(name) for name in ('ai_labor_history.py','ai_labor_probe.py','news.py','news_transport_v03.py')}
SOURCE_FILES['xueqiu_source.py']=Path(__file__).parents[1]/'adapters/xueqiu_source.py'


def collect(root,*,run_id='ai-labor-history-20261015-01',transport=None,clock=None):
    return History(root,load_contract(root),transport=transport,clock=clock).collect(run_id)


def read_saved(root,run_id):
    root=Path(root);_run_id(run_id);directory=root/BASE/'runs'/run_id
    raw=(directory/'result.json').read_bytes();receipt=json.loads((directory/'receipt.json').read_text(encoding='utf8'))
    if digest(raw)!=receipt.get('result_sha256'):raise ValueError('History result fingerprint mismatch')
    result=json.loads(raw);contract=load_contract(root,directory/'frozen_contract.json')
    if (result.get('run_id')!=run_id or result.get('contract_sha256')!=HASH or result.get('eligible_daily_point') is not False or
            result.get('retrospective') is not True or receipt.get('run_id')!=run_id or receipt.get('contract_sha256')!=HASH or
            result.get('publication_start')!=contract['publication_start'] or result.get('publication_end')!=contract['publication_end']):
        raise ValueError('History identity mismatch')
    if json.loads((directory/'requests.json').read_text(encoding='utf8'))!=result['requests']:raise ValueError('History request ledger mismatch')
    if len(result['requests'])>676 or set(result['capture_source_sha256'])!=set(SOURCE_FILES):raise ValueError('History budget/source manifest mismatch')
    for name,expected in result['capture_source_sha256'].items():
        if digest((directory/'source'/name).read_bytes())!=expected:raise ValueError('History source snapshot mismatch')
    counts=Counter();requests={}
    for index,rec in enumerate(result['requests'],1):
        if rec['sequence']!=index or rec.get('private_response_file')!=f'raw/{index:03d}.raw' or digest((directory/rec['private_response_file']).read_bytes())!=rec['response_sha256']:
            raise ValueError('History raw/request fingerprint mismatch')
        if rec['operation'].startswith('search:'):
            m=re.fullmatch(r'search:(history-[1-4]):([1-9]\d*):(discovery|boundary_recheck)',rec['operation'])
            q=next((q for q in contract['queries'] if m and q['query_id']==m[1]),None)
            if not q or int(m[2])>512 or rec['url']!=_search_url(q['keyword'],int(m[2])):raise ValueError('Unfrozen saved search route')
            counts[q['query_id']]+=1
        else:
            m=re.fullmatch(r'body:(\d{15,24}):hop([0-2])',rec['operation'])
            if not m or article_url(rec['url'])!=rec['url'] or article_code(rec['url'])!=m[1]:raise ValueError('Unfrozen body route')
            counts['body']+=1
        requests[index]=rec
    if any(counts[q['query_id']]>64 for q in contract['queries']) or counts['body']>420:raise ValueError('History per-kind budget violated')
    actual_rows=[]
    for page in result['search_pages']:
        seq=page['request_sequence']
        if seq is None:
            if page['rows'] or page['valid']:raise ValueError('Unacquired search cannot have rows')
            continue
        rec=requests[seq];q=next(q for q in contract['queries'] if q['query_id']==page['query_id'])
        if rec['operation']!=f"search:{q['query_id']}:{page['page']}:{page['phase']}":raise ValueError('History page request binding mismatch')
        parsed=_page((directory/rec['private_response_file']).read_bytes() if rec['status']=='ok' else None,rec,q,page['page'],page['phase'])
        if parsed!=page:raise ValueError('History page metadata differs from original raw')
        actual_rows.extend(parsed['rows'])
    saved_rows=[{k:v for k,v in r.items() if k!='sample_role'} for r in result['search_rows']]
    if actual_rows!=saved_rows:raise ValueError('History candidate rows differ from saved raw')
    by_row={r['row_id']:r for r in result['search_rows']};selected=[]
    identities=set();expected_cells={(q['query_id'],d) for q in contract['queries'] for d in contract['days_descending']}
    for cell in result['cells']:
        key=(cell['query_id'],cell['target_date'])
        if key not in expected_cells or key in identities:raise ValueError('History query/day cell outside frozen panel or duplicated')
        identities.add(key)
        if (cell.get('complete') is not cell['verified_search_sample'] or cell.get('status')!=('complete' if cell['verified_search_sample'] else 'gap') or
                cell.get('reasons')!=([] if cell['verified_search_sample'] else [cell['reason']])):raise ValueError('History cell public completion alias differs')
        if cell['verified_search_sample']:
            pages={p['page']:p for p in result['search_pages'] if p['query_id']==cell['query_id'] and p['phase']=='boundary_recheck'}
            discovery={p['page']:p for p in result['search_pages'] if p['query_id']==cell['query_id'] and p['phase']=='discovery'}
            calculated=_choose(cell['target_date'],pages,cell['boundary_page'])
            initial=_choose(cell['target_date'],discovery,cell['boundary_page'])
            if (not _ordered(list(discovery.values())) or not _ordered(list(pages.values())) or
                    initial!=cell['discovery'] or calculated!=cell['recheck'] or not calculated['verified_search_sample'] or
                    calculated['selected_ids']!=cell['selected_ids'] or calculated['selected_row_ids']!=cell['selected_row_ids'] or
                    cell['discovery']['selected_ids']!=cell['selected_ids']):
                raise ValueError('History sample differs from frozen rank/recheck rule')
        elif cell['selected_ids'] or cell['selected_row_ids']:raise ValueError('Incomplete cell cannot contribute selected rows')
        selected.extend(cell['selected_row_ids'])
    if result['status']=='completed_history_sample_review_pending' and identities!=expected_cells:raise ValueError('Completed history missing query/day cells')
    if not result.get('cohort_documents_constructed'):
        if result['status'] not in {'interrupted_partial_preserved','unexpected_error_partial_preserved'} or result['documents']:
            raise ValueError('History document construction incomplete')
        return result # Partial raw/search receipts retained, never a complete cohort.
    selected_ids={by_row[rid]['canonical_id'] for rid in selected};doc_ids=[d['id'] for d in result['documents']]
    if set(doc_ids)!=selected_ids or len(doc_ids)!=len(selected_ids) or len(doc_ids)>140:
        raise ValueError('History selected supplier ID document count mismatch')
    for row in result['search_rows']:
        if row.get('sample_role')!=('cohort_selected' if row['row_id'] in selected else 'not_selected_by_predeclared_rank_rule'):
            raise ValueError('History probe/sample role changed')
    reconstructed=object.__new__(History);reconstructed.result={'cells':deepcopy(result['cells']),
        'search_rows':deepcopy(result['search_rows']),'documents':[]};reconstructed._documents()
    expected_docs={d['id']:d for d in reconstructed.result['documents']}
    metadata_keys={'id','title','row_ids','cohort_memberships','sample_days','publisher_labels_reported','publisher_verified',
                   'observed_urls','url','identity_status','provider_publication_times','provider_publication_time_conflict','first_candidate_available_at'}
    for doc in result['documents']:
        if any(doc.get(k)!=expected_docs[doc['id']][k] for k in metadata_keys):raise ValueError('History source document metadata differs from selected original rows')
        if any(rid not in selected or by_row[rid]['canonical_id']!=doc['id'] for rid in doc['row_ids']) or digest(doc['body_text'].encode())!=doc['body_hash']:
            raise ValueError('History body/selected row binding mismatch')
        prior_url=doc['url']
        for hop,seq in enumerate(doc.get('request_sequences',[])):
            rec=requests[seq]
            if hop>2 or rec['url']!=prior_url or rec['operation']!=f"body:{doc['id'].removeprefix('em:')}:hop{hop}":
                raise ValueError('History body observed redirect/operation binding mismatch')
            if hop+1<len(doc['request_sequences']):
                loc=rec.get('location_observed')
                target=article_url(urljoin(rec['url'],loc)) if isinstance(loc,str) and not re.search(r'[\x00-\x20\x7f]',loc) else None
                if rec['http_status'] not in REDIRECTS or not target or article_code(target)!=doc['id'].removeprefix('em:'):
                    raise ValueError('History unobserved redirect or changed article code')
                prior_url=target
        if doc['body_text']:
            seq=doc['request_sequences'][-1];rec=requests[seq]
            if rec['status']!='ok' or doc['available_at']!=rec['captured_at'] or doc['final_url']!=rec['url'] or article_code(rec['url'])!=doc['id'].removeprefix('em:'):
                raise ValueError('History body capture binding mismatch')
            parsed=parse_body((directory/rec['private_response_file']).read_bytes(),doc['provider_publication_times'],captured_at=rec['captured_at'])
            if doc['provider_publication_time_conflict']:parsed.update(published_at=None,publication_precision='unknown',publication_time_conflict=True)
            if any(doc.get(k)!=v for k,v in parsed.items()):raise ValueError('History text/time differs from saved original')
        if doc.get('edited_at') is not None or doc.get('metric_eligible') is not False:raise ValueError('History cannot infer edits or auto-publish metrics')
    return result
