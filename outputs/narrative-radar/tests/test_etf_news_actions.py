from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from copy import deepcopy
import unittest
from backend.product.agent_actions import AgentActions
from backend.product.etf_news_profiles import frozen_news_profile
from backend.product.sector_news_jobs import build_sector_scope

def profile(symbol,label,terms):
    return {'sector_id':'semiconductor'if symbol=='159995.SZ'else 'etf-'+symbol.lower().replace('.','-'),
        'label':label,'etf_tickers':[symbol],'symbol':symbol,'status':'ready','theme_terms':terms,
        'classification':{'kind':'broad_market'if symbol=='510300.SH'else 'industry','label':terms[0]},
        'holdings_basis':{'status':'unavailable','current_daily_portfolio':False},
        'query_seeds':[{'id':'query-sector','source_kind':'sector','query':terms[0],'reason':'实际ETF名称或指数'},
                       {'id':'query-policy','source_kind':'policy','query':terms[0]+' 政策','reason':'主题政策'}],'gaps':[]}

class Profiles:
    def __init__(self):self.items=[profile('159995.SZ','芯片ETF',['半导体','芯片']),profile('510300.SH','沪深300ETF',['沪深300'])];self.prepared=[]
    def listing(self):return {'items':deepcopy(self.items)}
    def get(self,key):
        for item in self.items:
            if key in {item['sector_id'],item['symbol']}:return deepcopy(item)
        raise ValueError('未加入自选')
    def start(self,symbol,refresh=False):self.prepared.append(symbol);return {'preparation':{'state':'preparing'}}

class ETFNewsActionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.profiles=Profiles();self.news=Mock();self.sequence=0
        self.news.start.return_value={'job_id':'news-job-'+'a'*32,'status':'queued','message':'已提交'}
        self.agent=AgentActions(Path(self.tmp.name)/'actions.sqlite',Mock(),Mock(),news=self.news,news_profiles=self.profiles)
    def tearDown(self):self.tmp.cleanup()
    def act(self,message,context=None):
        self.sequence+=1
        return self.agent.act('request-'+str(self.sequence)+'-fixture-etf',message,context or {})
    def test_explicit_code_and_index_name_override_other_etf_context(self):
        value=self.act('生成510300的今日日报',{'etf_symbol':'159995.SZ','sector_id':'semiconductor'})
        self.assertEqual(value['status'],'queued');self.news.start.assert_called_with('etf-510300-sh',value['request_id'])
        value=self.act('生成沪深300日报');self.assertEqual(value['status'],'queued')
        self.assertEqual(self.news.start.call_args.args[0],'etf-510300-sh')
    def test_current_etf_uses_full_symbol_and_no_context_does_not_choose_first(self):
        self.assertEqual(self.act('生成我的ETF日报')['status'],'needs_input');self.news.start.assert_not_called()
        value=self.act('更新我的ETF新闻',{'etf_symbol':'510300.SH','sector_id':'semiconductor'})
        self.assertEqual(value['status'],'queued');self.assertEqual(self.news.start.call_args.args[0],'etf-510300-sh')
    def test_code_plus_different_explicit_etf_name_never_starts_a_paid_job(self):
        for message in ['分别生成半导体ETF和510300ETF日报','生成半导体ETF和510300ETF的日报',
                        '生成159995ETF和沪深300ETF日报','生成沪深300ETF与芯片ETF的日报',
                        '生成医药ETF和510300ETF日报','生成医药和510300ETF日报',
                        '分别生成医药ETF以及510300ETF日报','分别生成医药ETF跟510300ETF日报',
                        '分别给医药ETF、还有510300ETF生成日报']:
            with self.subTest(message=message):self.assertEqual(self.act(message)['status'],'needs_input')
        self.news.start.assert_not_called();self.assertEqual(self.profiles.prepared,[])
    def test_code_with_its_own_ambiguous_sector_name_is_one_target(self):
        self.profiles.items.append(profile('512760.SH','芯片ETF国泰',['半导体','芯片']))
        value=self.act('生成159995半导体ETF的今日日报')
        self.assertEqual(value['status'],'queued');self.assertEqual(self.news.start.call_args.args[0],'semiconductor')
    def test_unwatched_name_or_code_never_uses_selected_semiconductor(self):
        self.assertEqual(self.act('生成医药ETF日报',{'sector_id':'semiconductor'})['status'],'needs_input')
        self.assertEqual(self.act('生成512980日报',{'etf_symbol':'159995.SZ'})['status'],'needs_input')
        self.news.start.assert_not_called()
    def test_ambiguous_theme_requires_code_without_matching_current_etf(self):
        self.profiles.items.append(profile('512760.SH','芯片ETF国泰',['半导体','芯片']))
        self.assertEqual(self.act('生成半导体日报')['status'],'needs_input');self.news.start.assert_not_called()
    def test_preparation_and_failed_basis_never_start_paid_news(self):
        self.profiles.items[1]['status']='needs_preparation'
        value=self.act('生成510300日报');self.assertEqual(value['status'],'needs_input')
        self.assertEqual(self.profiles.prepared,['510300.SH']);self.news.start.assert_not_called()
    def test_missing_model_configuration_does_not_prepare_sources(self):
        self.news.configuration.return_value={'configured':False,'missing':['DEEPSEEK_API_KEY']}
        self.profiles.items[1]['status']='needs_preparation'
        value=self.act('生成510300日报')
        self.assertEqual(value['status'],'needs_configuration');self.assertEqual(self.profiles.prepared,[])
        self.news.start.assert_not_called()
    def test_scope_freezes_exact_generic_profile_queries_and_prior_for_same_etf(self):
        brief=Mock();brief.latest.return_value=None
        scope=build_sector_scope(Path(self.tmp.name),'etf-510300-sh',Mock(),Mock(),brief,
            clock=lambda:'2026-10-19T13:00:00+08:00',profiles=self.profiles)
        self.assertEqual(scope['news_profile'],frozen_news_profile(self.profiles.get('510300.SH')))
        self.assertEqual(scope['etf_tickers'],['510300.SH']);self.assertEqual(scope['theme_terms'],['沪深300'])
        self.assertNotIn('半导体',str(scope));brief.latest.assert_called_once_with('etf-510300-sh','2026-10-19')
        self.assertTrue(all(len(seed['query'])<=128 for seed in scope['query_seeds']))

if __name__=='__main__':unittest.main()
