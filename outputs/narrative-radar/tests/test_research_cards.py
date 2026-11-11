from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from backend.product.results import latest_review
from backend.retrieval.store import canonical


class ResearchCardTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.doc={'body':'测试原文','body_hash':'test-hash','url':'https://example.com'}
        self.record={'version':1,'definition':{'title':'测试'}}
        self.catalogue=SimpleNamespace(documents={'fixture':self.doc},
            frozen=lambda nid:{'record':self.record,'dataset_id':'test-dataset'})
        self.run_id='harness-123456789abc';self.run=self.root/'.private-social/product-harness'/self.run_id
        self.run.mkdir(parents=True);reviews=self.root/'.private-social/product-answer-reviews';reviews.mkdir(parents=True)
        answer={'evidence_citations':[{'item_id':'fixture','body_hash':'test-hash','url':'https://example.com',
                 'quote':'测试原文','start':0,'end':4}],'human_scope':{}}
        raw=json.dumps(answer).encode();(self.run/'answer.json').write_bytes(raw)
        (self.run/'report.json').write_text(json.dumps({'validation':{'exact_quote_checks_passed':True,'market_context_matched':True}}))
        (self.run/'catalog_snapshot.json').write_text(json.dumps({'record':self.record}))
        card={'narrative_id':'test','run_id':self.run_id,'original_answer_sha256':sha256(raw).hexdigest(),
              'dataset_id':'test-dataset','record_hash':sha256(canonical(self.record).encode()).hexdigest(),
              'reviewed_at':'2026-10-14T06:00:00+08:00','reviewed_answer_chinese':'仅人工测试','human_gold':True}
        self.path=reviews/'card.json';self.path.write_text(json.dumps(card))

    def tearDown(self):self.tmp.cleanup()

    def test_review_keeps_original_citations_and_cannot_be_gold_by_local_flag(self):
        result=latest_review(self.root,self.catalogue,'test')['card']
        self.assertFalse(result['human_gold']);self.assertEqual(result['evidence_citations'][0]['quote'],'测试原文')

    def test_changed_original_model_answer_rejected(self):
        (self.run/'answer.json').write_text('{}')
        with self.assertRaises(ValueError):latest_review(self.root,self.catalogue,'test')

    def test_changed_dossier_does_not_receive_old_review(self):
        self.record['version']=2
        self.assertIsNone(latest_review(self.root,self.catalogue,'test')['card'])

    def test_arbitrary_run_path_rejected(self):
        card=json.loads(self.path.read_text());card['run_id']='../../config/session.local.json';self.path.write_text(json.dumps(card))
        with self.assertRaises(ValueError):latest_review(self.root,self.catalogue,'test')


if __name__=='__main__':unittest.main()
