"""Immutable development union. Exact provider text does not certify full-body coverage."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

from backend.domain.schemas import parse_aware
from backend.retrieval.store import RetrievalStore, write_snapshot
from backend.text.corpus import digest, load_corpus

ACCEPTED_X_REVIEW = {'conditional_AI_demand_candidate','supply_demand_candidate_promotional',
                     'price_explanation_candidate','attention_only'}


def prepare_x_documents(parent, records, reviews, recorded_at, dataset_id):
    """Only host-selected, reviewed identities can enter this development pool."""
    cutoff = parse_aware(recorded_at)
    merged = dict(parent); admitted=[]; excluded=[]; observations=[]
    allowed = {}
    for review in reviews:
        key=(review['post_id'],review['body_hash'])
        if key in allowed:
            raise ValueError('Duplicate relevance review identity')
        allowed[key]=review
    seen=set()
    for r in records:
        if digest(r['body']) != r['body_hash']:
            raise ValueError('Captured X field hash changed')
        key=(r['post_id'],r['body_hash'])
        if key in seen:raise ValueError('Duplicate X identity/version')
        seen.add(key)
        review=allowed.get(key)
        reason=None
        if not review or review['decision'] not in ACCEPTED_X_REVIEW:
            reason='not_selected_by_explicit_relevance_review'
        elif r.get('platform')!='x' or r.get('record_kind')!='twscrape_raw_post':
            reason='unsupported_acquisition_contract'
        elif r.get('embedded_reference') or not any(o.get('primary_operation_sample') for o in r.get('observations',[])):
            reason='embedded_or_background_only'
        elif not re.search(r'(?<!\d)159995(?!\d)',r['body']):
            reason='no_explicit_ETF_code_in_captured_text'
        elif not r.get('published_at') or not r.get('url') or not r.get('author_handle'):
            reason='missing_source_or_publication'
        elif r['url']!=f'https://x.com/{r["author_handle"]}/status/{r["post_id"]}':
            raise ValueError('Provider identity and URL differ')
        if reason:
            excluded.append({'post_id':r['post_id'],'body_hash':r['body_hash'],'reason':reason})
            continue
        for stamp in (r['published_at'],r['captured_at'],r['available_at']):
            if parse_aware(stamp)>cutoff:raise ValueError('Future source/capture cannot enter development snapshot')
        if parse_aware(r['published_at'])>parse_aware(r['captured_at']):
            raise ValueError('Publication later than capture')
        base='x:'+r['post_id']; doc_id=base
        if base in parent:
            if parent[base]['body_hash']==r['body_hash']:
                observations.append({'doc_id':base,'status':'same_field_original_metadata_preserved'})
                continue
            doc_id=base+'@version-'+r['body_hash'][:16]
        if doc_id in merged:
            if merged[doc_id]['body_hash']!=r['body_hash']:raise ValueError('Version collision')
            observations.append({'doc_id':doc_id,'status':'same_field_original_metadata_preserved'})
            continue
        d=dict(r)
        d.update(doc_id=doc_id,base_doc_id=base,dataset_id=dataset_id,title='',body_chars=len(r['body']),
            dedup_hash=digest(re.sub(r'\s+','',r['body'])),input_field=r['text_field_selected'],
            source_id='x_twscrape_own_account_development',origin_source='X文字字段_账户身份未独立核验',
            source_available_at=r['available_at'],ingested_at=recorded_at,available_at=recorded_at,
            availability_basis='conservative_union_intake_and_relevance_review_availability_not_backdated_to_publication',
            relevance_review_available_at=recorded_at,relevance_decision=review['decision'],
            source_snapshot='x-twscrape-868ed2bfcc92',source_body_hash=r['response_sha256'],
            source_body_hash_basis='decoded_provider_response_entity_sha256',source_body_complete_flag=False,
            extraction_scope='captured_provider_text_development',body_complete=False,quote_eligible=False,
            metric_eligible=False,human_gold=False,human_review_status='Codex_relevance_only_pending_extraction_review',
            sampling_method='one_page_explicit_relevance_selected_development_not_daily_panel',
            retrieval_etf_tags=['159995.SZ'],etf_link_basis='explicit_code_in_text_not_validated_holdings_or_ETF_effect')
        merged[doc_id]=d;admitted.append(doc_id)
    missing=[k for k,v in allowed.items() if v['decision'] in ACCEPTED_X_REVIEW and k not in seen]
    if missing:raise ValueError('Selected source identity/version not present')
    return merged,{'admitted':admitted,'excluded':excluded,'reobservations':observations,'formal_quote_eligibility_promoted':False}


def verify_x_sources(records, requests, response_dir):
    """Recover every selected observation from provider JSON; no model trust required."""
    from backend.adapters.x_twscrape import extract
    payloads={}
    for request in requests:
        if request['kind']!='data':continue
        path=Path(response_dir)/request['private_response_file']
        raw=path.read_bytes()
        if sha256(raw).hexdigest()!=request['response_sha256']:raise ValueError('Raw response changed')
        rows,_=extract(json.loads(raw),request['captured_at'])
        payloads[request['response_sha256']]={(r['post_id'],r['body_hash'],r['raw_json_pointer']):r for r in rows}
    for record in records:
        for o in record['observations']:
            raw=payloads[o['response_sha256']][(record['post_id'],record['body_hash'],o['raw_json_pointer'])]
            if any(raw[k]!=record[k] for k in ('body','published_at','in_reply_to_status_id','text_field_selected','author_handle')):
                raise ValueError('Normalized field differs from original response')


def build_x_union(root,destination,recorded_at=None):
    root=Path(root).resolve();destination=Path(destination).resolve()
    if not destination.is_relative_to(root/'.private-social'):
        raise ValueError('Development union with X bodies/index must remain in private storage')
    if destination.exists():raise ValueError('New immutable destination required')
    recorded_at=recorded_at or datetime.now(timezone.utc).isoformat()
    parent=root/'data/text/snapshots/union-xueqiu-20261013-fa13cef9b8-v1'
    source=root/'.private-social/x-twscrape-868ed2bfcc92'
    parent_docs=load_corpus(parent/'documents.jsonl')
    records=[json.loads(x) for x in (source/'normalized_records.jsonl').read_text(encoding='utf8').splitlines()]
    acquisition=json.loads((root/'data/acquisition/x-twscrape-868ed2bfcc92/manifest.json').read_text(encoding='utf8'))
    verify_x_sources(records,acquisition['requests'],source/'responses')
    reviews=json.loads((root/'artifacts/x-twscrape-20261013-v01/159995搜索结果复核.json').read_text(encoding='utf8'))
    dataset_id='union-news-xueqiu-x-development-'+destination.name
    docs,audit=prepare_x_documents(parent_docs,records,reviews,recorded_at,dataset_id)
    destination.mkdir(parents=True)
    corpus=destination/'documents.jsonl'
    corpus.write_text(''.join(json.dumps(d,ensure_ascii=False)+'\n' for d in docs.values()),encoding='utf8')
    load_corpus(corpus)
    parent_index=RetrievalStore(parent/'knowledge.sqlite')
    items=list(parent_index._items.values())
    for doc_id in audit['admitted']:
        d=docs[doc_id]
        items.append({'item_id':doc_id,'library':'evidence','kind':'captured_provider_field_development','title':d['title'],
            'platform':'x','source_id':d['source_id'],'origin_source':d['origin_source'],'url':d['url'],
            'body':d['body'],'body_hash':d['body_hash'],'dedup_hash':d['dedup_hash'],
            'available_at':d['available_at'],'published_at':d['published_at'],'etf_tags':d['retrieval_etf_tags'],
            'etf_link_basis':{'159995.SZ':d['etf_link_basis']},'search_tags':'','review_status':d['human_review_status'],
            'metric_eligible':False,'document':d,'provenance':{'source_snapshot':d['source_snapshot'],
                'availability_basis':d['availability_basis'],'body_completeness':'unknown_provider_text_field_only',
                'formal_quote_eligible':False,'development_excerpt_allowed':True}})
    index=write_snapshot(destination/'knowledge.sqlite',items,{'built_at':recorded_at,'news_dataset_id':dataset_id,
        'input_hashes':{'corpus':sha256(corpus.read_bytes()).hexdigest()},'parent_index_payload_hash':parent_index.manifest['payload_hash'],
        'method_capture_policy':'Parent methods and all130 documents unchanged; copied with original availability',
        'development_excerpt_policy':'Exact captured X field excerpts allowed for development; full-body quote/metrics remain false'})
    scope=json.loads((parent/'scope.json').read_text(encoding='utf8'))
    scope.update(dataset_id=dataset_id,as_of=recorded_at,index_payload_hash=index['payload_hash'],
        source_panel_version='news_and_xueqiu_exploration_plus_four_reviewed_X_fields_not_daily_panel',
        mode='private_provider_field_development_no_daily_metrics')
    (destination/'scope.json').write_text(json.dumps(scope,ensure_ascii=False,indent=2),encoding='utf8')
    new_index=RetrievalStore(destination/'knowledge.sqlite')
    audit.update(recorded_at=recorded_at,parent_documents=len(parent_docs),union_documents=len(docs),
        parent_documents_unchanged=all(docs[k]==v for k,v in parent_docs.items()),
        method_items_preserved=all(new_index._items[k]==v for k,v in parent_index._items.items() if v['library']=='methods'),
        original105_sha256=sha256((root/'data/text/documents.jsonl').read_bytes()).hexdigest(),
        parent130_sha256=sha256((parent/'documents.jsonl').read_bytes()).hexdigest(),
        new_corpus_sha256=sha256(corpus.read_bytes()).hexdigest(),index_payload_hash=index['payload_hash'],
        A_S_G_enabled=False,model_calls=0,continuous_collection=False)
    (destination/'intake_report.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf8')
    return audit
