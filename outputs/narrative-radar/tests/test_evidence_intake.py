from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
import json
from pydantic import ValidationError
from backend.text.extraction_v02 import Extraction, GatedExtraction, compile_candidate
from backend.retrieval.store import RetrievalStore, write_snapshot
from backend.retrieval.tools import ResearchTools
from backend.narratives.store import NarrativeStore

from backend.text.corpus import digest
from backend.text.evidence_intake import prepare_x_documents, verify_x_sources

NOW='2026-10-13T18:00:00+08:00'


def sample(body='159995只是文字候选'):
    r={'doc_id':'x:100','post_id':'100','platform':'x','record_kind':'twscrape_raw_post',
       'body':body,'body_hash':digest(body),'author_handle':'writer','url':'https://x.com/writer/status/100',
       'published_at':'2026-09-01T10:00:00+00:00','captured_at':'2026-10-13T17:00:00+08:00',
       'available_at':'2026-10-13T17:00:00+08:00','embedded_reference':False,'text_field_selected':'legacy.full_text',
       'response_sha256':'0'*64,'body_complete':False,'quote_eligible':False,
       'observations':[{'primary_operation_sample':True}]}
    rev={'post_id':'100','body_hash':r['body_hash'],'decision':'attention_only'}
    return r,rev


class EvidenceIntakeTests(unittest.TestCase):
    def test_development_intake_never_promotes_completeness(self):
        r,v=sample();docs,a=prepare_x_documents({},[r],[v],NOW,'union')
        d=docs['x:100']
        self.assertFalse(d['quote_eligible']);self.assertFalse(d['body_complete']);self.assertFalse(d['metric_eligible'])
        self.assertEqual(d['body'],r['body']);self.assertEqual(d['available_at'],NOW)
        self.assertEqual(d['source_available_at'],r['available_at'])

    def test_noise_and_unreviewed_rows_cannot_enter(self):
        for decision in ['exclude_URL_only_numeric_hit','exclude_from_ETF_investor_panel']:
            r,v=sample();v['decision']=decision
            docs,a=prepare_x_documents({},[r],[v],NOW,'union')
            self.assertFalse(docs);self.assertEqual(len(a['excluded']),1)

    def test_numeric_substring_not_etf_code(self):
        r,v=sample('链接编号123159995456')
        docs,a=prepare_x_documents({},[r],[v],NOW,'union')
        self.assertFalse(docs);self.assertEqual(a['excluded'][0]['reason'],'no_explicit_ETF_code_in_captured_text')

    def test_parent_original_preserved_on_reobservation(self):
        r,v=sample();parent={'x:100':{'doc_id':'x:100','body_hash':r['body_hash'],'available_at':'old'}}
        docs,a=prepare_x_documents(parent,[r],[v],NOW,'union')
        self.assertEqual(docs,parent);self.assertTrue(a['reobservations'])

    def test_changed_field_keeps_original_and_new_version(self):
        r,v=sample();parent={'x:100':{'doc_id':'x:100','body_hash':digest('旧正文')}}
        docs,a=prepare_x_documents(parent,[r],[v],NOW,'union')
        self.assertEqual(docs['x:100'],parent['x:100']);self.assertEqual(len(docs),2)
        self.assertIn('@version-',a['admitted'][0])

    def test_mismatched_hash_and_future_capture_rejected(self):
        r,v=sample();r['body']='改变的正文'
        with self.assertRaises(ValueError):prepare_x_documents({},[r],[v],NOW,'union')
        r,v=sample();r['captured_at']='2027-01-01T00:00:00+08:00'
        with self.assertRaises(ValueError):prepare_x_documents({},[r],[v],NOW,'union')

    def test_review_cannot_substitute_a_different_text_version(self):
        r,v=sample();v['body_hash']=digest('别的版本')
        with self.assertRaises(ValueError):prepare_x_documents({},[r],[v],NOW,'union')

    def test_embedded_reference_cannot_enter_primary_pool(self):
        r,v=sample();r['embedded_reference']=True
        docs,a=prepare_x_documents({},[r],[v],NOW,'union')
        self.assertFalse(docs);self.assertEqual(a['excluded'][0]['reason'],'embedded_or_background_only')


def raw_candidate(support='explicit',edges=1):
    edge={'cause':'需求增长','effect':'订单增加','mechanism':'OTHER','support_type':support,
        'relation_sign':'positive','mode':'affirmed','time_orientation':'present','epistemic_commitment':'asserted',
        'condition_text':None,'source_chain':['本文作者'],'author_stance':'endorses',
        'evidence_quotes':['159995需求增长带动订单增加。'],'attribution_quotes':[]}
    return {'schema_version':'text-extraction-candidate-v0.2','narrative_status':'has_causal_explanation',
        'causal_edges':[deepcopy(edge) for _ in range(edges)],'object_tones':[],
        'affect_status':'no_explicit_expression','affect_references':[],'abstention_reasons':[]}


