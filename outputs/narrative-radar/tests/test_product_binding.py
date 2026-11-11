from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest

from backend.product.bindings import activate,read_binding
from backend.narratives.store import NarrativeStore
from backend.text.corpus import load_corpus,digest
from backend.retrieval.store import write_snapshot

ROOT=Path(__file__).resolve().parents[1]


class ProductBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.parent=self.root/'.private-social/unified-development-20261013-v01'
        self.snapshot=self.root/'.private-social/daily-development-20261014-v01'
        documents=[]
        for i in range(2):
            body=f'这是人工构造的第{i}份测试资料，不是市场数据。'
            documents.append({'doc_id':f'fixture:{i}','body':body,'body_hash':digest(body),'dedup_hash':digest(body),
                'title':'人工构造测试资料','platform':'news','source_id':'fixture','origin_source':'fixture','url':'https://example.com/test',
                'published_at':'2019-12-31T00:00:00+08:00','available_at':'2020-01-01T00:00:00+08:00','ingested_at':'2020-01-01T00:00:00+08:00'})
        for folder,subset,cutoff in [(self.parent,documents[:1],'2020-01-01T00:00:00+08:00'),(self.snapshot,documents,'2020-01-02T00:00:00+08:00')]:
            folder.mkdir(parents=True)
            (folder/'documents.jsonl').write_text(''.join(json.dumps(d,ensure_ascii=False)+'\n' for d in subset),encoding='utf8')
            items=[{'item_id':d['doc_id'],'library':'evidence','kind':'captured_body','title':d['title'],'body':d['body'],
                'body_hash':d['body_hash'],'available_at':d['available_at'],'published_at':d['published_at'],
                'etf_tags':['159995.SZ'],'metric_eligible':False,'document':d} for d in subset]
            index=write_snapshot(folder/'knowledge.sqlite',items,{'built_at':cutoff})
            (folder/'scope.json').write_text(json.dumps({'etf':'159995.SZ','benchmark':'510300.SH','as_of':cutoff,
                'dataset_id':folder.name,'index_payload_hash':index['payload_hash']}),encoding='utf8')
        self.db=self.root/'.private-social/product-v1/catalog.sqlite'
        NarrativeStore(self.db,load_corpus(self.parent/'documents.jsonl'),json.loads((self.parent/'scope.json').read_text(encoding='utf8')))
        self.fallback=(self.db,self.parent/'documents.jsonl',self.parent/'scope.json',self.parent/'knowledge.sqlite')

    def tearDown(self):self.tmp.cleanup()

    def test_atomic_upgrade_is_restartable_and_keeps_prior_catalogue(self):
        receipt=activate(self.root,self.snapshot)
        paths=read_binding(self.root,self.db,self.fallback)
        self.assertEqual(paths[1],self.snapshot/'documents.jsonl')
        store=NarrativeStore(paths[0],load_corpus(paths[1]),json.loads(paths[2].read_text(encoding='utf8')))
        self.assertEqual(len(store.documents),2)
        backup=Path(receipt['previous_catalogue_backup']);self.assertTrue(backup.is_file())
        with closing(sqlite3.connect(backup)) as db:
            scope=json.loads(db.execute("SELECT payload FROM metadata WHERE key='scope'").fetchone()[0])
        self.assertNotEqual(scope['dataset_id'],store.scope['dataset_id'])

    def test_bound_snapshot_tampering_is_rejected_instead_of_falling_back(self):
        activate(self.root,self.snapshot)
        p=self.snapshot/'scope.json';p.write_text(p.read_text(encoding='utf8')+' ',encoding='utf8')
        with self.assertRaises(ValueError):read_binding(self.root,self.db,self.fallback)

    def test_failed_preflight_does_not_move_the_current_catalogue(self):
        before=self.db.read_bytes()
        p=self.snapshot/'scope.json';scope=json.loads(p.read_text(encoding='utf8'));scope['index_payload_hash']='wrong'
        p.write_text(json.dumps(scope),encoding='utf8')
        with self.assertRaises(ValueError):activate(self.root,self.snapshot)
        self.assertEqual(self.db.read_bytes(),before)
