import copy
import json
from pathlib import Path
import unittest

from backend.market.context import agent_projection
from backend.retrieval.tools import ResearchTools
from backend.text.corpus import load_corpus
from harness.run_narrative import validate_dossier_answer

ROOT=Path(__file__).resolve().parents[1]


class MarketToolTests(unittest.TestCase):
    def setUp(self):
        self.docs=load_corpus(ROOT/'data/text/documents.jsonl')
        self.scope=json.loads((ROOT/'config/retrieval_scope.json').read_text(encoding='utf8'))
        self.scope['narrative_id']='narrative-test'
        self.catalog={'dataset_id':self.scope['dataset_id'],'etf':self.scope['etf'],
                      'evidence_as_of':self.scope['as_of'],'narrative_id':'narrative-test',
                      'snapshot_id':'catalog-test','catalog_as_of':self.scope['as_of'],
                      'timeline':[],'record':{}}
        self.market={'catalog_snapshot_id':'catalog-test','as_of':self.scope['as_of'],
                     'narrative_id':'narrative-test','market_context_id':'market-test','price':1}

    def tools(self,market=True):
        return ResearchTools(self.docs,self.scope,'test',ROOT/'data/retrieval/knowledge.sqlite',
                             catalog_snapshot=self.catalog,market_snapshot=self.market if market else None)

    def test_other_market_catalogue_or_cutoff_rejected(self):
        for key,value in [('catalog_snapshot_id','other'),('as_of','2020-01-01T00:00:00+08:00')]:
            original=copy.deepcopy(self.market);self.market[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):self.tools()
            self.market=original

    def test_unselected_narrative_cannot_read_market(self):
        tools=self.tools()
        with self.assertRaises(ValueError):tools.get_market_context('other')
        self.assertEqual(tools.calls,0)

    def test_frozen_market_result_cannot_mutate_next_read(self):
        tools=self.tools();first=tools.get_market_context('narrative-test');first['price']=999
        self.assertEqual(tools.get_market_context('narrative-test')['price'],1)

    def test_market_uses_shared_six_call_budget(self):
        tools=self.tools()
        for _ in range(6):tools.get_narrative_timeline('narrative-test')
        with self.assertRaises(ValueError):tools.get_market_context('narrative-test')

    def test_absent_market_keeps_legacy_dossier_tools_usable(self):
        tools=self.tools(False)
        self.assertEqual(tools.get_narrative_timeline('narrative-test')['narrative_id'],'narrative-test')
        with self.assertRaises(ValueError):tools.get_market_context('narrative-test')

    def test_legacy_activity_status_is_explained_without_changing_original(self):
        self.catalog['record']={'activity_status':'unknown_without_fixed_panel','evidence':[],'checks':[]}
        tools=self.tools();result=tools.get_narrative('narrative-test')
        self.assertEqual(result['activity_status'],'unassessed_without_validated_longitudinal_labels')
        self.assertEqual(tools.catalog['record']['activity_status'],'unknown_without_fixed_panel')

    def test_answer_must_retrieve_and_reference_matching_market_projection(self):
        cite={'item_id':'fixture','body_hash':'hash','start':0,'end':4,'quote':'测试原文','url':'https://example.com'}
        snapshot={'snapshot_id':'catalog-test','record':{'evidence':[{'candidate':{'doc_id':'fixture','body_hash':'hash'}}]}}
        answer={'catalog_snapshot_id':'catalog-test','answer_chinese':'没有后续行情，不判断影响。',
                'evidence_citations':[cite],'market_context_id':'market-test','limitations':[],'next_checks':[]}
        receipts=[{'tool':'get_narrative','result':{}},{'tool':'get_narrative_timeline','result':{}},
                  {'tool':'get_passage','result':{**cite,'library':'evidence','citation':cite}}]
        with self.assertRaises(ValueError):validate_dossier_answer(answer,receipts,snapshot,self.market)
        receipts.append({'tool':'get_market_context','result':self.market})
        self.assertTrue(validate_dossier_answer(answer,receipts,snapshot,self.market)['market_context_matched'])
        answer['market_context_id']='other'
        with self.assertRaises(ValueError):validate_dossier_answer(answer,receipts,snapshot,self.market)

    def test_projection_removes_unreviewed_weights_and_leaves_reader_unchanged(self):
        view={'snapshot_id':'market-source','as_of':'2026-10-14T00:00:00+08:00','market_object':'exchange_price',
              'analysis_scope':'retrospective','total_return_ready':False,'five_trading_day_label_ready':False,
              'cash_distributions_complete':False,'benchmark_exposure_known':False,'points':[],
              'narrative':{'source_times':[]},'actions':[],
              'holdings':{'latest_report':None,'sources':[{'matched_entities':[{'stock_code':'123456',
               'stock_name':'公司甲','mapping_status':'pending','weight_pct_nav':'10.00'}]}]}}
        before=copy.deepcopy(view);p=agent_projection(view,{'snapshot_id':'catalog','narrative_id':'test'})
        self.assertEqual(before,view)
        self.assertNotIn('weight_pct_nav',p['exposure_sources'][0]['matched_entities'][0])
        self.assertIsNone(p['directly_verified_exposure_weight'])


if __name__=='__main__':unittest.main()
