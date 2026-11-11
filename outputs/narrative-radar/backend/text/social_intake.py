"""Immutable social acquisition -> original union and separate retrieval snapshot."""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

from backend.text.corpus import digest, load_corpus
from backend.domain.schemas import parse_aware
from backend.retrieval.store import RetrievalStore, write_snapshot


def merge_social(old_docs, rows, dataset_id, source_snapshot='unspecified_acquisition'):
    merged = dict(old_docs)
    quarantine, observations = [], []
    for row in rows:
        if digest(row['body']) != row['body_hash']:
            raise ValueError('Social body hash mismatch')
        if not row.get('quote_eligible') or not row.get('body_complete') or not row.get('url') or not row.get('published_at'):
            quarantine.append({'doc_id': row['doc_id'], 'reason': 'missing_full_body_time_or_source', 'body_hash': row['body_hash']})
            continue
        capture, publish = parse_aware(row['captured_at']), parse_aware(row['published_at'])
        if capture < publish:
            raise ValueError('Future publication cannot enter dated evidence')
        doc_id = row['doc_id']
        if doc_id in old_docs:
            if old_docs[doc_id]['body_hash'] == row['body_hash']:
                observations.append({'doc_id': doc_id, 'status': 'same_body_reobservation_old_metadata_preserved', 'captured_at': row['captured_at']})
                continue
            doc_id += '@version-' + digest(row['body'] + row['captured_at'])[:16]
        if doc_id in merged:
            raise ValueError('Duplicate social document/version identity')
        document = dict(row)
        document.update(doc_id=doc_id, base_doc_id=row['doc_id'], dataset_id=dataset_id,
            source_id='xueqiu_authenticated_acquisition', origin_source='雪球帖子_账号身份未独立核验',
            title=row.get('title') or '', body_chars=len(row['body']), input_field='body',
            dedup_hash=digest(re.sub(r'\s+', '', row['body'])),
            ingested_at=row['captured_at'], available_at=row['captured_at'],
            source_body_hash=row['source_text_html_hash'], source_body_hash_basis='provider_text_html_sha256',
            source_body_complete_flag=True, human_review_status='waiting_review',
            metric_eligible=False, sampling_method='symbol_page1_time_sort_and_two_exploratory_authors_not_daily_panel',
            source_snapshot=source_snapshot,
            explicit_159995_mention='159995' in (row['body'] + (row.get('title') or '')),
            repost_attribution_in_body=('//@' in row['body'] or '回复@' in row['body']))
        merged[doc_id] = document
    return merged, quarantine, observations


def build_union(root, rows_path, destination):
    root, rows_path, destination = Path(root), Path(rows_path), Path(destination)
    if destination.exists():
        raise ValueError('Choose a new immutable destination; no in-place intake overwrite')
    old_path = root/'data/text/documents.jsonl'
    old = load_corpus(old_path)
    rows = [json.loads(line) for line in rows_path.read_text(encoding='utf-8').splitlines()]
    dataset_id = 'union-news100-social-xueqiu-20261013-v1'
    docs, quarantine, observations = merge_social(old, rows, dataset_id, str(rows_path.relative_to(root)))
    destination.mkdir(parents=True)
    corpus_path = destination/'documents.jsonl'
    corpus_path.write_text(''.join(json.dumps(d, ensure_ascii=False)+'\n' for d in docs.values()), encoding='utf-8')
    load_corpus(corpus_path)
    old_index = RetrievalStore(root/'data/retrieval/knowledge.sqlite')
    items = [dict(x) for x in old_index._items.values()]
    for doc_id, d in docs.items():
        if doc_id in old:
            continue
        # Author background is accessible by document identity, not silently a primary ETF search pool.
        primary = d['explicit_159995_mention']
        items.append({'item_id':doc_id,'library':'evidence','kind':'captured_text','title':d['title'],
            'platform':d['platform'],'source_id':d['source_id'],'origin_source':d['origin_source'],
            'url':d['url'],'body':d['body'],'body_hash':d['body_hash'],'dedup_hash':d['dedup_hash'],
            'available_at':d['available_at'],'published_at':d['published_at'],
            'etf_tags':['159995.SZ'] if primary else [],
            'etf_link_basis':{'159995.SZ':'explicit_identifier_candidate_not_validated_exposure'} if primary else {},
            'search_tags':'','review_status':'unvalidated_text_semantics','metric_eligible':False,'document':d,
            'provenance':{'corpus_path':str(corpus_path), 'availability_basis':d['availability_basis'], 'source_snapshot':d['source_snapshot']}})
    built_at = datetime.now(timezone.utc).isoformat()
    metadata = {'built_at':built_at, 'news_dataset_id':dataset_id,
        'input_hashes':{'corpus':sha256(corpus_path.read_bytes()).hexdigest()},
        'parent_index_payload_hash':old_index.manifest['payload_hash'],
        'platform_counts':dict(Counter(d['platform'] for d in docs.values())),
        'method_capture_policy':'Parent method items copied byte-for-byte with original availability',
        'news_capture_policy':'Old documents unchanged; new versions use actual capture availability'}
    index = write_snapshot(destination/'knowledge.sqlite',items,metadata)
    scope = json.loads((root/'config/retrieval_scope.json').read_text(encoding='utf-8'))
    scope.update(dataset_id=dataset_id,as_of=built_at, index_payload_hash=index['payload_hash'],
        source_panel_version='old_frozen_pool_plus_onepage_xueqiu_exploration_not_daily_panel',
        mode='social_intake_development_no_daily_metrics')
    (destination/'scope.json').write_text(json.dumps(scope,ensure_ascii=False,indent=2),encoding='utf-8')
    new_index = RetrievalStore(destination/'knowledge.sqlite')
    audit = {'old_documents':len(old),'acquisition_records':len(rows),'union_documents':len(docs),
        'added_documents':len(docs)-len(old),'quarantine':quarantine,'reobservations':observations,
        'old_documents_unchanged':all(docs[k]==v for k,v in old.items()),
        'old_corpus_sha256':sha256(old_path.read_bytes()).hexdigest(),
        'method_items_preserved':all(new_index._items[k]==x for k,x in old_index._items.items() if x['library']=='methods'),
        'index':index,'scope':scope,'A_S_G_enabled':False}
    (destination/'intake_report.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
    return audit
