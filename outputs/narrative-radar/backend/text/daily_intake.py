"""Host-reviewed exact daily source fields, never automatic ETF exposure or metrics."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from backend.domain.schemas import parse_aware
from backend.text.corpus import digest,load_corpus
from backend.retrieval.store import RetrievalStore,write_snapshot

DECISIONS={'industry_background','explicit_ETF_text','attention_only'}


def leaf(directory,name):
    if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_-]+\.raw',name):raise ValueError('Invalid raw source leaf')
    return directory/name


def recover(root,run_id,source_id,record):
    root=Path(root).resolve();base=root/'.private-social/daily-collection'
    with closing(sqlite3.connect((base/'ledger.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
        seen=set();original_run=run_id
        while True:
            if not re.fullmatch(r'collection-[a-f0-9]{12}',original_run):raise ValueError('Invalid acquisition identity')
            if original_run in seen:raise ValueError('Source reuse cycle')
            seen.add(original_run)
            row=db.execute('SELECT payload FROM sources WHERE run_id=? AND source_id=?',(original_run,source_id)).fetchone()
            if not row:raise ValueError('Unknown source slot')
            source=json.loads(row[0])
            if not source.get('reused_from_run'):break
            original_run=source['reused_from_run']
    if record['platform']=='x':
        from backend.adapters.x_twscrape import normalize
        if record.get('embedded_reference') or not record.get('primary_operation_sample'):raise ValueError('Primary own-text observation required')
        snapshot=record['source_snapshot']
        if not re.fullmatch(r'x-twscrape-[a-f0-9]{12}',snapshot):raise ValueError('Invalid X snapshot')
        manifest=json.loads((root/'data/acquisition'/snapshot/'manifest.json').read_text(encoding='utf8'))
        request=next(q for q in manifest['requests'] if q['kind']=='data' and q['response_sha256']==record['response_sha256'])
        path=leaf(root/'.private-social'/snapshot/'responses',request['private_response_file'])
        raw=path.read_bytes()
        if sha256(raw).hexdigest()!=record['response_sha256']:raise ValueError('X raw entity changed')
        obj=json.loads(raw)
        for key in record['raw_json_pointer'].split('/')[1:]:
            key=key.replace('~1','/').replace('~0','~');obj=obj[int(key)] if isinstance(obj,list) else obj[key]
        recovered=normalize(obj,record['captured_at'],record['raw_json_pointer'],record['embedded_reference'])
        if recovered['post_id']!=record['source_identity'] or any(recovered[k]!=record[k] for k in ('body','url','author_handle','in_reply_to_status_id')) or parse_aware(recovered['published_at'])!=parse_aware(record['published_at']):
            raise ValueError('X normalized field changed')
        return {'response_sha256':record['response_sha256'],'source_snapshot':snapshot,'json_pointer':record['raw_json_pointer']}
    if record['platform']=='news':
        from backend.collection.news import parse_article,article_url
        if article_url(record['url'],record['source_identity'])!=record['url']:raise ValueError('News source link changed')
        request=next(q for q in source['requests'] if q.get('response_sha256')==record.get('response_sha256'))
        raw=leaf(base/'runs'/original_run/'news/responses',request['private_response_file']).read_bytes()
        if sha256(raw).hexdigest()!=record['response_sha256']:raise ValueError('News raw entity changed')
        recovered=parse_article(raw,record['published_at'])
        if recovered['body']!=record['body'] or recovered['published_at']!=record['published_at']:raise ValueError('News text/date changed')
        return {'response_sha256':record['response_sha256'],'source_snapshot':original_run,'field':'ContentBody_text'}
    if record['platform']=='xueqiu':
        from backend.adapters.xueqiu_source import normalize_post
        request=next(q for q in source['requests'] if q['request_id']==record['request_id'])
        raw=leaf(base/'runs'/original_run/'xueqiu/responses',record['request_id']+'.raw').read_bytes()
        if sha256(raw).hexdigest()!=request['sha256']:raise ValueError('Xueqiu raw entity changed')
        matches=[]
        def walk(obj):
            if isinstance(obj,dict):
                if str(obj.get('id'))==record['source_identity']:
                    try:matches.append(normalize_post(obj,record['captured_at'],record['fetched_from'],record['request_id'],record['capture_origin'],record['source_identity']))
                    except Exception:pass
                for child in obj.values():walk(child)
            elif isinstance(obj,list):
                for child in obj:walk(child)
        walk(json.loads(raw))
        if not any(m['body']==record['body'] and m['published_at']==record['published_at'] for m in matches):raise ValueError('Xueqiu text/date changed')
        return {'response_sha256':request['sha256'],'source_snapshot':original_run,'field':'provider_post_text'}
    raise ValueError('Unsupported daily source platform')


def prepare(parent,rows,reviews,recorded_at,dataset_id):
    cutoff=parse_aware(recorded_at);merged=dict(parent);admitted=[];reobserved=[]
    keyed={(r['platform'],r['source_identity'],r['body_hash']):r for r in rows}
    selected=set()
    for review in reviews:
        key=(review['platform'],review['source_identity'],review['body_hash'])
        if key in selected:raise ValueError('Duplicate source review')
        selected.add(key);r=keyed[key]
        if review.get('decision') not in DECISIONS or not isinstance(review.get('reason'),str) or not review['reason'].strip():raise ValueError('Explicit relevance review required')
        if not r.get('body') or digest(r['body'])!=r['body_hash'] or not r.get('published_at') or not r.get('url'):raise ValueError('Exact source body/date/link required')
        if r['platform'] not in {'news','xueqiu','x'}:raise ValueError('Unsupported platform')
        if parse_aware(r['published_at'])>parse_aware(r['captured_at']) or parse_aware(r['captured_at'])>cutoff:raise ValueError('Future source or intake')
        if review['decision']=='explicit_ETF_text' and not re.search(r'(?<!\d)159995(?!\d)',re.sub(r'https?://\S+','',r['body'])):raise ValueError('No ETF code in captured text')
        base=('em:' if r['platform']=='news' else r['platform']+':')+r['source_identity']
        doc_id=base
        if base in parent:
            if parent[base]['body_hash']==r['body_hash']:
                reobserved.append(base);continue
            doc_id=base+'@version-'+r['body_hash'][:16]
        if doc_id in merged:
            if merged[doc_id]['body_hash']!=r['body_hash']:raise ValueError('Body version collision')
            reobserved.append(doc_id);continue
        d={'doc_id':doc_id,'base_doc_id':base,'dataset_id':dataset_id,'platform':r['platform'],
            'title':r.get('title') or r['body'][:60],'title_basis':'provider_title_or_display_excerpt',
            'body':r['body'],'body_hash':r['body_hash'],'body_chars':len(r['body']),
            'dedup_hash':digest(re.sub(r'\s+','',r['body'])),'url':r['url'],
            'published_at':r['published_at'],'captured_at':r['captured_at'],'source_available_at':r['captured_at'],
            'ingested_at':recorded_at,'available_at':recorded_at,
            'availability_basis':'conservative_host_relevance_intake_not_historical_publication',
            'source_id':r['platform']+'_daily_reviewed_development','origin_source':r.get('origin_source') or r['platform'],
            'source_snapshot':r['source_proof']['source_snapshot'],'source_body_hash':r['source_proof']['response_sha256'],
            'source_proof':r['source_proof'],'source_body_complete_flag':r.get('body_complete',False),
            'body_complete':False,'quote_eligible':False,'metric_eligible':False,'human_gold':False,
            'extraction_scope':'captured_provider_text_development','human_review_status':'Codex_relevance_review_not_semantic_gold',
            'sampling_method':'explicitly_selected_daily_field_development_not_metric_denominator',
            'relevance_review_available_at':recorded_at,'relevance_review':review,
            'retrieval_etf_tags':['159995.SZ'],'etf_link_basis':'reviewed_industry_background_not_validated_ETF_exposure',
            'edit_history_status':'not_verified','media_processing_status':'excluded_by_user_request'}
        merged[doc_id]=d;admitted.append(doc_id)
    return merged,{'admitted':admitted,'reobservations':reobserved,'parent_originals_unchanged':all(merged[k]==v for k,v in parent.items())}


def build_daily_union(root,parent_dir,destination,run_id,reviews,recorded_at):
    root=Path(root).resolve();parent_dir=Path(parent_dir).resolve();destination=Path(destination).resolve()
    if not destination.is_relative_to(root/'.private-social') or destination.exists():raise ValueError('Fresh private immutable destination required')
    ledger=root/'.private-social/daily-collection/ledger.sqlite'
    with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro',uri=True)) as db:
        run=json.loads(db.execute('SELECT payload FROM runs WHERE id=?',(run_id,)).fetchone()[0])
        if run['state']=='running':raise ValueError('Terminal acquisition required')
        rows=[(sid,json.loads(p)) for sid,p in db.execute('SELECT source_id,payload FROM observations WHERE run_id=?',(run_id,))]
    requested={(r['platform'],r['source_identity'],r['body_hash']) for r in reviews};records={}
    for sid,r in rows:
        key=(r['platform'],r['source_identity'],r['body_hash'])
        if key not in requested or key in records:continue
        r={**r,'source_proof':recover(root,run_id,sid,r)};records[key]=r
    if set(records)!=requested:raise ValueError('Reviewed source version missing')
    parent=load_corpus(parent_dir/'documents.jsonl');dataset_id='union-reviewed-daily-'+destination.name
    docs,audit=prepare(parent,list(records.values()),reviews,recorded_at,dataset_id)
    destination.mkdir(parents=True)
    corpus=destination/'documents.jsonl';corpus.write_text(''.join(json.dumps(d,ensure_ascii=False)+'\n' for d in docs.values()),encoding='utf8');load_corpus(corpus)
    previous=RetrievalStore(parent_dir/'knowledge.sqlite');items=list(previous._items.values())
    for identity in audit['admitted']:
        d=docs[identity];items.append({'item_id':identity,'library':'evidence','kind':'captured_provider_field_development','title':d['title'],
            'platform':d['platform'],'source_id':d['source_id'],'origin_source':d['origin_source'],'url':d['url'],
            'body':d['body'],'body_hash':d['body_hash'],'dedup_hash':d['dedup_hash'],'available_at':d['available_at'],'published_at':d['published_at'],
            'etf_tags':d['retrieval_etf_tags'],'etf_link_basis':{'159995.SZ':d['etf_link_basis']},'search_tags':'',
            'review_status':d['human_review_status'],'metric_eligible':False,'document':d,
            'provenance':{'availability_basis':d['availability_basis'],'source_snapshot':d['source_snapshot'],
                'body_completeness':'captured_field_only','formal_quote_eligible':False,'development_excerpt_allowed':True}})
    index=write_snapshot(destination/'knowledge.sqlite',items,{'built_at':recorded_at,'news_dataset_id':dataset_id,
        'input_hashes':{'corpus':sha256(corpus.read_bytes()).hexdigest()},'parent_index_payload_hash':previous.manifest['payload_hash']})
    scope=json.loads((parent_dir/'scope.json').read_text(encoding='utf8'));scope.update(dataset_id=dataset_id,as_of=recorded_at,
        index_payload_hash=index['payload_hash'],source_panel_version='mixed_immutable_history_plus_selected_daily_background_not_metric_panel')
    (destination/'scope.json').write_text(json.dumps(scope,ensure_ascii=False,indent=2),encoding='utf8')
    new_index=RetrievalStore(destination/'knowledge.sqlite')
    audit.update(recorded_at=recorded_at,run_id=run_id,parent_documents=len(parent),documents=len(docs),
        methods_preserved=all(new_index._items[k]==v for k,v in previous._items.items() if v['library']=='methods'),
        formal_quote_eligibility_promoted=False,metrics_enabled=False)
    (destination/'intake_report.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf8')
    return audit
