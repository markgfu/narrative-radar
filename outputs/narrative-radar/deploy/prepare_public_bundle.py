"""Package a clean, Linux-compatible public deployment bundle (.tar.gz).

Enforces strict public-only allowlist isolation (never copies owner credentials,
personal knowledge libraries, private subscriptions, local social sessions, or
owner Harness home) and normalizes Windows paths to POSIX so the bundle boots
cleanly on Ubuntu 24.04 Linux.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
import shutil
import sqlite3
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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
    'requirements-workbench.txt',
    'harness/requirements.lock',
)
DEPLOY_FILES = (
    'deploy/public_web_gateway.py',
    'deploy/public_model_relay.py',
    'deploy/launch_public_workspace.py',
    'deploy/setup_ubuntu.sh',
    'deploy/nginx-narrative-radar.conf',
    'deploy/README_DEPLOY.md',
    'deploy/web/index.html',
    'deploy/web/web-theme.css',
    'deploy/web/theme-boot.js',
    'deploy/web/dsh-web-bundle.js',
)
REJECT_NAMES = {
    '.env.local', '.env', 'social.local.json', 'x.session.local.json',
    'weibo.local.json', 'werss.local.json', 'x.local.json',
}

CROSS_PLATFORM_GUEST_PATHS = '''"""Resolve historical public-capture metadata cross-platform inside this public workspace."""
import json
from pathlib import Path, PureWindowsPath

ALLOWED_PREFIXES = {
    ('.private-social', 'ai-labor-daily'),
    ('.private-social', 'ai-labor-expanded'),
    ('.private-social', 'ai-labor-supplement'),
    ('.private-social', 'ai-labor-repair'),
}


def _norm_parts(text: str) -> tuple[str, ...]:
    cleaned = str(text).replace('\\\\', '/')
    if len(cleaned) >= 2 and cleaned[1] == ':':
        return tuple(p for p in PureWindowsPath(str(text)).parts if p not in ('', '/', '\\\\'))
    return tuple(p for p in Path(cleaned).parts if p not in ('', '/'))


def captured_path(value, root):
    root = Path(root).resolve()
    layout = json.loads((root / 'config/guest-source-layout.json').read_text(encoding='utf8'))
    source_parts = tuple(p.lower() for p in _norm_parts(layout['source_root']))
    raw_parts = _norm_parts(str(value))
    lower_parts = tuple(p.lower() for p in raw_parts)
    if len(raw_parts) > len(source_parts) and lower_parts[:len(source_parts)] == source_parts:
        rel_parts = raw_parts[len(source_parts):]
        if rel_parts[:2] not in ALLOWED_PREFIXES:
            raise ValueError('Historical capture path is outside public inputs')
        resolved = root.joinpath(*rel_parts).resolve()
    else:
        resolved = Path(str(value)).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError('Public capture cannot leave its isolated root')
    return resolved
'''


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def pack(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def sqlite_backup(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as old:
        with closing(sqlite3.connect(target)) as new:
            old.backup(new)


def allowed_file(path: Path) -> bool:
    return (
        path.is_file()
        and not path.is_symlink()
        and path.name not in REJECT_NAMES
        and not path.name.endswith(('.local.json', '-wal', '-shm', '.pyc'))
        and '__pycache__' not in path.parts
        and 'node_modules' not in path.parts
    )


def copy_plan(source: Path) -> list[str]:
    result: set[str] = set()
    for directory in ('backend', 'frontend', 'harness'):
        for path in (source / directory).rglob('*'):
            if allowed_file(path) and path.suffix in {'.py', '.mjs', '.js', '.json', '.html', '.css', '.yml', '.yaml', '.txt', '.lock'}:
                result.add(path.relative_to(source).as_posix())
    result.update(
        p.name for p in source.glob('*.py')
        if p.name not in {'prepare_guest_workspace.py', 'launch_guest_workspace.py', 'guest_share_server.py', 'guest_model_relay.py'}
    )
    for path in (source / 'config').glob('*.json'):
        if allowed_file(path):
            result.add(path.relative_to(source).as_posix())
    for rel in PUBLIC_DIRS:
        folder = source / rel
        if folder.is_dir():
            for path in folder.rglob('*'):
                if allowed_file(path):
                    result.add(path.relative_to(source).as_posix())
    for rel in (*PUBLIC_FILES, *DEPLOY_FILES):
        if (source / rel).is_file():
            result.add(rel)
    evidence_dir = source / 'research/metric_evidence_cards_v2'
    if evidence_dir.is_dir():
        for path in evidence_dir.glob('*.json'):
            if allowed_file(path):
                result.add(path.relative_to(source).as_posix())
    return sorted(result)


def _rewrite_exact(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding='utf8')
    if old not in text:
        raise ValueError('Copied component contract changed: ' + path.name)
    path.write_text(text.replace(old, new), encoding='utf8')


def isolate_linux_paths(source: Path, target: Path) -> None:
    """Rebase local Windows paths to Linux/POSIX-safe paths inside the bundle."""
    source, target = Path(source).resolve(), Path(target).resolve()
    news_db = target / '.private-social/sector-news/news.sqlite'
    if news_db.is_file():
        with closing(sqlite3.connect(news_db)) as db:
            row = db.execute('SELECT workbook_blob,workbook_sha256 FROM sector_source_imports ORDER BY rowid DESC LIMIT 1').fetchone()
        if row and digest(row[0]) == row[1]:
            workbook = target / 'config/public-source-registry.xlsx'
            workbook.write_bytes(row[0])
    _rewrite_exact(
        target / 'backend/product/sector_news_plan.py',
        'DEFAULT_SOURCE = Path("C:/Users/duoran/.codex/.chatgpt-projects/g-p-6ad02831cee88191b3cd0ed40c937d7d/newsroom/data/source_registry.xlsx")',
        "DEFAULT_SOURCE = Path(__file__).resolve().parents[2] / 'config/public-source-registry.xlsx'",
    )
    (target / 'backend/guest_paths.py').write_text(CROSS_PLATFORM_GUEST_PATHS, encoding='utf8')
    (target / 'config/guest-source-layout.json').write_text(pack({'source_root': str(source)}), encoding='utf8')
    for rel, replacements in {
        'backend/product/ai_labor_direction.py': [("Path(result['private_run_dir'])", "captured_path(result['private_run_dir'],self.root)")],
        'backend/collection/ai_labor_supplement.py': [
            ('Path(parent["private_run_dir"])', 'captured_path(parent["private_run_dir"],root)'),
            ('Path(result.get("private_run_dir", "")).resolve()', 'captured_path(result.get("private_run_dir", ""),root)'),
        ],
        'backend/collection/ai_labor_repair.py': [("Path(parent['private_run_dir'])", "captured_path(parent['private_run_dir'],root)")],
    }.items():
        path = target / rel
        for old, new in replacements:
            _rewrite_exact(path, old, new)
        path.write_text('from backend.guest_paths import captured_path\n' + path.read_text(encoding='utf8'), encoding='utf8')


def create_tarball(workspace_dir: Path, archive_path: Path) -> int:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = archive_path.with_suffix('.tmp.tar.gz')
    count = 0
    with tarfile.open(tmp, 'w:gz') as tar:
        for item in sorted(workspace_dir.rglob('*')):
            if item.is_file():
                rel = item.relative_to(workspace_dir).as_posix()
                info = tar.gettarinfo(str(item), arcname='narrative-radar/' + rel)
                info.uid = 0
                info.gid = 0
                info.uname = 'root'
                info.gname = 'root'
                if rel.endswith('.sh'):
                    info.mode = 0o755
                else:
                    info.mode = 0o644
                with item.open('rb') as stream:
                    tar.addfile(info, stream)
                count += 1
    tmp.replace(archive_path)
    return count


def prepare_bundle(source: Path, output_dir: Path, *, execute: bool = False) -> dict:
    source, output_dir = Path(source).resolve(), Path(output_dir).resolve()
    managed = source / '.private-share'
    if output_dir == source or not output_dir.is_relative_to(managed):
        raise ValueError('Public bundle output directory must be under .private-share')
    files = copy_plan(source)
    plan = {
        'schema_version': 'public-linux-bundle-v1',
        'files': files,
        'public_databases': list(PUBLIC_DATABASES),
        'sqlite_copy_method': 'sqlite_backup',
        'private_stores': 'excluded_fresh_public_only',
        'production_secrets_copied': False,
        'planned_file_count': len(files),
        'planned_file_bytes': sum((source / p).stat().st_size for p in files),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / 'bundle-dry-run.json').write_text(pack(plan), encoding='utf8')
    if not execute:
        return plan

    target = output_dir / 'workspace'
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)

    copied = []
    for relative in files:
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        raw = (source / relative).read_bytes()
        # Convert LF for shell scripts so Ubuntu executes them cleanly without CRLF errors.
        if relative.endswith('.sh'):
            raw = raw.replace(b'\r\n', b'\n')
        destination.write_bytes(raw)
        copied.append({'relative_path': relative, 'sha256': digest(raw), 'bytes': len(raw)})

    for relative in PUBLIC_DATABASES:
        original = source / relative
        if original.is_file():
            sqlite_backup(original, target / relative)

    # Build public-only news corpus/index with POSIX relative paths in product_binding.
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
    from backend.retrieval.tools import ResearchTools
    with closing(sqlite3.connect((source / binding['index']).as_uri() + '?mode=ro', uri=True)) as db:
        items = [json.loads(row[0]) for row in db.execute('SELECT payload FROM items')]
    names = {d['doc_id'] for d in documents}
    items = [i for i in items if i['library'] == 'methods' or i.get('document', {}).get('doc_id') in names]
    original_manifest = RetrievalStore(source / binding['index']).manifest
    manifest = write_snapshot(
        corpus / 'knowledge.sqlite',
        items,
        {
            **original_manifest,
            'dataset_id': 'public-news-web-20261124-v1',
            'news_dataset_id': 'public-news-web-20261124-v1',
            'platform_counts': {'news': len(documents)},
        },
    )
    scope = json.loads((source / binding['scope']).read_text(encoding='utf8'))
    scope.update(dataset_id='public-news-web-20261124-v1', index_payload_hash=manifest['payload_hash'])
    (corpus / 'scope.json').write_text(pack(scope), encoding='utf8')
    ResearchTools({d['doc_id']: d for d in documents}, scope, 'public-bundle-preflight', corpus / 'knowledge.sqlite')

    from backend.narratives.store import NarrativeStore
    catalog = target / '.private-social/product-v1/catalog.sqlite'
    NarrativeStore(catalog, {d['doc_id']: d for d in documents}, scope)
    # CRITICAL for Linux: store POSIX forward-slash relative paths in product_binding!
    new_binding = {
        k: (corpus / name).relative_to(target).as_posix()
        for k, name in (('corpus', 'documents.jsonl'), ('scope', 'scope.json'), ('index', 'knowledge.sqlite'))
    }
    new_binding.update(hashes={k: digest((target / p).read_bytes()) for k, p in new_binding.items()}, dataset_id=scope['dataset_id'])
    with closing(sqlite3.connect(catalog)) as db:
        db.execute("INSERT OR REPLACE INTO metadata VALUES('product_binding',?)", (pack(new_binding),))
        db.commit()
    sqlite_backup(catalog, target / '.private-social/x-review-20261013-v01/candidate_queue.sqlite')

    # Keep only the 1 public sample podcast subscription (never author's private subscriptions).
    subs_original = source / '.private-subscriptions/subscriptions.sqlite'
    subs_target = target / '.private-subscriptions/subscriptions.sqlite'
    sqlite_backup(subs_original, subs_target)
    with closing(sqlite3.connect(subs_target)) as db:
        public_sources = [
            sid for sid, raw in db.execute('SELECT id,payload FROM sources')
            if json.loads(raw).get('name') == '声动早咖啡'
            and json.loads(raw).get('feed_url') == 'https://www.ximalaya.com/album/51076156.xml'
        ]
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

    # Copy exact verified method PDFs into .public-methods with POSIX relative mapping.
    method_map: dict[str, str] = {}
    registries = [
        json.loads((source / 'config/metric_evidence_v1.json').read_text(encoding='utf8')),
        json.loads((source / 'research/etf_analytics_method_v1.json').read_text(encoding='utf8')),
    ]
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
    _rewrite_exact(
        target / 'backend/product/metric_evidence.py',
        'path = Path(path)\n        return path if path.is_absolute() else self.root / path',
        "mapped = json.loads((self.root / 'config/guest-method-paths.json').read_text(encoding='utf8')).get(path)\n        path = Path(mapped or path)\n        return path if path.is_absolute() else self.root / path",
    )
    _rewrite_exact(
        target / 'backend/product/etf_analytics_service.py',
        "evidence = Path(source['local_path'])",
        "mapped = json.loads((Path(root) / 'config/guest-method-paths.json').read_text(encoding='utf8')).get(source['local_path'])\n            evidence = Path(mapped or source['local_path'])",
    )

    # Route all model/web calls through local daily-quota relay on 127.0.0.1:8789.
    _rewrite_exact(target / 'harness/run_qa.py', "!= 'https://api.deepseek.com'", "!= 'http://127.0.0.1:8789'")
    _rewrite_exact(target / 'backend/adapters/deepseek_web.py', 'https://api.deepseek.com', 'http://127.0.0.1:8789')
    _rewrite_exact(target / 'backend/product/sector_news_jobs.py', 'https://api.deepseek.com', 'http://127.0.0.1:8789')
    isolate_linux_paths(source, target)

    # Placeholder only; real DeepSeek key stays in /etc/narrative-radar/deepseek.env on the server.
    (target / 'harness/.env.local').write_text(
        'DEEPSEEK_API_KEY=PUBLIC_RELAY_PLACEHOLDER\nDEEPSEEK_BASE_URL=http://127.0.0.1:8789\nDEEPSEEK_MODEL=deepseek-flash\nDEEPSEEK_WEB_ENABLED=true\n',
        encoding='utf8',
    )

    with closing(sqlite3.connect((source / '.private-social/narrative-tracking/tracking.sqlite').as_uri() + '?mode=ro', uri=True)) as db:
        watch = json.loads(db.execute('SELECT payload FROM watches WHERE id=?', (WATCH_ID,)).fetchone()[0])
    (target / 'config/guest-public-watch.json').write_text(pack(watch), encoding='utf8')

    archive = output_dir / 'narrative-radar-public.tar.gz'
    tar_files = create_tarball(target, archive)
    result = {
        **plan,
        'executed': True,
        'copied_files': len(copied),
        'public_corpus_news_documents': len(documents),
        'public_retrieval_items': len(items),
        'public_podcast_sources': 1,
        'rss_raw_captures': len(captures),
        'tarball': str(archive),
        'tarball_files': tar_files,
        'tarball_bytes': archive.stat().st_size,
        'tarball_sha256': digest(archive.read_bytes()),
        'posix_binding_paths': [new_binding[k] for k in ('corpus', 'scope', 'index')],
    }
    (output_dir / 'bundle-prepared.json').write_text(pack({k: v for k, v in result.items() if k != 'files'}), encoding='utf8')
    return result


def main():
    parser = argparse.ArgumentParser(description='Package clean Linux public bundle for Narrative Radar.')
    parser.add_argument('--output-dir', type=Path, default=ROOT / '.private-share/public-deploy')
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    result = prepare_bundle(ROOT, args.output_dir, execute=args.execute)
    print(pack({k: v for k, v in result.items() if k != 'files'}))


if __name__ == '__main__':
    main()
