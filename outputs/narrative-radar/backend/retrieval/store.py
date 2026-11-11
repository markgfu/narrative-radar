"""Versioned SQLite snapshot with lexical ranking after eligibility filtering.

Chinese character bigrams and ASCII tokens are retrieval features only.
BM25 document frequencies are computed from the eligible library, never future rows.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

from backend.domain.schemas import parse_aware
from backend.text.corpus import digest, eligible_at, load_corpus

VERSION = 'offline-retrieval-v0.1'
ETFS = {'159995.SZ', '510300.SH'}
PLATFORMS = {'all', 'news', 'xueqiu', 'weibo', 'xiaohongshu', 'x'}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def tokens(text):
    result = re.findall(r'[a-z0-9]+', text.casefold())
    for run in re.findall(r'[\u3400-\u9fff]+', text):
        result.extend(run if len(run) == 1 else (run[i:i+2] for i in range(len(run)-1)))
    return result


def validate_item(row):
    if row['library'] not in {'evidence', 'methods'} or not row['item_id'] or not row['body']:
        raise ValueError('Invalid retrieval item')
    if digest(row['body']) != row['body_hash']:
        raise ValueError('Retrieval body hash mismatch: ' + row['item_id'])
    parse_aware(row['available_at'])
    if row['published_at'] is not None:
        parse_aware(row['published_at'])
    if not set(row['etf_tags']) <= ETFS:
        raise ValueError('Unknown ETF tag')
    if row['metric_eligible'] is not False:
        raise ValueError('Retrieval cannot certify metric eligibility')
    if row['library'] == 'evidence':
        d = row['document']
        if row['body'] != d['body'] or row['body_hash'] != d['body_hash']:
            raise ValueError('Evidence snapshot differs from original document')
        if row['available_at'] != d['available_at'] or row['published_at'] != d['published_at']:
            raise ValueError('Evidence dates differ from original document')


def write_snapshot(path, items, metadata):
    """Atomic local build. Query code opens only read-only snapshots."""
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    ids = set()
    for row in items:
        validate_item(row)
        if row['item_id'] in ids:
            raise ValueError('Duplicate item ID')
        ids.add(row['item_id'])
    payload_hash = digest(canonical(sorted(items, key=lambda x: x['item_id'])))
    manifest = {**metadata, 'schema_version': VERSION, 'payload_hash': payload_hash,
                'library_counts': dict(Counter(x['library'] for x in items)),
                'tokenizer': 'Chinese contiguous character bigrams + casefolded ASCII words',
                'ranking': 'BM25 k1=1.2 b=.75; eligible-library IDF; title exact-phrase boost',
                'A_S_G_enabled': False, 'model_calls': 0}
    if path.exists():
        old = RetrievalStore(path)
        archive = path.parent/'snapshots'/(old.manifest['payload_hash']+'.sqlite')
        archive.parent.mkdir(exist_ok=True)
        if archive.exists():
            if RetrievalStore(archive).manifest['payload_hash'] != old.manifest['payload_hash']:
                raise ValueError('Archived index version has changed')
        else:
            shutil.copy2(path,archive)
    fd, temp = tempfile.mkstemp(prefix=path.name+'.', suffix='.tmp', dir=path.parent)
    os.close(fd)
    try:
        with closing(sqlite3.connect(temp)) as db, db:
            db.execute('CREATE TABLE items (item_id TEXT PRIMARY KEY, library TEXT NOT NULL, payload TEXT NOT NULL)')
            db.execute('CREATE INDEX item_library ON items(library)')
            db.execute('CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            db.executemany('INSERT INTO items VALUES (?,?,?)', [(x['item_id'], x['library'], canonical(x)) for x in items])
            db.execute('INSERT INTO metadata VALUES (?,?)', ('manifest', canonical(manifest)))
        os.replace(temp, path)
    finally:
        if Path(temp).exists():
            Path(temp).unlink()
    return manifest


class RetrievalStore:
    def __init__(self, path):
        self.path = Path(path).resolve()
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro', uri=True)) as db:
            self.manifest = json.loads(db.execute("SELECT value FROM metadata WHERE key='manifest'").fetchone()[0])
            rows = [json.loads(r[0]) for r in db.execute('SELECT payload FROM items ORDER BY item_id')]
        if self.manifest['schema_version'] != VERSION:
            raise ValueError('Unsupported retrieval schema')
        for row in rows:
            validate_item(row)
        if digest(canonical(rows)) != self.manifest['payload_hash']:
            raise ValueError('Retrieval snapshot payload has changed')
        self._items = {r['item_id']: r for r in rows}

    def eligible(self, library, scope, platform='all', source=None, include_unknown_time=False):
        if library not in {'evidence', 'methods'} or platform not in PLATFORMS:
            raise ValueError('Invalid library or platform')
        if scope['etf'] not in ETFS:
            raise ValueError('Explicit supported ETF required')
        cutoff = scope['as_of'] if library == 'evidence' else scope['method_as_of']
        parse_aware(cutoff)
        excluded = Counter(); kept = []
        for row in self._items.values():
            if row['library'] != library:
                continue
            if scope['etf'] not in row['etf_tags']:
                excluded['no_configured_candidate_link'] += 1; continue
            if platform != 'all' and row['platform'] != platform:
                excluded['platform_filter'] += 1; continue
            if source and source not in {row['source_id'], row['origin_source']}:
                excluded['source_filter'] += 1; continue
            if library == 'evidence':
                ok, reason = eligible_at(row['document'], cutoff, include_unknown_time)
            else:
                ok = parse_aware(row['available_at']) <= parse_aware(cutoff)
                reason = 'method_snapshot_available' if ok else 'method_snapshot_not_available'
            if not ok:
                excluded[reason] += 1; continue
            kept.append((row, reason))
        # Only exact normalized-body repeats within a library/platform are grouped.
        # News publisher tags are not evidence of independence.
        groups = {}; duplicates = 0
        for row, reason in sorted(kept, key=lambda x: x[0]['item_id']):
            key = (row['platform'], row['dedup_hash'])
            if key in groups:
                groups[key][2].append(row['item_id']); duplicates += 1
            else:
                groups[key] = [row, reason, []]
        return list(groups.values()), dict(excluded), duplicates, cutoff

    def search(self, query, library, scope, platform='all', source=None, limit=5, include_unknown_time=False):
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise ValueError('Query must be 1–200 characters')
        if type(limit) is not int or not 1 <= limit <= 10 or type(include_unknown_time) is not bool:
            raise ValueError('Invalid result limit or quarantine flag')
        if source is not None and (not isinstance(source, str) or not source.strip() or len(source) > 100):
            raise ValueError('Invalid exact source filter')
        query_tokens = set(tokens(query))
        if not query_tokens:
            raise ValueError('Query needs Chinese characters or ASCII letters/numbers')
        rows, excluded, duplicates, cutoff = self.eligible(library, scope, platform, source, include_unknown_time)
        counters = [Counter(tokens(r[0]['title']+'\n'+r[0]['search_tags']+'\n'+r[0]['body'])) for r in rows]
        n = len(rows); lengths = [sum(x.values()) for x in counters]
        avg = sum(lengths)/n if n else 0
        dfs = {word: sum(word in counts for counts in counters) for word in query_tokens}
        hits = []
        for (row, time_status, aliases), counts, length in zip(rows, counters, lengths):
            matched = sorted(query_tokens & counts.keys())
            if not matched:
                continue
            score = sum(math.log(1+(n-dfs[word]+.5)/(dfs[word]+.5))*
                        counts[word]*2.2/(counts[word]+1.2*(.25+.75*length/avg)) for word in matched)
            if query.casefold() in row['title'].casefold():
                score += 1
            span = self.span(row, query, matched)
            hits.append({**self.reference(row, time_status, aliases),
                         'retrieval_score': score, 'matched_tokens': matched, 'citation': span})
        hits.sort(key=lambda x: (-x['retrieval_score'], x['item_id']))
        result = {'library': library, 'query': query, 'target_etf': scope['etf'],
                  'platform_filter': platform, 'source_filter': source, 'result_limit': limit,
                  'include_unknown_time': include_unknown_time,
                  'as_of': scope['as_of'], 'method_as_of': scope['method_as_of'],
                  'effective_library_cutoff': cutoff, 'index_version': VERSION,
                  'index_payload_hash': self.manifest['payload_hash'],
                  'eligible_unique_items': n, 'duplicate_count': duplicates,
                  'matched_unique_items': len(hits), 'returned': min(limit, len(hits)),
                  'excluded': excluded, 'items': hits[:limit],
                  'complete_daily_panel': False, 'metric_eligible': False,
                  'ranking_scope': 'Only metadata/time-eligible unique items; future items excluded before IDF/ranking',
                  'retrieval_score_is': 'lexical ranking score;not narrative/sentiment/probability metric',
                  'semantic_relevance_evaluated': False}
        result['snapshot_id'] = digest(canonical({k: v for k, v in result.items() if k != 'snapshot_id'}))
        return result

    @staticmethod
    def reference(row, time_status, aliases):
        result = {k: row[k] for k in ('item_id','library','kind','title','platform','source_id','origin_source',
                                    'url','body_hash','available_at','published_at','etf_tags','etf_link_basis',
                                    'provenance','review_status')} | {'time_status': time_status,
                                    'duplicate_item_ids': aliases, 'metric_eligible': False}
        d=row.get('document') or {}
        if d.get('extraction_scope')=='captured_provider_text_development':
            result.update(body_complete=False,formal_quote_eligible=False,
                development_excerpt_allowed=True,extraction_scope=d['extraction_scope'],
                evidence_scope_warning='Exact captured provider text field only; no full-body/media/article completeness certification')
        return result

    @staticmethod
    def span(row, query, matched):
        body = row['body']; folded = body.casefold()
        # Compute offsets on original Unicode text, never on a normalized copy.
        # Regex IGNORECASE preserves original spans even when casefold expands a character.
        hit = re.search(re.escape(query.strip()), body, re.IGNORECASE)
        if hit is None:
            hit = next((m for word in matched if (m := re.search(re.escape(word), body, re.IGNORECASE))), None)
        pos = hit.start() if hit else 0
        start = max(0, pos-80); end = min(len(body), start+420)
        return {'quote': body[start:end], 'start': start, 'end': end,
                'offset_unit': 'Python Unicode code points', 'body_hash': row['body_hash'],
                'quote_kind': row['kind'] if row['kind']=='captured_provider_field_development' else 'original_captured_body' if row['library']=='evidence' else row['kind'],
                'original_paper_quote': False if row['library']=='methods' else None}

    def get_passage(self, item_id, body_hash, start, end, library, scope, include_unknown_time=False):
        if not isinstance(item_id, str) or not isinstance(body_hash, str) or type(start) is not int or type(end) is not int:
            raise ValueError('Explicit item/hash and integer offsets required')
        row = self._items.get(item_id)
        if row is None or row['library'] != library or row['body_hash'] != body_hash:
            raise ValueError('Unknown item or changed body version')
        if type(include_unknown_time) is not bool:
            raise ValueError('Invalid quarantine flag')
        # A duplicate ID can be fetched if its own version is eligible; never use
        # dedup representative eligibility to grant access to a future copy.
        cutoff = scope['as_of'] if library == 'evidence' else scope['method_as_of']
        if scope['etf'] not in ETFS or scope['etf'] not in row['etf_tags']:
            raise ValueError('Item outside ETF candidate scope')
        if library=='evidence':
            ok, reason = eligible_at(row['document'],cutoff,include_unknown_time)
        else:
            ok = parse_aware(row['available_at']) <= parse_aware(cutoff); reason='method_snapshot_available'
        if not ok:
            raise ValueError('Item unavailable at library cutoff')
        if not 0 <= start < end <= len(row['body']) or end-start > 1200:
            raise ValueError('Valid passage of at most 1200 Unicode characters required')
        return {**self.reference(row,reason,[]), 'as_of': scope['as_of'],
                'method_as_of': scope['method_as_of'], 'effective_library_cutoff': cutoff,
                'citation': {'quote':row['body'][start:end],'start':start,'end':end,'body_hash':body_hash,
                             'offset_unit':'Python Unicode code points',
                             'quote_kind':row['kind'] if row['kind']=='captured_provider_field_development' else 'original_captured_body' if library=='evidence' else row['kind']}}


def build_index(project_root, workspace_root, destination, built_at=None):
    project_root=Path(project_root); workspace_root=Path(workspace_root)
    built_at = built_at or datetime.now(timezone.utc).isoformat()
    parse_aware(built_at)
    corpus_path=project_root/'data/text/documents.jsonl'
    docs=load_corpus(corpus_path)
    research=project_root/'research'
    state=json.loads((research/'coverage_status.json').read_text(encoding='utf-8-sig'))
    bundle_path=workspace_root/state['current_scoped_accepted_notes']
    bundle=json.loads(bundle_path.read_text(encoding='utf-8-sig'))
    handoff_path=workspace_root/state['current_unified_handoff_index']
    handoff=json.loads(handoff_path.read_text(encoding='utf-8-sig'))
    book_path=workspace_root/handoff['handbook']['path']; book=book_path.read_text(encoding='utf-8')
    if hashlib.sha256(book_path.read_bytes()).hexdigest()!=handoff['handbook']['sha256']:
        raise ValueError('Handbook differs from reviewed handoff reference')
    input_hashes={str(p.relative_to(workspace_root)):hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in [corpus_path,bundle_path,handoff_path,book_path]}
    if Path(destination).exists():
        existing=RetrievalStore(destination)
        if existing.manifest['input_hashes']==input_hashes:
            # Rebuilding unchanged inputs must not move first method availability
            # or invalidate previously exported demonstrations.
            return existing.manifest
    items=[]
    for d in docs.values():
        tags=['159995.SZ']; basis={'159995.SZ':'candidate_semiconductor_dataset_not_validated_exposure'}
        if re.search(r'510300|沪深300',d['title']+'\n'+d['body']):
            tags.append('510300.SH');basis['510300.SH']='observed_identifier_or_name_mention_not_validated_exposure'
        items.append({'item_id':d['doc_id'],'library':'evidence','kind':'captured_text','title':d['title'],
                      'platform':d['platform'],'source_id':d['source_id'],'origin_source':d['origin_source'],
                      'url':d['url'],'body':d['body'],'body_hash':d['body_hash'],'dedup_hash':d['dedup_hash'],
                      'available_at':d['available_at'],'published_at':d['published_at'],'etf_tags':tags,
                      'etf_link_basis':basis,'search_tags':'','review_status':'unvalidated_text_semantics',
                      'metric_eligible':False,'document':d,
                      'provenance':{'corpus_path':str(corpus_path.relative_to(workspace_root)),
                                    'availability_basis':d['availability_basis'],'source_snapshot':d['source_snapshot']}})
    names={s['citekey']:s['title'] for s in json.loads((research/'source_manifest.json').read_text(encoding='utf-8-sig'))}
    tags_by_claim={}
    for aspect in handoff['aspects']:
        for cid in aspect['accepted_A_source_claim_ids']:
            tags_by_claim.setdefault(cid,[]).append(aspect['aspect_zh'])
    checked={}
    for note in bundle['notes']:
        if note['status']!='accepted' or note['source_level']!='A':
            raise ValueError('Unaccepted note cannot enter method library')
        source=workspace_root/note['actual_source_path']
        if str(source) not in checked:
            checked[str(source)]=hashlib.sha256(source.read_bytes()).hexdigest()
        if checked[str(source)]!=note['source_sha256']:
            raise ValueError('Reviewed source bytes changed')
        cid=note['claim_id']
        body='SOURCE CLAIM（已复核用途摘要，非论文逐字引文）\n'+str(note['SOURCE CLAIM'])+'\n用途范围\n'+str(note['accepted_scope'])+'\nOUR INFERENCE（项目改造）\n'+json.dumps(note['OUR INFERENCE'],ensure_ascii=False)+'\n范围限定\n'+json.dumps(note.get('review_qualifiers'),ensure_ascii=False)
        specific=note['citekey'] in {'CNI980017Methodology','ChinaAMC159995Interim2026','ChinaAMC159995ProductSummary'}
        items.append({'item_id':'method:'+cid,'library':'methods','kind':'reviewed_source_note_card',
                      'title':names[note['citekey']]+' — '+cid,'platform':'methods','source_id':note['citekey'],
                      'origin_source':note['source_version_id'],'url':None,'body':body,'body_hash':digest(body),
                      'dedup_hash':digest(body),'available_at':built_at,'published_at':None,
                      'etf_tags':['159995.SZ'] if specific else sorted(ETFS),
                      'etf_link_basis':'reviewed_method_scope_not_economic_exposure',
                      'search_tags':' '.join(tags_by_claim.get(cid,[])), 'metric_eligible':False,
                      'review_status':'accepted_A_for_stated_scope_Codex_not_human',
                      'provenance':{'note_id':note['note_id'],'claim_id':cid,'note_bundle':str(bundle_path.relative_to(workspace_root)),
                                    'actual_source_path':note['actual_source_path'],'source_sha256':note['source_sha256'],
                                    'pdf_pages':note['pdf_pages'],'section':note['section'],
                                    'accepted_scope':note['accepted_scope'],'human_accepted':False,
                                    'availability_basis':'new_local_method_index_capture_not_original_publication'}})
    for match in re.finditer(r'(?m)^(H\d\d) ([^\n]+)\n',book):
        start=match.start();next_match=re.search(r'(?m)^H\d\d ',book[match.end():]);end=match.end()+next_match.start() if next_match else len(book)
        body=book[start:end].rstrip()
        items.append({'item_id':'rule:'+match.group(1),'library':'methods','kind':'project_rule',
                      'title':match.group(2),'platform':'methods','source_id':'project_handbook',
                      'origin_source':handoff['version'],'url':None,'body':body,'body_hash':digest(body),
                      'dedup_hash':digest(body),'available_at':built_at,'published_at':None,'etf_tags':sorted(ETFS),
                      'etf_link_basis':'project_method_scope_not_exposure','search_tags':match.group(2),
                      'review_status':'project_inference_not_original_paper_claim','metric_eligible':False,
                      'provenance':{'book_path':handoff['handbook']['path'],'book_sha256':handoff['handbook']['sha256'],
                                    'book_start':start,'book_end':start+len(body),'claim_class':'OUR INFERENCE',
                                    'availability_basis':'new_local_method_index_capture'}})
    metadata={'built_at':built_at,'news_dataset_id':next(iter(docs.values()))['dataset_id'],
              'input_hashes':input_hashes,
              'news_capture_policy':'Original first-capture availability retained;not historical publication certificate',
              'method_capture_policy':'All method cards available from this build;method cutoff separate from evidence cutoff',
              'platform_counts':dict(Counter(d['platform'] for d in docs.values())),
              'source_materials_byte_verified':len(checked),
              'method_quotes_are':'Review note cards/project rules;source PDF anchors are references,not verbatim paper quotes'}
    return write_snapshot(destination,items,metadata)
