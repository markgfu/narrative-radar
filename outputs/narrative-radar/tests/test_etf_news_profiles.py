from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend.product.etf_news_profiles import ETFNewsProfiles, frozen_news_profile, pack, sector_for_symbol

NOW = '2026-10-19T12:00:00+08:00'


class Monitor:
    def __init__(self):
        self.rows = [{'symbol': '159995.SZ', 'name': '芯片ETF华夏'},
                     {'symbol': '510300.SH', 'name': '沪深300ETF华泰柏瑞'},
                     {'symbol': '512480.SH', 'name': '半导体ETF国联安'},
                     {'symbol': '512999.SH', 'name': '合成测试ETF'}]

    def state(self):
        return {'watchlist': deepcopy(self.rows)}


def basic(index='中证全指半导体产品与设备指数', name='半导体ETF国联安'):
    return {'index': {'name': index}, 'full_name': name + '交易型开放式指数证券投资基金', 'label': name,
            'acquired_at': NOW, 'source_url': 'https://fundf10.eastmoney.com/jbgk_512480.html',
            'source_sha256': 'a' * 64, 'source_kind': 'third_party_fund_archive'}


def holdings(official=True):
    return {'status': 'official_disclosure' if official else 'third_party_disclosure',
            'report_period_end': '2026-06-30', 'published_at': '2026-08-31',
            'available_at': '2026-10-19T10:00:00+08:00', 'acquired_at': '2026-10-19T10:00:00+08:00',
            'source_url': 'https://fund.example.test/disclosure.pdf', 'source_sha256': 'b' * 64,
            'rows': [{'code': '688981', 'name': '合成公司甲', 'weight_pct_nav': 20.0},
                     {'code': '603986', 'name': '合成公司乙', 'weight_pct_nav': 10.0}]}


class Analytics:
    def __init__(self):
        self.values = {}
        self.calls = []

    def view(self, symbol):
        self.calls.append(symbol)
        return {'symbol': symbol, 'source_requests': 0, 'model_calls': 0,
                **deepcopy(self.values.get(symbol, {'basic': {}, 'holdings': {}}))}


class Profile:
    def __init__(self, analytics):
        self.analytics, self.calls, self.cached, self.failed = analytics, [], False, False
        self.lock = threading.RLock()
        self.errors = []

    def snapshot(self, symbol, refresh=False):
        self.calls.append((symbol, refresh))
        if refresh and self.failed:
            raise RuntimeError('private values must never leave an exception')
        if refresh:
            self.cached = True
            self.analytics.values[symbol] = {'basic': basic(), 'holdings': holdings(False)}
        return {'symbol': symbol, 'status': 'ok' if self.cached else 'unavailable',
                'source_requests': 2 if refresh else 0,
                'acquired_at': NOW if self.cached else None, 'errors': deepcopy(self.errors),
                'private_snapshot_path': '/private/synthetic' if self.cached else None}


class ETFNewsProfilesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.monitor, self.analytics, self.queue = Monitor(), Analytics(), []
        self.profile = Profile(self.analytics)
        self.service = ETFNewsProfiles(self.root, self.monitor, self.analytics, profile=self.profile,
                                       executor=self.queue.append, clock=lambda: NOW)

    def tearDown(self):
        self.temp.cleanup()

    def test_all_reads_are_local_no_files_no_http_and_watchlist_unchanged(self):
        before = deepcopy(self.monitor.rows)
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('no HTTP')):
            self.assertEqual(len(self.service.listing()['items']), 4)
            value = self.service.ensure('512480.SH')
            self.assertEqual(value, self.service.get('etf-512480-sh'))
        self.assertEqual(self.profile.calls, [])
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.monitor.rows, before)
        self.assertEqual(value['status'], 'needs_preparation')
        self.assertEqual(value['model_calls'], 0)

    def test_requires_current_watched_exchange_qualified_identity(self):
        for identity in ('512480', '512111.SH', 'not-a-sector', '../512480.SH', None, {}):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                self.service.get(identity)
        self.monitor.rows = []
        with self.assertRaises(ValueError):
            self.service.start('512480.SH')
        self.assertEqual(self.queue, [])

    def test_stable_per_etf_sector_identity_does_not_merge_same_industry(self):
        self.assertEqual(sector_for_symbol('159995.SZ'), 'semiconductor')
        self.assertEqual(sector_for_symbol('510300.SH'), 'etf-510300-sh')
        self.assertNotEqual(self.service.get('159995.SZ')['sector_id'], self.service.get('512480.SH')['sector_id'])

    def test_index_classification_precedes_catalogue_name_and_broad_stays_broad(self):
        self.analytics.values['510300.SH'] = {'basic': basic('沪深300指数', '沪深300ETF'), 'holdings': holdings()}
        self.monitor.rows[1]['name'] = '合成误导芯片ETF'
        value = self.service.get('510300.SH')
        self.assertEqual(value['classification']['kind'], 'broad_market')
        self.assertEqual(value['classification']['evidence'][0]['field'], 'tracking_index')
        self.assertEqual(value['theme_terms'], ['沪深300指数'])
        self.assertFalse(value['classification']['economic_exposure_verified'])
        self.assertFalse(any('半导体' in row['query'] for row in value['query_seeds']))

    def test_actual_semiconductor_index_and_unknown_fund_do_not_infer_from_holdings(self):
        self.analytics.values['512480.SH'] = {'basic': basic(), 'holdings': holdings()}
        value = self.service.get('512480.SH')
        self.assertEqual(value['classification']['id'], 'semiconductor')
        self.assertEqual(value['status'], 'ready')
        self.analytics.values['512999.SH'] = {'basic': basic('合成未知指数', '合成未知ETF'), 'holdings': holdings()}
        unknown = self.service.get('512999.SH')
        self.assertEqual(unknown['classification']['kind'], 'unknown')
        self.assertEqual(unknown['status'], 'needs_confirmation')
        self.assertTrue(any(row['query'] == '合成公司甲' for row in unknown['query_seeds']))
        self.assertTrue(unknown['gaps'])

    def test_composite_index_keeps_ambiguity_and_generic_securities_fund_name_is_not_broker(self):
        self.analytics.values['512999.SH'] = {'basic': basic('半导体和新能源合成指数', '合成ETF'), 'holdings': {}}
        value = self.service.get('512999.SH')
        self.assertEqual(value['classification']['id'], 'composite')
        self.assertTrue(value['classification']['requires_confirmation'])
        self.analytics.values['512999.SH'] = {'basic': basic('中证全指通信指数', '合成ETF'), 'holdings': {}}
        self.assertEqual(self.service.get('512999.SH')['classification']['kind'], 'unknown')

    def test_official_holdings_preserve_disclosure_clocks_and_seed_only(self):
        self.analytics.values['512480.SH'] = {'basic': basic(), 'holdings': holdings()}
        value = self.service.get('512480.SH')
        basis = value['holdings_basis']
        self.assertEqual(basis['report_period_end'], '2026-06-30')
        self.assertEqual(basis['published_at'], '2026-08-31')
        self.assertEqual(basis['source_sha256'], 'b' * 64)
        self.assertFalse(basis['current_daily_portfolio'])
        seeds = [row for row in value['query_seeds'] if row['source_kind'] == 'verified_holding']
        self.assertEqual(len(seeds), 2)
        self.assertFalse(seeds[0]['holding_evidence']['economic_exposure_verified'])
        self.assertFalse(seeds[0]['holding_evidence']['non_official'])

    def test_third_party_holdings_are_labelled_not_official_and_publication_unknown(self):
        self.analytics.values['512480.SH'] = {'basic': basic(), 'holdings': holdings(False)}
        value = self.service.get('512480.SH')
        self.assertIsNone(value['holdings_basis']['published_at'])
        self.assertTrue(value['holdings_basis']['non_official'])
        self.assertTrue(any('公告时间未知' in gap for gap in value['gaps']))
        seed = next(row for row in value['query_seeds'] if row['source_kind'] == 'reported_holding')
        self.assertTrue(seed['holding_evidence']['non_official'])
        self.assertIsNone(seed['holding_evidence']['published_at'])

    def test_invalid_unknown_or_future_holdings_have_no_company_seeds(self):
        for changes in ({'source_sha256': 'bad'}, {'acquired_at': None}, {'report_period_end': '2027-01-01'},
                        {'available_at': '2026-10-20T00:00:00+08:00'}, {'status': 'blocked'},
                        {'rows': [{'code': '688981', 'name': '合成公司甲', 'weight_pct_nav': float('nan')}]},
                        {'rows': holdings()['rows'] * 2}):
            with self.subTest(changes=changes):
                self.analytics.values['512480.SH'] = {'basic': basic(), 'holdings': {**holdings(), **changes}}
                value = self.service.get('512480.SH')
                self.assertEqual(value['holdings_basis']['status'], 'unavailable')
                self.assertFalse(any('holding' in row['source_kind'] for row in value['query_seeds']))

    def test_canonical_hash_is_minimal_stable_excludes_preparation_and_checks_bound(self):
        value = self.service.get('512480.SH')
        frozen = frozen_news_profile(value)
        self.assertEqual(set(frozen), {'schema_version', 'sector_id', 'label', 'etf_tickers', 'theme_terms', 'basis', 'profile_hash'})
        hash_value = frozen.pop('profile_hash')
        self.assertEqual(hash_value, sha256(pack(frozen).encode('utf8')).hexdigest())
        modified = deepcopy(value)
        modified.update(status='preparing', preparation={'state': 'failed', 'id': 'other'}, gaps=['changed'])
        self.assertEqual(frozen_news_profile(value), frozen_news_profile(modified))
        modified['classification']['extra'] = '中' * 20_000
        with self.assertRaises(ValueError):
            frozen_news_profile(modified)
        modified = deepcopy(value)
        modified['etf_tickers'] = ['510300.SH']
        with self.assertRaises(ValueError):
            frozen_news_profile(modified)

    def test_background_once_reuses_request_and_produces_local_ready_profile(self):
        first = self.service.start('512480.SH')
        second = self.service.start('512480.SH')
        self.assertEqual(first['preparation']['id'], second['preparation']['id'])
        self.assertTrue(second['reused'])
        self.assertEqual(len(self.queue), 1)
        self.assertEqual(self.profile.calls, [])
        self.assertEqual(first['profile']['status'], 'preparing')
        self.queue.pop()()
        value = self.service.get('512480.SH')
        self.assertEqual(value['status'], 'ready')
        self.assertEqual(value['preparation']['state'], 'completed')
        self.assertEqual(self.profile.calls, [('512480.SH', False), ('512480.SH', True)])
        self.assertTrue(self.service.start('512480.SH')['reused'])
        self.assertEqual(self.queue, [])

    def test_failure_persists_no_automatic_retry_even_after_new_service(self):
        self.profile.failed = True
        self.service.start('512480.SH')
        self.queue.pop()()
        value = self.service.get('512480.SH')
        self.assertEqual(value['preparation']['state'], 'failed')
        self.assertEqual(value['preparation']['error'], 'RuntimeError')
        self.assertNotIn('private values', pack(value))
        restarted = ETFNewsProfiles(self.root, self.monitor, self.analytics, profile=self.profile, executor=self.queue.append, clock=lambda: NOW)
        self.assertTrue(restarted.start('512480.SH')['reused'])
        self.assertEqual(self.queue, [])
        self.profile.failed = False
        retried = restarted.start('512480.SH', refresh=True)
        self.assertFalse(retried['reused'])
        self.queue.pop()()
        self.assertEqual(restarted.get('512480.SH')['preparation']['state'], 'completed')

    def test_explicit_refresh_reloads_even_with_previous_cache_but_concurrent_active_reuses(self):
        self.profile.cached = True
        self.analytics.values['512480.SH'] = {'basic': basic(), 'holdings': holdings()}
        self.service.start('512480.SH', refresh=True)
        self.assertTrue(self.service.start('512480.SH', refresh=True)['reused'])
        self.queue.pop()()
        self.assertEqual(self.profile.calls, [('512480.SH', False), ('512480.SH', True)])

    def test_existing_profile_cache_is_reused_before_http(self):
        self.profile.cached = True
        self.service.start('512480.SH')
        self.queue.pop()()
        self.assertEqual(self.profile.calls, [('512480.SH', False)])

    def test_active_onboarding_profile_is_joined_then_cache_used_without_duplicate_http(self):
        path = self.root / 'onboarding.sqlite'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE jobs(id TEXT,symbol TEXT,state TEXT,phase TEXT)')
            db.execute("INSERT INTO jobs VALUES('existing','512480.SH','running','profile')")
        db.close()
        self.service.onboarding = type('Onboarding', (), {'path': path})()
        # Even an old usable cache cannot enable news generation while the
        # existing profile group is still refreshing it.
        self.analytics.values['512480.SH'] = {'basic': basic(), 'holdings': holdings()}
        value = self.service.start('512480.SH', refresh=True)
        self.assertFalse(value['reused'])
        self.assertEqual(len(self.queue), 1)
        self.assertEqual(self.service.get('512480.SH')['status'], 'preparing')
        self.assertTrue(self.service.start('512480.SH', refresh=True)['reused'])
        with sqlite3.connect(path) as db:
            db.execute("UPDATE jobs SET phase='authority'")
        db.close()
        self.profile.cached = True
        self.queue.pop()()
        self.assertEqual(self.profile.calls, [('512480.SH', False)])
        self.assertEqual(self.service.get('512480.SH')['status'], 'ready')

    def test_removed_etf_before_background_execution_never_fetches(self):
        self.service.start('512480.SH')
        self.monitor.rows = [r for r in self.monitor.rows if r['symbol'] != '512480.SH']
        self.queue.pop()()
        self.assertEqual(self.profile.calls, [])

    def test_read_rejects_foreign_or_external_analytics_contract(self):
        self.analytics.values['512480.SH'] = {'symbol': '510300.SH', 'basic': basic(), 'holdings': holdings()}
        value = self.service.get('512480.SH')
        self.assertEqual(value['holdings_basis']['status'], 'unavailable')
        self.assertEqual(value['status'], 'needs_preparation')
        self.analytics.values['512480.SH'] = {'source_requests': 1, 'basic': basic(), 'holdings': holdings()}
        self.assertEqual(self.service.get('512480.SH')['status'], 'needs_preparation')

    def test_real_cached_adapter_and_analytics_prefer_official_without_refresh(self):
        from backend.adapters.etf_profile import ETFProfile
        from backend.product.etf_analytics import ETFAnalytics
        from backend.product.sector_news_web_import import validate_news_profile
        from tests.test_etf_analytics import report, save_market
        from tests.test_etf_profile import OVERVIEW, Provider, holding_raw
        calls = []
        def transport(url, maximum):
            calls.append(url)
            return OVERVIEW if 'jbgk_' in url else holding_raw()
        adapter = ETFProfile(self.root, provider=Provider(), clock=lambda: NOW, transport=transport)
        adapter.snapshot('512480.SH', refresh=True)
        save_market(self.root, {'bars': [], 'actions': [], 'holdings_reports': [report('512480.SH')]})
        analytics = ETFAnalytics(self.root, profile=adapter, clock=lambda: NOW)
        service = ETFNewsProfiles(self.root, self.monitor, analytics, profile=adapter, clock=lambda: NOW)
        before = {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('no network')):
            value = service.get('512480.SH')
            frozen = frozen_news_profile(value)
            self.assertEqual(validate_news_profile(frozen), frozen)
        self.assertEqual(len(calls), 2)
        basis = value['holdings_basis']
        self.assertEqual(basis['status'], 'official_disclosure')
        self.assertEqual(basis['source_sha256'], 'b' * 64)
        self.assertEqual([r['name'] for r in basis['selected_companies']], ['合成公司甲', '合成公司乙'])
        self.assertNotIn('中芯国际', [r['query'] for r in value['query_seeds']])
        after = {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

    def test_cached_catalogue_classification_is_not_misattributed_to_fund_archive(self):
        value = self.service.get('512480.SH')
        self.assertEqual(value['classification']['source']['source_kind'], 'cached_listed_etf_identity')
        self.assertIsNone(value['classification']['source']['source_url'])

    def test_product_wrapper_uses_verified_underlying_facts_without_mentions_or_metric_scan(self):
        self.analytics.values['512480.SH'] = {'basic': basic(), 'holdings': holdings()}
        class Wrapper:
            analytics = self.analytics
            def view(self, symbol):
                raise AssertionError('news must not scan narrative corpus or metric literature')
        self.service.analytics = Wrapper()
        value = self.service.get('512480.SH')
        self.assertEqual(value['status'], 'ready')
        self.assertEqual(value['holdings_basis']['source_sha256'], 'b' * 64)
        self.assertFalse(value['classification']['economic_exposure_verified'])

    def test_new_holding_route_only_after_old_404_never_after_auth_denial(self):
        class Fallback:
            def __init__(self):
                self.refreshes = 0
            def snapshot(self, symbol, refresh=False):
                if refresh:
                    self.refreshes += 1
                return {'symbol': symbol, 'source_requests': int(refresh), 'model_calls': 0,
                        'attempt_state': 'completed' if self.refreshes else 'not_attempted', **holdings(False)}
        for status in (404, 401, 403, 429, 500):
            with self.subTest(status=status):
                fallback = Fallback()
                self.profile.errors = [{'source': 'holdings', 'http_status': status}]
                service = ETFNewsProfiles(self.root, self.monitor, self.analytics, profile=self.profile,
                                         path=self.root / (str(status) + '.sqlite'), holdings=fallback,
                                         executor=self.queue.append, clock=lambda: NOW)
                service.start('512480.SH', refresh=True)
                self.queue.pop()()
                self.assertEqual(fallback.refreshes, int(status == 404))

    def test_any_same_host_auth_denial_blocks_404_fallback(self):
        class Fallback:
            def snapshot(self, symbol, refresh=False):
                if refresh:
                    raise AssertionError('401/403/429 must stop this host')
                return {'symbol': symbol, 'status': 'unavailable', 'rows': [], 'source_requests': 0,
                        'model_calls': 0, 'attempt_state': 'not_attempted'}
        self.service.holdings = Fallback()
        self.profile.errors = [{'source': 'overview', 'http_status': 403}, {'source': 'holdings', 'http_status': 404}]
        self.service.start('512480.SH')
        self.queue.pop()()
        self.assertEqual(self.service.get('512480.SH')['preparation']['state'], 'completed')

    def test_news_private_history_retains_exact_prior_and_refreshed_profile_pointer(self):
        folder = self.root / '.private-social/etf-onboarding-profile-v14'
        folder.mkdir(parents=True)
        target = folder / '512480.SH.snapshot.json'
        before = b'{"symbol":"512480.SH","synthetic_version":1}'
        after = b'{"symbol":"512480.SH","synthetic_version":2}'
        target.write_bytes(before)
        original = self.profile.snapshot
        def update(symbol, refresh=False):
            value = original(symbol, refresh)
            if refresh:
                target.write_bytes(after)
            return value
        self.profile.snapshot = update
        self.service.start('512480.SH', refresh=True)
        self.queue.pop()()
        history = self.root / '.private-social/etf-news-profiles/profile-history/512480.SH'
        self.assertEqual((history / (sha256(before).hexdigest() + '.json')).read_bytes(), before)
        self.assertEqual((history / (sha256(after).hexdigest() + '.json')).read_bytes(), after)

    def test_verified_news_only_fallback_is_local_and_does_not_replace_official(self):
        from backend.adapters.etf_news_holdings import ETFNewsHoldings
        from tests.test_etf_news_holdings import receipt
        from tests.test_etf_profile import holding_raw
        client = ETFNewsHoldings(self.root, clock=lambda: NOW)
        original = holding_raw(symbol='510300')
        evidence = receipt(original)
        evidence['captured_at'] = NOW
        client.import_probe('510300.SH', original, evidence)
        self.analytics.values['510300.SH'] = {'basic': basic('沪深300指数', '沪深300ETF'), 'holdings': {'status': 'unavailable'}}
        service = ETFNewsProfiles(self.root, self.monitor, self.analytics, profile=self.profile, clock=lambda: NOW, holdings=client)
        value = service.get('510300.SH')
        self.assertEqual(value['classification']['kind'], 'broad_market')
        self.assertEqual(value['status'], 'ready')
        self.assertTrue(value['holdings_basis']['non_official'])
        self.assertIsNone(value['holdings_basis']['published_at'])
        self.analytics.values['510300.SH']['holdings'] = holdings()
        self.assertEqual(service.get('510300.SH')['holdings_basis']['status'], 'official_disclosure')


if __name__ == '__main__':
    unittest.main()
