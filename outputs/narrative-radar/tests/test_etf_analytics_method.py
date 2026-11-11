"""Source-byte and scope admission; no networking or formal store writes."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from backend.product.etf_analytics_service import ETFAnalyticsService, verified_method, DESCRIPTIVE

ROOT = Path(__file__).resolve().parents[1]


def analysis():
    return {'symbol': '159995.SZ', 'source_requests': 0, 'performance': {
        'metrics': {'window_return_pct': 10, 'current_drawdown_pct': -5, 'max_drawdown_pct': -10,
                    'sample_volatility_pct': 2, 'annualized_volatility_pct': 999},
        'status': 'provisional', 'curve': [{'date': '2026-10-14', 'drawdown_pct': -5}]},
        'holdings': {'top10_weight_pct': 60, 'rows': []}, 'gaps': []}


class ETFAnalyticsMethodTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def registry(self):
        method = json.loads((ROOT / 'research/etf_analytics_method_v1.json').read_text(encoding='utf8'))
        for source in method['sources']:
            path = self.root / (source['source_id'] + '.pdf')
            raw = ('synthetic source bytes for ' + source['source_id']).encode()
            path.write_bytes(raw)
            source.update(local_path=str(path), sha256=sha256(raw).hexdigest())
        path = self.root / 'research/etf_analytics_method_v1.json'
        path.parent.mkdir()
        raw = json.dumps(method, ensure_ascii=False).encode()
        path.write_bytes(raw)
        return path, method, sha256(raw).hexdigest()

    def test_reviewed_scope_has_five_descriptive_cards_and_no_local_paths(self):
        _, _, digest = self.registry()
        result = verified_method(self.root, expected_sha256=digest)
        self.assertEqual(set(result['runtime_gate']['enabled_metrics']), DESCRIPTIVE)
        serialized = json.dumps(result)
        self.assertNotIn(str(self.root), serialized)
        self.assertNotIn('local_path', serialized)
        self.assertFalse(result['narrative_linkage']['association_gate']['enabled'])

    def test_registry_or_original_source_tampering_blocks_admission(self):
        path, method, digest = self.registry()
        original = path.read_bytes()
        path.write_bytes(original + b' ')
        self.assertEqual(verified_method(self.root, expected_sha256=digest)['runtime_gate']['status'], 'blocked')
        path.write_bytes(original)
        Path(method['sources'][0]['local_path']).write_bytes(b'changed original')
        self.assertEqual(verified_method(self.root, expected_sha256=digest)['runtime_gate']['status'], 'blocked')

    def test_missing_method_removes_derived_values_and_curve_but_retains_source_rows(self):
        stats = Mock(); stats.view.return_value = analysis()
        service = ETFAnalyticsService(self.root, Mock(), analytics=stats, profile=Mock())
        result = service.view('159995.SZ')
        self.assertTrue(all(v is None for v in result['performance']['metrics'].values()))
        self.assertEqual(result['performance']['curve'], [])
        self.assertIsNone(result['holdings']['top10_weight_pct'])
        self.assertEqual(result['holdings']['rows'], [])
        self.assertEqual(result['gaps'][-1]['scope'], 'method')

    def test_enabled_definitions_still_never_enable_annualization(self):
        _, _, digest = self.registry()
        method = verified_method(self.root, expected_sha256=digest)
        stats = Mock(); stats.view.return_value = analysis()
        service = ETFAnalyticsService(self.root, Mock(), analytics=stats, profile=Mock())
        with patch('backend.product.etf_analytics_service.verified_method', return_value=method):
            result = service.view('159995.SZ')
        self.assertEqual(result['performance']['metrics']['window_return_pct'], 10)
        self.assertIsNone(result['performance']['metrics']['annualized_volatility_pct'])

    def test_company_recall_uses_same_etf_saved_holdings_after_watch_guard(self):
        calls = []
        stats = Mock(); stats.view.return_value = analysis()
        mentions = Mock()
        mentions.view.side_effect = lambda symbol, holdings: (calls.append((symbol, holdings)) or {
            'symbol': symbol, 'status': 'ready', 'companies': [], 'source_requests': 0, 'model_calls': 0})
        def require(symbol):
            calls.append('watched')
            if symbol != '159995.SZ':
                raise ValueError('not watched')
        service = ETFAnalyticsService(self.root, require, analytics=stats, profile=Mock(), mentions=mentions)
        result = service.view('159995.SZ')
        self.assertEqual(calls[0], 'watched')
        self.assertEqual(calls[1][0], '159995.SZ')
        self.assertEqual(calls[1][1]['rows'], [])
        self.assertEqual(result['narrative_mentions']['symbol'], '159995.SZ')
        with self.assertRaises(ValueError):
            service.view('512480.SH')
        self.assertEqual(mentions.view.call_count, 1)

    def test_failed_or_mismatched_company_recall_stays_unknown_and_preserves_prices(self):
        _, _, digest = self.registry()
        method = verified_method(self.root, expected_sha256=digest)
        stats = Mock(); stats.view.return_value = analysis()
        mentions = Mock()
        service = ETFAnalyticsService(self.root, Mock(), analytics=stats, profile=Mock(), mentions=mentions)
        for response in (ValueError('private/path/must/not/leak'),
                         {'symbol': '510300.SH', 'source_requests': 0, 'model_calls': 0},
                         {'symbol': '159995.SZ', 'source_requests': 1, 'model_calls': 0}):
            mentions.view.side_effect = response if isinstance(response, Exception) else None
            mentions.view.return_value = response if isinstance(response, dict) else None
            with patch('backend.product.etf_analytics_service.verified_method', return_value=method):
                result = service.view('159995.SZ')
            self.assertEqual(result['narrative_mentions']['status'], 'unavailable')
            self.assertNotIn('summary', result['narrative_mentions'])
            self.assertNotIn('private/path', json.dumps(result))
            self.assertEqual(result['performance']['metrics']['window_return_pct'], 10)

    def test_explicit_partial_refresh_retains_before_and_after_profile_versions(self):
        path = self.root / '.private-social/etf-onboarding-profile-v14/159995.SZ.snapshot.json'
        path.parent.mkdir(parents=True)
        before = json.dumps({'symbol': '159995.SZ', 'version': 'prior'}).encode()
        after = json.dumps({'symbol': '159995.SZ', 'version': 'new-partial'}).encode()
        path.write_bytes(before)
        profile = Mock()
        def capture(symbol, refresh):
            self.assertTrue(refresh)
            path.write_bytes(after)
            return {'symbol': symbol, 'status': 'partial', 'source_requests': 2}
        profile.snapshot.side_effect = capture
        stats = Mock(); stats.view.return_value = analysis()
        result = ETFAnalyticsService(self.root, Mock(), analytics=stats, profile=profile).refresh('159995.SZ')
        history = self.root / '.private-social/etf-analytics-profile-history/159995.SZ'
        self.assertEqual({p.read_bytes() for p in history.glob('*.json')}, {before, after})
        self.assertTrue(result['refresh']['prior_profile_retained'])
        self.assertEqual(result['source_requests'], 2)
        profile.snapshot.assert_called_once_with('159995.SZ', refresh=True)


if __name__ == '__main__':
    unittest.main()
