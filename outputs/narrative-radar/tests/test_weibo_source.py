from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.adapters.weibo_source import publication,normalize_post,normalize_comment,flatten_mblogs,WeiboClient
from backend.adapters.xueqiu_source import XueqiuClient

REC={'captured_at':'2026-10-13T13:00:00+08:00','request_id':'request-001'}


def post():
    return {'id':'12345','text':'<p>芯片ETF159995下跌，不代表大家都恐慌。</p>',
            'created_at':'Tue Oct 13 04:00:00 +0000 2026','isLongText':False,
            'comments_count':None,'attitudes_count':2,'user':{'id':'22'}}


class WeiboTests(unittest.TestCase):
    def test_full_time_conversion_and_missing_year_not_guessed(self):
        self.assertEqual(publication('Tue Oct 13 04:00:00 +0000 2026')[0],'2026-10-13T12:00:00+08:00')
        for value in ('10-13 12:00','今天 12:00','2026-10-13',None):self.assertIsNone(publication(value)[0])

    def test_text_flag_time_and_na_counts(self):
        doc=normalize_post(post(),REC,'search')
        self.assertTrue(doc['quote_eligible'])
        self.assertEqual(doc['body'],'芯片ETF159995下跌，不代表大家都恐慌。')
        self.assertIsNone(doc['replies'])

    def test_missing_or_long_flag_not_promoted_to_full_body(self):
        for flag in (None,True,'false'):
            value=post();value['isLongText']=flag
            self.assertFalse(normalize_post(value,REC,'search')['body_complete'])

    def test_full_text_endpoint_preserves_version_content(self):
        value=post();value['isLongText']=True
        doc=normalize_post(value,REC,'extend','完整正文\n<p>第二段</p>')
        self.assertTrue(doc['body_complete'])
        self.assertEqual(doc['body'],'完整正文\n第二段')

    def test_future_time_is_not_quote_eligible(self):
        value=post();value['created_at']='Tue Oct 13 07:00:00 +0000 2026'
        self.assertFalse(normalize_post(value,REC,'search')['quote_eligible'])

    def test_repost_identity_not_collapsed_into_writer(self):
        value=post();value['retweeted_status']={'id':'67890','text':'原作者观点'}
        doc=normalize_post(value,REC,'search')
        self.assertEqual(doc['parent_post_id'],'67890')
        self.assertTrue(doc['embedded_repost_present'])
        self.assertNotIn('原作者观点',doc['body'])

    def test_comment_parent_time_and_unknown_completeness(self):
        value={'id':'88','text':'我有点担心','created_at':'Tue Oct 13 04:30:00 +0000 2026','user':{'id':'33'}}
        doc=normalize_comment(value,'12345',REC)
        self.assertEqual(doc['parent_post_id'],'12345')
        self.assertIsNotNone(doc['published_at'])
        self.assertFalse(doc['quote_eligible'])
        value['isLongText']=False
        self.assertTrue(normalize_comment(value,'12345',REC)['quote_eligible'])

    def test_missing_cards_not_treated_as_empty_panel(self):
        with self.assertRaises(ValueError):flatten_mblogs({'ok':1,'data':{}})
        self.assertEqual(flatten_mblogs({'data':{'cards':[]}}),[])

    def test_nested_search_cards_are_read_once(self):
        value={'data':{'cards':[{'card_group':[{'mblog':post()},{'card_type':1}]}]}}
        self.assertEqual(len(flatten_mblogs(value)),1)

    def test_sso_redirect_requires_refresh_and_does_not_forward_cookie(self):
        with tempfile.TemporaryDirectory() as folder:
            client=WeiboClient('private-cookie',Path(folder)/'raw')
            rec={'status':'redirect_not_followed','redirect_target_host':'passport.weibo.com','redirect_target_path':'/sso/signin'}
            with patch.object(XueqiuClient,'fetch',return_value=(None,rec)):
                data,result=client.search('159995')
            self.assertIsNone(data)
            self.assertEqual(result['status'],'auth_refresh_required')
            self.assertIn('m.weibo.cn',client.denied_hosts)
            self.assertNotIn('private-cookie',str(result))

    def test_credentials_are_bound_to_platform_whitelist(self):
        with tempfile.TemporaryDirectory() as folder:
            client=WeiboClient('private-cookie',Path(folder)/'raw')
            with self.assertRaises(ValueError):client.fetch('https://evil.example/steal')
            with self.assertRaises(ValueError):client.fetch('http://m.weibo.cn/api/container/getIndex')


if __name__=='__main__':unittest.main()
