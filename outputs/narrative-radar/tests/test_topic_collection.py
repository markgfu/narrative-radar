from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from backend.product.collection_registry import CollectionRegistry
from backend.product.topic_collection import read_batches


class TopicBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = self.root / '.private-social/topic-collection-20261014-v01'
        self.base.mkdir(parents=True)
        self.watch = 'topic-' + 'a' * 24
        plan = {'watch': {'id': self.watch, 'revision': 1}, 'collection_list': CollectionRegistry(self.root).snapshot()}
        self.raw = b'host captured original response'
        (self.base / 'primary-raw').mkdir()
        (self.base / 'primary-raw/000.raw').write_bytes(self.raw)
        self.row = {'doc_id': 'primary:sample', 'body': 'AI可能替代部分岗位。', 'raw_sha256': sha256(self.raw).hexdigest(), 'available_at': '2026-10-14T19:00:00+08:00'}
        self.row['body_hash'] = sha256(self.row['body'].encode()).hexdigest()
        self.write('plan.json', plan)
        self.write('documents.json', [self.row])
        self.manifest = {'id': 'topic-intake-test', 'watch_id': self.watch, 'finalized_at': self.row['available_at'], 'source_statuses': [], 'verified_files': [{'file': name, 'sha256': sha256((self.base / name).read_bytes()).hexdigest()} for name in ('plan.json', 'documents.json', 'primary-raw/000.raw')]}
        self.write('manifest.json', self.manifest)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, value):
        (self.base / name).write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')

    def test_known_watch_reads_verified_saved_text_only(self):
        rows, scopes, gaps = read_batches(self.root, self.watch)
        self.assertEqual(rows, [self.row])
        self.assertEqual(len(scopes), 1)
        self.assertEqual(gaps, [])
        self.assertEqual(read_batches(self.root, 'topic-' + 'b' * 24), ([], [], []))

    def test_changed_raw_or_normalized_text_is_not_zero_discussion(self):
        (self.base / 'primary-raw/000.raw').write_bytes(b'changed')
        rows, scopes, gaps = read_batches(self.root, self.watch)
        self.assertEqual(rows, [])
        self.assertEqual(scopes, [])
        self.assertTrue(gaps)

    def test_missing_required_receipt_and_escape_are_rejected(self):
        for receipts in ([self.manifest['verified_files'][2]], [{'file': '../config/x.session.local.json', 'sha256': '0' * 64}]):
            self.write('manifest.json', {**self.manifest, 'verified_files': receipts})
            rows, _, gaps = read_batches(self.root, self.watch)
            self.assertEqual(rows, [])
            self.assertTrue(gaps)


if __name__ == '__main__':
    unittest.main()
