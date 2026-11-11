from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import Mock
import unittest
from backend.product.agent_actions import AgentActions,parse_workspace_action

class AgentNewsActionsTests(unittest.TestCase):
    def test_explicit_commands_recognized_without_fee_questions(self):
        for text in ['生成半导体ETF今天的资讯日报','帮我搜索159995今天的政策和公司资讯并生成日报','生成一份今天半导体新闻','/news 半导体','更新我的ETF新闻']:
            with self.subTest(text=text):self.assertEqual(parse_workspace_action(text)['action'],'sector_news_generate')
        for text in ['生成半导体ETF日报需要收费吗？','怎么生成半导体日报','介绍半导体日报功能']:
            with self.subTest(text=text):self.assertIsNone(parse_workspace_action(text))
    def test_unsupported_targets_multi_etfs_and_negation_never_fall_back_to_current_sector(self):
        for text in ['请生成159995与510300的日报','生成半导体和医药ETF日报','不要生成半导体日报']:
            with self.subTest(text=text):self.assertEqual(parse_workspace_action(text)['action'],'clarify')
        for text in ['生成医药ETF今天日报','生成沪深300日报','生成量子通信ETF日报']:
            with self.subTest(text=text):self.assertEqual(parse_workspace_action(text)['action'],'sector_news_generate')
    def test_action_uses_exact_user_sector_and_replays_once(self):
        with TemporaryDirectory()as tmp:
            news=Mock();news.start.return_value={'job_id':'news-job-'+'a'*32,'status':'queued','stage':'queued','message':'任务已提交'}
            agent=AgentActions(Path(tmp)/'actions.sqlite',Mock(),Mock(),news=news)
            args={'request_id':'request-news-once-01','message':'生成半导体日报','context':{'etf_symbol':'510300.SH'}}
            first=agent.act(**args);self.assertEqual(first,agent.act(**args));news.start.assert_called_once_with('semiconductor','request-news-once-01')
            other=agent.act('request-news-other-02','生成医药ETF日报',{'sector_id':'semiconductor'})
            self.assertEqual(other['status'],'needs_input');self.assertEqual(news.start.call_count,1)
            current=agent.act('request-news-current-3','更新我的ETF新闻',{'etf_symbol':'510300.SH','sector_id':'semiconductor'})
            self.assertEqual(current['status'],'needs_input');self.assertEqual(news.start.call_count,1)

if __name__=='__main__':unittest.main()
