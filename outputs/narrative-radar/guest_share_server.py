"""Authenticated, temporary gateway to an isolated demo workspace.

Never points at the owner's 8785 service, loads credentials or follows redirects.
The upstream demo and the provider relay enforce their own independent limits.
"""
from __future__ import annotations

import argparse
from collections import defaultdict, deque
from datetime import datetime, timezone
from hashlib import sha256
import hmac
import html
import http.client
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import parse_qsl, urlencode, urlsplit


STATIC = frozenset("""sector-columns.js workspace-settings.js sector-news-setup.js sector-news-setup.css workspace-system.css workspace-home.css etf-analytics.js
etf-analytics.css discovery-reader.css discovery-news.css discovery-selection.js
discovery-selection.css agent-actions.js subscription-autocheck.js subscription-autocheck.css
metric-evidence.js metric-evidence.css ai-labor-history.js ai-labor-history.css ai-labor-source-pools.js
ai-labor-direction.js ai-labor-direction.css wechat-import.js wechat-import.css radar.css
radar.js research-workbench.js subscription-research.js context-chat.js attention.js headlines.js
subscription-library.js podcast-player.js etf-monitor.js etf-alignment.js etf-library.js
collection-list.js narrative-tracking.js narrative-network.js motion-14.11.1.js reader-associations.js narrative-tracking.css narrative-comparison.js narrative-insights.js public-sources.js narrative-comparison.css narrative-notes.js
narrative-notes.css knowledge-library.js knowledge-library.css narrative-study.js
narrative-study.css workspace-pages.js workspace-pages.css etf-workspace.css""".split())

GET_API = frozenset("""/api/sector-news/channel-materials /api/sector-news/settings /api/state /api/catalog/state /api/catalog/summary /api/product/state /api/subscriptions
/api/etf/state /api/etf/seed/list /api/collection/list /api/collection/history
/api/etf/news-profiles /api/sector-news/online/status /api/sector-news/catalogue
/api/tracking/list /api/notes/list /api/knowledge/state /api/agent/capabilities
/api/knowledge/list /api/study/list /api/collection/gaps /api/subscriptions/werss/qr/image""".split())

