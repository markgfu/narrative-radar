"""Public open-access gateway (Plan A) for Narrative Radar.

Allows anyone to browse the full isolated public workbench without a login wall,
while preserving strict security boundaries:
  - Auto-issues anonymous HttpOnly/SameSite=Lax session cookies on page entry.
  - Enforces exact Host + Origin + per-session CSRF on all state-changing POSTs.
  - Enforces daily Asia/Shanghai AI quotas per IP, per session, and globally.
  - Strictly allowlists static assets and public API routes (never exposes
    owner private libraries, local WeRSS QR, or social browser collectors).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import http.client
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import sys
import threading
import time
from urllib.parse import parse_qsl, urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SHANGHAI_TZ = timezone(timedelta(hours=8))
COOKIE = 'narrative_public_session'
DSH_API_PREFIX = '/api/narrative-radar'
MAX_BODY = 1_500_000
MAX_RESPONSE = 40_000_000
MAX_SESSIONS = 2000
SESSION_TTL = 24 * 3600

WEB_STATIC = {
    '/dsh-web-bundle.js': ('dsh-web-bundle.js', 'text/javascript; charset=utf-8'),
    '/web-theme.css': ('web-theme.css', 'text/css; charset=utf-8'),
    '/theme-boot.js': ('theme-boot.js', 'text/javascript; charset=utf-8'),
    '/vendor/react.production.min.js': ('vendor/react.production.min.js', 'text/javascript; charset=utf-8'),
    '/vendor/react-dom.production.min.js': ('vendor/react-dom.production.min.js', 'text/javascript; charset=utf-8'),
}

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
/api/knowledge/list /api/study/list""".split())

# Excludes local-only WeRSS QR login and local browser social collectors.
POST_API = frozenset("""/api/sector-news/settings/save /api/sector-news/source-list/save /api/agent/news-preflight /api/preview /api/confirm /api/check /api/annotate-source /api/dossier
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
/api/etf/forecast-replay/list /api/etf/forecast-replay/latest /api/etf/forecast-replay/watches
/api/etf/forecast-replay/import /api/etf/forecast-replay/export /api/etf/forecast-replay/benchmark-template
/api/etf/forecast-replay/prepare /api/etf/forecast-replay/refresh-prices /api/etf/forecast-replay/draft
/api/etf/forecast-replay/configure-sources /api/etf/forecast-replay/start-topic /api/etf/forecast-replay/run
/api/etf/forecast-columns/context
/api/etf/forecast-operations/inspect /api/etf/forecast-operations/collect /api/etf/forecast-operations/document
/api/etf/forecast-operations/review /api/etf/forecast-operations/coverage /api/etf/forecast-operations/prices
/api/etf/forecast-operations/price-entry /api/etf/forecast-operations/freeze /api/etf/forecast-operations/settle
/api/news-materials/sync /api/news-materials/catalog /api/news-materials/status
/api/headlines/list /api/headlines/detail /api/evidence/document /api/evidence/provenance
/api/narrative/observations /api/market/context /api/research/card
/api/subscriptions/wechat/preview /api/subscriptions/wechat/confirm
/api/subscriptions/add /api/subscriptions/source /api/subscriptions/playback /api/subscriptions/pause
/api/subscriptions/auto-status /api/subscriptions/auto-check /api/subscriptions/refresh
/api/subscriptions/import /api/brief /api/chat/context /api/chat/job /api/chat/run /api/chat/associations
/api/subscriptions/brief-preview /api/subscriptions/brief-document /api/subscriptions/brief-result
/api/subscriptions/brief-latest /api/subscriptions/brief-job /api/subscriptions/brief-run""".split())

MODEL_STARTS = frozenset({
    '/api/harness',
    '/api/catalog/harness',
    '/api/chat/run',
    '/api/study/extract',
    '/api/notes/extract',
    '/api/subscriptions/brief-run',
    '/api/sector-news/online/start',
})

ORIGIN_PATTERN = re.compile(r'^https?://[a-z0-9.-]+(?::[0-9]{1,5})?$')


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def atomic_json(path: Path, value) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + secrets.token_hex(5) + '.tmp')
    temporary.write_text(canonical(value), encoding='utf8')
    temporary.replace(path)


