"""Loopback-only, durable spending boundary for an isolated guest workspace."""
from contextlib import closing
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import argparse
import http.client
import json
from pathlib import Path
import secrets
import threading
import time

ROOT=Path(__file__).resolve().parent
PATHS={'/chat/completions':'model','/v1/chat/completions':'model',
       '/v1/tools/search':'tool','/v1/tools/fetch':'tool'}

def packed(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf8')

class Budget:
    def __init__(self,path,model_limit=20,tool_limit=60,expires_at=None):
        self.path=Path(path);self.lock=threading.RLock()
        if self.path.exists():self.state=json.loads(self.path.read_text(encoding='utf8'))
        else:
            self.state={'version':1,'model_limit':model_limit,'tool_limit':tool_limit,'model_used':0,'tool_used':0,
                        'expires_at':expires_at or time.time()+8*3600,'receipts':[]}
            self.save()
    def save(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temporary=self.path.with_suffix('.tmp');temporary.write_bytes(packed(self.state));temporary.replace(self.path)
    def view(self):
        with self.lock:
            return {key:self.state[key]for key in ('model_limit','tool_limit','model_used','tool_used','expires_at')}
    def reserve(self,kind,body):
        with self.lock:
            if time.time()>=self.state['expires_at']:raise PermissionError('演示分享已到期')
            if self.state[kind+'_used']>=self.state[kind+'_limit']:raise OverflowError('本次临时演示的模型或网页工具额度已用完')
            receipt={'id':secrets.token_hex(12),'kind':kind,'body_sha256':sha256(body).hexdigest(),'started_at':time.time(),'status':'reserved'}
            self.state[kind+'_used']+=1;self.state['receipts'].append(receipt);self.save()
            return receipt['id']
    def finish(self,identity,status):
        with self.lock:
            receipt=next(row for row in self.state['receipts']if row['id']==identity)
            receipt.update(status=status,finished_at=time.time());self.save()

def create_relay(directory,port=8789,api_key=None,transport=None,expires_at=None):
    directory=Path(directory).resolve();directory.mkdir(parents=True,exist_ok=True)
    token_path=directory/'relay-token.txt'
    if token_path.exists():token=token_path.read_text(encoding='utf8').strip()
    else:token=secrets.token_urlsafe(32);token_path.write_text(token,encoding='utf8')
    if not token or len(token)>200:raise ValueError('Invalid local relay credential')
    budget=Budget(directory/'relay-budget.json',expires_at=expires_at)
    if api_key is None:
        from harness.run_qa import load_config
        api_key=load_config(ROOT/'harness/.env.local')['DEEPSEEK_API_KEY']
    class Handler(BaseHTTPRequestHandler):
        protocol_version='HTTP/1.1'
        def log_message(self,*args):pass
        def send_json(self,value,status=200):
            body=packed(value);self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body)
        def allowed(self):
            return (self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
                    and secrets.compare_digest(self.headers.get('Authorization',''),'Bearer '+token))
        def do_GET(self):
            if not self.allowed():return self.send_json({'error':'Unauthorized local model relay'},401)
            if self.path=='/budget':return self.send_json(budget.view())
            if self.path!='/models':return self.send_json({'error':'Not found'},404)
            if time.time()>=budget.state['expires_at']:return self.send_json({'error':'演示已到期'},403)
            self.forward('GET','/models',None,None)
        def do_POST(self):
            if not self.allowed():return self.send_json({'error':'Unauthorized local model relay'},401)
            if self.path not in PATHS:return self.send_json({'error':'Unsupported official API path'},403)
            try:
                length=int(self.headers.get('Content-Length','0'))
                if self.headers.get('Transfer-Encoding')or not 0<length<=2_000_000:raise ValueError()
                self.connection.settimeout(12);raw=self.rfile.read(length)
                if len(raw)!=length:raise ValueError()
                value=json.loads(raw)
                if not isinstance(value,dict):raise ValueError()
                kind=PATHS[self.path]
                if kind=='model':
                    if value.get('model')!='deepseek-flash':raise ValueError()
                    maximum=value.get('max_tokens',6500)
                    if type(maximum)is not int or maximum<1:raise ValueError()
                    value['max_tokens']=min(maximum,6500)
                body=packed(value)
                if not self.server.upstream_lock.acquire(False):
                    return self.send_json({'error':{'message':'另一模型或网页工具请求正在进行，请稍后操作','type':'guest_busy'}},429)
                try:identity=budget.reserve(kind,body)
                except Exception:self.server.upstream_lock.release();raise
            except PermissionError:return self.send_json({'error':{'message':'临时演示已到期','type':'guest_expired'}},403)
            except OverflowError:return self.send_json({'error':{'message':'临时演示调用额度已用完','type':'guest_quota_exhausted'}},429)
            except Exception:return self.send_json({'error':{'message':'Invalid bounded guest model request','type':'invalid_request'}},400)
            self.forward('POST',self.path,body,identity)
        def forward(self,method,path,body,identity):
            connection=None;headers_sent=False
            try:
                if transport:
                    status,headers,payload=transport(method,path,body)
                    if identity:budget.finish(identity,str(status))
                    self.send_response(status)
                    self.send_header('Content-Type',headers.get('Content-Type','application/json'))
                    self.send_header('Content-Length',str(len(payload)));self.send_header('Cache-Control','no-store');self.end_headers();headers_sent=True;self.wfile.write(payload);return
                connection=http.client.HTTPSConnection('api.deepseek.com',timeout=75)
                connection.request(method,path,body=body,headers={'Authorization':'Bearer '+api_key,'Content-Type':'application/json','Accept-Encoding':'identity'})
                response=connection.getresponse()
                if response.status>=300:
                    if identity:budget.finish(identity,str(response.status))
                    return self.send_json({'error':{'message':'本次官方模型请求未完成，请查看演示额度或稍后手动尝试','type':'guest_provider_error'}},response.status)
                self.send_response(response.status)
                self.send_header('Content-Type',response.getheader('Content-Type','application/json'))
                self.send_header('Cache-Control','no-store');self.send_header('Connection','close');self.end_headers();headers_sent=True;self.close_connection=True
                total=0
                while True:
                    chunk=response.read1(16384)
                    if not chunk:break
                    total+=len(chunk)
                    if total>8_000_000:raise ValueError('Bounded upstream response exceeded')
                    self.wfile.write(chunk);self.wfile.flush()
                if identity:budget.finish(identity,str(response.status))
            except Exception:
                if identity:budget.finish(identity,'failed_no_retry')
                if not headers_sent:self.send_json({'error':{'message':'本次模型请求未完成，没有自动重试','type':'guest_upstream_failed'}},502)
            finally:
                if connection:connection.close()
                if identity:self.server.upstream_lock.release()
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    server.daemon_threads=True;server.budget=budget;server.upstream_lock=threading.Lock()
    return server

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--directory',required=True);parser.add_argument('--port',type=int,default=8789);args=parser.parse_args()
    server=create_relay(args.directory,args.port)
    print(json.dumps({'local_relay_port':server.server_port,'model_limit':20,'web_tool_limit':60}),flush=True)
    try:server.serve_forever()
    finally:server.server_close()
