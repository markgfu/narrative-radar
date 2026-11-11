"""Exact local service operations and ordinary feed isolation; no upstream calls."""
from pathlib import Path
import json
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from radar_server import create_radar

ROOT=Path(__file__).resolve().parents[1]
SAVED=ROOT/'.private-social/daily-development-20261014-v01'
PREFIX='/api/subscriptions/werss/'


@unittest.skipUnless(all((SAVED/p).is_file() for p in ('documents.jsonl','scope.json','knowledge.sqlite')), 'Existing development corpus required')
class WeRSSGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();private=Path(self.tmp.name)
        self.connector=Mock()
        for name in ('state','check','qr_start','qr_status','search','subscribe','read'):
            getattr(self.connector,name).return_value={'operation':name}
        self.connector.qr_image.return_value=b'\x89PNG\r\n\x1a\nsynthetic-test'
        paths=(private/'catalog.sqlite',SAVED/'documents.jsonl',SAVED/'scope.json',SAVED/'knowledge.sqlite')
        with patch('radar_server.WeRSS',return_value=self.connector):
            self.server=create_radar(ROOT,paths=paths,subscription_path=private/'subscriptions.sqlite')
        self.base=f'http://127.0.0.1:{self.server.server_port}'
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()

    def request(self,path,fields=None,*,csrf=True,origin=None):
        headers={'Origin':origin or self.base}
        if csrf:headers['X-Narrative-CSRF']=self.server.review_token
        data=None
        if fields is not None:
            data=json.dumps(fields).encode();headers['Content-Type']='application/json'
        try:
            with urlopen(Request(self.base+path,data=data,headers=headers),timeout=8) as r:
                return r.status,r.read(),dict(r.headers)
        except HTTPError as exc:
            try:return exc.code,exc.read(),dict(exc.headers)
            finally:exc.close()

    def test_exact_post_dispatch_and_state_does_not_check_connect_or_start_qr(self):
        cases=[('state',{},'state'),('check',{},'check'),('qr/start',{},'qr_start'),
               ('qr/status',{},'qr_status'),('search',{'query':'产业','offset':0},'search'),
               ('subscribe',{'search_id':'search-opaque','candidate_id':'candidate-opaque','tags':['产业'],
                            'use_brief':True,'use_narrative':False},'subscribe'),
               ('read',{'source_id':'source-opaque'},'read')]
        for route,fields,method in cases:
            with self.subTest(route=route):
                self.connector.reset_mock()
                self.assertEqual(self.request(PREFIX+route,fields)[0],200)
                getattr(self.connector,method).assert_called_once_with(**fields)
                self.assertEqual(len(self.connector.mock_calls),1)

    def test_mutating_gets_and_unknown_fields_cannot_dispatch(self):
        for route in ('state','check','qr/start','qr/status','search','subscribe','read'):
            self.assertEqual(self.request(PREFIX+route)[0],404)
            self.assertEqual(self.request(PREFIX+route,{'force':True})[0],400)
        self.assertEqual(self.connector.mock_calls,[])

    def test_csrf_and_origin_required_before_any_connector_call(self):
        for kwargs in ({'csrf':False},{'origin':'https://foreign.example'}):
            self.assertEqual(self.request(PREFIX+'check',{},**kwargs)[0],403)
            self.assertEqual(self.request(PREFIX+'qr/start',{},**kwargs)[0],403)
        self.assertEqual(self.connector.mock_calls,[])

    def test_qr_image_is_exact_cached_get_no_auth_or_generation(self):
        code,raw,headers=self.request(PREFIX+'qr/image')
        self.assertEqual(code,200);self.assertTrue(raw.startswith(b'\x89PNG'))
        self.assertEqual(headers['Content-Type'],'image/png')
        self.assertIn('no-store',headers['Cache-Control'])
        self.assertEqual(headers['Cross-Origin-Resource-Policy'],'same-origin')
        self.assertEqual(headers['X-Content-Type-Options'],'nosniff')
        self.connector.qr_image.assert_called_once_with()
        self.connector.qr_start.assert_not_called();self.connector.check.assert_not_called()
        self.assertEqual(self.request(PREFIX+'qr/image?url=http://127.0.0.1')[0],404)

    def test_local_guidance_and_unexpected_errors_do_not_expose_service_secrets(self):
        self.connector.check.side_effect=ValueError('公众号服务尚未运行，请先启动本机服务。')
        code,raw,_=self.request(PREFIX+'check',{})
        self.assertEqual(code,400);self.assertIn('请先启动',raw.decode())
        self.connector.check.side_effect=RuntimeError('FICTIONAL_PASSWORD_AND_TOKEN')
        code,raw,_=self.request(PREFIX+'check',{})
        self.assertEqual(code,400);self.assertNotIn(b'FICTIONAL_PASSWORD',raw)

    def test_existing_manual_read_uses_only_bound_connector_or_existing_feed_reader(self):
        # The shared manual/automatic claim now validates real saved sources;
        # synthetic IDs in a mocked listing cannot authorize a network read.
        w=self.server.subscriptions.add('本机公众号','wechat',None)['source_id']
        o=self.server.subscriptions.add('普通RSS','blog','https://example.com/feed')['source_id']
        with self.server.subscriptions.db() as db:
            source=self.server.subscriptions.source(db,w);source['acquisition_mode']='werss_service'
            db.execute('UPDATE sources SET payload=? WHERE id=?',(json.dumps(source),w))
        with patch.object(self.server.subscriptions,'refresh',return_value={'ordinary':True}) as ordinary:
            self.assertEqual(self.request('/api/subscriptions/refresh',{'source_id':w})[0],200)
            self.connector.read.assert_called_once_with(w);ordinary.assert_not_called()
            self.assertEqual(self.request('/api/subscriptions/refresh',{'source_id':o})[0],200)
            ordinary.assert_called_once_with(o)


if __name__=='__main__':unittest.main()
