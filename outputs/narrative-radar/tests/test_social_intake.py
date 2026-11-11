import json
from pathlib import Path
import unittest

from backend.text.corpus import digest, load_corpus
from backend.text.social_intake import merge_social
from backend.retrieval.store import RetrievalStore
from backend.retrieval.tools import ResearchTools

ROOT=Path(__file__).resolve().parents[1]
UNION=ROOT/'data/text/snapshots/union-xueqiu-20261013-fa13cef9b8-v1'


def fixture(body='完整正文'):
    return {'doc_id':'xueqiu:123','body':body,'body_hash':digest(body),'quote_eligible':True,
        'body_complete':True,'url':'https://xueqiu.com/22/123','published_at':'2026-10-12T10:00:00+08:00',
        'captured_at':'2026-10-13T11:00:00+08:00','source_text_html_hash':digest(body)}


class SocialIntakeTests(unittest.TestCase):
    def test_same_body_keeps_all_old_dates_and_source_metadata(self):
        old={'xueqiu:123':{'doc_id':'xueqiu:123','body_hash':digest('完整正文'),
             'available_at':'2026-10-12T11:00:00+08:00','url':'https://www.xueqiu.com/22/123'}}
        union, excluded, observed=merge_social(old,[fixture()],'union-v1')
        self.assertEqual(union,old)
        self.assertEqual(excluded,[])
        self.assertEqual(len(observed),1)

    def test_changed_body_gets_new_identity_without_replacing_original(self):
        old={'xueqiu:123':{'doc_id':'xueqiu:123','body_hash':digest('旧正文')}}
        union,_,_=merge_social(old,[fixture()],'union-v1')
        self.assertEqual(union['xueqiu:123'],old['xueqiu:123'])
        self.assertEqual(len(union),2)
        newer=next(x for k,x in union.items() if k!='xueqiu:123')
        self.assertIn('@version-',newer['doc_id'])
        self.assertEqual(newer['base_doc_id'],'xueqiu:123')

    def test_unlocatable_post_quarantined_and_tampering_rejected(self):
        row=fixture();row['quote_eligible']=False;row['url']=None
        docs, excluded,_=merge_social({},[row],'union-v1')
        self.assertEqual(docs,{})
        self.assertEqual(len(excluded),1)
        row=fixture();row['body']='被篡改'
        with self.assertRaises(ValueError):merge_social({},[row],'union-v1')

    def test_real_union_and_methods_preserve_parent_bytes_and_times(self):
        old=load_corpus(ROOT/'data/text/documents.jsonl')
        union=load_corpus(UNION/'documents.jsonl')
        self.assertEqual(len(union),130)
        self.assertTrue(all(union[k]==v for k,v in old.items()))
        parent=RetrievalStore(ROOT/'data/retrieval/knowledge.sqlite')
        new=RetrievalStore(UNION/'knowledge.sqlite')
        self.assertTrue(all(new._items[k]==v for k,v in parent._items.items() if v['library']=='methods'))

    def test_background_author_posts_not_primary_etf_retrieval_pool(self):
        scope=json.loads((UNION/'scope.json').read_text(encoding='utf-8'))
        tools=ResearchTools(load_corpus(UNION/'documents.jsonl'),scope,'social-intake-test',UNION/'knowledge.sqlite')
        result=tools.search_evidence('添油战术',platform='xueqiu',source='xueqiu_authenticated_acquisition')
        self.assertEqual(result['items'],[])
        row=tools.store._items['xueqiu:412058045']
        self.assertEqual(row['etf_tags'],[])
        with self.assertRaises(ValueError):
            tools.get_passage(row['item_id'],row['body_hash'],0,len(row['body']))


if __name__=='__main__':unittest.main()
