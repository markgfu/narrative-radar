"""Local single-user review workbench. Model calls never mutate the catalogue."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import threading
import uuid

from narrative_cli import load_store, ROOT


def create_workbench(db_path, port=0, corpus_path=None,scope_path=None,index_path=None):
    store = load_store(db_path,corpus_path,scope_path)
    csrf = secrets.token_urlsafe(32)
    jobs = {}
    job_lock = threading.Lock()
    model_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def send(self,value,status=200,content_type='application/json; charset=utf-8'):
            raw = value.encode('utf8') if isinstance(value,str) else json.dumps(value,ensure_ascii=False).encode('utf8')
            self.send_response(status)
            self.send_header('Content-Type',content_type)
            self.send_header('Content-Length',str(len(raw)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            media_sources=getattr(self.server,'media_sources',"'self'")
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; media-src "+media_sources+"; frame-ancestors 'none'")
            self.end_headers(); self.wfile.write(raw)

        def do_GET(self):
            expected = f'127.0.0.1:{self.server.server_port}'
            if self.headers.get('Host') != expected:
                self.send({'error':'Loopback Host required'},403); return
            try:
                if self.path=='/':
                    page = (ROOT/'frontend/narrative.html').read_text(encoding='utf8').replace('__CSRF__',csrf)
                    self.send(page,content_type='text/html; charset=utf-8')
                elif self.path=='/api/state':
                    self.send(store.summary())
                else:
                    self.send({'error':'Not found'},404)
            except Exception as e:
                self.send({'error':str(e)},400)

        def do_POST(self):
            expected = f'http://127.0.0.1:{self.server.server_port}'
            if (self.headers.get('Host')!=expected.removeprefix('http://')
                or self.headers.get('Origin')!=expected
                or not secrets.compare_digest(self.headers.get('X-Narrative-CSRF',''),csrf)):
                self.send({'error':'Same-origin review token required'},403); return
            try:
                if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type')!='application/json':
                    raise ValueError('JSON body required')
                size = int(self.headers.get('Content-Length','0'))
                if not 0 < size <= 12000:
                    raise ValueError('Bounded body required')
                self.connection.settimeout(10)
                a = json.loads(self.rfile.read(size))
                if not isinstance(a,dict):
                    raise ValueError('Object required')
                if self.path=='/api/preview':
                    allowed = {'operation','candidate_id','narrative_id','definition','relation','reason','reviewer','reviewer_kind'}
                    if set(a)-allowed:
                        raise ValueError('Unknown review fields')
                    result = store.preview(**a)
                elif self.path=='/api/confirm':
                    if set(a)!={'plan_id','confirmations'}:
                        raise ValueError('Confirmation fields required')
                    result = store.confirm(**a)
                elif self.path=='/api/check':
                    if set(a)!={'narrative_id'}:
                        raise ValueError('Selected narrative required')
                    result = store.check(a['narrative_id'])
                elif self.path=='/api/annotate-source':
                    required = {'narrative_id','candidate_id','definition_version','target_hash',
                                'expected_revision','position','evidence','reason','reviewer'}
                    if not required <= set(a) or set(a) - required - {'reviewer_kind'}:
                        raise ValueError('Source review fields required')
                    result = store.annotate_source(**a)
                elif self.path=='/api/dossier':
                    if set(a)!={'narrative_id'}:
                        raise ValueError('Selected narrative required')
                    result = store.frozen(a['narrative_id'])
                elif self.path=='/api/job':
                    if set(a)!={'job_id'}:
                        raise ValueError('Job identity required')
                    with job_lock:
                        result = dict(jobs[a['job_id']])
                    if result.get('expected_catalogue_revision') is not None:
                        result['scope_changed_since_request']=(store.summary()['revision']!=result['expected_catalogue_revision']
                            or store.scope['dataset_id']!=result['expected_dataset_id'])
                elif self.path=='/api/import-discovery':
                    if set(a)!={'job_id'}:
                        raise ValueError('Select completed discovery job')
                    with job_lock:
                        job = dict(jobs[a['job_id']])
                    if job['status']!='completed' or job['mode']!='discover':
                        raise ValueError('Discovery has not completed')
                    compiled = json.loads((Path(job['output'])/'candidate.json').read_text(encoding='utf8'))
                    result = {'imported':store.discover(compiled,job['output'])}
                elif self.path=='/api/harness':
                    if set(a)-{'mode','narrative_id','doc_id','question','expected_catalogue_revision','expected_dataset_id'} or a.get('mode') not in {'discover','analyze'}:
                        raise ValueError('Unknown Harness operation')
                    question = a.get('question')
                    revision=store.summary()['revision'];dataset=store.scope['dataset_id']
                    if a.get('expected_catalogue_revision',revision)!=revision or a.get('expected_dataset_id',dataset)!=dataset:
                        raise ValueError('Research scope changed; refresh before starting a model request')
                    context={'expected_catalogue_revision':revision,'expected_dataset_id':dataset}
                    if question is not None and (not isinstance(question,str) or len(question)>1000):
                        raise ValueError('Question too long')
                    if a['mode']=='analyze':
                        store.frozen(a.get('narrative_id'))
                    elif a.get('doc_id') not in store.documents:
                        raise ValueError('Document not in current corpus')
                    if not model_lock.acquire(blocking=False):
                        raise ValueError('Another Harness request is running')
                    jid = 'job-'+uuid.uuid4().hex[:16]
                    with job_lock:
                        jobs[jid] = {'status':'running','mode':a['mode'],**context}
                    def work():
                        try:
                            from harness.run_narrative import run
                            out,report,answer = run(a['mode'],db_path,a.get('narrative_id'),a.get('doc_id'),question,
                                corpus_path=corpus_path,scope_path=scope_path,index_path=index_path)
                            with job_lock:
                                jobs[jid] = {'status':'failed' if 'error' in report else 'completed',
                                    'mode':a['mode'],'output':str(out),'report':report,'answer':answer}
                                jobs[jid].update(context)
                        except Exception as e:
                            # Runner redacts provider errors; do not disclose unexpected raw SDK messages.
                            with job_lock:
                                jobs[jid] = {'status':'failed','mode':a['mode'],'error_type':type(e).__name__,**context}
                        finally:
                            model_lock.release()
                    threading.Thread(target=work,daemon=True).start()
                    result = {'job_id':jid,'status':'running'}
                else:
                    self.send({'error':'Not found'},404); return
                self.send(result)
            except (ValueError,TypeError,KeyError) as e:
                self.send({'error':str(e)},400)

    server = ThreadingHTTPServer(('127.0.0.1',port),Handler)
    server.daemon_threads = True
    server.store = store
    server.review_token = csrf
    server.research_lock = model_lock
    return server


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--db',type=Path,default=ROOT/'data/narratives/catalog.sqlite')
    p.add_argument('--port',type=int,default=8770)
    p.add_argument('--corpus',type=Path);p.add_argument('--scope',type=Path);p.add_argument('--index',type=Path)
    a = p.parse_args(); server = create_workbench(a.db,a.port,a.corpus,a.scope,a.index)
    print(json.dumps({'url':f'http://127.0.0.1:{server.server_port}','mode':'local_single_user_review'},ensure_ascii=False),flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__=='__main__':
    main()
