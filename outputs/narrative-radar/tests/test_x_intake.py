import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from backend.adapters.x_browser import fnv1a32, normalize as browser_normalize
from backend.adapters.x_api import XApiClient, normalize as api_normalize
from x_browser_cli import intake

STAMP = '2026-10-13T16:10:00+08:00'


def sample():
    body = '人工测试😀\n159995'
    return {'url': 'https://x.com/example/status/123456789', 'canonical': 'https://x.com/example/status/123456789',
            'author_handle': '@example', 'author_display_name': '人工测试账号', 'body': body,
            'own_body_fields': 1, 'body_utf16_length': len(body.encode('utf-16-le')) // 2,
            'body_fnv1a32': fnv1a32(body), 'published_meta': '2026-04-07T09:50:35.000Z',
            'publication_raw': '17:50 · 2026年4月7日'}


class XIntakeTests(unittest.TestCase):
    def test_browser_original_unicode_and_timestamp_retained(self):
        p = sample()
        r = browser_normalize(p, STAMP)
        self.assertEqual(r['body'], p['body'])
        self.assertEqual(r['published_at'], '2026-04-07T09:50:35+00:00')
        self.assertTrue(r['display_metadata_minute_matches_in_AsiaShanghai_context'])
        self.assertFalse(r['quote_eligible'])
        self.assertEqual(r['market_scope'], 'unclassified_pending_review')

    def test_future_conflicting_or_missing_timestamp_not_inferred(self):
        for overrides in [{'published_meta': None}, {'published_meta': '2027-01-01T00:00:00Z'},
                          {'publication_raw': '18:50 · 2026年4月7日'}, {'published_meta': 'invalid'}]:
            self.assertIsNone(browser_normalize({**sample(), **overrides}, STAMP)['published_at'])

    def test_source_identity_and_author_are_checked(self):
        for overrides in [{'canonical': 'https://x.com/example/status/9999'}, {'author_handle': '@other'},
                          {'url': 'https://example.com/example/status/123456789'}]:
            with self.assertRaises(ValueError):
                browser_normalize({**sample(), **overrides}, STAMP)

    def test_original_and_quote_text_not_merged(self):
        with self.assertRaises(ValueError):
            browser_normalize({**sample(), 'own_body_fields': 2}, STAMP)

    def test_checksum_detects_changed_text_and_params_are_removed(self):
        with self.assertRaises(ValueError):
            browser_normalize({**sample(), 'body': 'changed'}, STAMP)
        p = sample()
        p['url'] += '?tracking=SYNTHETIC_SECRET'
        self.assertNotIn('SYNTHETIC_SECRET', json.dumps(browser_normalize(p, STAMP)))

    def test_thread_context_is_not_direct_parent(self):
        p = {**sample(), 'thread_context_url': 'https://x.com/other/status/9999'}
        r = browser_normalize(p, STAMP)
        self.assertEqual(r['thread_context_id'], '9999')
        self.assertIsNone(r['in_reply_to_status_id'])

    def test_browser_intake_private_text_public_metadata_and_unique_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = root / 'input.json'
            p.write_text(json.dumps([sample()]), encoding='utf8')
            a, b = intake(p, STAMP, root), intake(p, STAMP, root)
            self.assertNotEqual(a['run_id'], b['run_id'])
            self.assertNotIn('"body":', (root / 'data/acquisition' / a['run_id'] / 'records_metadata.jsonl').read_text(encoding='utf8'))
            self.assertIn('"body":', (root / '.private-social' / a['run_id'] / 'normalized_records.jsonl').read_text(encoding='utf8'))
            self.assertFalse(a['corpus_advanced'])

    def test_api_missing_token_or_disabled_never_makes_a_request(self):
        for token, paid in [('', True), ('SYNTHETIC_SECRET', False)]:
            with tempfile.TemporaryDirectory() as tmp:
                opener = Mock()
                client = XApiClient(token, paid, 'post_fields_current', Path(tmp) / 'private', opener)
                data, rec = client.lookup('123456789')
                self.assertIsNone(data)
                self.assertEqual(rec['api_calls'], 0)
                opener.open.assert_not_called()
                self.assertFalse((Path(tmp) / 'private').exists())

    def test_api_stops_after_auth_error_without_retry_or_exposing_token(self):
        from io import BytesIO
        from urllib.error import HTTPError
        with tempfile.TemporaryDirectory() as tmp:
            opener = Mock()
            opener.open.side_effect = HTTPError('https://api.x.com/2/tweets/123', 403, 'blocked', {}, BytesIO(b'{}'))
            c = XApiClient('SYNTHETIC_SECRET', True, 'post_fields_current', Path(tmp) / 'private', opener)
            _, rec = c.lookup('123')
            _, second = c.recent('半导体 ETF')
            self.assertEqual(rec['status'], 'access_denied')
            self.assertEqual(second['status'], 'one_request_budget_exhausted')
            self.assertEqual(opener.open.call_count, 1)
            self.assertNotIn('SYNTHETIC_SECRET', json.dumps([rec, second]))

    def test_current_and_legacy_long_text_keep_original_and_reference(self):
        for profile, key, refs in [('post_fields_current', 'note_post', 'referenced_posts'),
                                   ('tweet_fields_legacy', 'note_tweet', 'referenced_tweets')]:
            post = {'id': '123', 'text': '短摘要', key: {'text': '人工长文\n原始文字😀'},
                    'created_at': '2026-04-07T09:50:35Z', refs: [{'id': '321', 'type': 'replied_to'}]}
            r = api_normalize(post, {}, STAMP, profile)
            self.assertEqual(r['body'], post[key]['text'])
            self.assertEqual(r['in_reply_to_status_id'], '321')
            self.assertIsNone(r['likes'])
            self.assertIsNone(r['url'])
            self.assertFalse(r['quote_eligible'])

    def test_api_fields_are_explicit_profiles_not_fallback_retries(self):
        c = XApiClient('', False, 'post_fields_current', Path('unused'))
        self.assertIn('post.fields', c.parameters())
        self.assertNotIn('tweet.fields', c.parameters())


if __name__ == '__main__':
    unittest.main()
