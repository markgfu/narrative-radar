"""Protected ETF analytics routes on isolated stores; no publisher/model calls."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from radar_server import create_radar
from backend.product.etf_analytics import ETFAnalytics

ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / '.private-social/daily-development-20261014-v01'


class NoRemoteETF:
    def quotes(self, symbols):
        raise AssertionError('Gateway test must not retrieve market quotes')

    def universe(self):
        raise AssertionError('Gateway test must not retrieve or refresh the ETF universe')


class IsolatedProfile:
    def __init__(self, root):
        self.private = Path(root) / 'synthetic-profile'
        self.private.mkdir()
        self.calls = []

    def snapshot(self, symbol, refresh=False):
        self.calls.append((symbol, refresh))
        if refresh is not True:
            raise AssertionError('View must use immutable local analytics, not refresh adapter')
        return {'symbol': symbol, 'status': 'partial', 'source_requests': 0,
                'acquired_at': '2026-10-16T10:00:00+08:00'}


@unittest.skipUnless(all((SAVED / name).is_file() for name in ('documents.jsonl', 'scope.json', 'knowledge.sqlite')),
                     'Existing read-only development corpus required')
class ETFAnalyticsGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        private = Path(self.tmp.name)
        paths = (private / 'catalog.sqlite', SAVED / 'documents.jsonl', SAVED / 'scope.json', SAVED / 'knowledge.sqlite')
        self.server = create_radar(ROOT, paths=paths, subscription_path=private / 'subscriptions.sqlite',
                                   etf_provider=NoRemoteETF(), seed_enabled=False)
        self.profile = IsolatedProfile(private)
        # Service.root also owns immutable refresh-history writes. Isolating
        # just the provider would leave that write pointing at the formal root.
        self.server.etf_analytics.root = private
        self.server.etf_analytics.analytics = ETFAnalytics(private, clock=lambda: '2026-10-16T10:00:00+08:00')
        self.server.etf_analytics.profile = self.profile
        self.base = 'http://127.0.0.1:' + str(self.server.server_port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.model_patch = patch('harness.run_chat.run', side_effect=AssertionError('no model calls'))
        self.provider_patch = patch('backend.adapters.etf_profile.ETFProfile._fetch', side_effect=AssertionError('no publisher fetch'))
        self.live_patch = patch('backend.adapters.etf_live.ETFLive._fetch', side_effect=AssertionError('no live fetch'))
        self.model = self.model_patch.start()
        self.provider = self.provider_patch.start()
        self.live = self.live_patch.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        for mock in (self.model, self.provider, self.live):
            mock.assert_not_called()
        for started in (self.model_patch, self.provider_patch, self.live_patch):
            started.stop()
        self.tmp.cleanup()

    def request(self, route, fields=None, *, csrf=True, origin=True, host=None, content_type='application/json', method=None):
        headers = {}
        if origin is not False:
            headers['Origin'] = self.base if origin is True else origin
        if csrf:
            headers['X-Narrative-CSRF'] = self.server.review_token
        if host is not None:
            headers['Host'] = host
        data = None
        if fields is not None:
            headers['Content-Type'] = content_type
            data = json.dumps(fields, ensure_ascii=False).encode()
        try:
            with urlopen(Request(self.base + route, data=data, headers=headers, method=method), timeout=8) as response:
                return response.status, response.read()
        except HTTPError as error:
            try:
                return error.code, error.read()
            finally:
                error.close()

    def frozen_hashes(self):
        """New temp stores only; no formal DB is copied or mutated for testing."""
        result = {}
        for path in Path(self.tmp.name).rglob('*.sqlite'):
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                logical = '\n'.join(db.iterdump())
            result[str(path)] = sha256(logical.encode()).hexdigest()
        return result

    def test_protected_local_view_preserves_stores_and_does_not_enter_refresh(self):
        before = self.frozen_hashes()
        code, raw = self.request('/api/etf/analytics', {'symbol': '159995.SZ'})
        self.assertEqual(code, 200, raw)
        value = json.loads(raw)
        self.assertEqual(value['symbol'], '159995.SZ')
        self.assertEqual(value['source_requests'], 0)
        self.assertEqual(value['model_calls'], 0)
        self.assertIn('runtime_gate', value['method'])
        self.assertEqual(self.profile.calls, [])
        self.assertEqual(before, self.frozen_hashes())
        self.assertTrue(self.server.etf_monitor.path.is_relative_to(Path(self.tmp.name)))
        self.assertTrue(self.server.narrative_notes.path.is_relative_to(Path(self.tmp.name)))
        self.assertTrue(self.server.knowledge_base.path.is_relative_to(Path(self.tmp.name)))

    def test_refresh_requires_valid_host_origin_and_csrf_before_provider(self):
        fields = {'symbol': '159995.SZ'}
        for options in ({'csrf': False}, {'origin': False}, {'origin': 'https://example.invalid'},
                        {'host': 'example.invalid'}, {'host': 'localhost:' + str(self.server.server_port)}):
            for route in ('/api/etf/analytics', '/api/etf/analytics/refresh'):
                with self.subTest(route=route, options=options):
                    self.assertEqual(self.request(route, fields, **options)[0], 403)
        self.assertEqual(self.profile.calls, [])

    def test_exact_fields_type_and_watched_symbol_are_required_before_provider(self):
        invalid = ({}, {'symbol': '159995.SZ', 'force': True}, {'symbol': '159995.SZ', 'refresh': True},
                   {'symbols': ['159995.SZ']}, {'symbol': '512480.SH'}, {'symbol': '600519.SH'},
                   {'symbol': None}, {'symbol': ['159995.SZ']}, {'symbol': '159995'})
        for fields in invalid:
            for route in ('/api/etf/analytics', '/api/etf/analytics/refresh'):
                with self.subTest(route=route, fields=fields):
                    self.assertEqual(self.request(route, fields)[0], 400)
        self.assertEqual(self.request('/api/etf/analytics/refresh', {'symbol': '159995.SZ'}, content_type='text/plain')[0], 400)
        self.assertEqual(self.request('/api/etf/analytics/refresh', [], method='POST')[0], 400)
        self.assertEqual(self.profile.calls, [])

    def test_only_explicit_protected_refresh_enters_snapshot_once_for_selected_symbol(self):
        cache = Path(self.tmp.name) / '.private-social/etf-onboarding-profile-v14/510300.SH.snapshot.json'
        cache.parent.mkdir(parents=True)
        original = json.dumps({'symbol': '510300.SH', 'qa': 'synthetic-test-only'}).encode()
        cache.write_bytes(original)
        code, raw = self.request('/api/etf/analytics/refresh', {'symbol': '510300.SH'})
        self.assertEqual(code, 200, raw)
        value = json.loads(raw)
        self.assertEqual(self.profile.calls, [('510300.SH', True)])
        self.assertEqual(value['symbol'], '510300.SH')
        self.assertEqual(value['refresh']['status'], 'partial')
        self.assertEqual(value['refresh']['source_requests'], 0)
        self.assertIn('历史行情', value['refresh']['message'])
        self.assertTrue(value['refresh']['prior_profile_retained'])
        history = Path(self.tmp.name) / '.private-social/etf-analytics-profile-history/510300.SH'
        self.assertEqual(list(history.iterdir()), [history / (sha256(original).hexdigest() + '.json')])
        self.assertEqual(next(history.iterdir()).read_bytes(), original)

    def test_get_cannot_mutate_and_only_allowlisted_assets_are_readable(self):
        before = self.frozen_hashes()
        for route in ('/api/etf/analytics', '/api/etf/analytics/refresh',
                      '/api/etf/analytics/refresh?symbol=159995.SZ'):
            with self.subTest(route=route):
                self.assertEqual(self.request(route)[0], 404)
        for route, needle in (('/etf-analytics.js', b'ETF'), ('/etf-analytics.css', b'analytics')):
            code, raw = self.request(route)
            self.assertEqual(code, 200, raw)
            self.assertIn(needle, raw)
        for route in ('/backend/product/etf_analytics_service.py', '/research/etf_analytics_method_v1.json',
                      '/.private-social/etf-onboarding-profile-v14/159995.SZ.snapshot.json'):
            self.assertEqual(self.request(route)[0], 404)
        self.assertEqual(self.profile.calls, [])
        self.assertEqual(before, self.frozen_hashes())


if __name__ == '__main__':
    unittest.main()
