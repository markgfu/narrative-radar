from contextlib import closing
import http.client,json
from pathlib import Path
import tempfile,threading,time,unittest
from guest_model_relay import create_relay,Budget

class GuestRelayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name);self.calls=[]
        def transport(method,path,body):
            self.calls.append((method,path,json.loads(body)if body else None))
            return 200,{'Content-Type':'application/json'},b'{"ok":true}'
        self.server=create_relay(self.path,0,api_key='never-forwarded-test-key',transport=transport)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.token=(self.path/'relay-token.txt').read_text()
    def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def request(self,path,body=None,auth=True,method=None,host=None):
        raw=json.dumps(body).encode()if body is not None else None
        headers={'Content-Type':'application/json'}
        if auth:headers['Authorization']='Bearer '+self.token
        if host:headers['Host']=host
        with closing(http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5))as connection:
            connection.request(method or('POST'if body is not None else 'GET'),path,raw,headers)
            response=connection.getresponse();return response.status,json.loads(response.read())
    def test_auth_host_and_endpoint_do_not_reserve_or_forward(self):
        for args in [('/models',None,False),('/arbitrary',{}),('/chat/completions',{'model':'other'})]:
            status,_=self.request(*args);self.assertGreaterEqual(status,400)
        self.assertEqual(self.request('/models',host='foreign.invalid')[0],401)
        self.assertEqual(self.calls,[]);self.assertEqual(self.server.budget.view()['model_used'],0)
    def test_models_is_free_and_output_token_bound_is_host_owned(self):
        self.assertEqual(self.request('/models')[0],200)
        self.assertEqual(self.request('/chat/completions',{'model':'deepseek-flash','max_tokens':30000,'messages':[]})[0],200)
        self.assertEqual(self.calls[-1][2]['max_tokens'],6500)
        self.assertEqual(self.server.budget.view()['model_used'],1)
    def test_actual_request_budget_survives_new_instances_and_blocks_21st(self):
        for _ in range(20):self.assertEqual(self.request('/chat/completions',{'model':'deepseek-flash','messages':[]})[0],200)
        self.assertEqual(self.request('/chat/completions',{'model':'deepseek-flash'})[0],429)
        self.assertEqual(len(self.calls),20)
        persisted=Budget(self.path/'relay-budget.json');self.assertEqual(persisted.view()['model_used'],20)
    def test_tools_have_separate_hard_limit_and_no_key_in_state(self):
        self.server.budget.state['tool_limit']=1;self.server.budget.save()
        self.assertEqual(self.request('/v1/tools/search',{'q':'ETF'})[0],200)
        self.assertEqual(self.request('/v1/tools/fetch',{'url':'https://example.org'})[0],429)
        state=(self.path/'relay-budget.json').read_text();self.assertNotIn(self.token,state);self.assertNotIn('never-forwarded-test-key',state)
    def test_expiration_blocks_before_network(self):
        self.server.budget.state['expires_at']=time.time()-1
        self.assertEqual(self.request('/chat/completions',{'model':'deepseek-flash'})[0],403)
        self.assertEqual(self.request('/models')[0],403);self.assertEqual(self.calls,[])
    def test_atomic_reservation_cannot_exceed_global_limit(self):
        budget=self.server.budget;threads=[];accepted=[]
        def attempt():
            try:accepted.append(budget.reserve('model',b'{}'))
            except OverflowError:pass
        for _ in range(30):threads.append(threading.Thread(target=attempt))
        for worker in threads:worker.start()
        for worker in threads:worker.join()
        self.assertEqual(len(accepted),20);self.assertEqual(budget.view()['model_used'],20)

if __name__=='__main__':unittest.main()
