import asyncio
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import importlib.util

from backend.adapters.x_twscrape import normalize, extract, settings
from backend.adapters.x_twscrape_runtime import Guard, GuardedClient, StopAcquisition, one_timeline_response
try:
    import httpx
except ImportError:
    httpx=None

STAMP = '2026-10-13T20:00:00+08:00'
URL = 'https://x.com/i/api/graphql/example/TweetDetail'


def tweet(**kw):
    return {'__typename':'Tweet','rest_id':'100','legacy':{'full_text':'RT @source: 原文…','created_at':'Tue Apr 07 09:50:35 +0000 2026',**kw},
            'core':{'user_results':{'result':{'__typename':'User','rest_id':'200','core':{'screen_name':'writer'}}}}}


class RawTests(unittest.TestCase):
    def test_missing_metrics_and_conversation_are_unknown(self):
        r = normalize(tweet(),STAMP,'/data')
        self.assertIsNone(r['likes']); self.assertIsNone(r['conversation_id'])
        self.assertEqual(r['body'],'RT @source: 原文…')
        self.assertEqual(r['published_at'],'2026-04-07T09:50:35+00:00')

    def test_longtext_preserved_exactly(self):
        t = tweet(); t['note_tweet'] = {'note_tweet_results':{'result':{'text':'完整\n原文 https://t.co/example'}}}
        r = normalize(t,STAMP,'/data')
        self.assertEqual(r['body'],'完整\n原文 https://t.co/example')
        self.assertFalse(r['body_complete']); self.assertFalse(r['quote_eligible'])

    def test_parent_and_edit_history_separate(self):
        t = tweet(in_reply_to_status_id_str='90', conversation_id_str='80', favorite_count=0)
        t['edit_control'] = {'edit_tweet_ids':['99','100']}
        r = normalize(t,STAMP,'/data')
        self.assertEqual(r['in_reply_to_status_id'],'90'); self.assertEqual(r['conversation_id'],'80')
        self.assertEqual(r['likes'],0); self.assertIsNone(r['edited_at']); self.assertIsNone(r['original_publication_at'])

    def test_embedded_quotes_do_not_become_primary(self):
        t = tweet(); embedded = tweet(); embedded['rest_id'] = '101'
        t['quoted_status_result'] = {'result':embedded}
        rows, bad = extract({'data':[t,t]},STAMP)
        self.assertEqual(bad,0); self.assertEqual(len(rows),2)
        self.assertFalse(rows[0]['embedded_reference']); self.assertTrue(rows[1]['embedded_reference'])

    def test_missing_and_future_date_not_inferred(self):
        for raw in (None,'Tue Apr 07 09:50:35 +0000 2027'):
            self.assertIsNone(normalize(tweet(created_at=raw),STAMP,'')['published_at'])

    def test_invalid_config_never_discloses_values(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'c.json'; p.write_text('{secret invalid',encoding='utf8')
            with self.assertRaises(ValueError) as cm: settings(p)
            self.assertNotIn('secret',str(cm.exception))


@unittest.skipUnless(httpx is not None and importlib.util.find_spec('twscrape') is not None,'Run SDK/transport checks in isolated .venv-x')
class GuardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.guard = Guard(Path(self.tmp.name),2)
        self.clients = []

    async def asyncTearDown(self):
        for c in self.clients: await c.aclose()
        self.tmp.cleanup()

    def client(self, handler, cookies=None, headers=None):
        c=GuardedClient(self.guard,headers or {},cookies or {},httpx.MockTransport(handler));self.clients.append(c)
        return c

    async def test_401_403_429_redirect_stop_before_sdk_retry(self):
        for status in (401,403,429,302):
            self.guard = Guard(Path(self.tmp.name),2); sent=[]
            c=self.client(lambda req:(sent.append(req) or httpx.Response(status,json={'errors':[{'code':32}]})))
            with self.assertRaises(StopAcquisition): await c.get(URL)
            with self.assertRaises(StopAcquisition): await c.get(URL)
            self.assertEqual(len(sent),1)

    async def test_non_GET_and_unknown_host_have_zero_requests(self):
        for method,url in [('POST',URL),('GET','https://example.com/x'),('GET','https://x.com/x/migrate')]:
            self.guard=Guard(Path(self.tmp.name),2);sent=[]
            c=self.client(lambda req:(sent.append(req) or httpx.Response(200,json={})))
            with self.assertRaises(StopAcquisition): await c.request(method,url)
            self.assertFalse(sent)

    async def test_budget_no_retry(self):
        sent=[];c=self.client(lambda req:(sent.append(req) or httpx.Response(200,json={'data':{}})))
        await c.get(URL);await c.get(URL)
        with self.assertRaises(StopAcquisition): await c.get(URL)
        self.assertEqual(len(sent),2)

    async def test_compressed_response_not_decompressed_twice(self):
        c=self.client(lambda req:httpx.Response(200,headers={'content-encoding':'gzip'},content=gzip.compress(b'<html>synthetic</html>')))
        r=await c.get('https://x.com/tesla')
        self.assertEqual(r.text,'<html>synthetic</html>')
        self.assertEqual(self.guard.requests[0]['http_status'],200)

    async def test_static_assets_receive_no_account_credentials(self):
        sent=[]
        c=self.client(lambda req:(sent.append(req) or httpx.Response(200,text='script')),cookies={'auth_token':'synthetic','ct0':'synthetic'},headers={'authorization':'synthetic','x-csrf-token':'synthetic'})
        await c.get('https://abs.twimg.com/x-web/test.js')
        for k in ('cookie','authorization','x-csrf-token'):self.assertNotIn(k,sent[0].headers)

    async def test_errors_and_remaining_zero_stop(self):
        for payload,headers in [({'errors':[{'code':88}]},{}),({'data':{}},{'x-rate-limit-remaining':'0'})]:
            self.guard=Guard(Path(self.tmp.name),2)
            c=self.client(lambda req:httpx.Response(200,json=payload,headers=headers))
            with self.assertRaises(StopAcquisition): await c.get(URL)
            self.assertEqual(len(self.guard.payloads),1)

    async def test_network_error_no_retry(self):
        sent=[]
        def handler(req):sent.append(req);raise httpx.ConnectError('synthetic secret',request=req)
        c=self.client(handler)
        with self.assertRaises(StopAcquisition) as cm: await c.get(URL)
        self.assertEqual(cm.exception.reason,'transport_error_no_retry');self.assertEqual(len(sent),1)
        self.assertNotIn('secret',json.dumps(self.guard.requests))

    async def test_actual_installed_sdk_no_retry_on_denial(self):
        from twscrape import API
        from twscrape.logger import logger
        logger.remove()
        import twscrape.account as account
        import twscrape.queue_client as queue
        sent=[]
        c=self.client(lambda req:(sent.append(req) or httpx.Response(403,json={'errors':[{'code':326}]})))
        class Signer:
            def calc(self,*args):return 'synthetic'
        async def signer(*args,**kwargs):return Signer()
        with patch.object(account,'_make_http_client',lambda **kwargs:c),patch.object(queue.XClIdGenStore,'get',signer):
            api=API(str(Path(self.tmp.name)/'accounts.db'),raise_when_no_account=True)
            await api.pool.add_account_cookies('owner','auth_token=synthetic; ct0=synthetic')
            with self.assertRaises(StopAcquisition):await api.tweet_details_raw(100)
        self.assertEqual(len(sent),1)

    async def test_fixed_collection_fetches_one_empty_timeline_response(self):
        from twscrape import API
        from twscrape.logger import logger
        logger.remove()
        import twscrape.account as account
        import twscrape.queue_client as queue
        sent=[];data={'data':{'timeline':{'instructions':[{'entries':[{'entryId':'cursor-bottom','content':{'entryType':'TimelineTimelineCursor','value':'another-page'}}]}]}}}
        c=self.client(lambda req:(sent.append(req) or httpx.Response(200,json=data)))
        class Signer:
            def calc(self,*args):return 'synthetic'
        async def signer(*args,**kwargs):return Signer()
        with patch.object(account,'_make_http_client',lambda **kwargs:c),patch.object(queue.XClIdGenStore,'get',signer):
            api=API(str(Path(self.tmp.name)/'single-page.db'),raise_when_no_account=True)
            await api.pool.add_account_cookies('owner','auth_token=synthetic; ct0=synthetic')
            rep=await one_timeline_response(api,'SearchTimeline',{'rawQuery':'159995','count':10,'product':'Latest'})
        self.assertEqual(rep.json(),data);self.assertEqual(len(sent),1)


if __name__ == '__main__':unittest.main()
