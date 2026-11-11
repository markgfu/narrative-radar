import unittest
import json
from pathlib import Path
import tempfile

from backend.adapters.xiaohongshu_dates import resolve_display_date
from backend.adapters.xiaohongshu_browser import normalize
from tests.test_xiaohongshu_browser import sample
from xiaohongshu_dates_cli import supplement


REF = '2026-10-13T14:35:22+08:00'
REVIEW = '2026-10-13T17:00:00+08:00'
RULE = {'rule_id': 'synthetic-test-rule', 'status': 'sample_verified',
        'surface': 'xiaohongshu_web_detail', 'omitted_year_policy': 'reference_calendar_year',
        'record_kinds': ['note', 'comment'], 'reference_year': 2026,
        'verified_at': '2026-10-13T16:00:00+08:00'}


class XHSDateTests(unittest.TestCase):
    def test_rule_required_for_month_day(self):
        self.assertIsNone(resolve_display_date('09-09安徽', REF, 'comment')['displayed_date'])
        d = resolve_display_date('09-09安徽', REF, 'comment', RULE, REVIEW)
        self.assertEqual(d['commented_date'], '2026-09-09')
        self.assertEqual(d['date_year_basis'], 'inferred_from_sample_verified_display_rule')
        self.assertIsNone(d['published_at'])
        self.assertIsNone(d['commented_at'])

    def test_edit_never_becomes_publication(self):
        d = resolve_display_date('编辑于 2025-09-25 广东', REF, 'note')
        self.assertEqual(d['edited_date'], '2025-09-25')
        self.assertIsNone(d['published_date'])
        self.assertIsNone(d['published_at'])

    def test_unmarked_note_date_stays_role_unresolved(self):
        d = resolve_display_date('10-05 广东', REF, 'note', RULE, REVIEW)
        self.assertEqual(d['displayed_date'], '2026-10-05')
        self.assertEqual(d['date_event_kind'], 'note_date_unmarked')
        self.assertIsNone(d['published_date'])

    def test_explicit_publish_and_exact_edit_are_distinct(self):
        d = resolve_display_date('发布于 2025-12-31', REF, 'note')
        self.assertEqual(d['published_date'], '2025-12-31')
        d = resolve_display_date('编辑于 2026-10-01T13:02:00+08:00', REF, 'note')
        self.assertEqual(d['edited_at'], '2026-10-01T13:02:00+08:00')
        self.assertIsNone(d['published_at'])

    def test_source_capture_year_used_and_rule_year_scope_enforced(self):
        d = resolve_display_date('09-09', REF, 'comment', RULE, '2027-01-01T00:00:00+08:00')
        self.assertEqual(d['commented_date'], '2026-09-09')
        self.assertIsNone(resolve_display_date('01-01', '2027-01-02T00:00:00+08:00',
                                              'comment', RULE, '2027-01-02T00:00:00+08:00')['displayed_date'])

    def test_future_month_day_not_rolled_back_one_year(self):
        d = resolve_display_date('12-31', REF, 'comment', RULE, REVIEW)
        self.assertIsNone(d['displayed_date'])
        self.assertEqual(d['date_status'], 'future_quarantined')

    def test_invalid_or_relative_dates_not_fabricated(self):
        for raw in ['2025-02-30', '编辑于 13-20', '昨天 14:59', '1小时前', '']:
            self.assertIsNone(resolve_display_date(raw, REF, 'note', RULE, REVIEW)['displayed_date'])

    def test_rule_availability_and_review_cutoff(self):
        with self.assertRaises(ValueError):
            resolve_display_date('09-09', REF, 'comment', RULE, REF)
        with self.assertRaises(ValueError):
            resolve_display_date('09-09', REF, 'comment', RULE, '2026-10-12T00:00:00+08:00')

    def test_web_rule_cannot_be_applied_to_other_surface(self):
        rule = {**RULE, 'surface': 'xiaohongshu_mobile'}
        self.assertIsNone(resolve_display_date('09-09', REF, 'comment', rule, REVIEW)['displayed_date'])

    def test_normalize_keeps_exact_comment_and_edit_separate(self):
        p = sample()
        p['publication_raw'] = '编辑于 2026-10-01T13:02:00+08:00'
        p['comments'][0]['publication_raw'] = '2026-10-02T13:02:00+08:00'
        n, comments, report = normalize(p, REF)
        self.assertIsNone(n['published_at'])
        self.assertIsNotNone(n['edited_at'])
        self.assertIsNone(comments[0]['published_at'])
        self.assertIsNotNone(comments[0]['commented_at'])
        self.assertEqual(report['time_complete_records'], 2)

    def test_supplement_preserves_original_body_and_public_private_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = 'xiaohongshu-browser-' + '0' * 12
            source = root / '.private-social' / run / 'normalized_records.jsonl'
            source.parent.mkdir(parents=True)
            note, comments, _ = normalize(sample(), REF)
            original = ''.join(json.dumps(r) + '\n' for r in [note, *comments]).encode('utf8')
            source.write_bytes(original)
            path = root / 'rule.json'
            path.write_text(json.dumps(RULE), encoding='utf8')
            m = supplement(run, path, output_root=root, reviewed_at=REVIEW)
            self.assertEqual(m['day_resolved_records'], 3)
            self.assertEqual(m['commented_date_records'], 2)
            self.assertEqual(m['published_date_records'], 0)
            self.assertEqual(source.read_bytes(), original)
            public = (root / 'data/acquisition' / m['run_id'] / 'records_metadata.jsonl').read_text(encoding='utf8')
            private = (root / '.private-social' / m['run_id'] / 'normalized_records.jsonl').read_text(encoding='utf8')
            self.assertNotIn('"body":', public)
            self.assertIn('"body":', private)
            self.assertNotIn('TEST_SECRET', public + private)
            rows = [json.loads(line) for line in public.splitlines()]
            self.assertEqual(rows[0]['available_at'], REF)
            self.assertEqual(rows[0]['date_metadata_available_at'], REVIEW)

    def test_supplement_rejects_unavailable_rule_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = 'xiaohongshu-browser-' + '0' * 12
            source = root / '.private-social' / run / 'normalized_records.jsonl'
            source.parent.mkdir(parents=True)
            n, comments, _ = normalize(sample(), REF)
            source.write_text('\n'.join(json.dumps(r) for r in [n, *comments]), encoding='utf8')
            path = root / 'rule.json'
            path.write_text(json.dumps(RULE), encoding='utf8')
            with self.assertRaises(ValueError):
                supplement(run, path, output_root=root, reviewed_at=REF)
            self.assertFalse((root / 'data').exists())

    def test_account_configuration_cannot_be_exported_as_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = 'xiaohongshu-browser-' + '0' * 12
            source = root / '.private-social' / run / 'normalized_records.jsonl'
            source.parent.mkdir(parents=True)
            n, comments, _ = normalize(sample(), REF)
            source.write_text('\n'.join(json.dumps(r) for r in [n, *comments]), encoding='utf8')
            path = root / 'wrong-input.json'
            path.write_text(json.dumps({'cookie': 'SYNTHETIC_SECRET'}), encoding='utf8')
            with self.assertRaises(ValueError):
                supplement(run, path, output_root=root, reviewed_at=REVIEW)
            self.assertFalse((root / 'data').exists())


if __name__ == '__main__':
    unittest.main()
