"""Synthetic saved feeds exercise import/update boundaries without networking."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend.subscriptions.store import SubscriptionStore, pack
from backend.subscriptions.updates import SubscriptionUpdates
from backend.subscriptions.research import PersonalResearch


EMPTY = b'<rss><channel><title>Local synthetic feed</title></channel></rss>'


def feed(*entries):
    return ('<rss><channel>' + ''.join('<item><guid>' + identity + '</guid><title>' + identity +
        '</title>' + ('<pubDate>' + published + '</pubDate>' if published else '') +
        '<description>' + body + '</description></item>' for identity, published, body in entries) +
        '</channel></rss>').encode()


OLD = ('old', '2026-10-13T09:00:00+08:00', 'Synthetic old body')
NEW = ('new', '2026-10-15T07:00:00+08:00', 'Synthetic new body')


class SubscriptionUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.stamp = '2026-10-14T13:00:00+08:00'
        self.store = SubscriptionStore(Path(self.temp.name) / 'feeds.sqlite', lambda: self.stamp)
        self.sid = self.store.add('Synthetic source', 'podcast', 'https://example.org/feed')['source_id']

    def tearDown(self):
        self.temp.cleanup()

    def snapshot(self):
        return SubscriptionUpdates(self.store).snapshot()

    def classify(self, identity):
        item_id = 'subscription-item-' + sha256((self.sid + '\0' + identity).encode()).hexdigest()[:24]
        return self.snapshot()['items'][item_id]

    def advance(self):
        self.stamp = '2026-10-15T10:00:00+08:00'

    def test_first_import_is_history_even_when_newly_published_today(self):
        self.stamp = '2026-10-15T10:00:00+08:00'
        report = self.store.ingest(self.sid, feed(OLD, NEW))
        self.assertTrue(report['baseline_created'])
        self.assertEqual(report['update_counts']['baseline_history'], 2)
        self.assertEqual(self.store.digest()['count'], 0)
        self.assertEqual(self.snapshot()['counts']['new_publication'], 0)
        self.assertEqual(self.store.digest()['library_item_count'], 2)

    def test_registration_failure_and_failed_parse_do_not_establish_baseline(self):
        self.store.failure(self.sid, 'synthetic_failure')
        with self.assertRaises(ValueError):
            self.store.ingest(self.sid, b'<html/>')
        self.assertFalse(self.snapshot()['sources'][self.sid]['baseline_established'])
        self.advance()
        report = self.store.ingest(self.sid, feed(NEW))
        self.assertTrue(report['baseline_created'])
        self.assertEqual(self.classify('new')['subscription_state'], 'baseline_history')

    def test_empty_valid_feed_is_first_baseline_and_followup_new_release_is_update(self):
        first = self.store.ingest(self.sid, EMPTY)
        self.advance()
        report = self.store.ingest(self.sid, feed(NEW))
        self.assertTrue(first['baseline_created']); self.assertFalse(report['baseline_created'])
        self.assertEqual(report['update_counts']['new_publication'], 1)
        self.assertTrue(self.classify('new')['is_subscription_update'])

    def test_subsequent_new_release_and_late_old_backfill_are_distinct(self):
        self.store.ingest(self.sid, feed(OLD))
        self.advance()
        late = ('late-old', '2026-10-14T12:00:00+08:00', 'Late old article')
        report = self.store.ingest(self.sid, feed(OLD, NEW, late))
        self.assertEqual(report['new_items'], 2)
        self.assertEqual(report['update_counts']['new_publication'], 1)
        self.assertEqual(report['update_counts']['historical_backfill'], 1)
        self.assertEqual(self.store.digest()['count'], 1)
        self.assertEqual(self.store.digest()['items'][0]['title'], 'new')

    def test_repeated_snapshot_has_no_new_events_and_does_not_reset_baseline(self):
        first = self.store.ingest(self.sid, feed(OLD))
        self.advance()
        repeated = self.store.ingest(self.sid, feed(OLD))
        self.assertEqual(sum(repeated['update_counts'].values()), 0)
        self.assertEqual(repeated['new_items'], 0)
        self.assertEqual(self.classify('old')['baseline_at'], self.stamp.replace('15T10', '14T13'))
        self.assertEqual(first['update_counts']['baseline_history'], 1)

    def test_old_item_revision_including_changed_publication_does_not_become_new_release(self):
        self.store.ingest(self.sid, feed(OLD))
        self.advance()
        revised = ('old', NEW[1], 'Revised synthetic body')
        report = self.store.ingest(self.sid, feed(revised))
        self.assertEqual(report['new_items'], 0)
        self.assertEqual(report['update_counts']['revised_existing_item'], 1)
        self.assertEqual(report['update_counts']['new_publication'], 0)
        item = self.classify('old')
        self.assertTrue(item['latest_version_is_revision'])
        self.assertEqual(item['first_published_at'], OLD[1])
        self.assertFalse(item['is_subscription_update'])
        self.assertEqual(PersonalResearch(self.store).preview()['items'], [])

    def test_new_release_revision_retains_original_update_date_without_new_count(self):
        self.store.ingest(self.sid, feed(OLD)); self.advance()
        self.store.ingest(self.sid, feed(NEW))
        initial = self.classify('new')
        self.stamp = '2026-10-16T10:00:00+08:00'
        report = self.store.ingest(self.sid, feed(('new', NEW[1], 'New body revision')))
        self.assertEqual(report['update_counts']['new_publication'], 0)
        self.assertEqual(self.classify('new')['update_observed_at'], initial['update_observed_at'])
        self.assertEqual(PersonalResearch(self.store).preview()['items'], [])
        self.assertEqual(self.store.digest()['count'], 0)

    def test_missing_or_future_publication_is_pending_and_updated_never_fills_publication(self):
        self.store.ingest(self.sid, EMPTY); self.advance()
        report = self.store.ingest(self.sid, feed(('missing', '', 'Unknown'),
            ('future', '2026-10-16T08:00:00+08:00', 'Future')))
        self.assertEqual(report['update_counts']['publication_time_unknown'], 1)
        self.assertEqual(report['update_counts']['publication_time_future'], 1)
        self.assertEqual(self.store.digest()['count'], 0)
        self.stamp = '2026-10-17T10:00:00+08:00'
        self.assertFalse(self.classify('future')['is_subscription_update'])
        atom = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>atom-only-update</id><title>Unknown publication</title><updated>2026-10-16T08:00:00+08:00</updated></entry></feed>'
        self.store.ingest(self.sid, atom)
        self.assertEqual(self.classify('atom-only-update')['subscription_state'], 'publication_time_unknown')

    def test_legacy_first_read_recovered_without_mutating_original_rows(self):
        self.store.ingest(self.sid, feed(OLD))
        with self.store.db() as db:
            row = db.execute('SELECT seq,payload FROM reads').fetchone()
            payload = json.loads(row['payload'])
            for key in ('update_policy_version', 'baseline_created', 'update_counts', 'update_intake', 'updated_existing_item_ids'):
                payload.pop(key)
            db.execute('UPDATE reads SET payload=? WHERE seq=?', (pack(payload), row['seq']))
            before = {table: [tuple(row) for row in db.execute('SELECT * FROM ' + table)]
                      for table in ('sources', 'items', 'versions', 'reads')}
        self.assertEqual(self.classify('old')['subscription_state'], 'baseline_history')
        self.assertTrue(self.snapshot()['sources'][self.sid]['baseline_membership_verified'])
        with self.store.db() as db:
            after = {table: [tuple(row) for row in db.execute('SELECT * FROM ' + table)] for table in before}
        self.assertEqual(before, after)
        self.advance(); report = self.store.ingest(self.sid, feed(OLD, NEW))
        self.assertEqual(report['update_counts']['new_publication'], 1)

    def test_legacy_without_original_evidence_is_not_invented_as_new(self):
        self.store.ingest(self.sid, feed(OLD))
        with self.store.db() as db:
            db.execute('UPDATE reads SET payload=?', (pack({'status': 'ok'}),))
        self.assertEqual(self.classify('old')['subscription_state'], 'unclassified_legacy')
        self.assertFalse(self.classify('old')['is_subscription_update'])

    def test_tampered_first_version_cannot_promote_old_item_even_when_latest_is_valid(self):
        self.store.ingest(self.sid, feed(OLD)); self.advance()
        self.store.ingest(self.sid, feed(('old', OLD[1], 'Revised')))
        with self.store.db() as db:
            row = db.execute('SELECT rowid,payload FROM versions ORDER BY rowid LIMIT 1').fetchone()
            payload = json.loads(row['payload']); payload['published_at'] = NEW[1]
            db.execute('UPDATE versions SET payload=? WHERE rowid=?', (pack(payload), row['rowid']))
        self.assertEqual(self.classify('old')['subscription_state'], 'unclassified_legacy')
        self.assertFalse(self.classify('old')['is_subscription_update'])

    def test_same_timestamp_reads_and_concurrent_first_ingests_use_sequence(self):
        # Both publications are older than the shared first-observation instant.
        barrier = threading.Barrier(2)
        stores = [SubscriptionStore(self.store.path, lambda: self.stamp) for _ in range(2)]
        def ingest(pair):
            store, identity = pair; barrier.wait()
            return store.ingest(self.sid, feed((identity, OLD[1], 'Concurrent old article')))
        with ThreadPoolExecutor(max_workers=2) as pool:
            reports = list(pool.map(ingest, zip(stores, ('one', 'two'))))
        self.assertEqual(sum(r['baseline_created'] for r in reports), 1)
        self.assertEqual(self.snapshot()['counts']['baseline_history'], 1)
        self.assertEqual(self.snapshot()['counts']['historical_backfill'], 1)
        self.assertEqual(self.snapshot()['counts']['new_publication'], 0)

    def test_duplicate_guid_keeps_first_original_publication_for_qualification(self):
        self.store.ingest(self.sid, EMPTY); self.advance()
        self.store.ingest(self.sid, feed(('same', '', 'First version without time'),
                                        ('same', NEW[1], 'Second version with time')))
        value = self.classify('same')
        self.assertEqual(value['subscription_state'], 'publication_time_unknown')
        self.assertFalse(value['is_subscription_update'])
        self.assertTrue(value['latest_version_is_revision'])

    def test_pause_during_parse_prevents_content_commit_and_raw_capture(self):
        from backend.subscriptions.feeds import parse_feed
        def parse_then_pause(raw, base):
            result = parse_feed(raw, base); self.store.pause(self.sid, True); return result
        with patch('backend.subscriptions.store.parse_feed', side_effect=parse_then_pause):
            with self.assertRaises(ValueError):
                self.store.ingest(self.sid, feed(OLD))
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM items').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM reads').fetchone()[0], 0)
        self.assertFalse((self.store.path.parent / 'raw').exists())

    def test_explicit_saved_ids_can_still_read_historical_material_and_snapshots_remain_immutable(self):
        self.store.ingest(self.sid, feed(OLD))
        research = PersonalResearch(self.store)
        self.assertEqual(research.preview()['items'], [])
        item_id = next(iter(self.snapshot()['items']))
        preview = research.preview(item_ids=[item_id], include_library=True); snapshot = research.read(preview['snapshot_id'])
        self.assertEqual(snapshot['window_basis'], 'explicit_saved_library_selection_not_subscription_updates')
        self.assertEqual(snapshot['items'][0]['body'], OLD[2])
        self.advance(); self.store.ingest(self.sid, feed(('old', OLD[1], 'Revised')))
        self.assertEqual(research.read(preview['snapshot_id']), snapshot)


if __name__ == '__main__':
    unittest.main()
