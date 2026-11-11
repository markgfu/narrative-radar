"""Guarded sector endpoints; source import is real, execution is an empty fixture.

Every writable service is isolated. No provider, model, or formal news run.
"""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from backend.product.bindings import read_binding
from backend.product.sector_news_plan import DEFAULT_SOURCE
from backend.product.etf_news_profiles import frozen_news_profile
from radar_server import create_radar

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / '.private-social/product-v1/catalog.sqlite'
SAVED = ROOT / '.private-social/daily-development-20261014-v01'


@unittest.skipUnless(CATALOG.is_file() and DEFAULT_SOURCE.is_file(), 'Needs saved catalogue and local source workbook')
class SectorNewsGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.private = Path(self.tmp.name)
        self.before = sha256(CATALOG.read_bytes()).hexdigest()
        target = self.private / 'catalog.sqlite'
        with closing(sqlite3.connect(CATALOG.as_uri() + '?mode=ro', uri=True)) as old, closing(sqlite3.connect(target)) as new:
            old.backup(new)
        paths = read_binding(ROOT, target, (target, SAVED / 'documents.jsonl', SAVED / 'scope.json', SAVED / 'knowledge.sqlite'))
        self.calls = []
        def execute(task, context):
            self.calls.append(task)
            return {'records': [], 'requests': [], 'sources': []}
        self.server = create_radar(ROOT, paths=paths, subscription_path=self.private / 'feeds.sqlite',
                                   sector_news_executor=execute)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.assertEqual(sha256(CATALOG.read_bytes()).hexdigest(), self.before)
        self.tmp.cleanup()

    def post(self, endpoint, args, csrf=True, origin=None):
        headers = {'Content-Type': 'application/json', 'Origin': origin or self.origin}
        if csrf:
            headers['X-Narrative-CSRF'] = self.server.review_token
        with urlopen(Request(self.origin + endpoint, data=json.dumps(args).encode(), headers=headers), timeout=10) as response:
            return json.loads(response.read())

    def catalogue(self):
        with urlopen(self.origin + '/api/sector-news/catalogue', timeout=10) as response:
            return json.loads(response.read())

    def settings(self, sector='semiconductor'):
        with urlopen(self.origin + '/api/sector-news/settings?sector_id=' + sector, timeout=10) as response:
            return json.loads(response.read())['settings']

    def save_settings(self, value=None):
        value = value or self.settings()
        return self.post('/api/sector-news/settings/save', {
            'sector_id': value['sector_id'], 'expected_revision': value['revision'], 'profile_hash': value['profile_hash'],
            'source_list_id': value['source_list_id'], 'source_list_revision': value['source_list_revision'], 'queries': value['queries']})['settings']

    def use_local_scope_fixture(self):
        def factory(sector):
            profile = self.server.etf_news_profiles.get(sector); frozen = frozen_news_profile(profile)
            return {'sector_id': sector, 'day': '2026-10-19', 'etf_tickers': frozen['etf_tickers'], 'theme_terms': frozen['theme_terms'],
                'news_profile': frozen, 'query_seeds': [], 'carry_forward_run_ids': [], 'existing_brief': None}
        self.server.sector_news_online.scope_factory = factory

    def test_catalogue_read_does_not_import_preview_or_collect(self):
        for _ in range(2):
            value = self.catalogue()
            self.assertEqual(value['sources'], [])
            self.assertEqual(value['imports'], [])
            self.assertEqual(value['recent_runs'], [])
        self.assertEqual(self.calls, [])

    def test_profile_configuration_is_local_and_scoped_to_the_requested_etf(self):
        for _ in range(2):
            with urlopen(self.origin+'/api/etf/news-profiles')as response:profiles=json.loads(response.read())
            self.assertEqual(profiles['source_requests'],0);self.assertEqual(profiles['model_calls'],0)
        with urlopen(self.origin+'/api/sector-news/online/status?sector_id=etf-510300-sh')as response:status=json.loads(response.read())
        self.assertEqual(status['scope']['etf_tickers'],['510300.SH']);self.assertEqual(status['etf_symbol'],'510300.SH')
        with self.assertRaises(HTTPError):urlopen(self.origin+'/api/sector-news/online/status?sector_id=semiconductor&extra=1')
        self.assertEqual(self.calls,[])

    def test_catalogue_routes_only_checked_metadata_then_selected_view_keeps_full_validation(self):
        def no_full_read(*args):raise AssertionError('Catalogue must not read all saved article evidence')
        self.server.sector_news_brief.latest=no_full_read
        self.server.sector_news.view=no_full_read
        reference={'brief_id':'sector-brief-'+'a'*32,'run_id':'sector-run-'+'b'*32,
                   'sector_id':'semiconductor','etf_tickers':['159995.SZ'],'status':'ready'}
        run={'run_id':reference['run_id'],'profile':{'sector_id':'semiconductor','etf_tickers':['159995.SZ']},
             'status':'partial','source_evidence_revalidated':False}
        self.server.sector_news_brief.latest_reference=lambda sector:reference if sector=='semiconductor' else None
        self.server.sector_news.run_reference=lambda identity:run
        result=self.catalogue()
        self.assertEqual(result['latest_published_runs']['semiconductor'],run)
        self.assertFalse(result['latest_published_runs']['semiconductor']['source_evidence_revalidated'])
        self.assertEqual(self.calls,[])
        run['profile']['etf_tickers']=['510300.SH']
        result=self.catalogue()
        self.assertNotIn('semiconductor',result['latest_published_runs'])
        self.assertIn('semiconductor',result['published_lookup_errors'])

    def test_new_watchlist_entry_queues_onboarding_before_news_profile_without_a_paid_job(self):
        monitor=self.server.etf_monitor;state=monitor.state();current=[r['symbol']for r in state['watchlist']]
        added=next(r['symbol']for r in monitor.provider.universe()['rows']if r['symbol']not in current)
        order=[]
        self.server.etf_onboarding.start=lambda symbol:order.append(('onboarding',symbol))or{'symbol':symbol}
        self.server.etf_news_profiles.start=lambda symbol,refresh=False:order.append(('news-profile',symbol,refresh))or{'symbol':symbol}
        response=self.post('/api/etf/watchlist',{'symbols':current+[added],'expected_revision':state['revision']})
        self.assertEqual(order,[('onboarding',added),('news-profile',added,True)])
        self.assertEqual(len(response['news_profile_preparations']),1)
        with urlopen(self.origin+'/api/etf/news-profiles')as result:profiles=json.loads(result.read())
        self.assertIn(added,[p['symbol']for p in profiles['items']])
        self.assertIsNone(self.server.sector_news_online.status()['latest_job']);self.assertEqual(self.calls,[])

    def test_profile_prepare_requires_exact_arguments_origin_and_csrf(self):
        seen=[]
        self.server.etf_news_profiles.start=lambda symbol,refresh=False:seen.append((symbol,refresh))or{'profile':{'symbol':symbol}}
        with self.assertRaises(HTTPError):self.post('/api/etf/news-profile/prepare',{'symbol':'510300.SH'},csrf=False)
        with self.assertRaises(HTTPError):self.post('/api/etf/news-profile/prepare',{'symbol':'510300.SH','refresh':True})
        self.assertEqual(seen,[])
        self.post('/api/etf/news-profile/prepare',{'symbol':'510300.SH'})
        self.assertEqual(seen,[('510300.SH',True)]);self.assertEqual(self.calls,[])

    def test_online_configuration_and_missing_config_receipts_never_call_sources(self):
        self.use_local_scope_fixture()
        with urlopen(self.origin+'/api/sector-news/online/status',timeout=10)as response:
            status=json.loads(response.read())
        self.assertFalse(status['configured']);self.assertEqual(status['missing'],['isolated_test_mode'])
        args={'sector_id':'semiconductor','request_id':'request-online-fixture-01'}
        with self.assertRaises(HTTPError) as raised:self.post('/api/sector-news/online/start',args)
        self.assertEqual(raised.exception.code,409)
        rejection=json.loads(raised.exception.read());self.assertFalse(rejection['task_started']);self.assertEqual(rejection['code'],'news_setup_required')
        saved=self.save_settings();args['settings_hash']=saved['settings_hash']
        first=self.post('/api/sector-news/online/start',args)['job']
        self.assertEqual(first['status'],'needs_configuration')
        self.assertEqual(self.post('/api/sector-news/online/start',args)['job'],first)
        self.assertEqual(self.post('/api/sector-news/online/job',{'job_id':first['job_id']})['job'],first)
        action=self.post('/api/agent/act',{'request_id':'request-agent-online-02','message':'生成半导体ETF今天资讯日报','context':{}})
        self.assertTrue(action['handled']);self.assertEqual(action['action'],'sector_news_generate')
        self.assertEqual(action['status'],'needs_configuration');self.assertEqual(self.calls,[])

    def test_settings_read_is_local_bilingual_and_rejects_unknown_scope_arguments(self):
        for _ in range(2):
            value=self.settings();self.assertEqual(value['revision'],0);self.assertFalse(value['configured'])
            self.assertEqual({q['language']for q in value['queries']},{'zh','en'})
            self.assertEqual(value['source_requests'],0);self.assertEqual(value['model_calls'],0)
            self.assertTrue(all(' site:'in q['query']for q in value['preview']['search_plan']))
        for suffix in ('?sector_id=semiconductor&extra=1','?sector_id=semiconductor&sector_id=etf-510300-sh','?sector_id=not-watched'):
            with self.assertRaises(HTTPError):urlopen(self.origin+'/api/sector-news/settings'+suffix)
        self.assertEqual(self.calls,[]);self.assertIsNone(self.server.sector_news_online.status()['latest_job'])

    def test_source_lists_are_reusable_and_settings_remain_per_etf_with_cas(self):
        original=self.settings();source=original['source_lists'][0]
        created=self.post('/api/sector-news/source-list/save',{'id':'source-list-shared-test','name':'自选中英信源',
            'sources':source['sources'],'expected_revision':0})['source_list']
        self.assertEqual(created['revision'],1)
        for sector in ('semiconductor','etf-510300-sh'):
            value=self.settings(sector);value.update(source_list_id=created['id'],source_list_revision=created['revision'])
            saved=self.save_settings(value);self.assertTrue(saved['configured']);self.assertEqual(saved['revision'],1)
            self.assertEqual(saved['source_list_id'],created['id'])
            self.assertEqual({q['language']for q in saved['queries']},{'zh','en'})
        with self.assertRaises(HTTPError):self.save_settings(original)
        self.assertNotEqual(self.settings()['profile_hash'],self.settings('etf-510300-sh')['profile_hash'])
        for bad in ({'id':created['id'],'name':created['name'],'sources':created['sources'],'expected_revision':0},
                    {'id':'source-list-bad','name':'bad','sources':[{**source['sources'][0],'domain':'127.0.0.1'}],'expected_revision':0}):
            with self.assertRaises(HTTPError):self.post('/api/sector-news/source-list/save',bad)
        self.assertEqual(self.calls,[])

    def test_settings_mutations_require_origin_csrf_and_exact_fields(self):
        value=self.settings();args={'sector_id':value['sector_id'],'expected_revision':value['revision'],'profile_hash':value['profile_hash'],
            'source_list_id':value['source_list_id'],'source_list_revision':value['source_list_revision'],'queries':value['queries']}
        source=value['source_lists'][0];source_args={'id':source['id'],'name':source['name'],'sources':source['sources'],'expected_revision':source['revision']}
        for endpoint,body in (('/api/sector-news/settings/save',args),('/api/sector-news/source-list/save',source_args)):
            for csrf,origin,data in ((False,None,body),(True,'https://foreign.invalid',body),(True,None,{**body,'force':True})):
                with self.subTest(endpoint=endpoint),self.assertRaises(HTTPError):self.post(endpoint,data,csrf=csrf,origin=origin)
        args['queries'][0]['text']='半导体 site:evil.net'
        with self.assertRaises(HTTPError)as raised:self.post('/api/sector-news/settings/save',args)
        self.assertEqual(raised.exception.code,400);self.assertIn('检索词',json.loads(raised.exception.read())['error'])
        self.assertEqual(self.settings()['revision'],0);self.assertEqual(self.calls,[])

    def test_online_gate_rejects_missing_and_stale_preview_without_reserving_a_job(self):
        self.use_local_scope_fixture();self.server.sector_news_online.configuration=lambda:{'configured':True,'missing':[]}
        for label,hash_value,code in (('missing',None,'news_setup_required'),):
            args={'sector_id':'semiconductor','request_id':'request-gate-'+label}
            if hash_value:args['settings_hash']=hash_value
            with self.assertRaises(HTTPError)as raised:self.post('/api/sector-news/online/start',args)
            body=json.loads(raised.exception.read());self.assertEqual(raised.exception.code,409);self.assertEqual(body['code'],code);self.assertFalse(body['task_started'])
        saved=self.save_settings();source=saved['source_lists'][0]
        self.post('/api/sector-news/source-list/save',{'id':source['id'],'name':'已修改共用清单','sources':source['sources'],'expected_revision':source['revision']})
        with self.assertRaises(HTTPError)as raised:self.post('/api/sector-news/online/start',{'sector_id':'semiconductor','request_id':'request-stale-config','settings_hash':saved['settings_hash']})
        body=json.loads(raised.exception.read());self.assertEqual(raised.exception.code,409);self.assertEqual(body['code'],'news_setup_changed');self.assertFalse(body['task_started'])
        with self.server.sector_news_online.db()as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM online_jobs').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM online_requests').fetchone()[0],0)
        self.assertEqual(self.calls,[])

    def test_agent_preflight_missing_configuration_is_a_normal_no_model_receipt(self):
        value=self.post('/api/agent/news-preflight',{'request_id':'request-local-preflight','message':'生成半导体ETF今天资讯日报','context':{}})
        self.assertFalse(value['will_start_model']);self.assertTrue(value['result']['handled'])
        self.assertEqual(value['result']['status'],'needs_configuration');self.assertEqual(self.calls,[])
        self.assertIsNone(self.server.sector_news_online.status()['latest_job'])

    def test_news_setup_assets_are_served_without_source_or_model_activity(self):
        for name,mime in (('sector-news-setup.js','javascript'),('sector-news-setup.css','css')):
            with urlopen(self.origin+'/'+name,timeout=10)as response:
                self.assertEqual(response.status,200);self.assertIn(mime,response.headers['Content-Type']);self.assertGreater(len(response.read()),100)
        self.assertEqual(self.calls,[])

    def test_explicit_import_is_idempotent_preview_frozen_and_old_registry_unchanged(self):
        with urlopen(self.origin + '/api/collection/list', timeout=10) as response:
            before = response.read()
        imported = self.post('/api/sector-news/import', {})
        repeated = self.post('/api/sector-news/import', {})
        self.assertEqual(imported['import']['import_id'], repeated['import']['import_id'])
        self.assertEqual(len(imported['catalogue']['sources']), 117)
        self.assertTrue(all(s['enabled'] is False for s in imported['catalogue']['sources']))
        plan = self.post('/api/sector-news/preview', {'sector_id': 'semiconductor'})['plan']
        self.assertEqual(plan, self.server.sector_news_plan.get_plan(plan['plan_id']))
        self.assertEqual(len(plan['tasks']), 4)
        self.assertTrue(all(t['state'] == 'pending' for t in plan['tasks']))
        self.assertEqual(plan['limits']['max_body_requests'], 16)
        self.assertFalse(plan['research_denominator_eligible'])
        self.assertEqual(self.calls, [])
        with urlopen(self.origin + '/api/collection/list', timeout=10) as response:
            self.assertEqual(response.read(), before)

    def test_explicit_run_replays_same_receipt_and_is_available_in_catalogue(self):
        self.post('/api/sector-news/import', {})
        plan = self.post('/api/sector-news/preview', {'sector_id': 'semiconductor'})['plan']
        run = self.post('/api/sector-news/start', {'plan_id': plan['plan_id']})['run']
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            view = self.post('/api/sector-news/view', {'run_id': run['run_id']})
            if view['run']['status'] in {'completed', 'failed', 'partial', 'interrupted'}:
                break
            time.sleep(.01)
        self.assertEqual(view['run']['status'], 'completed')
        self.assertIsNone(view['brief'], 'Reading a completed run must not build a brief')
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(view['coverage']['candidate_count'], 0)
        replay = self.post('/api/sector-news/start', {'plan_id': plan['plan_id']})['run']
        self.assertEqual(replay['run_id'], run['run_id'])
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.catalogue()['recent_runs'][0]['run_id'], run['run_id'])
        brief = self.post('/api/sector-news/brief/build', {'run_id': run['run_id'],
            'day': '2026-10-19', 'document_ids': []})['brief']
        self.assertEqual(brief['status'], 'insufficient_checked_text')
        self.assertEqual(brief['sections'], [])
        saved = self.post('/api/sector-news/view', {'run_id': run['run_id']})['brief']
        self.assertEqual(saved['brief_id'], brief['brief_id'])
        self.assertEqual(len(self.calls), 4)

    def test_mutations_require_same_origin_csrf_and_exact_arguments(self):
        cases = [('/api/sector-news/import', {}, False, None),
                 ('/api/sector-news/online/start',{'sector_id':'semiconductor','request_id':'request-no-csrf-01'},False,None),
                 ('/api/sector-news/online/start',{'sector_id':'semiconductor','request_id':'request-extra-01','force':True},True,None),
                 ('/api/sector-news/brief/build', {'run_id': 'sector-run-' + 'a' * 32,
                  'day': '2026-10-19', 'document_ids': []}, False, None),
                 ('/api/sector-news/brief/publish-reviewed', {'run_id': 'sector-run-' + 'a' * 32,
                  'day': '2026-10-19', 'items': [], 'headline': '标题', 'overview': '概览',
                  'review_reason': '复核'}, False, None),
                 ('/api/sector-news/brief/publish-reviewed', {'run_id': 'sector-run-' + 'a' * 32,
                  'day': '2026-10-19', 'items': [], 'headline': '标题', 'overview': '概览',
                  'review_reason': '复核', 'force': True}, True, None),
                 ('/api/sector-news/import', {}, True, 'https://untrusted.invalid'),
                 ('/api/sector-news/import', {'path': str(DEFAULT_SOURCE)}, True, None),
                 ('/api/sector-news/preview', {'sector_id': 'semiconductor', 'url': 'https://example.org'}, True, None),
                 ('/api/sector-news/start', {'plan_id': 'sector-plan-' + 'a' * 32, 'force': True}, True, None)]
        for endpoint, args, csrf, origin in cases:
            with self.subTest(endpoint=endpoint, args=args), self.assertRaises(HTTPError):
                self.post(endpoint, args, csrf=csrf, origin=origin)
        self.assertEqual(self.catalogue()['imports'], [])
        self.assertEqual(self.calls, [])

    def test_reviewed_publish_forwards_only_exact_explicit_input(self):
        args = {'run_id': 'sector-run-' + 'a' * 32, 'day': '2026-10-19',
                'items': [{'document_id': 'sector-doc-' + 'b' * 32, 'summary': '编辑综述',
                           'short_quote': {'start': 0, 'end': 2}}],
                'headline': '标题', 'overview': '概览', 'review_reason': '逐篇编辑复核'}
        received = []
        def capture(**kwargs):
            received.append(kwargs)
            return {'test_receipt': 'isolated_service_stub'}
        self.server.sector_news_brief.publish_reviewed = capture
        result = self.post('/api/sector-news/brief/publish-reviewed', args)
        self.assertEqual(result, {'brief': {'test_receipt': 'isolated_service_stub'}})
        self.assertEqual(received, [args])
        self.assertEqual(self.calls, [])

    def test_reviewed_publish_accepts_bounded_maximum_chinese_editorial_input(self):
        args = {'run_id': 'sector-run-' + 'a' * 32, 'day': '2026-10-19',
                'items': [{'document_id': 'sector-doc-' + f'{n:032x}', 'summary': '述' * 400,
                           'short_quote': {'start': 0, 'end': 2}} for n in range(24)],
                'headline': '题' * 500, 'overview': '述' * 500, 'review_reason': '核' * 2000}
        self.assertGreater(len(json.dumps(args).encode()), 12000)
        received = []
        def capture(**kwargs):
            received.append(kwargs)
            return {'test_receipt': 'isolated_service_stub'}
        self.server.sector_news_brief.publish_reviewed = capture
        self.post('/api/sector-news/brief/publish-reviewed', args)
        self.assertEqual(received, [args])
        self.assertEqual(self.calls, [])

    def test_invalid_ids_sectors_and_type_values_are_rejected_without_dispatch(self):
        for endpoint, args in [('/api/sector-news/preview', {'sector_id': ['semiconductor']}),
                               ('/api/sector-news/preview', {'sector_id': '../../private'}),
                               ('/api/sector-news/start', {'plan_id': True}),
                               ('/api/sector-news/view', {'run_id': '../private'}),
                               ('/api/sector-news/document', {'run_id': 'sector-run-' + 'a' * 32, 'document_id': '../private'})]:
            with self.subTest(endpoint=endpoint, args=args), self.assertRaises(HTTPError):
                self.post(endpoint, args)
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