def shanghai_day(now: float) -> str:
    return datetime.fromtimestamp(now, SHANGHAI_TZ).strftime('%Y-%m-%d')


def validate_public_origin(value: str) -> str:
    cleaned = value.strip().rstrip('/').lower()
    if not ORIGIN_PATTERN.fullmatch(cleaned):
        raise ValueError('Public origin must be an exact http(s)://host[:port] URL without path')
    parsed = urlsplit(cleaned)
    if not parsed.hostname or '*' in parsed.hostname:
        raise ValueError('Wildcard or empty host is not allowed')
    return cleaned


def is_model_start(path: str, body) -> bool:
    if path in MODEL_STARTS:
        return True
    if path == '/api/agent/act' and isinstance(body, dict) and body.get('choice') is None:
        from backend.product.agent_actions import parse_workspace_action
        intent = parse_workspace_action(body.get('message', ''))
        return isinstance(intent, dict) and intent.get('action') == 'sector_news_generate'
    return False


def initialize_public_state(state_dir: Path, *, clock=time.time) -> dict:
    path = Path(state_dir) / 'public-gateway-state.json'
    today = shanghai_day(clock())
    if path.exists():
        state = json.loads(path.read_text(encoding='utf8'))
    else:
        state = {
            'schema_version': 'public-web-gateway-v1',
            'created_at': clock(),
            'day': today,
            'daily_task_count': 0,
            'ip_counts': {},
            'sessions': {},
            'tasks': {},
        }
    if state.get('day') != today:
        state.update(day=today, daily_task_count=0, ip_counts={}, tasks={})
    atomic_json(path, state)
    return state


def fetch_relay_status(relay_port: int, relay_token: str) -> dict | None:
    connection = http.client.HTTPConnection('127.0.0.1', relay_port, timeout=3)
    try:
        connection.request('GET', '/budget', headers={'Host': f'127.0.0.1:{relay_port}', 'Authorization': 'Bearer ' + relay_token})
        response = connection.getresponse()
        if response.status != 200:
            return None
        data = json.loads(response.read(32_000))
        return data if isinstance(data, dict) else None
    except Exception:
        return None
    finally:
        connection.close()


