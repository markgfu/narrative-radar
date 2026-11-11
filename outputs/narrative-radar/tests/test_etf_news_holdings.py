from copy import deepcopy
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from backend.adapters.etf_news_holdings import ETFNewsHoldings, normalize
from tests.test_etf_profile import holding_raw

NOW = '2026-10-19T13:40:53+08:00'
URL = 'https://fundf10.eastmoney.com/FundArchivesDatas.aspx?type=jjcc&code=510300&topline=100&year=2026&month=&rt=0.7230496185271092'


def receipt(raw):
    return {'url': URL, 'status': 200, 'sha256': sha256(raw).hexdigest(), 'captured_at': NOW,
            'headers': {'Referer': 'https://fundf10.eastmoney.com/ccmx_510300.html', 'X-Requested-With': 'XMLHttpRequest'}}


class ETFNewsHoldingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.raw = holding_raw(symbol='510300')
        self.calls = []
        def transport(url, bound, headers):
            self.calls.append((url, bound, deepcopy(headers)))
            return self.raw
        self.client = ETFNewsHoldings(self.root, clock=lambda: NOW, transport=transport)

    def tearDown(self):
        self.temp.cleanup()

    def test_read_is_pure_and_never_creates_an_attempt(self):
        value = self.client.snapshot('510300.SH')
        self.assertEqual(value['attempt_state'], 'not_attempted')
        self.assertEqual(value['source_requests'], 0)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_actual_route_preserved_with_old_table_algorithm_and_unknown_publication(self):
        value = normalize(self.raw, '510300.SH', receipt(self.raw))
        self.assertEqual(value['source_url'], URL)
        self.assertEqual(value['rows'][0]['source_url'], URL)
        self.assertEqual(value['report_period_end'], '2026-06-30')
        self.assertIsNone(value['published_at'])
        self.assertTrue(value['non_official'])
        self.assertFalse(value['economic_exposure_verified'])
        self.assertFalse(value['current_daily_portfolio'])

    def test_single_explicit_request_followed_by_verified_network_free_reads(self):
        value = self.client.snapshot('510300.SH', refresh=True)
        self.assertEqual(value['source_requests'], 1)
        self.assertEqual(len(self.calls), 1)
        self.assertIn('&rt=0.', self.calls[0][0])
        self.assertEqual(self.calls[0][2]['Referer'], 'https://fundf10.eastmoney.com/ccmx_510300.html')
        before = {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('no HTTP')):
            cached = self.client.snapshot('510300.SH')
        self.assertEqual(cached['source_requests'], 0)
        self.assertEqual(cached['source_sha256'], value['source_sha256'])
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_bounded_probe_import_reuses_actual_raw_without_http(self):
        value = self.client.import_probe('510300.SH', self.raw, receipt(self.raw))
        self.assertEqual(value['source_sha256'], sha256(self.raw).hexdigest())
        self.assertEqual(self.calls, [])
        self.assertEqual(self.client.snapshot('510300.SH')['rows'], value['rows'])

    def test_identity_hash_route_future_and_header_mismatches_are_rejected(self):
        for changes in ({'sha256': 'f' * 64}, {'url': URL.replace('510300', '159995')},
                        {'url': URL.replace('fundf10.eastmoney.com', 'localhost')},
                        {'captured_at': '2027-10-19T13:00:00+08:00'},
                        {'headers': {'Referer': 'https://attacker.test', 'X-Requested-With': 'XMLHttpRequest'}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.client.import_probe('510300.SH', self.raw, {**receipt(self.raw), **changes})
        with self.assertRaises(ValueError):
            self.client.import_probe('510300.SH', holding_raw(symbol='159995'), receipt(holding_raw(symbol='159995')))

    def test_changed_original_or_normalized_weight_is_detected(self):
        self.client.import_probe('510300.SH', self.raw, receipt(self.raw))
        target = self.client.private / '510300.SH.json'
        payload = json.loads(target.read_text(encoding='utf8'))
        payload['value']['rows'][0]['weight_pct_nav'] += 1
        target.write_text(json.dumps(payload), encoding='utf8')
        with self.assertRaises(ValueError):
            self.client.snapshot('510300.SH')
        self.client.import_probe('510300.SH', self.raw, receipt(self.raw))
        (self.client.private / 'raw' / (sha256(self.raw).hexdigest() + '.bin')).write_bytes(self.raw + b' ')
        with self.assertRaises(ValueError):
            self.client.snapshot('510300.SH')

    def test_failed_response_keeps_original_and_no_read_retry(self):
        def transport(url, maximum, headers):
            self.calls.append(url)
            raise urllib.error.HTTPError(url, 403, 'denied', {}, io.BytesIO(b'not allowed'))
        self.client.transport = transport
        value = self.client.snapshot('510300.SH', refresh=True)
        self.assertEqual(value['http_status'], 403)
        self.assertEqual(self.client.snapshot('510300.SH')['http_status'], 403)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual((self.client.private / 'raw' / (sha256(b'not allowed').hexdigest() + '.bin')).read_bytes(), b'not allowed')

    def test_parse_failure_is_not_zero_holdings_and_keeps_raw(self):
        self.raw = b'not a valid fund table'
        value = self.client.snapshot('510300.SH', refresh=True)
        self.assertEqual(value['status'], 'unavailable')
        self.assertEqual(value['attempt_state'], 'failed')
        self.assertTrue((self.client.private / 'raw' / (sha256(self.raw).hexdigest() + '.bin')).is_file())
        self.assertEqual(len(self.calls), 1)

    def test_failed_explicit_refresh_preserves_previous_usable_snapshot(self):
        first = self.client.snapshot('510300.SH', refresh=True)
        target = self.client.private / '510300.SH.json'
        before = target.read_bytes()
        self.raw = b'changed provider format'
        failure = self.client.snapshot('510300.SH', refresh=True)
        self.assertEqual(failure['attempt_state'], 'failed')
        self.assertEqual(target.read_bytes(), before)
        saved = self.client.snapshot('510300.SH')
        self.assertEqual(saved['source_sha256'], first['source_sha256'])
        self.assertEqual(saved['attempt_state'], 'failed')


if __name__ == '__main__':
    unittest.main()
