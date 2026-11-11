import copy
from pathlib import Path
import unittest
from unittest.mock import patch
from backend.product.chat import freeze_chat_context,validate_chat_answer
from backend.market.context import MarketContext
from radar_server import bootstrap
from narrative_cli import load_store

ROOT=Path(__file__).resolve().parents[1]


class ContextChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        paths=bootstrap(ROOT);cls.store=load_store(paths[0],paths[1],paths[2])

    def test_etf_target_has_actual_ohlc_and_no_fabricated_volume(self):
        c=freeze_chat_context(ROOT,self.store,{'kind':'etf','id':'510300.SH'},'etf_technical')
        self.assertEqual(c['etf']['symbol'],'510300.SH');self.assertEqual(len(c['etf']['raw_daily_ohlc']),30)
        self.assertFalse(c['etf']['volume_available']);self.assertIsNone(c['narrative'])
        facts=c['etf']['descriptive_facts']
        self.assertEqual(facts['latest_candle_direction'],'up')
        self.assertEqual(facts['latest_close_vs_previous_observed_close'],'down')
        self.assertAlmostEqual(float(facts['latest_close_fraction_above_low']),0.6020408163265306)
        self.assertEqual(facts['highest_high_observed_bar_number'],4)
        self.assertTrue(all(float(b['low'])<=min(float(b['open']),float(b['close']))<=max(float(b['open']),float(b['close']))<=float(b['high']) for b in c['etf']['raw_daily_ohlc']))

    def test_targets_paths_and_cross_type_actions_rejected(self):
        for s in [{'kind':'etf','id':'600000.SH'},{'kind':'narrative','id':'../../harness/.env.local'},{'kind':'workspace','id':'workspace','path':'x'}]:
            with self.assertRaises(ValueError):freeze_chat_context(ROOT,self.store,s)
        with self.assertRaises(ValueError):freeze_chat_context(ROOT,self.store,{'kind':'workspace','id':'workspace'},'etf_technical')

    def test_same_availability_conflicts_rejected(self):
        p=MarketContext(ROOT).read();b=copy.deepcopy(p['bars'][-1]);b['close']=str(float(b['close'])+.0001);p['bars'].append(b)
        with patch.object(MarketContext,'read',return_value=p):
            with self.assertRaises(ValueError):freeze_chat_context(ROOT,self.store,{'kind':'etf','id':'510300.SH'})

    def test_pending_candidate_not_promoted_by_context_freeze(self):
        before=self.store.summary();candidate=next(c for c in before['candidates'] if c['status']=='pending_review')
        c=freeze_chat_context(ROOT,self.store,{'kind':'candidate','id':candidate['candidate_id']},'narrative_summary')
        self.assertIn('pending',c['narrative']['status']);self.assertIsNone(c['narrative']['registered_at']);self.assertFalse(c['capabilities']['can_update_catalogue'])
        self.assertEqual(before['revision'],self.store.summary()['revision'])

    def minimal(self,action='etf_technical'):
        c=freeze_chat_context(ROOT,self.store,{'kind':'etf','id':'159995.SZ'},action)
        a={'chat_context_id':c['chat_context_id'],'answer_chinese':'只能描述已采日K，成交量资料缺失。','citations':[],'limitations':['不是总回报。']}
        r=[{'tool':'get_chat_context','result':c}];return c,a,r

    def test_context_must_be_read_and_exactly_matched(self):
        c,a,r=self.minimal();self.assertTrue(validate_chat_answer(a,r,c)[0]['context_matched'])
        with self.assertRaises(ValueError):validate_chat_answer(a,[],c)
        a['chat_context_id']='other'
        with self.assertRaises(ValueError):validate_chat_answer(a,r,c)

    def test_papers_need_actual_method_lookup_and_recovery(self):
        c,a,r=self.minimal('papers')
        with self.assertRaises(ValueError):validate_chat_answer(a,r,c)
        citation={'library':'methods','item_id':'method1','body_hash':'hash','start':0,'end':2,'quote':'笔记','url':None}
        r += [{'tool':'search_methods','result':{}},{'tool':'get_passage','result':{'library':'methods','item_id':'method1','body_hash':'hash','url':None,'citation':{'start':0,'end':2,'quote':'笔记'},'title':'测试方法笔记'}}]
        a['citations']=[citation];v,cites=validate_chat_answer(a,r,c)
        self.assertEqual(cites[0]['quote_scope'],'method_note_not_verbatim_paper');self.assertFalse(v['semantic_support_automatically_certified'])

    def test_forged_quoted_text_and_bool_offsets_rejected(self):
        c,a,r=self.minimal();a['citations']=[{'library':'evidence','item_id':'other','body_hash':'fake','start':True,'end':2,'quote':'未恢复','url':None}]
        with self.assertRaises(ValueError):validate_chat_answer(a,r,c)

    def test_model_cannot_approve_itself_or_overrun_budget(self):
        c,a,r=self.minimal();a['human_gold']=True
        with self.assertRaises(ValueError):validate_chat_answer(a,r,c)
        a.pop('human_gold')
        with self.assertRaises(ValueError):validate_chat_answer(a,r*9,c)

    def test_source_link_is_host_owned_after_exact_passage_proof(self):
        c,a,r=self.minimal()
        citation={'library':'evidence','item_id':'doc','body_hash':'hash','start':0,'end':2,'quote':'原文','url':None}
        r.append({'tool':'get_passage','result':{'library':'evidence','item_id':'doc','body_hash':'hash','url':'https://example.org/source','citation':{'start':0,'end':2,'quote':'原文'}}})
        a['citations']=[citation];_,citations=validate_chat_answer(a,r,c)
        self.assertEqual(citations[0]['url'],'https://example.org/source')
        self.assertTrue(citations[0]['source_url_attached_by_host'])
        citation['url']='https://example.org/wrong'
        with self.assertRaises(ValueError):validate_chat_answer(a,r,c)


if __name__=='__main__':unittest.main()
