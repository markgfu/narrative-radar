"""HTTP correction and contextual supplement flow, all writes in temporary copies.

The saved AMAT passage and existing registered dossier are real local sources.
Model answers here are deliberately labelled fixtures; this is engineering
validation, not a new provider call or an independent semantic gold set.
"""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from backend.product.bindings import read_binding
from backend.product.narrative_study import CASE_SELECTION, CASE_START, CASE_END
from radar_server import create_radar

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / '.private-social/product-v1/catalog.sqlite'
SAVED = ROOT / '.private-social/daily-development-20261014-v01'


@unittest.skipUnless(CATALOG.is_file() and (SAVED / 'documents.jsonl').is_file(), 'Needs existing saved real development sources')
class NoteReviewGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.private = Path(self.tmp.name)
        self.before = sha256(CATALOG.read_bytes()).hexdigest()
        target = self.private / 'catalog.sqlite'
        with closing(sqlite3.connect(CATALOG.as_uri() + '?mode=ro', uri=True)) as old, closing(sqlite3.connect(target)) as new:
            old.backup(new)
        self.paths = read_binding(ROOT, target, (target, SAVED / 'documents.jsonl', SAVED / 'scope.json', SAVED / 'knowledge.sqlite'))
        self.server = create_radar(ROOT, paths=self.paths, subscription_path=self.private / 'feeds.sqlite')
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f'http://127.0.0.1:{self.server.server_port}'
        source = self.server.product_view.document(CASE_SELECTION['id'])
        self.text = source['body'][CASE_START:CASE_END]
        self.note = self.post('/api/notes/create', {'kind': 'saved_excerpt', 'text': self.text,
            'comment': '隔离网关验证，非新生产记录', 'selection': CASE_SELECTION,
            'source_start': CASE_START, 'source_end': CASE_END, 'playback_seconds': None})['note']
        self.candidate = {'title': '隔离夹具：AI研发与人员增长', 'proposition': '隔离模型夹具，等待人工修订',
            'cause': 'AI辅助研发', 'effect': '员工增长变化', 'condition': '', 'horizon': '',
            'stance': 'unclear', 'attribution': '未注明',
            'term_groups': [['AI', '人工智能'], ['研发', '员工']], 'quote': self.text, 'start': 0, 'end': len(self.text)}
        self.extraction = self.server.narrative_notes.add_extraction(self.note['id'], {
            'note_id': self.note['id'], 'note_hash': self.note['note_hash'], 'candidates': [self.candidate],
            'limitations': ['隔离工程夹具；不是此次真实模型输出或独立金标准']}, 'isolated-review-gateway')['extraction']

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.assertEqual(sha256(CATALOG.read_bytes()).hexdigest(), self.before)
        self.tmp.cleanup()

    def post(self, path, args, csrf=True):
        headers = {'Content-Type': 'application/json', 'Origin': self.origin}
        if csrf:
            headers['X-Narrative-CSRF'] = self.server.review_token
        with urlopen(Request(self.origin + path, data=json.dumps(args, ensure_ascii=False).encode('utf8'), headers=headers), timeout=8) as response:
            return json.loads(response.read())

    def review_args(self, **changes):
        corrected = {**deepcopy(self.candidate), 'proposition': '未来扩张时，AI研发可能使员工增长慢于公司规模增长。',
            'condition': '公司未来营收或规模翻倍的情景', 'horizon': '未来几年', 'stance': 'reported',
            'attribution': 'Gary Dickerson'}
        return {'note_id': self.note['id'], 'extraction_id': self.extraction['id'], 'candidate_index': 0,
            'candidate': corrected, 'status': 'accepted', 'reason': '保留说话人、未来期限和扩张条件，不写成已发生净裁员。',
            'expected_revision': 0, **changes}

    def confirm_args(self, review):
        return {'note_id': self.note['id'], 'extraction_id': self.extraction['id'], 'candidate_index': 0,
                'symbols': [], 'reason': '', 'review_id': review['id']}

    def test_correct_then_create_without_etf_retains_model_original_and_exact_quote(self):
        review = self.post('/api/notes/review', self.review_args())['review']
        result = self.post('/api/notes/confirm', self.confirm_args(review))
        self.assertEqual(result['watch']['symbols'], [])
        self.assertEqual(result['watch']['proposition'], review['candidate']['proposition'])
        detail = self.post('/api/notes/get', {'id': self.note['id']})
        self.assertEqual(detail['extractions'][0]['candidates'][0], self.candidate)
        self.assertEqual(detail['candidate_reviews'][0]['candidate']['quote'], self.text)
        self.assertEqual(detail['confirmation']['review_id'], review['id'])
        self.assertFalse(detail['confirmation']['market_denominator_eligible'])
        reopened = self.post('/api/tracking/view', {'id': result['watch']['id']})
        self.assertEqual(reopened['watch']['id'], result['watch']['id'])
        self.assertEqual(reopened['personal_seed']['candidate_review']['id'], review['id'])

    def test_pending_returned_or_stale_review_cannot_be_confirmed_or_bypass_newer_review(self):
        first = self.post('/api/notes/review', self.review_args(status='pending'))['review']
        with self.assertRaises(HTTPError):
            self.post('/api/notes/confirm', self.confirm_args(first))
        second = self.post('/api/notes/review', self.review_args(expected_revision=1))['review']
        self.post('/api/notes/review', self.review_args(status='returned', expected_revision=2))
        for request in (self.confirm_args(first), self.confirm_args(second), {k: v for k, v in self.confirm_args(second).items() if k != 'review_id'}):
            with self.assertRaises(HTTPError):
                self.post('/api/notes/confirm', request)
        self.assertIsNone(self.post('/api/notes/get', {'id': self.note['id']})['confirmation'])

    def test_registered_supplement_is_personal_layer_and_replays_without_catalogue_mutation(self):
        record = self.server.store.summary()['records'][0]
        watch = self.server.narrative_tracking.get_watch(record['narrative_id'])
        revision = self.server.store.summary()['revision']
        review = self.post('/api/notes/review', self.review_args())['review']
        request = {**self.confirm_args(review), 'symbols': watch['symbols'], 'reason': '核对既有叙事条件',
            'watch_id': watch['id'], 'expected_revision': watch['revision'], 'expected_definition_hash': watch['definition_hash'],
            'relationship_tag': 'conditional', 'relationship_reason': '这份原文只在未来扩张的情景下表达人员增长预期。'}
        result = self.post('/api/notes/confirm', request)
        replay = self.post('/api/notes/confirm', request)
        self.assertEqual(result['confirmation']['id'], replay['confirmation']['id'])
        self.assertEqual(self.server.store.summary()['revision'], revision)
        view = self.post('/api/tracking/view', {'id': watch['id']})
        seeds = view['personal_seeds']
        self.assertEqual(len(seeds), 1)
        self.assertEqual(seeds[0]['personal_relationship_tag'], 'conditional')
        self.assertFalse(seeds[0]['market_denominator_eligible'])
        self.assertFalse(seeds[0]['body_complete'])
        source = self.post('/api/tracking/document', {'id': watch['id'], 'evidence_id': seeds[0]['id']})['document']
        self.assertEqual(source['body'], self.text)
        self.assertEqual(source['source']['selection'], CASE_SELECTION)

    def test_registered_wrong_definition_hash_and_new_unknown_fields_fail_closed(self):
        record = self.server.store.summary()['records'][0]
        watch = self.server.narrative_tracking.get_watch(record['narrative_id'])
        review = self.post('/api/notes/review', self.review_args())['review']
        request = {**self.confirm_args(review), 'watch_id': watch['id'], 'expected_revision': watch['revision'],
                   'expected_definition_hash': '0' * 64}
        with self.assertRaises(HTTPError):
            self.post('/api/notes/confirm', request)
        with self.assertRaises(HTTPError):
            self.post('/api/notes/review', {**self.review_args(expected_revision=1), 'cookie': 'not-accepted'})
        with self.assertRaises(HTTPError):
            self.post('/api/notes/confirm', {**self.confirm_args(review), 'path': '../private'})

    def test_review_never_changes_quote_and_retains_http_authorization(self):
        bad = self.review_args()
        bad['candidate']['quote'] = '不能伪造的引文'
        for request, csrf in ((bad, True), (self.review_args(), False), (self.review_args(expected_revision=True), True)):
            with self.assertRaises(HTTPError):
                self.post('/api/notes/review', request, csrf=csrf)
        detail = self.post('/api/notes/get', {'id': self.note['id']})
        self.assertEqual(detail['candidate_reviews'], [])

    def test_background_material_without_any_model_candidate_can_join_registered_dossier(self):
        note = self.post('/api/notes/create', {'kind': 'idea', 'text': '这份背景资料暂不能判断是否表达当前命题。',
            'comment': '隔离夹具，无模型候选', 'selection': None, 'source_start': None, 'source_end': None,
            'playback_seconds': None})['note']
        record = self.server.store.summary()['records'][0]
        watch = self.server.narrative_tracking.get_watch(record['narrative_id'])
        before = self.server.store.summary()['revision']
        request = {'note_id': note['id'], 'watch_id': watch['id'], 'expected_revision': watch['revision'],
            'expected_definition_hash': watch['definition_hash'], 'relationship_tag': 'undetermined',
            'relationship_reason': '只保存背景与待核问题，不据此创建因果解释。'}
        result = self.post('/api/notes/attach-material', request)
        replay = self.post('/api/notes/attach-material', request)
        self.assertEqual(result['confirmation']['id'], replay['confirmation']['id'])
        self.assertEqual(result['confirmation']['action'], 'attach_material')
        for field in ('extraction_id', 'candidate_index', 'candidate', 'review_id'):
            self.assertNotIn(field, result['confirmation'])
        detail = self.post('/api/notes/get', {'id': note['id']})
        self.assertEqual(detail['extractions'], [])
        view = self.post('/api/tracking/view', {'id': watch['id']})
        seed = next(s for s in view['personal_seeds'] if s['note_id'] == note['id'])
        self.assertEqual(seed['evidence_kind'], 'personal_material')
        self.assertIsNone(seed['candidate'])
        self.assertFalse(seed['market_denominator_eligible'])
        self.assertEqual(self.server.store.summary()['revision'], before)
        with self.assertRaises(HTTPError):
            self.post('/api/notes/attach-material', {**request, 'cookie': 'unknown-field'})
        with self.assertRaises(HTTPError):
            self.post('/api/notes/attach-material', request, csrf=False)
