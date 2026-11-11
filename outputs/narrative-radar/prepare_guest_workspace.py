"""Prepare a separate writable demo from an explicit public-data allowlist.

Dry-run is the default.  No credential/session file is copied.  SQLite backup
reads production databases consistently; no live database is linked or moved.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
WATCH_ID = 'topic-1e09ffafc0fe4b71b98fda9b'
PUBLIC_DIRS = (
    'data/market_context',
    '.private-social/etf-live',
    '.private-social/etf-onboarding-profile-v14',
    '.private-social/etf-news-holdings-v1',
    '.private-social/sector-news/runs',
    '.private-social/ai-labor-expanded',
    '.private-social/ai-labor-repair',
    '.private-social/ai-labor-daily',
    '.private-social/ai-labor-history',
    '.private-social/ai-labor-direction',
    '.private-social/ai-labor-supplement',
    'artifacts/research-20261015-ai-work-repair-v03',
    'artifacts/research-20261015-ai-work-review-v01',
)
PUBLIC_DATABASES = (
    '.private-social/sector-news/news.sqlite',
    '.private-social/sector-news/runs.sqlite',
    '.private-social/sector-news/briefs.sqlite',
    '.private-social/etf-monitor/monitor.sqlite',
)
PUBLIC_FILES = (
    'research/etf_literature_audit_20261014_v12.json',
    'research/etf_analytics_method_v1.json',
)
REJECT_NAMES = {'.env.local', '.env', 'social.local.json', 'x.session.local.json',
                'weibo.local.json', 'werss.local.json'}


def digest(raw):
    return sha256(raw).hexdigest()


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def verify_guest_retrieval(documents, scope, index_path):
    """Use the actual Harness tool constructor, including identity gates."""
    from backend.retrieval.tools import ResearchTools
    return ResearchTools(documents, scope, 'guest-prepare-preflight', index_path)


def initialize_guest_profile(target, *, runner=None, runtime_path=None):
    """Build a fresh official sdk-minimal profile; never copy author sessions."""
    target = Path(target).resolve()
    if target.name != 'workspace' or '.private-share' not in target.parts:
        raise ValueError('Harness profile requires the isolated demo root')
    if runtime_path is None:
        from deepseek_harness_runtime import bundled_runtime_path
        runtime_path = bundled_runtime_path()
    home = target / '.harness-home'
    result = (runner or subprocess.run)(
        [str(runtime_path), '--profile', 'narrative-radar', '--from-default-profile', 'sdk-minimal', '--dump-default-config'],
        env=dict(os.environ, DSH_HOME=str(home), DSH_TELEMETRY_MODE='DISABLED'),
        cwd=target, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
    if result.returncode:
        (target.parent / 'harness-profile-bootstrap.stderr.log').write_bytes(result.stderr)
        raise ValueError('Official minimal Harness profile initialization failed')
    profile = home / 'profiles/narrative-radar'
    package = json.loads((profile / 'package.json').read_text(encoding='utf8'))
    if package.get('dsh', {}).get('profile', {}).get('bundles') != ['@deepseek-ai/dsh-sdk-minimal']:
        raise ValueError('Unexpected Harness profile bundle')
    names = ('package.json', 'cordis.yml', 'cordis.patch.yml', 'pnpm-workspace.yaml')
    files = {name: digest((profile / name).read_bytes()) for name in names}
    return {'profile': 'narrative-radar', 'bundles': ['@deepseek-ai/dsh-sdk-minimal'],
            'profile_files': files, 'author_sessions_copied': False,
            'author_configuration_copied': False, 'model_calls': 0}


def sqlite_backup(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as old:
        with closing(sqlite3.connect(target)) as new:
            old.backup(new)


def allowed_file(path):
    return (path.is_file() and not path.is_symlink() and path.name not in REJECT_NAMES
            and not path.name.endswith(('.local.json', '-wal', '-shm', '.pyc'))
            and '__pycache__' not in path.parts and 'node_modules' not in path.parts)


def copy_plan(source):
    result = set()
    for directory in ['backend', 'frontend', 'harness']:
        for path in (source / directory).rglob('*'):
            if allowed_file(path) and path.suffix in {'.py', '.mjs', '.js', '.json', '.html', '.css', '.yml', '.yaml', '.txt'}:
                result.add(path.relative_to(source).as_posix())
    result.update(p.name for p in source.glob('*.py') if p.name not in {
        'prepare_guest_workspace.py', 'launch_guest_workspace.py', 'guest_share_server.py', 'guest_model_relay.py'})
    for path in (source / 'config').glob('*.json'):
        if allowed_file(path):
            result.add(path.relative_to(source).as_posix())
    for rel in PUBLIC_DIRS:
        for path in (source / rel).rglob('*'):
            if allowed_file(path):
                result.add(path.relative_to(source).as_posix())
    for rel in PUBLIC_FILES:
        if (source / rel).is_file():
            result.add(rel)
    for path in (source / 'research/metric_evidence_cards_v2').glob('*.json'):
        result.add(path.relative_to(source).as_posix())
    # No entire subscription raw directory: only captures referenced by the one
    # public sample source are selected later from a consistent DB backup.
    return sorted(result)


def _rewrite_exact(path, old, new):
    text = path.read_text(encoding='utf8')
    if old not in text:
        raise ValueError('Copied component contract changed: ' + path.name)
    path.write_text(text.replace(old, new), encoding='utf8')


def isolate_copied_paths(source, target):
    """Rebase executable paths without editing hash-bound source receipts."""
    source, target = Path(source).resolve(), Path(target).resolve()
    with closing(sqlite3.connect(target / '.private-social/sector-news/news.sqlite')) as db:
        row = db.execute('SELECT workbook_blob,workbook_sha256 FROM sector_source_imports ORDER BY rowid DESC LIMIT 1').fetchone()
    if row and digest(row[0]) == row[1]:
        workbook = target / 'config/public-source-registry.xlsx'
        workbook.write_bytes(row[0])
    _rewrite_exact(target / 'backend/product/sector_news_plan.py',
                   'DEFAULT_SOURCE = Path("C:/Users/duoran/.codex/.chatgpt-projects/g-p-6ad02831cee88191b3cd0ed40c937d7d/newsroom/data/source_registry.xlsx")',
                   "DEFAULT_SOURCE = Path(__file__).resolve().parents[2] / 'config/public-source-registry.xlsx'")
    _rewrite_exact(target / 'backend/product/etf_onboarding.py',
                   'interpreter = self.root / (".venv-x" if group == "x" else ".venv-data") / "Scripts" / "python.exe"',
                   'interpreter = Path(' + repr(str(source)) + ') / (".venv-x" if group == "x" else ".venv-data") / "Scripts" / "python.exe"')
    _rewrite_exact(target / 'backend/collection/sources.py',
                   "str(root/'.venv-data/Scripts/python.exe')",
                   'str(Path(' + repr(str(source / '.venv-data/Scripts/python.exe')) + '))')
    # These historical absolute metadata fields are immutable and stay hashed.
    # Only the copied host resolves them against its own allowlisted data root.
    module = '''"""Resolve historical public-capture metadata only inside this demo."""\nimport json\nfrom pathlib import Path\n\ndef captured_path(value, root):\n    root = Path(root).resolve()\n    source = Path(json.loads((root / 'config/guest-source-layout.json').read_text(encoding='utf8'))['source_root'])\n    value = Path(value).resolve()\n    if value.is_relative_to(source):\n        relative = value.relative_to(source)\n        if relative.parts[:2] not in {(\'.private-social\', \'ai-labor-daily\'), (\'.private-social\', \'ai-labor-expanded\'), (\'.private-social\', \'ai-labor-supplement\'), (\'.private-social\', \'ai-labor-repair\')}:\n            raise ValueError('Historical capture path is outside public demo inputs')\n        value = (root / relative).resolve()\n    if not value.is_relative_to(root):\n        raise ValueError('Demo capture cannot leave its isolated root')\n    return value\n'''
    (target / 'backend/guest_paths.py').write_text(module, encoding='utf8')
    (target / 'config/guest-source-layout.json').write_text(pack({'source_root': str(source)}), encoding='utf8')
    for rel, replacements in {
        'backend/product/ai_labor_direction.py': [("Path(result['private_run_dir'])", "captured_path(result['private_run_dir'],self.root)")],
        'backend/collection/ai_labor_supplement.py': [("Path(parent[\"private_run_dir\"])", "captured_path(parent[\"private_run_dir\"],root)"),
                                                    ('Path(result.get("private_run_dir", "")).resolve()', 'captured_path(result.get("private_run_dir", ""),root)')],
        'backend/collection/ai_labor_repair.py': [("Path(parent['private_run_dir'])", "captured_path(parent['private_run_dir'],root)")],
    }.items():
        path = target / rel
        for old, new in replacements:
            _rewrite_exact(path, old, new)
        path.write_text('from backend.guest_paths import captured_path\n' + path.read_text(encoding='utf8'), encoding='utf8')


def prepare(source, target, *, execute=False):
    source, target = Path(source).resolve(), Path(target).resolve()
    managed = source / '.private-share'
    if target == source or not target.is_relative_to(managed) or target.name != 'workspace':
        raise ValueError('Demo target must be a workspace below .private-share')
    files = copy_plan(source)
    plan = {'schema_version': 'guest-workspace-plan-v1', 'files': files,
            'public_databases': list(PUBLIC_DATABASES), 'sqlite_copy_method': 'sqlite_backup',
            'private_stores': 'new_empty_knowledge_notes_agent_actions_studies_accounts',
            'source_network_requests': 0, 'model_calls': 0,
            'planned_file_bytes': sum((source / p).stat().st_size for p in files)}
    target.parent.mkdir(parents=True, exist_ok=True)
    (target.parent / 'workspace-dry-run.json').write_text(pack(plan), encoding='utf8')
    if not execute:
        return plan
    if target.exists():
        raise ValueError('Refuse to replace an existing demo workspace')
    target.mkdir()
    copied = []
    for relative in files:
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / relative, destination)
        copied.append({'relative_path': relative, 'sha256': digest(destination.read_bytes()),
                       'bytes': destination.stat().st_size})
    for relative in PUBLIC_DATABASES:
        original = source / relative
        if original.is_file():
            sqlite_backup(original, target / relative)

    # Build a public-only corpus/index.  Original body/hash/time fields are
    # unchanged; a new manifest and dataset identify this distinct sample.
    with closing(sqlite3.connect((source / '.private-social/product-v1/catalog.sqlite').as_uri() + '?mode=ro', uri=True)) as db:
        binding = json.loads(db.execute("SELECT payload FROM metadata WHERE key='product_binding'").fetchone()[0])
    original_docs = [json.loads(line) for line in (source / binding['corpus']).read_text(encoding='utf8').splitlines()]
    documents = [d for d in original_docs if d.get('platform') == 'news']
    if not documents:
        raise ValueError('No public news corpus selected')
    corpus = target / '.private-social/unified-development-20261013-v01'
    corpus.mkdir(parents=True, exist_ok=True)
    (corpus / 'documents.jsonl').write_text('\n'.join(pack(d) for d in documents) + '\n', encoding='utf8')
    from backend.retrieval.store import write_snapshot, RetrievalStore
    with closing(sqlite3.connect((source / binding['index']).as_uri() + '?mode=ro', uri=True)) as db:
        items = [json.loads(row[0]) for row in db.execute('SELECT payload FROM items')]
    names = {d['doc_id'] for d in documents}
    items = [i for i in items if i['library'] == 'methods' or i.get('document', {}).get('doc_id') in names]
    original_manifest = RetrievalStore(source / binding['index']).manifest
    manifest = write_snapshot(corpus / 'knowledge.sqlite', items,
                              {**original_manifest, 'dataset_id': 'guest-public-news-20261019-v62',
                               'news_dataset_id': 'guest-public-news-20261019-v62',
                               'platform_counts': {'news': len(documents)}})
    scope = json.loads((source / binding['scope']).read_text(encoding='utf8'))
    scope.update(dataset_id='guest-public-news-20261019-v62', index_payload_hash=manifest['payload_hash'])
    (corpus / 'scope.json').write_text(pack(scope), encoding='utf8')
    # API read success alone does not certify a model's retrieval runtime.  Its
    # exact constructor must also accept this new isolated dataset/index pair.
    verify_guest_retrieval({d['doc_id']: d for d in documents}, scope, corpus / 'knowledge.sqlite')
    from backend.narratives.store import NarrativeStore
    catalog = target / '.private-social/product-v1/catalog.sqlite'
    NarrativeStore(catalog, {d['doc_id']: d for d in documents}, scope)
    new_binding = {k: str((corpus / name).relative_to(target)) for k, name in (
        ('corpus', 'documents.jsonl'), ('scope', 'scope.json'), ('index', 'knowledge.sqlite'))}
    new_binding.update(hashes={k: digest((target / p).read_bytes()) for k, p in new_binding.items()}, dataset_id=scope['dataset_id'])
    with closing(sqlite3.connect(catalog)) as db:
        db.execute("INSERT OR REPLACE INTO metadata VALUES('product_binding',?)", (pack(new_binding),))
        db.commit()
    # bootstrap requires this legacy fallback file even with an active binding.
    sqlite_backup(catalog, target / '.private-social/x-review-20261013-v01/candidate_queue.sqlite')

    # An explicit public podcast sample, never arbitrary author subscriptions.
    subs_original = source / '.private-subscriptions/subscriptions.sqlite'
    subs_target = target / '.private-subscriptions/subscriptions.sqlite'
    sqlite_backup(subs_original, subs_target)
    with closing(sqlite3.connect(subs_target)) as db:
        public_sources = [sid for sid, raw in db.execute('SELECT id,payload FROM sources')
                          if json.loads(raw).get('name') == '声动早咖啡'
                          and json.loads(raw).get('feed_url') == 'https://www.ximalaya.com/album/51076156.xml']
        if len(public_sources) != 1:
            raise ValueError('Public podcast sample identity is ambiguous')
        sid = public_sources[0]
        db.execute('DELETE FROM sources WHERE id<>?', (sid,))
        db.execute('DELETE FROM versions WHERE item_id NOT IN (SELECT id FROM items WHERE source_id=?)', (sid,))
        db.execute('DELETE FROM items WHERE source_id<>?', (sid,))
        for table in ('reads', 'source_events', 'rss_check_state'):
            db.execute(f'DELETE FROM {table} WHERE source_id<>?', (sid,))
        reads = [json.loads(row[0]) for row in db.execute('SELECT payload FROM reads WHERE source_id=?', (sid,))]
        db.commit()
        db.execute('VACUUM')
    captures = {r['capture_id']: r['feed_sha256'] for r in reads if r.get('status') == 'ok' and r.get('capture_id')}
    for capture_id, expected in captures.items():
        if len(capture_id) != 32 or not all(c in '0123456789abcdef' for c in capture_id):
            raise ValueError('Unexpected public feed capture identity')
        path = source / '.private-subscriptions/raw' / (capture_id + '.xml')
        if digest(path.read_bytes()) != expected:
            raise ValueError('Public RSS capture hash mismatch')
        destination = target / '.private-subscriptions/raw' / path.name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)

    # Preserve the reviewed method bytes exactly.  Only the demo's copied code
    # maps registered old file locations to the identical isolated PDF bytes.
    method_map = {}
    registries = [json.loads((source / 'config/metric_evidence_v1.json').read_text(encoding='utf8')),
                  json.loads((source / 'research/etf_analytics_method_v1.json').read_text(encoding='utf8'))]
    methods = list(registries[0]['sources'].values()) + registries[1]['sources']
    for item in methods:
        name = item.get('path') or item.get('local_path')
        path = Path(name)
        path = path if path.is_absolute() else source / path
        raw = path.read_bytes()
        if digest(raw) != item['sha256']:
            raise ValueError('Public method source SHA mismatch')
        relative = '.public-methods/' + item['sha256'] + path.suffix
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
        method_map[name] = relative
    (target / 'config/guest-method-paths.json').write_text(pack(method_map), encoding='utf8')
    _rewrite_exact(target / 'backend/product/metric_evidence.py',
                   "path = Path(path)\n        return path if path.is_absolute() else self.root / path",
                   "mapped = json.loads((self.root / 'config/guest-method-paths.json').read_text(encoding='utf8')).get(path)\n        path = Path(mapped or path)\n        return path if path.is_absolute() else self.root / path")
    _rewrite_exact(target / 'backend/product/etf_analytics_service.py',
                   "evidence = Path(source['local_path'])",
                   "mapped = json.loads((Path(root) / 'config/guest-method-paths.json').read_text(encoding='utf8')).get(source['local_path'])\n            evidence = Path(mapped or source['local_path'])")

    # Exact loopback relay contracts only; the real official key stays with the
    # parent's relay.  The placeholder is replaced by the parent before launch.
    _rewrite_exact(target / 'harness/run_qa.py', "!= 'https://api.deepseek.com'", "!= 'http://127.0.0.1:8789'")
    _rewrite_exact(target / 'backend/adapters/deepseek_web.py', "https://api.deepseek.com", "http://127.0.0.1:8789")
    _rewrite_exact(target / 'backend/product/sector_news_jobs.py', "https://api.deepseek.com", "http://127.0.0.1:8789")
    isolate_copied_paths(source, target)
    (target / 'harness/.env.local').write_text('DEEPSEEK_API_KEY=GUEST_RELAY_PLACEHOLDER\nDEEPSEEK_BASE_URL=http://127.0.0.1:8789\nDEEPSEEK_MODEL=deepseek-flash\nDEEPSEEK_WEB_ENABLED=true\n', encoding='utf8')
    harness_profile = initialize_guest_profile(target)

    # Seed only the public observation definition, not private notes, seeds,
    # links, review reasons, source scans, knowledge or model/action histories.
    with closing(sqlite3.connect((source / '.private-social/narrative-tracking/tracking.sqlite').as_uri() + '?mode=ro', uri=True)) as db:
        watch = json.loads(db.execute('SELECT payload FROM watches WHERE id=?', (WATCH_ID,)).fetchone()[0])
    (target / 'config/guest-public-watch.json').write_text(pack(watch), encoding='utf8')
    shutil.copyfile(source / 'launch_guest_workspace.py', target / 'launch_guest_workspace.py')
    result = {**plan, 'executed': True, 'copied_files': len(copied),
              'public_corpus_news_documents': len(documents), 'public_retrieval_items': len(items),
              'public_podcast_sources': 1, 'rss_raw_captures': len(captures),
              'production_secrets_copied': False, 'source_network_requests': 0, 'model_calls': 0,
              'harness_profile': harness_profile,
              'final_files': sum(p.is_file() for p in target.rglob('*')),
              'final_bytes': sum(p.stat().st_size for p in target.rglob('*') if p.is_file()),
              'public_copy_manifest': copied}
    (target.parent / 'workspace-prepared.json').write_text(pack(result), encoding='utf8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--target', type=Path, required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    result = prepare(ROOT, args.target, execute=args.execute)
    print(pack({k: v for k, v in result.items() if k not in {'files', 'public_copy_manifest'}}))
