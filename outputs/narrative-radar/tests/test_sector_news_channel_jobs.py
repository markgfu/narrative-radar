"""Multi-source supplements remain available on partial daily failure, locally only."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from backend.product.sector_news_jobs import SectorNewsOnlineJobs


class ChannelJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(); self.root=Path(self.tmp.name); self.calls=[]
        self.scope={'sector_id':'semiconductor','day':'2026-10-19','etf_tickers':['159995.SZ'],
                    'collection_settings':{'channels':{'fixture':True,'sha256':'a'*64}}}
        body='这是已保存的讨论文字；尚未完成叙事复核。'
        self.collection={'schema_version':'fixture','sector_id':'semiconductor','day':'2026-10-19',
            'etf_tickers':['159995.SZ'],'configuration_hash':'a'*64,
            'methods':[{'id':'x','status':'partial'}], 'counts':{'materials':1},
            'materials':[{'id':'sample-1','method_id':'x','body':body,
                          'body_hash':sha256(body.encode('utf8')).hexdigest()}],
            'research_denominator_eligible':False,'model_calls':0,'source_tools_idle':True}
    def tearDown(self): self.tmp.cleanup()
    def jobs(self):
        channels=Mock()
        def collect(*args,**kwargs): self.calls.append('channels'); return deepcopy(self.collection)
        channels.collect.side_effect=collect
        def runner(*args,**kwargs):
            self.calls.append('runner')
            return {'status':'failed','source_tools_idle':True,'runtime_process_reaped':True}
        return SectorNewsOnlineJobs(self.root,Mock(),Mock(),lambda sector:deepcopy(self.scope),
            channels=channels,runner=runner,configuration=lambda:{'configured':True,'missing':[]})
    def finish(self,jobs,job):
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            value=jobs.get(job['job_id'])
            if value['status'] in {'completed','failed','interrupted'}:return value
            time.sleep(.01)
        self.fail('Fixture task did not finish')
    def test_partial_model_failure_keeps_exact_supplements_and_idempotent_request(self):
        jobs=self.jobs(); job=jobs.start('semiconductor','channel-job-fixture-001'); final=self.finish(jobs,job)
        self.assertEqual(final['status'],'failed'); self.assertEqual(self.calls,['channels','runner'])
        self.assertTrue(final['channel_collection']['available'])
        self.assertNotIn(self.collection['materials'][0]['body'],json.dumps(final,ensure_ascii=False))
        self.assertEqual(jobs.channel_materials(job['job_id']),self.collection)
        again=jobs.start('semiconductor','channel-job-fixture-001')
        self.assertEqual(again['job_id'],job['job_id']); self.assertEqual(self.calls,['channels','runner'])
    def test_channel_result_is_committed_and_sync_runs_before_runner(self):
        jobs=self.jobs()
        channel_id=[]
        original=jobs.channels.collect.side_effect
        def collect(scope,frozen,private,callbacks=None):
            channel_id.append(private.parent.name)
            return original(scope,frozen,private,callbacks=callbacks)
        jobs.channels.collect.side_effect=collect
        def sync(collector):
            self.assertIs(collector,jobs.collector)
            self.assertEqual(jobs.channel_materials(channel_id[0]),self.collection)
            self.calls.append('sync')
        with patch('backend.product.news_materials.sync_saved',side_effect=sync) as hook:
            job=jobs.start('semiconductor','channel-job-fixture-sync')
            self.finish(jobs,job)
            deadline=time.monotonic()+3
            while hook.call_count < 2 or len(self.calls) < 4:
                if time.monotonic() >= deadline:self.fail('Final sync did not complete')
                time.sleep(.01)
        self.assertEqual(self.calls,['channels','sync','runner','sync'])

    def test_changed_saved_bytes_are_not_displayed(self):
        jobs=self.jobs(); job=jobs.start('semiconductor','channel-job-fixture-002'); self.finish(jobs,job)
        (jobs.private/job['job_id']/'channel-collection.json').write_text('{}',encoding='utf8')
        with self.assertRaisesRegex(ValueError,'校验失败'):jobs.channel_materials(job['job_id'])
    def test_path_input_never_reaches_private_file_lookup(self):
        jobs=self.jobs()
        with self.assertRaisesRegex(ValueError,'身份不合法'):jobs.channel_materials('../config/x.session.local.json')
    def test_configuration_read_never_runs_sources(self):
        jobs=self.jobs(); jobs.status(); self.assertEqual(self.calls,[])
    def test_orphaned_channel_worker_blocks_model_and_new_collection_until_confirmed_dead(self):
        live={'worker':True}
        checker=lambda pid:{'pid':pid,'state':'live' if live['worker'] or pid!=999991 else 'absent','born':123}
        channels=Mock()
        def stuck(*args,callbacks,**kwargs):
            callbacks({'type':'channel_runtime','identity':{'pid':999991,'state':'live','born':123},'reaped':False})
            raise RuntimeError('fixture stop did not confirm reaping')
        channels.collect.side_effect=stuck
        runner=Mock()
        jobs=SectorNewsOnlineJobs(self.root,Mock(),Mock(),lambda sector:deepcopy(self.scope),channels=channels,
            runner=runner,checker=checker,configuration=lambda:{'configured':True,'missing':[]})
        job=jobs.start('semiconductor','channel-orphan-fixture-001'); final=self.finish(jobs,job)
        self.assertEqual(final['status'],'failed');runner.assert_not_called()
        with jobs.db() as db:self.assertFalse(jobs._read(db,job['job_id'])['source_tools_idle'])
        again=jobs.start('semiconductor','channel-orphan-fixture-002')
        self.assertEqual(again['job_id'],job['job_id']);self.assertEqual(channels.collect.call_count,1)
        live['worker']=False;jobs.configuration=lambda:{'configured':False,'missing':['fixture']}
        newer=jobs.start('semiconductor','channel-orphan-fixture-003')
        self.assertNotEqual(newer['job_id'],job['job_id'])
    def test_wrong_day_is_rejected_even_when_bytes_have_the_saved_receipt_hash(self):
        self.collection['day']='2026-10-18'
        jobs=self.jobs();job=jobs.start('semiconductor','channel-day-fixture-001');self.finish(jobs,job)
        with self.assertRaisesRegex(ValueError,'本次ETF不一致'):jobs.channel_materials(job['job_id'])


if __name__=='__main__':unittest.main()
