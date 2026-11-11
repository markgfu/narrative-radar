"""One session, one frozen personal pool; no model access to feed URLs/settings."""
import json
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from .research import PersonalTools


def create_personal_server(snapshot,session_id):
    tool=PersonalTools(snapshot,session_id);lock=threading.Lock()
    routes={'/get_subscription_context':set(),
            '/get_subscription_document':{'item_id','version_id'},
            '/search_subscriptions':{'query','limit'}}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def send(self,value,status=200):
            raw=json.dumps(value,ensure_ascii=False).encode('utf8')
            self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def do_GET(self):
            if self.path!='/health' or self.headers.get('Host')!=f'127.0.0.1:{self.server.server_port}':self.send({},404);return
            self.send({'session_id':session_id,'read_only':True})
        def do_POST(self):
            if self.path not in routes or self.headers.get('Host')!=f'127.0.0.1:{self.server.server_port}':self.send({},404);return
            try:
                size=int(self.headers.get('Content-Length','0'))
                if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type')!='application/json' or not 0<size<=8192:
                    raise ValueError('需要有界JSON参数')
                self.connection.settimeout(10);args=json.loads(self.rfile.read(size))
                if not isinstance(args,dict) or set(args)-routes[self.path]:raise ValueError('资料范围由本机固定')
                with lock:result=getattr(tool,self.path[1:])(**args)
                self.send(result)
            except (ValueError,TypeError):self.send({'error':'只读检索参数或范围无效'},400)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.daemon_threads=True;server.tool=tool
    return server
