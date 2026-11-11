"""Real snapshot and adversarial time/version/service checks; no relevance gold."""
import copy
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from backend.retrieval.store import RetrievalStore,write_snapshot,build_index
from backend.retrieval.tools import ResearchTools
from backend.text.corpus import load_corpus
from text_service import create_server

ROOT=Path(__file__).resolve().parents[1]


class RetrievalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index=ROOT/'data/retrieval/knowledge.sqlite'
        cls.store=RetrievalStore(cls.index)
        cls.docs=load_corpus(ROOT/'data/text/documents.jsonl')
        cls.scope=json.loads((ROOT/'config/text_scope.json').read_text(encoding='utf-8'))
        cls.scope['method_as_of']=cls.store.manifest['built_at']

    def test_real_inventory_and_library_separation(self):
        self.assertEqual(self.store.manifest['platform_counts'],{'news':100,'xueqiu':3,'weibo':2})
        self.assertEqual(self.store.manifest['library_counts'],{'evidence':105,'methods':194})
        news=self.store.search('AI 需求','evidence',self.scope)
        methods=self.store.search('叙事关注 分母','methods',self.scope)
        self.assertGreater(news['returned'],0);self.assertGreater(methods['returned'],0)
        self.assertTrue(all(x['library']=='evidence' for x in news['items']))
        self.assertTrue(all(x['library']=='methods' and x['citation']['original_paper_quote'] is False for x in methods['items']))

    def test_current_method_snapshot_not_backdated(self):
        scope={**self.scope,'method_as_of':'2026-10-11T13:40:00+08:00'}
        r=self.store.search('叙事','methods',scope)
        self.assertEqual(r['returned'],0)
        self.assertEqual(r['excluded']['method_snapshot_not_available'],194)

    def test_news_before_capture_has_no_historical_access(self):
        scope={**self.scope,'as_of':'2026-10-09T21:00:00+08:00'}
        r=self.store.search('半导体','evidence',scope,include_unknown_time=True)
        self.assertEqual(r['returned'],0)
        self.assertEqual(r['excluded']['not_yet_captured'],105)
        d=next(iter(self.docs.values()))
        with self.assertRaises(ValueError):self.store.get_passage(d['doc_id'],d['body_hash'],0,10,'evidence',scope)

    def test_unknown_publication_requires_quarantine(self):
        r=self.store.search('半导体','evidence',self.scope,platform='weibo')
        self.assertEqual(r['returned'],0);self.assertEqual(r['excluded']['unknown_publication_time'],2)
        q=self.store.search('半导体','evidence',self.scope,platform='weibo',include_unknown_time=True)
        self.assertEqual(q['returned'],2)
        self.assertTrue(all(x['time_status']=='unknown_time_quarantine' and not x['metric_eligible'] for x in q['items']))

    def test_exact_duplicate_and_source_filter(self):
        rows,_,duplicates,_=self.store.eligible('evidence',self.scope,platform='news')
        self.assertEqual(len(rows),99);self.assertEqual(duplicates,1)
        group=next(x for x in rows if x[2])
        self.assertEqual(len(group[2]),1)
        r=self.store.search('半导体','evidence',self.scope,source='界面新闻',limit=10)
        self.assertGreater(r['returned'],0)
        self.assertEqual(r['source_filter'],'界面新闻')
        self.assertEqual(r['result_limit'],10)
        self.assertTrue(all(x['origin_source']=='界面新闻' for x in r['items']))

    def test_etf_filter_does_not_inherit_all_primary_news(self):
        rows,_,_,_=self.store.eligible('evidence',{**self.scope,'etf':'510300.SH'},platform='news')
        self.assertGreater(len(rows),0);self.assertLess(len(rows),99)
        for row,_,_ in rows:
            self.assertRegex(row['title']+'\n'+row['body'],r'510300|沪深300')
            self.assertFalse(row['metric_eligible'])
        with self.assertRaises(ValueError):self.store.search('半导体','evidence',{**self.scope,'etf':'000001.SZ'})

    def test_quote_recovery_hash_and_offsets(self):
        for x in self.store.search('AI 需求','evidence',self.scope,limit=10)['items']:
            q=x['citation'];d=self.docs[x['item_id']]
            self.assertEqual(q['quote'],d['body'][q['start']:q['end']])
            r=self.store.get_passage(x['item_id'],x['body_hash'],q['start'],q['end'],'evidence',self.scope)
            self.assertEqual(r['citation']['quote'],q['quote'])
            with self.assertRaises(ValueError):self.store.get_passage(x['item_id'],'0'*64,q['start'],q['end'],'evidence',self.scope)
        d=next(iter(self.docs.values()))
        for start,end in [(-1,4),(3,3),(0,len(d['body'])+1),(True,4)]:
            with self.assertRaises(ValueError):self.store.get_passage(d['doc_id'],d['body_hash'],start,end,'evidence',self.scope)

    def test_future_rows_do_not_change_eligible_idf_or_ranking(self):
        original=self.store.search('AI 需求','evidence',self.scope,limit=10)
        items=copy.deepcopy(list(self.store._items.values()))
        fake=copy.deepcopy(next(x for x in items if x['library']=='evidence'))
        fake['item_id']='future:fixture';fake['available_at']='2030-01-01T00:00:00+08:00'
        fake['document']['doc_id']=fake['item_id'];fake['document']['available_at']=fake['available_at'];fake['document']['ingested_at']=fake['available_at']
        items.append(fake)
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'fixture.sqlite';write_snapshot(p,items,self.store.manifest)
            after=RetrievalStore(p).search('AI 需求','evidence',self.scope,limit=10)
        self.assertEqual([(x['item_id'],x['retrieval_score']) for x in original['items']],[(x['item_id'],x['retrieval_score']) for x in after['items']])
        self.assertEqual(after['excluded']['not_yet_captured'],1)

    def test_corpus_and_method_dates_preserve_instant_across_timezones(self):
        scope={**self.scope,'as_of':'2026-10-11T05:40:00Z'}
        one=self.store.search('AI 需求','evidence',scope)
        two=self.store.search('AI 需求','evidence',self.scope)
        self.assertEqual([(x['item_id'],x['retrieval_score']) for x in one['items']],[(x['item_id'],x['retrieval_score']) for x in two['items']])

    def test_bad_snapshot_rejected_and_atomic_rebuild_is_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'index.sqlite';shutil.copy2(self.index,p)
            store=RetrievalStore(p)
            # Same-process overwrite checks actual handle closure on Windows.
            write_snapshot(p,list(store._items.values()),store.manifest)
            self.assertEqual(RetrievalStore(p).manifest['payload_hash'],store.manifest['payload_hash'])
            self.assertTrue((p.parent/'snapshots'/(store.manifest['payload_hash']+'.sqlite')).exists())
            db=sqlite3.connect(p)
            try:
                raw=json.loads(db.execute('SELECT payload FROM items LIMIT 1').fetchone()[0]);raw['body']+='changed'
                db.execute('UPDATE items SET payload=? WHERE item_id=?',(json.dumps(raw),raw['item_id']));db.commit()
            finally:db.close()
            with self.assertRaises(ValueError):RetrievalStore(p)

    def test_unchanged_rebuild_preserves_index_bytes_and_method_availability(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'index.sqlite';shutil.copy2(self.index,p)
            before=p.read_bytes()
            result=build_index(ROOT,ROOT.parents[1],p,built_at='2030-01-01T00:00:00+08:00')
            self.assertEqual(p.read_bytes(),before)
            self.assertEqual(result['built_at'],self.store.manifest['built_at'])

    def test_argument_validation_and_budget_shared_with_legacy(self):
        tool=ResearchTools(self.docs,self.scope,'shared',self.index,max_calls=3)
        tool.search_documents('159995');tool.search_methods('方向');tool.search_evidence('半导体')
        self.assertEqual(tool.calls,3)
        with self.assertRaises(ValueError):tool.search_methods('叙事')
        for kwargs in [{'limit':True},{'query':' '},{'query':'* ( )'},{'include_unknown_time':'false'}]:
            args={'query':'半导体'};args.update(kwargs)
            with self.assertRaises(ValueError):self.store.search(library='evidence',scope=self.scope,**args)

    def test_same_body_changed_availability_rejected_at_service_start(self):
        changed=copy.deepcopy(self.docs);d=next(iter(changed.values()))
        d['available_at']='2030-01-01T00:00:00+08:00';d['ingested_at']=d['available_at']
        with self.assertRaises(ValueError):ResearchTools(changed,self.scope,'changed-time',self.index)

    def test_new_http_routes_scope_injection_and_shared_six_call_limit(self):
        server=create_server(self.docs,self.scope,'retrieval-http',index_path=self.index)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base='http://127.0.0.1:'+str(server.server_port)
        def post(route,args):
            request=urllib.request.Request(base+route,data=json.dumps(args).encode(),headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(request,timeout=10) as r:return json.loads(r.read())
        try:
            r=post('/search_evidence',{'query':'AI 需求','limit':1});x=r['items'][0];q=x['citation']
            self.assertEqual(r['session_id'],'retrieval-http')
            result=post('/get_passage',{'item_id':x['item_id'],'body_hash':x['body_hash'],'start':q['start'],'end':q['end']})
            self.assertEqual(result['citation']['quote'],q['quote'])
            self.assertEqual(result['index_payload_hash'],r['index_payload_hash'])
            self.assertEqual(len(result['snapshot_id']),64)
            post('/search_methods',{'query':'叙事关注'})
            for route in ['/search_evidence','/search_methods']:
                with self.assertRaises(urllib.error.HTTPError) as ctx:post(route,{'query':'叙事','as_of':'2030-01-01'})
                self.assertEqual(ctx.exception.code,400)
            for _ in range(3):post('/search_documents',{'query':'159995'})
            with self.assertRaises(urllib.error.HTTPError):post('/search_evidence',{'query':'AI'})
            self.assertEqual(server.tool.calls,6)
        finally:server.shutdown();server.server_close();thread.join(timeout=3)


if __name__=='__main__':unittest.main()
