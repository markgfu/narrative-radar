"""No upstream service, WeChat account or project subscription is used here."""
import base64
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend.subscriptions.browse import SubscriptionBrowser
from backend.subscriptions.store import SubscriptionStore
from backend.subscriptions.werss import API, ORIGIN, WeRSS, MAX_JSON, MAX_IMAGE


FAKE = base64.b64encode(b'12345').decode()
PNG = b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', 100, 100) + b'\x08\x00\x00\x00\x00' + b'1234'
RSS = '''<rss version="2.0"><channel><title>合成公众号</title><item><guid>test-1</guid><title>合成测试文</title>
<link>https://mp.weixin.qq.com/s/synthetic</link><pubDate>Thu, 15 Oct 2026 10:00:00 +0800</pubDate>
<description>仅用于测试，未读取真实公众号文章。</description></item></channel></rss>'''.encode()


class FakeService:
    def __init__(self):
        self.calls = []
        self.wx = True
        self.qr = True
        self.items = [{'fakeid': FAKE, 'nickname': '合成公众号', 'signature': '合成简介', 'round_head_img': 'https://example.invalid/avatar'}]
        self.total = 1
        self.overrides = {}
        self.accounts = {}
        self.after_add = None

    @staticmethod
    def success(data):
        return 200, {'Content-Type': 'application/json'}, json.dumps({'code': 0, 'data': data}, ensure_ascii=False).encode()

    def __call__(self, method, path, headers, body, maximum):
        self.calls.append({'method': method, 'path': path, 'headers': dict(headers), 'body': body, 'maximum': maximum})
        action = self.overrides.get((method, path))
        if action is not None:
            if isinstance(action, Exception):
                raise action
            return action
        if path == API + '/auth/login':
            return self.success({'access_token': 'private-server-token', 'expires_in': 3600})
        if path == API + '/auth/verify':
            return self.success({'is_valid': True, 'username': 'do-not-return-private-user'})
        if path == API + '/auth/qr/status':
            return self.success({'login_status': self.wx, 'qr_code': self.qr})
        if path == API + '/auth/qr/code':
            return self.success({'is_exists': self.qr, 'code': 'https://evil.invalid/secret'})
        if path == '/static/wx_qrcode.png':
            return 200, {'Content-Type': 'image/png'}, PNG
        if path.startswith(API + '/mps/search/'):
            return self.success({'list': self.items, 'total': self.total})
        if method == 'POST' and path == API + '/mps':
            payload = json.loads(body)
            feed_id = 'MP_WXS_' + base64.b64decode(payload['mp_id']).decode()
            added = {'id': feed_id, 'faker_id': payload['mp_id']}
            self.accounts[feed_id] = added
            if self.after_add:
                if callable(self.after_add):
                    self.after_add()
                else:
                    raise self.after_add
            return self.success(added)
        if path.startswith(API + '/mps/'):
            feed_id = path.rsplit('/', 1)[-1]
            return self.success(self.accounts.get(feed_id))
        if path.startswith('/feed/'):
            return 200, {'Content-Type': 'application/rss+xml'}, RSS
        raise AssertionError('unexpected route')


class WeRSSTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = self.root / 'config' / 'werss.local.json'
        self.config.parent.mkdir()
        self.service = FakeService()
        self.store = SubscriptionStore(self.root / 'private' / 'subscriptions.sqlite')
        self.write_config()
        self.connector = WeRSS(self.root, self.store, transport=self.service)

    def tearDown(self):
        self.temp.cleanup()

    def write_config(self, **changes):
        data = {'enabled': True, 'origin': ORIGIN, 'username': 'private-user', 'password': 'private-password', 'bearer_token': ''}
        data.update(changes)
        self.config.write_text(json.dumps(data), encoding='utf8')

    def source_count(self):
        return len(self.store.list())

    def counts(self):
        with self.store.db() as db:
            return {table: db.execute('SELECT count(*) FROM ' + table).fetchone()[0] for table in ['sources', 'source_events', 'items', 'versions', 'reads']}

    def pick(self):
        result = self.connector.search('合成')
        return result['search_id'], result['candidates'][0]['candidate_id']

    def add(self):
        sid, cid = self.pick()
        return self.connector.subscribe(sid, cid, ['AI'], True, False)

    def add_calls(self):
        return [x for x in self.service.calls if x['method'] == 'POST' and x['path'] == API + '/mps']

    def test_state_is_read_only_and_never_authenticates(self):
        before = self.counts()
        for _ in range(2):
            self.assertEqual(self.connector.state()['status'], 'ready')
        self.assertEqual(self.service.calls, [])
        self.assertEqual(self.counts(), before)
        with self.store.db() as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='werss_actions'").fetchone())
        public = json.dumps(self.connector.state())
        for secret in ['private-user', 'private-password', ORIGIN]:
            self.assertNotIn(secret, public)

    def test_missing_disabled_and_invalid_config_no_request(self):
        self.config.unlink()
        self.assertEqual(self.connector.state()['status'], 'not_configured')
        self.write_config(enabled=False)
        self.assertEqual(self.connector.state()['status'], 'disabled')
        with self.assertRaises(ValueError):
            self.connector.check()
        for change in [{'origin': 'http://localhost:8001'}, {'origin': 'http://127.0.0.1:8001/path'}, {'extra': 1}, {'bearer_token': 't'}, {'enabled': 'yes'}, {'password': 'secret\r\nX: a'}]:
            self.write_config(**change)
            self.assertEqual(self.connector.state()['status'], 'config_invalid')
        self.assertEqual(self.service.calls, [])

    def test_check_auth_and_qr_status_distinct_without_start(self):
        self.service.wx = False
        result = self.connector.check()
        self.assertTrue(result['connected'])
        self.assertFalse(result['wx_authorized'])
        self.assertEqual([x['path'] for x in self.service.calls], [API + '/auth/login', API + '/auth/verify', API + '/auth/qr/status'])
        public = json.dumps(result)
        self.assertNotIn('private', public)
        self.assertEqual(self.source_count(), 0)

    def test_bearer_auth_never_tries_default_password(self):
        self.write_config(username='', password='', bearer_token='configured-token')
        self.connector.check()
        self.assertFalse(any(x['path'].endswith('/login') for x in self.service.calls))
        self.assertEqual(self.service.calls[0]['headers']['Authorization'], 'Bearer configured-token')

    def test_auth_http201_error_envelope_and_secret_suppression(self):
        for value in [(201, {}, b'{"detail":{"code":50001,"message":"PRIVATE URL password"}}'), (302, {'Location': 'https://evil.invalid'}, b''), (200, {}, b'not json')]:
            self.service.overrides[('POST', API + '/auth/login')] = value
            with self.assertRaises(ValueError) as error:
                self.connector.check()
            self.assertNotIn('PRIVATE', str(error.exception))
        self.assertTrue(all(x['path'] == API + '/auth/login' for x in self.service.calls))

    def test_search_requires_platform_auth_and_empty_not_absence(self):
        self.service.wx = False
        with self.assertRaisesRegex(ValueError, '尚未授权'):
            self.connector.search('测试')
        self.assertFalse(any('/search/' in x['path'] for x in self.service.calls))
        self.service.wx = True
        self.service.items = []
        result = self.connector.search('测试')
        self.assertEqual(result['candidates'], [])
        self.assertIn('不等于', result['message'])

    def test_search_bounded_and_opaque_no_avatar_or_url(self):
        self.service.items[0]['signature'] = '<script>secret</script>文本 https://example.invalid/?token=PRIVATE'
        before = self.counts()
        result = self.connector.search('半导体 & AI', offset=5)
        self.assertEqual(result['limit'], 5)
        self.assertTrue(self.service.calls[-1]['path'].endswith('?limit=5&offset=5'))
        self.assertIn('%26', self.service.calls[-1]['path'])
        self.assertNotIn(FAKE, json.dumps(result))
        self.assertNotIn('PRIVATE', json.dumps(result))
        self.assertNotIn('round_head_img', json.dumps(result))
        self.assertEqual(self.counts(), before)
        for query in ['', '..', '../x', 'x\ny', 'a' * 81]:
            with self.assertRaises(ValueError):
                self.connector.search(query)
        for offset in [True, -1, 1, 105]:
            with self.assertRaises(ValueError):
                self.connector.search('test', offset)

    def test_untrusted_search_ids_and_expiry_never_add(self):
        sid, cid = self.pick()
        for ids in [(sid, FAKE), ('https://evil.invalid', cid)]:
            with self.assertRaises(ValueError):
                self.connector.subscribe(*ids)
        self.connector._searches[sid]['expires'] = 0
        with self.assertRaises(ValueError):
            self.connector.subscribe(sid, cid)
        self.assertEqual(self.add_calls(), [])

    def test_config_change_invalidates_search_without_request(self):
        sid, cid = self.pick()
        before = len(self.service.calls)
        self.write_config(password='changed-private-password')
        with self.assertRaises(ValueError):
            self.connector.subscribe(sid, cid)
        self.assertEqual(len(self.service.calls), before)

    def test_subscribe_explicit_only_registers_and_preserves_duplicate_settings(self):
        before = self.source_count()
        first = self.add()
        self.assertEqual(first['status'], 'registered')
        self.assertFalse(first['contents_imported'])
        source = first['source']
        self.assertEqual(source['acquisition_mode'], 'werss_service')
        self.assertNotIn('feed_url', source)
        self.assertNotIn('fakeid', json.dumps(source))
        self.assertNotIn('MP_WXS', json.dumps(source))
        self.store.pause(source['source_id'], True)
        sid, cid = self.pick()
        reused = self.connector.subscribe(sid, cid, ['不同'], False, True)
        self.assertEqual(reused['status'], 'reused')
        self.assertEqual(reused['source']['tags'], ['AI'])
        self.assertFalse(reused['source']['active'])
        self.assertFalse(reused['source']['use_narrative'])
        self.assertEqual(self.source_count(), before + 1)
        self.assertEqual(len(self.add_calls()), 1)
        payload = json.loads(self.add_calls()[0]['body'])
        self.assertIsNone(payload['avatar'])
        self.assertFalse(any(x['path'].startswith('/feed/') or '/update/' in x['path'] for x in self.service.calls))
        self.assertEqual(self.counts()['reads'], 0)

    def test_invalid_options_fail_before_any_side_effect(self):
        sid, cid = self.pick()
        before = len(self.service.calls)
        for options in [({'a': 1}, True, True), (['<b>x</b>'], True, True), ([], 1, True)]:
            with self.assertRaises(ValueError):
                self.connector.subscribe(sid, cid, *options)
        self.assertEqual(len(self.service.calls), before)
        self.assertEqual(self.source_count(), 0)

    def test_ambiguous_add_persists_and_recovers_without_repeat_post(self):
        sid, cid = self.pick()
        self.service.after_add = TimeoutError('private connection credential')
        first = self.connector.subscribe(sid, cid)
        self.assertEqual(first['status'], 'uncertain')
        self.assertEqual(self.source_count(), 0)
        # New process-equivalent connector has a new opaque search cache; the
        # durable reservation survives, and exact detail proves old add success.
        other = WeRSS(self.root, self.store, transport=self.service)
        search = other.search('test')
        second = other.subscribe(search['search_id'], search['candidates'][0]['candidate_id'])
        self.assertEqual(second['status'], 'registered')
        self.assertEqual(len(self.add_calls()), 1)
        self.assertEqual(self.source_count(), 1)

    def test_uncertain_add_without_identity_proof_is_not_reposted(self):
        sid, cid = self.pick()
        self.service.overrides[('POST', API + '/mps')] = TimeoutError()
        self.assertEqual(self.connector.subscribe(sid, cid)['status'], 'uncertain')
        self.assertEqual(self.connector.subscribe(sid, cid)['status'], 'uncertain')
        self.assertEqual(len(self.add_calls()), 1)
        self.assertEqual(self.source_count(), 0)

    def test_add_wrong_identity_is_uncertain_and_not_registered(self):
        sid, cid = self.pick()
        self.service.overrides[('POST', API + '/mps')] = self.service.success({'id': 'MP_WXS_OTHER', 'faker_id': FAKE})
        self.assertEqual(self.connector.subscribe(sid, cid)['status'], 'uncertain')
        self.assertEqual(self.source_count(), 0)

    def test_local_save_failure_can_recover_without_repeat_add(self):
        sid, cid = self.pick()
        with patch.object(self.connector, '_register', side_effect=sqlite3.OperationalError('private detail')):
            result = self.connector.subscribe(sid, cid)
        self.assertEqual(result['status'], 'partial')
        recovered = self.connector.subscribe(sid, cid)
        self.assertEqual(recovered['status'], 'registered')
        self.assertEqual(len(self.add_calls()), 1)

    def test_qr_explicit_fixed_target_cached_image_and_expiry(self):
        with self.assertRaises(ValueError):
            self.connector.qr_image()
        self.assertEqual(self.service.calls, [])
        self.service.wx = False
        qr = self.connector.qr_start()
        self.assertTrue(qr['qr_available'])
        count = len(self.service.calls)
        self.assertEqual(self.connector.qr_image(), PNG)
        self.assertEqual(len(self.service.calls), count)
        self.assertFalse(any('evil' in x['path'] for x in self.service.calls))
        self.connector._qr_until = 0
        with self.assertRaises(ValueError):
            self.connector.qr_image()
        self.service.wx = True
        status = self.connector.qr_status()
        self.assertEqual(status['status'], 'authorized')
        self.assertFalse(status['qr_available'])

    def test_qr_not_ready_and_invalid_image_do_not_proxy_remote_url(self):
        self.service.qr = False
        self.assertFalse(self.connector.qr_start()['qr_available'])
        self.assertFalse(any(x['path'] == '/static/wx_qrcode.png' for x in self.service.calls))
        self.service.qr = True
        self.service.overrides[('GET', '/static/wx_qrcode.png')] = (200, {}, b'<svg>do not render</svg>')
        self.assertFalse(self.connector.qr_start()['qr_available'])

    def test_manual_read_exact_feed_raw_and_proof_with_empty_base(self):
        source_id = self.add()['source']['source_id']
        start = len(self.service.calls)
        result = self.connector.read(source_id)
        calls = self.service.calls[start:]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['path'], '/feed/MP_WXS_12345.rss?limit=30')
        self.assertNotIn('Authorization', calls[0]['headers'])
        self.assertEqual(result['report']['new_items'], 1)
        self.assertEqual(result['report']['feed_sha256'], sha256(RSS).hexdigest())
        raw = list((self.store.path.parent / 'raw').glob('*.xml'))
        self.assertEqual(raw[0].read_bytes(), RSS)
        reader = SubscriptionBrowser(self.store).source(source_id)
        self.assertEqual(reader['total_items'], 1)
        self.assertEqual(reader['items'][0]['published_at'], '2026-10-15T10:00:00+08:00')
        self.assertEqual(self.counts()['versions'], 1)
        self.connector.read(source_id)
        self.assertEqual(self.counts()['versions'], 1)
        self.assertEqual(self.counts()['reads'], 2)

    def test_paused_unknown_and_nonwerss_reads_never_fetch(self):
        source_id = self.add()['source']['source_id']
        self.store.pause(source_id, True)
        blog = self.store.add('existing', 'blog', 'https://example.org/feed')
        start = len(self.service.calls)
        for sid in [source_id, blog['source_id'], 'unknown']:
            with self.assertRaises(ValueError):
                self.connector.read(sid)
        self.assertEqual(len(self.service.calls), start)

    def test_read_failure_records_unknown_coverage_not_zero(self):
        source_id = self.add()['source']['source_id']
        self.service.overrides[('GET', '/feed/MP_WXS_12345.rss?limit=30')] = (200, {}, b'<html>Login</html>')
        with self.assertRaisesRegex(ValueError, '覆盖状态未知'):
            self.connector.read(source_id)
        last = self.store.list()[0]['last_read']
        self.assertEqual(last['coverage'], 'unknown_not_zero_discussion')
        self.assertEqual(self.counts()['items'], 0)
        self.assertFalse((self.store.path.parent / 'raw').exists())

    def test_empty_valid_feed_is_real_zero_visible_items_not_error(self):
        source_id = self.add()['source']['source_id']
        self.service.overrides[('GET', '/feed/MP_WXS_12345.rss?limit=30')] = (200, {}, b'<rss version="2.0"><channel><title>Test</title></channel></rss>')
        result = self.connector.read(source_id)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['report']['parsed_rows'], 0)

    def test_two_connectors_concurrent_confirm_one_upstream_add(self):
        other = WeRSS(self.root, self.store, transport=self.service)
        sid, cid = self.pick()
        plan = other.search('test')
        barrier = threading.Barrier(2)
        results = []
        def run(connector, ids):
            barrier.wait()
            results.append(connector.subscribe(*ids)['status'])
        a = threading.Thread(target=run, args=(self.connector, (sid, cid)))
        b = threading.Thread(target=run, args=(other, (plan['search_id'], plan['candidates'][0]['candidate_id'])))
        a.start(); b.start(); a.join(10); b.join(10)
        self.assertFalse(a.is_alive() or b.is_alive())
        self.assertEqual(len(results), 2)
        self.assertEqual(len(self.add_calls()), 1)
        self.assertEqual(self.source_count(), 1)

    def _recovery_race(self, original_fails):
        other = WeRSS(self.root, self.store, transport=self.service)
        sid, cid = self.pick()
        later = other.search('test')
        upstream_added = threading.Event()
        finish_original = threading.Event()
        errors, results = [], []
        def hold_original():
            upstream_added.set()
            if not finish_original.wait(5):
                raise AssertionError('test coordination timed out')
            if original_fails:
                raise TimeoutError('response lost after upstream commit')
        self.service.after_add = hold_original
        def run():
            try:
                results.append(self.connector.subscribe(sid, cid))
            except BaseException as error:
                errors.append(error)
        original = threading.Thread(target=run)
        original.start()
        self.assertTrue(upstream_added.wait(5))
        recovered = other.subscribe(later['search_id'], later['candidates'][0]['candidate_id'])
        self.assertEqual(recovered['status'], 'registered')
        source_id = recovered['source']['source_id']
        finish_original.set()
        original.join(5)
        self.assertFalse(original.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(results[0]['status'], 'reused')
        with self.store.db() as db:
            receipt = json.loads(db.execute('SELECT payload FROM werss_actions').fetchone()[0])
        self.assertEqual(receipt['status'], 'registered')
        self.assertEqual(receipt['source_id'], source_id)
        self.assertEqual(len(self.add_calls()), 1)
        self.assertEqual(self.source_count(), 1)
        self.assertEqual(other.read(source_id)['status'], 'ok')

    def test_late_failed_original_post_cannot_regress_registered_recovery(self):
        self._recovery_race(original_fails=True)

    def test_late_successful_original_post_cannot_regress_registered_recovery(self):
        self._recovery_race(original_fails=False)

    def test_transport_route_whitelist_bounded_content_and_no_redirect(self):
        for method, path in [('GET', 'http://evil.invalid/'), ('GET', '/etc/passwd'), ('POST', API + '/auth/qr/code'), ('GET', '/feed/../../x.rss?limit=30')]:
            with self.assertRaises(ValueError):
                self.connector._request(method, path)
        self.assertEqual(self.service.calls, [])
        self.service.overrides[('GET', API + '/auth/verify')] = (200, {}, b'x' * (MAX_JSON + 1))
        with self.assertRaises(ValueError):
            self.connector.check()

    def test_http_transport_exact_numeric_host_and_announced_limit(self):
        with patch('backend.subscriptions.werss.http.client.HTTPConnection') as connection:
            conn = connection.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.getheader.return_value = str(MAX_IMAGE + 1)
            with self.assertRaises(ValueError):
                WeRSS._http('GET', '/static/wx_qrcode.png', {}, None, MAX_IMAGE)
            self.assertEqual(connection.call_args.args, ('127.0.0.1', 8001))
            response.read1.assert_not_called()
            conn.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
