import copy
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from datetime import datetime,timezone,timedelta
import unittest
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError

from radar_server import create_radar,bootstrap

ROOT=Path(__file__).resolve().parents[1]


class ProductGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.private=Path(self.tmp.name)
        paths=(self.private/'catalog.sqlite',ROOT/'data/text/documents.jsonl',
            ROOT/'config/retrieval_scope.json',ROOT/'data/retrieval/knowledge.sqlite')
        self.server=create_radar(ROOT,paths=paths,subscription_path=self.private/'feeds.sqlite')
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.origin=f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()

    def get(self,path):
        with urlopen(self.origin+path,timeout=5) as r:return r.read().decode()

    def post(self,path,value,token=True):
        headers={'Content-Type':'application/json','Origin':self.origin}
        if token:headers['X-Narrative-CSRF']=self.server.review_token
        request=Request(self.origin+path,data=json.dumps(value).encode(),headers=headers)
        with urlopen(request,timeout=5) as r:return json.loads(r.read())

    def test_home_assets_and_state_do_not_start_models(self):
        with patch('harness.run_narrative.run') as model:
            self.assertIn('叙事雷达',self.get('/'))
            self.assertIn('renderOverview',self.get('/radar.js'))
            self.assertIn('--green',self.get('/radar.css'))
            state=json.loads(self.get('/api/product/state'))
            self.assertFalse(state['metric_series_enabled']);self.assertFalse(state['returns_ready'])
            self.assertEqual(state['inventory']['registered_narratives'],0)
            model.assert_not_called()

    def tracking_request(self):
        return {'title':'半导体解释观察','proposition':'半导体行业讨论中的芯片解释',
            'term_groups':[['半导体'],['芯片']],'cause':'','effect':'','symbols':['159995.SZ'],'reason':'观察已采资料与自选行情'}

    def test_personal_tracking_roundtrip_is_saved_text_only_and_leaves_catalogue_unchanged(self):
        before=self.server.store.summary()['revision']
        with patch('harness.run_chat.run') as model,patch('subprocess.Popen') as child:
            created=self.post('/api/tracking/create',self.tracking_request())['watch']
            self.assertEqual(created['revision'],1);self.assertFalse(created['human_gold'])
            listing=json.loads(self.get('/api/tracking/list'));self.assertEqual(listing['items'][0]['id'],created['id'])
            scanned=self.post('/api/tracking/scan',{'id':created['id'],'expected_revision':1})
            detail=self.post('/api/tracking/view',{'id':created['id'],'symbol':'159995.SZ'})
            self.assertEqual(detail['model_calls'],0);self.assertEqual(detail['external_requests'],0)
            self.assertIsNone(detail['historical_origin']);self.assertIsNone(detail['association']['correlation'])
            self.assertFalse(detail['catalogue_mutated']);self.assertTrue(detail['evidence'])
            evidence=detail['evidence'][0]
            document=self.post('/api/tracking/document',{'id':created['id'],'evidence_id':evidence['id'],'scan_id':detail['scan']['id']})
            self.assertEqual(sha256(document['document']['body'].encode()).hexdigest(),evidence['body_hash'])
            with self.assertRaises(HTTPError):self.post('/api/tracking/update',{'id':created['id'],'changes':{'title':'旧表单'},'expected_revision':9})
            updated=self.post('/api/tracking/update',{'id':created['id'],'changes':{'title':'修改后的观察'},'expected_revision':1})
            self.assertEqual(updated['watch']['revision'],2)
            changed=self.post('/api/tracking/view',{'id':created['id']})
            self.assertEqual(changed['scan']['definition_revision'],1)
            model.assert_not_called();child.assert_not_called()
        self.assertEqual(self.server.store.summary()['revision'],before)

    def test_tracking_and_source_gap_routes_reject_extra_fields_and_do_not_mutate_collection(self):
        first=json.loads(self.get('/api/collection/list'))['snapshot']
        audit=json.loads(self.get('/api/collection/gaps'))
        self.assertFalse(audit['collection_list_changed']);self.assertEqual(audit['current_collection_revision'],first['revision'])
        self.assertTrue(any(r['name']=='财联社' for r in audit['existing_material_sources']))
        self.assertTrue(any(r['alias_candidate_of']=='证券时报' for r in audit['existing_material_sources']))
        self.assertNotIn('evidence',audit['existing_material_sources'][0])
        for operation,args in [('create',{**self.tracking_request(),'cookie':'client-secret'}),('view',{'id':'../config','path':'arbitrary'}),('document',{'id':'topic-'+'a'*24,'evidence_id':'../../config'}),('scan',{'id':'topic-'+'a'*24,'expected_revision':True})]:
            with self.assertRaises(HTTPError):self.post('/api/tracking/'+operation,args)
        with self.assertRaises(HTTPError):self.post('/api/tracking/create',self.tracking_request(),token=False)
        bad=self.tracking_request();bad['symbols']=['600000.SH']
        with self.assertRaises(HTTPError):self.post('/api/tracking/create',bad)
        self.assertEqual(json.loads(self.get('/api/collection/list'))['snapshot'],first)

    def test_collection_list_versions_are_frozen_in_queued_seed_job(self):
        first=json.loads(self.get('/api/collection/list'))['snapshot']
        self.assertEqual(first['revision'],1);self.assertEqual(len(first['sources']),11)
        job=self.post('/api/etf/seed/start',{'symbol':'159995.SZ','refresh':False})['job']
        updated=self.post('/api/collection/update',{'id':'social-xueqiu','changes':{'enabled':False,'tags':{'topics':['半导体','行业讨论']}},'expected_revision':1})
        self.assertEqual(updated['revision'],2)
        current=self.post('/api/etf/seed/view',{'symbol':'159995.SZ'})
        self.assertEqual(current['job']['id'],job['id'])
        self.assertEqual(current['collection_list']['revision'],1)
        self.assertTrue(next(s for s in current['collection_list']['sources'] if s['id']=='social-xueqiu')['enabled'])
        self.assertFalse(self.server.etf_onboarding.enabled)
        history=json.loads(self.get('/api/collection/history'))['items']
        self.assertEqual([h['revision'] for h in history],[2,1])
        with self.assertRaises(HTTPError):self.post('/api/collection/update',{'id':'social-x','changes':{'enabled':False},'expected_revision':1})

    def test_added_valid_etf_gets_one_queued_initialization_and_same_watchlist_does_not_repeat(self):
        state=json.loads(self.get('/api/etf/state'))
        changed=self.post('/api/etf/watchlist',{'symbols':['159995.SZ','510300.SH','512480.SH'],'expected_revision':state['revision']})
        self.assertEqual(len(changed['onboarding_jobs']),1)
        self.assertEqual(changed['onboarding_jobs'][0]['job']['symbol'],'512480.SH')
        same=self.post('/api/etf/watchlist',{'symbols':['159995.SZ','510300.SH','512480.SH'],'expected_revision':changed['revision']})
        self.assertEqual(same['onboarding_jobs'],[])
        listed=json.loads(self.get('/api/etf/seed/list'))['items']
        self.assertEqual(len(listed),1);self.assertEqual(listed[0]['state'],'queued')

    def test_collection_and_seed_routes_reject_untrusted_inputs_without_source_calls(self):
        with patch('subprocess.run') as run,patch('subprocess.Popen') as proc:
            for route,args,token in [('/api/collection/add',{'source':{'label':'坏入口','adapter':'social','settings':{'platform':'x','cookie':'secret'},'enabled':True,'tags':{}},'expected_revision':1},True),('/api/collection/update',{'id':'social-x','changes':{'tags':{'verification':'verified_original'}},'expected_revision':1},True),('/api/collection/update',{'id':'social-x','changes':{'enabled':False},'expected_revision':1},False),('/api/etf/seed/start',{'symbol':'600000.SH','refresh':False},True),('/api/etf/seed/view',{'symbol':'159995.SZ','path':'../config'},True),('/api/etf/seed/document',{'symbol':'159995.SZ','doc_id':'../cookie'},True)]:
                with self.assertRaises(HTTPError):self.post(route,args,token=token)
            run.assert_not_called();proc.assert_not_called()

    def test_subscription_browse_and_playback_are_scoped_read_only_metadata(self):
        with urlopen(self.origin+'/',timeout=5) as r:
            policy=r.headers['Content-Security-Policy']
        self.assertIn("media-src 'self' https:",policy)
        self.assertIn("connect-src 'self'",policy)
        self.assertIn("frame-ancestors 'none'",policy)
        s=self.post('/api/subscriptions/add',{'name':'界面测试播客','kind':'podcast','url':'https://example.org/feed.xml','tags':[]})
        self.post('/api/subscriptions/import',{'source_id':s['source_id'],'xml':'<rss><channel><link>https://example.org/podcast</link><item><guid>one</guid><title>本地测试节目</title><description>仅用于接口验证</description><enclosure url="https://example.org/one.mp3" type="audio/mpeg"/></item></channel></rss>'})
        with patch('harness.run_narrative.run') as model,patch('backend.subscriptions.feeds.fetch_feed') as fetch:
            listing=self.post('/api/subscriptions/source',{'source_id':s['source_id']});item=listing['items'][0]
            media=self.post('/api/subscriptions/playback',{'item_id':item['item_id'],'version_id':item['version_id']})
            self.assertTrue(media['can_play']);self.assertEqual(media['media_url'],'https://example.org/one.mp3')
            self.assertFalse(media['audio_fetched']);self.assertEqual(media['model_calls'],0)
            for path,payload in [('/api/subscriptions/source',{'source_id':s['source_id'],'db_path':'elsewhere'}),('/api/subscriptions/playback',{'item_id':item['item_id'],'version_id':item['version_id'],'url':'https://other.example/test.mp3'})]:
                with self.assertRaises(HTTPError):self.post(path,payload)
            with self.assertRaises(HTTPError):self.post('/api/subscriptions/source',{'source_id':s['source_id']},token=False)
            model.assert_not_called();fetch.assert_not_called()

    def test_ETF_state_is_read_only_and_poll_is_scoped_and_cached(self):
        stamp=datetime.now(timezone(timedelta(hours=8))).isoformat()
        rows=[{'symbol':s,'last':p,'previous_close':p,'quote_at':stamp,'acquired_at':stamp,'provider':'isolated_test',
            'source_sha256':'a'*64,'alert_eligible':True} for s,p in [('159995.SZ',1),('510300.SH',4)]]
        with patch.object(self.server.etf_data,'quotes',return_value={'rows':rows}) as quote,patch('harness.run_narrative.run') as model:
            state=json.loads(self.get('/api/etf/state'));self.assertEqual(len(state['watchlist']),2);quote.assert_not_called()
            self.post('/api/etf/poll',{});self.post('/api/etf/poll',{});self.assertEqual(quote.call_count,1)
            with self.assertRaises(HTTPError):self.post('/api/etf/poll',{'url':'https://other.example/quote'})
            with self.assertRaises(HTTPError):self.post('/api/etf/poll',{},token=False)
            with self.assertRaises(HTTPError):self.post('/api/etf/watchlist',{'symbols':['600000.SH'],'expected_revision':state['revision']})
            model.assert_not_called()

    def test_ETF_literature_and_research_do_not_release_unvalidated_probability(self):
        audit=self.post('/api/etf/literature',{});self.assertEqual(len(audit['cards']),14)
        research=self.post('/api/etf/research',{'symbol':'159995.SZ'})
        self.assertIsNone(research['predictive_protocol']['probability']);self.assertIsNone(research['correlation'])
        self.assertEqual(research['model_calls'],0)
        with self.assertRaises(HTTPError):self.post('/api/etf/research',{'symbol':'159995.SZ','db_path':'../config'})

    def test_foreign_host_and_missing_write_token_rejected(self):
        with self.assertRaises(HTTPError) as e:
            urlopen(Request(self.origin+'/',headers={'Host':'evil.example'}),timeout=5)
        self.assertEqual(e.exception.code,403)
        with self.assertRaises(HTTPError) as e:self.post('/api/brief',{'cadence':'daily'},token=False)
        self.assertEqual(e.exception.code,403)

    def test_source_search_recovers_the_exact_body_version(self):
        result=self.post('/api/evidence/search',{'query':'需求','platform':'news'})
        self.assertGreater(result['matched_versions'],0)
        ref=result['items'][0]
        doc=self.post('/api/evidence/document',{'document_id':ref['document_id']})
        self.assertEqual(sha256(doc['body'].encode()).hexdigest(),ref['body_hash'])
        self.assertIn(doc['scope'],{'recent_collection_unreviewed','review_corpus'})

    def test_market_context_is_read_only_fixed_etfs_without_model_calls(self):
        before=self.server.store.summary()['revision']
        with patch('harness.run_narrative.run') as model:
            context=self.post('/api/market/context',{})
            self.assertFalse(context['total_return_ready'])
            self.assertFalse(context['five_trading_day_label_ready'])
            model.assert_not_called()
        self.assertEqual(before,self.server.store.summary()['revision'])
        with self.assertRaises(HTTPError):self.post('/api/market/context',{'path':'../../harness/.env.local'})

    def test_headline_gateway_rejects_arbitrary_sources_and_does_not_call_models(self):
        revision=self.server.store.summary()['revision']
        with patch('harness.run_chat.run') as model:
            listing=self.post('/api/headlines/list',{})
            self.assertEqual(listing['model_calls'],0)
            with self.assertRaises(HTTPError):self.post('/api/headlines/list',{'db_path':'../../harness/.env.local'})
            with self.assertRaises(HTTPError):self.post('/api/headlines/detail',{'kind':'subscription','id':'../../harness/.env.local','version_id':'f'*64})
            with self.assertRaises(HTTPError):self.post('/api/headlines/list',{},token=False)
            model.assert_not_called()
        self.assertEqual(self.server.store.summary()['revision'],revision)

    def test_document_identity_cannot_read_an_arbitrary_file(self):
        with self.assertRaises(HTTPError) as e:self.post('/api/evidence/document',{'document_id':'../../harness/.env.local'})
        self.assertEqual(e.exception.code,400)
        self.assertNotIn('.env.local',e.exception.read().decode())

    def test_stale_client_scope_rejected_before_starting_a_model(self):
        doc=next(iter(self.server.store.documents))
        with patch('harness.run_narrative.run') as model:
            with self.assertRaises(HTTPError):
                self.post('/api/catalog/harness',{'mode':'discover','doc_id':doc,'expected_catalogue_revision':99999})
            model.assert_not_called()

    def test_completed_model_job_remains_bound_to_its_original_revision(self):
        doc=next(iter(self.server.store.documents))
        with patch('harness.run_narrative.run',return_value=(self.private/'fake-output',{}, {'causal_edges':[]})):
            job=self.post('/api/catalog/harness',{'mode':'discover','doc_id':doc})
            for _ in range(30):
                result=self.post('/api/catalog/job',{'job_id':job['job_id']})
                if result['status']!='running':break
                time.sleep(.01)
        self.assertFalse(result['scope_changed_since_request'])
        rows=json.loads((ROOT/'artifacts/extraction/review-20261013-v01/reviewed_candidates.json').read_text(encoding='utf8'))
        candidate=copy.deepcopy(next(r for r in rows if r['doc_id']=='em:202610093891087867'))
        candidate['causal_edges']=[candidate['causal_edges'][1]]
        self.server.store.discover(candidate,'separate later review')
        changed=self.post('/api/catalog/job',{'job_id':job['job_id']})
        self.assertTrue(changed['scope_changed_since_request'])

    def test_original_capture_and_later_intake_are_not_relabelled(self):
        doc=next(iter(self.server.store.documents.values()))
        doc['captured_at']='2026-10-11T00:00:00+08:00'
        view=self.server.product_view.document('corpus:'+doc['doc_id'])
        self.assertEqual(view['captured_at'],doc['captured_at'])
        self.assertEqual(view['available_at'],doc['available_at'])
        self.assertNotEqual(view['captured_at'],view['available_at'])

    def test_private_feed_tokens_do_not_enter_state_or_brief(self):
        marker='fictional-private-test-token-123456789'
        self.post('/api/subscriptions/add',{'name':'测试订阅','kind':'newsletter',
            'url':'https://example.com/feed?token='+marker,'tags':['半导体']})
        self.assertNotIn(marker,self.get('/api/subscriptions'))
        brief=self.post('/api/brief',{'cadence':'daily'})
        self.assertNotIn(marker,json.dumps(brief))
        self.assertEqual(brief['model_calls'],0)

    def test_personal_preview_empty_run_does_not_call_model_or_write_catalogue(self):
        before=self.server.store.summary()['revision']
        with patch('harness.run_subscription.run') as model:
            preview=self.post('/api/subscriptions/brief-preview',{'cadence':'weekly'})
            self.assertFalse(preview['can_generate'])
            with self.assertRaises(HTTPError):self.post('/api/subscriptions/brief-run',{'snapshot_id':preview['snapshot_id']})
            model.assert_not_called()
        self.assertEqual(before,self.server.store.summary()['revision'])

    def test_personal_document_and_model_request_cannot_escape_preview_scope(self):
        s=self.post('/api/subscriptions/add',{'name':'私人订阅','kind':'blog','url':None,'tags':[]})
        self.post('/api/subscriptions/import',{'source_id':s['source_id'],'xml':'<rss><channel><item><guid>a</guid><title>标题</title><description>所采文字</description></item></channel></rss>'})
        preview=self.post('/api/subscriptions/brief-preview',{'cadence':'daily'});i=preview['items'][0]
        doc=self.post('/api/subscriptions/brief-document',{'snapshot_id':preview['snapshot_id'],'item_id':i['item_id'],'version_id':i['version_id']})
        self.assertEqual(doc['body'],'所采文字')
        with self.assertRaises(HTTPError):self.post('/api/subscriptions/brief-document',{'snapshot_id':preview['snapshot_id'],'item_id':i['item_id'],'version_id':'wrong'})
        with self.assertRaises(HTTPError):self.post('/api/subscriptions/brief-run',{'snapshot_id':preview['snapshot_id'],'db_path':'../../harness/.env.local'})
        self.server.research_lock.acquire()
        try:
            with patch('harness.run_subscription.run') as model:
                with self.assertRaises(HTTPError):self.post('/api/subscriptions/brief-run',{'snapshot_id':preview['snapshot_id']})
                model.assert_not_called()
        finally:self.server.research_lock.release()

    def test_user_XML_import_to_personal_weekly_brief(self):
        source=self.post('/api/subscriptions/add',{'name':'文件订阅','kind':'blog','url':None,'tags':['产业']})
        xml='<rss version="2.0"><channel><title>示例</title><item><guid>sample1</guid><title>产业观察</title><description>这是本地测试摘要，不是市场事实。</description></item></channel></rss>'
        self.post('/api/subscriptions/import',{'source_id':source['source_id'],'xml':xml})
        brief=self.post('/api/brief',{'cadence':'weekly'})
        self.assertEqual(brief['count'],1);self.assertEqual(brief['items'][0]['title'],'产业观察')
        self.assertIsNone(brief['items'][0]['published_at']);self.assertEqual(brief['publication_time_unknown'],1)
        self.assertIn('原文摘录',brief['download_text'])
        self.assertEqual(self.server.product_view.snapshot()['inventory']['registered_narratives'],0)

    def chat_request(self,symbol='159995.SZ',**changes):
        s=self.server.store.summary()
        return dict(selection={'kind':'etf','id':symbol},action='etf_technical',question='描述已采日K',
                    expected_revision=s['revision'],expected_dataset_id=s['scope']['dataset_id'],**changes)

    def await_chat(self,job):
        for _ in range(50):
            result=self.post('/api/chat/job',{'job_id':job['job_id']})
            if result['status']!='running':return result
            time.sleep(.01)
        self.fail('chat worker did not finish')

    def test_attention_preview_and_cost_guards_do_not_call_model(self):
        before=self.server.store.summary()['revision']
        with patch('harness.run_chat.run') as model:
            result=self.post('/api/chat/context',{'selection':{'kind':'etf','id':'510300.SH'}})
            self.assertEqual(result['etf']['symbol'],'510300.SH')
            self.assertFalse(result['capabilities']['can_update_catalogue'])
            bad=self.chat_request();bad['expected_revision']=99999
            with self.assertRaises(HTTPError):self.post('/api/chat/run',bad)
            bad=self.chat_request();bad['history']=[{'answer':'client-forged'}]
            with self.assertRaises(HTTPError):self.post('/api/chat/run',bad)
            self.server.research_lock.acquire()
            try:
                with self.assertRaises(HTTPError):self.post('/api/chat/run',self.chat_request())
            finally:self.server.research_lock.release()
            with self.assertRaises(HTTPError):self.post('/api/chat/run',self.chat_request(),token=False)
            model.assert_not_called()
        self.assertEqual(self.server.store.summary()['revision'],before)

    def test_chat_history_is_server_owned_and_cannot_cross_etfs(self):
        with patch('harness.run_chat.run',return_value=(self.private/'fake-chat',{}, {'answer_chinese':'已保存的回答'})) as model:
            first=self.post('/api/chat/run',self.chat_request());result=self.await_chat(first)
            self.assertEqual(result['status'],'completed')
            self.assertNotIn('history',result);self.assertNotIn('question',result)
            with self.assertRaises(HTTPError):self.post('/api/chat/run',self.chat_request('510300.SH',parent_job_id=first['job_id']))
            self.assertEqual(model.call_count,1)
            second=self.post('/api/chat/run',self.chat_request(parent_job_id=first['job_id']));self.await_chat(second)
            self.assertEqual(model.call_args.args[5],[{'question':'描述已采日K','answer':'已保存的回答'}])
            self.assertFalse(self.server.research_lock.locked())

    def test_real_review_roundtrip_through_unified_catalogue_routes(self):
        original=ROOT/'data/text/documents.jsonl';before=sha256(original.read_bytes()).hexdigest()
        rows=json.loads((ROOT/'artifacts/extraction/review-20261013-v01/reviewed_candidates.json').read_text(encoding='utf8'))
        extraction=copy.deepcopy(next(r for r in rows if r['doc_id']=='em:202610093891087867'))
        extraction['causal_edges']=[extraction['causal_edges'][1]]
        cid=self.server.store.discover(extraction,'fixture development review')[0]
        c=json.loads(self.get('/api/catalog/state'))['candidates'][0]
        d={'title':'测试档案','cause':c['edge']['cause'],'effect':c['edge']['effect'],'condition':'unspecified','horizon':'unspecified'}
        plan=self.post('/api/catalog/preview',{'operation':'register','candidate_id':cid,'definition':d,
            'reviewer':'test reviewer','reason':'来源与限定表述已核对，仅工程测试'})
        receipt=self.post('/api/catalog/confirm',{'plan_id':plan['plan_id'],'confirmations':plan['confirmations']})
        dossier=self.post('/api/catalog/dossier',{'narrative_id':receipt['narrative_id']})
        self.assertEqual(dossier['record']['evidence'][0]['candidate']['edge']['evidence'],c['edge']['evidence'])
        self.assertFalse(dossier['human_gold']);self.assertFalse(dossier['causal_ETF_effect_estimated'])
        revision=self.server.store.summary()['revision']
        observation=self.post('/api/narrative/observations',{'narrative_id':receipt['narrative_id']})
        self.assertEqual(observation['observations']['snapshot_id'],observation['dossier']['snapshot_id'])
        self.assertEqual(observation['observations']['source_documents'],1)
        self.assertIsNone(observation['observations']['verified_author_accounts'])
        self.assertEqual(self.server.store.summary()['revision'],revision)
        with self.assertRaises(HTTPError):
            self.post('/api/narrative/observations',{'narrative_id':receipt['narrative_id']},token=False)
        review=self.post('/api/catalog/annotate-source',{'narrative_id':receipt['narrative_id'],
            'candidate_id':cid,'definition_version':1,'target_hash':observation['observations']['definition_hash'],
            'expected_revision':revision,'position':'undetermined','evidence':c['edge']['evidence'][:1],
            'reason':'仅用于接口验证，不是语义标签金标准','reviewer':'fixture','reviewer_kind':'codex_demo_review'})
        self.assertFalse(review['reused'])
        after=self.post('/api/narrative/observations',{'narrative_id':receipt['narrative_id']})
        self.assertEqual(after['observations']['author_position_documents'],{'undetermined':1})
        self.assertFalse(after['dossier']['record']['source_observations'][0]['human_gold'])
        self.assertEqual(sha256(original.read_bytes()).hexdigest(),before)


class ProductBootstrapTests(unittest.TestCase):
    def test_bootstrap_clones_source_and_never_resets_product_edits(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'.private-social/x-review-20261013-v01/candidate_queue.sqlite'
            source.parent.mkdir(parents=True)
            with closing(sqlite3.connect(source)) as db:
                db.execute('CREATE TABLE marks(id TEXT)');db.execute("INSERT INTO marks VALUES('original')");db.commit()
            corpus=root/'.private-social/unified-development-20261013-v01';corpus.mkdir()
            for name in ['documents.jsonl','scope.json','knowledge.sqlite']:(corpus/name).write_text('fixture',encoding='utf8')
            product=bootstrap(root)[0]
            with closing(sqlite3.connect(product)) as db:db.execute("INSERT INTO marks VALUES('product edit')");db.commit()
            self.assertEqual(bootstrap(root)[0],product)
            with closing(sqlite3.connect(product)) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM marks').fetchone()[0],2)
            with closing(sqlite3.connect(source)) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM marks').fetchone()[0],1)
