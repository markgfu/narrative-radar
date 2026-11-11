"""Standalone loopback subscription page; existing narrative server stays separate."""
import argparse
import base64
import binascii
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets

from subscriptions_cli import DEFAULT_DB, ROOT
from backend.subscriptions.store import SubscriptionStore, brief_text


def create_subscription_server(db_path=DEFAULT_DB, port=0):
    store = SubscriptionStore(db_path)
    csrf = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, value, status=200, content_type='application/json; charset=utf-8'):
            raw = (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)).encode('utf8')
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}':
                self.send({'error': '仅限本机访问'}, 403)
                return
            if self.path == '/':
                self.send((ROOT / 'frontend/subscriptions.html').read_text(encoding='utf8').replace('__CSRF__', csrf),
                          content_type='text/html; charset=utf-8')
            elif self.path == '/api/state':
                self.send({'sources': store.list(), 'mode': 'single_local_user',
                           'scheduler_enabled': False, 'narrative_analysis_completed': False})
            else:
                self.send({'error': '找不到页面'}, 404)

        def do_POST(self):
            origin = f'http://127.0.0.1:{self.server.server_port}'
            if (self.headers.get('Host') != origin.removeprefix('http://') or self.headers.get('Origin') != origin
                or not secrets.compare_digest(self.headers.get('X-Subscription-CSRF', ''), csrf)):
                self.send({'error': '请求需要来自本机订阅页面'}, 403)
                return
            try:
                if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type') != 'application/json':
                    raise ValueError('需要JSON请求')
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 3_000_000:
                    raise ValueError('请求内容超出上限')
                self.connection.settimeout(10)
                a = json.loads(self.rfile.read(size))
                if not isinstance(a, dict):
                    raise ValueError('请求结构不正确')
                if self.path == '/api/add':
                    if set(a) != {'name', 'kind', 'url', 'tags', 'use_brief', 'use_narrative'}:
                        raise ValueError('订阅信息不完整')
                    result = store.add(**a)
                elif self.path == '/api/pause':
                    if set(a) != {'source_id', 'paused'}:
                        raise ValueError('暂停信息不完整')
                    result = store.pause(**a)
                elif self.path == '/api/refresh':
                    if set(a) != {'source_id'}:
                        raise ValueError('请选择订阅')
                    result = store.refresh(a['source_id'])
                elif self.path == '/api/import':
                    if set(a) != {'source_id', 'xml_base64'} or not isinstance(a['xml_base64'], str):
                        raise ValueError('请选择订阅XML文件')
                    result = store.ingest(a['source_id'], base64.b64decode(a['xml_base64'], validate=True))
                elif self.path == '/api/digest':
                    if set(a) != {'cadence'}:
                        raise ValueError('请选择日报或周报')
                    result = store.digest(a['cadence'])
                    result = {'text': brief_text(result), 'report': result}
                else:
                    self.send({'error': '找不到操作'}, 404)
                    return
                self.send(result)
            except (ValueError, TypeError, KeyError, binascii.Error):
                # Do not echo source URL/token/remote text through error messages.
                self.send({'error': '操作未完成，请检查订阅字段、正式RSS地址和网络；读取失败不表示没有内容'}, 400)
            except Exception:
                self.send({'error': '本机订阅服务未完成操作，请查看信源状态后再试'}, 500)

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    server.store = store
    return server


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--port', type=int, default=8771)
    p.add_argument('--db', default=DEFAULT_DB)
    a = p.parse_args()
    server = create_subscription_server(a.db, a.port)
    print(json.dumps({'url': f'http://127.0.0.1:{server.server_port}', 'mode': 'local_subscriptions_manual_only'}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
