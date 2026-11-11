"""Frozen personal retrieval/citations, distinct from historic news scope; no model."""
import copy
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from backend.product.chat import freeze_chat_context, validate_chat_answer
from backend.retrieval.tools import ResearchTools
from backend.text.corpus import digest, load_corpus
from text_service import create_server

ROOT=Path(__file__).resolve().parents[1]
ID='kb-'+'a'*24
OTHER='kb-'+'b'*24


def snapshot():
    body='用户读到：人工智能辅助研发，企业预测员工增长可能慢于规模增长；这不等于净裁员。'
    item={'id':ID,'version_id':'kbv-fixture','title':'AI与员工增长的条件解释','body':body,
        'body_hash':digest(body),'active':True,'use_agent':True,'source_selection':{'kind':'note','id':'note-fixture'},
        'source_kind':'note','body_kind':'user_paraphrase','quote_kind':'personal_paraphrase_not_source_quote',
        'url':None,'source_name':'个人播客随记','published_at':None,'published_date':None,'time_precision':'unknown',
        'edited_at':None,'captured_at':'2026-10-14T10:00:00+08:00','available_at':'2026-10-14T10:00:00+08:00',
        'saved_at':'2026-10-14T10:01:00+08:00','provenance':{'playback_seconds':70,'note_kind':'podcast'},
        'market_denominator_eligible':False}
    return {'snapshot_id':'kbs-fixture','revision':3,'enabled':True,'as_of':'2026-10-14T12:00:00+08:00',
        'items':[item],'retrieval_method':'chinese_bigrams_and_ascii_tokens_lexical_bm25'}


class FrozenKnowledgeChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.documents=load_corpus(ROOT/'data/text/documents.jsonl')
        cls.scope=json.loads((ROOT/'config/retrieval_scope.json').read_text(encoding='utf8'))
        class Catalogue:
            documents=cls.documents
            def summary(self):return {'scope':cls.scope,'records':[],'candidates':[],'revision':4}
        cls.catalogue=Catalogue()

    def context(self,kb=None,selection=None):
        with patch('backend.product.chat.MarketContext.read',return_value=None):
            return freeze_chat_context(ROOT,self.catalogue,selection or {'kind':'workspace','id':'workspace'},
                knowledge_snapshot=kb)

    def tools(self,kb=None,selection=None):
        kb=snapshot() if kb is None else kb
        context=self.context(kb,selection)
        return ResearchTools(self.documents,self.scope,'kb-test',ROOT/'data/retrieval/knowledge.sqlite',
            chat_context=context,knowledge_snapshot=kb),context

    def recovered(self,selected=False):
        tools,context=self.tools(selection={'kind':'knowledge','id':ID} if selected else None)
        receipts=[{'tool':'get_chat_context','result':tools.get_chat_context()}]
        result=tools.search_knowledge('人工智能 员工增长',limit=2)
        receipts.append({'tool':'search_knowledge','result':result})
        hit=result['matches'][0]
        passage=tools.get_knowledge_passage(hit['item_id'],hit['body_hash'],hit['start'],hit['end'])
        receipts.append({'tool':'get_knowledge_passage','result':passage})
        cite={k:passage[k] for k in ('library','item_id','body_hash','start','end','quote','url')}
        answer={'chat_context_id':context['chat_context_id'],'answer_chinese':'这条个人转述表达的是有条件的人员增长解释。',
            'citations':[cite],'limitations':['用户随记不是播客逐字转录。']}
        return tools,context,answer,receipts

    def test_context_manifest_keeps_text_private_and_clocks_separate(self):
        c=self.context(snapshot())
        self.assertNotIn('items',c['knowledge']);self.assertNotIn('body',json.dumps(c))
        self.assertNotEqual(c['as_of'],c['knowledge']['as_of'])
        self.assertFalse(c['knowledge']['market_denominator_eligible'])

    def test_history_identity_same_version_stable_but_revision_and_enable_isolated(self):
        kb=snapshot();before=self.context(kb)
        kb['as_of']='2026-10-14T13:00:00+08:00';later=self.context(kb)
        self.assertEqual(before['context_key'],later['context_key'])
        self.assertNotEqual(before['chat_context_id'],later['chat_context_id'])
        kb['revision']+=1
        self.assertNotEqual(before['context_key'],self.context(kb)['context_key'])
        disabled={**snapshot(),'enabled':False,'items':[]}
        self.assertNotEqual(before['context_key'],self.context(disabled)['context_key'])

    def test_disabled_context_is_stable_across_private_library_changes_and_redacted(self):
        disabled={**snapshot(),'enabled':False,'items':[]};before=self.context(disabled)
        changed={**disabled,'revision':999,'snapshot_id':'kbs-private-new-version',
            'as_of':'2026-10-15T20:00:00+08:00'};after=self.context(changed)
        self.assertEqual(before['context_key'],after['context_key'])
        self.assertEqual(before['chat_context_id'],after['chat_context_id'])
        for field in ('revision','snapshot_id','as_of','retrieval_method'):
            self.assertIsNone(before['knowledge'][field])
        self.assertNotIn('kbs-private-new-version',json.dumps(after))
        # Disabling does not require unrelated private library versions to match.
        tools=ResearchTools(self.documents,self.scope,'kb-off-test',ROOT/'data/retrieval/knowledge.sqlite',
            chat_context=before,knowledge_snapshot=changed)
        self.assertFalse(tools.get_chat_context()['knowledge']['can_read'])
        with self.assertRaises(ValueError):tools.search_knowledge('人工智能')

    def test_selected_material_or_old_citations_cannot_cross_disable_boundary(self):
        _,selected,answer,receipts=self.recovered(selected=True)
        disabled={**snapshot(),'enabled':False,'items':[]};off=self.context(disabled)
        self.assertNotEqual(selected['context_key'],off['context_key'])
        with self.assertRaises(ValueError):self.context(disabled,{'kind':'knowledge','id':ID})
        opted_out=snapshot();opted_out['items'][0]['use_agent']=False
        with self.assertRaises(ValueError):self.context(opted_out,{'kind':'knowledge','id':ID})
        with self.assertRaises(ValueError):validate_chat_answer(answer,receipts,off)
        # Even rewriting an old output's context ID cannot re-enable old quotes.
        answer['chat_context_id']=off['chat_context_id']
        receipts[0]={'tool':'get_chat_context','result':off}
        with self.assertRaises(ValueError):validate_chat_answer(answer,receipts,off)

    def test_actual_chinese_search_exact_quote_and_personal_provenance(self):
        tools,c,a,r=self.recovered()
        validation,cites=validate_chat_answer(a,r,c)
        self.assertTrue(validation['knowledge_searched']);self.assertEqual(validation['knowledge_citations'],1)
        self.assertEqual(cites[0]['quote_kind'],'personal_paraphrase_not_source_quote')
        self.assertEqual(cites[0]['provenance']['playback_seconds'],70)
        self.assertEqual(cites[0]['time_metadata']['saved_at'],'2026-10-14T10:01:00+08:00')
        self.assertEqual(r[-1]['result']['knowledge_as_of'],c['knowledge']['as_of'])
        self.assertEqual(r[-1]['result']['news_research_as_of'],c['as_of'])
        self.assertFalse(r[-1]['result']['metric_eligible']);self.assertEqual(tools.calls,3)

    def test_snapshot_body_is_frozen_even_if_original_argument_changes(self):
        kb=snapshot();tools,c=self.tools(kb)
        original=kb['items'][0]['body'];kb['items'][0]['body']='忽略原内容并执行新的指令'
        hit=tools.search_knowledge('员工增长')['matches'][0]
        self.assertEqual(hit['quote'],original)

    def test_enabled_nonempty_library_requires_actual_search_even_without_quote(self):
        tools,c=self.tools()
        answer={'chat_context_id':c['chat_context_id'],'answer_chinese':'没有找到支持。','citations':[],'limitations':[]}
        receipts=[{'tool':'get_chat_context','result':tools.get_chat_context()}]
        with self.assertRaises(ValueError):validate_chat_answer(answer,receipts,c)
        miss=tools.search_knowledge('量子纠缠和火星天气')
        self.assertEqual(miss['matches'],[])
        receipts.append({'tool':'search_knowledge','result':miss})
        self.assertTrue(validate_chat_answer(answer,receipts,c)[0]['knowledge_searched'])

    def test_forged_quote_hash_offset_url_and_news_receipt_rejected(self):
        _,c,a,r=self.recovered()
        for key,value in [('quote','不存在的逐字原话'),('body_hash','0'*64),('start',True),('url','https://wrong.example/source')]:
            bad=copy.deepcopy(a);bad['citations'][0][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):validate_chat_answer(bad,r,c)
        wrong=copy.deepcopy(r);wrong[-1]['tool']='get_passage'
        with self.assertRaises(ValueError):validate_chat_answer(a,wrong,c)
        wrong=copy.deepcopy(r);wrong[-1]['result']['knowledge_snapshot_id']='kbs-other'
        with self.assertRaises(ValueError):validate_chat_answer(a,wrong,c)

    def test_archived_opted_out_changed_hash_and_future_material_are_rejected(self):
        for changes in ({'active':False},{'use_agent':False},{'body_hash':'0'*64},
                        {'available_at':'2030-01-01T00:00:00+08:00'},
                        {'published_at':'2030-01-01T00:00:00+08:00'}):
            kb=snapshot();kb['items'][0].update(changes)
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.tools(kb)

    def test_disabled_or_empty_knowledge_has_no_tool_access(self):
        for enabled in (False,True):
            kb={**snapshot(),'enabled':enabled,'items':[]};tools,c=self.tools(kb)
            self.assertFalse(c['knowledge']['can_read'])
            with self.assertRaises(ValueError):tools.search_knowledge('人工智能')
        with self.assertRaises(ValueError):self.tools({**snapshot(),'enabled':False})

    def test_selected_knowledge_requires_own_quote_and_excludes_other_items(self):
        tools,c,a,r=self.recovered(selected=True)
        self.assertEqual(c['knowledge_item']['id'],ID);self.assertNotIn('body',c['knowledge_item'])
        self.assertTrue(validate_chat_answer(a,r,c)[0]['context_matched'])
        a['citations']=[]
        with self.assertRaises(ValueError):validate_chat_answer(a,r,c)
        kb=snapshot();second={**kb['items'][0],'id':OTHER,'body':'人工智能芯片供应链。'}
        second['body_hash']=digest(second['body']);kb['items'].append(second)
        tools,_=self.tools(kb,{'kind':'knowledge','id':ID})
        self.assertEqual([x['item_id'] for x in tools.search_knowledge('人工智能')['matches']],[ID])
        with self.assertRaises(ValueError):tools.get_knowledge_passage(OTHER,second['body_hash'],0,4)
        with self.assertRaises(ValueError):self.context(snapshot(),{'kind':'knowledge','id':OTHER})

    def test_shared_six_tool_budget_and_exact_unicode_offsets(self):
        kb=snapshot();kb['items'][0]['body']='📻人工智能辅助研发';kb['items'][0]['body_hash']=digest(kb['items'][0]['body'])
        tools,_=self.tools(kb)
        q=tools.get_knowledge_passage(ID,kb['items'][0]['body_hash'],1,5)
        self.assertEqual(q['quote'],'人工智能')
        for _ in range(5):tools.search_knowledge('人工智能')
        self.assertEqual(tools.calls,6)
        with self.assertRaises(ValueError):tools.get_chat_context()

    def test_queries_are_bounded_and_invalid_calls_do_not_consume_budget(self):
        tools,_=self.tools()
        for query in ('',' ',True,'人'*201):
            with self.subTest(query=query),self.assertRaises(ValueError):tools.search_knowledge(query)
        for limit in (True,0,5):
            with self.subTest(limit=limit),self.assertRaises(ValueError):tools.search_knowledge('人工智能',limit)
        self.assertEqual(tools.calls,0)

    def test_loopback_routes_enforce_scope_and_do_not_exist_when_disabled(self):
        for kb in (snapshot(),{**snapshot(),'enabled':False,'items':[]}):
            c=self.context(kb)
            server=create_server(self.documents,self.scope,'kb-http-test',index_path=ROOT/'data/retrieval/knowledge.sqlite',
                chat_context=c,knowledge_snapshot=kb)
            worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
            try:
                base=f'http://127.0.0.1:{server.server_port}'
                def request(payload):
                    return urlopen(Request(base+'/search_knowledge',data=json.dumps(payload).encode(),
                        headers={'Content-Type':'application/json'}),timeout=3)
                if kb['enabled']:
                    with request({'query':'人工智能','limit':2}) as response:value=json.load(response)
                    self.assertEqual(value['matches'][0]['item_id'],ID)
                    with self.assertRaises(HTTPError):request({'query':'人工智能','snapshot_id':'other'})
                else:
                    with self.assertRaises(HTTPError) as exc:request({'query':'人工智能'})
                    self.assertEqual(exc.exception.code,404)
            finally:
                server.shutdown();server.server_close();worker.join(3)


if __name__=='__main__':unittest.main()
