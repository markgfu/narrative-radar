"""Verified, host-captured topic batches; read-only, never an acquisition trigger."""
from hashlib import sha256
import json
from pathlib import Path
import re


def digest(raw):
    return sha256(raw).hexdigest()


def read_batches(root, watch_id):
    root = Path(root).resolve()
    documents, scopes, gaps = [], [], []
    for path in sorted((root / '.private-social').glob('topic-collection-20*-v*/manifest.json')):
        if not re.fullmatch(r'topic-collection-\d{8}-v\d{2}', path.parent.name):
            continue
        try:
            if path.stat().st_size > 200_000:
                raise ValueError('Oversized topic manifest')
            manifest = json.loads(path.read_text(encoding='utf-8'))
            if manifest['watch_id'] != watch_id:
                continue
            base = path.parent.resolve()
            names = [r['file'] for r in manifest['verified_files']]
            if names.count('plan.json') != 1 or names.count('documents.json') != 1 or len(names) != len(set(names)) or len(names) > 100:
                raise ValueError('Required unique topic receipts missing')
            for receipt in manifest['verified_files']:
                name = receipt['file']
                if not re.fullmatch(r'(?:plan\.json|documents\.json|authority-raw/batch-[a-f0-9]{20}/raw/\d{3}\.raw|(?:x|xueqiu)-raw/responses/(?:\d{3}|[a-z0-9_-]{1,80})\.raw|primary-raw/\d{3}\.raw)', name):
                    raise ValueError('Unsupported saved topic file')
                target = (base / name).resolve()
                if not target.is_relative_to(base) or target.stat().st_size > 4_000_000:
                    raise ValueError('Invalid bounded topic capture')
                if digest(target.read_bytes()) != receipt['sha256']:
                    raise ValueError('Topic source receipt changed')
            plan = json.loads((base / 'plan.json').read_text(encoding='utf-8'))
            if plan['watch']['id'] != watch_id:
                raise ValueError('Topic definition identity mismatch')
            collection = plan['collection_list']
            snapshot = {k: v for k, v in collection.items() if k != 'snapshot_sha256'}
            canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
            if digest(canonical.encode()) != collection['snapshot_sha256']:
                raise ValueError('Frozen collection version changed')
            rows = json.loads((base / 'documents.json').read_text(encoding='utf-8'))
            if not isinstance(rows, list) or len(rows) > 120:
                raise ValueError('Oversized topic text list')
            known_hashes = {r['sha256'] for r in manifest['verified_files']}
            for row in rows:
                if not isinstance(row.get('body'), str) or digest(row['body'].encode()) != row['body_hash'] or row['raw_sha256'] not in known_hashes:
                    raise ValueError('Topic document source proof mismatch')
                if row['available_at'] != manifest['finalized_at']:
                    raise ValueError('Topic intake availability changed')
            documents.extend(rows)
            scopes.append({'kind': 'saved_topic_collection', 'batch_id': manifest['id'],
                           'watch_id': watch_id, 'definition_revision': plan['watch']['revision'],
                           'collection_list': collection, 'documents': len(rows),
                           'source_statuses': manifest['source_statuses'],
                           'snapshot_sha256': digest((base / 'documents.json').read_bytes()),
                           'finalized_at': manifest['finalized_at'], 'historical_material_is_retrospective': True})
            gaps.extend(manifest.get('gaps', []))
        except (OSError, ValueError, KeyError, TypeError):
            gaps.append({'batch': path.parent.name, 'gaps': ['专题批次原文或来源校验失败，未作为无讨论。']})
    return documents, scopes, gaps
