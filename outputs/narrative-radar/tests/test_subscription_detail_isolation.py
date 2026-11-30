"""One saved article must not depend on integrity of unrelated library rows.

All content/corruption lives in TemporaryDirectory. No bootstrap, formal store,
HTTP request, audio fetch or model call is used by this module.
"""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend.product.headlines import Headlines
from backend.subscriptions.research import fingerprint, verify_feed_originals
from backend.subscriptions.store import SubscriptionStore, pack
from backend.subscriptions.updates import SubscriptionUpdates


class FixedCatalogue:
    def summary(self, *, include_history=True):
        return {'records': [], 'candidates': [], 'revision': 7,
                'scope': {'dataset_id': 'isolated-fixture', 'as_of': '2026-10-18T12:00:00+08:00'}}


def feed(*entries):
    return ('<rss><channel>' + ''.join(
        '<item><guid>' + identity + '</guid><title>' + identity + '</title><description>' + body +
        '</description>' + ('<pubDate>' + publication + '</pubDate>' if publication else '') + '</item>'
        for identity, body, publication in entries) + '</channel></rss>').encode('utf8')


class SubscriptionDetailIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stamp = '2026-10-17T10:00:00+08:00'
        self.store = SubscriptionStore(Path(self.tmp.name) / 'subscriptions.sqlite', lambda: self.stamp)
        self.sid = self.store.add('Isolated source', 'podcast', 'https://example.org/feed?token=FIXTURE_SECRET')['source_id']
        self.body = '😀原文第一行\n作者称：若业务继续扩张，员工数量未必同比增加。'
        self.store.ingest(self.sid, feed(('chosen', self.body, '2026-10-17T07:00:00+08:00'),
                                        ('unrelated', '另一篇测试介绍', '2026-10-17T06:00:00+08:00')))
        self.headlines = Headlines(SimpleNamespace(catalog=FixedCatalogue()), self.store)
        with self.store.read_db() as db:
            self.rows = {json.loads(row['payload'])['title']: dict(row) for row in db.execute(
                'SELECT item_id,version_id,captured_at,payload FROM versions')}

    def tearDown(self):
        self.tmp.cleanup()

    def detail(self, row=None):
        row = row or self.rows['chosen']
        return self.headlines.detail('subscription', row['item_id'], row['version_id'])

    def test_unrelated_corrupt_body_or_json_cannot_block_selected_original(self):
        for changed in ('body', 'json'):
            with self.subTest(changed=changed):
                other = self.rows['unrelated']
                payload = json.loads(other['payload']); payload['body'] = 'Forged other item'
                with self.store.db() as db:
                    db.execute('UPDATE versions SET payload=? WHERE item_id=?',
                               ('{invalid-json' if changed == 'json' else pack(payload), other['item_id']))
                with patch.object(self.headlines, 'personal_items', side_effect=AssertionError('global traversal')):
                    result = self.detail()
                self.assertEqual(result['sources'][0]['body'], self.body)
                self.assertEqual(result['sources'][0]['body_hash'], sha256(self.body.encode()).hexdigest())
                self.assertFalse(result['personal_items_are_market_denominators'])
                with self.assertRaises(ValueError):
                    self.detail(other)

    def test_broken_unrelated_source_and_its_capture_are_not_read(self):
        sid = self.store.add('Other fixture', 'blog', 'https://other.example.org/rss')['source_id']
        report = self.store.ingest(sid, feed(('elsewhere', 'Other source', '')))
        (self.store.path.parent / 'raw' / (report['capture_id'] + '.xml')).write_bytes(b'changed')
        with self.store.db() as db:
            db.execute('UPDATE sources SET payload=? WHERE id=?', ('invalid-json', sid))
        self.assertEqual(self.detail()['sources'][0]['body'], self.body)

    def test_explicit_old_version_survives_later_broken_version(self):
        self.stamp = '2026-10-18T10:00:00+08:00'
        self.store.ingest(self.sid, feed(('chosen', 'Later body revision', '2026-10-17T07:00:00+08:00')))
        with self.store.db() as db:
            latest = db.execute('SELECT version_id FROM versions WHERE item_id=? ORDER BY rowid DESC LIMIT 1',
                                (self.rows['chosen']['item_id'],)).fetchone()[0]
            db.execute('UPDATE versions SET payload=? WHERE version_id=?', ('{broken-later-json', latest))
        result = self.detail()
        self.assertEqual(result['entry']['version_id'], self.rows['chosen']['version_id'])
        self.assertFalse(result['entry']['latest_version_is_revision'])
        self.assertEqual(len(result['history']), 1)
        self.assertEqual(result['sources'][0]['captured_at'], '2026-10-17T10:00:00+08:00')
        with self.assertRaises(ValueError):
            self.headlines.detail('subscription', self.rows['chosen']['item_id'], latest)

    def test_chosen_payload_tamper_still_fails_even_with_forged_version_and_body_hash(self):
        chosen = self.rows['chosen']; payload = json.loads(chosen['payload'])
        payload['body'] = self.body.replace('员工数量', '利润总额')
        payload['body_hash'] = sha256(payload['body'].encode()).hexdigest()
        forged = fingerprint(payload)
        with self.store.db() as db:
            db.execute('UPDATE versions SET payload=?,version_id=? WHERE item_id=?',
                       (pack(payload), forged, chosen['item_id']))
        with self.assertRaises(ValueError):
            self.headlines.detail('subscription', chosen['item_id'], forged)

    def test_shared_capture_tamper_or_missing_original_is_selected_failure_not_empty_body(self):
        raw = next((self.store.path.parent / 'raw').glob('*.xml')); saved = raw.read_bytes()
        raw.write_bytes(saved.replace('另一篇测试介绍'.encode(), '被改动的介绍'.encode()))
        with self.assertRaises(ValueError): self.detail()
        raw.unlink()
        with self.assertRaises(ValueError): self.detail()

    def test_selected_source_binding_and_capture_time_cannot_be_rebound(self):
        chosen = self.rows['chosen']; payload = json.loads(chosen['payload'])
        item = {**payload, 'item_id': chosen['item_id'], 'version_id': chosen['version_id'],
                'captured_at': chosen['captured_at'], 'source_id': self.sid}
        changed = {**item, 'captured_at': '2026-10-17T11:00:00+08:00'}
        with self.assertRaises(ValueError): verify_feed_originals(self.store, {'items': [changed]})
        other = self.store.add('Other source', 'blog', 'https://other.example.org/rss')['source_id']
        with self.store.db() as db:
            db.execute('UPDATE items SET source_id=? WHERE id=?', (other, chosen['item_id']))
        with self.assertRaises(ValueError): verify_feed_originals(self.store, {'items': [item]})
        with self.assertRaises(ValueError): self.detail()

    def test_selected_source_payload_identity_cannot_override_saved_binding(self):
        with self.store.db() as db:
            source = self.store.source(db, self.sid); source['source_id'] = 'subscription-' + 'f' * 16
            db.execute('UPDATE sources SET payload=? WHERE id=?', (pack(source), self.sid))
        with self.assertRaises(ValueError): self.detail()

    def test_detail_uses_one_query_only_snapshot_and_keeps_exact_unicode_and_clocks(self):
        read_db = self.store.read_db; transactions = []
        @contextmanager
        def capture_snapshot():
            with read_db() as db:
                transactions.append(db)
                self.assertEqual(db.execute('PRAGMA query_only').fetchone()[0], 1)
                yield db
        before = self.store.path.read_bytes()
        with patch.object(self.store, 'read_db', side_effect=capture_snapshot), \
             patch.object(self.store, 'db', side_effect=AssertionError('writer transaction')):
            result = self.detail()
        self.assertEqual(len(transactions), 1)
        doc = result['sources'][0]
        self.assertEqual(doc['body'], self.body)
        self.assertEqual(doc['body'][1:7], self.body[1:7])
        self.assertEqual(doc['published_at'], '2026-10-17T07:00:00+08:00')
        self.assertEqual(doc['captured_at'], '2026-10-17T10:00:00+08:00')
        self.assertEqual(doc['available_at'], doc['captured_at'])
        self.assertFalse(doc['body_complete']); self.assertFalse(doc['audio_fetched'])
        self.assertNotIn('FIXTURE_SECRET', json.dumps(result))
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_scoped_classifications_match_full_for_history_new_backfill_unknown_future_and_revision(self):
        self.stamp = '2026-10-18T10:00:00+08:00'
        self.store.ingest(self.sid, feed(('new', 'New release', '2026-10-18T07:00:00+08:00'),
                                        ('backfill', 'Backfill', '2026-10-16T07:00:00+08:00'),
                                        ('unknown', 'Unknown publication', ''),
                                        ('future', 'Future publication', '2026-10-19T07:00:00+08:00'),
                                        ('chosen', 'Revised baseline', '2026-10-18T07:00:00+08:00')))
        updates = SubscriptionUpdates(self.store); full = updates.snapshot()
        for iid, expected in full['items'].items():
            with self.subTest(item_id=iid):
                scoped = updates.snapshot(item_id=iid)
                self.assertEqual(scoped['items'], {iid: expected})
                self.assertEqual(sum(scoped['counts'][key] for key in scoped['counts']
                                     if key != 'revised_existing_item'), 1)
        self.assertEqual(full['counts']['baseline_history'], 2)
        self.assertEqual(full['counts']['new_publication'], 1)
        self.assertEqual(full['counts']['historical_backfill'], 1)
        self.assertEqual(full['counts']['publication_time_unknown'], 1)
        self.assertEqual(full['counts']['publication_time_future'], 1)
        old = self.detail()
        self.assertFalse(old['entry']['is_subscription_update'])
        self.assertEqual(old['entry']['published_at'], '2026-10-17T07:00:00+08:00')

    def test_future_selected_capture_or_unobserved_item_remains_unavailable(self):
        self.stamp = '2026-10-17T09:00:00+08:00'
        with self.assertRaises(ValueError): self.detail()

    def test_selected_capture_without_explicit_timezone_is_unavailable(self):
        with self.store.db() as db:
            db.execute('UPDATE versions SET captured_at=? WHERE item_id=?',
                       ('2026-10-17T10:00:00', self.rows['chosen']['item_id']))
        with self.assertRaises(ValueError): self.detail()

    def test_paused_archive_and_legacy_subset_still_read_without_schema_rewrite(self):
        chosen = self.rows['chosen']; payload = json.loads(chosen['payload'])
        for name in ('image_enclosure_present', 'podcast_media_present', 'enclosure_types'):
            payload.pop(name)
        legacy = fingerprint(payload)
        with self.store.db() as db:
            db.execute('UPDATE versions SET version_id=?,payload=? WHERE item_id=?',
                       (legacy, pack(payload), chosen['item_id']))
        self.store.pause(self.sid, True)
        before = self.store.path.read_bytes()
        result = self.headlines.detail('subscription', chosen['item_id'], legacy)
        self.assertEqual(result['sources'][0]['body'], self.body)
        self.assertFalse(result['entry']['is_subscription_update'])
        self.assertEqual(self.store.path.read_bytes(), before)


if __name__ == '__main__': unittest.main()
