from copy import deepcopy
from contextlib import closing
import json
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.product.etf_company_mentions import ETFCompanyMentions, digest, _pack

NOW = '2026-10-16T10:00:00+08:00'


def document(body, **changes):
    return {'body': body, 'body_hash': digest(body), 'body_complete': True,
            'title': '合成测试原文', 'url': 'https://example.com/source',
            'captured_at': '2026-10-15T08:00:00+08:00',
            'available_at': '2026-10-15T08:00:00+08:00',
            'published_at': '2026-10-15T07:00:00+08:00', **changes}


def holding(name='中芯国际', code='688981'):
    return {'status': 'official_disclosure', 'report_period_end': '2026-06-30',
            'source_url': 'https://example.com/official.pdf',
            'rows': [{'code': code, 'name': name, 'weight_pct_nav': 11.05}]}


class CompanyMentionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / 'catalog.sqlite'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE records(id TEXT PRIMARY KEY,payload TEXT)')
        self.docs = {}
        self.catalog = SimpleNamespace(path=self.path, documents={})
        self.product = SimpleNamespace(catalog=self.catalog, documents=lambda: self.docs)
        self.service = ETFCompanyMentions(self.root, self.product, clock=lambda: NOW)

    def tearDown(self):
        self.temp.cleanup()

    def record(self, body, quote, definition=None):
        original = document(body)
        self.docs['corpus:doc-1'] = original
        self.catalog.documents['doc-1'] = original
        start = body.index(quote)
        candidate = {'doc_id': 'doc-1', 'body_hash': original['body_hash'],
                     'url': original['url'], 'available_at': original['available_at'],
                     'edge': {'evidence': [{'quote': quote, 'start': start, 'end': start + len(quote)}]}}
        value = {'narrative_id': 'narrative-one', 'version': 1,
                 'definition': definition or {'title': 'AI提高产能', 'cause': 'AI应用', 'effect': '产能提高'},
                 'updated_at': '2026-10-15T09:00:00+08:00',
                 'evidence': [{'version': 1, 'relation': 'same_claim', 'candidate': candidate}]}
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT OR REPLACE INTO records VALUES(?,?)', ('narrative-one', _pack(value)))
        return value

    def test_exact_evidence_offsets_and_clocks_no_requests_or_writes(self):
        body = '😀开头。中芯国际称AI带动需求。更多说明。'
        self.record(body, '中芯国际称AI带动需求。')
        before = {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('no external read')):
            value = self.service.view('159995.SZ', holding())
        match = value['companies'][0]['matches'][0]
        self.assertEqual(match['match_kind'], 'linked_evidence')
        self.assertEqual(body[match['start']:match['end']], match['quote'])
        self.assertEqual(body[match['match_start']:match['match_end']], '中芯国际')
        self.assertEqual(match['body_hash'], digest(body))
        self.assertEqual(match['narrative_id'], 'narrative-one')
        self.assertEqual(value['companies'][0]['narrative_count'], 1)
        self.assertEqual(value['source_requests'], 0)
        self.assertEqual(value['model_calls'], 0)
        self.assertFalse(value['exposure_verified'])
        self.assertIsNone(value['correlation'])
        self.assertEqual(before, {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_linked_source_context_does_not_become_causal_evidence(self):
        self.record('华为介绍AI。中芯国际仅在文章背景名单中。', '华为介绍AI。')
        match = self.service.view('159995.SZ', holding())['companies'][0]['matches'][0]
        self.assertEqual(match['match_kind'], 'linked_source_context')
        self.assertFalse(match['narrative_stance_inferred'])

    def test_related_context_never_becomes_claim_evidence(self):
        record = self.record('中芯国际仅为背景。', '中芯国际仅为背景。')
        record['evidence'][0]['relation'] = 'related_context'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE records SET payload=?', (_pack(record),))
        match = self.service.view('159995.SZ', holding())['companies'][0]['matches'][0]
        self.assertEqual(match['match_kind'], 'linked_source_context')

    def test_per_source_occurrences_bounded_and_truncation_explicit(self):
        self.docs['one'] = document('中芯国际；' * 1000)
        value = self.service.view('159995.SZ', holding())
        self.assertEqual(value['companies'][0]['excerpt_count'], 3)
        self.assertEqual(value['scope']['max_excerpts_per_company_source'], 3)
        self.assertEqual(value['scope']['excerpt_limit_basis'], 'per_company_source_narrative_binding')
        self.assertTrue(value['scope']['snippet_truncated'])

    def test_fourth_evidence_mention_preferred_over_first_three_background_mentions(self):
        body = '中芯国际背景一。中芯国际背景二。中芯国际背景三。中芯国际称AI带动需求。'
        self.record(body, '中芯国际称AI带动需求。')
        value = self.service.view('159995.SZ', holding())
        matches = value['companies'][0]['matches']
        self.assertEqual(len(matches), 3)
        self.assertEqual(matches[0]['match_kind'], 'linked_evidence')
        self.assertEqual(matches[0]['match_start'], body.rindex('中芯国际'))
        self.assertEqual(sum(m['match_kind'] == 'linked_source_context' for m in matches), 2)
        self.assertTrue(value['scope']['snippet_truncated'])

    def test_each_narrative_binding_prefers_its_own_late_evidence(self):
        body = '中芯国际背景一。中芯国际背景二。中芯国际背景三。中芯国际AI需求。中芯国际产能扩张。'
        first = self.record(body, '中芯国际AI需求。')
        second = deepcopy(first)
        second['narrative_id'] = 'narrative-two'
        second['definition']['title'] = '产能观察'
        quote = '中芯国际产能扩张。'
        start = body.index(quote)
        second['evidence'][0]['candidate']['edge']['evidence'] = [{'start': start, 'end': start + len(quote), 'quote': quote}]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO records VALUES(?,?)', ('narrative-two', _pack(second)))
        matches = self.service.view('159995.SZ', holding())['companies'][0]['matches']
        strong = {m['narrative_id']: m['match_start'] for m in matches if m['match_kind'] == 'linked_evidence'}
        self.assertEqual(strong, {'narrative-one': body.index('中芯国际AI需求'), 'narrative-two': body.index('中芯国际产能扩张')})

    def test_linked_evidence_retained_ahead_of_earlier_candidate_limit(self):
        for index in range(110):
            self.docs['candidate-' + str(index)] = document('中芯国际候选' + str(index), url='https://example.com/' + str(index))
        self.record('中芯国际称AI带动需求。', '中芯国际称AI带动需求。')
        value = self.service.view('159995.SZ', holding())
        matches = value['companies'][0]['matches']
        self.assertEqual(len(matches), 100)
        self.assertEqual(matches[0]['match_kind'], 'linked_evidence')
        self.assertTrue(value['scope']['snippet_truncated'])

    def test_unlinked_material_has_no_narrative_identity(self):
        self.docs['material-1'] = document('中芯国际只是候选材料。')
        value = self.service.view('159995.SZ', holding())
        self.assertEqual(value['companies'][0]['narrative_count'], 0)
        self.assertEqual(value['companies'][0]['candidate_excerpt_count'], 1)
        self.assertEqual(value['companies'][0]['matches'][0]['match_kind'], 'candidate_material')
        self.assertIsNone(value['companies'][0]['matches'][0]['narrative_id'])

    def test_definition_is_saved_definition_not_external_evidence(self):
        self.record('只有其他内容。', '只有其他内容。', {'title': '中芯国际的AI观察'})
        match = self.service.view('159995.SZ', holding())['companies'][0]['matches'][0]
        self.assertEqual(match['match_kind'], 'definition')
        self.assertEqual(match['source_kind'], 'saved_definition')
        self.assertIsNone(match['url'])
        self.assertIsNone(match['published_at'])

    def test_incomplete_or_changed_or_future_body_excluded(self):
        self.docs['incomplete'] = document('中芯国际摘要', body_complete=False)
        self.docs['changed'] = document('中芯国际正文', body_hash='a' * 64)
        self.docs['future'] = document('中芯国际未来正文', captured_at='2027-01-01T00:00:00+08:00')
        value = self.service.view('159995.SZ', holding())
        self.assertEqual(value['companies'], [])
        self.assertEqual(value['scope']['skipped_incomplete_source_count'], 1)
        self.assertEqual(value['scope']['rejected_source_count'], 2)

    def test_incomplete_linked_document_counted_only_once(self):
        self.record('中芯国际摘要。', '中芯国际摘要。')
        self.docs['corpus:doc-1']['body_complete'] = False
        value = self.service.view('159995.SZ', holding())
        self.assertEqual(value['scope']['skipped_incomplete_source_count'], 1)
        self.assertEqual(value['companies'], [])

    def test_ascii_boundaries_and_numeric_codes_not_aliases(self):
        self.docs['one'] = document('said MAI AIx _AI AI_ and 688981; no exact company.', url='https://example.com/ascii')
        self.assertEqual(self.service.view('159995.SZ', holding('AI', '688981'))['companies'], [])
        self.docs['two'] = document(' (AI) is explicit.', url='https://example.com/exact')
        value = self.service.view('159995.SZ', holding('AI', '688981'))
        self.assertEqual(value['companies'][0]['excerpt_count'], 1)
        self.assertEqual(self.service.view('159995.SZ', holding('中芯国际', '688981'))['companies'], [])

    def test_unknown_supply_chain_never_inferred_from_cooccurrence(self):
        self.docs['one'] = document('中芯国际和华为共同出现在这篇材料里。')
        value = self.service.view('159995.SZ', holding())
        self.assertEqual([c['name'] for c in value['companies']], ['中芯国际'])
        self.assertEqual(value['relations']['upstream_count'], 0)
        self.assertEqual(value['relations']['downstream_count'], 0)
        self.assertEqual(value['relations']['status'], 'pending_verified_relationships')

    def test_tampered_link_span_downgrades_to_candidate(self):
        record = self.record('中芯国际是候选。', '中芯国际是候选。')
        record['evidence'][0]['candidate']['edge']['evidence'][0]['quote'] = '错误引用'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE records SET payload=?', (_pack(record),))
        value = self.service.view('159995.SZ', holding())
        match = value['companies'][0]['matches'][0]
        self.assertEqual(match['match_kind'], 'candidate_material')
        self.assertIsNone(match['narrative_id'])

    def test_empty_holdings_do_not_reuse_another_fund(self):
        self.docs['one'] = document('中芯国际和其他公司。')
        value = self.service.view('510300.SH', {'status': 'unavailable', 'rows': []})
        self.assertEqual(value['status'], 'holdings_unavailable')
        self.assertEqual(value['companies'], [])
        self.assertEqual(value['unmatched_companies'], [])

    def test_missing_stores_do_not_create_any_directories(self):
        empty = self.root / 'missing-root'
        product = SimpleNamespace(catalog=SimpleNamespace(path=empty / 'catalog.sqlite', documents={}), documents=lambda: {})
        value = ETFCompanyMentions(empty, product).view('159995.SZ', holding())
        self.assertEqual(value['status'], 'no_observed_mentions')
        self.assertFalse(empty.exists())

    def personal(self, *, reviewed=True, stale=False, tampered=False):
        path = self.root / 'tracking.sqlite'
        watch = {'id': 'topic-test', 'title': 'AI观察', 'revision': 2 if stale else 1}
        scan_watch = {**watch, 'revision': 1}
        body = '中芯国际的AI需求候选。'
        entry = {**document(body), 'id': 'ev-1', 'document_ref': 'saved-doc',
                 'match_passages': [{'start': 0, 'end': len(body), 'quote': body}]}
        scan = {'id': 'scan-test', 'watch_id': 'topic-test', 'definition_revision': 1,
                'definition': scan_watch, 'evidence': [entry]}
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript('CREATE TABLE watches(id TEXT,payload TEXT); CREATE TABLE scans(watch_id TEXT,payload TEXT,payload_hash TEXT); CREATE TABLE reviews(scan_id TEXT,payload TEXT);')
            db.execute('INSERT INTO watches VALUES(?,?)', ('topic-test', _pack(watch)))
            db.execute('INSERT INTO scans VALUES(?,?,?)', ('topic-test', _pack(scan), 'a' * 64 if tampered else digest(_pack(scan))))
            if reviewed:
                review = {'evidence_id': 'ev-1', 'body_hash': digest(body), 'definition_revision': 1,
                          'watch_id': 'topic-test', 'scan_id': 'scan-test', 'definition_hash': digest(_pack(scan_watch)),
                          'relation': 'same_claim'}
                db.execute('INSERT INTO reviews VALUES(?,?)', ('scan-test', _pack(review)))
        return ETFCompanyMentions(self.root, self.product, SimpleNamespace(path=path), clock=lambda: NOW)

    def test_current_personal_review_is_locally_linked_evidence(self):
        value = self.personal().view('159995.SZ', holding())
        match = value['companies'][0]['matches'][0]
        self.assertEqual(match['match_kind'], 'linked_evidence')
        self.assertEqual(match['narrative_id'], 'topic-test')
        self.assertEqual(match['narrative_relation'], 'same_claim')

    def test_stale_personal_scan_only_material_candidate(self):
        value = self.personal(stale=True).view('159995.SZ', holding())
        match = value['companies'][0]['matches'][0]
        self.assertEqual(match['match_kind'], 'candidate_material')
        self.assertIsNone(match['narrative_id'])

    def test_unreviewed_personal_scan_is_candidate(self):
        value = self.personal(reviewed=False).view('159995.SZ', holding())
        self.assertEqual(value['companies'][0]['matches'][0]['match_kind'], 'candidate_material')

    def test_tampered_scan_not_used(self):
        value = self.personal(tampered=True).view('159995.SZ', holding())
        self.assertEqual(value['companies'], [])
        self.assertIn('personal_scan_rejected', [g['reason'] for g in value['gaps']])


if __name__ == '__main__':
    unittest.main()
