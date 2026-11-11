import base64
import http.client
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest
from unittest.mock import patch, MagicMock

from backend.subscriptions.feeds import parse_feed, feed_url, public_link, fetch_feed, _PinnedHTTPS, MAX_BYTES
from backend.subscriptions.store import SubscriptionStore, brief_text
from subscriptions_server import create_subscription_server


RSS = '''<?xml version="1.0" encoding="utf-8"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
<title>示例（仅测试，不是真实新闻）</title><link>https://example.com/</link><description>测试</description>
<item><guid>fixed-1</guid><title>测试半导体主题</title><link>https://example.com/note/1</link>
<pubDate>Mon, 12 Oct 2026 08:00:00 +0800</pubDate><description><![CDATA[<p>原文摘要</p><script>hidden</script>]]></description></item>
<item><guid>fixed-2</guid><title>测试播客</title><description>节目介绍</description><enclosure url="https://example.com/audio.mp3" type="audio/mpeg" length="1"/></item>
</channel></rss>'''.encode('utf8')
ATOM = b'''<feed xmlns="http://www.w3.org/2005/Atom"><title>Fixture</title><entry><id>a1</id><title>Text</title>
<updated>2026-10-13T09:00:00+08:00</updated><link href="/post/a1"/><content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml"><p>Body</p><script>hidden</script></div></content></entry></feed>'''


def padded_rss(byte_count):
    """Valid local XML; whitespace increases feed size without giant text items."""
    if byte_count < len(RSS):
        raise ValueError('test fixture size too small')
    return RSS.replace(b'</channel>', b' ' * (byte_count - len(RSS)) + b'</channel>')


