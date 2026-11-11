"""Same-origin, bounded single-source page check gateway; fully mocked intake."""
from pathlib import Path
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from radar_server import create_radar

ROOT=Path(__file__).resolve().parents[1]
SAVED=ROOT/'.private-social/daily-development-20261014-v01'


@unittest.skipUnless(all((SAVED/p).is_file() for p in ('documents.jsonl','scope.json','knowledge.sqlite')), 'Existing development corpus required')
class AutoCheckGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();private=Path(self.tmp.name)
        self.server=create_radar(ROOT,paths=(private/'catalog.sqlite',SAVED/'documents.jsonl',SAVED/'scope.json',SAVED/'knowledge.sqlite'),subscription_path=private/'subscriptions.sqlite')
        self.base=f'http://127.0.0.1:{self.server.server_port}'
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()

    def request(self,path,fields=None,*,csrf=True,origin=None,extra_headers=None):
        headers={'Origin':origin or self.base}
        if csrf:headers['X-Narrative-CSRF']=self.server.review_token
        headers.update(extra_headers or {})
        data=None
        if fields is not None:
            data=json.dumps(fields).encode();headers['Content-Type']='application/json'
        try:
            with urlopen(Request(self.base+path,data=data,headers=headers),timeout=8) as r:
                return r.status,r.read()
        except HTTPError as exc:
            try:return exc.code,exc.read()
            finally:exc.close()

    def test_exact_empty_state_and_single_id_check(self):
        with patch.object(self.server.subscription_autocheck,'state',return_value={'sources':[]}) as state, \
                patch.object(self.server.subscription_autocheck,'check',return_value={'status':'cooldown'}) as check:
            self.assertEqual(self.request('/api/subscriptions/auto-status',{})[0],200)
            state.assert_called_once_with();check.assert_not_called()
            self.assertEqual(self.request('/api/subscriptions/auto-check',{'source_id':'opaque'})[0],200)
            check.assert_called_once_with('opaque')

    def test_gets_unknown_fields_multi_ids_and_url_injection_never_dispatch(self):
        with patch.object(self.server.subscription_autocheck,'state') as state,patch.object(self.server.subscription_autocheck,'check') as check:
            for path in ('/api/subscriptions/auto-status','/api/subscriptions/auto-check'):
                self.assertEqual(self.request(path)[0],404)
                self.assertEqual(self.request(path,{'force':True})[0],400)
            for fields in ({'source_id':'x','url':'https://example.com'}, {'source_ids':['x','y']}, {'source_id':'x','force':True}):
                self.assertEqual(self.request('/api/subscriptions/auto-check',fields)[0],400)
            state.assert_not_called();check.assert_not_called()

    def test_csrf_origin_and_loopback_host_required_before_any_check(self):
        with patch.object(self.server.subscription_autocheck,'state') as state,patch.object(self.server.subscription_autocheck,'check') as check:
            for kwargs in ({'csrf':False}, {'origin':'https://foreign.example'}, {'extra_headers':{'Host':'localhost'}}):
                self.assertEqual(self.request('/api/subscriptions/auto-status',{},**kwargs)[0],403)
                self.assertEqual(self.request('/api/subscriptions/auto-check',{'source_id':'x'},**kwargs)[0],403)
            state.assert_not_called();check.assert_not_called()

    def test_real_readonly_status_and_missing_source_do_not_contact_network(self):
        self.server.subscriptions.add('测试RSS','blog','https://example.com/feed?secret=PRIVATE')
        with patch.object(self.server.subscriptions,'refresh',side_effect=AssertionError('no intake')) as refresh:
            code,body=self.request('/api/subscriptions/auto-status',{})
            self.assertEqual(code,200)
            self.assertNotIn(b'PRIVATE',body)
            self.assertTrue(json.loads(body)['sources'][0]['due'])
            self.assertEqual(self.request('/api/subscriptions/auto-check',{'source_id':'missing'})[0],400)
            self.assertEqual(self.request('/api/subscriptions/auto-check',{'source_id':['invalid']})[0],400)
            refresh.assert_not_called()

    def test_unexpected_check_errors_do_not_expose_private_provider_text(self):
        with patch.object(self.server.subscription_autocheck,'check',side_effect=RuntimeError('PRIVATE_COOKIE_FEED_URL')):
            code,body=self.request('/api/subscriptions/auto-check',{'source_id':'x'})
            self.assertEqual(code,400);self.assertNotIn(b'PRIVATE',body)


if __name__=='__main__':unittest.main()
