"""Read-only subscription browsing cannot reserve SQLite's writer slot."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend.subscriptions.autocheck import SubscriptionAutoCheck
from backend.subscriptions.research import snapshot_items, verify_feed_originals
from backend.subscriptions.store import SubscriptionStore

STAMP = '2026-10-16T12:00:00+08:00'
RAW = b'<rss><channel><item><guid>one</guid><title>Fixture</title><description>Exact saved passage.</description><pubDate>Thu, 15 Oct 2026 08:00:00 +0800</pubDate></item></channel></rss>'


class ReadTransactionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SubscriptionStore(Path(self.tmp.name) / 'subscriptions.sqlite', lambda: STAMP)
        self.source = self.store.add('Readonly fixture', 'blog', 'https://example.org/rss')
        self.store.ingest(self.source['source_id'], RAW)
        self.auto = SubscriptionAutoCheck(self.store)
        self.snapshot = snapshot_items(self.store, as_of=STAMP, include_library=True)

    def tearDown(self): self.tmp.cleanup()

    def test_read_connection_is_query_only_and_cannot_mutate(self):
        with self.store.read_db() as db:
            self.assertEqual(db.execute('PRAGMA query_only').fetchone()[0], 1)
            self.assertTrue(db.in_transaction)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('DELETE FROM versions')
        self.assertEqual(len(snapshot_items(self.store, as_of=STAMP, include_library=True)['items']), 1)

    def test_listing_digest_snapshot_proof_and_status_never_open_write_transaction(self):
        before = sha256(self.store.path.read_bytes()).hexdigest()
        with patch.object(self.store, 'db', side_effect=AssertionError('read path acquired writer transaction')):
            self.assertEqual(len(self.store.list()), 1)
            self.store.digest(as_of=STAMP)
            self.assertEqual(len(snapshot_items(self.store, as_of=STAMP, include_library=True)['items']), 1)
            self.assertTrue(verify_feed_originals(self.store, self.snapshot)[0]['raw_feed_fields_recovered'])
            self.assertEqual(len(self.auto.state()['sources']), 1)
        self.assertEqual(sha256(self.store.path.read_bytes()).hexdigest(), before)

    def test_reserved_writer_reproduces_old_lock_but_all_new_read_paths_can_coexist(self):
        entered, release = threading.Event(), threading.Event()
        def hold_reserved_writer():
            with self.store.db() as db:
                db.execute('SELECT COUNT(*) FROM sources').fetchone()
                entered.set()
                release.wait(5)
        holder = threading.Thread(target=hold_reserved_writer, daemon=True); holder.start()
        self.assertTrue(entered.wait(2))
        try:
            # This was the old read entry point (BEGIN IMMEDIATE). The error is
            # SQLite's concrete cause, not a feed/content/hash failure.
            old = sqlite3.connect(self.store.path, timeout=.01)
            try:
                with self.assertRaisesRegex(sqlite3.OperationalError, 'database is locked'):
                    old.execute('BEGIN IMMEDIATE')
            finally: old.close()
            readers = [self.store.list, lambda: self.store.digest(as_of=STAMP),
                       lambda: snapshot_items(self.store, as_of=STAMP, include_library=True),
                       lambda: verify_feed_originals(self.store, self.snapshot), self.auto.state]
            with ThreadPoolExecutor(max_workers=5) as pool:
                results = list(pool.map(lambda fn: fn(), readers))
            self.assertEqual(len(results[0]), 1)
            self.assertEqual(len(results[2]['items']), 1)
            self.assertTrue(results[3][0]['raw_feed_fields_recovered'])
        finally:
            release.set(); holder.join(3)
        self.assertFalse(holder.is_alive())

    def test_real_writes_still_use_guarded_write_transaction(self):
        with patch.object(self.store, 'read_db', side_effect=AssertionError('write used read transaction')):
            self.store.pause(self.source['source_id'], True)
            self.store.pause(self.source['source_id'], False)
            self.store.failure(self.source['source_id'], 'fixture_failure')
        self.assertTrue(self.store.list()[0]['active'])


if __name__ == '__main__': unittest.main()