class FeedContractTests(unittest.TestCase):
    def test_rss_description_is_not_full_article_and_audio_not_transcribed(self):
        rows, report = parse_feed(RSS, 'https://example.com/feed')
        self.assertEqual(report['parsed_rows'], 2)
        self.assertEqual(rows[0]['body'], '原文摘要')
        self.assertEqual(rows[0]['published_at'], '2026-10-12T08:00:00+08:00')
        self.assertFalse(rows[0]['quote_eligible'])
        self.assertIsNone(rows[1]['published_at'])
        self.assertTrue(rows[1]['podcast_media_present'])
        self.assertFalse(rows[1]['transcript_captured'])

    def test_atom_updated_never_substitutes_for_publication_date(self):
        rows, _ = parse_feed(ATOM, 'https://example.com/feed')
        self.assertIsNone(rows[0]['published_at'])
        self.assertEqual(rows[0]['updated_at'], '2026-10-13T09:00:00+08:00')
        self.assertEqual(rows[0]['body'], 'Body')
        self.assertEqual(rows[0]['url'], 'https://example.com/post/a1')

    def test_missing_year_or_timezone_not_invented(self):
        for value in ['10-13', '昨天', '2026-10-13T09:00:00', '']:
            raw = RSS.replace(b'Mon, 12 Oct 2026 08:00:00 +0800', value.encode())
            self.assertIsNone(parse_feed(raw, 'https://example.com/feed')[0][0]['published_at'])

    def test_entity_declarations_html_and_oversized_inputs_fail(self):
        bad = ['<!DOCTYPE rss [<!ENTITY x "bad">]><rss/>'.encode('utf16'), b'<html><body>Login</body></html>', b'x' * (MAX_BYTES + 1)]
        for raw in bad:
            with self.assertRaises(ValueError):
                parse_feed(raw, 'https://example.com/feed')

    def test_valid_larger_feed_and_exact_size_limit_preserve_parsed_fields(self):
        baseline, baseline_report = parse_feed(RSS, 'https://example.com/feed')
        for byte_count in [2_100_000, MAX_BYTES]:
            with self.subTest(byte_count=byte_count):
                raw = padded_rss(byte_count)
                self.assertEqual(len(raw), byte_count)
                rows, report = parse_feed(raw, 'https://example.com/feed')
                self.assertEqual(rows, baseline); self.assertEqual(report, baseline_report)
        # Feed capacity changes do not lift the independent per-item body cap.
        giant_body = b'<rss><channel><item><title>Fixture</title><description>' + b'x' * 100_001 + b'</description></item></channel></rss>'
        with self.assertRaises(ValueError): parse_feed(giant_body, 'https://example.com/feed')

    def test_valid_xml_one_byte_over_limit_rejected_before_parse(self):
        with patch('backend.subscriptions.feeds.ET.fromstring') as parse:
            with self.assertRaises(ValueError):
                parse_feed(padded_rss(MAX_BYTES + 1), 'https://example.com/feed')
            parse.assert_not_called()

    def test_announced_oversized_feed_stops_before_reading_body(self):
        with patch('backend.subscriptions.feeds.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('1.1.1.1', 443))]), patch('backend.subscriptions.feeds._PinnedHTTPS') as cls:
            conn = cls.return_value; response = conn.getresponse.return_value
            response.status = 200
            response.getheader.side_effect = lambda key, default=None: {'Content-Length': str(MAX_BYTES + 1)}.get(key, default)
            with self.assertRaises(ValueError): fetch_feed('https://example.com/feed')
            response.read1.assert_not_called(); conn.close.assert_called_once()
            self.assertEqual(conn.request.call_count, 1)

    def test_unannounced_stream_overflow_reads_at_most_one_byte_past_limit(self):
        offset = 0; stream = b'x' * (MAX_BYTES + 2)
        def read_block(maximum):
            nonlocal offset
            block = stream[offset:offset + maximum]
            offset += len(block)
            return block
        with patch('backend.subscriptions.feeds.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('1.1.1.1', 443))]), patch('backend.subscriptions.feeds._PinnedHTTPS') as cls:
            conn = cls.return_value; conn.sock = None
            response = conn.getresponse.return_value; response.status = 200
            response.getheader.side_effect = lambda key, default=None: default
            response.read1.side_effect = read_block
            with self.assertRaises(ValueError): fetch_feed('https://example.com/feed')
            self.assertEqual(offset, MAX_BYTES + 1)
            self.assertEqual(response.read1.call_args.args[0], 1)
            self.assertTrue(all(1 <= call.args[0] <= 65536 for call in response.read1.call_args_list))
            conn.close.assert_called_once(); self.assertEqual(conn.request.call_count, 1)

    def test_private_urls_and_query_tokens_not_public_links(self):
        for url in ['file:///tmp/a', 'http://127.0.0.1/a', 'https://example.com/a?token=SECRET', 'https://user:password@example.com/a', 'javascript:alert(1)']:
            self.assertIsNone(public_link(url))
        for url in ['http://example.com/feed', 'https://localhost/feed', 'https://192.168.1.1/feed', 'https://user:pass@example.com/feed', 'https://example.com:444/feed']:
            with self.assertRaises(ValueError):
                feed_url(url)

    def test_dns_nonpublic_stops_before_connection(self):
        with patch('backend.subscriptions.feeds.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 443))]), patch('backend.subscriptions.feeds._PinnedHTTPS') as conn:
            with self.assertRaises(ValueError):
                fetch_feed('https://example.com/feed')
            conn.assert_not_called()

    def test_redirect_and_denials_do_not_follow_or_retry(self):
        for status in [301, 302, 401, 403, 429]:
            with patch('backend.subscriptions.feeds.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('1.1.1.1', 443))]), patch('backend.subscriptions.feeds._PinnedHTTPS') as cls:
                conn = cls.return_value
                conn.getresponse.return_value.status = status
                with self.assertRaises(ValueError):
                    fetch_feed('https://example.com/feed')
                self.assertEqual(conn.request.call_count, 1)
                conn.close.assert_called_once()

    def test_checked_ip_is_used_with_original_tls_hostname(self):
        conn = _PinnedHTTPS('example.com', '1.1.1.1', 12)
        conn._context = MagicMock()
        with patch('backend.subscriptions.feeds.socket.create_connection') as create:
            conn.connect()
            create.assert_called_once_with(('1.1.1.1', 443), 12)
            conn._context.wrap_socket.assert_called_once_with(create.return_value, server_hostname='example.com')


class SubscriptionStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.now = '2026-10-13T10:00:00+08:00'
        self.store = SubscriptionStore(Path(self.temp.name) / 'subscriptions.sqlite', lambda: self.now)
        self.source = self.store.add('测试博客', 'blog', 'https://example.com/feed?token=TEST_SECRET', ['ETF'])
        self.sid = self.source['source_id']

    def tearDown(self):
        self.temp.cleanup()

    def test_feed_tokens_provider_ids_never_in_read_views(self):
        raw = RSS.replace(b'fixed-1', b'https://example.com/post?token=TEST_SECRET')
        self.store.ingest(self.sid, raw)
        output = json.dumps([self.store.list(), self.store.digest()], ensure_ascii=False)
        self.assertNotIn('TEST_SECRET', output)
        self.assertNotIn('provider_id', output)
        self.assertNotIn('feed_url', output)

    def test_duplicate_feed_registration_rejected(self):
        with self.assertRaises(ValueError):
            self.store.add('重复', 'blog', 'https://example.com/feed?token=TEST_SECRET')

    def test_larger_raw_feed_replays_original_fields_without_version_rewrite(self):
        from backend.subscriptions.research import verify_feed_originals
        raw = padded_rss(2_100_000)
        first = self.store.ingest(self.sid, raw)
        digest = self.store.digest()
        proofs = verify_feed_originals(self.store, {'items': [
            {**item, 'source_id': self.sid} for item in digest['library_items']]})
        self.assertEqual(len(proofs), 2)
        self.assertTrue(all(p['raw_feed_fields_recovered'] for p in proofs))
        self.assertEqual((self.store.path.parent / 'raw' / (first['capture_id'] + '.xml')).read_bytes(), raw)
        before_versions = {item['item_id']: item['version_id'] for item in digest['library_items']}
        repeated = self.store.ingest(self.sid, RSS)
        self.assertEqual(repeated['new_versions'], 0)
        self.assertEqual(before_versions, {item['item_id']: item['version_id'] for item in self.store.digest()['library_items']})

    def test_repeated_read_deduplicates_and_changed_body_keeps_old_version(self):
        first = self.store.ingest(self.sid, RSS)
        self.assertEqual(first['new_items'], 2)
        repeated = self.store.ingest(self.sid, RSS)
        self.assertEqual(repeated['new_items'], 0)
        self.assertEqual(repeated['new_versions'], 0)
        self.now = '2026-10-13T12:00:00+08:00'
        changed = RSS.replace('原文摘要'.encode(), '更新后的原文摘要'.encode())
        self.assertEqual(self.store.ingest(self.sid, changed)['new_versions'], 1)
        before = self.store.digest(as_of='2026-10-13T11:00:00+08:00')
        after = self.store.digest()
        a = next(x for x in before['library_items'] if x['title'] == '测试半导体主题')
        b = next(x for x in after['library_items'] if x['title'] == '测试半导体主题')
        self.assertEqual(a['body'], '原文摘要')
        self.assertEqual(b['body'], '更新后的原文摘要')
        self.assertNotEqual(a['version_id'], b['version_id'])
        self.assertEqual(a['first_seen'], b['first_seen'])

    def test_new_source_not_backfilled_before_registration(self):
        self.store.ingest(self.sid, RSS)
        before = self.store.digest(as_of='2026-10-13T09:00:00+08:00')
        self.assertEqual(before['count'], 0)
        self.assertEqual(before['coverage'], [])

    def test_daily_weekly_updates_exclude_initial_history_but_keep_library_and_missing_time(self):
        self.store.ingest(self.sid, RSS)
        d = self.store.digest()
        self.assertEqual(d['count'], 0)
        self.assertEqual(d['library_item_count'], 2)
        self.assertEqual(d['publication_outside_window'], 1)
        self.assertEqual(d['publication_time_unknown'], 1)
        self.assertFalse(d['A_S_G_enabled'])
        self.now = '2026-10-14T10:00:00+08:00'
        self.assertEqual(self.store.digest()['count'], 0)
        weekly = self.store.digest('weekly')
        self.assertEqual(weekly['count'], 0)
        self.assertEqual(weekly['library_item_count'], 2)
        self.assertFalse(weekly['coverage'][0]['full_history_verified'])
        self.assertIn('原文摘录版', brief_text(weekly))

    def test_failure_not_empty_content_and_stale_success_not_current_check(self):
        self.store.ingest(self.sid, RSS)
        self.now = '2026-10-14T10:00:00+08:00'
        d = self.store.digest()
        self.assertFalse(d['coverage'][0]['checked_in_window'])
        with self.assertRaises(ValueError):
            self.store.refresh(self.sid, lambda _: (_ for _ in ()).throw(ValueError('secret')))
        d = self.store.digest()
        self.assertEqual(d['coverage'][0]['status'], 'failed')
        self.assertEqual(self.store.list()[0]['last_read']['coverage'], 'unknown_not_zero_discussion')
        self.assertNotIn('secret', json.dumps(self.store.list()))

    def test_pause_blocks_network_without_erasing_contents(self):
        self.store.ingest(self.sid, RSS)
        self.store.pause(self.sid, True)
        fetcher = MagicMock()
        with self.assertRaises(ValueError):
            self.store.refresh(self.sid, fetcher)
        fetcher.assert_not_called()
        self.assertEqual(self.store.digest()['count'], 0)
        self.assertEqual(self.store.digest()['library_item_count'], 2)

    def test_brief_only_source_does_not_create_narrative(self):
        s = self.store.add('仅作简报', 'newsletter', 'https://example.com/newsletter', use_narrative=False)
        self.store.ingest(s['source_id'], RSS)
        d = self.store.digest()
        self.assertFalse(self.store.list()[1]['use_narrative'])
        self.assertEqual(d['narrative_candidates_created'], 0)
        self.assertEqual(d['model_calls'], 0)


class SubscriptionServerTests(unittest.TestCase):
    def test_actual_http_add_import_digest_and_same_origin_guard(self):
        with tempfile.TemporaryDirectory() as temp:
            server = create_subscription_server(Path(temp) / 'local.sqlite')
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                conn.request('GET', '/')
                response = conn.getresponse()
                page = response.read().decode()
                self.assertEqual(response.status, 200)
                token = re.search(r"const csrf='([^']+)'", page)[1]
                fields = {'name': '测试', 'kind': 'newsletter', 'url': 'https://example.com/feed', 'tags': ['ETF'],
                          'use_brief': True, 'use_narrative': True}
                headers = {'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{server.server_port}',
                           'X-Subscription-CSRF': token}
                conn.request('POST', '/api/add', json.dumps(fields), {'Content-Type': 'application/json'})
                response = conn.getresponse()
                self.assertEqual(response.status, 403)
                response.read()
                conn.request('POST', '/api/add', json.dumps(fields), headers)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                sid = json.loads(response.read())['source_id']
                conn.request('POST', '/api/import', json.dumps({'source_id': sid, 'xml_base64': base64.b64encode(RSS).decode()}), headers)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())['parsed_rows'], 2)
                conn.request('POST', '/api/digest', json.dumps({'cadence': 'daily'}), headers)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                result = json.loads(response.read())
                self.assertEqual(result['report']['count'], 0)
                self.assertEqual(result['report']['library_item_count'], 2)
                self.assertIn('原文摘录版', result['text'])
                conn.close()
            finally:
                server.shutdown()
                worker.join(timeout=3)
                server.server_close()


if __name__ == '__main__':
    unittest.main()
