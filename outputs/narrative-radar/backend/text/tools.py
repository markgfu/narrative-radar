"""Read-only tool service scoped by a server-owned snapshot and session."""
import hashlib
import json
from collections import Counter
from backend.domain.schemas import parse_aware
from backend.text.corpus import eligible_at


class TextTools:
    def __init__(self, documents, scope, session_id, max_calls=6):
        if not session_id or type(max_calls) is not int or not 1 <= max_calls <= 6:
            raise ValueError('Explicit session and bounded call budget required')
        parse_aware(scope['as_of'])
        self.documents = json.loads(json.dumps(documents))
        self._scope = json.loads(json.dumps(scope))
        self.session_id = session_id
        self.max_calls = max_calls
        self.calls = 0
        self.audit = []
        self.scope_hash = hashlib.sha256(json.dumps(self._scope, sort_keys=True).encode()).hexdigest()

    def search_documents(self, query, platform='all', limit=5, include_unknown_time=False):
        if not isinstance(query, str) or not query.strip() or len(query) > 100:
            raise ValueError('Nonempty literal query required, at most 100 characters')
        if platform not in {'all', 'news', 'xueqiu', 'weibo', 'xiaohongshu', 'x'}:
            raise ValueError('Unsupported platform')
        if type(limit) is not int or not 1 <= limit <= 10 or type(include_unknown_time) is not bool:
            raise ValueError('Invalid result limit or time-quarantine flag')
        if self.calls >= self.max_calls:
            raise ValueError('Session tool-call budget exhausted')
        self.calls += 1
        exclusions = Counter(); candidates = []
        for doc in self.documents.values():
            if platform != 'all' and doc['platform'] != platform:
                continue
            if query.casefold() not in (doc['title'] + '\n' + doc['body']).casefold():
                continue
            ok, reason = eligible_at(doc, self._scope['as_of'], include_unknown_time)
            if not ok:
                exclusions[reason] += 1
                continue
            candidates.append((doc, reason))
        candidates.sort(key=lambda x: (parse_aware(x[0]['published_at'] or x[0]['ingested_at']), x[0]['doc_id']), reverse=True)
        unique = {}; duplicates = 0
        for doc, time_status in candidates:
            if doc['dedup_hash'] in unique:
                unique[doc['dedup_hash']]['duplicate_doc_ids'].append(doc['doc_id']); duplicates += 1
            else:
                unique[doc['dedup_hash']] = {**doc, 'time_status': time_status, 'duplicate_doc_ids': []}
        results = list(unique.values())[:limit]
        snapshot = hashlib.sha256(json.dumps({'scope_hash': self.scope_hash,
            'query': query, 'platform': platform, 'include_unknown_time': include_unknown_time,
            'versions': [(r['doc_id'], r['body_hash']) for r in results]}, sort_keys=True).encode()).hexdigest()
        result = {
            'tool': 'search_documents', 'session_id': self.session_id, 'request_id': self.session_id + ':' + str(self.calls),
            'dataset_id': self._scope['dataset_id'], 'target_etf': self._scope['etf'], 'benchmark': self._scope['benchmark'],
            'as_of': self._scope['as_of'], 'scope_hash': self.scope_hash, 'snapshot_id': snapshot,
            'query': query, 'platform': platform, 'include_unknown_time': include_unknown_time,
            'matched_before_dedup': len(candidates), 'matched_unique': len(unique), 'duplicate_count': duplicates,
            'returned': len(results), 'result_limit_applied': len(unique) > limit, 'excluded': dict(exclusions),
            'dedup_method': 'unicode_whitespace_removed_hash_not_semantic_dedup',
            'sample_is_complete_panel': False, 'metric_eligible': False, 'documents': results,
        }
        self.audit.append({k: v for k, v in result.items() if k != 'documents'})
        return result
