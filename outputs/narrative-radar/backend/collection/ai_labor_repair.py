"""Append-only repair of exactly the ten prior reference candidates."""
from datetime import datetime
import json
from pathlib import Path
from uuid import uuid4

from backend.collection.ai_labor_probe import CN,digest,now,serialized,write_json
from backend.collection.ai_labor_expanded import _validate_run_id,read_saved as parent_saved
from backend.collection.news_transport_v03 import NewsClientV03

HASH='0f181931edefb90aea1175922bb32ef825d7ab54ee1371f9e5e15c66fe30b089'

def load_contract(root):
    v=json.loads((Path(root)/'config/ai_labor_repair_v03.json').read_text(encoding='utf8'));core=dict(v)
    if core.pop('contract_sha256_excluding_this_field')!=HASH or digest(serialized(core))!=HASH:raise ValueError('Repair contract mismatch')
    return v

def preview(root):
    c=load_contract(root)
    return {'mode':'preview_no_requests','contract_sha256':HASH,'target_count':len(c['targets']),
            'allowed_hosts':c['allowed_article_hosts'],'request_bounds':c['request_bounds'],
            'shared_refusal_hold':(Path(root)/c['shared_refusal_hold']).exists(),'network_requests':0}

def collect(root,*,run_id=None,transport=None,clock=None):
    root=Path(root);c=load_contract(root);clock=clock or now
    parent=parent_saved(root,c['source_run_id'])
    old=Path(parent['private_run_dir'])/'result.json'
    if digest(old.read_bytes())!=c['source_result_sha256']:raise ValueError('Parent result changed')
    run_id=run_id or datetime.now(CN).strftime('ai-labor-repair-%Y%m%d-%H%M%S-')+uuid4().hex[:6]
    _validate_run_id(run_id);directory=root/'.private-social/ai-labor-repair/runs'/run_id;directory.mkdir(parents=True,exist_ok=False)
    write_json(directory/'frozen_contract.json',c)
    r={'run_id':run_id,'panel_id':c['panel_id'],'contract_sha256':HASH,'source_run_id':c['source_run_id'],
       'source_result_sha256':c['source_result_sha256'],'started_at':clock(),'completed_at':None,'status':'running',
       'documents':[],'requests':[],'model_calls':0,'production_writes':0,'metrics':None,
       'private_run_dir':str(directory),'public_summary_path':str(root/'artifacts/manual-ai-labor-repair'/run_id/'summary.json')}
    for filename in ['ai_labor_repair.py','news_transport_v03.py','ai_labor_probe.py','news.py']:
        raw=Path(__file__).with_name(filename).read_bytes();(directory/filename).write_bytes(raw)
        r.setdefault('capture_source_sha256',{})[filename]=digest(raw)
    client=NewsClientV03(root,directory,max_requests=30,transport=transport,clock=clock)
    def persist():
        r['requests']=client.requests;write_json(directory/'result.json',r)
        write_json(directory/'receipt.json',{'run_id':run_id,'result_sha256':digest(serialized(r)),'contract_sha256':HASH,'saved_at':clock()})
    persist()
    try:
        for target in c['targets']:
            row=dict(target,repair_status='in_progress',body_complete=False,metric_eligible=False)
            r['documents'].append(row);persist()
            row.update(client.fetch_article(target['observed_url'],target['provider_publication_times'],max_hops=2))
            row['repair_status']='captured_review_pending' if row['body_text'] else 'missing_preserved'
            persist()
        r['status']='completed_repair_review_pending'
    except BaseException as exc:
        r.update(status='interrupted_partial_preserved' if not isinstance(exc,Exception) else 'unexpected_error_partial_preserved',error_type=type(exc).__name__)
        r['completed_at']=clock();persist()
        if not isinstance(exc,Exception):raise
    r['completed_at']=clock();persist()
    public={k:v for k,v in r.items() if k!='documents'}
    public['documents']=[{k:v for k,v in d.items() if k!='body_text'} for d in r['documents']]
    public['counts']={'targets':len(c['targets']),'requests':len(client.requests),'text_captured':sum(bool(d.get('body_text')) for d in r['documents'])}
    write_json(Path(r['public_summary_path']),public)
    return r

def read_saved(root,run_id):
    _validate_run_id(run_id);directory=Path(root)/'.private-social/ai-labor-repair/runs'/run_id
    raw=(directory/'result.json').read_bytes();receipt=json.loads((directory/'receipt.json').read_text(encoding='utf8'))
    if digest(raw)!=receipt['result_sha256']:raise ValueError('Repair result hash mismatch')
    r=json.loads(raw)
    if r['run_id']!=run_id or r['contract_sha256']!=HASH:raise ValueError('Repair run identity mismatch')
    ledger=directory/'requests.json'
    if ledger.exists():
        if json.loads(ledger.read_text(encoding='utf8'))!=r['requests']:raise ValueError('Repair request ledger incomplete or mismatched')
    elif r['requests']:
        raise ValueError('Repair request ledger missing')
    contract=json.loads((directory/'frozen_contract.json').read_text(encoding='utf8'));expected=contract.pop('contract_sha256_excluding_this_field')
    if expected!=HASH or digest(serialized(contract))!=HASH:raise ValueError('Frozen repair contract mismatch')
    for rec in r['requests']:
        rel=rec.get('private_response_file')
        if rel!=f"raw/{rec['sequence']:03d}.raw" or digest((directory/rel).read_bytes())!=rec['response_sha256']:raise ValueError('Repair raw hash mismatch')
    for d in r['documents']:
        if d.get('body_text') and digest(d['body_text'].encode())!=d['body_hash']:raise ValueError('Repair text hash mismatch')
    for name,expected in r['capture_source_sha256'].items():
        if name not in {'ai_labor_repair.py','news_transport_v03.py','ai_labor_probe.py','news.py'} or digest((directory/name).read_bytes())!=expected:raise ValueError('Repair source hash mismatch')
    return r
