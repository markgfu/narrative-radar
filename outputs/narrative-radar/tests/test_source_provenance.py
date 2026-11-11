from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from backend.adapters.x_twscrape import normalize
from backend.adapters.xueqiu_source import normalize_post
from backend.product.provenance import recover, x_entity, account


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory();self.root = Path(self.tmp.name)
        self.snapshot = 'x-twscrape-123456789abc'
        self.stamp = '2020-01-02T00:00:00+00:00'
        self.obj = {'rest_id':'123','legacy':{'id_str':'123','user_id_str':'45','full_text':'😀人工测试文本',
                    'created_at':'Wed Jan 01 00:00:00 +0000 2020'},
                    'core':{'user_results':{'result':{'rest_id':'45','legacy':{'screen_name':'fixture'}}}}}
        self.proof = {'json_pointer':'/tweet','source_snapshot':self.snapshot}
        self.doc = normalize(self.obj,self.stamp,'/tweet')
        self.doc['source_snapshot'] = self.snapshot
        self.capture()

    def tearDown(self):self.tmp.cleanup()

    def capture(self):
        raw = json.dumps({'tweet':self.obj}).encode();self.proof['response_sha256'] = sha256(raw).hexdigest()
        folder=self.root/'.private-social'/self.snapshot/'responses';folder.mkdir(parents=True,exist_ok=True)
        (folder/'fixture.raw').write_bytes(raw)
        manifest=self.root/'data/acquisition'/self.snapshot;manifest.mkdir(parents=True,exist_ok=True)
        (manifest/'manifest.json').write_text(json.dumps({'requests':[{'kind':'data','response_sha256':sha256(raw).hexdigest(),
             'private_response_file':'fixture.raw','captured_at':self.stamp}]}),encoding='utf8')
        self.doc['source_proof'] = deepcopy(self.proof)

    def test_response_recovery_checks_source_and_only_returns_account_fingerprint(self):
        result = recover(self.root,self.doc)
        self.assertEqual(result['account_key'],account('x','45'))
        self.assertNotIn('author_handle',result)
        self.assertFalse(result['independent_origin_verified'])
        self.assertFalse(result['references_are_endorsement'])

    def test_wrong_original_body_hash_or_date_is_rejected(self):
        for field,value in [('body','changed'),('body_hash','0'*64),('published_at','2020-01-02T00:00:00Z')]:
            doc=deepcopy(self.doc);doc[field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):recover(self.root,doc)

    def test_raw_entity_tampering_is_rejected(self):
        path=self.root/'.private-social'/self.snapshot/'responses/fixture.raw'
        path.write_bytes(path.read_bytes()+b' ')
        with self.assertRaises(ValueError):recover(self.root,self.doc)

    def test_disagreement_between_user_and_post_author_not_silently_resolved(self):
        self.obj['core']['user_results']['result']['rest_id']='46';self.capture()
        with self.assertRaises(ValueError):recover(self.root,self.doc)

    def test_reply_and_quote_ids_do_not_infer_stance_or_fetch_target(self):
        self.obj['legacy']['in_reply_to_status_id_str']='120'
        self.obj['legacy']['quoted_status_id_str']='119';self.capture()
        result=recover(self.root,self.doc)
        self.assertEqual({r['post_id'] for r in result['references']},{'119','120'})
        self.assertFalse(result['target_body_verified'])
        self.assertFalse(result['references_are_endorsement'])

    def test_news_publisher_is_not_an_author_account(self):
        doc={**self.doc,'platform':'news','origin_source':'某媒体','source_snapshot':'news'}
        result=recover(self.root,doc)
        self.assertIsNone(result['account_key'])

    def test_unavailable_original_proof_stays_unknown(self):
        doc={**self.doc,'source_snapshot':'old_manual_text'}
        result=recover(self.root,doc)
        self.assertEqual(result['status'],'unresolved');self.assertIsNone(result['account_key'])

    def test_invalid_response_leaf_cannot_open_arbitrary_local_file(self):
        path=self.root/'data/acquisition'/self.snapshot/'manifest.json'
        data=json.loads(path.read_text());data['requests'][0]['private_response_file']='../../config/session.local.json'
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):recover(self.root,self.doc)

    def snow_fixture(self):
        snapshot='xueqiu-20200102-123456789a'
        obj={'id':123,'user_id':45,'user':{'id':45},'text':'<p>人工测试</p>',
             'created_at':1577836800000,'target':'/45/123','truncated':False,'retweet_status_id':120}
        raw=json.dumps({'list':[obj]}).encode()
        private=self.root/'.private-social'/snapshot;private.mkdir()
        (private/'request-001.raw').write_bytes(raw)
        folder=self.root/'data/acquisition'/snapshot;folder.mkdir(parents=True)
        (folder/'manifest.json').write_text(json.dumps({'requests':[{'request_id':'request-001',
             'private_snapshot':'request-001.raw','captured_at':self.stamp,'sha256':sha256(raw).hexdigest()}]}))
        doc=normalize_post(obj,self.stamp,'https://example.com/fixture','request-001','symbol_discussion_page')
        doc['source_snapshot']='data/acquisition/'+snapshot+'/posts.jsonl'
        return doc,private

    def test_snow_account_and_provider_repost_recovered_from_exact_entity(self):
        doc,_=self.snow_fixture();result=recover(self.root,doc)
        self.assertEqual(result['account_key'],account('xueqiu','45'))
        self.assertEqual(result['references'][0]['post_id'],'120')
        self.assertFalse(result['references_are_endorsement'])

    def test_snow_changed_author_hash_is_not_trusted(self):
        doc,_=self.snow_fixture();doc['author_hash']='forged'
        with self.assertRaises(ValueError):recover(self.root,doc)


if __name__ == '__main__':unittest.main()
