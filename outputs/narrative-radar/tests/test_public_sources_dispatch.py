import unittest
from urllib.error import HTTPError
from tests.test_comparison_dispatch import ComparisonDispatchTests
from backend.adapters.public_discussion import capture
from tests.test_public_sources import reddit_reader


class PublicSourceDispatchTests(ComparisonDispatchTests):
    def test_collect_read_scan_and_csrf(self):
        watch = self.post('/api/tracking/create', {'title': '免费来源测试', 'proposition': 'AI影响就业',
            'term_groups': [['AI']], 'cause': 'AI', 'effect': '就业', 'symbols': [], 'reason': '隔离测试'})['watch']
        fields = {'id': watch['id'], 'expected_revision': watch['revision'], 'provider': 'reddit',
                  'parameter': 'stocks', 'request_id': 'request-http-0000001'}
        # Test workspaces default to external collection disabled.
        with self.assertRaises(HTTPError):
            self.post('/api/tracking/public-sources/collect', fields)
        self.server.public_sources.enabled = True
        self.server.public_sources.collector = lambda p, q: capture(p, q, reader=reddit_reader)
        with self.assertRaises(HTTPError) as e:
            self.post('/api/tracking/public-sources/collect', fields, csrf=False)
        self.assertEqual(e.exception.code, 403)
        run = self.post('/api/tracking/public-sources/collect', fields)['run']
        self.assertEqual(run['document_count'], 2)
        doc = self.post('/api/tracking/public-sources/document', {'id': watch['id'], 'run_id': run['id'], 'doc_id': run['documents'][0]['doc_id']})
        self.assertIn('AI', doc['document']['body'])
        self.post('/api/tracking/scan', {'id': watch['id'], 'expected_revision': watch['revision']})
        view = self.post('/api/comparison/view', {'id': watch['id']})
        self.assertTrue(any(p['platform'] == 'reddit' and p['saved_records'] == 2 for p in view['platforms']))

    def test_assets_and_guest_boundary(self):
        self.assertIn(b'publicSourcesPanel', self.dispatch('/public-sources.js'))
        from guest_share_server import POST_API, STATIC
        self.assertNotIn('/api/tracking/public-sources/collect', POST_API)
        self.assertIn('/api/tracking/public-sources/history', POST_API)

    def test_invalid_shape_has_no_side_effects(self):
        with self.assertRaises(HTTPError):
            self.post('/api/tracking/public-sources/collect', {'url': 'https://localhost/'})


del ComparisonDispatchTests

if __name__ == '__main__':
    unittest.main()
