from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from backend.product.etf_monitor import ETFMonitor, BJC


class FakeProvider:
    def __init__(self, clock):
        self.clock = clock; self.calls = 0; self.universe_calls = 0
        self.last = 1.0; self.previous_close = 1.0; self.offset = 0
        self.extra = {}; self.failure = None; self.rows = None
        self.entered = None; self.release = None

    def universe(self):
        self.universe_calls += 1
        return {'rows': [
            {'symbol': '159995.SZ', 'name': '半导体ETF', 'exchange': 'SZ'},
            {'symbol': '510300.SH', 'name': '沪深300ETF', 'exchange': 'SH'},
            {'symbol': '512760.SH', 'name': '芯片ETF', 'exchange': 'SH'}]}

    def quotes(self, symbols):
        self.calls += 1
        if self.entered:
            self.entered.set(); self.release.wait(5)
        if self.failure: raise self.failure
        if self.rows is not None: return {'rows': self.rows}
        return {'rows': [self.quote(symbol) for symbol in symbols]}

    def quote(self, symbol):
        stamp = self.clock().isoformat()
        return {'symbol': symbol, 'name': '来自供应商的名称', 'last': self.last,
            'previous_close': self.previous_close,
            'change_pct': (self.last / self.previous_close - 1) * 100,
            'quote_at': (self.clock() + timedelta(seconds=self.offset)).isoformat(),
            'acquired_at': stamp, 'provider': 'fictional_test_provider',
            'source_sha256': sha256((stamp + symbol + str(self.last)).encode()).hexdigest(),
            'alert_eligible': True, 'turnover_cny': 1000, **self.extra}


class ETFMonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stamp = datetime(2026, 10, 14, 10, 0, tzinfo=BJC)
        self.clock = lambda: self.stamp
        self.provider = FakeProvider(self.clock)
        self.monitor = ETFMonitor(Path(self.tmp.name), self.provider, self.clock)

    def tearDown(self): self.tmp.cleanup()

    def step(self, seconds=60, last=None):
        self.stamp += timedelta(seconds=seconds)
        if last is not None: self.provider.last = last
        return self.monitor.poll()

    def day_alerts(self, state):
        return [a for a in state['alerts'] if a['rule_type'] == 'day_change_pct']

    def test_state_is_read_only_and_has_no_provider_calls(self):
        before = self.monitor.path.read_bytes()
        state = self.monitor.state()
        self.assertEqual(self.provider.calls, 0); self.assertEqual(self.provider.universe_calls, 0)
        self.assertEqual(self.monitor.path.read_bytes(), before)
        self.assertEqual([x['symbol'] for x in state['watchlist']], ['159995.SZ', '510300.SH'])
        self.assertEqual(state['methodology']['model_calls'], 0)
        self.assertFalse(state['methodology']['exchange_holiday_calendar_verified'])

    def test_poll_ttl_is_shared_between_instances_and_rules_do_not_bypass_it(self):
        self.monitor.poll(); self.stamp += timedelta(seconds=54)
        other = ETFMonitor(Path(self.tmp.name), self.provider, self.clock)
        self.assertTrue(other.poll()['polling']['cached'])
        other.set_rules({'day_change_pct': 3, 'minute_change_pct': 0.8}, 1)
        self.assertTrue(other.poll()['polling']['cached']); self.assertEqual(self.provider.calls, 1)
        self.stamp += timedelta(seconds=1)
        self.assertFalse(other.poll()['polling']['cached']); self.assertEqual(self.provider.calls, 2)

    def test_concurrent_tabs_do_not_duplicate_provider_call(self):
        self.provider.entered = threading.Event(); self.provider.release = threading.Event()
        result = []
        thread = threading.Thread(target=lambda: result.append(self.monitor.poll()))
        thread.start(); self.assertTrue(self.provider.entered.wait(2))
        concurrent = self.monitor.poll()
        self.assertTrue(concurrent['polling']['in_progress']); self.assertEqual(self.provider.calls, 1)
        self.provider.release.set(); thread.join(5)
        self.assertFalse(thread.is_alive()); self.assertEqual(len(result), 1)

    def test_first_above_deduplicated_acknowledged_drop_and_recross(self):
        self.provider.last = 1.03
        state = self.monitor.poll(); alerts = self.day_alerts(state)
        self.assertEqual(len(alerts), 2)
        self.assertTrue(all(a['first_observation'] for a in alerts))
        self.assertTrue(all(not a['exact_crossing_time_known'] for a in alerts))
        self.monitor.acknowledge(alerts[0]['id'])
        state = self.step(last=1.04)
        self.assertEqual(len(self.day_alerts(state)), 2)
        self.assertEqual(next(a for a in state['alerts'] if a['id'] == alerts[0]['id'])['status'], 'acknowledged')
        self.step(last=1.01); state = self.step(last=1.035)
        self.assertEqual(len(self.day_alerts(state)), 4)
        self.assertFalse(self.day_alerts(state)[0]['first_observation'])

    def test_negative_change_uses_absolute_threshold(self):
        self.provider.last = 0.97
        state = self.monitor.poll()
        self.assertEqual(len(self.day_alerts(state)), 2)
        self.assertLess(state['alerts'][0]['value_pct'], 0)

    def test_stale_future_unknown_naive_and_provider_rejected_quotes_never_alert(self):
        for extra in ({'quote_at': '2026-10-14T09:50:00+08:00'},
                      {'quote_at': 'future'},
                      {'quote_at': None}, {'quote_at': '2026-10-14T10:00:00'},
                      {'acquired_at': None}, {'alert_eligible': False}):
            with self.subTest(extra=extra):
                if extra.get('quote_at') == 'future':
                    extra = {'quote_at': (self.stamp + timedelta(seconds=66)).isoformat()}
                self.provider.last = 1.1; self.provider.extra = extra
                state = self.step()
                self.assertFalse(state['alerts'])
                self.assertTrue(all(not q['alert_eligible'] for q in state['quotes']))

    def test_offhours_and_weekends_cannot_alert(self):
        for stamp in (datetime(2026, 10, 14, 12, 0, tzinfo=BJC),
                      datetime(2026, 10, 14, 16, 0, tzinfo=BJC),
                      datetime(2026, 10, 17, 10, 0, tzinfo=BJC)):
            self.stamp = stamp; self.provider.last = 1.1
            state = self.monitor.poll()
            self.assertFalse(state['alerts']); self.assertTrue(all(not q['alert_eligible'] for q in state['quotes']))

    def test_invalid_observation_never_clears_active_crossing(self):
        self.provider.last = 1.03; first = self.monitor.poll()
        self.provider.extra = {'quote_at': None}
        self.step(last=1.0)
        self.provider.extra = {}; later = self.step(last=1.04)
        self.assertEqual(len(self.day_alerts(later)), len(self.day_alerts(first)))

    def test_minute_alert_uses_actual_60_to_180_second_window(self):
        self.monitor.poll()
        state = self.step(55, 1.006)
        self.assertFalse([a for a in state['alerts'] if a['rule_type'] == 'minute_change_pct'])
        state = self.step(55, 1.012)
        alerts = [a for a in state['alerts'] if a['rule_type'] == 'minute_change_pct']
        self.assertEqual(len(alerts), 2)
        self.assertEqual(alerts[0]['comparison']['elapsed_seconds'], 110)
        self.assertAlmostEqual(alerts[0]['value_pct'], 1.2)
        self.assertIn('from_observation_id', alerts[0]['comparison'])

    def test_long_gap_or_lunch_break_cannot_make_minute_return(self):
        self.monitor.poll(); state = self.step(181, 1.01)
        self.assertFalse([a for a in state['alerts'] if a['rule_type'] == 'minute_change_pct'])
        self.stamp = datetime(2026, 10, 14, 11, 29, tzinfo=BJC); self.provider.last = 1.0
        self.monitor.poll(); self.stamp = datetime(2026, 10, 14, 13, 0, tzinfo=BJC); self.provider.last = 1.01
        state = self.monitor.poll()
        self.assertFalse([a for a in state['alerts'] if a['rule_type'] == 'minute_change_pct'])

    def test_failure_preserves_saved_quote_but_marks_it_stale_and_keeps_active(self):
        self.provider.last = 1.03; initial = self.monitor.poll()
        self.provider.failure = RuntimeError('secret_token=do_not_echo')
        failed = self.step()
        self.assertEqual(failed['polling']['status'], 'failed')
        self.assertFalse(failed['quotes'][0]['fresh'])
        self.assertIn('latest_poll_failed', failed['quotes'][0]['ineligible_reasons'])
        self.assertEqual(failed['quotes'][0]['observation_id'], initial['quotes'][0]['observation_id'])
        self.assertNotIn('do_not_echo', str(failed))
        self.provider.failure = None; later = self.step(last=1.04)
        self.assertEqual(len(self.day_alerts(later)), 2)

    def test_missing_and_invalid_symbols_have_separate_coverage(self):
        self.monitor.poll()
        self.provider.rows = [self.provider.quote('159995.SZ') | {'last': 0}]
        state = self.step()
        self.assertEqual(state['coverage']['invalid_symbols'], ['159995.SZ'])
        self.assertEqual(state['coverage']['missing_symbols'], ['510300.SH'])
        self.assertTrue(all(not q['fresh'] for q in state['quotes']))

    def test_nonfinite_prices_inconsistent_percent_and_missing_hash_are_rejected(self):
        for extra in ({'last': float('nan')}, {'last': float('inf')}, {'previous_close': 0},
                      {'last': True}, {'change_pct': 80}, {'source_sha256': None}):
            self.provider.extra = extra; state = self.step()
            self.assertEqual(state['polling']['status'], 'failed')
            self.assertFalse(state['quotes']); self.assertFalse(state['alerts'])

    def test_watchlist_validates_exact_cached_etf_and_revision_and_limit(self):
        state = self.monitor.set_watchlist(['512760.SH'], 1)
        self.assertEqual(state['revision'], 2); self.assertEqual(self.provider.calls, 0)
        for symbols in (['600000.SH'], ['512760.SH', '512760.SH'], ['../../config'], [], ['512760.SH'] * 9):
            with self.subTest(symbols=symbols), self.assertRaises(ValueError):
                self.monitor.set_watchlist(symbols, 2)
        with self.assertRaises(ValueError): self.monitor.set_watchlist(['159995.SZ'], 1)
        self.assertEqual(self.monitor.state()['revision'], 2)
        self.monitor.poll(); self.assertEqual(self.provider.calls, 1)
        self.monitor.set_watchlist(['159995.SZ'], 2)
        self.monitor.poll(); self.assertEqual(self.provider.calls, 2)

    def test_rules_validate_positive_finite_known_parameters_and_explicit_revision(self):
        for rules in ({'day_change_pct': 0, 'minute_change_pct': 0.5},
                      {'day_change_pct': float('inf'), 'minute_change_pct': 0.5},
                      {'day_change_pct': 2, 'minute_change_pct': 11},
                      {'day_change_pct': 2, 'minute_change_pct': 0.5, 'path': 'x'}):
            with self.assertRaises(ValueError): self.monitor.set_rules(rules, 1)
        changed = self.monitor.set_rules({'day_change_pct': 3, 'minute_change_pct': 0.8}, 1)
        self.assertEqual(changed['rules']['version'], 2)
        with self.assertRaises(ValueError): self.monitor.set_rules({'day_change_pct': 4, 'minute_change_pct': 0.8}, True)
        with self.assertRaises(ValueError): self.monitor.acknowledge('../../config')

    def test_history_has_only_actual_deduplicated_eligible_same_day_points(self):
        self.monitor.poll(); self.provider.offset = -60
        self.step(last=1.002)  # Same supplier timestamp, separate capture version.
        self.provider.offset = 0; self.step(last=1.004)
        self.provider.extra = {'quote_at': None}; self.step(last=1.006)
        history = self.monitor.history('159995.SZ')
        self.assertEqual(len(history['rows']), 2)
        self.assertEqual(len({q['quote_at'] for q in history['rows']}), 2)
        self.assertFalse(history['interpolated']); self.assertEqual(history['model_calls'], 0)
        calls = self.provider.calls; self.monitor.history('159995.SZ')
        self.assertEqual(calls, self.provider.calls)
        with self.assertRaises(ValueError): self.monitor.history('600000.SH')
        with self.assertRaises(ValueError): self.monitor.history('../../config')
        with self.assertRaises(ValueError): self.monitor.history('159995.SZ', 10000)
        self.stamp += timedelta(days=1)
        self.assertFalse(self.monitor.history('159995.SZ')['rows'])

    def test_immutable_snapshots_retain_acquired_and_supplier_time_and_hash(self):
        self.monitor.poll(); self.step(last=1.004)
        with closing(sqlite3.connect(self.monitor.path)) as db:
            count = db.execute('SELECT COUNT(*) FROM observations').fetchone()[0]
            original = db.execute('SELECT payload FROM observations ORDER BY seq LIMIT 1').fetchone()[0]
        self.assertEqual(count, 4)
        self.monitor.state(); self.monitor.poll()
        with closing(sqlite3.connect(self.monitor.path)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM observations').fetchone()[0], count)
            self.assertEqual(db.execute('SELECT payload FROM observations ORDER BY seq LIMIT 1').fetchone()[0], original)
        self.assertIn('source_sha256', original); self.assertIn('identity_sha256', original)

    def test_saved_quote_tampering_fails_closed_for_state_and_history(self):
        self.monitor.poll()
        with closing(sqlite3.connect(self.monitor.path)) as db:
            row = db.execute('SELECT seq,payload FROM observations WHERE symbol=? ORDER BY seq DESC LIMIT 1', ('159995.SZ',)).fetchone()
            payload = json.loads(row[1]); payload['last'] = 123.0
            db.execute('UPDATE observations SET payload=? WHERE seq=?', (json.dumps(payload), row[0])); db.commit()
        with self.assertRaises(ValueError): self.monitor.state()
        with self.assertRaises(ValueError): self.monitor.history('159995.SZ')

    def test_duplicate_or_backward_quote_timestamp_cannot_clear_active_state(self):
        self.provider.last = 1.03; initial = self.monitor.poll()
        self.provider.offset = -60; self.step(last=1.0)  # Reused supplier time, not a new threshold check.
        self.provider.offset = 0; later = self.step(last=1.04)
        self.assertEqual(len(self.day_alerts(later)), len(self.day_alerts(initial)))

    def test_rule_change_and_new_market_day_have_versioned_new_baselines(self):
        self.provider.last = 1.03; self.monitor.poll()
        self.monitor.set_rules({'day_change_pct': 2.5, 'minute_change_pct': 0.5}, 1)
        changed = self.step()
        self.assertEqual(len(self.day_alerts(changed)), 4)
        self.assertEqual(self.day_alerts(changed)[0]['rule_version'], 2)
        self.stamp += timedelta(days=1); next_day = self.monitor.poll()
        self.assertEqual(len(self.day_alerts(next_day)), 6)
        self.assertTrue(self.day_alerts(next_day)[0]['first_observation'])

    def test_acquisition_completion_clock_is_used_for_freshness(self):
        provider = self.provider
        original = provider.quotes
        def delayed(symbols):
            self.stamp += timedelta(seconds=10)
            return original(symbols)
        provider.quotes = delayed
        state = self.monitor.poll()
        self.assertTrue(all(q['alert_eligible'] for q in state['quotes']))
        self.assertEqual(state['polling']['last_attempt_at'], '2026-10-14T10:00:00+08:00')
        self.assertEqual(state['polling']['last_success_at'], '2026-10-14T10:00:10+08:00')

    def test_excessive_or_duplicate_response_rows_are_rejected(self):
        row = self.provider.quote('159995.SZ')
        self.provider.rows = [row, row]
        state = self.monitor.poll()
        self.assertEqual(state['coverage']['invalid_symbols'], ['159995.SZ'])
        self.assertFalse(state['alerts']); self.assertFalse(state['quotes'])
        self.provider.rows = [row] * 9; state = self.step()
        self.assertEqual(state['polling']['status'], 'failed'); self.assertFalse(state['quotes'])


if __name__ == '__main__': unittest.main()
