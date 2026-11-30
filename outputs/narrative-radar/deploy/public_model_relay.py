"""Loopback-only daily spending boundary for public DeepSeek Harness deployment.

Keeps the real DEEPSEEK_API_KEY strictly outside the public workspace directory,
enforces daily Asia/Shanghai quotas for model and web-tool calls, bounds
max_tokens, and serializes concurrent model calls to protect 1 GiB RAM servers.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import threading
import time

SHANGHAI_TZ = timezone(timedelta(hours=8))
PATHS = {
    '/chat/completions': 'model',
    '/v1/chat/completions': 'model',
    '/v1/tools/search': 'tool',
    '/v1/tools/fetch': 'tool',
}


def packed(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf8')


def shanghai_day(now: float) -> str:
    return datetime.fromtimestamp(now, SHANGHAI_TZ).strftime('%Y-%m-%d')


def load_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        text = line.strip()
        if not text or text.startswith('#') or '=' not in text:
            continue
        key, value = text.split('=', 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


class DailyBudget:
    """Durable daily-reset spending counter keyed by Asia/Shanghai calendar date."""

    def __init__(self, path: Path, *, model_limit: int = 60, tool_limit: int = 120, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.model_limit = max(0, int(model_limit))
        self.tool_limit = max(0, int(tool_limit))
        self.lock = threading.RLock()
        if self.path.exists():
            self.state = json.loads(self.path.read_text(encoding='utf8'))
        else:
            self.state = {
                'version': 2,
                'day': shanghai_day(self.clock()),
                'model_limit': self.model_limit,
                'tool_limit': self.tool_limit,
                'model_used': 0,
                'tool_used': 0,
                'receipts': [],
            }
        self._rollover_locked()
        self.save()

    def _rollover_locked(self) -> None:
        today = shanghai_day(self.clock())
        self.state['model_limit'] = self.model_limit
        self.state['tool_limit'] = self.tool_limit
        if self.state.get('day') != today:
            self.state['day'] = today
            self.state['model_used'] = 0
            self.state['tool_used'] = 0
            self.state['receipts'] = []

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + '.' + secrets.token_hex(4) + '.tmp')
        temporary.write_bytes(packed(self.state))
        temporary.replace(self.path)

    def view(self) -> dict:
        with self.lock:
            self._rollover_locked()
            return {
                'day': self.state['day'],
                'model_limit': self.state['model_limit'],
                'tool_limit': self.state['tool_limit'],
                'model_used': self.state['model_used'],
                'tool_used': self.state['tool_used'],
                'model_requests_remaining': max(0, self.state['model_limit'] - self.state['model_used']),
                'tool_requests_remaining': max(0, self.state['tool_limit'] - self.state['tool_used']),
            }

    def reserve(self, kind: str, body: bytes) -> str:
        with self.lock:
            self._rollover_locked()
            if self.state[kind + '_used'] >= self.state[kind + '_limit']:
                raise OverflowError('今日公开模型或网页工具额度已用完，北京时间次日 00:00 自动重置')
            receipt_id = secrets.token_hex(12)
            receipt = {
                'id': receipt_id,
                'kind': kind,
                'body_sha256': sha256(body).hexdigest(),
                'started_at': self.clock(),
                'status': 'reserved',
            }
            self.state[kind + '_used'] += 1
            # Keep receipts bounded to avoid unbounded disk growth on long-running servers.
            self.state['receipts'] = (self.state.get('receipts') or [])[-499:] + [receipt]
            self.save()
            return receipt_id

    def finish(self, identity: str, status: str) -> None:
        with self.lock:
            for row in reversed(self.state.get('receipts') or []):
                if row['id'] == identity:
                    row.update(status=status, finished_at=self.clock())
                    self.save()
                    return


def sanitize_model_payload(path: str, raw: bytes, *, allowed_models: set[str], max_output_tokens: int) -> tuple[str, bytes]:
    if path not in PATHS:
        raise PermissionError('Unsupported official API path')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('JSON object required')
    kind = PATHS[path]
    if kind == 'model':
        model = value.get('model')
        if model not in allowed_models:
            raise ValueError('Model not permitted by relay policy')
        maximum = value.get('max_tokens', max_output_tokens)
        if type(maximum) is not int or maximum < 1:
            raise ValueError('Invalid max_tokens')
        value['max_tokens'] = min(maximum, max_output_tokens)
    return kind, packed(value)


def resolve_api_key(env_file: Path | None = None) -> str:
    direct = os.environ.get('DEEPSEEK_API_KEY', '').strip()
    if direct:
        return direct
    if env_file and env_file.is_file():
        loaded = load_env_file(env_file).get('DEEPSEEK_API_KEY', '').strip()
        if loaded:
            return loaded
    raise ValueError('DEEPSEEK_API_KEY is required via environment variable or --env-file')


def ensure_relay_token(directory: Path) -> str:
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    token_path = directory / 'relay-token.txt'
    if token_path.exists():
        token = token_path.read_text(encoding='utf8').strip()
    else:
        token = secrets.token_urlsafe(32)
        token_path.write_text(token, encoding='utf8')
        try:
            os.chmod(token_path, 0o600)
        except OSError:
            pass
    if not token or len(token) > 200:
        raise ValueError('Invalid local relay credential')
    return token


def create_public_relay(
    directory: Path,
    *,
    port: int = 8789,
    api_key: str | None = None,
    env_file: Path | None = None,
    model_limit: int = 60,
    tool_limit: int = 120,
    max_output_tokens: int = 4500,
    allowed_models: set[str] | None = None,
    transport=None,
    clock=time.time,
):
    directory = Path(directory).resolve()
    token = ensure_relay_token(directory)
    budget = DailyBudget(directory / 'relay-budget.json', model_limit=model_limit, tool_limit=tool_limit, clock=clock)
    secret = api_key if api_key is not None else resolve_api_key(env_file)
    permitted = set(allowed_models or {'deepseek-flash', 'deepseek-chat', 'deepseek-reasoner'})

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass  # Never log Authorization headers or prompts.

        def send_json(self, value, status=200):
            body = packed(value)
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def allowed(self) -> bool:
            return (
                self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'
                and secrets.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token)
            )

        def do_GET(self):
            if not self.allowed():
                return self.send_json({'error': 'Unauthorized local model relay'}, 401)
            if self.path == '/budget':
                return self.send_json(budget.view())
            if self.path != '/models':
                return self.send_json({'error': 'Not found'}, 404)
            self.forward('GET', '/models', None, None)

        def do_POST(self):
            if not self.allowed():
                return self.send_json({'error': 'Unauthorized local model relay'}, 401)
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if self.headers.get('Transfer-Encoding') or not 0 < length <= 2_000_000:
                    raise ValueError('Bounded request required')
                self.connection.settimeout(12)
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError('Incomplete body')
                kind, body = sanitize_model_payload(
                    self.path, raw, allowed_models=permitted, max_output_tokens=max_output_tokens
                )
                if not self.server.upstream_lock.acquire(False):
                    return self.send_json(
                        {'error': {'message': '另一位访客的模型或网页工具请求正在执行，请稍后再试', 'type': 'public_busy'}},
                        429,
                    )
                try:
                    identity = budget.reserve(kind, body)
                except Exception:
                    self.server.upstream_lock.release()
                    raise
            except PermissionError:
                return self.send_json({'error': {'message': 'Unsupported official API path', 'type': 'forbidden'}}, 403)
            except OverflowError as exc:
                return self.send_json({'error': {'message': str(exc), 'type': 'daily_quota_exhausted'}}, 429)
            except Exception:
                return self.send_json({'error': {'message': 'Invalid bounded model request', 'type': 'invalid_request'}}, 400)
            self.forward('POST', self.path, body, identity)

        def forward(self, method: str, path: str, body: bytes | None, identity: str | None):
            connection = None
            headers_sent = False
            try:
                if transport:
                    status, headers, payload = transport(method, path, body)
                    if identity:
                        budget.finish(identity, str(status))
                    self.send_response(status)
                    self.send_header('Content-Type', headers.get('Content-Type', 'application/json; charset=utf-8'))
                    self.send_header('Content-Length', str(len(payload)))
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                headers = {
                    'Authorization': 'Bearer ' + secret,
                    'Accept': self.headers.get('Accept', '*/*'),
                    'Connection': 'close',
                }
                if body is not None:
                    headers['Content-Type'] = 'application/json'
                    headers['Content-Length'] = str(len(body))
                connection = http.client.HTTPSConnection('api.deepseek.com', 443, timeout=180)
                connection.request(method, path, body, headers)
                response = connection.getresponse()
                self.send_response(response.status)
                for name in ('Content-Type', 'Cache-Control', 'X-Accel-Buffering'):
                    value = response.getheader(name)
                    if value:
                        self.send_header(name, value)
                content_length = response.getheader('Content-Length')
                if content_length and content_length.isdigit():
                    self.send_header('Content-Length', content_length)
                else:
                    self.send_header('Connection', 'close')
                self.end_headers()
                headers_sent = True
                while chunk := response.read(8192):
                    self.wfile.write(chunk)
                    self.wfile.flush()
                if identity:
                    budget.finish(identity, str(response.status))
            except Exception:
                if identity:
                    budget.finish(identity, 'upstream_error')
                if not headers_sent:
                    self.send_json({'error': {'message': '上游模型服务暂时不可用，请稍后再试', 'type': 'relay_error'}}, 502)
            finally:
                if connection:
                    with closing(connection):
                        pass
                if identity:
                    self.server.upstream_lock.release()

    class RelayServer(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    server = RelayServer(('127.0.0.1', port), Handler)
    server.budget = budget
    server.relay_token = token
    server.upstream_lock = threading.Lock()
    return server


def main():
    parser = argparse.ArgumentParser(description='Daily-bounded local DeepSeek relay for public web deployment.')
    parser.add_argument('--state-dir', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8789)
    parser.add_argument('--env-file', type=Path, default=None)
    parser.add_argument('--model-limit', type=int, default=100000)
    parser.add_argument('--tool-limit', type=int, default=200000)
    parser.add_argument('--max-output-tokens', type=int, default=4500)
    parser.add_argument('--allowed-models', default='deepseek-flash,deepseek-chat,deepseek-reasoner')
    args = parser.parse_args()
    models = {m.strip() for m in args.allowed_models.split(',') if m.strip()}
    server = create_public_relay(
        args.state_dir,
        port=args.port,
        env_file=args.env_file,
        model_limit=args.model_limit,
        tool_limit=args.tool_limit,
        max_output_tokens=args.max_output_tokens,
        allowed_models=models,
    )
    print(json.dumps({'relay_port': server.server_port, 'daily_model_limit': args.model_limit, 'daily_tool_limit': args.tool_limit}, ensure_ascii=False), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