POST_API = frozenset("""/api/social/collection/job /api/social/collection/document /api/sector-news/settings/save /api/sector-news/source-list/save /api/agent/news-preflight /api/preview /api/confirm /api/check /api/annotate-source /api/dossier
/api/job /api/import-discovery /api/harness /api/catalog/preview /api/catalog/confirm
/api/catalog/check /api/catalog/annotate-source /api/catalog/dossier /api/catalog/job
/api/catalog/import-discovery /api/catalog/harness /api/study/create /api/study/open-watch
/api/study/view /api/study/save /api/study/confirm /api/study/scan /api/study/observe
/api/study/job /api/study/extract /api/agent/act /api/knowledge/save /api/knowledge/list
/api/knowledge/document /api/knowledge/update /api/notes/create /api/notes/get
/api/notes/review /api/notes/attach-material /api/notes/confirm /api/notes/job
/api/notes/extract /api/evidence/search /api/etf/poll /api/etf/search /api/etf/watchlist
/api/etf/news-profile/prepare /api/etf/seed/start /api/etf/seed/view /api/etf/seed/document
/api/collection/list /api/sector-news/import /api/sector-news/preview /api/sector-news/start
/api/sector-news/view /api/sector-news/document /api/sector-news/brief/build
/api/sector-news/columns/search /api/sector-news/columns/build /api/sector-news/columns/document
/api/sector-news/brief/publish-reviewed /api/sector-news/online/start /api/sector-news/online/job
/api/collection/add /api/collection/update /api/collection/remove /api/tracking/create
/api/tracking/update /api/tracking/scan /api/tracking/view /api/tracking/ai-labor/view
/api/tracking/ai-labor/metric-evidence/view /api/tracking/ai-labor/direction/view
/api/tracking/ai-labor/direction/document /api/tracking/ai-labor/history/view
/api/tracking/ai-labor/history/document /api/tracking/ai-labor/direction/save
/api/tracking/ai-labor/history/source-pools
/api/tracking/ai-labor/direction/release /api/tracking/ai-labor/document
/api/tracking/ai-labor/daily/start /api/tracking/ai-labor/daily/job
/api/tracking/ai-labor/daily/review/view /api/tracking/ai-labor/daily/review/document
/api/tracking/ai-labor/daily/review/save /api/tracking/ai-labor/daily/review/release
/api/comparison/view /api/comparison/review /api/comparison/affect /api/comparison/freeze /api/comparison/snapshot /api/comparison/document /api/comparison/compare
/api/tracking/public-sources/history /api/tracking/public-sources/document
/api/tracking/document /api/tracking/review /api/etf/rules /api/etf/acknowledge
/api/etf/research /api/etf/analytics /api/etf/analytics/refresh /api/etf/literature /api/etf/link
/api/headlines/list /api/headlines/detail /api/evidence/document /api/evidence/provenance
/api/narrative/observations /api/market/context /api/research/card
/api/subscriptions/wechat/preview /api/subscriptions/wechat/confirm
/api/subscriptions/werss/state /api/subscriptions/werss/check /api/subscriptions/werss/qr/start
/api/subscriptions/werss/qr/status /api/subscriptions/werss/search
/api/subscriptions/werss/subscribe /api/subscriptions/werss/read /api/subscriptions/add
/api/subscriptions/source /api/subscriptions/playback /api/subscriptions/pause
/api/subscriptions/auto-status /api/subscriptions/auto-check /api/subscriptions/refresh
/api/subscriptions/import /api/brief /api/chat/context /api/chat/job /api/chat/run /api/chat/associations
/api/subscriptions/brief-preview /api/subscriptions/brief-document /api/subscriptions/brief-result
/api/subscriptions/brief-latest /api/subscriptions/brief-job /api/subscriptions/brief-run""".split())

MODEL_STARTS = frozenset({
    '/api/harness', '/api/catalog/harness', '/api/chat/run', '/api/study/extract',
    '/api/notes/extract', '/api/subscriptions/brief-run', '/api/sector-news/online/start',
})
COOKIE = 'narrative_guest_session'
MAX_BODY = 1_500_000
MAX_RESPONSE = 40_000_000


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + secrets.token_hex(5) + '.tmp')
    temporary.write_text(canonical(value), encoding='utf8')
    temporary.replace(path)


def initialize_state(session_dir, *, clock=time.time, lifetime=8*3600):
    """The invite is returned only to its local caller, never written to logs."""
    path = Path(session_dir) / 'gateway-state.json'
    if path.exists():
        return json.loads(path.read_text(encoding='utf8'))
    value = {'schema_version': 'guest-share-gateway-v1', 'created_at': clock(),
             'expires_at': clock()+lifetime, 'access_code': secrets.token_urlsafe(9),
             'login_csrf': secrets.token_urlsafe(24), 'sessions': {}, 'tasks': {}, 'task_count': 0}
    atomic_json(path, value)
    return value


def is_model_start(path, body):
    if path in MODEL_STARTS:
        return True
    if path == '/api/agent/act' and isinstance(body, dict) and body.get('choice') is None:
        # Use the exact product parser: its news command cannot evade quota by a synonym.
        from backend.product.agent_actions import parse_workspace_action
        intent = parse_workspace_action(body.get('message', ''))
        return isinstance(intent, dict) and intent.get('action') == 'sector_news_generate'
    return False


