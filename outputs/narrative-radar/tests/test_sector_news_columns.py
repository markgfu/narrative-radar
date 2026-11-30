from datetime import datetime
from urllib.error import HTTPError
from unittest.mock import patch

from backend.product.news_materials import digest
from backend.product.sector_news_web_import import SectorNewsWebImport
from tests.test_comparison_dispatch import ComparisonDispatchTests
from tests.test_sector_news_web_import import manifest, page


SEARCH = '/api/sector-news/columns/search'
BUILD = '/api/sector-news/columns/build'
DOCUMENT = '/api/sector-news/columns/document'
FORECAST_CONTEXT = '/api/etf/forecast-columns/context'
DAY = '2026-10-19'


class SectorNewsColumnGatewayTests(ComparisonDispatchTests):
    def setUp(self):
        super().setUp()
        self.columns = self.server.sector_news_columns
        self.columns.clock = lambda: datetime.fromisoformat('2026-11-14T15:00:00+08:00')

    def fixture_run(self, *pages):
        imported = SectorNewsWebImport(self.columns.path.parent, self.server.sector_news)
        return imported.import_manifest(manifest(list(pages)))['run']['run_id']

    def test_build_deduplicates_and_keeps_originals_for_knowledge_and_reuse(self):
        article = page()
        self.fixture_run(article, page(2), page(3, '2026-10-18'))
        request = {'sector_id': 'semiconductor', 'day': DAY}
        with patch.object(self.columns.materials, 'sync', wraps=self.columns.materials.sync) as sync:
            result = self.post(BUILD, request)
            report = result['report']
            self.assertEqual(result['coverage']['matched'], 2)
            self.assertEqual(result['coverage']['duplicate'], 1)
            self.assertEqual(len(report['items']), 1)
            self.assertEqual(self.post(BUILD, request)['report'], report)
            self.assertEqual(sync.call_count, 2)
            sync.reset_mock()
            self.assertEqual(self.post(SEARCH, {'query': '159995.SZ 芯片'})['reports'], [report])
            self.assertEqual(self.post(SEARCH, {'query': '159995.SZ 芯片', 'day': '2026-10-18'})['reports'], [])
            item = report['items'][0]
            document = self.post(DOCUMENT, {'id': item['id']})['document']
            self.assertEqual(document['body'], article['body'])
            self.assertIn(item['excerpt'], document['body'])
            self.assertIsNone(document['published_at'])
            self.assertEqual(document['published_date'], DAY)
            sync.assert_not_called()
        for kind, identity, expected in (
                ('sector_column_article', item['id'], article['body']),
                ('sector_column', report['id'], article['body'])):
            request = {'selection': {'kind': kind, 'id': identity}, 'tags': ['芯片'], 'use_agent': True}
            first = self.post('/api/knowledge/save', request)
            self.assertIn(expected, first['item']['body'])
            self.assertEqual(first['item']['published_date'], DAY)
            self.assertTrue(self.post('/api/knowledge/save', request)['already_saved'])
        material_id = item['material_id']
        self.assertEqual(self.columns.provenance([material_id], cutoff='2026-11-14T14:59:59+08:00'), {})
        self.assertEqual(self.columns.provenance([material_id], cutoff=report['generated_at'])[material_id][0]['id'],
                         report['id'])
        context = self.post(FORECAST_CONTEXT, {'symbol': '159995.SZ', 'day': DAY, 'report_id': report['id']})
        self.assertTrue(context['context_only'])
        self.assertEqual(context['items'][0]['material_id'], material_id)
        self.assertEqual(context['items'][0]['body_hash'], document['body_hash'])
        self.assertIsNone(context['items'][0]['published_at'])
        self.assertEqual(context['items'][0]['daily_columns'][0]['id'], report['id'])
        self.assertEqual(self.post(FORECAST_CONTEXT, {'symbol': '510300.SH', 'day': DAY, 'report_id': report['id']})['items'], [])
        self.assertFalse(self.server.forecast_operations.path.exists())

    def test_archive_exact_retrieval_and_invalid_or_empty_requests(self):
        run_id = self.fixture_run(page())
        brief = self.server.sector_news_brief.build(run_id, DAY)
        self.assertEqual(self.post(SEARCH, {'sector_id': 'low_altitude', 'day': DAY})['reports'], [])
        report = self.post(SEARCH, {'id': brief['brief_id']})['reports'][0]
        self.assertEqual(report['basis'], 'archived_brief')
        self.assertEqual(self.post(DOCUMENT, {'id': report['items'][0]['id']})['document']['body'], page()['body'])
        material = report['items'][0]['material_id']
        self.assertEqual(self.columns.provenance([material], cutoff='2026-10-19T00:00:00+08:00'), {})
        self.assertEqual(self.columns.provenance([material], cutoff=brief['generated_at'])[material][0]['id'],
                         brief['brief_id'])
        self.assertIsNone(self.post(BUILD, {'sector_id': 'low_altitude', 'day': DAY})['report'])
        with self.assertRaises(HTTPError) as denied:
            self.post(BUILD, {'sector_id': 'semiconductor', 'day': DAY}, csrf=False)
        self.assertEqual(denied.exception.code, 403)
        for route, params in ((BUILD, {'sector_id': 'semiconductor', 'day': '2026-11-15'}),
                              (DOCUMENT, {'id': 'column-item-' + '0' * 32 + '-1'}),
                              (SEARCH, {'day': '2026-02-30'})):
            with self.assertRaises(HTTPError) as bad_request:
                self.post(route, params)
            self.assertEqual(bad_request.exception.code, 400)

    def test_confirmed_source_scope_and_relevance(self):
        at = '2026-10-19T15:00:00+08:00'
        source_list = {'id': 'selected', 'revision': 2,
                       'sources': [{'domain': 'example.org', 'enabled': True}]}
        settings = {'source_list': source_list, 'revision': 3, 'terms': ['Advanced Packaging']}
        profile = {'items': [{'sector_id': 'semiconductor', 'label': '半导体',
                              'theme_terms': ['半导体'], 'etf_tickers': ['159995.SZ'], 'profile_hash': 'frozen-profile'}]}
        def document(number, title, body, domain='example.org'):
            return {'platform': 'news', 'title': title, 'body': body, 'body_hash': digest(body),
                    'url': f'https://{domain}/{number}', 'published_at': at, 'available_at': at,
                    'material_id': 'material-' + str(number) * 32, 'origin': {'kind': 'daily', 'test': number}}
        body_match = '行业供给更新。' * 30 + '本季度半导体设备交付进展。'
        docs = [
            document(1, '行业月报', body_match),
            document(2, 'Advanced Packaging orders', 'Manufacturers expanded the new lines.'),
            document(3, '半年报', '其他业务进展。' * 90 + '半导体'),
            document(4, '芯片设备', '半导体设备交付。', 'other.org'),
            document(5, '次要词', '无关正文。'),
        ]
        materials = {'documents': docs, 'errors': [], 'omitted_observations': 0, 'sync': {}}
        with (patch.object(self.columns.profiles, 'listing', return_value=profile),
              patch.object(self.columns.settings, 'saved_source_scope', return_value=settings),
              patch.object(self.columns.materials, 'documents', return_value=materials)):
            result = self.post(BUILD, {'sector_id': 'semiconductor', 'day': DAY})
        report, coverage = result['report'], result['coverage']
        self.assertTrue(report['confirmed_source_scope'])
        self.assertEqual(coverage['incidental'], 1)
        self.assertEqual(coverage['outside_sources'], 1)
        self.assertEqual([item['match_basis'] for item in report['items']], ['title', 'body'])
        self.assertIn('半导体设备', report['items'][1]['excerpt'])
        self.assertIn(report['items'][1]['excerpt'], body_match)


del ComparisonDispatchTests