class PublicGateway(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(
        self,
        address,
        state_dir: Path,
        *,
        public_origins: list[str],
        upstream_port: int = 8788,
        frontend_root: Path | None = None,
        daily_global_limit: int = 30,
        daily_visitor_limit: int = 5,
        trust_nginx_real_ip: bool = False,
        clock=time.time,
        provider_status=None,
    ):
        if address[0] != '127.0.0.1':
            raise ValueError('PublicGateway must bind only to 127.0.0.1 behind Nginx')
        self.allowed_origins = tuple(validate_public_origin(item) for item in public_origins)
        if not self.allowed_origins:
            raise ValueError('At least one exact public origin is required')
        self.state_dir = Path(state_dir).resolve()
        self.state_path = self.state_dir / 'public-gateway-state.json'
        self.clock = clock
        self.state = initialize_public_state(self.state_dir, clock=clock)
        self.frontend_root = Path(frontend_root or ROOT / 'frontend').resolve()
        self.web_root = (Path(__file__).resolve().parent / 'web').resolve()
        self.started_at = datetime.fromtimestamp(clock(), SHANGHAI_TZ).isoformat(timespec='seconds')
        self.upstream_port = int(upstream_port)
        self.daily_global_limit = max(0, int(daily_global_limit))
        self.daily_visitor_limit = max(0, int(daily_visitor_limit))
        self.trust_nginx_real_ip = bool(trust_nginx_real_ip)
        self.provider_status = provider_status
        self.lock = threading.RLock()
        self.model_lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(96)
        self.upstream_token: str | None = None
        for task in self.state.get('tasks', {}).values():
            if task.get('status') == 'reserved':
                task.update(status='uncertain', error='上次连接中断，为避免重复计费未自动重发。')
        atomic_json(self.state_path, self.state)
        super().__init__(address, PublicHandler)

    def rollover_if_needed(self) -> None:
        today = shanghai_day(self.clock())
        if self.state.get('day') != today:
            self.state['day'] = today
            self.state['daily_task_count'] = 0
            self.state['ip_counts'] = {}
            self.state['tasks'] = {}
            for item in self.state.get('sessions', {}).values():
                item['task_count'] = 0
                item['day'] = today
            self.persist()

    def persist(self) -> None:
        atomic_json(self.state_path, self.state)

    def prune_sessions_locked(self, now: float) -> None:
        sessions = self.state['sessions']
        expired = [k for k, v in sessions.items() if v.get('expires_at', 0) <= now]
        for k in expired:
            del sessions[k]
        if len(sessions) >= MAX_SESSIONS:
            ordered = sorted(sessions.items(), key=lambda kv: kv[1].get('last_seen', kv[1].get('created_at', 0)))
            for k, _ in ordered[: len(sessions) - MAX_SESSIONS + 1]:
                del sessions[k]

    def create_session_locked(self) -> tuple[str, str, dict]:
        now = self.clock()
        self.rollover_if_needed()
        self.prune_sessions_locked(now)
        token = secrets.token_urlsafe(36)
        key = sha256(token.encode()).hexdigest()
        session = {
            'created_at': now,
            'last_seen': now,
            'expires_at': now + SESSION_TTL,
            'csrf': secrets.token_urlsafe(24),
            'day': self.state['day'],
            'task_count': 0,
        }
        self.state['sessions'][key] = session
        self.persist()
        return token, key, session

    def quota_for(self, session: dict, client_ip_hash: str) -> dict:
        self.rollover_if_needed()
        today = self.state['day']
        session_used = session.get('task_count', 0) if session.get('day') == today else 0
        ip_used = self.state.get('ip_counts', {}).get(client_ip_hash, 0)
        visitor_used = max(session_used, ip_used)
        return {
            'day': today,
            'session_remaining': max(0, self.daily_visitor_limit - visitor_used),
            'global_remaining': max(0, self.daily_global_limit - self.state.get('daily_task_count', 0)),
        }

    def process_request(self, request, client_address):
        if not self.slots.acquire(False):
            try:
                request.settimeout(1)
                request.sendall(
                    b'HTTP/1.0 503 Service Unavailable\r\nContent-Type: application/json; charset=utf-8\r\n'
                    b'Content-Length: 45\r\nRetry-After: 1\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n'
                    b'{"error":"Public web gateway is temporarily busy"}'
                )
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

    def fetch_upstream(self, path: str, body: bytes | None = None, *, need_token: bool = True):
        headers = {'Host': f'127.0.0.1:{self.upstream_port}', 'Accept': '*/*', 'Connection': 'close'}
        if body is not None:
            if self.upstream_token is None and need_token:
                self.fetch_upstream('/', need_token=False)
            if not self.upstream_token:
                raise ValueError('Isolated workspace token unavailable')
            headers.update({
                'Origin': f'http://127.0.0.1:{self.upstream_port}',
                'X-Narrative-CSRF': self.upstream_token,
                'Content-Type': 'application/json',
            })
        connection = http.client.HTTPConnection('127.0.0.1', self.upstream_port, timeout=60)
        try:
            connection.request('POST' if body is not None else 'GET', path, body, headers)
            response = connection.getresponse()
            data = response.read(MAX_RESPONSE + 1)
            if len(data) > MAX_RESPONSE:
                raise ValueError('Upstream response exceeds bound')
            content_type = response.getheader('Content-Type', 'application/json; charset=utf-8')
            if path == '/' and response.status == 200:
                matched = re.search(r'<meta name="radar-token" content="([A-Za-z0-9_-]{16,200})">', data.decode('utf8'))
                if not matched:
                    raise ValueError('Isolated workspace token unavailable')
                self.upstream_token = matched.group(1)
            return response.status, content_type, data
        finally:
            connection.close()


PUBLIC_NOTICE_JS = r"""/* Additive public quota indicator; does not intercept product handlers. */
(() => {
 'use strict';
 if (typeof window === 'undefined' || typeof document === 'undefined' || !window.publicRadar) return;
 let host = null, timer = null, pending = false, closed = false;
 const finite = v => Number.isSafeInteger(v) && v >= 0 ? v : null;
 function paint(status = {}, error = false) {
  if (!host) return;
  const summary = host.querySelector('[data-public-quota]');
  const detail = host.querySelector('[data-public-detail]');
  const mine = finite(status.session_remaining);
  const shared = finite(status.global_remaining);
  const reqs = finite(status.model_requests_remaining);
  const parts = [];
  if (error) {
   parts.push('暂未读出最新额度，提交 AI 对话时仍由服务端核验。');
  } else {
   if (mine !== null) parts.push(`你今日 AI 对话/抽取余额 ${mine} 次`);
   if (shared !== null) parts.push(`全站今日任务余额 ${shared} 次`);
   if (reqs !== null) parts.push(`底层模型请求剩余 ${reqs} 次`);
   parts.push('每日北京时间 00:00 自动重置。');
  }
  parts.push('本页为公开在线研究空间，已隔离作者私人知识库与本地社交账号；AI 额度用完后所有公开浏览、跟踪与 ETF 分析功能仍可正常使用。');
  summary.textContent = (reqs === 0 || shared === 0)
   ? 'AI 研究对话 · 今日全站额度已用完（次日 00:00 重置）'
   : (mine === 0 ? 'AI 研究对话 · 你今日额度已用完' : (mine !== null ? `AI 研究对话已开启 · 今日余额 ${mine} 次` : 'AI 研究对话已开启'));
  detail.textContent = parts.join('；');
 }
 function plan() { clearTimeout(timer); if (!closed && !document.hidden) timer = setTimeout(refresh, 60000); }
 async function refresh() {
  if (pending || closed || document.hidden) return;
  pending = true;
  try {
   const res = await window.fetch('/public/status', { method: 'GET', credentials: 'same-origin', cache: 'no-store' });
   if (!res.ok) throw new Error('status');
   const val = await res.json();
   if (!val || typeof val !== 'object' || Array.isArray(val)) throw new Error('bad');
   paint(val, false);
  } catch { paint({}, true); } finally { pending = false; plan(); }
 }
 function install() {
  const main = document.querySelector('main'); if (!main) return;
  host = document.createElement('aside'); host.id = 'guest-share-notice'; host.className = 'guest-share-notice';
  host.setAttribute('aria-label', '公开研究工作台说明');
  host.innerHTML = '<div class="guest-share-label"><span class="guest-share-dot" aria-hidden="true"></span><b>叙事雷达 · 公开在线版</b><span>公开数据可自由浏览与研究</span></div><details class="guest-share-quotas"><summary data-public-quota>AI 研究对话已开启</summary><p data-public-detail></p></details>';
  main.prepend(host); paint(window.publicRadar); void refresh();
 }
 document.addEventListener('visibilitychange', () => { clearTimeout(timer); if (!document.hidden) void refresh(); });
 window.addEventListener('pagehide', () => { closed = true; clearTimeout(timer); });
 window.addEventListener('pageshow', () => { if (closed) { closed = false; void refresh(); } });
 if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install, { once: true }); else install();
})();
"""


def strip_dsh_prefix(path: str) -> str:
    if path == DSH_API_PREFIX:
        return '/'
    if path.startswith(DSH_API_PREFIX + '/'):
        return path[len(DSH_API_PREFIX):]
    return path


def validate_request_path(method: str, path: str) -> bool:
    path = strip_dsh_prefix(path)
    if len(path) > 2048 or '\\' in path or '%' in urlsplit(path).path:
        return False
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc or parsed.fragment or not parsed.path.startswith('/') or '..' in parsed.path:
        return False
    if method == 'GET':
        if parsed.path == '/_host/status':
            return not parsed.query
        if parsed.path == '/api/sector-news/channel-materials':
            pairs = parse_qsl(parsed.query, keep_blank_values=True)
            return len(pairs) == 1 and pairs[0][0] == 'job_id' and re.fullmatch(r'news-job-[a-f0-9]{32}', pairs[0][1]) is not None
        if parsed.path in {'/api/sector-news/online/status', '/api/sector-news/settings'}:
            pairs = parse_qsl(parsed.query, keep_blank_values=True)
            return not pairs or (len(pairs) == 1 and pairs[0][0] == 'sector_id' and re.fullmatch(r'[A-Za-z0-9_-]{1,80}', pairs[0][1]) is not None)
        return not parsed.query and (parsed.path == '/' or parsed.path[1:] in STATIC or parsed.path in GET_API)
    return not parsed.query and parsed.path in POST_API


class PublicHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'
    server_version = 'NarrativePublic'
    sys_version = ''

    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(45)

    def client_ip_hash(self) -> str:
        ip = self.client_address[0]
        if self.server.trust_nginx_real_ip and ip == '127.0.0.1':
            forwarded = (self.headers.get('X-Real-IP') or '').strip()
            if forwarded and re.fullmatch(r'[0-9a-fA-F:.]{3,64}', forwarded):
                ip = forwarded
        return sha256(ip.encode('utf8')).hexdigest()[:24]

    def send(self, value, status=200, content_type='application/json; charset=utf-8', *, cookie=None, nonce=None, cache_control='no-store'):
        data = value if isinstance(value, bytes) else (value if isinstance(value, str) else canonical(value)).encode('utf8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', cache_control)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        script = "'self'" + (" 'nonce-" + nonce + "'" if nonce else '')
        self.send_header(
            'Content-Security-Policy',
            "default-src 'self'; script-src " + script + "; style-src 'self' 'unsafe-inline'; img-src 'self' https: data:; media-src 'self' https: blob:; connect-src 'self'; frame-src https:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
        )
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def expected_origin(self) -> str | None:
        hosts = self.headers.get_all('Host', [])
        if len(hosts) != 1:
            return None
        host = hosts[0].lower()
        local = f'http://127.0.0.1:{self.server.server_port}'
        for origin in (local, *self.server.allowed_origins):
            if host == urlsplit(origin).netloc.lower():
                return origin
        return None

    def authorized_origin(self, *, post: bool = False) -> str | None:
        expected = self.expected_origin()
        origins = self.headers.get_all('Origin', [])
        if not expected or len(origins) > 1 or (post and origins != [expected]) or (origins and origins[0].lower() != expected):
            self.send({'error': '请从网站页面内发起操作。'}, 403)
            return None
        return expected

    def get_session(self):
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
            now = self.server.clock()
            session = self.server.state['sessions'].get(key)
            if not session or session.get('expires_at', 0) <= now:
                return None
            session['last_seen'] = now
            return key, session

    def ensure_session(self, expected_origin: str):
        existing = self.get_session()
        if existing:
            return existing[0], existing[1], None
        with self.server.lock:
            token, key, session = self.server.create_session_locked()
        secure = '; Secure' if expected_origin.startswith('https://') else ''
        cookie = f'{COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}{secure}'
        return key, session, cookie

    def do_GET(self):
        expected = self.authorized_origin()
        if not expected:
            return
        if self.path == '/favicon.ico':
            self.send(b'', 204, 'image/x-icon', cache_control='public, max-age=86400')
            return
        if self.path in WEB_STATIC:
            rel, ctype = WEB_STATIC[self.path]
            try:
                asset = (self.server.web_root / rel).resolve()
                if not asset.is_relative_to(self.server.web_root):
                    raise ValueError('Web asset outside root')
                self.send(asset.read_bytes(), content_type=ctype, cache_control='public, max-age=600')
            except (OSError, ValueError):
                self.send({'error': '前端运行时资源尚未就绪，请检查部署脚本。'}, 503)
            return
        if self.path == '/public-notice.js':
            self.send(PUBLIC_NOTICE_JS, content_type='text/javascript; charset=utf-8', cache_control='public, max-age=300')
            return
        if self.path == '/guest-share.css':
            try:
                self.send((self.server.frontend_root / 'guest-share.css').read_bytes(), content_type='text/css; charset=utf-8', cache_control='public, max-age=300')
            except OSError:
                self.send({'error': '样式资源未就绪。'}, 503)
            return
        if self.path == '/public/status':
            _, session, cookie = self.ensure_session(expected)
            with self.server.lock:
                quota = self.server.quota_for(session, self.client_ip_hash())
                result = {**quota, 'public': True, 'chat_enabled': True}
                if self.server.provider_status:
                    try:
                        provider = self.server.provider_status()
                        if isinstance(provider, dict):
                            result.update({k: provider[k] for k in ('model_requests_remaining', 'tool_requests_remaining') if isinstance(provider.get(k), int)})
                    except Exception:
                        pass
            self.send(result, cookie=cookie)
            return
        upstream_path = strip_dsh_prefix(self.path)
        if upstream_path == '/_host/status':
            _, session, cookie = self.ensure_session(expected)
            with self.server.lock:
                quota = self.server.quota_for(session, self.client_ip_hash())
            self.send(
                {
                    'host': {
                        'ready': True,
                        'managed': False,
                        'port': self.server.upstream_port,
                        'projectRoot': '公开隔离在线研究工作台（已隔离本机私有资料）',
                        'startedAt': self.server.started_at,
                        'lastError': '',
                    },
                    'public': True,
                    'quota': quota,
                },
                cookie=cookie,
            )
            return
        if not validate_request_path('GET', self.path):
            self.send({'error': '此路径未开放。'}, 403)
            return
        if upstream_path[1:] in STATIC:
            try:
                asset = (self.server.frontend_root / upstream_path[1:]).resolve()
                if asset.parent != self.server.frontend_root:
                    raise ValueError('Asset outside root')
                self.send(
                    asset.read_bytes(),
                    content_type='text/css; charset=utf-8' if asset.suffix == '.css' else 'text/javascript; charset=utf-8',
                    cache_control='public, max-age=300',
                )
            except (OSError, ValueError):
                self.send({'error': '界面资源暂未读出，请刷新页面。'}, 503)
            return
        if upstream_path == '/':
            _, session, cookie = self.ensure_session(expected)
            dsh_index = self.server.web_root / 'index.html'
            if dsh_index.is_file():
                page = dsh_index.read_text(encoding='utf8').replace('__CSRF__', session['csrf'])
                self.send(page, 200, 'text/html; charset=utf-8', cookie=cookie)
                return
            try:
                status, content_type, data = self.server.fetch_upstream('/')
                nonce = None
                if status == 200:
                    nonce = secrets.token_urlsafe(20)
                    with self.server.lock:
                        quota = self.server.quota_for(session, self.client_ip_hash())
                    page = data.decode('utf8').replace(self.server.upstream_token, session['csrf'])
                    config = canonical({'public': True, 'chatEnabled': True, **quota}).replace('<', '\\u003c')
                    page = page.replace('<head>', f'<head><script nonce="{nonce}">window.publicRadar={config};</script><script src="/public-notice.js"></script>', 1)
                    page = page.replace('</head>', '<link rel="stylesheet" href="/guest-share.css"></head>', 1)
                    data = page.encode('utf8')
                self.send(data, status, content_type, cookie=cookie, nonce=nonce)
            except Exception:
                self.send({'error': '公开工作台暂时无法连接，请稍后刷新。'}, 502)
            return
        try:
            status, content_type, data = self.server.fetch_upstream(upstream_path)
            self.send(data, status, content_type)
        except Exception:
            self.send({'error': '公开工作台暂时无法连接，请稍后刷新。'}, 502)

    def read_body(self, maximum: int, content_type: str) -> bytes:
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
            raise ValueError('Bounded request required')
        size = int(self.headers['Content-Length'])
        if not 0 < size <= maximum or self.headers.get('Content-Type', '').split(';')[0].strip().lower() != content_type:
            raise ValueError('Invalid bounded body')
        body = self.rfile.read(size)
        if len(body) != size:
            raise ValueError('Incomplete request')
        return body

    def do_POST(self):
        if not self.authorized_origin(post=True):
            return
        identity = self.get_session()
        if not identity:
            self.send({'error': '会话已过期，请刷新页面后再操作。'}, 401)
            return
        key, session = identity
        tokens = self.headers.get_all('X-Narrative-CSRF', [])
        if len(tokens) != 1 or not hmac.compare_digest(tokens[0], session['csrf']):
            self.send({'error': '请刷新页面后再操作。'}, 403)
            return
        upstream_path = strip_dsh_prefix(self.path)
        if upstream_path == '/_host/restart':
            self.send({'error': '公开在线版不支持由访客重启服务器进程。'}, 403)
            return
        if not validate_request_path('POST', self.path):
            self.send({'error': '此功能在公开在线版未开放。'}, 403)
            return
        try:
            raw = self.read_body(MAX_BODY, 'application/json')
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError('Object required')
            normalized = canonical(body).encode('utf8')
            paid = is_model_start(upstream_path, body)
        except Exception:
            self.send({'error': '请提交有效且大小适当的请求数据。'}, 400)
            return

        ip_hash = self.client_ip_hash()
        task_key = None
        locked = False
        if paid:
            payload_hash = sha256(normalized).hexdigest()
            request_id = body.get('request_id')
            identity_hash = str(request_id) if isinstance(request_id, str) and len(request_id) <= 100 else payload_hash
            task_key = sha256((key + '\n' + upstream_path + '\n' + identity_hash).encode()).hexdigest()
            with self.server.lock:
                self.server.rollover_if_needed()
                previous = self.server.state['tasks'].get(task_key)
                if previous:
                    if previous['payload_hash'] != payload_hash:
                        self.send({'error': '同一模型请求不能更改内容。'}, 409)
                    elif previous.get('response'):
                        resp = previous['response']
                        self.send(resp['body'], resp['status'], resp['content_type'])
                    else:
                        self.send({'error': '此模型请求已提交，未重复发送，请查看已有任务。', **self.server.quota_for(session, ip_hash)}, 409)
                    return
                if upstream_path == '/api/agent/act':
                    try:
                        status, kind, data = self.server.fetch_upstream('/api/agent/news-preflight', normalized)
                        preflight = json.loads(data) if status == 200 and 'json' in kind else {}
                        if not isinstance(preflight, dict):
                            preflight = {}
                    except Exception:
                        preflight = {}
                    if preflight.get('will_start_model') is False and isinstance(preflight.get('result'), dict):
                        self.send(preflight['result'])
                        return
                    if preflight.get('will_start_model') is not True:
                        self.send({'error': '请先核对日报采集设置；尚未调用模型。', 'task_started': False}, 503)
                        return
                elif upstream_path == '/api/sector-news/online/start':
                    sector = body.get('sector_id')
                    if not isinstance(sector, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', sector):
                        self.send({'error': '请选择一只自选 ETF。', 'task_started': False}, 400)
                        return
                    try:
                        status, kind, data = self.server.fetch_upstream('/api/sector-news/settings?' + urlencode({'sector_id': sector}))
                        setup = json.loads(data).get('settings', {}) if status == 200 and 'json' in kind else None
                    except Exception:
                        setup = None
                    if not isinstance(setup, dict):
                        self.send({'error': '日报采集设置暂时无法核对；尚未启动模型。', 'task_started': False}, 503)
                        return
                    code = 'news_setup_required' if not setup.get('configured') else 'news_setup_changed'
                    if not setup.get('configured') or setup.get('settings_hash') != body.get('settings_hash'):
                        self.send({'error': '请先确认信源清单和中英文检索词，再预览生成日报。', 'code': code, 'task_started': False}, 409)
                        return
                quota = self.server.quota_for(session, ip_hash)
                if quota['session_remaining'] <= 0 or quota['global_remaining'] <= 0:
                    self.send({'error': '今日 AI 研究对话额度已用完（北京时间次日 00:00 自动重置）；其余浏览与分析功能仍可正常使用。', **quota}, 429)
                    return
                if not self.server.model_lock.acquire(False):
                    self.send({'error': '另一位访客的模型任务正在提交，请稍后再试。', **quota}, 429)
                    return
                locked = True
                today = self.server.state['day']
                if session.get('day') != today:
                    session['day'] = today
                    session['task_count'] = 0
                self.server.state['tasks'][task_key] = {
                    'payload_hash': payload_hash,
                    'status': 'reserved',
                    'path': upstream_path,
                    'created_at': self.server.clock(),
                }
                self.server.state['daily_task_count'] += 1
                session['task_count'] += 1
                self.server.state['ip_counts'][ip_hash] = self.server.state['ip_counts'].get(ip_hash, 0) + 1
                self.server.persist()
        try:
            status, content_type, data = self.server.fetch_upstream(upstream_path, normalized)
            if task_key:
                with self.server.lock:
                    task = self.server.state['tasks'][task_key]
                    if 'json' not in content_type or len(data) > 500_000:
                        task.update(status='uncertain', error='提交已执行，回执尚待核对。')
                    else:
                        result = json.loads(data)
                        not_started = (
                            (
                                upstream_path == '/api/sector-news/online/start'
                                and status == 409
                                and content_type.split(';', 1)[0].strip().lower() == 'application/json'
                                and isinstance(result, dict)
                                and result.get('code') in {'news_setup_required', 'news_setup_changed'}
                                and result.get('task_started') is False
                            )
                            or (
                                upstream_path == '/api/chat/run'
                                and status == 400
                                and content_type.split(';', 1)[0].strip().lower() == 'application/json'
                                and isinstance(result, dict)
                                and 'job_id' not in result
                            )
                        )
                        if not_started and task.get('status') == 'reserved' and not task.get('reservation_released'):
                            self.server.state['daily_task_count'] = max(0, self.server.state['daily_task_count'] - 1)
                            session['task_count'] = max(0, session['task_count'] - 1)
                            self.server.state['ip_counts'][ip_hash] = max(0, self.server.state['ip_counts'].get(ip_hash, 1) - 1)
                            task.update(status='not_started', reservation_released=True)
                        else:
                            task.update(status='submitted')
                        task['response'] = {'status': status, 'content_type': content_type, 'body': result}
                    self.server.persist()
            self.send(data, status, content_type)
        except Exception:
            if task_key:
                with self.server.lock:
                    self.server.state['tasks'][task_key].update(status='uncertain', error='连接中断，任务可能已提交，系统未自动重试。')
                    self.server.persist()
            self.send({'error': '请求未返回，模型任务可能已提交，请先查看已有记录。'}, 502)
        finally:
            if locked:
                self.server.model_lock.release()

    def do_OPTIONS(self):
        self.send({'error': '跨站访问未开放。'}, 403)


def main():
    parser = argparse.ArgumentParser(description='Public open-access gateway for Narrative Radar.')
    parser.add_argument('--state-dir', type=Path, required=True)
    parser.add_argument('--public-origin', action='append', required=True, help='Exact allowed origin, e.g. http://47.100.253.118:8080')
    parser.add_argument('--port', type=int, default=8787)
    parser.add_argument('--upstream-port', type=int, default=8788)
    parser.add_argument('--frontend-root', type=Path, default=None)
    parser.add_argument('--daily-global-limit', type=int, default=30)
    parser.add_argument('--daily-visitor-limit', type=int, default=5)
    parser.add_argument('--relay-port', type=int, default=8789)
    parser.add_argument('--relay-token-file', type=Path, default=None)
    parser.add_argument('--trust-nginx-real-ip', action='store_true')
    args = parser.parse_args()

    provider_status = None
    if args.relay_token_file:
        token_path = args.relay_token_file

        def read_provider():
            if not token_path.is_file():
                return None
            return fetch_relay_status(args.relay_port, token_path.read_text(encoding='utf8').strip())

        provider_status = read_provider

    server = PublicGateway(
        ('127.0.0.1', args.port),
        args.state_dir,
        public_origins=args.public_origin,
        upstream_port=args.upstream_port,
        frontend_root=args.frontend_root,
        daily_global_limit=args.daily_global_limit,
        daily_visitor_limit=args.daily_visitor_limit,
        trust_nginx_real_ip=args.trust_nginx_real_ip,
        provider_status=provider_status,
    )
    print(json.dumps({'gateway_port': server.server_port, 'public_origins': list(server.allowed_origins)}, ensure_ascii=False), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