class GuestGateway(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    # HTTP/2 at the tunnel can fan out all deferred modules simultaneously.
    # Keep both the accept backlog and worker capacity explicit and bounded.
    request_queue_size = 128

    def __init__(self, address, session_dir, *, upstream_port=8788, frontend_root=None,
                 clock=time.time, provider_status=None):
        if upstream_port != 8788:
            raise ValueError('The isolated demo upstream must be loopback port 8788')
        if address[0] != '127.0.0.1':
            raise ValueError('Gateway must bind only to loopback')
        self.session_dir = Path(session_dir).resolve()
        self.state_path = self.session_dir / 'gateway-state.json'
        self.state = initialize_state(self.session_dir, clock=clock)
        self.origin_path = self.session_dir / 'public-origin.json'
        self.frontend_root = Path(frontend_root or Path(__file__).parent / 'frontend').resolve()
        self.clock = clock
        self.provider_status = provider_status
        self.upstream_port = upstream_port
        self.lock = threading.RLock()
        self.model_lock = threading.Lock()
        self.failed_logins = defaultdict(lambda: deque(maxlen=16))
        self.total_failures = deque(maxlen=128)
        self.slots = threading.BoundedSemaphore(96)
        self.upstream_token = None
        for task in self.state.get('tasks', {}).values():
            if task.get('status') == 'reserved':
                task.update(status='uncertain', error='上次连接未完成。为避免重复调用，未自动重发。')
        atomic_json(self.state_path, self.state)
        super().__init__(address, GuestHandler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(False):
            try:
                request.settimeout(1)
                request.sendall(b'HTTP/1.0 503 Service Unavailable\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: 37\r\nRetry-After: 1\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n{"error":"Guest gateway is occupied"}')
            except OSError:
                pass
            finally:
                request.close()
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def public_origin(self):
        try:
            value = json.loads(self.origin_path.read_text(encoding='utf8'))['public_origin']
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return value if isinstance(value, str) and re.fullmatch(r'https://[a-z0-9]+(?:-[a-z0-9]+)*\.trycloudflare\.com', value) else None

    def persist(self):
        atomic_json(self.state_path, self.state)

    def quota(self, session):
        return {'session_remaining': max(0, 3-session.get('task_count', 0)),
                'global_remaining': max(0, 20-self.state.get('task_count', 0))}

    def fetch_upstream(self, path, body=None, *, need_token=True):
        headers = {'Host': '127.0.0.1:8788', 'Accept': '*/*', 'Connection': 'close'}
        if body is not None:
            if self.upstream_token is None:
                self.fetch_upstream('/', need_token=False)
            if not self.upstream_token:
                raise ValueError('Isolated workspace token unavailable')
            headers.update({'Origin': 'http://127.0.0.1:8788',
                            'X-Narrative-CSRF': self.upstream_token,
                            'Content-Type': 'application/json'})
        connection = http.client.HTTPConnection('127.0.0.1', 8788, timeout=25)
        try:
            connection.request('POST' if body is not None else 'GET', path, body, headers)
            response = connection.getresponse()
            data = response.read(MAX_RESPONSE+1)
            if len(data) > MAX_RESPONSE:
                raise ValueError('Demo response exceeds bound')
            content_type = response.getheader('Content-Type', 'application/json; charset=utf-8')
            if path == '/' and response.status == 200:
                matched = re.search(r'<meta name="radar-token" content="([A-Za-z0-9_-]{16,200})">', data.decode('utf8'))
                if not matched:
                    raise ValueError('Isolated workspace token unavailable')
                self.upstream_token = matched.group(1)
            return response.status, content_type, data
        finally:
            connection.close()


class GuestHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'
    server_version = 'NarrativeGuest'
    sys_version = ''

    def log_message(self, *_):
        pass  # Do not log invites, cookies, URLs or submitted content.

    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def send(self, value, status=200, content_type='application/json; charset=utf-8', *, cookie=None, location=None, nonce=None):
        data = value if isinstance(value, bytes) else (value if isinstance(value, str) else canonical(value)).encode('utf8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        # A no-referrer navigation policy makes native POST forms send Origin:null
        # in Chromium. Preserve an actual origin for our strict login check while
        # sending no Referer to the external source links in the workbench.
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        script = "'self'" + (" 'nonce-"+nonce+"'" if nonce else '')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src "+script+"; style-src 'self' 'unsafe-inline'; img-src 'self' https: data:; media-src 'self' https: blob:; connect-src 'self'; frame-src https:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
        if cookie:
            self.send_header('Set-Cookie', cookie)
        if location:
            self.send_header('Location', location)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def expected_origin(self):
        hosts = self.headers.get_all('Host', [])
        if len(hosts) != 1:
            return None
        local = 'http://127.0.0.1:'+str(self.server.server_port)
        public = self.server.public_origin()
        return next((origin for origin in (local, public) if origin and hosts[0] == urlsplit(origin).netloc), None)

    def authorized_origin(self, *, post=False):
        expected = self.expected_origin()
        origins = self.headers.get_all('Origin', [])
        if not expected or len(origins) > 1 or (post and origins != [expected]) or (origins and origins[0] != expected):
            self.send({'error': '请从分享页面内操作。'}, 403)
            return False
        # Incoming forwarding headers never determine trust, origin or client identity.
        if self.server.clock() >= self.server.state['expires_at']:
            self.send({'error': '临时分享已到期。'}, 410)
            return False
        return True

    def session(self):
        try:
            cookies = SimpleCookie()
            cookies.load(self.headers.get('Cookie', ''))
            token = cookies[COOKIE].value
            if not re.fullmatch(r'[A-Za-z0-9_-]{40,100}', token):
                return None
        except (KeyError, ValueError):
            return None
        key = sha256(token.encode()).hexdigest()
        with self.server.lock:
            session = self.server.state['sessions'].get(key)
            if not session or session['expires_at'] <= self.server.clock():
                return None
            return key, session

    def require_session(self):
        session = self.session()
        if not session:
            self.send({'error': '请先输入访问码。'}, 401)
        return session

    def valid_path(self, method):
        if len(self.path) > 2048 or '\\' in self.path or '%' in urlsplit(self.path).path:
            return False
        parsed = urlsplit(self.path)
        if parsed.scheme or parsed.netloc or parsed.fragment or not parsed.path.startswith('/') or '..' in parsed.path:
            return False
        if method == 'GET':
            if parsed.path == '/api/sector-news/channel-materials':
                pairs = parse_qsl(parsed.query, keep_blank_values=True)
                return len(pairs)==1 and pairs[0][0]=='job_id' and re.fullmatch(r'news-job-[a-f0-9]{32}',pairs[0][1]) is not None
            if parsed.path in {'/api/sector-news/online/status','/api/sector-news/settings'}:
                pairs = parse_qsl(parsed.query, keep_blank_values=True)
                return not pairs or len(pairs) == 1 and pairs[0][0] == 'sector_id' and re.fullmatch(r'[A-Za-z0-9_-]{1,80}', pairs[0][1])
            return not parsed.query and (parsed.path == '/' or parsed.path[1:] in STATIC or parsed.path in GET_API)
        return not parsed.query and parsed.path in POST_API

    def login_page(self, message=''):
        csrf = html.escape(self.server.state['login_csrf'], quote=True)
        page = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>叙事雷达 · 访客入口</title><style>body{font:17px system-ui;background:#f4f7f3;color:#173c32;margin:10vh auto;padding:24px;max-width:430px}main{background:white;padding:32px;border:1px solid #d9e4db;border-radius:16px}input,button{font:inherit;box-sizing:border-box;width:100%;padding:12px;margin:12px 0}button{background:#146c56;color:white;border:0;border-radius:7px}small{color:#62776d}</style><main><h1>叙事雷达</h1><p>输入访问码，进入临时演示工作台。</p><p role="status">'+html.escape(message)+'</p><form action="/guest/login" method="post"><input type="hidden" name="csrf" value="'+csrf+'"><label>访问码<input name="code" autocomplete="off" required maxlength="80" autofocus></label><button>进入工作台</button></form><small>演示副本可自由操作；模型任务有使用额度。分享最长开放8小时。</small></main></html>'
        self.send(page, content_type='text/html; charset=utf-8')

    def do_GET(self):
        if not self.authorized_origin():
            return
        if self.path == '/guest/login':
            self.login_page()
            return
        identity = self.session()
        if not identity:
            if self.path == '/':
                self.login_page()
            else:
                self.send({'error': '请先输入访问码。'}, 401)
            return
        key, session = identity
        if self.path == '/guest/status':
            with self.server.lock:
                result = {'expires_at': datetime.fromtimestamp(self.server.state['expires_at'], timezone.utc).isoformat(), 'quota': self.server.quota(session),
                          **self.server.quota(session), 'demo': True, 'read_only': False}
                if self.server.provider_status:
                    try:
                        provider = self.server.provider_status()
                        if isinstance(provider, dict):
                            result.update({k: provider[k] for k in ('model_requests_remaining', 'tool_requests_remaining') if isinstance(provider.get(k), int)})
                    except Exception:
                        pass
            self.send(result)
            return
        if self.path in {'/guest-share.js', '/guest-share.css'}:
            path = self.server.frontend_root / self.path[1:]
            try:
                data = path.read_bytes()
                self.send(data, content_type='text/javascript; charset=utf-8' if path.suffix == '.js' else 'text/css; charset=utf-8')
            except OSError:
                self.send({'error': '访客界面尚未准备完成。'}, 503)
            return
        if not self.valid_path('GET'):
            self.send({'error': '此路径未开放。'}, 403)
            return
        if self.path[1:] in STATIC:
            # Public assets do not need a second TCP connection to the demo.
            # The exact manifest above is the only filesystem lookup surface.
            try:
                asset = (self.server.frontend_root / self.path[1:]).resolve()
                if asset.parent != self.server.frontend_root:
                    raise ValueError('Asset outside manifest root')
                self.send(asset.read_bytes(), content_type='text/css; charset=utf-8' if asset.suffix == '.css' else 'text/javascript; charset=utf-8')
            except (OSError, ValueError):
                self.send({'error': '界面资源暂未读出，请刷新页面。'}, 503)
            return
        try:
            status, content_type, data = self.server.fetch_upstream(self.path)
            nonce = None
            if self.path == '/' and status == 200:
                nonce = secrets.token_urlsafe(20)
                page = data.decode('utf8').replace(self.server.upstream_token, session['csrf'])
                config = canonical({'readOnly': False, 'chatEnabled': True, 'expires_at': datetime.fromtimestamp(self.server.state['expires_at'], timezone.utc).isoformat()}).replace('<', '\\u003c')
                page = page.replace('<head>', '<head><script nonce="'+nonce+'">window.guestShare='+config+';</script><script src="/guest-share.js"></script>', 1)
                page = page.replace('</head>', '<link rel="stylesheet" href="/guest-share.css"></head>', 1)
                data = page.encode('utf8')
            self.send(data, status, content_type, nonce=nonce)
        except Exception:
            self.send({'error': '演示工作台暂时无法连接，请稍后刷新。'}, 502)

    def read_body(self, maximum, content_type):
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
            raise ValueError('Bounded request required')
        size = int(self.headers['Content-Length'])
        if not 0 < size <= maximum or self.headers.get('Content-Type', '').split(';')[0] != content_type:
            raise ValueError('Invalid bounded body')
        body = self.rfile.read(size)
        if len(body) != size:
            raise ValueError('Incomplete request')
        return body

    def login(self):
        try:
            body = self.read_body(1024, 'application/x-www-form-urlencoded').decode('utf8')
            pairs = parse_qsl(body, keep_blank_values=True, strict_parsing=True)
            if len(pairs) != 2 or {k for k, _ in pairs} != {'csrf', 'code'}:
                raise ValueError('Invalid login')
            args = dict(pairs)
            if not hmac.compare_digest(args['csrf'], self.server.state['login_csrf']):
                raise ValueError('Invalid login')
        except Exception:
            self.send({'error': '访问码表单无效。'}, 400)
            return
        with self.server.lock:
            now = self.server.clock()
            failures = self.server.failed_logins[self.client_address[0]]
            while failures and failures[0] <= now-900:
                failures.popleft()
            while self.server.total_failures and self.server.total_failures[0] <= now-900:
                self.server.total_failures.popleft()
            if len(failures) >= 8 or len(self.server.total_failures) >= 64:
                self.send({'error': '尝试次数过多，请15分钟后再试。'}, 429)
                return
            if not hmac.compare_digest(sha256(args['code'].encode()).digest(), sha256(self.server.state['access_code'].encode()).digest()):
                failures.append(now)
                self.server.total_failures.append(now)
                self.login_page('访问码不正确。')
                return
            current = self.session()
            if current:
                self.send('', 303, location='/')
                return
            sessions = self.server.state['sessions']
            expired = [key for key, item in sessions.items() if item['expires_at'] <= now]
            for key in expired:
                del sessions[key]
            if len(sessions) >= 16:
                self.send({'error': '本次演示访客已满，请联系分享者。'}, 429)
                return
            token = secrets.token_urlsafe(36)
            sessions[sha256(token.encode()).hexdigest()] = {'created_at': now, 'expires_at': self.server.state['expires_at'], 'csrf': secrets.token_urlsafe(24), 'task_count': 0}
            self.server.persist()
            secure = '; Secure' if self.expected_origin().startswith('https://') else ''
            cookie = COOKIE+'='+token+'; Path=/; HttpOnly; SameSite=Lax; Max-Age='+str(int(self.server.state['expires_at']-now))+secure
            self.send('', 303, cookie=cookie, location='/')

    def do_POST(self):
        if not self.authorized_origin(post=True):
            return
        if self.path == '/guest/login':
            self.login()
            return
        identity = self.require_session()
        if not identity:
            return
        key, session = identity
        tokens = self.headers.get_all('X-Narrative-CSRF', [])
        if len(tokens) != 1 or not hmac.compare_digest(tokens[0], session['csrf']):
            self.send({'error': '请刷新页面后再操作。'}, 403)
            return
        if not self.valid_path('POST'):
            self.send({'error': '此路径未开放。'}, 403)
            return
        try:
            raw = self.read_body(MAX_BODY, 'application/json')
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError('Object required')
            normalized = canonical(body).encode('utf8')
            if self.path == '/api/agent/act' and body.get('choice') is None and isinstance(body.get('message'), str):
                from backend.product.agent_actions import parse_workspace_action
                intent = parse_workspace_action(body['message'])
                if (intent or {}).get('action') == 'opencli_collect':
                    self.send({'error': '访客工作区未开放 OpenCLI 读取。'}, 403)
                    return
            paid = is_model_start(self.path, body)
        except Exception:
            self.send({'error': '请提交有效且大小适当的表单。'}, 400)
            return
        task_key = None
        locked = False
        if paid:
            payload_hash = sha256(normalized).hexdigest()
            request_id = body.get('request_id')
            identity_hash = str(request_id) if isinstance(request_id, str) and len(request_id) <= 100 else payload_hash
            task_key = sha256((key+'\n'+self.path+'\n'+identity_hash).encode()).hexdigest()
            with self.server.lock:
                previous = self.server.state['tasks'].get(task_key)
                if previous:
                    if previous['payload_hash'] != payload_hash:
                        self.send({'error': '同一模型请求不能更改内容。'}, 409)
                    elif previous.get('response'):
                        response = previous['response']
                        self.send(response['body'], response['status'], response['content_type'])
                    else:
                        self.send({'error': '此模型请求已提交，未重复发送，请查看已有任务。', **self.server.quota(session)}, 409)
                    return
                # Configuration and clarification are local actions. In
                # particular an Agent setup prompt cannot spend a guest's AI
                # quota; the upstream no-model preflight closes setup races.
                if self.path == '/api/agent/act':
                    try:
                        status,kind,data=self.server.fetch_upstream('/api/agent/news-preflight',normalized)
                        preflight=json.loads(data) if status==200 and 'json' in kind else {}
                        if not isinstance(preflight,dict):preflight={}
                    except Exception:preflight={}
                    if preflight.get('will_start_model') is False and isinstance(preflight.get('result'),dict):
                        self.send(preflight['result']);return
                    if preflight.get('will_start_model') is not True:
                        self.send({'error':'请先核对日报采集设置；尚未调用模型。','task_started':False},503);return
                elif self.path == '/api/sector-news/online/start':
                    sector=body.get('sector_id')
                    if not isinstance(sector,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',sector):
                        self.send({'error':'请选择一只自选ETF。','task_started':False},400);return
                    try:
                        status,kind,data=self.server.fetch_upstream('/api/sector-news/settings?'+urlencode({'sector_id':sector}))
                        setup=json.loads(data).get('settings',{}) if status==200 and 'json' in kind else None
                    except Exception:setup=None
                    if not isinstance(setup,dict):
                        self.send({'error':'日报采集设置暂时无法核对；尚未启动模型。','task_started':False},503);return
                    code='news_setup_required' if not setup.get('configured') else 'news_setup_changed'
                    if not setup.get('configured') or setup.get('settings_hash')!=body.get('settings_hash'):
                        self.send({'error':'请先确认信源清单和中英文检索词，再预览生成日报。','code':code,'task_started':False},409);return
                quota = self.server.quota(session)
                if quota['session_remaining'] <= 0 or quota['global_remaining'] <= 0:
                    self.send({'error': '本次演示模型额度已用完；其他功能仍可使用。', **quota}, 429)
                    return
                if not self.server.model_lock.acquire(False):
                    self.send({'error': '另一模型任务正在提交，请稍后再操作。', **quota}, 429)
                    return
                locked = True
                self.server.state['tasks'][task_key] = {'payload_hash': payload_hash, 'status': 'reserved', 'path': self.path, 'created_at': self.server.clock()}
                self.server.state['task_count'] += 1
                session['task_count'] += 1
                self.server.persist()
        try:
            status, content_type, data = self.server.fetch_upstream(self.path, normalized)
            # Cache only model submissions, never free reads or editable user operations.
            if task_key:
                with self.server.lock:
                    task = self.server.state['tasks'][task_key]
                    if 'json' not in content_type or len(data) > 500_000:
                        task.update(status='uncertain', error='提交已执行，回执尚待核对。')
                    else:
                        result = json.loads(data)
                        # A shared source/settings edit can race the preflight.
                        # Only this exact upstream contract proves no task was
                        # accepted. Cache the free rejection and release its
                        # reservation atomically, so replay cannot reserve or
                        # refund it again. Unknown outcomes remain charged.
                        not_started = (self.path == '/api/sector-news/online/start'
                            and status == 409
                            and content_type.split(';', 1)[0].strip().lower() == 'application/json'
                            and isinstance(result, dict)
                            and result.get('code') in {'news_setup_required', 'news_setup_changed'}
                            and result.get('task_started') is False)
                        if not_started and task.get('status') == 'reserved' and not task.get('reservation_released'):
                            self.server.state['task_count'] -= 1
                            session['task_count'] -= 1
                            task.update(status='not_started', reservation_released=True)
                        else:
                            task.update(status='submitted')
                        task['response'] = {'status': status, 'content_type': content_type, 'body': result}
                    self.server.persist()
            self.send(data, status, content_type)
        except Exception:
            if task_key:
                with self.server.lock:
                    self.server.state['tasks'][task_key].update(status='uncertain', error='连接中断，任务可能已提交。未自动重试。')
                    self.server.persist()
            self.send({'error': '演示请求未返回。模型任务可能已提交，请先查看已有记录；系统不会自动重试。'}, 502)
        finally:
            if locked:
                self.server.model_lock.release()

    def do_OPTIONS(self):
        self.send({'error': '跨站访问未开放。'}, 403)


def create_guest_server(session_dir, *, port=8787, upstream_port=8788, frontend_root=None, clock=time.time, provider_status=None):
    return GuestGateway(('127.0.0.1', port), session_dir, upstream_port=upstream_port,
                        frontend_root=frontend_root, clock=clock, provider_status=provider_status)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--session-dir', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8787)
    args = parser.parse_args()
    server = create_guest_server(args.session_dir, port=args.port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
