"""Single-session loopback service for an isolated Harness prototype.

Not a multi-user gateway. Each Harness session needs its own server instance.
"""
import argparse
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from backend.text.corpus import load_corpus
from backend.text.tools import TextTools

ROOT = Path(__file__).resolve().parent


def create_server(documents, scope, session_id, port=0, index_path=None, catalog_snapshot=None,market_snapshot=None,chat_context=None,knowledge_snapshot=None,reader_snapshot=None):
    if index_path is None:
        tool = TextTools(documents, scope, session_id)
    else:
        from backend.retrieval.tools import ResearchTools
        tool = ResearchTools(documents, scope, session_id, index_path, max_calls=6,
            catalog_snapshot=catalog_snapshot,market_snapshot=market_snapshot,chat_context=chat_context,knowledge_snapshot=knowledge_snapshot,reader_snapshot=reader_snapshot)
    routes = {'/search_documents': ('search_documents', {'query','platform','limit','include_unknown_time'})}
    if index_path is not None:
        routes.update({
            '/search_evidence': ('search_evidence', {'query','platform','source','limit','include_unknown_time'}),
            '/search_methods': ('search_methods', {'query','source','limit'}),
            '/get_passage': ('get_passage', {'item_id','body_hash','start','end','library','include_unknown_time'}),
        })
        if chat_context:routes['/get_chat_context']=('get_chat_context',set())
        if reader_snapshot is not None:
            routes['/get_reader_passage']=('get_reader_passage',{'item_id','version_id','body_hash','start','end'})
        if knowledge_snapshot and knowledge_snapshot.get('enabled',True) is True and knowledge_snapshot.get('items'):
            routes.update({'/search_knowledge':('search_knowledge',{'query','limit'}),
                '/get_knowledge_passage':('get_knowledge_passage',{'item_id','body_hash','start','end'})})
        if catalog_snapshot:
            routes.update({
                '/get_narrative': ('get_narrative', {'narrative_id'}),
                '/get_narrative_timeline': ('get_narrative_timeline', {'narrative_id'}),
            })
            if market_snapshot:
                routes['/get_market_context'] = ('get_market_context', {'narrative_id'})
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path != '/health' or self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}':
                self.send_error(404); return
            raw = json.dumps({'session_id': session_id, 'read_only': True}).encode('utf8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers(); self.wfile.write(raw)

        def do_POST(self):
            if self.path not in routes:
                self.send_error(404); return
            try:
                if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type') != 'application/json':
                    raise ValueError('JSON with Content-Length required')
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 8192:
                    raise ValueError('Request body must be between 1 and 8192 bytes')
                self.connection.settimeout(10)
                args = json.loads(self.rfile.read(length))
                method, allowed = routes[self.path]
                if not isinstance(args, dict) or set(args) - allowed:
                    raise ValueError('Research scope and session are server-owned')
                with lock:
                    result = getattr(tool, method)(**args)
                status = 200
            except (ValueError, TypeError, TimeoutError) as error:
                result = {'error': str(error)}; status = 400
            raw = json.dumps(result, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers(); self.wfile.write(raw)

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    server.tool = tool
    return server


def main():
    parser = argparse.ArgumentParser(description='Local, isolated single-session text service')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--session', default=None)
    parser.add_argument('--scope', type=Path, default=ROOT/'config/text_scope.json')
    parser.add_argument('--retrieval-index', type=Path, default=None)
    parser.add_argument('--method-as-of', default=None)
    args = parser.parse_args()
    docs = load_corpus(ROOT/'data/text/documents.jsonl')
    scope = json.loads(args.scope.read_text(encoding='utf-8'))
    if args.retrieval_index is not None:
        from backend.retrieval.store import RetrievalStore
        scope['method_as_of'] = args.method_as_of or RetrievalStore(args.retrieval_index).manifest['built_at']
    server = create_server(docs, scope, args.session or str(uuid.uuid4()), args.port, args.retrieval_index)
    print(json.dumps({'endpoint': 'http://127.0.0.1:' + str(server.server_port),
                      'session': server.tool.session_id, 'max_calls': 6}, ensure_ascii=False), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
