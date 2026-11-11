"""Offline page-driven checks; no real remote or local service traffic."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from backend.subscriptions.autocheck import SubscriptionAutoCheck
from backend.subscriptions.feeds import FeedReadError, fetch_feed
from backend.subscriptions.store import SubscriptionStore
from backend.subscriptions.updates import SubscriptionUpdates


def rss(*entries):
    return ('<rss version="2.0"><channel>' + ''.join(
        f'<item><guid>{key}</guid><title>{title}</title><pubDate>{date}</pubDate><description>{body}</description></item>'
        for key, title, date, body in entries) + '</channel></rss>').encode()


class AutoCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stamp = datetime(2026, 10, 15, 6, 0, tzinfo=timezone(timedelta(hours=8)))
        self.store = SubscriptionStore(Path(self.tmp.name) / 'subscriptions.sqlite', clock=lambda: self.stamp.isoformat())
        self.sid = self.store.add('测试播客', 'podcast', 'https://example.com/private.xml?token=SECRET')['source_id']
        self.raw = rss(('old', '旧节目', 'Wed, 14 Oct 2026 07:00:00 +0800', 'old body'))
        self.fetcher = Mock(side_effect=lambda url: self.raw)
        self.reader = lambda sid: self.store.refresh(sid, self.fetcher, acquisition='page_open_https_read', reuse_unchanged=True)
        self.auto = SubscriptionAutoCheck(self.store, auto_reader=self.reader,
            manual_reader=lambda sid: self.store.refresh(sid, self.fetcher))

    def tearDown(self):
        self.tmp.cleanup()

    def advance(self, seconds=300):
        self.stamp += timedelta(seconds=seconds)

    def counts(self):
        with self.store.db() as db:
            return {table: db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                    for table in ('reads', 'items', 'versions', 'rss_check_state')}

    def test_readonly_state_has_no_fetch_no_row_writes_and_no_private_address(self):
        before = self.counts()
        result = self.auto.state()
        self.assertEqual(self.counts(), before)
        self.fetcher.assert_not_called()
        self.assertTrue(result['sources'][0]['due'])
        self.assertNotIn('SECRET', json.dumps(result))
        self.assertNotIn('example.com', json.dumps(result))

    def test_initial_success_is_history_not_updates_even_when_initially_empty(self):
        first = self.auto.check(self.sid)
        self.assertEqual(first['status'], 'checked')
        self.assertTrue(first['report']['baseline_created'])
        self.assertEqual(first['report']['update_counts']['new_publication'], 0)
        self.assertEqual(first['report']['update_counts']['baseline_history'], 1)
        empty = self.store.add('空订阅', 'blog', 'https://empty.example/rss')['source_id']
        self.raw = rss()
        self.auto.check(empty)
        self.assertTrue(SubscriptionUpdates(self.store).snapshot()['sources'][empty]['baseline_established'])

    def test_cooldown_shared_between_tabs_instances_and_reopen(self):
        self.auto.check(self.sid)
        second = SubscriptionAutoCheck(self.store, auto_reader=self.reader)
        self.assertEqual(second.check(self.sid)['status'], 'cooldown')
        self.advance(299)
        self.assertEqual(second.check(self.sid)['status'], 'cooldown')
        self.advance(1)
        self.assertEqual(second.check(self.sid)['status'], 'checked')
        self.assertEqual(self.fetcher.call_count, 2)

    def test_unchanged_xml_reuses_verified_capture_and_does_not_duplicate_content(self):
        first = self.auto.check(self.sid)
        files = {p.name: p.read_bytes() for p in (self.store.path.parent / 'raw').glob('*.xml')}
        with self.store.db() as db:
            old = [tuple(r) for r in db.execute('SELECT * FROM reads')]
        self.advance()
        second = self.auto.check(self.sid)
        self.assertTrue(second['report']['unchanged'])
        self.assertEqual(second['report']['capture_id'], first['report']['capture_id'])
        self.assertEqual(second['report']['new_items'], 0)
        self.assertEqual(second['report']['new_versions'], 0)
        self.assertFalse(second['report']['baseline_created'])
        self.assertEqual({p.name: p.read_bytes() for p in (self.store.path.parent / 'raw').glob('*.xml')}, files)
        with self.store.db() as db:
            self.assertEqual([tuple(r) for r in db.execute('SELECT * FROM reads ORDER BY seq')][:len(old)], old)
        self.assertEqual(self.counts()['reads'], 2)
        self.assertEqual(self.counts()['items'], 1)
        self.assertEqual(self.auto.state()['sources'][0]['last_checked_at'], self.stamp.isoformat())

    def test_missing_or_corrupt_original_capture_cannot_be_reused(self):
        for corruption in ('delete', 'tamper'):
            with self.subTest(corruption=corruption):
                result = self.auto.check(self.sid)
                path = self.store.path.parent / 'raw' / (result['report']['capture_id'] + '.xml')
                if corruption == 'delete':
                    path.unlink()
                else:
                    path.write_bytes(b'corrupt')
                self.advance()
                refreshed = self.auto.check(self.sid)
                self.assertNotIn('raw_capture_reused', refreshed['report'])
                self.assertNotEqual(refreshed['report']['capture_id'], result['report']['capture_id'])
                self.advance()

    def test_later_publication_only_and_revision_backfill_not_repeated(self):
        self.auto.check(self.sid)
        self.advance(3600)
        self.raw = rss(('old', '旧节目修订', 'Wed, 14 Oct 2026 07:00:00 +0800', 'changed'),
                       ('new', '新节目', 'Thu, 15 Oct 2026 06:30:00 +0800', 'new'),
                       ('back', '补录历史', 'Tue, 13 Oct 2026 07:00:00 +0800', 'back'),
                       ('unknown', '缺发布时间', '', 'unknown'))
        result = self.auto.check(self.sid)['report']
        self.assertEqual(result['update_counts']['new_publication'], 1)
        self.assertEqual(result['update_counts']['historical_backfill'], 1)
        self.assertEqual(result['update_counts']['publication_time_unknown'], 1)
        self.assertEqual(result['update_counts']['revised_existing_item'], 1)
        before = SubscriptionUpdates(self.store).snapshot()
        self.advance()
        again = self.auto.check(self.sid)
        self.assertEqual(again['report']['update_counts']['new_publication'], 0)
        after = SubscriptionUpdates(self.store).snapshot()
        self.assertEqual(before['counts'], after['counts'])
        self.assertEqual(after['counts']['new_publication'], 1)

    def test_pause_xml_and_werss_skip_without_network_or_baseline(self):
        self.store.pause(self.sid, True)
        self.assertEqual(self.auto.check(self.sid)['status'], 'paused')
        xml = self.store.add('导入文件', 'other', None)['source_id']
        self.assertEqual(self.auto.check(xml)['status'], 'unsupported')
        local = self.store.add('公众号', 'wechat', None)['source_id']
        with self.store.db() as db:
            source = self.store.source(db, local)
            source['acquisition_mode'] = 'werss_service'
            db.execute('UPDATE sources SET payload=? WHERE id=?', (json.dumps(source), local))
        self.assertEqual(self.auto.check(local)['status'], 'unsupported')
        self.assertIn('手动读取', self.auto.state()['sources'][2]['skip_reason'])
        self.fetcher.assert_not_called()
        self.assertEqual(self.counts()['reads'], 0)
        self.assertEqual(self.counts()['rss_check_state'], 0)

    def test_missing_and_invalid_source_ids_cannot_create_claims_or_fetch(self):
        for sid in ('missing', '', None, [], ' x'):
            with self.subTest(sid=sid):
                with self.assertRaises(ValueError):
                    self.auto.check(sid)
        self.fetcher.assert_not_called()
        self.assertEqual(self.counts()['rss_check_state'], 0)

    def test_single_source_and_cross_instance_inflight_and_manual_share_claim(self):
        another = self.store.add('第二信源', 'blog', 'https://second.example/feed')['source_id']
        started, finish = threading.Event(), threading.Event()
        def slow(sid):
            started.set()
            self.assertTrue(finish.wait(3))
            return self.reader(sid)
        one = SubscriptionAutoCheck(self.store, auto_reader=slow)
        other = SubscriptionAutoCheck(self.store, auto_reader=self.reader)
        output = []
        worker = threading.Thread(target=lambda: output.append(one.check(self.sid)))
        worker.start()
        try:
            self.assertTrue(started.wait(2))
            self.assertEqual(other.check(self.sid)['status'], 'in_flight')
            self.assertEqual(other.manual(self.sid)['status'], 'in_flight')
            self.assertTrue(next(r for r in other.state()['sources'] if r['source_id'] == another)['due'])
            self.fetcher.assert_not_called()
        finally:
            finish.set(); worker.join()
        self.assertEqual(output[0]['status'], 'checked')
        self.assertEqual(self.fetcher.call_count, 1)

    def test_expired_abandoned_lease_recovers_after_cooldown(self):
        token, skipped = self.auto._claim(self.sid, False)
        self.assertIsNotNone(token)
        self.assertIsNone(skipped)
        self.assertEqual(self.auto.check(self.sid)['status'], 'in_flight')
        self.advance()
        self.assertEqual(self.auto.check(self.sid)['status'], 'checked')

    def test_401_403_429_stop_until_explicit_manual_retry_no_error_leak(self):
        for code in ('http_401', 'http_403', 'http_429'):
            with self.subTest(code=code):
                self.fetcher.side_effect = FeedReadError('PRIVATE_COOKIE_AND_URL', code, terminal=True)
                response = self.auto.check(self.sid)
                self.assertEqual(response['status'], 'blocked')
                self.assertNotIn('PRIVATE', json.dumps(response))
                calls = self.fetcher.call_count
                self.advance(7200)
                self.assertEqual(self.auto.check(self.sid)['status'], 'blocked')
                reopened = SubscriptionAutoCheck(self.store, auto_reader=self.reader)
                self.assertEqual(reopened.check(self.sid)['status'], 'blocked')
                self.assertEqual(self.fetcher.call_count, calls)
                self.fetcher.side_effect = lambda url: self.raw
                self.assertEqual(self.auto.manual(self.sid)['status'], 'ok')
                self.assertFalse(self.auto.state()['sources'][0]['blocked'])
                self.assertEqual(self.auto.check(self.sid)['status'], 'cooldown')
                self.advance()

    def test_manual_retry_still_refused_remains_blocked(self):
        self.fetcher.side_effect = FeedReadError('no', 'http_403', terminal=True)
        self.auto.check(self.sid)
        with self.assertRaises(FeedReadError):
            self.auto.manual(self.sid)
        self.assertTrue(self.auto.state()['sources'][0]['blocked'])
        self.assertEqual(self.fetcher.call_count, 2)

    def test_network_failures_backoff_without_losing_baseline_or_assuming_zero(self):
        first = self.auto.check(self.sid)
        self.advance()
        self.fetcher.side_effect = OSError('SECRET_ADDRESS')
        for delay in (300, 600, 1200, 2400, 3600):
            result = self.auto.check(self.sid)
            self.assertEqual(result['status'], 'failed')
            self.assertFalse(result['blocked'])
            self.assertEqual(datetime.fromisoformat(result['next_check_at']) - self.stamp, timedelta(seconds=delay))
            self.assertNotIn('SECRET_ADDRESS', json.dumps(result))
            self.assertEqual(self.auto.check(self.sid)['status'], 'cooldown')
            self.advance(delay)
        self.fetcher.side_effect = lambda url: self.raw
        result = self.auto.check(self.sid)
        self.assertEqual(result['status'], 'checked')
        self.assertEqual(result['failure_count'], 0)
        self.assertEqual(result['report']['capture_id'], first['report']['capture_id'])
        self.assertFalse(result['report']['baseline_created'])

    def test_existing_direct_manual_read_establishes_auto_cooldown(self):
        self.store.refresh(self.sid, self.fetcher)
        self.assertEqual(self.auto.check(self.sid)['status'], 'cooldown')
        self.assertEqual(self.fetcher.call_count, 1)

    def test_pause_during_network_prevents_content_commit(self):
        def paused(url):
            self.store.pause(self.sid, True)
            return self.raw
        self.fetcher.side_effect = paused
        result = self.auto.check(self.sid)
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(result['eligible'])
        self.assertEqual(self.counts()['items'], 0)
        self.assertFalse(SubscriptionUpdates(self.store).snapshot()['sources'][self.sid]['baseline_established'])


class FeedFailureClassificationTests(unittest.TestCase):
    def test_http_failures_have_safe_metadata_without_reading_response_body(self):
        for status in (401, 403, 429, 302, 503):
            response = Mock(status=status)
            connection = Mock()
            connection.getresponse.return_value = response
            with patch('backend.subscriptions.feeds.socket.getaddrinfo', return_value=[(None, None, None, None, ('8.8.8.8', 443))]), \
                    patch('backend.subscriptions.feeds._PinnedHTTPS', return_value=connection):
                with self.assertRaises(FeedReadError) as caught:
                    fetch_feed('https://example.com/private?token=SECRET')
            self.assertEqual(caught.exception.terminal, status in (401, 403, 429, 302))
            self.assertNotIn('SECRET', str(caught.exception))
            response.read1.assert_not_called()
            connection.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
