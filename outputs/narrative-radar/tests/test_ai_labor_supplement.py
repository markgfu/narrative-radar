"""Offline tests for one exact observed-article supplement; no live acquisition."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.collection import ai_labor_supplement as mod
from backend.collection.ai_labor_probe import digest, serialized

ROOT = Path(__file__).resolve().parents[1]
URL = f"https://auto.eastmoney.com/a/{mod.TARGET_CODE}.html"
NOW = "2026-10-15T17:05:00+08:00"


def html():
    return ('<html><head><title>原题 _ 东方财富网</title></head><body><h1>原题</h1>'
            '<div class="time">2026年10月15日 13:10</div><div class="item">来源：新京报</div>'
            '<div id="ContentBody"><p>工厂新增岗位。人工智能提升生产效率。</p></div></body></html>').encode()


class SupplementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        config = self.root / mod.CONTRACT
        config.parent.mkdir(parents=True)
        config.write_bytes((ROOT / mod.CONTRACT).read_bytes())
        self.contract = mod.load_contract(self.root)
        self.original = dict(self.contract['target'], body_text='', body_chars=0)
        self.parent_patch = patch.object(mod, '_parent', return_value=({}, self.original))
        self.parent_patch.start()

    def tearDown(self):
        self.parent_patch.stop()
        self.temp.cleanup()

    def collect(self, transport=None):
        return mod.collect(self.root, run_id='fixture-supplement', transport=transport or (lambda u: (200, html(), {})), clock=lambda: NOW)

    def client(self, name='client'):
        return mod.ExactClient(self.root, self.root / name, clock=lambda: NOW)

    def test_exact_code_only_not_general_auto_permission(self):
        self.assertEqual(mod.exact_url(URL.replace('https:', 'http:')), URL)
        for bad in [URL.replace(mod.TARGET_CODE, '202610153896747554'), URL+'?a=1', URL+'#x',
                    URL.replace('auto.eastmoney.com', 'auto.eastmoney.com.evil.test'),
                    URL.replace('auto.', 'user@auto.'), URL+'\n', URL.replace('.com/', '.com:8080/')]:
            self.assertIsNone(mod.exact_url(bad))

    def test_success_binds_raw_body_minute_actual_availability_and_no_metrics(self):
        result = self.collect()
        self.assertEqual(len(result['requests']), 1)
        doc = result['documents'][0]
        self.assertEqual(doc['published_at'], '2026-10-15T13:10:00+08:00')
        self.assertEqual(doc['available_at'], NOW)
        self.assertTrue(doc['search_page_minute_matches'])
        self.assertEqual(doc['page_publisher_reported'], '新京报')
        self.assertFalse(doc['metric_eligible'])
        self.assertFalse(doc['denominator_eligible'])
        self.assertIsNone(doc['edited_at'])
        self.assertFalse(doc['body_complete'])
        self.assertEqual(mod.read_saved(self.root, result['run_id']), result)

    def test_same_code_observed_redirect_only_and_changed_code_not_requested(self):
        for changed in [False, True]:
            target = URL.replace('auto.', 'finance.')
            if changed:
                target = target.replace(mod.TARGET_CODE, '202610153896747554')
            calls = []
            def transport(u):
                calls.append(u)
                return (302, b'redirect', {'Location': target}) if u == URL else (200, html(), {})
            client = mod.ExactClient(self.root, self.root / str(changed), transport=transport, clock=lambda: NOW)
            doc = client.fetch(URL, self.original['provider_publication_times'])
            self.assertEqual(len(calls), 1 if changed else 2)
            self.assertEqual(doc['body_chars'] > 0, not changed)
            if changed:
                self.assertEqual(doc['body_fetch_status'], 'redirect_outside_exact_article_preserved')

    def test_redirect_budget_no_fourth_request(self):
        hosts = ['auto', 'finance', 'stock', 'biz']
        calls = []
        def transport(u):
            calls.append(u)
            index = hosts.index(u.split('://')[1].split('.')[0])
            return 302, b'redirect', {'Location': URL.replace('auto.', hosts[index+1]+'.')}
        result = self.collect(transport)
        self.assertEqual(len(calls), 3)
        self.assertEqual(result['documents'][0]['body_fetch_status'], 'redirect_hop_budget_exhausted')

    def test_shared_refusal_all_statuses_no_new_client_retry(self):
        for status in [401, 403, 429]:
            root = self.root / str(status)
            calls = []
            def transport(u):
                calls.append(u)
                return status, b'denied', {}
            client = mod.ExactClient(root, root / 'one', transport=transport, clock=lambda: NOW)
            client.fetch(URL, [])
            second = mod.ExactClient(root, root / 'two', transport=transport, clock=lambda: NOW)
            doc = second.fetch(URL, [])
            self.assertEqual(len(calls), 1)
            self.assertEqual(doc['body_fetch_status'], 'not_attempted_shared_refusal_hold')
            self.assertEqual(json.loads(client.hold.read_text())['http_status'], status)

    def test_failure_is_retained_and_claim_prevents_new_run_retry(self):
        calls = []
        def transport(u):
            calls.append(u)
            raise TimeoutError('fixture')
        result = self.collect(transport)
        self.assertEqual(result['documents'][0]['body_fetch_status'], 'transport_error_no_retry')
        with self.assertRaises(FileExistsError):
            mod.collect(self.root, run_id='different-run', transport=transport, clock=lambda: NOW)
        self.assertEqual(len(calls), 1)

    def test_existing_hold_zero_requests(self):
        hold = self.root / '.private-social/ai-labor-probe/refusal_hold.json'
        hold.parent.mkdir(parents=True)
        hold.write_text('{"active":true}')
        calls = []
        result = self.collect(lambda u: calls.append(u))
        self.assertEqual(calls, [])
        self.assertEqual(result['documents'][0]['body_fetch_status'], 'not_attempted_shared_refusal_hold')

    def test_raw_and_rehashed_fabricated_time_both_reject(self):
        result = self.collect()
        directory = Path(result['private_run_dir'])
        raw = directory / 'raw/001.raw'
        original = raw.read_bytes()
        raw.write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'raw or exact route'):
            mod.read_saved(self.root, result['run_id'])
        raw.write_bytes(original)
        result['documents'][0]['published_at'] = '2026-10-14T00:00:00+08:00'
        (directory / 'result.json').write_bytes(serialized(result))
        receipt = json.loads((directory / 'receipt.json').read_text())
        receipt['result_sha256'] = digest(serialized(result))
        (directory / 'receipt.json').write_bytes(serialized(receipt))
        with self.assertRaisesRegex(ValueError, 'parsed text or time'):
            mod.read_saved(self.root, result['run_id'])

    def test_parent_change_prevents_claim_and_network(self):
        self.parent_patch.stop()
        calls = []
        with patch.object(mod, 'parent_saved', side_effect=ValueError('parent integrity')):
            with self.assertRaisesRegex(ValueError, 'parent integrity'):
                self.collect(lambda u: calls.append(u))
        self.parent_patch.start()
        self.assertEqual(calls, [])
        self.assertFalse((self.root / mod.BASE / 'claims').exists())


if __name__ == '__main__':
    unittest.main()
