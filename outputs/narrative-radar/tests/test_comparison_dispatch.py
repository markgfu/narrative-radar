"""In-process HTTP dispatch: exercises real handlers without a client socket."""
from io import BytesIO
import json
from urllib.error import HTTPError
from unittest.mock import Mock
import unittest
from tests.test_comparison_gateway import ComparisonGatewayTests as GatewayCases
import tests.test_study_gateway as gateway


class ComparisonDispatchTests(GatewayCases):
    def start_server(self):
        self.server=gateway.create_radar(gateway.ROOT,paths=self.paths,subscription_path=self.private/'feeds.sqlite')
        self.origin=f'http://127.0.0.1:{self.server.server_port}'

    def stop_server(self):
        self.server.server_close()

    def dispatch(self,path,fields=None,csrf=True):
        payload=b'' if fields is None else json.dumps(fields,ensure_ascii=False).encode('utf8')
        headers=[f"{'GET' if fields is None else 'POST'} {path} HTTP/1.1",f'Host: 127.0.0.1:{self.server.server_port}',f'Origin: {self.origin}','Connection: close','Content-Type: application/json',f'Content-Length: {len(payload)}']
        if csrf:headers.append('X-Narrative-CSRF: '+self.server.review_token)
        handler=self.server.RequestHandlerClass.__new__(self.server.RequestHandlerClass)
        handler.server=self.server;handler.client_address=('127.0.0.1',0);handler.connection=Mock()
        handler.rfile=BytesIO(('\r\n'.join(headers)+'\r\n\r\n').encode()+payload)
        handler.wfile=BytesIO();handler.handle_one_request()
        head,body=handler.wfile.getvalue().split(b'\r\n\r\n',1)
        status=int(head.split(b' ',2)[1])
        if status>=400:raise HTTPError(self.origin+path,status,'in-process handler',{},BytesIO(body))
        return body

    def post(self,route,fields,csrf=True):return json.loads(self.dispatch(route,fields,csrf))
    def test_assets_and_invalid_shapes(self):
        for route in ('/narrative-comparison.js','/narrative-insights.js','/narrative-comparison.css'):
            self.assertTrue(self.dispatch(route))
        with self.assertRaises(HTTPError):self.post('/api/comparison/view',{'id':'unknown','extra':1})
    def test_affect_roundtrip_is_separate_from_stance(self):
        watch=self.post('/api/tracking/create',{'title':'情绪接口工程测试','proposition':'AI带来变化','term_groups':[['人工智能','AI']],'cause':'AI','effect':'变化','symbols':[],'reason':'隔离工程测试'})['watch']
        id=watch['id'];self.post('/api/tracking/scan',{'id':id,'expected_revision':watch['revision']})
        before=self.post('/api/comparison/view',{'id':id})
        after=self.post('/api/comparison/affect',{'id':id,'scope':None,'window':None,'evidence_id':before['evidence'][0]['id'],'expected_token':before['token'],'status':'undetermined','references':[],'reason':'接口传输测试，不作语义判断'})
        self.assertNotEqual(before['token'],after['token'])
        self.assertEqual([p['counts'] for p in before['platforms']],[p['counts'] for p in after['platforms']])
        with self.assertRaises(HTTPError) as error:self.post('/api/comparison/affect',{},csrf=False)
        self.assertEqual(error.exception.code,403)

# The imported fixture class is not another test suite in this module.
del GatewayCases

if __name__=='__main__':unittest.main()
