"""Personal fragments stay separate from full-source ETF company mentions."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend.product.etf_company_mentions import ETFCompanyMentions, digest, _pack
from backend.product.narrative_notes import NarrativeNotes
from backend.product.narrative_tracking import NarrativeTracking
from tests.test_narrative_tracking import Monitor, Onboarding, Research, Registry
from tests.test_etf_company_mentions import document, holding, NOW


class PersonalExcerptMentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.catalog_path = self.root / 'catalog.sqlite'
        with closing(sqlite3.connect(self.catalog_path)) as db, db:
            db.execute('CREATE TABLE records(id TEXT PRIMARY KEY,payload TEXT)')
        self.docs = {}
        self.catalog = SimpleNamespace(path=self.catalog_path, documents={}, summary=self.summary)
        self.product = SimpleNamespace(catalog=self.catalog, documents=lambda: self.docs)
        self.tracking = NarrativeTracking(self.root, self.product, Onboarding(), Monitor(), Research(), Registry(), clock=lambda: NOW)
        self.source = {'body': '开始😀。中芯国际采用AI工具可能改变人力投入。后续待核。',
            'title': '来源介绍', 'body_kind': 'feed_content', 'source_name': '已存来源',
            'selection': {'kind': 'subscription', 'id': 'subscription-item-' + '1' * 24, 'version_id': '2' * 64},
            'url': 'https://example.org/original', 'feed_kind': 'blog',
            'captured_at': NOW, 'published_at': '2026-10-15T07:00:00+08:00'}
        self.source['body_hash'] = digest(self.source['body'])
        self.notes = NarrativeNotes(self.root, lambda _: deepcopy(self.source), self.tracking, clock=lambda: NOW)
        self.service = ETFCompanyMentions(self.root, self.product, self.tracking, clock=lambda: NOW)

    def tearDown(self):
        self.tmp.cleanup()

    def summary(self):
        with closing(sqlite3.connect(self.catalog_path)) as db:
            records = [json.loads(row[0]) for row in db.execute('SELECT payload FROM records')]
        return {'records': records, 'candidates': [], 'revision': 1, 'scope': {'dataset_id': 'fixture', 'as_of': NOW}}

    def seed(self, kind='saved_excerpt', watch=None):
        body = self.source['body']
        fields = dict(kind=kind, text=body, comment='', selection=self.source['selection'], source_start=0, source_end=len(body), playback_seconds=None)
        if kind == 'podcast_note':
            self.source['feed_kind'] = 'podcast'
            fields.update(source_start=None, source_end=None, playback_seconds=20)
        elif kind in {'idea', 'pasted_excerpt'}:
            fields.update(selection=None, source_start=None, source_end=None)
        note = self.notes.create(**fields)['note']
        candidate = {'title': 'AI与人力观察', 'proposition': 'AI工具可能改变人力投入。', 'cause': '采用AI工具',
            'effect': '人力投入变化', 'condition': '', 'horizon': '', 'stance': 'conditional',
            'attribution': {'idea': '用户构想', 'podcast_note': '用户听后转述'}.get(kind, '未注明'),
            'term_groups': [['AI'], ['人力']], 'quote': body, 'start': 0, 'end': len(body)}
        extraction = self.notes.add_extraction(note['id'], {'note_id': note['id'], 'note_hash': note['note_hash'],
            'candidates': [candidate], 'limitations': ['隔离开发夹具，不是市场叙事指标']}, 'fixture-note')['extraction']
        args = {'note_id': note['id'], 'extraction_id': extraction['id'], 'candidate_index': 0,
            'symbols': ['159995.SZ'], 'reason': '保留片段以继续研究'}
        if watch:
            args.update(watch_id=watch['id'], expected_revision=watch['revision'], expected_definition_hash=watch.get('definition_hash'))
        result = self.notes.confirm(**args)
        return note, result['watch']

    def view(self):
        return self.service.view('159995.SZ', holding())

    def test_exact_saved_excerpt_has_note_hash_unicode_parent_identity_and_no_full_source_upgrade(self):
        note, watch = self.seed()
        before = {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with patch('urllib.request.urlopen', side_effect=AssertionError('no network')), patch('subprocess.Popen', side_effect=AssertionError('no model')):
            result = self.view()
        self.assertEqual(result['summary']['linked_evidence_match_count'], 0)
        self.assertEqual(result['summary']['matched_holding_company_count'], 0)
        self.assertEqual(result['companies'], [])
        personal = result['personal_excerpts']
        match = personal['companies'][0]['matches'][0]
        self.assertEqual(match['match_kind'], 'personal_excerpt')
        self.assertEqual(match['note_id'], note['id'])
        self.assertEqual(match['narrative_id'], watch['id'])
        self.assertTrue(match['current_definition_match'])
        self.assertEqual(note['text'][match['match_start']:match['match_end']], '中芯国际')
        self.assertEqual(note['text'][match['start']:match['end']], match['quote'])
        self.assertEqual(match['body_hash'], note['note_hash'])
        self.assertEqual(match['original_source_body_hash'], self.source['body_hash'])
        self.assertEqual(match['original_source_selection'], self.source['selection'])
        self.assertFalse(match['body_complete'])
        self.assertFalse(match['original_source_reverified_in_this_view'])
        self.assertFalse(match['market_denominator_eligible'])
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_fragment_scopes_keep_idea_paste_and_hearing_paraphrase_distinct(self):
        expected = {'idea': 'user_idea', 'pasted_excerpt': 'user_pasted_unverified', 'podcast_note': 'user_hearing_paraphrase'}
        for kind in expected:
            self.seed(kind)
        matches = self.view()['personal_excerpts']['companies'][0]['matches']
        self.assertEqual({match['quote_kind'] for match in matches}, set(expected.values()))
        self.assertTrue(all(not match['body_complete'] and not match['exposure_verified'] for match in matches))

    def test_old_topic_definition_retains_fragment_without_current_evidence_claim(self):
        _, watch = self.seed()
        self.tracking.update(watch['id'], {'effect': '不同结果'}, watch['revision'])
        match = self.view()['personal_excerpts']['companies'][0]['matches'][0]
        self.assertFalse(match['current_definition_match'])
        self.assertEqual(match['definition_version'], 1)
        self.assertEqual(match['current_definition_version'], 2)
        self.assertIsNone(match['narrative_relation'])

    def registered(self):
        record = {'narrative_id': 'narrative-fixture', 'version': 1, 'updated_at': NOW,
            'first_registered_at': NOW, 'definition': {'title': '注册叙事', 'cause': 'AI工具', 'effect': '人员增长变化',
                'condition': '扩张条件', 'horizon': '未来'}, 'evidence': []}
        with closing(sqlite3.connect(self.catalog_path)) as db, db:
            db.execute('INSERT INTO records VALUES(?,?)', (record['narrative_id'], _pack(record)))
        return self.tracking.get_watch(record['narrative_id'])

    def test_registered_fragment_requires_current_version_and_full_definition_hash(self):
        watch = self.registered()
        self.seed(watch=watch)
        first = self.view()['personal_excerpts']['companies'][0]['matches'][0]
        self.assertTrue(first['current_definition_match'])
        self.assertEqual(first['target_definition_hash'], watch['definition_hash'])
        record = self.summary()['records'][0]
        record['definition']['condition'] = '条件修订但版本未升的异常状态'
        with closing(sqlite3.connect(self.catalog_path)) as db, db:
            db.execute('UPDATE records SET payload=?', (_pack(record),))
        result = self.view()
        match = result['personal_excerpts']['companies'][0]['matches'][0]
        self.assertFalse(match['current_definition_match'])
        self.assertEqual(result['summary']['linked_evidence_match_count'], 0)

    def test_hash_or_quote_tamper_is_rejected_and_does_not_turn_into_zero_coverage(self):
        self.seed()
        with self.tracking.db() as db:
            # Trigger protection is deliberately removed only in this temporary fixture.
            db.execute('DROP TRIGGER IF EXISTS note_links_no_update')
            row = db.execute('SELECT origin_key,payload FROM note_links').fetchone()
            db.execute('UPDATE note_links SET payload=? WHERE origin_key=?', (row[1] + ' ', row[0]))
        result = self.view()['personal_excerpts']
        self.assertEqual(result['companies'], [])
        self.assertEqual(result['scope']['rejected_source_count'], 1)
        self.assertIn('personal_fragment_integrity_failures', [gap['reason'] for gap in result['gaps']])

    def test_no_company_name_or_holdings_is_valid_and_not_forced(self):
        self.source['body'] = '😀只有AI与人员的泛化描述。'
        self.source['body_hash'] = digest(self.source['body'])
        self.seed()
        result = self.view()
        self.assertEqual(result['personal_excerpts']['scope']['source_count'], 1)
        self.assertEqual(result['personal_excerpts']['companies'], [])
        missing = self.service.view('510300.SH', {'status': 'unavailable', 'rows': []})
        self.assertEqual(missing['personal_excerpts']['companies'], [])
        self.assertEqual(missing['status'], 'holdings_unavailable')

    def test_rehashed_quote_offset_or_registered_target_tamper_still_fails(self):
        watch = self.registered()
        self.seed(watch=watch)
        with self.tracking.db() as db:
            row = db.execute('SELECT origin_key,payload FROM note_attachments').fetchone()
            original = json.loads(row[1])
            db.execute('DROP TRIGGER IF EXISTS note_attachments_no_update')
        for field in ('quote', 'target'):
            value = deepcopy(original)
            if field == 'quote':
                value['candidate']['start'] += 1
            else:
                value['target_definition']['effect'] = '其他定义结果'
            raw = _pack(value)
            with self.tracking.db() as db:
                db.execute('UPDATE note_attachments SET payload=?,payload_hash=? WHERE origin_key=?', (raw, digest(raw), row[0]))
            result = self.view()['personal_excerpts']
            self.assertEqual(result['companies'], [])
            self.assertEqual(result['scope']['rejected_source_count'], 1)

    def test_parent_source_span_is_not_silently_repaired(self):
        self.seed()
        with self.tracking.db() as db:
            db.execute('DROP TRIGGER IF EXISTS note_links_no_update')
            row = db.execute('SELECT origin_key,payload FROM note_links').fetchone()
            value = json.loads(row[1]);value['note']['source_end'] += 1
            raw = _pack(value)
            db.execute('UPDATE note_links SET payload=?,payload_hash=? WHERE origin_key=?', (raw, digest(raw), row[0]))
        result = self.view()['personal_excerpts']
        self.assertEqual(result['companies'], [])
        self.assertEqual(result['scope']['rejected_source_count'], 1)

    def test_existing_complete_original_matches_and_counts_are_identical_after_fragment_added(self):
        self.docs['full'] = document('中芯国际是现有完整来源候选。')
        before = self.view()
        self.seed()
        after = self.view()
        self.assertEqual(before['companies'], after['companies'])
        self.assertEqual(before['summary'], after['summary'])
        self.assertEqual(before['scope']['source_count'], after['scope']['source_count'])
        self.assertEqual(after['personal_excerpts']['summary']['personal_excerpt_match_count'], 1)


if __name__ == '__main__':
    unittest.main()
