"""Synthetic local fixtures only; no live WeChat/WeRSS requests or imports."""
import base64
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from xml.sax.saxutils import quoteattr

from backend.subscriptions.browse import SubscriptionBrowser
from backend.subscriptions.research import verify_feed_originals
from backend.subscriptions.store import SubscriptionStore, pack
from backend.subscriptions.wechat_import import (
    MAX_FILE_BYTES, MAX_PREVIEWS, PREVIEW_TTL_SECONDS, WechatImport,
)


RSS = '''<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
<title>合成测试公众号</title><link>https://example.org/</link>
<item><guid>fixture-1</guid><title>合成测试文章</title><link>https://mp.weixin.qq.com/s?__biz=MzA0MDAwMDAwMA%3D%3D&amp;mid=123456789&amp;idx=1&amp;sn=0123456789abcdef0123456789abcdef&amp;key=PRIVATE_ARTICLE_KEY</link>
<pubDate>Tue, 13 Oct 2026 10:00:00 +0800</pubDate><content:encoded>&lt;p&gt;这只是用于工程验证的文字。&lt;/p&gt;</content:encoded>
<enclosure url="https://example.org/image.jpg" type="image/jpeg"/></item>
</channel></rss>'''.encode()
ATOM = '''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<title>合成 Atom 测试</title><entry><id>atom-fixture</id><title>更新日期不是发表日期</title>
<updated>Tue, 13 Oct 2026 10:00:00 +0800</updated><content:encoded>&lt;p&gt;Atom 测试文字&lt;/p&gt;</content:encoded></entry></feed>'''.encode()


def encoded(raw):
    return base64.b64encode(raw).decode('ascii')


def opml(*outlines):
    return ('<opml version="2.0"><head><title>合成清单</title></head><body>' + ''.join(outlines) + '</body></opml>').encode()


def outline(name, url=None, **attrs):
    fields = {'text': name, **attrs}
    if url is not None:
        fields['xmlUrl'] = url
    return '<outline ' + ' '.join(key + '=' + quoteattr(value) for key, value in fields.items()) + '/>'


class WechatImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = '2026-10-15T10:00:00+08:00'
        self.path = Path(self.tmp.name) / 'subscriptions.sqlite'
        self.store = SubscriptionStore(self.path, clock=lambda: self.now)
        self.service = WechatImport(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def preview(self, raw=RSS, service=None):
        return (service or self.service).preview('file', xml_base64=encoded(raw))

    def confirm(self, preview, candidates=None, service=None, **changes):
        args = {'preview_id': preview['preview_id'],
                'selections': [{'id': row['id'], 'name': row['name']} for row in (candidates or preview['candidates']) if row['enabled']],
                'tags': ['产业'], 'use_brief': True, 'use_narrative': True}
        args.update(changes)
        return (service or self.service).confirm(**args)

    def raw_files(self):
        return {path.name: path.read_bytes() for path in (self.path.parent / 'raw').glob('*.xml')}

    def tables(self):
        with closing(sqlite3.connect(self.path)) as db:
            return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def counts(self):
        with closing(sqlite3.connect(self.path)) as db:
            return {table: db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                    for table in ['sources', 'source_events', 'items', 'versions', 'reads']}

    def assert_safe(self, value):
        rendered = json.dumps(value, ensure_ascii=False)
        for secret in ['PRIVATE_FEED_TOKEN', 'PRIVATE_ARTICLE_KEY', 'provider_id', 'feed_url', 'xmlUrl', 'xml_base64']:
            self.assertNotIn(secret, rendered)
        return rendered

    def proof(self, source_id):
        return verify_feed_originals(self.store, {'items': [
            {**row, 'source_id': source_id} for row in self.store.digest()['library_items']
            if row['source_name'] == next(s['name'] for s in self.store.list() if s['source_id'] == source_id)]})

    def test_file_preview_has_no_network_database_or_raw_writes_and_is_not_mutable(self):
        before = self.path.read_bytes()
        with patch('backend.subscriptions.wechat_import.fetch_feed', side_effect=AssertionError('no request')):
            preview = self.preview()
        self.assertEqual(preview['format'], 'rss2')
        self.assertEqual(preview['candidates'][0]['item_count'], 1)
        self.assertEqual(preview['expires_in_seconds'], 900)
        self.assertTrue(preview['candidates'][0]['enabled'])
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(self.raw_files(), {})
        self.assertNotIn('wechat_import_receipts', self.tables())
        self.assert_safe(preview)
        preview['candidates'][0]['enabled'] = False
        result = self.confirm(preview, selections=[{'id': preview['candidates'][0]['id'], 'name': '已确认测试'}])
        self.assertEqual(result['registered_count'], 1)
        self.assertEqual(self.store.list()[0]['name'], '已确认测试')

    def test_file_confirm_saves_exact_bytes_read_receipt_and_legacy_proof(self):
        preview = self.preview()
        self.now = '2026-10-15T10:10:00+08:00'
        result = self.confirm(preview)
        self.assertEqual(result['registered_count'], 1)
        self.assertEqual(result['reused_count'], 0)
        self.assertTrue(result['contents_imported'])
        self.assertEqual(result['imported_item_count'], 1)
        self.assertEqual(result['new_version_count'], 1)
        source = self.store.list()[0]
        self.assertEqual(source['kind'], 'wechat')
        self.assertEqual(source['acquisition_mode'], 'xml_import_only')
        self.assertEqual(source['registered_at'], self.now)
        self.assertEqual(source['last_read']['captured_at'], self.now)
        self.assertEqual(source['last_read']['previewed_at'], '2026-10-15T10:00:00+08:00')
        self.assertIsNone(source['last_read']['fetched_at'])
        self.assertEqual(list(self.raw_files().values()), [RSS])
        self.assertTrue(self.proof(source['source_id'])[0]['raw_feed_fields_recovered'])
        browser = SubscriptionBrowser(self.store).source(source['source_id'])
        self.assertEqual(browser['total_items'], 1)
        self.assertFalse(self.store.digest()['library_items'][0]['quote_eligible'])
        self.assertFalse(browser['items'][0]['can_play'])
        self.assert_safe([result, self.store.list(), self.store.digest(), browser])

    def test_url_preview_reads_exactly_once_and_confirm_preserves_fetched_time(self):
        before = self.path.read_bytes()
        address = 'https://EXAMPLE.org:443/feed?token=PRIVATE_FEED_TOKEN'
        with patch('backend.subscriptions.wechat_import.fetch_feed', return_value=RSS) as fetch:
            preview = self.service.preview('url', url=address)
            self.assertEqual(before, self.path.read_bytes())
            self.now = '2026-10-15T10:15:00+08:00'
            result = self.confirm(preview)
        fetch.assert_called_once_with('https://example.org/feed?token=PRIVATE_FEED_TOKEN')
        source = self.store.list()[0]
        self.assertEqual(source['acquisition_mode'], 'remote_https')
        self.assertEqual(source['last_read']['fetched_at'], '2026-10-15T10:00:00+08:00')
        self.assertEqual(source['last_read']['captured_at'], self.now)
        self.assertEqual(result['fetched_at'], '2026-10-15T10:00:00+08:00')
        self.assert_safe([preview, result, self.store.list()])

    def test_url_denial_has_no_retry_or_write_and_does_not_echo_provider_error(self):
        before = self.path.read_bytes()
        with patch('backend.subscriptions.wechat_import.fetch_feed', side_effect=ValueError('HTTP 403 PRIVATE_FEED_TOKEN')) as fetch:
            with self.assertRaises(ValueError) as error:
                self.service.preview('url', url='https://example.org/feed')
        self.assertNotIn('PRIVATE_FEED_TOKEN', str(error.exception))
        fetch.assert_called_once()
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(self.raw_files(), {})

    def test_direct_article_and_local_http_have_helpful_errors_without_request(self):
        before = self.path.read_bytes()
        with patch('backend.subscriptions.wechat_import.fetch_feed') as fetch:
            for address in ['https://mp.weixin.qq.com/s?__biz=PRIVATE_FEED_TOKEN', 'https://mp.weixin.qq.com/s/abc',
                            'http://127.0.0.1:8001/feed/id.rss', 'http://192.168.1.2:8001/feed/id.rss',
                            'https://127.1/feed', 'https://0x7f000001/feed', 'https://host.internal/feed',
                            'https://@example.org/feed', 'https://example.org/feed#secret']:
                with self.subTest(address=address), self.assertRaises(ValueError) as error:
                    self.service.preview('url', url=address)
                self.assertNotIn('PRIVATE_FEED_TOKEN', str(error.exception))
                self.assertRegex(str(error.exception), 'RSS|XML|HTTPS')
            fetch.assert_not_called()
        self.assertEqual(before, self.path.read_bytes())

    def test_bad_xml_encodings_html_dtd_and_size_fail_without_any_write(self):
        before = self.path.read_bytes()
        bad = [b'', b'<html><title>login</title></html>', b'<rss><channel>', b'x' * (MAX_FILE_BYTES + 1),
               '<!DOCTYPE rss [<!ENTITY x "PRIVATE_FEED_TOKEN">]><rss><channel/></rss>'.encode('utf-16'),
               '<!DOCTYPE opml [<!ENTITY x "PRIVATE_FEED_TOKEN">]><opml><body/></opml>'.encode('utf-32')]
        for raw in bad:
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                self.preview(raw)
        with self.assertRaises(ValueError):
            self.service.preview('file', xml_base64='not base64!')
        with self.assertRaises(ValueError):
            self.service.preview('file', xml_base64=encoded(RSS), url='https://example.org/feed')
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(self.raw_files(), {})
        self.assertEqual(self.store.list(), [])
        self.assertNotIn('wechat_import_receipts', self.tables())

    def test_opml_previews_invalid_and_duplicate_rows_and_imports_selected_links_only(self):
        raw = opml('<outline text="财经">' + outline('甲', 'https://example.org/feed?token=PRIVATE_FEED_TOKEN', type='rss')
                   + outline('甲重复', 'https://EXAMPLE.org:443/feed?token=PRIVATE_FEED_TOKEN', type='atom')
                   + outline('乙', 'https://second.example.org/feed.atom', type='rss') + '</outline>',
                   outline('普通网页', htmlUrl='https://example.org/article'),
                   outline('不是feed类型', 'https://third.example.org/feed', type='link'),
                   outline('本机', 'http://127.0.0.1:8001/feed/test.rss'))
        before = self.path.read_bytes()
        with patch('backend.subscriptions.wechat_import.fetch_feed', side_effect=AssertionError('OPML must not fetch candidates')):
            preview = self.preview(raw)
            self.assertEqual(preview['format'], 'opml')
            self.assertEqual(len(preview['candidates']), 6)
            self.assertEqual(preview['duplicate_count'], 1)
            self.assertEqual(sum(row['enabled'] for row in preview['candidates']), 2)
            self.assertEqual(before, self.path.read_bytes())
            result = self.confirm(preview, candidates=[preview['candidates'][2]])
        self.assertEqual(result['registered_count'], 1)
        self.assertFalse(result['contents_imported'])
        self.assertEqual(result['imported_item_count'], 0)
        self.assertEqual(self.raw_files(), {})
        self.assertEqual(self.store.list()[0]['name'], '乙')
        self.assertIsNone(self.store.list()[0]['last_read'])
        self.assertEqual(self.store.digest()['count'], 0)
        self.assert_safe([preview, result, self.store.list()])

    def test_url_opml_reads_only_the_uploaded_directory_and_no_selected_feed(self):
        raw = opml(outline('甲', 'https://example.org/feed'), outline('乙', 'https://second.example.org/feed'))
        with patch('backend.subscriptions.wechat_import.fetch_feed', return_value=raw) as fetch:
            preview = self.service.preview('url', url='https://directory.example.org/subscriptions.opml')
            result = self.confirm(preview)
        fetch.assert_called_once_with('https://directory.example.org/subscriptions.opml')
        self.assertEqual(result['registered_count'], 2)
        self.assertEqual(self.counts()['reads'], 0)
        self.assertEqual(self.raw_files(), {})

    def test_more_than_fifty_outlines_rejected_including_folders_without_truncation(self):
        before = self.path.read_bytes()
        too_many = opml(*(outline('测试' + str(i), 'https://example.org/' + str(i)) for i in range(51)))
        with self.assertRaisesRegex(ValueError, '50'):
            self.preview(too_many)
        nested = '<outline text="folder">' + ''.join(outline(str(i), 'https://example.org/' + str(i)) for i in range(50)) + '</outline>'
        with self.assertRaisesRegex(ValueError, '50'):
            self.preview(opml(nested))
        self.assertEqual(before, self.path.read_bytes())

    def test_all_confirmation_fields_validate_before_any_persistent_mutation(self):
        preview = self.preview(opml(outline('甲', 'https://example.org/feed'), outline('乙', 'https://second.example.org/feed'), outline('坏项')))
        before = self.path.read_bytes()
        selected = [{'id': preview['candidates'][0]['id'], 'name': '甲'}]
        invalid = [
            {'selections': selected + [{'id': 'candidate-unknown', 'name': '不存在'}]},
            {'selections': selected * 2},
            {'selections': selected + [{'id': preview['candidates'][2]['id'], 'name': '不可用'}]},
            {'selections': selected + [{'id': preview['candidates'][1]['id'], 'name': 'x' * 121}]},
            {'selections': [{'id': preview['candidates'][0]['id'], 'name': '<script>bad</script>'}]},
            {'selections': [{'id': preview['candidates'][0]['id'], 'name': 'test', 'url': 'https://other.example/feed'}]},
            {'selections': []}, {'tags': ['good', 'bad\x00']}, {'use_brief': 'true'}, {'use_narrative': 1}]
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.confirm(preview, **change)
            self.assertEqual(before, self.path.read_bytes())
            self.assertEqual(self.raw_files(), {})
            self.assertNotIn('wechat_import_receipts', self.tables())

    def test_confirmation_replay_is_write_free_and_cannot_change_selection_settings(self):
        preview = self.preview()
        first = self.confirm(preview)
        before, raw = self.path.read_bytes(), self.raw_files()
        repeated = self.confirm(preview)
        self.assertTrue(repeated['replayed'])
        self.assertEqual({**first, 'replayed': True}, repeated)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(raw, self.raw_files())
        with self.assertRaises(ValueError):
            self.confirm(preview, tags=['changed'])
        self.assertEqual(before, self.path.read_bytes())

    def test_fresh_identical_xml_preview_reuses_persisted_content_and_original_settings(self):
        first = self.confirm(self.preview())
        counts, raw = self.counts(), self.raw_files()
        other = WechatImport(SubscriptionStore(self.path, clock=lambda: self.now))
        preview = self.preview(service=other)
        self.now = '2026-10-15T11:00:00+08:00'
        repeated = self.confirm(preview, service=other,
            selections=[{'id': preview['candidates'][0]['id'], 'name': '不得覆盖原设置'}], tags=['新标签'], use_brief=False, use_narrative=False)
        self.assertEqual(repeated['registered_count'], 0)
        self.assertEqual(repeated['reused_count'], 1)
        self.assertFalse(repeated['contents_imported'])
        self.assertEqual(repeated['sources'][0]['source_id'], first['sources'][0]['source_id'])
        self.assertEqual(self.counts(), counts)
        self.assertEqual(self.raw_files(), raw)
        source = self.store.list()[0]
        self.assertEqual(source['name'], '合成测试公众号')
        self.assertEqual(source['tags'], ['产业'])
        self.assertTrue(source['use_brief'])
        self.assertTrue(source['use_narrative'])

    def test_replay_and_fresh_xml_reuse_reject_missing_or_tampered_originals_without_writes(self):
        for tamper in [False, True]:
            with self.subTest(tamper=tamper), tempfile.TemporaryDirectory() as directory:
                store = SubscriptionStore(Path(directory) / 'subscriptions.sqlite', clock=lambda: self.now)
                service = WechatImport(store)
                preview = self.preview(service=service)
                result = self.confirm(preview, service=service)
                raw = next((store.path.parent / 'raw').glob('*.xml'))
                if tamper:
                    raw.write_bytes(RSS.replace('这只是用于工程验证的文字。'.encode(), '被改变的测试文字'.encode()))
                else:
                    raw.unlink()
                original_state = {path.name: path.read_bytes() for path in raw.parent.glob('*.xml')}
                before = store.path.read_bytes()
                with self.assertRaisesRegex(ValueError, '原始文件'):
                    self.confirm(preview, service=service)
                fresh = self.preview(service=service)
                with self.assertRaisesRegex(ValueError, '原始文件'):
                    self.confirm(fresh, service=service)
                self.assertEqual(before, store.path.read_bytes())
                self.assertEqual(original_state, {path.name: path.read_bytes() for path in raw.parent.glob('*.xml')})
                self.assertEqual(store.list()[0]['name'], result['sources'][0]['name'])

    def test_content_receipt_cannot_rebind_an_original_to_another_source_or_read(self):
        preview = self.preview()
        self.confirm(preview)
        second = self.store.add('另一测试源', 'wechat', None)
        with self.store.db() as db:
            row = db.execute("SELECT identity,payload FROM wechat_import_receipts WHERE identity LIKE 'xml:%'").fetchone()
            receipt = json.loads(row[1])
            receipt['source_id'] = second['source_id']
            db.execute('UPDATE wechat_import_receipts SET payload=? WHERE identity=?', (pack(receipt), row[0]))
        before, raw = self.path.read_bytes(), self.raw_files()
        with self.assertRaisesRegex(ValueError, '来源记录'):
            self.confirm(preview)
        with self.assertRaisesRegex(ValueError, '来源记录'):
            self.confirm(self.preview())
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(raw, self.raw_files())

    def test_existing_url_is_reused_without_altering_any_settings_and_proof_stays_valid(self):
        source = self.store.add('原有博客名称', 'blog', 'https://EXAMPLE.org:443/feed?token=PRIVATE_FEED_TOKEN', ['旧标签'], use_brief=False)
        with self.store.db() as db:
            original = db.execute('SELECT payload FROM sources').fetchone()[0]
        with patch('backend.subscriptions.wechat_import.fetch_feed', return_value=RSS):
            preview = self.service.preview('url', url='https://example.org/feed?token=PRIVATE_FEED_TOKEN')
            result = self.confirm(preview, use_brief=True)
        self.assertEqual(result['registered_count'], 0)
        self.assertEqual(result['reused_count'], 1)
        self.assertTrue(result['contents_imported'])
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT payload FROM sources').fetchone()[0], original)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_events').fetchone()[0], 1)
        self.assertEqual(result['sources'][0]['kind'], 'blog')
        self.assertEqual(result['sources'][0]['source_id'], source['source_id'])
        self.assertEqual(SubscriptionBrowser(self.store).source(source['source_id'])['total_items'], 1)
        self.assert_safe([preview, result, self.store.list()])

    def test_paused_existing_url_rejects_content_import_before_receipt_or_raw_write(self):
        source = self.store.add('暂停测试', 'wechat', 'https://example.org/feed')
        self.store.pause(source['source_id'], True)
        with patch('backend.subscriptions.wechat_import.fetch_feed', return_value=RSS):
            preview = self.service.preview('url', url='https://example.org/feed')
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, '暂停'):
            self.confirm(preview)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(self.raw_files(), {})
        self.assertNotIn('wechat_import_receipts', self.tables())

    def test_duplicate_url_race_between_two_services_creates_one_source(self):
        services = [self.service, WechatImport(SubscriptionStore(self.path, clock=lambda: self.now))]
        plans = [self.preview(opml(outline('服务' + str(i), 'https://example.org/feed?token=PRIVATE_FEED_TOKEN')), service=service)
                 for i, service in enumerate(services)]
        barrier = threading.Barrier(2)
        def commit(i):
            barrier.wait(timeout=5)
            return self.confirm(plans[i], service=services[i])
        with patch('backend.subscriptions.wechat_import.fetch_feed', side_effect=AssertionError('no requests')), ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(commit, range(2)))
        self.assertEqual(sum(result['registered_count'] for result in results), 1)
        self.assertEqual(sum(result['reused_count'] for result in results), 1)
        self.assertEqual(self.counts()['sources'], 1)
        self.assertEqual(self.counts()['source_events'], 1)
        self.assertEqual(self.counts()['reads'], 0)
        self.assertEqual(len({result['sources'][0]['source_id'] for result in results}), 1)
        self.assert_safe(results)

    def test_failure_after_raw_write_rolls_back_sources_receipts_and_private_file(self):
        preview = self.preview()
        before = self.path.read_bytes()
        def fail_report(value):
            if isinstance(value, dict) and value.get('status') == 'ok':
                raise OSError('synthetic storage failure')
            return pack(value)
        with patch('backend.subscriptions.wechat_import.pack', side_effect=fail_report):
            with self.assertRaises(OSError):
                self.confirm(preview)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(self.raw_files(), {})
        self.assertNotIn('wechat_import_receipts', self.tables())
        self.assertEqual(self.counts()['sources'], 0)
        # The unconsumed preview remains usable after the storage issue is fixed.
        self.assertEqual(self.confirm(preview)['registered_count'], 1)

    def test_old_source_versions_raw_and_research_proofs_remain_unchanged(self):
        old = self.store.add('原有测试源', 'blog', 'https://old.example.org/feed')
        self.store.ingest(old['source_id'], RSS, 'synthetic_existing_capture')
        with self.store.db() as db:
            sources = [tuple(row) for row in db.execute('SELECT * FROM sources')]
            versions = [tuple(row) for row in db.execute('SELECT * FROM versions')]
        old_raw = self.raw_files()
        old_items = [{**item, 'source_id': old['source_id']} for item in self.store.digest()['library_items']]
        prior_proof = verify_feed_originals(self.store, {'items': old_items})
        self.now = '2026-10-15T10:20:00+08:00'
        self.confirm(self.preview(ATOM))
        with self.store.db() as db:
            self.assertEqual([tuple(row) for row in db.execute('SELECT * FROM sources WHERE id=?', (old['source_id'],))], sources)
            for row in versions:
                self.assertEqual(tuple(db.execute('SELECT * FROM versions WHERE item_id=? AND version_id=?', row[:2]).fetchone()), row)
        self.assertEqual(verify_feed_originals(self.store, {'items': old_items}), prior_proof)
        for name, raw in old_raw.items():
            self.assertEqual(self.raw_files()[name], raw)
        atom = next(item for item in self.store.digest()['library_items'] if item['source_name'] != '原有测试源')
        self.assertIsNone(atom['published_at'])
        self.assertEqual(atom['body'], 'Atom 测试文字')
        self.assertFalse(atom['quote_eligible'])

    def test_preview_ttl_and_twenty_plan_bound_expire_safely(self):
        with patch('backend.subscriptions.wechat_import.time.monotonic', return_value=0) as clock:
            preview = self.preview()
            clock.return_value = PREVIEW_TTL_SECONDS
            with self.assertRaisesRegex(ValueError, '过期'):
                self.confirm(preview)
        plans = [self.preview() for _ in range(MAX_PREVIEWS + 1)]
        self.assertEqual(len(self.service._previews), MAX_PREVIEWS)
        with self.assertRaisesRegex(ValueError, '过期'):
            self.confirm(plans[0])
        self.assertEqual(self.store.list(), [])
        self.assertEqual(self.raw_files(), {})

    def test_directory_is_rejected_and_combined_summary_empty_content_are_disclosed(self):
        before = self.path.read_bytes()
        directory = '<rss><channel><title>WeRSS订阅</title><item><id>one</id><title>公众号</title><link>http://127.0.0.1:8001/rss/one</link></item></channel></rss>'.encode()
        with self.assertRaisesRegex(ValueError, '公众号目录'):
            self.preview(directory)
        combined = '<rss><channel><title>合成合并feed</title><link>https://example.org/feed/all.rss</link><item><title>仅标题</title></item></channel></rss>'.encode()
        preview = self.preview(combined)
        warnings = ' '.join(preview['warnings'])
        self.assertIn('多个公众号', warnings)
        self.assertIn('摘要', warnings)
        self.assertIn('没有正文', warnings)
        self.assertEqual(before, self.path.read_bytes())

    def test_untrusted_display_titles_do_not_echo_feed_urls_or_html(self):
        raw = opml(outline('<b>名称</b> https://example.org/feed?token=PRIVATE_FEED_TOKEN', 'https://example.org/feed?token=PRIVATE_FEED_TOKEN'))
        preview = self.preview(raw)
        name = preview['candidates'][0]['name']
        self.assertNotIn('<b>', name)
        self.assertIn('example.org', name)
        self.assert_safe(preview)


if __name__ == '__main__':
    unittest.main()
