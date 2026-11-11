from urllib.error import HTTPError
from tests.test_comparison_dispatch import ComparisonDispatchTests
from tests.test_news_materials import feed


class NewsMaterialsDispatchTests(ComparisonDispatchTests):
    def test_shared_sync_reuse_and_csrf(self):
        source = self.server.news_materials.subscriptions.add('Shared input', 'blog', None)
        self.server.news_materials.subscriptions.ingest(source['source_id'], feed())
        with self.assertRaises(HTTPError) as err:
            self.post('/api/news-materials/sync', {}, csrf=False)
        self.assertEqual(err.exception.code, 403)
        result = self.post('/api/news-materials/sync', {})
        self.assertEqual(result['external_requests'], 0)
        self.assertEqual(result['material_versions'], 1)
        watch = self.post('/api/tracking/create', {'title': 'Shared intake', 'proposition': 'AI changes jobs',
            'term_groups': [['AI']], 'cause': 'AI', 'effect': 'jobs', 'symbols': [], 'reason': 'fixture'})['watch']
        scan = self.post('/api/tracking/scan', {'id': watch['id'], 'expected_revision': 1})
        self.assertTrue(any(s['kind'] == 'shared_news_materials' for s in scan['scan']['input_scope']))
        catalog = self.post('/api/news-materials/catalog', {})
        self.assertNotIn('feed_url', catalog['subscriptions'][0])
        with self.assertRaises(HTTPError):
            self.post('/api/news-materials/sync', {'url': 'https://example.org'})

    def test_shared_library_not_exported_to_guests(self):
        from guest_share_server import POST_API
        for route in ('sync', 'status', 'catalog'):
            self.assertNotIn('/api/news-materials/' + route, POST_API)


del ComparisonDispatchTests
