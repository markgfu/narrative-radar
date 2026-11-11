from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import statistics
import tempfile
import unittest
from unittest.mock import patch

from backend.adapters.etf_live import ETFLive, UNIVERSE_URL
from backend.adapters.etf_profile import ETFProfile
from backend.market.context import canonical
from backend.product.etf_analytics import ETFAnalytics
from tests.test_etf_live import universe_bytes, quote_bytes
from tests.test_etf_profile import OVERVIEW, holding_raw, Provider

NOW = '2026-10-16T10:00:00+08:00'


def bar(symbol, day, close, **changes):
    return {'symbol': symbol, 'date': day, 'open': str(close), 'high': str(close), 'low': str(close),
            'close': str(close), 'adjustment': 'none_fqt0', 'source_id': 'synthetic-test-only',
            'source_sha256': 'a' * 64, 'captured_at': '2026-10-15T16:00:00+08:00',
            'available_at': '2026-10-15T16:00:00+08:00', **changes}


def payload(prices=(100, 120, 90), symbol='159995.SZ'):
    return {'bars': [bar(symbol, f'2026-10-{day:02}', price) for day, price in zip((12, 13, 14), prices)],
            'actions': [], 'holdings_reports': [], 'full_action_history_verified': False}


def save_market(root, value):
    value = deepcopy(value)
    value.pop('snapshot_id', None)
    identity = 'market-context-' + sha256(canonical(value).encode()).hexdigest()[:12]
    value['snapshot_id'] = identity
    base = root / 'data/market_context'
    folder = base / identity
    folder.mkdir(parents=True, exist_ok=True)
    raw = canonical(value).encode()
    (folder / 'context.json').write_bytes(raw)
    (base / 'latest.json').write_text(json.dumps({'snapshot_id': identity, 'sha256': sha256(raw).hexdigest()}), encoding='utf8')
    return folder / 'context.json'


def report(symbol='159995.SZ'):
    return {'symbol': symbol, 'report_period_end': '2026-06-30', 'disclosure_sent_date': '2026-08-31',
            'available_at': '2026-09-01T21:00:00+08:00', 'captured_at': '2026-10-15T16:00:00+08:00',
            'source_url': 'https://www.chinaamc.com/synthetic-test-report.pdf', 'source_sha256': 'b' * 64,
            'rows': [{'stock_code': '688981', 'stock_name': '合成公司甲', 'weight_pct_nav': '11.05', 'pdf_page': '44',
                      'weight_precision': 'printed_two_decimal_percent', 'published_at': '2026-08-31'},
                     {'stock_code': '603986', 'stock_name': '合成公司乙', 'weight_pct_nav': '8.22', 'pdf_page': '44',
                      'weight_precision': 'printed_two_decimal_percent', 'published_at': '2026-08-31'}]}


class ETFAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.service = ETFAnalytics(self.root, clock=lambda: NOW)

    def tearDown(self):
        self.temp.cleanup()

    def test_empty_view_creates_nothing_and_never_fetches(self):
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('no network')):
            value = self.service.view('159995.SZ')
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(value['status'], 'unavailable')
        self.assertEqual(value['source_requests'], 0)
        self.assertEqual(value['model_calls'], 0)
        self.assertTrue(all(x is None for x in value['performance']['metrics'].values()))

    def test_same_window_return_drawdown_and_sample_standard_deviation(self):
        save_market(self.root, payload())
        value = self.service.view('159995.SZ')['performance']
        metrics = value['metrics']
        self.assertAlmostEqual(metrics['window_return_pct'], -10)
        self.assertAlmostEqual(metrics['current_drawdown_pct'], -25)
        self.assertAlmostEqual(metrics['max_drawdown_pct'], -25)
        self.assertAlmostEqual(metrics['sample_volatility_pct'], statistics.stdev([.2, -.25]) * 100)
        self.assertIsNone(metrics['annualized_volatility_pct'])
        self.assertEqual(value['window']['bars'], 3)
        self.assertEqual(value['window']['returns'], 2)
        self.assertEqual(value['window']['start'], '2026-10-12')
        self.assertEqual(value['status'], 'provisional')
        self.assertEqual(value['curve'][1]['drawdown_pct'], 0)
        self.assertFalse(value['price_basis']['total_return'])

    def test_arbitrary_watched_etf_independent_of_benchmark_and_calendar_gaps(self):
        value = payload(symbol='512480.SH')
        value['bars'][1]['date'] = '2026-10-01'
        save_market(self.root, value)
        analysis = self.service.view('512480.SH')['performance']
        self.assertEqual(analysis['window']['bars'], 3)
        self.assertEqual(analysis['window']['start'], '2026-10-01')
        self.assertEqual(analysis['window']['calendar_status'], 'observed_sessions_not_independently_complete')
        self.assertIsNone(analysis['metrics']['annualized_volatility_pct'])

    def test_verified_split_is_applied_once_and_not_as_half_value_loss(self):
        value = payload((100, 50, 55))
        value['actions'] = [{'symbol': '159995.SZ', 'kind': 'split', 'effective_date': '2026-10-13',
                             'units_multiplier': '2', 'captured_at': '2026-10-15T16:00:00+08:00',
                             'available_at': '2026-10-14T21:00:00+08:00', 'source_sha256': 'b' * 64,
                             'source_url': 'https://www.chinaamc.com/synthetic-test-split.pdf'}]
        save_market(self.root, value)
        result = self.service.view('159995.SZ')['performance']
        self.assertAlmostEqual(result['metrics']['window_return_pct'], 10)
        self.assertAlmostEqual(result['metrics']['max_drawdown_pct'], 0)
        self.assertEqual(result['curve'][1]['split_adjusted_close'], 100)
        self.assertEqual(len(result['actions_applied']), 1)

    def test_unexplained_split_like_drop_blocks_not_a_false_crash(self):
        save_market(self.root, payload((100, 50, 55)))
        result = self.service.view('159995.SZ')['performance']
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['curve'], [])
        self.assertTrue(all(value is None for value in result['metrics'].values()))

    def test_conflicting_split_multiplier_with_same_source_blocks(self):
        value = payload((100, 50, 55))
        action = {'symbol': '159995.SZ', 'kind': 'split', 'effective_date': '2026-10-13',
                  'units_multiplier': '2', 'captured_at': '2026-10-15T16:00:00+08:00',
                  'available_at': '2026-10-14T21:00:00+08:00', 'source_sha256': 'b' * 64,
                  'source_url': 'https://www.chinaamc.com/synthetic-test-split.pdf'}
        value['actions'] = [action, {**action, 'units_multiplier': '3'}]
        save_market(self.root, value)
        result = self.service.view('159995.SZ')['performance']
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['actions_applied'], [])

    def test_unknown_adjustment_unit_clock_or_origin_blocks_sample(self):
        for changes in ({'adjustment': 'qfq'}, {'captured_at': '2026-10-12T11:00:00+08:00', 'available_at': '2026-10-12T11:00:00+08:00'},
                        {'source_sha256': None}, {'open': True}, {'close': 'NaN'}):
            with self.subTest(changes=changes):
                value = payload()
                value['bars'][0].update(changes)
                save_market(self.root, value)
                result = self.service.view('159995.SZ')['performance']
                self.assertEqual(result['status'], 'blocked')
                self.assertTrue(result['rejected_rows'])

    def test_future_acquisition_never_backfilled_and_single_price_no_return(self):
        save_market(self.root, payload())
        result = ETFAnalytics(self.root, clock=lambda: '2026-10-14T16:00:00+08:00').view('159995.SZ')['performance']
        self.assertEqual(result['window']['bars'], 0)
        single = payload((100,))
        save_market(self.root, single)
        result = self.service.view('159995.SZ')['performance']
        self.assertEqual(result['window']['bars'], 1)
        self.assertIsNone(result['metrics']['window_return_pct'])

    def test_conflicting_same_clock_duplicate_fails_closed_latest_revision_allowed(self):
        value = payload()
        value['bars'].append({**value['bars'][0], 'open': '101', 'high': '101', 'low': '101', 'close': '101'})
        save_market(self.root, value)
        self.assertEqual(self.service.view('159995.SZ')['performance']['status'], 'blocked')
        value['bars'][-1].update(captured_at='2026-10-15T17:00:00+08:00', available_at='2026-10-15T17:00:00+08:00')
        save_market(self.root, value)
        result = self.service.view('159995.SZ')['performance']
        self.assertEqual(result['curve'][0]['close'], 101)
        self.assertEqual(result['revised_dates'], 1)

    def test_snapshot_tampering_cannot_supply_prices_or_official_holdings(self):
        value = payload()
        value['holdings_reports'] = [report()]
        path = save_market(self.root, value)
        path.write_bytes(path.read_bytes() + b' ')
        result = self.service.view('159995.SZ')
        self.assertEqual(result['holdings']['rows'], [])
        self.assertEqual(result['performance']['curve'], [])
        self.assertTrue(any(row['reason'] == 'saved_market_snapshot_integrity_failed' for row in result['gaps']))

    def test_official_holdings_priority_disclosure_clock_and_no_renormalizing_weights(self):
        value = payload(symbol='512480.SH')
        value['holdings_reports'] = [report('512480.SH')]
        save_market(self.root, value)
        adapter = ETFProfile(self.root, provider=Provider(), clock=lambda: '2026-10-15T16:00:00+08:00',
                             transport=lambda url, bound: OVERVIEW if 'jbgk' in url else holding_raw(code='688999'))
        adapter.snapshot('512480.SH', refresh=True)
        before = {str(path.relative_to(self.root)): sha256(path.read_bytes()).hexdigest() for path in self.root.rglob('*') if path.is_file()}
        result = self.service.view('512480.SH')
        holdings = result['holdings']
        self.assertEqual(holdings['status'], 'official_disclosure')
        self.assertEqual(len(holdings['rows']), 2)
        self.assertEqual(holdings['published_at'], '2026-08-31')
        self.assertEqual(holdings['report_period_end'], '2026-06-30')
        self.assertEqual(holdings['acquired_at'], '2026-10-15T16:00:00+08:00')
        self.assertAlmostEqual(holdings['reported_weight_sum_pct'], 19.27)
        self.assertEqual(holdings['provider_comparison']['only_third_party_codes'], ['688999'])
        self.assertFalse(holdings['current_daily_portfolio'])
        self.assertEqual(result['basic']['manager']['name'], '国联安基金')
        self.assertEqual(result['basic']['fields']['基金类型'], '指数型-股票')
        after = {str(path.relative_to(self.root)): sha256(path.read_bytes()).hexdigest() for path in self.root.rglob('*') if path.is_file()}
        self.assertEqual(before, after)

    def test_third_party_holdings_not_automatically_official_or_historical_exposure(self):
        adapter = ETFProfile(self.root, provider=Provider(), clock=lambda: '2026-10-15T16:00:00+08:00',
                             transport=lambda url, bound: OVERVIEW if 'jbgk' in url else holding_raw())
        adapter.snapshot('512480.SH', refresh=True)
        result = self.service.view('512480.SH')['holdings']
        self.assertEqual(result['status'], 'third_party_disclosure')
        self.assertIsNone(result['published_at'])
        self.assertEqual(result['rows'][0]['weight_pct_nav'], 10)
        self.assertFalse(result['latest_ever_disclosure_verified'])
        self.assertEqual(result['clocks']['publication_precision'], 'unknown')
        self.assertIsNone(result['clocks']['historical_public_available_at_assumed'])
        self.assertEqual(result['clocks']['project_acquired_at'], '2026-10-15T16:00:00+08:00')
        self.assertEqual(result['available_at'], result['clocks']['project_available_at'])
        self.assertFalse(result['clocks']['historical_reconstruction_only'])

    def test_historical_public_assumption_is_not_project_availability_before_capture(self):
        value = payload()
        official = report()
        official['captured_at'] = '2026-10-11T12:35:51.257291+08:00'
        official['availability_basis'] = 'conservative_next_day_research_cutoff_not_official_intraday_time'
        value['holdings_reports'] = [official]
        path = save_market(self.root, value)
        original = path.read_bytes()
        result = self.service.view('159995.SZ')['holdings']
        clocks = result['clocks']
        self.assertEqual(result['published_at'], '2026-08-31')
        self.assertEqual(clocks['publication_precision'], 'date_only')
        self.assertEqual(clocks['historical_public_available_at_assumed'], '2026-09-01T21:00:00+08:00')
        self.assertEqual(clocks['project_acquired_at'], '2026-10-11T12:35:51.257291+08:00')
        self.assertEqual(clocks['project_available_at'], '2026-10-11T12:35:51.257291+08:00')
        self.assertEqual(result['available_at'], clocks['project_available_at'])
        self.assertNotEqual(result['available_at'], clocks['historical_public_available_at_assumed'])
        self.assertEqual(clocks['public_availability_basis'], official['availability_basis'])
        self.assertTrue(clocks['historical_reconstruction_only'])
        self.assertEqual(result['available_at_semantics'], 'project_available_at_after_actual_capture')
        earlier = ETFAnalytics(self.root, clock=lambda: '2026-09-02T21:00:00+08:00').view('159995.SZ')
        self.assertEqual(earlier['holdings']['rows'], [])
        self.assertEqual(path.read_bytes(), original)

    def test_project_availability_waits_for_later_conservative_clock_when_needed(self):
        value = payload()
        official = report()
        official['captured_at'] = '2026-08-31T16:00:00+08:00'
        value['holdings_reports'] = [official]
        save_market(self.root, value)
        result = self.service.view('159995.SZ')['holdings']
        self.assertEqual(result['clocks']['project_acquired_at'], '2026-08-31T16:00:00+08:00')
        self.assertEqual(result['clocks']['project_available_at'], '2026-09-01T21:00:00+08:00')
        earlier = ETFAnalytics(self.root, clock=lambda: '2026-09-01T20:59:59+08:00').view('159995.SZ')
        self.assertEqual(earlier['holdings']['rows'], [])

    def test_provider_failure_reason_kept_without_guessing_older_holdings(self):
        class Cached:
            def snapshot(self, symbol, refresh=False):
                self.read = (symbol, refresh)
                return {'symbol': symbol, 'source_requests': 0, 'acquired_at': '2026-10-15T16:00:00+08:00',
                        'errors': [{'source': 'holdings', 'reason': 'HTTPError', 'http_status': 404,
                                    'source_url': 'https://fundf10.eastmoney.com/FundArchivesDatas.aspx'}]}
        cached = Cached()
        value = ETFAnalytics(self.root, profile=cached, clock=lambda: NOW).view('510300.SH')
        self.assertEqual(cached.read, ('510300.SH', False))
        self.assertEqual(value['holdings']['status'], 'unavailable')
        self.assertEqual(value['holdings']['acquisition_error']['http_status'], 404)

    def test_future_report_excluded_and_duplicate_holdings_weights_blocked(self):
        value = payload()
        value['holdings_reports'] = [report()]
        value['holdings_reports'][0]['captured_at'] = '2026-10-17T16:00:00+08:00'
        save_market(self.root, value)
        self.assertEqual(self.service.view('159995.SZ')['holdings']['rows'], [])
        value['holdings_reports'][0] = report()
        value['holdings_reports'][0]['rows'].append(deepcopy(value['holdings_reports'][0]['rows'][0]))
        save_market(self.root, value)
        self.assertEqual(self.service.view('159995.SZ')['holdings']['status'], 'blocked')

    def test_cached_unit_verified_turnover_and_raw_volume_only(self):
        at = '2026-10-14T14:00:03+08:00'
        calls = []
        def transport(url, **kwargs):
            calls.append(url)
            return universe_bytes() if url == UNIVERSE_URL else quote_bytes()
        live = ETFLive(self.root, clock=lambda: at, transport=transport)
        live.refresh_universe()
        live.quotes(['159995.SZ'])
        calls.clear()
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('no network')):
            result = self.service.view('159995.SZ')['liquidity']
        self.assertEqual(calls, [])
        self.assertEqual(result['status'], 'saved_observation')
        self.assertEqual(result['saved_quote']['turnover_cny'], 120000)
        self.assertEqual(result['saved_quote']['turnover_provider_unit'], 'CNY_10000')
        self.assertEqual(result['saved_quote']['volume_unit'], 'provider_raw_unverified')
        self.assertIsNone(result['saved_quote']['volume_shares'])

    def test_quote_cache_cannot_forge_amount_or_use_corrupt_original(self):
        live = ETFLive(self.root, clock=lambda: '2026-10-14T14:00:03+08:00',
                       transport=lambda url, **kw: universe_bytes() if url == UNIVERSE_URL else quote_bytes())
        live.refresh_universe()
        result = live.quotes(['159995.SZ'])
        path = live.private / 'quote-latest.json'
        result['rows'][0]['turnover_cny'] = 999999999
        path.write_text(json.dumps(result), encoding='utf8')
        self.assertEqual(self.service.view('159995.SZ')['liquidity']['saved_quote']['turnover_cny'], 120000)
        (live.private / 'raw' / (result['source_sha256'] + '.bin')).write_bytes(b'changed')
        self.assertIsNone(self.service.view('159995.SZ')['liquidity']['saved_quote'])

    def test_invalid_symbol_or_clock_never_reads_or_fetches(self):
        for symbol in ('159995', '../../secrets', '600519.SH', '510300.SZ', None):
            with self.subTest(symbol=symbol), self.assertRaises(ValueError):
                self.service.view(symbol)
        with self.assertRaises(ValueError):
            ETFAnalytics(self.root, clock=lambda: datetime(2026, 10, 16)).view('159995.SZ')

    def test_extreme_nonfinite_computation_cannot_escape_as_json_metric(self):
        value = payload(('1e-300', '1e300', '1e300'))
        value['full_action_history_verified'] = True
        save_market(self.root, value)
        result = self.service.view('159995.SZ')
        self.assertEqual(result['performance']['status'], 'blocked')
        self.assertEqual(result['performance']['curve'], [])
        self.assertTrue(all(item is None for item in result['performance']['metrics'].values()))
        json.dumps(result, allow_nan=False)


if __name__ == '__main__':
    unittest.main()
