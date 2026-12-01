"""Bounded local gateway tests; never contact a source, model or owner workspace."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import urlencode

from guest_share_server import (GuestGateway, create_guest_server, initialize_state, atomic_json,
                                GET_API, POST_API, MODEL_STARTS, is_model_start)


class GuestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.directory = Path(self.tmp.name)
        self.now = [1800000000.0]
        self.server = create_guest_server(self.directory, port=0, clock=lambda:self.now[0],
                                         provider_status=lambda:{'model_requests_remaining':19, 'api_key':'never public'})
        self.requests = []
        def upstream(path, body=None, **kwargs):
            self.requests.append((path, body))
            if path=='/api/agent/news-preflight':
                return 200,'application/json; charset=utf-8',b'{"will_start_model":true}'
            if path == '/':
                self.server.upstream_token = 'upstream-private-token-1234567890'
                return 200, 'text/html; charset=utf-8', b'<head><meta name="radar-token" content="upstream-private-token-1234567890"></head><body>demo</body>'
            return 200, 'application/json; charset=utf-8', json.dumps({'ok':True,'job_id':'job-test','status':'running'}).encode()
        self.server.fetch_upstream = upstream
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host = '127.0.0.1:'+str(self.server.server_port)
        self.origin = 'http://'+self.host
        self.cookie = None
        self.csrf = None

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def request(self, method='GET', path='/', body=None, headers=None):
        headers = {'Host':self.host, **(headers or {})}
        if self.cookie and 'Cookie' not in headers:
            headers['Cookie'] = self.cookie
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    def login(self, *, headers=None, code=None):
        body = urlencode({'csrf':self.server.state['login_csrf'],
                          'code':self.server.state['access_code'] if code is None else code})
        response = self.request('POST', '/guest/login', body, {'Origin':self.origin,
                                  'Content-Type':'application/x-www-form-urlencoded', **(headers or {})})
        if response[0] == 303:
            self.cookie = response[1]['Set-Cookie'].split(';')[0]
            token = self.cookie.split('=',1)[1]
            from hashlib import sha256
            self.csrf = self.server.state['sessions'][sha256(token.encode()).hexdigest()]['csrf']
        return response

    def post(self, path, value, **headers):
        return self.request('POST', path, json.dumps(value), {'Origin':self.origin,
                                'Content-Type':'application/json','X-Narrative-CSRF':self.csrf or '', **headers})

    def test_no_unauthenticated_upstream_or_assets(self):
        self.assertIn('访问码'.encode(), self.request()[2])
        for path in ('/radar.js','/api/etf/state','/guest/status','/.private-share/gateway-state.json'):
            self.assertEqual(self.request(path=path)[0], 401)
        self.assertFalse(self.requests)

    def test_login_cookie_csrf_and_html_token_replacement(self):
        self.assertEqual(self.request()[1]['Referrer-Policy'],'same-origin')
        rejected = self.login(headers={'Origin':'null'})
        self.assertEqual(rejected[0],403)
        status, headers, _ = self.login()
        self.assertEqual(status,303)
        self.assertIn('HttpOnly',headers['Set-Cookie'])
        self.assertIn('SameSite=Lax',headers['Set-Cookie'])
        page=self.request()[2].decode()
        self.assertIn(self.csrf,page)
        self.assertNotIn('upstream-private-token',page)
        self.assertLess(page.index('/guest-share.js'), page.index('radar-token'))
        self.assertEqual(self.post('/api/notes/create', {})[0],200)
        self.assertEqual(self.post('/api/notes/create', {}, **{'X-Narrative-CSRF':'wrong'})[0],403)
        self.assertEqual(self.post('/api/notes/create', {}, Origin='https://evil.invalid')[0],403)

    def test_exact_hosts_and_secure_public_session_cookie(self):
        atomic_json(self.directory/'public-origin.json',{'public_origin':'https://quiet-green-demo.trycloudflare.com'})
        self.assertEqual(self.request(headers={'Host':'evil.trycloudflare.com'})[0],403)
        response=self.login(headers={'Host':'quiet-green-demo.trycloudflare.com','Origin':'https://quiet-green-demo.trycloudflare.com'})
        self.assertEqual(response[0],303)
        self.assertIn('; Secure',response[1]['Set-Cookie'])
        self.assertEqual(self.request(headers={'X-Forwarded-Host':'evil.invalid','Forwarded':'host=evil.invalid'})[0],200)
        atomic_json(self.directory/'public-origin.json',{'public_origin':'https://*.trycloudflare.com'})
        self.assertIsNone(self.server.public_origin())

    def test_traversal_arbitrary_proxy_and_secret_files_blocked(self):
        self.login()
        for path in ('/../.env','/%2e%2e/.env','/radar.js?file=.env','//evil.invalid/','http://evil.invalid/',
                     '/.private-social/test','/radar.html','/api/etf/state?x=1','/api/unknown'):
            self.assertEqual(self.request(path=path)[0],403,path)
        self.assertEqual(self.post('/api/unknown',{})[0],403)
        self.assertEqual(self.post('/api/sector-news/online/start?x=1',{})[0],403)
        self.assertEqual(self.request(path='/api/sector-news/online/status?sector_id=semiconductor')[0],200)
        self.assertEqual(self.request(path='/api/sector-news/online/status?sector_id=a&sector_id=b')[0],403)

    def test_free_crud_never_cached_or_charged(self):
        self.login()
        for _ in range(4):
            self.assertEqual(self.post('/api/notes/create',{'text':'same'})[0],200)
        self.assertEqual(len(self.requests),4)
        result=json.loads(self.request(path='/guest/status')[2])
        self.assertEqual(result['session_remaining'],3)
        self.assertEqual(result['model_requests_remaining'],19)
        self.assertNotIn('api_key',result)
        self.assertIsInstance(result['expires_at'],str)

    def test_model_requests_idempotence_and_per_session_quota(self):
        self.login()
        for number in range(3):
            value={'request_id':'request-00000000'+str(number),'question':'hello'+str(number)}
            self.assertEqual(self.post('/api/chat/run',value)[0],200)
            self.assertEqual(self.post('/api/chat/run',value)[0],200)
        self.assertEqual(len(self.requests),3)
        self.assertEqual(self.post('/api/chat/run',{'question':'fourth'})[0],429)
        self.assertEqual(self.post('/api/chat/run',{'request_id':'request-000000000','question':'changed'})[0],409)
        persisted=json.loads((self.directory/'gateway-state.json').read_text())
        self.assertEqual(persisted['task_count'],3)

    def test_agent_news_parser_uses_same_quota(self):
        self.login()
        value={'request_id':'agent-request-00001','message':'生成510300今日日报','context':{}}
        self.assertTrue(is_model_start('/api/agent/act',value))
        self.assertFalse(is_model_start('/api/agent/act',{'message':'记录线索：公司使用AI降低成本'}))
        self.post('/api/agent/act',value)
        self.assertEqual(self.server.state['task_count'],1)
        for route in MODEL_STARTS:
            self.assertTrue(is_model_start(route,{}))

    def test_global_quota_bounds_new_sessions(self):
        self.login()
        self.server.state['task_count']=20
        self.assertEqual(self.post('/api/notes/extract',{'note_id':'n'})[0],429)
        self.assertEqual(self.post('/api/knowledge/list',{})[0],200)

    def test_error_does_not_retry_or_refund_model_submission(self):
        self.login()
        def failing(*args,**kwargs):
            self.requests.append(args)
            raise TimeoutError()
        self.server.fetch_upstream=failing
        value={'question':'hello'}
        self.assertEqual(self.post('/api/chat/run',value)[0],502)
        self.assertEqual(self.post('/api/chat/run',value)[0],409)
        self.assertEqual(len(self.requests),1)
        self.assertEqual(self.server.state['task_count'],1)

    def test_news_setup_race_releases_one_reservation_and_caches_free_rejection(self):
        self.login()
        session = next(iter(self.server.state['sessions'].values()))
        settings_hash = 'a' * 64
        for number, code in enumerate(('news_setup_required', 'news_setup_changed')):
            with self.subTest(code=code):
                rejection = {'error':'清单刚刚改变，请重新确认。', 'code':code, 'task_started':False}
                def upstream(path, body=None, **kwargs):
                    self.requests.append((path, body))
                    if path.startswith('/api/sector-news/settings?'):
                        return 200, 'application/json', json.dumps({'settings':{
                            'configured':True, 'settings_hash':settings_hash}}).encode()
                    self.assertEqual(path, '/api/sector-news/online/start')
                    # The preflight passed, and the exact reservation exists
                    # before the settings change is reported by the upstream.
                    self.assertEqual(self.server.state['task_count'], 1)
                    self.assertEqual(session['task_count'], 1)
                    return 409, 'application/json; charset=utf-8', json.dumps(rejection).encode()
                self.server.fetch_upstream = upstream
                value = {'sector_id':'semiconductor', 'request_id':'news-race-request-'+str(number),
                         'settings_hash':settings_hash}
                first = self.post('/api/sector-news/online/start', value)
                self.assertEqual(first[0], 409)
                self.assertEqual(json.loads(first[2]), rejection)
                self.assertEqual(self.server.state['task_count'], 0)
                self.assertEqual(session['task_count'], 0)
                count = len(self.requests)
                for _ in range(2):
                    replay = self.post('/api/sector-news/online/start', value)
                    self.assertEqual(replay[0], 409)
                    self.assertEqual(json.loads(replay[2]), rejection)
                self.assertEqual(len(self.requests), count)
                self.assertEqual(self.server.state['task_count'], 0)
                changed = {**value, 'settings_hash':'b' * 64}
                self.assertEqual(self.post('/api/sector-news/online/start', changed)[0], 409)
                self.assertEqual(len(self.requests), count)
        persisted = json.loads((self.directory/'gateway-state.json').read_text())
        self.assertEqual(persisted['task_count'], 0)
        self.assertEqual(next(iter(persisted['sessions'].values()))['task_count'], 0)
        self.assertEqual(len(persisted['tasks']), 2)
        self.assertTrue(all(task['status']=='not_started' and task['reservation_released'] is True
                            for task in persisted['tasks'].values()))
        other = create_guest_server(self.directory, port=0, clock=lambda:self.now[0])
        try:
            self.assertEqual(other.state['task_count'], 0)
            self.assertTrue(all(task['status']=='not_started' and task.get('response')
                                for task in other.state['tasks'].values()))
        finally:
            other.server_close()

    def test_news_rejection_refund_requires_exact_status_json_code_and_false_boolean(self):
        self.login()
        settings_hash = 'a' * 64
        result = {'code':'news_setup_changed', 'task_started':False}
        cases = [
            (400, 'application/json', result),
            (200, 'application/json', result),
            (409, 'application/json', {'code':'unknown', 'task_started':False}),
            (409, 'application/json', {'code':'news_setup_changed'}),
            (409, 'application/json', {'code':'news_setup_changed', 'task_started':True}),
            (409, 'application/json', {'code':'news_setup_changed', 'task_started':0}),
            (409, 'application/json', {'code':'news_setup_changed', 'task_started':'false'}),
            (409, 'application/json', [result]),
            (409, 'text/plain', result),
            (409, 'application/problem+json', result),
        ]
        for index, (status, content_type, response) in enumerate(cases):
            with self.subTest(index=index):
                # Each case has a fresh local quota; no real provider is used.
                with self.server.lock:
                    self.server.state['tasks'].clear()
                    self.server.state['task_count'] = 0
                    next(iter(self.server.state['sessions'].values()))['task_count'] = 0
                def upstream(path, body=None, **kwargs):
                    self.requests.append((path, body))
                    if path.startswith('/api/sector-news/settings?'):
                        return 200, 'application/json', json.dumps({'settings':{
                            'configured':True, 'settings_hash':settings_hash}}).encode()
                    return status, content_type, json.dumps(response).encode()
                self.server.fetch_upstream = upstream
                value = {'sector_id':'semiconductor', 'request_id':'news-no-refund-'+str(index),
                         'settings_hash':settings_hash}
                self.assertEqual(self.post('/api/sector-news/online/start', value)[0], status)
                self.assertEqual(self.server.state['task_count'], 1)
                self.assertEqual(next(iter(self.server.state['sessions'].values()))['task_count'], 1)
                self.assertFalse(next(iter(self.server.state['tasks'].values())).get('reservation_released'))
                count = len(self.requests)
                self.post('/api/sector-news/online/start', value)
                self.assertEqual(len(self.requests), count)
                self.assertEqual(self.server.state['task_count'], 1)

    def test_news_uncertain_outcome_and_agent_local_result_do_not_refund(self):
        self.login()
        settings_hash = 'a' * 64
        def upstream(path, body=None, **kwargs):
            self.requests.append((path, body))
            if path.startswith('/api/sector-news/settings?'):
                return 200, 'application/json', json.dumps({'settings':{
                    'configured':True, 'settings_hash':settings_hash}}).encode()
            if path == '/api/agent/news-preflight':
                return 200, 'application/json', b'{"will_start_model":true}'
            if path == '/api/agent/act':
                return 200, 'application/json', b'{"model_started":false}'
            if path == '/api/chat/run':
                return 409, 'application/json', b'{"code":"news_setup_changed","task_started":false}'
            raise TimeoutError('isolated fixture')
        self.server.fetch_upstream = upstream
        value = {'sector_id':'semiconductor', 'request_id':'news-uncertain-request',
                 'settings_hash':settings_hash}
        self.assertEqual(self.post('/api/sector-news/online/start', value)[0], 502)
        count = len(self.requests)
        self.assertEqual(self.post('/api/sector-news/online/start', value)[0], 409)
        self.assertEqual(len(self.requests), count)
        self.assertEqual(self.server.state['task_count'], 1)
        agent = {'request_id':'agent-local-after-preflight', 'message':'生成半导体ETF今日日报', 'context':{}}
        self.assertEqual(self.post('/api/agent/act', agent)[0], 200)
        self.assertEqual(self.server.state['task_count'], 2)
        self.assertEqual(self.post('/api/chat/run', {'request_id':'non-news-rejection'})[0], 409)
        self.assertEqual(self.server.state['task_count'], 3)
        self.assertFalse(any(task.get('reservation_released') for task in self.server.state['tasks'].values()))

    def test_expiry_and_failed_login_limit(self):
        for _ in range(8):
            self.assertEqual(self.login(code='incorrect')[0],200)
        self.assertEqual(self.login()[0],429)
        self.now[0]+=901
        self.assertEqual(self.login()[0],303)
        self.now[0]=self.server.state['expires_at']+1
        self.assertEqual(self.request()[0],410)
        self.assertEqual(self.post('/api/knowledge/list',{})[0],410)

    def test_session_count_bound(self):
        for _ in range(16):
            self.cookie=None
            self.assertEqual(self.login()[0],303)
        self.cookie=None
        self.assertEqual(self.login()[0],429)

    def test_body_security_headers_and_route_inventory(self):
        self.login()
        response=self.request()
        self.assertEqual(response[1]['Cache-Control'],'no-store')
        self.assertIn("frame-ancestors 'none'",response[1]['Content-Security-Policy'])
        self.assertIn("connect-src 'self'",response[1]['Content-Security-Policy'])
        self.assertEqual(self.request('POST','/api/notes/create','[]',{'Origin':self.origin,'Content-Type':'application/json','X-Narrative-CSRF':self.csrf})[0],400)
        self.assertEqual(self.request('POST','/api/notes/create','{}',{'Origin':self.origin,'Content-Type':'text/plain','X-Narrative-CSRF':self.csrf})[0],400)
        # Keep owner-only material routes out of the guest allowlist.
        owner_only = {'/api/tracking/public-sources/collect', '/api/news-materials/status',
                      '/api/news-materials/sync', '/api/news-materials/catalog',
                      '/api/opencli/status', '/api/opencli/doctor',
                      '/api/etf/forecast-columns/context',
                      '/api/etf/forecast-replay/benchmark-template',
                      '/api/etf/forecast-replay/configure-sources',
                      '/api/etf/forecast-replay/draft', '/api/etf/forecast-replay/export',
                      '/api/etf/forecast-replay/import', '/api/etf/forecast-replay/latest',
                      '/api/etf/forecast-replay/list', '/api/etf/forecast-replay/prepare',
                      '/api/etf/forecast-replay/refresh-prices', '/api/etf/forecast-replay/run',
                      '/api/etf/forecast-replay/start-topic', '/api/etf/forecast-replay/watches'}
        self.assertFalse(owner_only & (GET_API | POST_API))
        for route in owner_only:
            self.assertEqual(self.post(route,{})[0],403)
        self.assertEqual(self.request(path='/api/opencli/status')[0],403)
        self.assertEqual(self.post('/api/opencli/doctor',{})[0],403)
        before = list(self.requests)
        self.assertEqual(self.post('/api/agent/act', {'message': '/wx 半导体', 'context': {}, 'request_id': 'guest-opencli-01'})[0], 403)
        self.assertEqual(self.requests, before)
        self.assertEqual(self.request(path='/api/catalog/summary')[0],200)
        self.assertEqual(self.requests[-1],('/api/catalog/summary',None))
        import re
        root=Path(__file__).resolve().parents[1]
        for source in ('radar_server.py','narrative_server.py'):
            paths=set(re.findall(r"self\.path\s*==\s*['\"](/api/[^'\"]+)", (root/source).read_text(encoding='utf8')))
            self.assertFalse(paths-(GET_API|POST_API|owner_only),paths-(GET_API|POST_API|owner_only))
        with self.assertRaises(ValueError):
            create_guest_server(self.directory/'bad',port=0,upstream_port=8785)

    def test_upstream_is_fixed_and_credentials_rewritten_not_forwarded(self):
        from unittest.mock import patch
        calls=[]
        class Response:
            status=200
            def read(self, limit):
                return b'{"ok":true}'
            def getheader(self, name, default=None):
                return 'application/json' if name=='Content-Type' else default
        class Connection:
            def __init__(self,*args,**kwargs):
                calls.append(('connection',args,kwargs))
            def request(self,*args):
                calls.append(('request',args))
            def getresponse(self):
                return Response()
            def close(self):
                calls.append(('closed',))
        self.server.upstream_token='server-only-token'
        with patch('guest_share_server.http.client.HTTPConnection',Connection):
            result=GuestGateway.fetch_upstream(self.server,'/api/notes/create',b'{}')
        self.assertEqual(calls[0][1],('127.0.0.1',8788))
        method,path,body,headers=calls[1][1]
        self.assertEqual((method,path,body),('POST','/api/notes/create',b'{}'))
        self.assertEqual(headers['Host'],'127.0.0.1:8788')
        self.assertEqual(headers['Origin'],'http://127.0.0.1:8788')
        self.assertEqual(headers['X-Narrative-CSRF'],'server-only-token')
        self.assertNotIn('Cookie',headers)
        self.assertNotIn('Authorization',headers)
        self.assertEqual(result[0],200)

    def test_static_assets_are_authenticated_manifest_reads_without_upstream_connections(self):
        self.login()
        frontend=self.directory/'frontend';frontend.mkdir()
        self.server.frontend_root=frontend.resolve()
        (frontend/'radar.js').write_text('window.testStatic=true;',encoding='utf8')
        (frontend/'radar.css').write_text('body{color:green}',encoding='utf8')
        self.assertEqual(self.request(path='/radar.js')[2],b'window.testStatic=true;')
        css=self.request(path='/radar.css')
        self.assertEqual(css[0],200)
        self.assertEqual(css[1]['Content-Type'],'text/css; charset=utf-8')
        self.assertEqual(css[1]['X-Content-Type-Options'],'nosniff')
        self.assertEqual(self.requests,[])
        self.assertEqual(self.request(path='/radar.js?file=.env')[0],403)

    def test_capacity_is_bounded_and_overload_has_an_explicit_retryable_response(self):
        self.assertEqual(self.server.request_queue_size,128)
        for _ in range(96):
            self.assertTrue(self.server.slots.acquire(False))
        self.assertFalse(self.server.slots.acquire(False))
        class Socket:
            sent=None
            closed=False
            def settimeout(self,value):
                self.timeout=value
            def sendall(self,value):
                self.sent=value
            def close(self):
                self.closed=True
        socket=Socket()
        try:
            self.server.process_request(socket,('127.0.0.1',1))
            self.assertTrue(socket.closed)
            self.assertIn(b'503 Service Unavailable',socket.sent)
            self.assertIn(b'Retry-After: 1',socket.sent)
            head,body=socket.sent.split(b'\r\n\r\n')
            size=int(head.split(b'Content-Length: ')[1].split(b'\r\n')[0])
            self.assertEqual(len(body),size)
            self.assertFalse(self.requests)
        finally:
            for _ in range(96):
                self.server.slots.release()

    def test_reserved_restart_preserves_count_and_blocks_resubmission(self):
        self.login()
        # Persisted pre-response reservation cannot be replayed into another paid request.
        from hashlib import sha256
        from guest_share_server import canonical
        value={'question':'pending'}
        payload_hash=sha256(canonical(value).encode()).hexdigest()
        session_key=next(iter(self.server.state['sessions']))
        task_key=sha256((session_key+'\n/api/chat/run\n'+payload_hash).encode()).hexdigest()
        self.server.state['tasks'][task_key]={'payload_hash':payload_hash,'status':'reserved'}
        self.server.state['task_count']=1
        self.server.persist()
        other=create_guest_server(self.directory,port=0,clock=lambda:self.now[0])
        try:
            self.assertEqual(other.state['tasks'][task_key]['status'],'uncertain')
            self.assertEqual(other.state['task_count'],1)
            self.assertEqual(other.state['expires_at'],self.server.state['expires_at'])
        finally:
            other.server_close()


if __name__=='__main__':
    unittest.main()
