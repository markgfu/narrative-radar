from pathlib import Path
from contextlib import closing
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock
import json,sqlite3,threading,time,unittest
from backend.product.sector_news_jobs import SectorNewsOnlineJobs,build_sector_scope,online_configuration

class OnlineNewsJobsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.root=Path(self.tmp.name)
        self.scope={'sector_id':'semiconductor','day':'2026-10-19','etf_tickers':['159995.SZ']}
        self.briefs=Mock();self.briefs.get.return_value={'run_id':'sector-run-'+'a'*32,'sector_id':'semiconductor','day':'2026-10-19'}
        self.config=lambda:{'configured':True,'missing':[]}
        self.called=threading.Event();self.release=threading.Event();self.calls=[]
    def tearDown(self):self.release.set();self.tmp.cleanup()
    def runner(self,root,scope,**kwargs):
        self.calls.append(scope);self.called.set();self.release.wait(2)
        return {'status':'completed','run_id':'sector-run-'+'a'*32,'brief_id':'sector-brief-'+'b'*32,'runtime_process_reaped':True,'source_tools_idle':True,'coverage':{'items':1}}
    def make(self,**kwargs):
        return SectorNewsOnlineJobs(self.root,Mock(),self.briefs,lambda sector:self.scope,runner=kwargs.pop('runner',self.runner),configuration=kwargs.pop('configuration',self.config),**kwargs)
    def finish(self,jobs,job_id):
        self.release.set();deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            value=jobs.get(job_id)
            if value['status']in {'completed','failed','interrupted','needs_configuration'}:return value
            time.sleep(.01)
        self.fail('fixture worker did not finish')
    def test_same_request_and_concurrent_alias_never_dispatch_twice(self):
        jobs=self.make();first=jobs.start('semiconductor','request-original-01');self.assertTrue(self.called.wait(1))
        second=jobs.start('semiconductor','request-original-01');other=jobs.start('semiconductor','request-second-02')
        self.assertEqual(first['job_id'],second['job_id']);self.assertEqual(other['job_id'],first['job_id'])
        self.assertEqual(self.finish(jobs,first['job_id'])['status'],'completed')
        self.assertEqual(jobs.start('semiconductor','request-second-02')['job_id'],first['job_id']);self.assertEqual(len(self.calls),1)
    def test_missing_configuration_is_durable_and_does_not_call_runner(self):
        jobs=self.make(configuration=lambda:{'configured':False,'missing':['DEEPSEEK_API_KEY']})
        value=jobs.start('semiconductor','request-missing-01')
        self.assertEqual(value['status'],'needs_configuration');self.assertEqual(value['missing'],['DEEPSEEK_API_KEY'])
        jobs.get(value['job_id']);jobs.status();self.assertEqual(self.calls,[])
    def test_busy_other_etf_is_not_aliased_or_reserved_as_wrong_etf(self):
        jobs=self.make();first=jobs.start('semiconductor','request-first-sector-01');self.assertTrue(self.called.wait(1))
        with self.assertRaises(ValueError):jobs.start('etf-510300-sh','request-another-sector-02')
        self.finish(jobs,first['job_id']);jobs.configuration=lambda:{'configured':False}
        jobs.scope_factory=lambda sector:{**self.scope,'sector_id':sector,'etf_tickers':['510300.SH']}
        other=jobs.start('etf-510300-sh','request-another-sector-02')
        self.assertNotEqual(first['job_id'],other['job_id']);self.assertEqual(other['sector_id'],'etf-510300-sh')
        self.assertEqual(other['etf_symbol'],'510300.SH')
    def test_result_from_another_day_is_not_reported_completed(self):
        self.briefs.get.return_value['day']='2026-10-18';jobs=self.make();value=jobs.start('semiconductor','request-wrongday-1')
        self.assertEqual(self.finish(jobs,value['job_id'])['status'],'failed')
    def test_no_new_material_keeps_original_brief_instead_of_claiming_new_publication(self):
        def retain(*args,**kwargs):
            return {'status':'no_new_eligible_material','run_id':'sector-run-'+'c'*32,'retained_run_id':'sector-run-'+'a'*32,'brief_id':'sector-brief-'+'b'*32,'runtime_process_reaped':True,'source_tools_idle':True}
        jobs=self.make(runner=retain);value=jobs.start('semiconductor','request-retained-01');final=self.finish(jobs,value['job_id'])
        self.assertEqual(final['status'],'completed');self.assertTrue(final['no_new_material'])
        self.assertEqual(final['run_id'],'sector-run-'+'a'*32);self.assertEqual(final['collection_run_id'],'sector-run-'+'c'*32)
        self.assertIn('已保留',final['message'])
    def test_progress_omits_untrusted_provider_error_and_private_paths(self):
        def run(root,scope,callbacks,**kwargs):
            callbacks({'stage':'reading','message':'FICTIONAL_SECRET /private/path'})
            self.called.set();self.release.wait(2)
            return {'status':'failed','runtime_process_reaped':True,'source_tools_idle':True,'errors':['FICTIONAL_SECRET']}
        jobs=self.make(runner=run);value=jobs.start('semiconductor','request-progress-1');self.assertTrue(self.called.wait(1))
        self.assertNotIn('FICTIONAL_SECRET',json.dumps(jobs.get(value['job_id'])))
        self.assertNotIn('FICTIONAL_SECRET',json.dumps(self.finish(jobs,value['job_id'])))
    def test_first_empty_result_does_not_claim_to_preserve_a_nonexistent_brief(self):
        def empty(*args,**kwargs):return {'status':'no_new_material','brief_id':None,'run_id':None,'runtime_process_reaped':True,'source_tools_idle':True}
        jobs=self.make(runner=empty);value=jobs.start('semiconductor','request-first-empty-01');final=self.finish(jobs,value['job_id'])
        self.assertTrue(final['no_new_material']);self.assertIsNone(final['brief_id'])
        self.assertIn('尚未生成日报',final['message']);self.assertNotIn('已保留',final['message'])
    def test_scope_hash_tampering_fails_closed(self):
        jobs=self.make(configuration=lambda:{'configured':False});value=jobs.start('semiconductor','request-tamper-01')
        with closing(sqlite3.connect(jobs.path))as db:
            db.execute('DROP TRIGGER online_jobs_no_update');db.execute("UPDATE online_jobs SET scope_json='{}'")
            db.commit()
        with self.assertRaises(ValueError):jobs.get(value['job_id'])
    def test_owner_death_with_live_child_does_not_repeat_paid_work(self):
        checker=lambda pid:{'pid':pid,'state':'absent'if pid==900001 else 'live','born':10}
        jobs=self.make(configuration=lambda:{'configured':False},checker=checker);value=jobs.start('semiconductor','request-recovery-1')
        with jobs.db()as db:
            saved=jobs._read(db,value['job_id']);jobs._append(db,{**saved,'status':'running','owner_identity':{'pid':900001,'state':'live','born':1},'runtime_identity':{'pid':900002,'state':'live','born':10},'runtime_process_reaped':False})
        self.assertEqual(jobs.get(value['job_id'])['status'],'interrupted')
        again=jobs.start('semiconductor','request-recovery-2');self.assertEqual(again['job_id'],value['job_id']);self.assertEqual(self.calls,[])
    def test_known_child_death_unblocks_new_explicit_request_without_replaying_old(self):
        state={'child_live':True}
        checker=lambda pid:{'pid':pid,'state':'absent'if pid==900001 or not state['child_live']else 'live','born':10}
        jobs=self.make(configuration=lambda:{'configured':False},checker=checker);value=jobs.start('semiconductor','request-unblock-01')
        with jobs.db()as db:
            saved=jobs._read(db,value['job_id']);jobs._append(db,{**saved,'status':'running','owner_identity':{'pid':900001,'state':'live','born':1},'runtime_identity':{'pid':900002,'state':'live','born':10},'runtime_process_reaped':False})
        self.assertEqual(jobs.get(value['job_id'])['status'],'interrupted');state['child_live']=False
        next_request=jobs.start('semiconductor','request-unblock-02');self.assertNotEqual(next_request['job_id'],value['job_id'])
        self.assertEqual(jobs.start('semiconductor','request-unblock-01')['job_id'],value['job_id']);self.assertEqual(self.calls,[])
    def test_runner_exception_without_child_identity_never_proves_reaping(self):
        def crash(*args,**kwargs):raise RuntimeError('fixture unknown runtime')
        jobs=self.make(runner=crash);first=jobs.start('semiconductor','request-crash-01');self.finish(jobs,first['job_id'])
        again=jobs.start('semiconductor','request-crash-02');self.assertEqual(first['job_id'],again['job_id'])
    def test_dead_model_cannot_unlock_sources_still_running_in_live_coordinator(self):
        state={'owner_live':True}
        def checker(pid):
            return {'pid':pid,'state':'live'if pid==900001 and state['owner_live']else 'absent','born':10}
        jobs=self.make(configuration=lambda:{'configured':False},checker=checker)
        first=jobs.start('semiconductor','request-source-busy-01')
        with jobs.db()as db:
            saved=jobs._read(db,first['job_id'])
            jobs._append(db,{**saved,'status':'failed','stage':'failed','owner_identity':{'pid':900001,'born':10},
                'runtime_identity':{'pid':900002,'born':10},'runtime_process_reaped':False,'source_tools_idle':False})
        jobs.get(first['job_id'])
        self.assertEqual(jobs.start('semiconductor','request-source-busy-02')['job_id'],first['job_id'])
        with jobs.db()as db:
            current=jobs._read(db,first['job_id'])
            self.assertFalse(current['source_tools_idle']);self.assertFalse(current['runtime_process_reaped'])
        state['owner_live']=False
        next_job=jobs.start('semiconductor','request-source-busy-03')
        self.assertNotEqual(next_job['job_id'],first['job_id'])
        self.assertEqual(jobs.start('semiconductor','request-source-busy-02')['job_id'],first['job_id'])
        self.assertEqual(self.calls,[])
    def test_unknown_coordinator_cannot_prove_pending_sources_closed(self):
        def checker(pid):return {'pid':pid,'state':'unknown'if pid==900001 else 'absent','born':10}
        jobs=self.make(configuration=lambda:{'configured':False},checker=checker)
        first=jobs.start('semiconductor','request-source-unknown-01')
        with jobs.db()as db:
            saved=jobs._read(db,first['job_id'])
            jobs._append(db,{**saved,'status':'failed','owner_identity':{'pid':900001,'born':10},
                'runtime_identity':{'pid':900002,'born':10},'runtime_process_reaped':False,'source_tools_idle':False})
        self.assertEqual(jobs.start('semiconductor','request-source-unknown-02')['job_id'],first['job_id'])
    def test_explicit_nonidle_runner_result_is_persisted_and_blocks_new_request(self):
        def run(*args,**kwargs):
            return {'status':'failed','runtime_process_reaped':True,'source_tools_idle':False}
        jobs=self.make(runner=run);first=jobs.start('semiconductor','request-source-result-01')
        self.finish(jobs,first['job_id'])
        with jobs.db()as db:
            final=jobs._read(db,first['job_id'])
            self.assertFalse(final['runtime_process_reaped']);self.assertFalse(final['source_tools_idle'])
        self.assertEqual(jobs.start('semiconductor','request-source-result-02')['job_id'],first['job_id'])
    def test_old_true_combined_shutdown_receipt_remains_compatible(self):
        jobs=self.make(configuration=lambda:{'configured':False});first=jobs.start('semiconductor','request-old-shutdown-01')
        with jobs.db()as db:
            saved=jobs._read(db,first['job_id']);saved.pop('source_tools_idle')
            jobs._append(db,{**saved,'status':'completed','runtime_process_reaped':True})
        self.assertNotEqual(jobs.start('semiconductor','request-old-shutdown-02')['job_id'],first['job_id'])
    def test_post_runner_result_validation_failure_keeps_actual_shutdown_proofs(self):
        self.briefs.get.return_value['day']='2026-10-18'
        jobs=self.make();first=jobs.start('semiconductor','request-closed-invalid-01');self.finish(jobs,first['job_id'])
        with jobs.db()as db:
            failed=jobs._read(db,first['job_id'])
            self.assertTrue(failed['runtime_process_reaped']);self.assertTrue(failed['source_tools_idle'])
        jobs.configuration=lambda:{'configured':False}
        self.assertNotEqual(jobs.start('semiconductor','request-closed-invalid-02')['job_id'],first['job_id'])
    def test_invalid_sector_and_request_are_rejected_without_reservation(self):
        jobs=self.make()
        with self.assertRaises(ValueError):jobs.start('other','request-invalid-1')
        with self.assertRaises(ValueError):jobs.start('semiconductor','bad')
        self.assertEqual(self.calls,[])
    def test_local_configuration_never_exposes_secret_or_calls_api(self):
        path=self.root/'harness';path.mkdir();(path/'.env.local').write_text('DEEPSEEK_API_KEY=FICTIONAL_KEY\nDEEPSEEK_BASE_URL=https://api.deepseek.com\nDEEPSEEK_MODEL=deepseek-flash\n')
        result=online_configuration(self.root);self.assertTrue(result['configured']);self.assertNotIn('FICTIONAL_KEY',json.dumps(result))
    def test_scope_uses_verified_dated_holdings_and_frozen_prior_brief(self):
        holdings={'status':'official_disclosure','report_period_end':'2026-06-30','published_at':'2026-08-31','available_at':'2026-09-01T21:00:00+08:00','source_sha256':'a'*64,'source_url':'https://example.com/fund.pdf','rows':[{'name':'公司'+str(n),'code':f'{600000+n:06d}'}for n in range(10)]}
        analytics=Mock();analytics.view.return_value={'holdings':holdings};briefs=Mock();briefs.latest.return_value={'brief_id':'brief-fixture','hash':'b'*64,'run_id':'sector-run-'+'c'*32}
        scope=build_sector_scope(self.root,'semiconductor',analytics,Mock(),briefs,clock=lambda:'2026-10-19T12:00:00+08:00')
        self.assertEqual(len(scope['query_seeds']),16);self.assertEqual(scope['carry_forward_run_ids'],['sector-run-'+'c'*32])
        self.assertEqual(scope['query_seeds'][-1]['holding_evidence']['report_period'],'2026-06-30')
        self.assertFalse(scope['holdings_basis']['current_daily_portfolio']);self.assertTrue(all(len(x['query'])<=128 for x in scope['query_seeds']))
        analytics.view.return_value={'holdings':{**holdings,'status':'third_party_disclosure'}}
        self.assertEqual(len(build_sector_scope(self.root,'semiconductor',analytics,Mock(),briefs,clock=lambda:'2026-10-19T12:00:00+08:00')['query_seeds']),6)

if __name__=='__main__':unittest.main()
