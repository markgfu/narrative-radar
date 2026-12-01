from contextlib import closing
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.adapters.opencli_sources import collect_platform
from backend.adapters.public_discussion import capture
from backend.product.agent_actions import AgentActions
from tests.test_opencli_sources import AT as OPENCLI_AT, WX_URL, markdown_reply
from backend.product.forecast_operations import ForecastCollection
from backend.product.forecast_replay import instant
from backend.product.public_sources import PublicSources
from backend.product.news_materials import NewsMaterials, pack, digest
from backend.product.sector_news_collect import SectorNewsCollector
from backend.product.sector_news_web_import import SectorNewsWebImport
from backend.product.narrative_tracking import NarrativeTracking
from backend.subscriptions.store import SubscriptionStore
from tests.test_sector_news_collect import Plans
from tests.test_sector_news_web_import import manifest, page
from tests.test_public_sources import reddit_reader
from tests.test_narrative_tracking import Product, Monitor, Onboarding, Research

AT = '2026-10-21T12:00:00+08:00'


def feed(body='AI changes jobs', url='https://example.org/article'):
    return f'<rss version="2.0"><channel><title>Test</title><item><guid>one</guid><title>AI news</title><link>{url}</link><description>{body}</description><pubDate>Tue, 20 Oct 2026 12:00:00 +0800</pubDate></item></channel></rss>'.encode()


class NewsMaterialsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.daily = SectorNewsCollector(self.root, Plans(), executor=lambda *a: self.fail('Unexpected collection'))
        self.tracking = NarrativeTracking(self.root, Product([]), Onboarding(), Monitor(), Research(), clock=lambda: '2026-10-24T12:00:00+08:00')
        self.public = PublicSources(self.tracking, collector=lambda p, q: capture(p, q, reader=reddit_reader))
        self.subs = SubscriptionStore(self.root / 'feeds.sqlite', clock=lambda: AT)
        self.hub = NewsMaterials(self.root/'hub.sqlite', daily=self.daily, public=self.public, subscriptions=self.subs)
        self.tracking.materials = self.hub

    def tearDown(self):
        self.temp.cleanup()

    def watch(self, title='Shared sources'):
        return self.tracking.create(title=title, proposition='AI changes jobs', term_groups=[['AI', '芯片']], cause='AI', effect='jobs', symbols=[], reason='fixture')['watch']

    def ingest(self, **kwargs):
        source = self.subs.add('Test', 'blog', None, **kwargs)
        self.subs.ingest(source['source_id'], feed())
        return source

    def test_unified_daily_feed_public_and_cross_watch_reuse(self):
        imported = SectorNewsWebImport(self.root, self.daily).import_manifest(manifest())
        self.ingest()
        w = self.watch()
        with patch('backend.adapters.public_discussion.now', return_value=AT):
            self.public.collect(w['id'], 1, 'reddit', 'stocks', 'request-unified-001')
        with patch.object(self.public, 'collector', side_effect=AssertionError('No network on reuse')):
            result = self.hub.documents()
            self.assertEqual(len(result['documents']), 4)
            self.assertEqual(result['errors'], [])
            self.assertEqual(set(self.hub.status()['by_kind']), {'daily', 'subscription', 'public'})
            other = self.watch('Other observation')
            scan = self.tracking.scan(other['id'], 1)
            self.assertGreaterEqual(scan['evidence_count'], 4)
            self.assertTrue(any(s['kind'] == 'shared_news_materials' for s in scan['scan']['input_scope']))
        self.assertEqual(self.daily.view(imported['run']['run_id'])['coverage']['research_denominator_eligible'], False)

    def test_duplicate_body_reuses_storage_but_retains_versions_and_origins(self):
        self.ingest()
        second = self.subs.add('Second publisher', 'blog', None)
        self.subs.ingest(second['source_id'], feed())
        docs = self.hub.documents()['documents']
        self.assertEqual(len(docs), 1)
        self.assertEqual(len(docs[0]['source_snapshot']['origins']), 2)
        self.assertEqual(self.hub.status()['body_count'], 1)
        before = self.hub.status()
        self.hub.sync()
        self.assertEqual(self.hub.status(), before)
        self.subs.ingest(second['source_id'], feed('AI revised body'))
        self.assertEqual(len(self.hub.documents()['documents']), 2)
        self.assertEqual(self.hub.status()['observations'], 3)

    def test_same_body_different_urls_are_different_articles(self):
        self.ingest()
        s = self.subs.add('Other article', 'blog', None)
        self.subs.ingest(s['source_id'], feed(url='https://example.org/other'))
        self.assertEqual(len(self.hub.documents()['documents']), 2)
        self.assertEqual(self.hub.status()['body_count'], 1)

    def test_permissions_rechecked_after_index(self):
        s = self.ingest(use_narrative=False, use_brief=True)
        self.assertEqual(self.hub.documents()['documents'], [])
        self.assertEqual(len(self.hub.documents(purpose='brief')['documents']), 1)
        self.subs.pause(s['source_id'], True)
        self.assertEqual(self.hub.documents(purpose='brief')['documents'], [])
        self.assertEqual(self.hub.status()['body_count'], 1)

    def test_corrupt_original_excluded_even_after_successful_index(self):
        self.ingest()
        self.hub.sync()
        next((self.root/'raw').glob('*.xml')).write_bytes(b'corrupt')
        result = self.hub.documents()
        self.assertEqual(result['documents'], [])
        self.assertTrue(result['errors'])
        self.assertEqual(self.hub.status()['body_count'], 1)

    def test_day_source_and_settings_filter_daily_context(self):
        SectorNewsWebImport(self.root, self.daily).import_manifest(manifest())
        scope = {'day': '2026-10-19', 'theme_terms': ['芯片'], 'collection_settings': {
            'source_list': {'sources': [{'domain': 'source.example', 'enabled': True}]}}}
        before = deepcopy(scope)
        result = self.hub.daily_context(scope)
        self.assertEqual(len(result['documents']), 1)
        self.assertFalse(result['daily_publish_eligible'])
        self.assertEqual(scope, before)
        scope['collection_settings']['source_list']['sources'][0]['enabled'] = False
        self.assertEqual(self.hub.daily_context(scope)['documents'], [])
        scope['collection_settings']['source_list']['sources'][0]['enabled'] = True
        scope['day'] = '2026-10-20'
        self.assertEqual(self.hub.daily_context(scope)['documents'], [])

    def test_agent_opencli_shared_body_requires_selection_day_theme_and_original(self):
        def collect(*args, **kwargs):
            return collect_platform(*args, **kwargs, runner=lambda command, **kw: markdown_reply(command),
                                    clock=lambda: OPENCLI_AT)
        agent = AgentActions(self.root/'agent.sqlite', None, None, opencli_collector=collect, materials=self.hub)
        self.hub.agent = agent
        request = 'shared-agent-opencli-001'
        with patch('backend.adapters.opencli_sources.resolve_opencli_command', return_value=['stub']):
            result = agent.act(request, '/wx ' + WX_URL, {})
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(self.hub.status()['by_kind'], {'agent': 1})
        docs = self.hub.documents(cutoff=OPENCLI_AT.isoformat())['documents']
        self.assertEqual((docs[0]['platform'], docs[0]['origin']['kind']), ('wechat', 'agent'))
        self.assertFalse(docs[0]['body_complete'])
        scope = {'day': '2026-11-30', 'theme_terms': ['芯片'], 'collection_settings': {'channels': {'method_ids': []}}}
        with patch('backend.product.sector_news_settings.allowed_url', return_value=False):
            self.assertEqual(self.hub.daily_context(scope)['documents'], [])
            scope['collection_settings']['channels']['method_ids'] = ['weixin_opencli']
            self.assertEqual(len(self.hub.daily_context(scope)['documents']), 1)
            self.assertEqual(self.hub.daily_context({**scope, 'theme_terms': ['无关词']})['documents'], [])
            self.assertEqual(self.hub.daily_context({**scope, 'day': '2026-11-29'})['documents'], [])
        md, = (self.root/'opencli-originals'/request/'raw').glob('*.md')
        md.write_bytes(b'changed')
        refreshed = self.hub.documents(cutoff=OPENCLI_AT.isoformat())
        self.assertEqual(refreshed['documents'], [])
        self.assertEqual(refreshed['errors'][0]['code'], 'original_verification_failed')

    def test_agent_sync_reads_legacy_database_without_opencli_table(self):
        path = self.root/'old-agent.sqlite'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE requests(id TEXT PRIMARY KEY)')
        self.hub.agent = SimpleNamespace(path=path)
        self.assertEqual(self.hub.sync()['errors'], [])

    def test_future_availability_and_unknown_not_backfilled(self):
        self.ingest()
        self.assertEqual(self.hub.documents(cutoff='2026-10-20T12:00:00+08:00')['documents'], [])
        with self.assertRaises(ValueError):
            self.hub.documents(cutoff='2026-10-22')

    def test_index_is_append_only_and_not_publication_authority(self):
        self.ingest()
        docs = self.hub.documents()['documents']
        self.assertTrue(all(d['daily_publish_eligible'] is False and d['metric_eligible'] is False for d in docs))
        with closing(self.hub.db()) as db:
            for table in ('bodies', 'observations', 'batches'):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute('DELETE FROM ' + table)

    def test_new_capture_indexes_without_fetch_on_scan(self):
        self.subs.materials = self.hub
        s = self.subs.add('Capture hook', 'blog', None)
        r = self.subs.ingest(s['source_id'], feed())
        self.assertEqual(r['shared_materials']['material_versions'], 1)

    def test_index_failure_does_not_lose_successful_capture(self):
        self.subs.materials = self.hub
        s = self.subs.add('Capture hook', 'blog', None)
        with patch.object(self.hub, 'sync', side_effect=sqlite3.OperationalError('locked')):
            result = self.subs.ingest(s['source_id'], feed())
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['shared_materials']['status'], 'index_unavailable')
        self.assertEqual(len(self.hub.documents()['documents']), 1)

    def test_catalog_is_projection_of_existing_owners(self):
        self.ingest()
        registry = SimpleNamespace(snapshot=lambda: {'revision': 7, 'sources': []})
        settings = SimpleNamespace(view=lambda sid: {'sector_id': sid, 'revision': 4, 'queries': ['fixed']})
        self.hub.registry, self.hub.settings = registry, settings
        view = self.hub.catalog('semiconductor')
        self.assertEqual(view['collection_list']['revision'], 7)
        self.assertEqual(view['daily_settings']['queries'], ['fixed'])
        self.assertNotIn('feed_url', view['subscriptions'][0])

    def test_paginated_sync_does_not_starve_after_bad_batch(self):
        s = self.ingest()
        self.subs.ingest(s['source_id'], feed('second'))
        # Invalid latest XML should not prevent a later pass indexing old data.
        files = sorted((self.root/'raw').glob('*.xml'), key=lambda p: p.stat().st_mtime_ns)
        files[-1].write_bytes(b'bad')
        self.assertTrue(self.hub.sync(limit=1)['errors'])
        self.assertEqual(self.hub.sync(limit=1)['indexed_batches'], 1)

    def test_offline_cli_readback_does_not_change_original_databases(self):
        from hashlib import sha256
        from news_materials_cli import saved_hub
        store = SubscriptionStore(self.root/'.private-subscriptions/subscriptions.sqlite', clock=lambda: AT)
        source = store.add('Saved feed', 'blog', None)
        store.ingest(source['source_id'], feed())
        SectorNewsWebImport(self.root, self.daily).import_manifest(manifest())
        before = {p: sha256(p.read_bytes()).hexdigest() for p in (store.path, self.daily.path, self.public.path)}
        result = saved_hub(self.root).documents()
        self.assertEqual(len(result['documents']), 2)
        self.assertEqual(result['errors'], [])
        self.assertEqual(before, {p: sha256(p.read_bytes()).hexdigest() for p in before})

    def test_shared_record_does_not_duplicate_legacy_scan_body(self):
        self.ingest()
        doc = self.hub.documents()['documents'][0]
        self.tracking.product = Product([{**doc, 'doc_id': 'old-news-1', 'platform': 'news'}])
        watch = self.watch()
        scan = self.tracking.scan(watch['id'], 1)
        self.assertEqual(scan['evidence_count'], 1)
        with self.tracking.db() as db:
            saved = json.loads(db.execute('SELECT payload FROM scans').fetchone()[0])
        self.assertEqual(saved['evidence'][0]['document_ref'], 'corpus:old-news-1')
        self.assertEqual(saved['evidence'][0]['shared_material_snapshot']['material_id'], doc['material_id'])

    def test_column_provenance_follows_shared_version_into_tracking_graph_and_forecast(self):
        self.ingest()
        doc = self.hub.documents()['documents'][0]
        self.tracking.product = Product([{**doc, 'doc_id': 'old-news-1', 'platform': 'news'}])
        reference = {'id': 'column-1', 'sector_id': 'semiconductor', 'day': '2026-10-20',
                     'title': '芯片栏目日报', 'generated_at': '2026-10-22T12:00:00+08:00'}
        calls = []

        def provenance(ids, *, cutoff):
            calls.append((ids, cutoff))
            if doc['material_id'] in ids and instant(cutoff) >= instant(reference['generated_at']):
                return {doc['material_id']: [reference]}
            return {}

        self.hub.columns = SimpleNamespace(provenance=provenance)
        watch = self.watch()
        self.tracking.scan(watch['id'], 1)
        view = self.tracking.view(watch['id'])
        evidence = view['evidence'][0]
        self.assertEqual(evidence['document_ref'], 'corpus:old-news-1')
        self.assertEqual(evidence['daily_columns'], [reference])
        self.assertEqual(evidence['relation'], 'literal_match_pending_review')
        graph_doc = next(node for node in view['graph']['nodes'] if node['kind'] == 'document')
        self.assertEqual(graph_doc['daily_columns'], [reference])
        self.assertEqual(calls[0], ([doc['material_id']], view['scan']['evidence_cutoff']))

        collect = ForecastCollection(self.root, self.root, self.hub, online=False)
        topic = {'id': 'test', 'title': 'AI', 'term_groups': [['AI']]}
        for at, expected in ((AT, None), ('2026-10-23T12:00:00+08:00', [reference])):
            with self.subTest(at=at):
                documents, receipts = collect(topic, '2026-10-20', instant(at))
                self.assertEqual(len(documents), 1)
                self.assertEqual(documents[0].get('daily_columns'), expected)
                self.assertEqual(documents[0]['body_hash'], doc['body_hash'])
                self.assertEqual(receipts[0]['returned'], 1)
                self.assertEqual(calls[-1], ([doc['material_id']], at))

    def test_standalone_daily_harness_uses_same_saved_hub(self):
        from harness.run_sector_news import run_sector_news
        from news_materials_cli import saved_hub
        from tests.test_sector_news_online import scope, FakeClient, model, distinct_review
        with patch('backend.product.sector_news_plan.SectorNewsPlan', return_value=Plans()):
            report = run_sector_news(self.root, scope(), self.root/'.private-social/daily-harness', client=FakeClient(),
                                     model_runner=model, event_reviewer=distinct_review)
        self.assertEqual(report['status'], 'completed')
        self.assertGreater(saved_hub(self.root).status()['material_versions'], 0)


if __name__ == '__main__':
    unittest.main()
