"""Knowledge save and host-frozen side-chat boundary; isolated files, no API calls."""
import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError

from radar_server import create_radar

ROOT=Path(__file__).resolve().parents[1]


class KnowledgeGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.private=Path(self.tmp.name)
        paths=(self.private/'catalog.sqlite',ROOT/'data/text/documents.jsonl',ROOT/'config/retrieval_scope.json',ROOT/'data/retrieval/knowledge.sqlite')
        self.server=create_radar(ROOT,paths=paths,subscription_path=self.private/'feeds.sqlite')
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.origin=f'http://127.0.0.1:{self.server.server_port}'
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def get(self,route):
        with urlopen(self.origin+route,timeout=5) as r:return json.loads(r.read())
    def post(self,route,args,csrf=True):
        headers={'Content-Type':'application/json','Origin':self.origin}
        if csrf:headers['X-Narrative-CSRF']=self.server.review_token
        try:
            with urlopen(Request(self.origin+route,data=json.dumps(args,ensure_ascii=False).encode(),headers=headers),timeout=5) as r:return json.loads(r.read())
        except HTTPError as error:
            error.read();error.close();raise
    def idea(self,body='人工智能辅助研发，员工增长可能慢于规模增长。这不等于净裁员。'):
        return self.post('/api/notes/create',{'kind':'idea','text':body,'comment':'本地接口夹具','selection':None,'source_start':None,'source_end':None,'playback_seconds':None})['note']
    def save(self,enabled=True,body=None):
        n=self.idea() if body is None else self.idea(body)
        return self.post('/api/knowledge/save',{'selection':{'kind':'note','id':n['id']},'tags':['人工智能','就业'],'use_agent':enabled})
    def question(self,**extra):
        s=self.server.store.summary()
        return {'selection':{'kind':'workspace','id':'workspace'},'action':'research','question':'人工智能与员工增长有什么关系？',
                'expected_revision':s['revision'],'expected_dataset_id':s['scope']['dataset_id'],
                'use_knowledge':True,'expected_knowledge_revision':self.get('/api/knowledge/state')['revision'],**extra}
    def job(self,job):
        for _ in range(80):
            r=self.post('/api/chat/job',{'job_id':job['job_id']})
            if r['status']!='running':return r
            time.sleep(.01)
        self.fail('Mocked chat did not settle')

    def test_empty_library_is_private_does_not_ingest_or_call_models(self):
        before=self.server.store.summary()['revision']
        with patch('harness.run_chat.run') as model:
            state=self.get('/api/knowledge/state');listing=self.post('/api/knowledge/list',{'query':'','kind':'all','tag':None})
            self.assertEqual(state['count'],0);self.assertFalse(state['initialized']);self.assertEqual(listing['items'],[])
            self.assertFalse((self.server.knowledge_base.home/'raw').exists());model.assert_not_called()
        self.assertTrue(self.server.knowledge_base.path.is_relative_to(self.private));self.assertEqual(self.server.store.summary()['revision'],before)
    def test_save_original_version_deduplicates_and_does_not_fetch(self):
        identifier='corpus:'+next(iter(self.server.store.documents))
        original=self.server.product_view.document(identifier)
        with patch('harness.run_chat.run') as model,patch('backend.subscriptions.feeds.fetch_feed') as fetch:
            args={'selection':{'kind':'evidence','id':identifier},'tags':['产业'],'use_agent':True}
            first=self.post('/api/knowledge/save',args);second=self.post('/api/knowledge/save',args)
            got=self.post('/api/knowledge/document',{'id':first['item']['id']})['item']
            self.assertEqual(got['body'],original['body']);self.assertEqual(got['body_hash'],original['body_hash'])
            self.assertTrue(second['already_saved']);self.assertEqual(first['state']['revision'],second['state']['revision'])
            model.assert_not_called();fetch.assert_not_called()
    def test_podcast_description_and_hearing_note_are_distinct_saved_knowledge(self):
        source=self.post('/api/subscriptions/add',{'name':'播客接口夹具','kind':'podcast','url':'https://example.org/feed.xml','tags':[]})
        self.post('/api/subscriptions/import',{'source_id':source['source_id'],'xml':'<rss><channel><item><guid>one</guid><title>节目</title><description>人工智能与研发</description></item></channel></rss>'})
        item=self.post('/api/subscriptions/source',{'source_id':source['source_id']})['items'][0]
        selection={'kind':'subscription','id':item['item_id'],'version_id':item['version_id']}
        description=self.post('/api/knowledge/save',{'selection':selection,'tags':[],'use_agent':True})['item']
        note=self.post('/api/notes/create',{'kind':'podcast_note','text':'我听后的转述：AI改变工作安排。','comment':'不是节目逐字引文','selection':selection,'source_start':None,'source_end':None,'playback_seconds':70.25})['note']
        saved=self.post('/api/knowledge/save',{'selection':{'kind':'note','id':note['id']},'tags':[],'use_agent':True})['item']
        self.assertEqual(description['body_kind'],'description_not_transcript')
        self.assertEqual(saved['quote_kind'],'user_hearing_paraphrase');self.assertEqual(saved['provenance']['playback_seconds'],70.25)
        self.assertNotIn('逐字引文',saved['body'])
    def test_archive_restore_and_optout_change_only_personal_scope(self):
        saved=self.save();identifier=saved['item']['id'];before=self.server.store.summary()['revision']
        off=self.post('/api/knowledge/update',{'id':identifier,'changes':{'use_agent':False},'expected_revision':saved['state']['revision']})
        self.assertEqual(off['state']['agent_enabled_count'],0)
        archive=self.post('/api/knowledge/update',{'id':identifier,'changes':{'active':False},'expected_revision':off['state']['revision']})
        self.assertEqual(self.get('/api/knowledge/list')['items'],[])
        archived=self.post('/api/knowledge/list',{'kind':'archived','tag':None,'query':''})
        self.assertEqual(archived['items'][0]['id'],identifier)
        restored=self.post('/api/knowledge/update',{'id':identifier,'changes':{'active':True},'expected_revision':archive['state']['revision']})
        self.assertFalse(restored['item']['use_agent']);self.assertEqual(self.server.store.summary()['revision'],before)

    def association_source(self, kind, title, body):
        source=self.post('/api/subscriptions/add',{'name':title,'kind':kind,'url':f'https://example.org/{kind}.xml','tags':[]})
        xml=f'<rss><channel><item><guid>one</guid><title>{title}</title><description>{body}</description></item></channel></rss>'
        self.post('/api/subscriptions/import',{'source_id':source['source_id'],'xml':xml})
        item=self.post('/api/subscriptions/source',{'source_id':source['source_id']})['items'][0]
        return {'kind':'subscription','id':item['item_id'],'version_id':item['version_id']}

    def test_reader_associations_respect_knowledge_permission_and_original_version(self):
        selection=self.association_source('blog','德州数据中心许可','德州数据中心许可暂停，项目方需要核对并网安排。')
        allowed=self.save(True,'德州数据中心许可仍待复核，项目并网时间要以电网记录为准。')['item']
        private=self.save(False,'德州数据中心许可与并网：只供我阅读的笔记。')['item']
        own=self.post('/api/knowledge/save',{'selection':selection,'tags':[],'use_agent':True})['item']
        revision=self.get('/api/knowledge/state')['revision']
        args={'selection':selection,'use_knowledge':True}
        with patch('harness.run_chat.run') as model,patch('backend.subscriptions.feeds.fetch_feed') as fetch:
            result=self.post('/api/chat/associations',args)
            self.assertEqual(result['selection'],selection)
            self.assertEqual([card['id'] for card in result['matches']],[allowed['id']])
            self.assertNotIn(private['id'],json.dumps(result));self.assertNotIn(own['id'],json.dumps(result))
            self.assertEqual(self.post('/api/chat/associations',{**args,'use_knowledge':False})['matches'],[])
            with self.assertRaises(HTTPError):self.post('/api/chat/associations',args,csrf=False)
            with self.assertRaises(HTTPError):self.post('/api/chat/associations',{**args,'selection':{**selection,'version_id':'0'*64}})
            model.assert_not_called();fetch.assert_not_called()
        self.assertEqual(self.get('/api/knowledge/state')['revision'],revision)

    def test_reader_associations_find_direct_episode_notes_and_label_show_description(self):
        selection=self.association_source('podcast','产业访谈','这是访谈节目的节目介绍。')
        note=self.post('/api/notes/create',{'kind':'podcast_note','text':'我记下了第三段里提到的并网条件。','comment':'',
            'selection':selection,'source_start':None,'source_end':None,'playback_seconds':75})['note']
        saved=self.post('/api/knowledge/save',{'selection':{'kind':'note','id':note['id']},'tags':[],'use_agent':True})['item']
        result=self.post('/api/chat/associations',{'selection':selection,'use_knowledge':True})
        self.assertEqual(result['body_kind'],'description_not_transcript')
        self.assertEqual(result['matches'][0],{'id':saved['id'],'title':saved['title'],'excerpt':saved['body'],
            'body_kind':'user_hearing_paraphrase','basis':'同一期播客随记','playback_seconds':75})
    def test_unknown_fields_csrf_and_stale_revision_cannot_launch_model(self):
        saved=self.save()
        with patch('harness.run_chat.run') as model:
            for route,args,csrf in [('/api/knowledge/save',{'selection':{'kind':'note','id':'bad'},'tags':[],'use_agent':True},False),
                ('/api/knowledge/document',{'id':saved['item']['id'],'path':'../harness/.env.local'},True),
                ('/api/chat/run',self.question(expected_knowledge_revision=0),True),
                ('/api/chat/run',self.question(use_knowledge='true'),True),
                ('/api/knowledge/update',{'id':saved['item']['id'],'changes':{'active':False},'expected_revision':0},True)]:
                with self.assertRaises(HTTPError):self.post(route,args,csrf)
            model.assert_not_called()
    def test_side_agent_freezes_only_enabled_sources_and_toggle_off_is_empty(self):
        allowed=self.save()['item'];self.save(False,'仅供自己阅读的工作计划内容')
        with patch('harness.run_chat.run',return_value=(Path('mock-chat'),{}, {'answer_chinese':'保存材料的说明'})) as model:
            j=self.post('/api/chat/run',self.question());self.assertEqual(self.job(j)['status'],'completed')
            frozen=model.call_args.kwargs['knowledge_snapshot'];self.assertEqual([i['id'] for i in frozen['items']],[allowed['id']])
            j=self.post('/api/chat/run',self.question(use_knowledge=False));self.job(j)
            self.assertEqual(model.call_args.kwargs['knowledge_snapshot']['items'],[])
        self.assertFalse(self.server.research_lock.locked())
    def test_current_knowledge_context_is_scoped_and_optout_cannot_be_overridden(self):
        saved=self.save();s={'kind':'knowledge','id':saved['item']['id']}
        context=self.post('/api/chat/context',{'selection':s,'use_knowledge':True,'expected_knowledge_revision':saved['state']['revision']})
        self.assertEqual(context['knowledge_item']['id'],s['id']);self.assertNotIn('items',context['knowledge'])
        self.post('/api/knowledge/update',{'id':s['id'],'changes':{'use_agent':False},'expected_revision':saved['state']['revision']})
        with patch('harness.run_chat.run') as model:
            with self.assertRaises(HTTPError):self.post('/api/chat/run',self.question(selection=s))
            model.assert_not_called()
    def test_library_revision_change_blocks_old_history_before_model(self):
        saved=self.save()
        with patch('harness.run_chat.run',return_value=(Path('mock-chat'),{}, {'answer_chinese':'保存材料的说明'})) as model:
            j=self.post('/api/chat/run',self.question());self.job(j)
            self.post('/api/knowledge/update',{'id':saved['item']['id'],'changes':{'use_agent':False},'expected_revision':saved['state']['revision']})
            with self.assertRaises(HTTPError):self.post('/api/chat/run',self.question(parent_job_id=j['job_id']))
            self.assertEqual(model.call_count,1)
    def test_change_during_job_keeps_frozen_answer_and_flags_new_library_scope(self):
        saved=self.save();entered=threading.Event();finish=threading.Event();seen={}
        def run(*args,**kwargs):
            seen['snapshot']=copy.deepcopy(kwargs['knowledge_snapshot']);entered.set();finish.wait(4)
            return Path('mock-chat'),{}, {'answer_chinese':'按原版本保存的材料说明'}
        with patch('harness.run_chat.run',side_effect=run):
            j=self.post('/api/chat/run',self.question());self.assertTrue(entered.wait(2))
            try:self.post('/api/knowledge/update',{'id':saved['item']['id'],'changes':{'active':False},'expected_revision':saved['state']['revision']})
            finally:finish.set()
            r=self.job(j)
        self.assertTrue(r['knowledge_changed_since_request']);self.assertFalse(r['scope_changed_since_request'])
        self.assertEqual(seen['snapshot']['items'][0]['id'],saved['item']['id']);self.assertFalse(self.server.research_lock.locked())

