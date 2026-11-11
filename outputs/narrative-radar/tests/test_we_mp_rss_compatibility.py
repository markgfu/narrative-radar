"""Fixtures reproduce observed output shapes, not real WeChat observations."""
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest.mock import MagicMock

from backend.subscriptions.feeds import parse_feed, public_link
from backend.subscriptions.store import SubscriptionStore

WECHAT = 'https://mp.weixin.qq.com/s?__biz=MzA0MDAwMDAwMA%3D%3D&mid=123456789&idx=1&sn=0123456789abcdef0123456789abcdef'
RSS = '''<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><title>人工测试公众号</title>
<item><id>fixture-1</id><title>仅用于格式测试</title><guid>%(link)s</guid><link>%(link)s</link>
<description>测试摘要</description><content:encoded>%(content)s</content:encoded>
<enclosure url="https://example.com/cover.jpg" type="image/jpeg" length="0"/>
<pubDate>Tue, 13 Oct 2026 10:00:00 +0800</pubDate></item></channel></rss>'''


def fixture(content='&lt;p&gt;仅用于测试的文字&lt;/p&gt;'):
    return (RSS % {'link': WECHAT.replace('&', '&amp;'), 'content': content}).encode()


class WeMPRSSCompatibilityTests(unittest.TestCase):
    def test_local_we_rss_xml_import_needs_no_fabricated_public_feed_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / 'local.sqlite')
            source = store.add('本机公众号导出', 'wechat', None)
            self.assertEqual(source['acquisition_mode'], 'xml_import_only')
            store.ingest(source['source_id'], fixture(), 'synthetic_local_xml_fixture')
            self.assertEqual(store.digest()['count'], 0)
            self.assertEqual(store.digest()['library_item_count'], 1)
            fetcher = MagicMock()
            with self.assertRaises(ValueError):
                store.refresh(source['source_id'], fetcher)
            fetcher.assert_not_called()
            self.assertEqual(store.list()[0]['last_read']['status'], 'ok')

    def test_multiple_xml_sources_are_distinct_and_local_urls_still_not_fetched(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / 'local.sqlite')
            a = store.add('公众号甲', 'wechat', None)
            b = store.add('公众号乙', 'wechat', None)
            self.assertNotEqual(a['source_id'], b['source_id'])
            with self.assertRaises(ValueError):
                store.add('不能直连', 'wechat', 'http://127.0.0.1:8001/feed/test.rss')

    def test_image_enclosure_not_misclassified_as_podcast(self):
        rows, _ = parse_feed(fixture(), 'https://example.com/feed/test.rss')
        self.assertEqual(rows[0]['body'], '仅用于测试的文字')
        self.assertTrue(rows[0]['image_enclosure_present'])
        self.assertFalse(rows[0]['podcast_media_present'])
        self.assertFalse(rows[0]['quote_eligible'])
        self.assertEqual(rows[0]['published_at'], '2026-10-13T10:00:00+08:00')

    def test_public_article_identity_kept_session_tokens_removed(self):
        result = public_link(WECHAT + '&key=TEST_SECRET&pass_ticket=TEST_SECRET&scene=21#wechat_redirect')
        self.assertIsNotNone(result)
        self.assertNotIn('TEST_SECRET', result)
        self.assertEqual(set(parse_qs(urlsplit(result).query)), {'__biz', 'mid', 'idx', 'sn'})
        self.assertIsNone(public_link(WECHAT.replace('mp.weixin.qq.com', 'evil.example')))
        self.assertIsNone(public_link(WECHAT + '&mid=222'))
        self.assertIsNone(public_link('https://example.com/article?token=SECRET'))

    def test_empty_content_stays_description_not_validated_full_text(self):
        rows, _ = parse_feed(fixture(''), 'https://example.com/feed/test.rss')
        self.assertEqual(rows[0]['body'], '测试摘要')
        self.assertEqual(rows[0]['body_kind'], 'feed_description_or_summary')
        self.assertFalse(rows[0]['quote_eligible'])

    def test_literal_cdata_export_and_atom_encoded_extension(self):
        body = '&lt;![CDATA[&lt;p&gt;人工测试文字&lt;/p&gt;]]&gt;'
        self.assertEqual(parse_feed(fixture(body), 'https://example.com/feed')[0][0]['body'], '人工测试文字')
        atom = '''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/"><title>Fixture</title>
<entry><id>fixture-2</id><title>Test</title><updated>Tue, 13 Oct 2026 10:00:00 +0800</updated>
<content:encoded>&lt;p&gt;人工测试文字&lt;/p&gt;</content:encoded></entry></feed>'''.encode()
        item = parse_feed(atom, 'https://example.com/feed')[0][0]
        self.assertEqual(item['body'], '人工测试文字')
        self.assertIsNone(item['published_at'])

    def test_wechat_category_ingest_dedup_brief_without_original_corpus_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / 'subscriptions.sqlite', lambda: '2026-10-13T11:00:00+08:00')
            source = store.add('人工测试公众号', 'wechat', 'https://example.com/feed/test.rss')
            first = store.ingest(source['source_id'], fixture(), 'synthetic_compatibility_fixture')
            repeated = store.ingest(source['source_id'], fixture(), 'synthetic_compatibility_fixture')
            self.assertEqual(first['new_items'], 1)
            self.assertEqual(repeated['new_items'], 0)
            digest = store.digest()
            self.assertEqual(digest['count'], 0)
            self.assertEqual(digest['library_items'][0]['kind'], 'wechat')
            self.assertIsNotNone(digest['library_items'][0]['url'])
            self.assertEqual(digest['narrative_candidates_created'], 0)


if __name__ == '__main__':
    unittest.main()
