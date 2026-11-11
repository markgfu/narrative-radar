"""Real-corpus contract and time-leakage checks; no model accuracy claims."""
import copy
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from backend.text.corpus import load_corpus, eligible_at
from backend.text.contracts import validate_extraction, parse_model_json
from backend.text.baseline import baseline_input, normalize_baseline_output, pending_baseline
from backend.text.tools import TextTools
from text_service import create_server

ROOT = Path(__file__).resolve().parents[1]


class TextContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = load_corpus(ROOT/'data/text/documents.jsonl')
        cls.scope = json.loads((ROOT/'config/text_scope.json').read_text(encoding='utf-8'))
        cls.cases = [json.loads(p.read_text(encoding='utf-8')) for p in sorted((ROOT/'data/text/review_candidates').glob('*.json'))]

    def test_actual_source_versions_and_missing_years(self):
        self.assertEqual(len(self.docs),105)
        self.assertEqual(sum(d['published_at'] is None for d in self.docs.values()),2)
        self.assertEqual(len({d['dedup_hash'] for d in self.docs.values()}),104)

    def test_real_candidate_quotes_not_gold(self):
        self.assertEqual(len(self.cases),5)
        for p in self.cases:
            with self.subTest(doc=p['doc_id']):
                result=validate_extraction(p,self.docs[p['doc_id']],self.scope)
                self.assertFalse(result['metric_eligible'])
                self.assertEqual(result['semantic_validation'],'pending_human_review')

    def test_wrong_quote_offsets_and_changed_body_hash_rejected(self):
        original=self.cases[0]
        for field,value in [('body_hash','0'*64),('target_etf','510300.SH'),('as_of','2026-10-10T13:40:00+08:00')]:
            p=copy.deepcopy(original);p[field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):
                validate_extraction(p,self.docs[p['doc_id']],self.scope)
        p=copy.deepcopy(original);p['object_assessments'][0]['evidence'][0]['start']+=1
        with self.assertRaises(ValueError):validate_extraction(p,self.docs[p['doc_id']],self.scope)
        p=copy.deepcopy(original);p['object_assessments'][0]['evidence'][0]['quote']='编造的引用'
        with self.assertRaises(ValueError):validate_extraction(p,self.docs[p['doc_id']],self.scope)

    def test_corpus_tampering_rejected(self):
        d=copy.deepcopy(next(iter(self.docs.values())));d['body']+='伪造'
        with tempfile.TemporaryDirectory(dir=ROOT.parents[1]/'work') as temp:
            path=Path(temp)/'tamper.jsonl';path.write_text(json.dumps(d),encoding='utf-8')
            with self.assertRaises(ValueError):load_corpus(path)

    def test_unknown_never_silently_becomes_none(self):
        p=copy.deepcopy(self.cases[0]);p['causal_edges']=[];p['narrative_status']='unknown';p['abstention_reasons']=[]
        with self.assertRaises(ValueError):validate_extraction(p,self.docs[p['doc_id']],self.scope)
        p['narrative_status']='candidate'
        with self.assertRaises(ValueError):validate_extraction(p,self.docs[p['doc_id']],self.scope)

    def test_future_publication_rejected_even_with_early_capture(self):
        d=copy.deepcopy(next(iter(self.docs.values())))
        d['published_at']='2026-10-12T08:00:00+08:00'
        self.assertEqual(eligible_at(d,self.scope['as_of']), (False,'published_after_cutoff'))

    def test_historical_cutoff_prevents_retrospective_cache_leak(self):
        tool=TextTools(self.docs,{**self.scope,'as_of':'2026-10-09T15:00:00+08:00'},'history')
        result=tool.search_documents('半导体',limit=10,include_unknown_time=True)
        self.assertEqual(result['documents'],[])
        self.assertEqual(result['excluded']['not_yet_captured'],103)

    def test_unknown_time_quarantine_is_opt_in(self):
        tool=TextTools(self.docs,self.scope,'quarantine')
        standard=tool.search_documents('半导体',platform='weibo')
        self.assertEqual(standard['returned'],0)
        self.assertEqual(standard['excluded']['unknown_publication_time'],2)
        quarantine=tool.search_documents('半导体',platform='weibo',include_unknown_time=True)
        self.assertEqual(quarantine['returned'],2)
        self.assertTrue(all(d['time_status']=='unknown_time_quarantine' for d in quarantine['documents']))
        self.assertFalse(quarantine['metric_eligible'])

    def test_budget_scope_isolation_and_snapshot_ids(self):
        scope=copy.deepcopy(self.scope);docs=copy.deepcopy(self.docs)
        tool=TextTools(docs,scope,'s1',max_calls=2)
        scope['as_of']='2030-01-01T00:00:00+08:00';docs.clear()
        a=tool.search_documents('159995');b=tool.search_documents('159995')
        self.assertEqual(a['as_of'],self.scope['as_of'])
        self.assertEqual(a['snapshot_id'],b['snapshot_id'])
        self.assertEqual(a['returned'],3)
        self.assertNotEqual(a['request_id'],b['request_id'])
        with self.assertRaises(ValueError):tool.search_documents('159995')
        other=TextTools(self.docs,self.scope,'s2').search_documents('159995')
        self.assertEqual(other['request_id'],'s2:1')

    def test_baseline_full_body_missing_state_and_probability_limits(self):
        d=next(x for x in self.docs.values() if x['platform']=='weibo')
        self.assertEqual(baseline_input(d)['text'],d['body'])
        self.assertIsNone(pending_baseline(d)['label'])
        probabilities={'very_negative':.1,'negative':.2,'neutral':.4,'positive':.2,'very_positive':.1}
        result=normalize_baseline_output(d,probabilities,'test_fixture_not_real_model','test-revision',False)
        self.assertFalse(result['confidence_calibrated'])
        probabilities['neutral']=float('nan')
        with self.assertRaises(ValueError):normalize_baseline_output(d,probabilities,'id','rev',False)

    def test_model_output_must_be_json_and_cannot_self_approve(self):
        with self.assertRaises(ValueError):parse_model_json('```json\n{}\n```')
        p=copy.deepcopy(self.cases[0]);p['metric_eligible']=True
        with self.assertRaises(ValueError):validate_extraction(p,self.docs[p['doc_id']],self.scope)

    def test_http_roundtrip_scope_injection_and_call_limit(self):
        server=create_server(self.docs,self.scope,'http-test')
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        url='http://127.0.0.1:'+str(server.server_port)+'/search_documents'
        def request(args):
            r=urllib.request.Request(url,data=json.dumps(args).encode(),headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(r,timeout=10) as response:return json.loads(response.read())
        try:
            result=request({'query':'159995','limit':5})
            self.assertEqual(result['returned'],3)
            self.assertEqual(result['session_id'],'http-test')
            with self.assertRaises(urllib.error.HTTPError) as ctx:request({'query':'159995','as_of':'2030'})
            self.assertEqual(ctx.exception.code,400)
            for _ in range(5):request({'query':'159995'})
            with self.assertRaises(urllib.error.HTTPError):request({'query':'159995'})
        finally:
            server.shutdown();server.server_close();thread.join(timeout=3)


if __name__ == '__main__':unittest.main()
