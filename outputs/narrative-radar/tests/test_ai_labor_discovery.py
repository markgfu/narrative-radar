"""Offline frozen correction-pool mechanics; no semantic/denominator claims."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from backend.collection import ai_labor_discovery as module
from tests.test_ai_labor_probe import FixtureTransport, NOW, search_bytes, search_params, search_row

ROOT = Path(__file__).resolve().parents[1]


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.contract = self.root / 'config/ai_labor_discovery_correction_v021.json'
        self.contract.parent.mkdir(parents=True)
        self.contract.write_bytes((ROOT / 'config/ai_labor_discovery_correction_v021.json').read_bytes())

    def tearDown(self):
        self.tmp.cleanup()

    def collect(self, transport, run_id=None):
        return module.Discovery(self.root, transport=transport, clock=lambda: NOW).collect(run_id, 'parent-fixture')

    def test_preview_zero_requests_exact_contract_and_tamper_refusal(self):
        result = module.preview(self.root)
        self.assertEqual(result['network_requests'], 0)
        self.assertEqual(result['request_bounds'], {'search': 2, 'body': 20, 'total': 22})
        self.assertEqual([q['keyword'] for q in result['queries']], ['裁员', '失业'])
        self.assertFalse(result['denominator_eligible'])
        changed = json.loads(self.contract.read_text(encoding='utf8'))
        changed['queries'][0]['keyword'] = 'AI裁员'
        self.contract.write_text(json.dumps(changed, ensure_ascii=False), encoding='utf8')
        transport = FixtureTransport()
        with self.assertRaises(ValueError):
            self.collect(transport)
        self.assertEqual(transport.calls, [])

    def test_success_all_rows_bodies_crossquery_dedup_and_separate_discovery(self):
        row = search_row(1, publisher='自报媒体')
        transport = FixtureTransport({
            'search:correction-layoff:1': search_bytes([row, search_row(2)]),
            'search:correction-unemployment:1': search_bytes([row, search_row(3)]),
        })
        result = self.collect(transport)
        self.assertEqual(len(result['search_rows']), 4)
        self.assertEqual(len(result['documents']), 3)
        self.assertEqual(sum(op.startswith('body:') for _, op in transport.calls), 3)
        self.assertTrue(all(d['body_text'] for d in result['documents']))
        self.assertEqual(len(result['documents'][0]['query_memberships']), 2)
        self.assertEqual(result['documents'][0]['pool_memberships'], ['targeted_discovery_correction'])
        self.assertFalse(result['denominator_eligible'])
        self.assertIsNone(result['metrics'])
        self.assertEqual(result['model_calls'], 0)
        self.assertEqual(result['production_writes'], 0)
        self.assertFalse(result['schedule_created'])
        for url, op in transport.calls:
            if op.startswith('search:'):
                params = search_params(url)['param']['cmsArticleWebOld']
                self.assertEqual((params['pageIndex'], params['pageSize'], params['sort']), (1, 10, 'time'))
        rendered = json.dumps(module.summary(result), ensure_ascii=False)
        self.assertNotIn('"body_text"', rendered)
        self.assertNotIn('"raw_row"', rendered)

    def test_twenty_unique_bodies_and_twenty_two_total_request_budget(self):
        transport = FixtureTransport({
            'search:correction-layoff:1': search_bytes([search_row(i) for i in range(1, 11)]),
            'search:correction-unemployment:1': search_bytes([search_row(i) for i in range(11, 21)]),
        })
        collector = module.Discovery(self.root, transport=transport, clock=lambda: NOW)
        result = collector.collect('budget-fixture')
        self.assertEqual(len(transport.calls), 22)
        self.assertEqual(sum(op.startswith('body:') for _, op in transport.calls), 20)
        self.assertEqual(len(result['search_rows']), 20)
        raw, receipt = collector._request(search_row(21)['url'], 'body:em:' + search_row(21)['code'])
        self.assertIsNone(raw)
        self.assertEqual(receipt['status'], 'not_attempted_budget_exhausted')
        self.assertEqual(len(transport.calls), 22)

    def test_unsupported_route_preserved_without_body_or_zero_inference(self):
        rows = [search_row(1, url='https://example.com/a/news'), search_row(2, url=None), None]
        transport = FixtureTransport({'search:correction-layoff:1': search_bytes(rows)})
        result = self.collect(transport)
        self.assertEqual([r['raw_row'] for r in result['search_rows']], rows)
        self.assertEqual(len(result['documents']), 3)
        self.assertFalse(any(op.startswith('body:') for _, op in transport.calls))
        self.assertTrue(all(d['domain_eligible'] is None for d in result['documents']))
        self.assertTrue(all(d['target_membership'] is None for d in result['documents']))
        self.assertEqual(result['documents'][0]['body_fetch_status'], 'body_not_attempted_route_unsupported')

    def test_403_stops_provider_across_article_hosts_and_future_run(self):
        a, b = search_row(1), search_row(2)
        b['url'] = b['url'].replace('finance.', 'stock.')
        first_body = 'body:em:' + a['code']
        transport = FixtureTransport({'search:correction-layoff:1': search_bytes([a, b])},
                                     {first_body: (403, b'refused')})
        first = self.collect(transport, 'refused')
        self.assertEqual([op for _, op in transport.calls if op.startswith('body:')], [first_body])
        self.assertEqual(first['documents'][1]['body_fetch_status'], 'not_attempted_provider_stopped')
        self.assertTrue((self.root / '.private-social/ai-labor-probe/refusal_hold.json').exists())
        later_transport = FixtureTransport()
        later = self.collect(later_transport, 'new-run')
        self.assertEqual(later_transport.calls, [])
        self.assertEqual(later['status'], 'blocked_persistent_refusal_hold')
        self.assertFalse(later['denominator_eligible'])
        self.assertTrue(all(p['status'] == 'not_attempted_persistent_refusal_hold' for p in later['search_pages']))

    def test_over_ten_rows_all_retained_no_article_requests(self):
        rows = [search_row(i) for i in range(1, 12)]
        transport = FixtureTransport({'search:correction-layoff:1': search_bytes(rows),
                                     'search:correction-unemployment:1': search_bytes([search_row(12)])})
        result = self.collect(transport)
        self.assertEqual(len(result['search_rows']), 12)
        self.assertEqual([r['raw_row'] for r in result['search_rows'][:11]], rows)
        self.assertFalse(any(op.startswith('body:') for _, op in transport.calls))
        self.assertTrue(all(d['body_fetch_status'] == 'not_attempted_oversized_search_unknown' for d in result['documents']))

    def test_raw_source_contract_integrity_and_same_run_immutable(self):
        transport = FixtureTransport({'search:correction-layoff:1': search_bytes([search_row()])})
        result = self.collect(transport, 'immutable')
        module.read_saved(self.root, 'immutable')
        directory = Path(result['private_run_dir'])
        before = {str(p.relative_to(directory)): sha256(p.read_bytes()).hexdigest() for p in directory.rglob('*') if p.is_file()}
        calls = len(transport.calls)
        with self.assertRaises(FileExistsError):
            self.collect(transport, 'immutable')
        self.assertEqual(calls, len(transport.calls))
        self.assertEqual(before, {str(p.relative_to(directory)): sha256(p.read_bytes()).hexdigest() for p in directory.rglob('*') if p.is_file()})
        for filename, message in [('raw/001.raw', 'Raw integrity mismatch'),
                                  ('ai_labor_discovery.py', 'Code integrity mismatch'),
                                  ('frozen_contract.json', 'Contract integrity mismatch')]:
            path = directory / filename
            original = path.read_bytes()
            if filename.endswith('.json'):
                value = json.loads(original)
                value['tampered'] = True
                path.write_text(json.dumps(value), encoding='utf8')
            else:
                path.write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError, message):
                module.read_saved(self.root, 'immutable')
            path.write_bytes(original)


if __name__ == '__main__':
    unittest.main()
