"""Local fixtures only: no real source collection or audio fetch."""
from hashlib import sha256
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from xml.sax.saxutils import quoteattr

from backend.subscriptions.browse import SubscriptionBrowser, audio_link
from backend.subscriptions.research import fingerprint, verify_feed_originals
from backend.subscriptions.store import SubscriptionStore, pack


def fixture(url='https://media.example.org/episode.mp3', media_type='audio/mpeg', body='本地测试节目介绍', homepage='https://example.org/podcast', identity='episode-1'):
    return (f'<rss><channel><title>本地测试播客，非真实信源</title><link>{homepage}</link>'
            f'<item><guid>{identity}</guid><title>本地测试节目</title><link>https://example.org/episode</link>'
            f'<description>{body}</description><enclosure url={quoteattr(url)} type={quoteattr(media_type)}/>'
            '</item></channel></rss>').encode('utf8')


def ximalaya_wrapper(child='https://aod.cos.tx.xmcdn.com/fictional-fixture.m4a', **changes):
    fields = {'channel': 'rss', 'album_id': '12345678', 'track_id': '1234567890',
              'uid': '12345678901234567890', 'jt': child}
    fields.update(changes)
    return 'https://jt.ximalaya.com//fictional-fixture.m4a?' + urlencode(fields)


class SubscriptionBrowseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stamp = '2026-10-14T10:00:00+08:00'
        self.store = SubscriptionStore(Path(self.tmp.name) / 'feeds.sqlite', clock=lambda: self.stamp)
        self.source = self.store.add('测试播客，非真实信源', 'podcast', 'https://example.org/feed?token=FICTIONAL_SECRET')
        self.sid = self.source['source_id']; self.browser = SubscriptionBrowser(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def ingest(self, raw=None):
        self.store.ingest(self.sid, raw or fixture())
        return self.browser.source(self.sid)['items'][0]

    def test_source_view_has_observed_homepage_and_version_with_no_feed_secret(self):
        item = self.ingest(); result = self.browser.source(self.sid)
        self.assertEqual(result['source']['homepage_url'], 'https://example.org/podcast')
        self.assertEqual(result['source']['homepage_basis'], 'observed_feed_channel_link')
        self.assertTrue(result['source']['homepage_provenance']['raw_feed_verified'])
        self.assertEqual(item['body_characters'], len('本地测试节目介绍'))
        self.assertTrue(item['can_play']); self.assertIsNone(item['published_at'])
        self.assertFalse(result['items_truncated']); self.assertEqual(result['new_collection_requests'], 0)
        self.assertNotIn('FICTIONAL_SECRET', json.dumps(result)); self.assertNotIn('feed_url', json.dumps(result))
        self.assertNotIn('media_url', item)  # Exposed only after an explicit playback request.

    def test_library_retains_baseline_new_publication_and_backfill_with_read_only_classification(self):
        first=self.ingest()
        self.stamp='2026-10-15T10:00:00+08:00'
        raw=('<rss><channel><item><guid>new-today</guid><title>今天的新节目</title>'
            '<pubDate>2026-10-15T07:00:00+08:00</pubDate><description>新节目介绍</description></item>'
            '<item><guid>backfill</guid><title>旧节目补录</title><pubDate>2026-10-13T07:00:00+08:00</pubDate>'
            '<description>旧节目介绍</description></item><item><guid>unknown</guid><title>发表时间未知</title>'
            '<description>未提供日期</description></item></channel></rss>').encode()
        self.store.ingest(self.sid,raw)
        before=self.store.path.read_bytes();view=self.browser.source(self.sid)
        self.assertEqual(view['total_items'],4)
        self.assertEqual(view['source']['update_baseline']['baseline_at'],'2026-10-14T10:00:00+08:00')
        by_title={i['title']:i for i in view['items']}
        self.assertEqual(by_title['本地测试节目']['subscription_state'],'baseline_history')
        self.assertTrue(by_title['今天的新节目']['is_subscription_update'])
        self.assertEqual(by_title['旧节目补录']['subscription_state'],'historical_backfill')
        self.assertEqual(by_title['发表时间未知']['subscription_state'],'publication_time_unknown')
        self.assertFalse(by_title['发表时间未知']['is_subscription_update'])
        self.assertEqual(before,self.store.path.read_bytes())
        self.assertTrue(self.browser.playback(first['item_id'],first['version_id'])['can_play'])
        self.assertNotIn('FICTIONAL_SECRET',json.dumps(view))

    def test_playback_recovers_exact_legacy_raw_capture_without_rewriting_versions(self):
        item = self.ingest()
        with self.store.db() as db:
            original = db.execute('SELECT payload FROM versions WHERE item_id=?', (item['item_id'],)).fetchone()[0]
        before = self.store.path.read_bytes()
        with patch('backend.subscriptions.feeds.fetch_feed', side_effect=AssertionError('must not collect')):
            result = self.browser.playback(item['item_id'], item['version_id'])
        self.assertTrue(result['can_play']); self.assertEqual(result['mime_type'], 'audio/mpeg')
        self.assertEqual(result['media_url'], 'https://media.example.org/episode.mp3')
        self.assertEqual(result['original_url'], 'https://example.org/episode')
        self.assertTrue(result['provenance']['exact_saved_version_verified'])
        self.assertEqual(result['provenance']['body_sha256'], sha256('本地测试节目介绍'.encode()).hexdigest())
        self.assertFalse(result['audio_fetched']); self.assertFalse(result['redirect_target_verified'])
        self.assertEqual(result['model_calls'], 0); self.assertEqual(before, self.store.path.read_bytes())
        self.assertEqual(fingerprint(json.loads(original)), item['version_id'])

    def test_older_parser_schema_subset_remains_valid_for_existing_research(self):
        item = self.ingest()
        # Simulate an existing pre-media-flags version without changing XML.
        # This is a temporary test database, not a production migration.
        with self.store.db() as db:
            payload = json.loads(db.execute('SELECT payload FROM versions WHERE item_id=?', (item['item_id'],)).fetchone()[0])
            for key in ['image_enclosure_present', 'podcast_media_present', 'enclosure_types']:
                payload.pop(key)
            legacy_version = fingerprint(payload)
            db.execute('UPDATE versions SET version_id=?,payload=? WHERE item_id=?', (legacy_version, pack(payload), item['item_id']))
        selected = {**payload, 'source_id': self.sid, 'item_id': item['item_id'],
                    'version_id': legacy_version, 'captured_at': item['captured_at']}
        self.assertTrue(verify_feed_originals(self.store, {'items': [selected]})[0]['raw_feed_fields_recovered'])
        result = self.browser.playback(item['item_id'], legacy_version)
        self.assertTrue(result['can_play']); self.assertNotIn('podcast_media_present', result['provenance']['recorded_fields_verified'])

    def test_missing_original_is_unavailable_and_changed_saved_version_is_rejected(self):
        item = self.ingest(); raw = next((self.store.path.parent / 'raw').glob('*.xml'))
        raw.unlink()
        result = self.browser.playback(item['item_id'], item['version_id'])
        self.assertFalse(result['can_play']); self.assertEqual(result['reason'], 'saved_feed_original_unavailable')
        self.assertIsNone(result['provenance']); self.assertFalse(self.browser.source(self.sid)['items'][0]['can_play'])
        with self.store.db() as db:
            payload = json.loads(db.execute('SELECT payload FROM versions WHERE item_id=?', (item['item_id'],)).fetchone()[0])
            payload['title'] = 'Forged metadata'
            db.execute('UPDATE versions SET payload=? WHERE item_id=?', (pack(payload), item['item_id']))
        with self.assertRaises(ValueError): self.browser.playback(item['item_id'], item['version_id'])

    def test_fixed_old_version_does_not_adopt_later_audio_or_title(self):
        first = self.ingest()
        self.stamp = '2026-10-14T11:00:00+08:00'
        second = self.ingest(fixture(url='https://media.example.org/new.mp3', body='新版本节目介绍'))
        self.assertNotEqual(first['version_id'], second['version_id'])
        old = self.browser.playback(first['item_id'], first['version_id'])
        new = self.browser.playback(second['item_id'], second['version_id'])
        self.assertEqual(old['media_url'], 'https://media.example.org/episode.mp3')
        self.assertEqual(new['media_url'], 'https://media.example.org/new.mp3')
        self.assertEqual(old['captured_at'], '2026-10-14T10:00:00+08:00')

    def test_missing_enclosures_video_and_unsafe_urls_are_explicitly_unavailable(self):
        for media_type, url, reason in [
            ('video/mp4', 'https://media.example.org/video.mp4', 'recognized_audio_enclosure_missing'),
            ('application/octet-stream', 'https://media.example.org/audio.mp3', 'recognized_audio_enclosure_missing'),
            ('audio/mpeg', 'https://media.example.org/audio.mp3?signature=PRIVATE', 'audio_url_not_public_https_without_parameters'),
            ('audio/mpeg', 'https://user:pass@media.example.org/audio.mp3', 'audio_url_not_public_https_without_parameters'),
            ('audio/mpeg', 'https://127.0.0.1/audio.mp3', 'audio_url_not_public_https_without_parameters')]:
            with self.subTest(media_type=media_type, url=url):
                self.stamp = '2026-10-14T12:00:00+08:00'
                item = self.ingest(fixture(url=url, media_type=media_type))
                result = self.browser.playback(item['item_id'], item['version_id'])
                self.assertFalse(result['can_play']); self.assertEqual(result['reason'], reason)
                self.assertIsNone(result['media_url'])
                self.assertNotIn('signature=PRIVATE', json.dumps(result))

    def test_url_validation_handles_browser_numeric_hosts_and_private_ipv6(self):
        for url in ['https://localhost/a.mp3', 'https://127.1/a.mp3', 'https://0177.0.0.1/a.mp3',
                    'https://0x7f000001/a.mp3', 'https://%31%32%37.0.0.1/a.mp3', 'https://[::1]/a.mp3',
                    'https://[fc00::1]/a.mp3', 'https://lan/a.mp3', 'https://host.internal/a.mp3',
                    'http://example.org/a.mp3', 'https://example.org:444/a.mp3',
                    'https://example.org/a.mp3#token', 'javascript:alert(1)', 'https://example.org/ a.mp3']:
            with self.subTest(url=url): self.assertIsNone(audio_link(url))
        self.assertEqual(audio_link('https://media.example.org/a.mp3'), 'https://media.example.org/a.mp3')
        self.assertEqual(audio_link('https://[2606:4700:4700::1111]/a.mp3'), 'https://[2606:4700:4700::1111]/a.mp3')

    def test_paused_source_archive_stays_readable_without_collecting(self):
        item = self.ingest(); self.store.pause(self.sid, True)
        result = self.browser.source(self.sid)
        self.assertFalse(result['source']['active']); self.assertEqual(result['total_items'], 1)
        self.assertTrue(self.browser.playback(item['item_id'], item['version_id'])['can_play'])

    def test_unknown_ids_paths_and_raw_or_version_tampering_fail_closed(self):
        item = self.ingest()
        for sid in ['../../harness/.env.local', 'subscription-' + 'f' * 16]:
            with self.assertRaises(ValueError): self.browser.source(sid)
        for iid, vid in [('../../config', item['version_id']), (item['item_id'], 'f' * 64)]:
            with self.assertRaises(ValueError): self.browser.playback(iid, vid)
        raw = next((self.store.path.parent / 'raw').glob('*.xml'))
        raw.write_bytes(fixture(url='https://media.example.org/forged.mp3'))
        with self.assertRaises(ValueError): self.browser.playback(item['item_id'], item['version_id'])
        with self.assertRaises(ValueError): self.browser.source(self.sid)

    def test_source_home_fallback_is_labelled_and_import_without_home_stays_unknown(self):
        self.ingest(fixture(homepage='https://example.org/?token=SECRET'))
        result = self.browser.source(self.sid)
        self.assertEqual(result['source']['homepage_url'], 'https://example.org/')
        self.assertEqual(result['source']['homepage_basis'], 'feed_host_home_fallback_not_verified_source_homepage')
        self.assertNotIn('SECRET', json.dumps(result))
        source = self.store.add('导入测试', 'blog', None)
        self.store.ingest(source['source_id'], fixture(homepage='').replace(b'https://media.example.org/episode.mp3', b'/relative.mp3'))
        result = self.browser.source(source['source_id'])
        self.assertIsNone(result['source']['homepage_url']); self.assertFalse(result['items'][0]['can_play'])
        plain_source = self.store.add('无频道主页测试', 'blog', 'https://plain.example.org/feed')
        self.store.ingest(plain_source['source_id'], fixture(homepage=''))
        plain_result = self.browser.source(plain_source['source_id'])
        self.assertEqual(plain_result['source']['homepage_url'], 'https://plain.example.org/')
        self.assertEqual(plain_result['source']['homepage_basis'], 'feed_host_home_fallback_not_verified_source_homepage')

    def test_latest_100_explicitly_truncated_and_future_capture_excluded(self):
        items = ''.join(f'<item><guid>fixed-{i}</guid><title>本地测试 {i}</title><description>测试</description></item>' for i in range(102))
        self.store.ingest(self.sid, ('<rss><channel>' + items + '</channel></rss>').encode())
        result = self.browser.source(self.sid)
        self.assertEqual(result['total_items'], 102); self.assertEqual(len(result['items']), 100)
        self.assertTrue(result['items_truncated']); self.assertEqual(result['max_items'], 100)
        self.stamp = '2026-10-14T11:00:00+08:00'
        self.store.ingest(self.sid, fixture(identity='future-item'))
        self.stamp = '2026-10-14T10:30:00+08:00'
        self.assertEqual(self.browser.source(self.sid)['total_items'], 102)

    def test_atom_audio_and_channel_link_relative_urls_recovered(self):
        raw = b'<feed xmlns="http://www.w3.org/2005/Atom"><link href="/podcast"/><entry><id>atom-1</id><title>Fixture</title><content>Intro</content><link rel="enclosure" href="/a.mp3" type="audio/mpeg"/></entry></feed>'
        item = self.ingest(raw)
        result = self.browser.playback(item['item_id'], item['version_id'])
        self.assertEqual(result['media_url'], 'https://example.org/a.mp3')
        self.assertEqual(self.browser.source(self.sid)['source']['homepage_url'], 'https://example.org/podcast')

    def test_observed_ximalaya_wrapper_yields_only_saved_public_cdn_child(self):
        wrapper = ximalaya_wrapper()
        item = self.ingest(fixture(url=wrapper, media_type='audio/x-m4a'))
        before = self.store.path.read_bytes()
        with patch('backend.subscriptions.feeds.fetch_feed', side_effect=AssertionError('must not request wrapper')):
            result = self.browser.playback(item['item_id'], item['version_id'])
        self.assertTrue(result['can_play'])
        self.assertEqual(result['media_url'], 'https://aod.cos.tx.xmcdn.com/fictional-fixture.m4a')
        self.assertEqual(result['mime_type'], 'audio/x-m4a')
        self.assertEqual(result['media_url_derivation'], 'saved_ximalaya_jt_embedded_xmcdn_url')
        self.assertEqual(result['provenance']['wrapper_host'], 'jt.ximalaya.com')
        self.assertFalse(result['provenance']['wrapper_parameter_values_exposed'])
        self.assertFalse(result['redirect_target_verified']); self.assertFalse(result['audio_fetched'])
        self.assertEqual(before, self.store.path.read_bytes())
        serialized = json.dumps([result, self.browser.source(self.sid)])
        self.assertNotIn('12345678901234567890', serialized)
        self.assertNotIn('uid=', serialized); self.assertNotIn(wrapper, serialized)
        original = next((self.store.path.parent / 'raw').glob('*.xml')).read_bytes()
        self.assertIn(b'uid=12345678901234567890', original)

    def test_wrapper_exception_rejects_unknown_shapes_and_unsafe_children(self):
        cases = [
            ximalaya_wrapper().replace('jt.ximalaya.com', 'unknown.example.org'),
            ximalaya_wrapper().replace('jt.ximalaya.com', 'jt.ximalaya.com.evil.example.org'),
            ximalaya_wrapper().replace('https://', 'http://', 1),
            ximalaya_wrapper().replace('https://jt.', 'https://user:pass@jt.'),
            ximalaya_wrapper() + '&extra=unrecognized',
            ximalaya_wrapper() + '&uid=2',
            ximalaya_wrapper(album_id='not-digits'),
            ximalaya_wrapper(channel='not allowed'),
            ximalaya_wrapper(uid=''),
            ximalaya_wrapper('https://127.0.0.1/a.m4a'),
            ximalaya_wrapper('https://aod.cos.tx.xmcdn.com/a.m4a?signature=PRIVATE'),
            ximalaya_wrapper('https://aod.cos.tx.xmcdn.com.evil.example.org/a.m4a'),
            ximalaya_wrapper('https://evilmcdn.com/a.m4a'),
            ximalaya_wrapper('https://xmcdn.com@evil.example.org/a.m4a'),
            ximalaya_wrapper('http://aod.cos.tx.xmcdn.com/a.m4a'),
            ximalaya_wrapper('/relative.m4a'),
            'https://media.example.org/a.m4a?jt=https://aod.cos.tx.xmcdn.com/a.m4a',
        ]
        for index, url in enumerate(cases):
            with self.subTest(index=index):
                identity = 'invalid-' + str(index)
                self.store.ingest(self.sid, fixture(url=url, media_type='audio/x-m4a', identity=identity))
                iid = 'subscription-item-' + sha256((self.sid + '\0' + identity).encode()).hexdigest()[:24]
                selected = next(i for i in self.browser.source(self.sid)['items'] if i['item_id'] == iid)
                result = self.browser.playback(selected['item_id'], selected['version_id'])
                self.assertFalse(result['can_play']); self.assertIsNone(result['media_url'])

    def test_cached_parse_rechecks_original_file_before_each_new_request(self):
        item = self.ingest(fixture(url=ximalaya_wrapper(), media_type='audio/x-m4a'))
        self.assertTrue(self.browser.playback(item['item_id'], item['version_id'])['can_play'])
        raw = next((self.store.path.parent / 'raw').glob('*.xml'))
        raw.write_bytes(fixture(url=ximalaya_wrapper('https://aod.cos.tx.xmcdn.com/forged.m4a'), media_type='audio/x-m4a'))
        with self.assertRaises(ValueError): self.browser.playback(item['item_id'], item['version_id'])
        raw.unlink()
        unavailable = self.browser.playback(item['item_id'], item['version_id'])
        self.assertFalse(unavailable['can_play']); self.assertIsNone(unavailable['provenance'])

    def test_same_capture_publication_order_applies_before_visible_limit(self):
        start = datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=8)))
        entries = ''.join('<item><guid>dated-' + str(i) + '</guid><title>Fixture ' + str(i) + '</title>'
                          '<description>Fixture</description><pubDate>' + (start + timedelta(days=i)).isoformat() + '</pubDate></item>'
                          for i in range(102))
        entries += '<item><guid>unknown-date</guid><title>Unknown publication</title><description>Fixture</description></item>'
        self.store.ingest(self.sid, ('<rss><channel>' + entries + '</channel></rss>').encode())
        result = self.browser.source(self.sid)
        self.assertEqual(len(result['items']), 100); self.assertEqual(result['total_items'], 103)
        self.assertEqual(result['items'][0]['title'], 'Fixture 101')
        self.assertEqual(result['items'][-1]['title'], 'Fixture 2')
        # A newly captured revision still takes priority over publication date.
        self.stamp = '2026-10-14T11:00:00+08:00'
        revision = '<rss><channel><item><guid>dated-0</guid><title>Older episode revised</title><description>New revision</description><pubDate>' + start.isoformat() + '</pubDate></item></channel></rss>'
        self.store.ingest(self.sid, revision.encode())
        result = self.browser.source(self.sid)
        self.assertEqual(result['items'][0]['title'], 'Older episode revised')


if __name__ == '__main__': unittest.main()