class GatedOutputTests(unittest.TestCase):
    def test_two_step_contract_rejects_implied_but_old_schema_unchanged(self):
        value=raw_candidate('implied')
        Extraction.model_validate(value)
        with self.assertRaises(ValidationError):GatedExtraction.model_validate(value)

    def test_missing_private_flag_cannot_export_provider_field(self):
        from harness.run_extraction_batch import validate_inputs,ROOT
        r,v=sample();docs,_=prepare_x_documents({},[r],[v],NOW,'union')
        entries=[{'doc_id':'x:100','body_hash':docs['x:100']['body_hash']}]
        for output in (None,ROOT/'artifacts'):
            with self.assertRaises(ValueError):validate_inputs({'allowed_platforms':['x']},entries,docs,{'as_of':NOW},output)

    def test_batch_version_mismatch_stops_before_model_calls(self):
        from harness.run_extraction_batch import validate_inputs,ROOT
        r,v=sample();docs,_=prepare_x_documents({},[r],[v],NOW,'union')
        entries=[{'doc_id':'x:100','body_hash':digest('错误版本')}]
        with self.assertRaises(ValueError):validate_inputs({'allowed_platforms':['x']},entries,docs,{'as_of':NOW},ROOT/'.private-social/tests')

    def test_gate_max_two_edges_enforced_before_compilation(self):
        value=raw_candidate(edges=3);Extraction.model_validate(value)
        with self.assertRaises(ValidationError):GatedExtraction.model_validate(value)

    def test_generated_extra_target_note_rejected(self):
        value=raw_candidate();value['object_tones']=[{'target':'159995','tone':'favorable',
            'source_chain':['本文作者'],'evidence_quotes':['159995需求增长带动订单增加。'],
            'attribution_quotes':[],'target_note':None}]
        with self.assertRaises(ValidationError):GatedExtraction.model_validate(value)


class DevelopmentRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        r,v=sample('159995需求增长带动订单增加。')
        self.docs,_=prepare_x_documents({},[r],[v],NOW,'union')
        d=self.docs['x:100']
        self.scope={'dataset_id':'union','etf':'159995.SZ','benchmark':'510300.SH','as_of':NOW,'method_as_of':NOW}
        item={'item_id':d['doc_id'],'library':'evidence','kind':'captured_provider_field_development',
            'title':'','platform':'x','source_id':d['source_id'],'origin_source':d['origin_source'],
            'url':d['url'],'body':d['body'],'body_hash':d['body_hash'],'dedup_hash':d['dedup_hash'],
            'available_at':d['available_at'],'published_at':d['published_at'],'etf_tags':['159995.SZ'],
            'etf_link_basis':{'159995.SZ':'explicit_code_only'},'search_tags':'','review_status':'development',
            'metric_eligible':False,'document':d,'provenance':{}}
        self.index=Path(self.temp.name)/'index.sqlite'
        write_snapshot(self.index,[item],{'news_dataset_id':'union','built_at':NOW})
        self.tools=ResearchTools(self.docs,self.scope,'dev-intake-test',self.index)

    def tearDown(self):self.temp.cleanup()

    def test_X_passage_keeps_development_scope_and_false_qualification(self):
        hit=self.tools.search_evidence('159995',platform='x')['items'][0]
        self.assertFalse(hit['body_complete']);self.assertFalse(hit['formal_quote_eligible'])
        d=self.docs['x:100']; p=self.tools.get_passage(d['doc_id'],d['body_hash'],0,len(d['body']))
        self.assertEqual(p['citation']['quote'],d['body'])
        self.assertEqual(p['citation']['quote_kind'],'captured_provider_field_development')
        self.assertFalse(p['formal_quote_eligible'])

    def test_cannot_backdate_relevance_intake_to_original_capture(self):
        early={**self.scope,'as_of':'2026-10-13T17:30:00+08:00'}
        store=RetrievalStore(self.index)
        self.assertEqual(store.search('159995','evidence',early,platform='x')['returned'],0)
        d=self.docs['x:100']
        with self.assertRaises(ValueError):store.get_passage(d['doc_id'],d['body_hash'],0,5,'evidence',early)

    def test_staging_retains_physical_capture_and_completeness_warning(self):
        store=NarrativeStore(Path(self.temp.name)/'queue.sqlite',self.docs,self.scope,lambda:NOW)
        compiled=compile_candidate(raw_candidate(),self.docs['x:100'],self.scope)
        cid=store.discover(compiled,'synthetic-test')[0]
        c=store.summary()['candidates'][0]
        self.assertEqual(c['candidate_id'],cid);self.assertEqual(c['captured_at'],'2026-10-13T17:00:00+08:00')
        self.assertEqual(c['intake_available_at'],NOW);self.assertFalse(c['formal_quote_eligible'])


if __name__=='__main__':unittest.main()
