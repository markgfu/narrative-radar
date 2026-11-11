import importlib.util
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest

from prepare_guest_workspace import allowed_file, copy_plan, digest, initialize_guest_profile, isolate_copied_paths, prepare, sqlite_backup, verify_guest_retrieval


ROOT = Path(__file__).resolve().parents[1]


class GuestPreparationTests(unittest.TestCase):
    def test_profile_bootstrap_uses_official_minimal_bundle_in_guest_home_without_model_turn(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / '.private-share/demo/workspace'
            target.mkdir(parents=True)
            observed = {}
            def initialize(command, **options):
                observed.update(command=command, options=options)
                home = Path(options['env']['DSH_HOME'])
                profile = home / 'profiles/narrative-radar'
                profile.mkdir(parents=True)
                (profile / 'package.json').write_text(json.dumps({'dsh': {'profile': {'bundles': ['@deepseek-ai/dsh-sdk-minimal']}}}), encoding='utf8')
                for name in ['cordis.yml', 'cordis.patch.yml', 'pnpm-workspace.yaml']:
                    (profile / name).write_text('safe minimal fixture', encoding='utf8')
                return SimpleNamespace(returncode=0, stderr=b'')
            result = initialize_guest_profile(target, runner=initialize, runtime_path=Path(d) / 'bundled-runtime.exe')
            self.assertEqual(observed['command'][1:], ['--profile', 'narrative-radar', '--from-default-profile', 'sdk-minimal', '--dump-default-config'])
            self.assertEqual(Path(observed['options']['env']['DSH_HOME']), target / '.harness-home')
            self.assertEqual(observed['options']['cwd'], target)
            self.assertFalse((target / '.harness-home/sessions').exists())
            self.assertFalse(result['author_sessions_copied'])
            self.assertEqual(result['model_calls'], 0)

    def test_harness_preflight_rejects_stale_news_dataset_and_accepts_rebuilt_manifest(self):
        from backend.retrieval.store import write_snapshot, RetrievalStore
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'index.sqlite'
            body = '这是保留原文、日期与字符位置的公开新闻。'
            at = '2026-10-19T10:00:00+08:00'
            doc = {'doc_id': 'public-news-1', 'body': body, 'body_hash': digest(body.encode()),
                   'available_at': at, 'published_at': at, 'ingested_at': at,
                   'dataset_id': 'original-immutable-source'}
            item = {'item_id': doc['doc_id'], 'library': 'evidence', 'body': body,
                    'body_hash': doc['body_hash'], 'available_at': at, 'published_at': at,
                    'etf_tags': ['159995.SZ'], 'metric_eligible': False, 'document': doc}
            scope = {'dataset_id': 'guest-public-news', 'as_of': at, 'method_as_of': at,
                     'etf': '159995.SZ'}
            wrong = write_snapshot(path, [item], {'dataset_id': 'guest-public-news', 'news_dataset_id': 'old-mixed-source'})
            with self.assertRaisesRegex(ValueError, 'Index and server dataset differ'):
                verify_guest_retrieval({doc['doc_id']: doc}, scope, path)
            corrected = write_snapshot(path, [item], {'dataset_id': 'guest-public-news', 'news_dataset_id': 'guest-public-news'})
            tool = verify_guest_retrieval({doc['doc_id']: doc}, scope, path)
            self.assertEqual(tool.calls, 0)
            self.assertEqual(wrong['payload_hash'], corrected['payload_hash'])
            self.assertEqual(RetrievalStore(path)._items[doc['doc_id']]['document'], doc)

    def test_backup_is_independent_and_does_not_change_source(self):
        with tempfile.TemporaryDirectory() as d:
            source, target = Path(d) / 'original.sqlite', Path(d) / 'guest.sqlite'
            with closing(sqlite3.connect(source)) as db:
                db.execute('CREATE TABLE saved(value TEXT)')
                db.execute("INSERT INTO saved VALUES('original')")
                db.commit()
            before = source.read_bytes()
            sqlite_backup(source, target)
            with closing(sqlite3.connect(target)) as db:
                db.execute("UPDATE saved SET value='guest only'")
                db.commit()
            self.assertEqual(source.read_bytes(), before)
            with closing(sqlite3.connect(source)) as db:
                self.assertEqual(db.execute('SELECT value FROM saved').fetchone()[0], 'original')

    def test_credentials_and_runtime_packages_are_not_in_copy_plan(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name in ['backend/public.py', 'frontend/radar.html', 'harness/run_qa.py',
                         'harness/.env.local', 'config/social.local.json', 'config/x.session.local.json',
                         'config/social.example.json', 'backend/node_modules/package/index.js']:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('fixture', encoding='utf8')
            plan = copy_plan(root)
            self.assertIn('backend/public.py', plan)
            self.assertIn('config/social.example.json', plan)
            self.assertNotIn('harness/.env.local', plan)
            self.assertNotIn('config/social.local.json', plan)
            self.assertFalse(any('node_modules' in path for path in plan))

    def test_target_cannot_escape_share_directory(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with self.assertRaises(ValueError):
                prepare(root, root / 'workspace')
            self.assertFalse((root / 'workspace').exists())

    def test_dry_run_only_writes_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'frontend').mkdir()
            (root / 'frontend/radar.html').write_text('public fixture', encoding='utf8')
            target = root / '.private-share/demo/workspace'
            result = prepare(root, target)
            self.assertEqual(result['source_network_requests'], 0)
            self.assertFalse(target.exists())
            self.assertTrue((target.parent / 'workspace-dry-run.json').exists())

    def test_rebased_source_is_exact_checked_blob_and_cannot_resolve_author_private_data(self):
        with tempfile.TemporaryDirectory() as d:
            source, target = Path(d) / 'author', Path(d) / 'guest/workspace'
            target.mkdir(parents=True)
            files = ['backend/product/sector_news_plan.py', 'backend/product/etf_onboarding.py',
                     'backend/collection/sources.py', 'backend/product/ai_labor_direction.py',
                     'backend/collection/ai_labor_supplement.py', 'backend/collection/ai_labor_repair.py']
            for rel in files:
                destination = target / rel
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes((ROOT / rel).read_bytes())
            (target / 'config').mkdir()
            news = target / '.private-social/sector-news/news.sqlite'
            news.parent.mkdir(parents=True)
            blob = b'checked public workbook fixture'
            with closing(sqlite3.connect(news)) as db:
                db.execute('CREATE TABLE sector_source_imports(workbook_blob BLOB,workbook_sha256 TEXT)')
                db.execute('INSERT INTO sector_source_imports VALUES(?,?)', (blob, digest(blob)))
                db.commit()
            original_code = (ROOT / files[0]).read_bytes()
            isolate_copied_paths(source, target)
            self.assertEqual((target / 'config/public-source-registry.xlsx').read_bytes(), blob)
            self.assertEqual((ROOT / files[0]).read_bytes(), original_code)
            self.assertNotIn('C:/Users/duoran/.codex', (target / files[0]).read_text(encoding='utf8'))
            spec = importlib.util.spec_from_file_location('guest_fixture_paths', target / 'backend/guest_paths.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            relative = '.private-social/ai-labor-daily/runs/captured/result.json'
            self.assertEqual(module.captured_path(source / relative, target), target / relative)
            with self.assertRaises(ValueError):
                module.captured_path(source / '.private-knowledge/library.sqlite', target)
            with self.assertRaises(ValueError):
                module.captured_path(Path(d) / 'outside.sqlite', target)


if __name__ == '__main__':
    unittest.main()
