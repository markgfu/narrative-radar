"""Synthetic local parser-mapping/performance regressions; no real source I/O."""
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.subscriptions.browse import SubscriptionBrowser
from backend.subscriptions.feeds import ATOM, MAX_BYTES, parse_feed, parse_feed_originals, plain
from backend.subscriptions.store import SubscriptionStore


class SubscriptionParseMappingTests(unittest.TestCase):
    def test_rss_mapping_has_exact_original_elements_and_identical_existing_contract(self):
        raw = (b'<rss><channel><item/><item><enclosure url="https://media.example.org/empty.mp3" '
               b'type="audio/mpeg"/></item><item><guid>known</guid><title>A</title>'
               b'<description><![CDATA[<p>Body &amp; text</p>]]></description>'
               b'<enclosure url="https://media.example.org/a.mp3" type="audio/mpeg"/></item>'
               b'<item><title>B</title><description>Only fallback text</description></item>'
               b'<item><link>/c</link><description>C</description></item></channel></rss>')
        regular_rows, regular_report = parse_feed(raw, 'https://example.org/feed')
        rows, report, originals = parse_feed_originals(raw, 'https://example.org/feed')
        self.assertEqual((rows, report), (regular_rows, regular_report))
        self.assertEqual(len(originals), 3)
        for row, (mapped, element) in zip(rows, originals):
            self.assertIs(row, mapped)
            self.assertEqual(element.tag, 'item')
        self.assertEqual(originals[0][1].find('guid').text, 'known')
        self.assertEqual(originals[0][1].find('enclosure').get('url'), 'https://media.example.org/a.mp3')
        self.assertEqual(rows[1]['provider_id'], sha256(b'B\nOnly fallback text').hexdigest())
        self.assertEqual(rows[2]['provider_id'], 'https://example.org/c')

    def test_atom_mapping_preserves_xhtml_unicode_empty_omission_and_id_fallback(self):
        raw = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry/>'
               '<entry><title>测试😀</title><content type="xhtml">'
               '<div xmlns="http://www.w3.org/1999/xhtml"><p>第一段</p><p>第二段</p></div>'
               '</content><link href="/story"/><link rel="enclosure" href="/a.mp3" '
               'type="audio/mpeg"/></entry></feed>').encode()
        ordinary = parse_feed(raw, 'https://example.org/feed')
        rows, report, originals = parse_feed_originals(raw, 'https://example.org/feed')
        self.assertEqual((rows, report), ordinary)
        self.assertEqual(rows[0]['title'], '测试😀')
        self.assertEqual(rows[0]['body'], '第一段\n第二段')
        self.assertEqual(rows[0]['provider_id'], 'https://example.org/story')
        self.assertEqual(len(originals), 1)
        self.assertEqual(originals[0][1].tag, ATOM + 'entry')
        self.assertEqual(originals[0][1].find(ATOM + 'content')[0].tag,
                         '{http://www.w3.org/1999/xhtml}div')

    def test_mapping_retains_the_existing_1000_entry_bound_and_rejects_same_invalid_raw(self):
        raw = ('<rss><channel>' + ''.join('<item><guid>' + str(i) + '</guid><title>T</title></item>'
                                        for i in range(1002)) + '</channel></rss>').encode()
        rows, report, originals = parse_feed_originals(raw, '')
        self.assertEqual(len(rows), 1000)
        self.assertEqual(len(originals), 1000)
        self.assertEqual(report['entry_count'], 1002)
        self.assertTrue(report['entry_limit_reached'])
        for invalid in [b'<!DOCTYPE rss><rss><channel/></rss>', b'<html/>', b'x' * (MAX_BYTES + 1)]:
            for parser in [parse_feed, parse_feed_originals]:
                with self.subTest(parser=parser.__name__, size=len(invalid)):
                    with self.assertRaises(ValueError):
                        parser(invalid, '')

    def test_request_text_cache_reuses_only_exact_strings_and_never_bypasses_raw_checks(self):
        first = (b'<rss><channel><item><guid>a</guid><title>T</title>'
                 b'<description><![CDATA[<p>Same <b>body</b></p>]]></description>'
                 b'</item></channel></rss>')
        second = first.replace(b'<guid>a</guid>', b'<guid>b</guid>')
        changed = second.replace(b'Same', b'Else')
        cache = {}
        with patch('backend.subscriptions.feeds.plain', wraps=plain) as normalizer:
            a = parse_feed(first, '', text_cache=cache)
            b = parse_feed_originals(second, '', text_cache=cache)
            self.assertEqual(normalizer.call_count, 2)
            c = parse_feed(changed, '', text_cache=cache)
            self.assertEqual(normalizer.call_count, 3)
            with self.assertRaises(ValueError):
                parse_feed_originals(b'<!DOCTYPE rss>' + second, '', text_cache=cache)
        self.assertEqual(a[0][0]['body'], b[0][0]['body'])
        self.assertNotEqual(a[0][0]['provider_id'], b[0][0]['provider_id'])
        self.assertNotEqual(b[0][0]['body'], c[0][0]['body'])
        self.assertEqual(parse_feed(first, ''), a)


class SubscriptionBrowserSinglePassTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SubscriptionStore(Path(self.tmp.name) / 'subscriptions.sqlite',
                                       clock=lambda: '2026-10-16T11:00:00+08:00')
        self.sid = self.store.add('合成解析测试', 'podcast', 'https://example.org/feed')['source_id']

    def tearDown(self):
        self.tmp.cleanup()

    def test_cold_1000_entry_source_uses_one_shared_feed_parse_not_1000_singleton_reparses(self):
        raw = ('<rss><channel><link>https://example.org/podcast</link>' + ''.join(
            '<item><guid>' + str(i) + '</guid><title>Fixture ' + str(i) + '</title>'
            '<description><![CDATA[<p>Synthetic <b>body</b></p>]]></description>'
            '<enclosure url="https://media.example.org/' + str(i) + '.mp3" type="audio/mpeg"/>'
            '</item>' for i in range(1000)) + '</channel></rss>').encode()
        self.store.ingest(self.sid, raw)
        browser = SubscriptionBrowser(self.store)
        with patch('backend.subscriptions.browse.parse_feed_originals', wraps=parse_feed_originals) as parser:
            result = browser.source(self.sid)
        self.assertEqual(parser.call_count, 1)
        self.assertEqual(result['total_items'], 1000)
        self.assertEqual(len(result['items']), 100)
        self.assertTrue(all(row['saved_feed_original_verified'] and row['can_play'] for row in result['items']))
        self.assertEqual(result['source']['homepage_url'], 'https://example.org/podcast')

    def test_duplicate_provider_ids_use_exact_saved_version_and_its_own_audio_element(self):
        raw = ('<rss><channel><item><guid>duplicate</guid><title>Old</title>'
               '<description>Old body</description><enclosure url="https://media.example.org/old.mp3" '
               'type="audio/mpeg"/></item><item><guid>duplicate</guid><title>New</title>'
               '<description>New body</description><enclosure url="https://media.example.org/new.mp3" '
               'type="audio/mpeg"/></item></channel></rss>').encode()
        self.store.ingest(self.sid, raw)
        browser = SubscriptionBrowser(self.store)
        current = browser.source(self.sid)['items'][0]
        with self.store.db() as db:
            versions = list(db.execute('SELECT version_id FROM versions WHERE item_id=? ORDER BY rowid',
                                       (current['item_id'],)))
        self.assertEqual(len(versions), 2)
        self.assertEqual(browser.playback(current['item_id'], versions[0][0])['media_url'],
                         'https://media.example.org/old.mp3')
        self.assertEqual(browser.playback(current['item_id'], versions[1][0])['media_url'],
                         'https://media.example.org/new.mp3')

    def test_cached_mapping_does_not_trust_unchanged_file_size_or_mtime(self):
        raw = (b'<rss><channel><item><guid>same-time</guid><title>T</title><description>Body</description>'
               b'<enclosure url="https://media.example.org/episode.mp3" type="audio/mpeg"/>'
               b'</item></channel></rss>')
        self.store.ingest(self.sid, raw)
        browser = SubscriptionBrowser(self.store)
        item = browser.source(self.sid)['items'][0]
        self.assertTrue(browser.playback(item['item_id'], item['version_id'])['can_play'])
        path = next((self.store.path.parent / 'raw').glob('*.xml'))
        stat = path.stat()
        changed = raw.replace(b'/episode.mp3', b'/changed.mp3')
        self.assertEqual(len(raw), len(changed))
        path.write_bytes(changed)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(path.stat().st_mtime_ns, stat.st_mtime_ns)
        with self.assertRaisesRegex(ValueError, '原始文件已变更'):
            browser.playback(item['item_id'], item['version_id'])
        with self.assertRaisesRegex(ValueError, '原始文件已变更'):
            browser.source(self.sid)


if __name__ == '__main__':
    unittest.main()
