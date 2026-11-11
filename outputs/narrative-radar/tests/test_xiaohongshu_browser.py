import copy
import json
from pathlib import Path
import tempfile
import unittest

from backend.adapters.xiaohongshu_browser import normalize, publication
from xiaohongshu_browser_cli import intake


NOTE = '0123456789abcdef01234567'
ROOT_COMMENT = '0123456789abcdef01234568'
REPLY = '0123456789abcdef01234569'
STAMP = '2026-10-13T14:40:00+08:00'


def sample():
    return {'note_id': NOTE, 'source_url': 'https://www.xiaohongshu.com/explore/' + NOTE + '?xsec_token=TEST_SECRET',
        'title': '人工测试标题', 'body': '159995\n😀', 'body_utf16_length': 9,
        'publication_raw': '10-05 广东', 'comments_count_display': '2', 'thread_end_visible': True,
        'comments': [
            {'comment_id': ROOT_COMMENT, 'body': '测试', 'body_utf16_length': 2, 'publication_raw': '09-09',
             'is_reply': False, 'thread_root_id': ROOT_COMMENT, 'parent_comment_id': None},
            {'comment_id': REPLY, 'body': '回复', 'body_utf16_length': 2, 'publication_raw': '09-09',
             'is_reply': True, 'thread_root_id': ROOT_COMMENT, 'parent_comment_id': None}]}


class XHSBrowserTests(unittest.TestCase):
    def test_month_day_and_relative_dates_do_not_get_current_year(self):
        for raw in ['10-05 广东', '09-09安徽', '昨天 14:59', '1小时前', '2026-10-13', '2026年10月13日', '']:
            self.assertIsNone(publication(raw)[0])

    def test_full_zone_aware_display_accepted_but_future_quarantined(self):
        p = sample()
        p['publication_raw'] = '2026-10-13T10:00:00+08:00'
        n, _, _ = normalize(p, STAMP)
        self.assertEqual(n['published_at'], p['publication_raw'])
        self.assertFalse(n['quote_eligible'])
        p['publication_raw'] = '2026-10-14T10:00:00+08:00'
        self.assertIsNone(normalize(p, STAMP)[0]['published_at'])

    def test_invalid_full_date_stays_invalid(self):
        self.assertIsNone(publication('2026-13-40T10:00:00+08:00')[0])

    def test_original_linebreak_and_emoji_length_preserved(self):
        p = sample()
        n, _, _ = normalize(p, STAMP)
        self.assertEqual(n['body'], p['body'])
        self.assertEqual(n['body_unicode_length'], 8)
        self.assertEqual(n['body_utf16_length'], 9)
        p['body_utf16_length'] = 8
        with self.assertRaises(ValueError):
            normalize(p, STAMP)

    def test_signed_link_parameters_removed_and_mismatched_origin_rejected(self):
        p = sample()
        n, _, _ = normalize(p, STAMP)
        self.assertNotIn('TEST_SECRET', json.dumps(n))
        self.assertNotIn('?', n['url'])
        self.assertFalse(n['parameter_free_url_access_verified'])
        p['source_url'] = 'https://evil.example/explore/' + NOTE
        with self.assertRaises(ValueError):
            normalize(p, STAMP)

    def test_thread_root_not_claimed_as_direct_parent(self):
        _, comments, report = normalize(sample(), STAMP)
        self.assertEqual(comments[1]['thread_root_id'], ROOT_COMMENT)
        self.assertIsNone(comments[1]['parent_comment_id'])
        self.assertEqual(report['observed_comment_rows'], 2)
        self.assertTrue(report['visible_row_count_matches_display'])
        self.assertFalse(report['global_or_historical_comment_completeness_verified'])

    def test_duplicate_comments_or_unknown_roots_rejected(self):
        p = sample()
        p['comments'].append(copy.deepcopy(p['comments'][0]))
        with self.assertRaises(ValueError):
            normalize(p, STAMP)
        p = sample()
        p['comments'][1]['thread_root_id'] = 'f' * 24
        with self.assertRaises(ValueError):
            normalize(p, STAMP)

    def test_direct_parent_cannot_be_invented_from_thread_root(self):
        p = sample()
        p['comments'][1]['parent_comment_id'] = ROOT_COMMENT
        with self.assertRaises(ValueError):
            normalize(p, STAMP)

    def test_unknown_comment_count_not_zero_filled(self):
        p = sample()
        p['comments_count_display'] = None
        _, _, report = normalize(p, STAMP)
        self.assertIsNone(report['displayed_comment_count'])
        self.assertIsNone(report['visible_row_count_matches_display'])

    def test_intake_keeps_full_text_private_metadata_public_and_creates_new_snapshot(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            capture = root / 'capture.json'
            capture.write_text(json.dumps([sample()]), encoding='utf8')
            a = intake(capture, STAMP, root)
            b = intake(capture, STAMP, root)
            self.assertNotEqual(a['run_id'], b['run_id'])
            public = (root / 'data/acquisition' / a['run_id'] / 'records_metadata.jsonl').read_text(encoding='utf8')
            private = (root / '.private-social' / a['run_id'] / 'normalized_records.jsonl').read_text(encoding='utf8')
            self.assertNotIn('"body":', public)
            self.assertIn('"body":', private)
            self.assertNotIn('TEST_SECRET', public + private)
            self.assertEqual(a['notes'], 1)
            self.assertEqual(a['comment_rows'], 2)
            self.assertEqual(a['quote_eligible_records'], 0)
            self.assertFalse(a['corpus_advanced'])


if __name__ == '__main__':
    unittest.main()
