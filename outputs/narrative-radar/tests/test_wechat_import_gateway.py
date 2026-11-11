"""Same-origin explicit preview/confirm dispatch; no real RSS requests."""
from pathlib import Path
from http.client import HTTPConnection
import json
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from radar_server import create_radar

ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / '.private-social/daily-development-20261014-v01'
PREFIX = '/api/subscriptions/wechat/'


@unittest.skipUnless(all((SAVED/p).is_file() for p in ('documents.jsonl','scope.json','knowledge.sqlite')), 'Existing development corpus required')
class WechatImportGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        private = Path(self.tmp.name)
        self.service = Mock()
        self.service.preview.return_value = {'preview_id':'preview-test','format':'opml','candidates':[]}
        self.service.confirm.return_value = {'sources':[],'imported_count':0,'reused_count':0}
        paths = (private/'catalog.sqlite', SAVED/'documents.jsonl', SAVED/'scope.json', SAVED/'knowledge.sqlite')
        with patch('radar_server.WechatImport', return_value=self.service):
            self.server = create_radar(ROOT, paths=paths, subscription_path=private/'subscriptions.sqlite')
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(); self.tmp.cleanup()

    def request(self, route, fields=None, *, csrf=True, origin=None):
        headers = {'Origin':origin or self.base}
        if csrf:
            headers['X-Narrative-CSRF'] = self.server.review_token
        data = None
        if fields is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(fields).encode()
        request = Request(self.base+route, data=data, headers=headers)
        try:
            with urlopen(request, timeout=8) as response:
                return response.status, response.read()
        except HTTPError as error:
            try:
                return error.code,error.read()
            finally:
                error.close()

    def test_exact_preview_and_confirm_are_separate_and_no_reads_or_confirm_on_get(self):
        self.assertEqual(self.request(PREFIX+'preview')[0],404)
        self.assertEqual(self.request(PREFIX+'confirm')[0],404)
        url = {'mode':'url','url':'https://example.com/feed.rss'}
        self.assertEqual(self.request(PREFIX+'preview',url)[0],200)
        self.service.preview.assert_called_once_with(**url)
        self.service.confirm.assert_not_called()
        self.service.reset_mock()
        fields = {'preview_id':'preview-test','selections':[{'id':'selected','name':'公众号甲'}],
                  'tags':['产业'],'use_brief':True,'use_narrative':False}
        self.assertEqual(self.request(PREFIX+'confirm',fields)[0],200)
        self.service.confirm.assert_called_once_with(**fields)
        self.service.preview.assert_not_called()

    def test_untrusted_origin_and_unknown_fields_cannot_dispatch(self):
        cases = [('preview',{'mode':'file','xml_base64':'PHJzcy8+'}),
                 ('confirm',{'preview_id':'p','selections':[],'tags':[],'use_brief':True,'use_narrative':True})]
        for route,fields in cases:
            for kwargs in ({'csrf':False},{'origin':'https://example.invalid'}):
                try:
                    code,_=self.request(PREFIX+route,fields,**kwargs)
                except ConnectionError:
                    continue
                self.assertEqual(code,403)
            self.assertEqual(self.request(PREFIX+route,{**fields,'force':True})[0],400)
        self.assertEqual(self.request(PREFIX+'preview',{'mode':'file','url':'https://example.org'})[0],400)
        self.assertEqual(self.service.mock_calls,[])

    def test_upload_bound_supports_encoded_file_without_expanding_other_routes(self):
        payload={'mode':'file','xml_base64':'A'*100000}
        self.assertEqual(self.request(PREFIX+'preview',payload)[0],200)
        self.service.preview.assert_called_once_with(**payload)
        self.service.reset_mock()
        connection=HTTPConnection('127.0.0.1',self.server.server_port,timeout=8)
        connection.putrequest('POST',PREFIX+'preview')
        for key,value in {'Origin':self.base,'X-Narrative-CSRF':self.server.review_token,
                          'Content-Type':'application/json','Content-Length':'1500001'}.items():
            connection.putheader(key,value)
        connection.endheaders()
        try:
            response=connection.getresponse()
            self.assertEqual(response.status,400);response.read()
        finally:
            connection.close()
        self.assertEqual(self.service.mock_calls,[])

    def test_static_import_assets_are_explicit(self):
        for path in ('/wechat-import.js','/wechat-import.css'):
            code,body=self.request(path)
            self.assertEqual(code,200)
            self.assertGreater(len(body),20)
        self.assertEqual(self.request('/backend/subscriptions/wechat_import.py')[0],404)

    def test_local_guidance_survives_api_without_echoing_remote_errors(self):
        self.service.preview.side_effect=ValueError('这是单篇公众号文章链接。请使用公众号的 RSS 订阅链接。')
        code,body=self.request(PREFIX+'preview',{'mode':'url','url':'https://mp.weixin.qq.com/s/example'})
        self.assertEqual(code,400)
        self.assertIn('这是单篇公众号文章链接',json.loads(body)['error'])
        self.service.preview.side_effect=RuntimeError('https://example.org/feed?token=FICTIONAL_SECRET')
        code,body=self.request(PREFIX+'preview',{'mode':'url','url':'https://example.org/feed'})
        self.assertEqual(code,400)
        self.assertNotIn('FICTIONAL_SECRET',body.decode())


if __name__=='__main__':
    unittest.main()
