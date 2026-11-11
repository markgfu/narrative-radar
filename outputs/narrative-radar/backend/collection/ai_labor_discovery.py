"""Small frozen discovery correction. Reuses guarded transport, never a denominator."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
from uuid import uuid4

from backend.adapters.xueqiu_source import NoRedirect
from backend.collection.ai_labor_expanded import AILaborExpanded, _hold, _validate_run_id
from backend.collection.ai_labor_probe import CN, _search_url, digest, now, parse_body, serialized, write_json
from backend.collection.news import read_jsonp

HASH='4d08c944b0ffd115e24c43dcdeab9a70e88397151a3b59add212658e7cc7512d'
VERSION='ai_labor_discovery_correction_v0.2.1'

def load_contract(root):
    value=json.loads((Path(root)/'config/ai_labor_discovery_correction_v021.json').read_text(encoding='utf8'))
    core=dict(value); expected=core.pop('contract_sha256_excluding_this_field')
    if expected!=HASH or digest(serialized(core))!=HASH:
        raise ValueError('Discovery contract mismatch before requests')
    return value

class Discovery(AILaborExpanded):
    def __init__(self,root,*,transport=None,clock=None):
        self.root=Path(root); self.contract=load_contract(root)
        self.transport=transport; self.clock=clock or now
        self.base=self.root/'.private-social/ai-labor-discovery-correction'
        self.opener=build_opener(ProxyHandler({}),NoRedirect())
        self.provider_stopped=None; self.stopped_hosts={}; self.result=None; self.directory=None

    def _persist(self):
        write_json(self.directory/'result.json',self.result)
        write_json(self.directory/'receipt.json',{'result_sha256':digest(serialized(self.result)),
                   'contract_sha256':HASH,'saved_at':self.clock(),'run_id':self.result['run_id']})

    def _request(self,url,operation):
        kind=operation.split(':',1)[0]
        count=sum(r['operation'].split(':',1)[0]==kind for r in self.result['requests'])
        if len(self.result['requests'])>=22 or count>=(2 if kind=='search' else 20):
            return None,{'status':'not_attempted_budget_exhausted','captured_at':None,'decided_at':self.clock(),'attempted':False}
        return super()._request(url,operation)

    def collect(self,run_id=None,parent_run_id=None):
        run_id=run_id or datetime.now(CN).strftime('ai-labor-discovery-%Y%m%d-%H%M%S-')+uuid4().hex[:6]
        _validate_run_id(run_id)
        self.directory=self.base/'runs'/run_id; self.directory.mkdir(parents=True,exist_ok=False)
        slots=[dict(q,pool_id='targeted_discovery_correction',status='not_attempted_pending',row_count=None,attempted=False) for q in self.contract['queries']]
        self.result={'run_id':run_id,'panel_id':self.contract['panel_id'],'contract_sha256':HASH,'adapter_version':VERSION,
                     'parent_run_id':parent_run_id,'started_at':self.clock(),'completed_at':None,'status':'running',
                     'requests':[],'search_pages':slots,'search_rows':[],'documents':[],
                     'denominator_eligible':False,'metrics':None,'model_calls':0,'production_writes':0,'schedule_created':False,
                     'private_run_dir':str(self.directory),
                     'public_summary_path':str(self.root/'artifacts/manual-ai-labor-discovery'/run_id/'summary.json')}
        write_json(self.directory/'frozen_contract.json',self.contract)
        for name in ['ai_labor_discovery.py','ai_labor_expanded.py','ai_labor_probe.py','news.py']:
            raw=Path(__file__).with_name(name).read_bytes(); (self.directory/name).write_bytes(raw)
            self.result.setdefault('capture_source_sha256',{})[name]=digest(raw)
        self._persist()
        if _hold(self.root).exists():
            for slot in slots:slot['status']='not_attempted_persistent_refusal_hold'
            self.result['status']='blocked_persistent_refusal_hold'; return self._finish()
        try:
            for slot in slots:
                raw,rec=self._request(_search_url(slot['keyword'],1),'search:'+slot['query_id']+':1')
                slot.update(attempted=rec['attempted'],request_sequence=rec.get('sequence'),captured_at=rec['captured_at'])
                if raw is None:
                    slot['status']=rec['status']; self._persist(); continue
                try: rows=read_jsonp(raw.decode('utf8'))
                except (ValueError,UnicodeDecodeError,TypeError,AttributeError) as exc:
                    slot.update(status='invalid_search_schema_not_empty',error_type=type(exc).__name__)
                    self.stopped_hosts['search-api-web.eastmoney.com']='invalid_search_schema'; self._persist(); continue
                for rank,item in enumerate(rows,1):self._row(item,slot,rank,rec)
                slot.update(row_count=len(rows),status='oversized_all_rows_retained_no_bodies' if len(rows)>10 else 'captured' if rows else 'verified_empty')
                self._persist()
            self._documents()
            oversized=any(s.get('row_count',0) and s['row_count']>10 for s in slots)
            for d in self.result['documents']:
                if d['body_fetch_status']!='queued':continue
                if oversized:
                    d['body_fetch_status']='not_attempted_oversized_search_unknown';continue
                raw,rec=self._request(d['url'],'body:'+d['id'])
                d.update(body_fetch_status=rec['status'],captured_at=rec['captured_at'],available_at=rec['captured_at'] if raw is not None else None,
                         body_request_sequence=rec.get('sequence'),body_raw_sha256=rec.get('response_sha256'))
                if raw is not None:
                    try:
                        parsed=parse_body(raw,d['provider_publication_times'],captured_at=rec['captured_at'])
                        if d['provider_publication_time_conflict']:parsed.update(published_at=None,publication_precision='unknown',publication_time_conflict=True)
                        d.update(parsed,body_fetch_status='captured_text_completeness_unverified')
                    except (ValueError,UnicodeDecodeError,TypeError) as exc:
                        d.update(body_fetch_status='article_parse_failed_no_retry',error_type=type(exc).__name__)
                self._persist()
            self.result['status']='completed_capture_review_pending'
        except BaseException as exc:
            self.result.update(status='interrupted_partial_preserved' if not isinstance(exc,Exception) else 'unexpected_error_partial_preserved',error_type=type(exc).__name__)
            self._finish()
            if not isinstance(exc,Exception):raise
            return self.result
        return self._finish()

    def _finish(self):
        self.result['completed_at']=self.clock();self._persist()
        value=summary(self.result);write_json(Path(self.result['public_summary_path']),value)
        return self.result

def preview(root):
    c=load_contract(root)
    return {'mode':'preview_no_requests','contract_sha256':HASH,'network_requests':0,'queries':c['queries'],
            'request_bounds':c['request_bounds'],'refusal_hold_present':_hold(root).exists(),'denominator_eligible':False}

def summary(result):
    fields=['id','title','url','pool_memberships','publisher_reported','body_hash','body_chars','body_fetch_status',
            'provider_publication_times','page_publication_minute','published_at','publication_precision','publication_time_conflict',
            'edited_at','edit_time_status','captured_at','available_at','body_complete']
    return {**{k:v for k,v in result.items() if k not in {'documents','search_rows'}},
            'documents':[{k:d.get(k) for k in fields} for d in result['documents']],
            'counts':{'requests':len(result['requests']),'all_rows':len(result['search_rows']),'unique_documents':len(result['documents']),
                      'body_captured':sum(bool(d['body_text']) for d in result['documents']),
                      'body_statuses':dict(Counter(d['body_fetch_status'] for d in result['documents']))}}

def read_saved(root,run_id):
    _validate_run_id(run_id); p=Path(root)/'.private-social/ai-labor-discovery-correction/runs'/run_id
    raw=(p/'result.json').read_bytes();receipt=json.loads((p/'receipt.json').read_text(encoding='utf8'))
    if digest(raw)!=receipt['result_sha256']:raise ValueError('Result integrity mismatch')
    r=json.loads(raw)
    if r['run_id']!=run_id or r['contract_sha256']!=HASH:raise ValueError('Run identity mismatch')
    c=json.loads((p/'frozen_contract.json').read_text(encoding='utf8'));expected=c.pop('contract_sha256_excluding_this_field')
    if expected!=HASH or digest(serialized(c))!=HASH:raise ValueError('Contract integrity mismatch')
    for filename,h in r['capture_source_sha256'].items():
        if filename not in {'ai_labor_discovery.py','ai_labor_expanded.py','ai_labor_probe.py','news.py'} or digest((p/filename).read_bytes())!=h:raise ValueError('Code integrity mismatch')
    for rec in r['requests']:
        relative=rec.get('private_response_file')
        if relative!=f"raw/{rec['sequence']:03d}.raw" or digest((p/relative).read_bytes())!=rec['response_sha256']:raise ValueError('Raw integrity mismatch')
    for d in r['documents']:
        if digest(d['body_text'].encode())!=d['body_hash']:raise ValueError('Text integrity mismatch')
    return r
