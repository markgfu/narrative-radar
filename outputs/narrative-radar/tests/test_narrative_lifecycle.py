"""Persistence, adversarial time/evidence and real Harness-tool boundary checks."""
import copy
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
import subprocess

from backend.text.corpus import load_corpus
from backend.narratives.store import NarrativeStore
from backend.narratives.discovery import validate_gate, compile_discovery
from backend.retrieval.tools import ResearchTools
from text_service import create_server
from narrative_server import create_workbench
from harness.run_narrative import validate_dossier_answer

ROOT = Path(__file__).resolve().parents[1]
CONFIRM = ['source_quote','causal_relation','scope_and_conditions','not_verified_ETF_effect']


class NarrativeLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = load_corpus(ROOT/'data/text/documents.jsonl')
        cls.scope = json.loads((ROOT/'config/retrieval_scope.json').read_text(encoding='utf8'))
        rows = json.loads((ROOT/'artifacts/extraction/review-20261013-v01/reviewed_candidates.json').read_text(encoding='utf8'))
        cls.initial = next(r for r in rows if r['doc_id']=='em:202610093891087867')
        cls.initial = copy.deepcopy(cls.initial)
        cls.initial['causal_edges'] = [cls.initial['causal_edges'][1]]
        cls.definition = {'title':'AI需求与设备需求','cause':'AI相关存储与逻辑需求',
            'effect':'半导体设备需求增长','condition':'unspecified','horizon':'unspecified'}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = '2026-10-13T12:00:00+08:00'
        self.store = NarrativeStore(Path(self.tmp.name)/'catalog.sqlite',self.docs,self.scope,lambda:self.now)
        self.cid = self.store.discover(self.initial,'actual-reviewed-development-example')[0]

    def tearDown(self):
        self.tmp.cleanup()

    def preview(self,op='register',**kwargs):
        return self.store.preview(op,candidate_id=self.cid if op!='revise' else None,
            definition=copy.deepcopy(self.definition) if op in {'register','revise','branch'} else None,
            reason='逐字核对原因、结果、归属与未指定期限',reviewer='test reviewer',**kwargs)

    def register(self):
        p = self.preview()
        return self.store.confirm(p['plan_id'],CONFIRM)['narrative_id']

    def test_preview_has_no_registration_or_event_side_effect(self):
        before = self.store.summary()
        self.preview()
        after = self.store.summary()
        self.assertEqual(before,after)

    def test_partial_confirmation_and_expired_preview_rejected(self):
        p = self.preview()
        with self.assertRaises(ValueError): self.store.confirm(p['plan_id'],CONFIRM[:2])
        self.now = '2026-10-13T12:16:00+08:00'
        with self.assertRaises(ValueError): self.store.confirm(p['plan_id'],CONFIRM)
        self.assertEqual(self.store.summary()['records'],[])

    def test_stale_preview_cannot_overwrite_another_confirmation(self):
        a,b = self.preview(),self.preview()
        self.store.confirm(a['plan_id'],CONFIRM)
        with self.assertRaises(ValueError): self.store.confirm(b['plan_id'],CONFIRM)

    def test_confirm_idempotent_even_after_another_event(self):
        p = self.preview(); a = self.store.confirm(p['plan_id'],CONFIRM)
        self.store.check(a['narrative_id'])
        rev = self.store.summary()['revision']
        self.assertEqual(a,self.store.confirm(p['plan_id'],CONFIRM))
        self.assertEqual(rev,self.store.summary()['revision'])

    def test_discovery_idempotent_but_versions_not_silently_overwritten(self):
        rev = self.store.summary()['revision']
        self.assertEqual([self.cid],self.store.discover(self.initial,'same-original-record'))
        self.assertEqual(rev,self.store.summary()['revision'])
        changed = copy.deepcopy(self.initial); changed['causal_edges'][0]['effect'] += '（待审修订）'
        self.assertNotEqual(self.cid,self.store.discover(changed,'separate-review')[0])

    def test_fabricated_original_quote_or_source_hash_or_url_rejected(self):
        for field in ['quote','body_hash','url']:
            x = copy.deepcopy(self.initial)
            if field=='quote': x['causal_edges'][0]['evidence'][0]['quote']='编造的原文'
            else: x[field]='forged'
            with self.subTest(field=field),self.assertRaises(ValueError): self.store.discover(x,'invalid')

    def test_source_attribution_without_original_intro_rejected(self):
        x = copy.deepcopy(self.initial);x['causal_edges'][0]['attribution_evidence']=[]
        with self.assertRaises(ValueError): self.store.discover(x,'invalid')

    def test_future_availability_cannot_pass_by_using_published_date(self):
        scope = copy.deepcopy(self.scope);scope['as_of']='2026-10-10T23:59:00+08:00'
        other = NarrativeStore(Path(self.tmp.name)/'earlier.sqlite',self.docs,scope,lambda:self.now)
        with self.assertRaises(ValueError): other.discover(self.initial,'older-publication-not-capture')

    def test_database_cannot_be_reopened_for_another_scope(self):
        scope = copy.deepcopy(self.scope);scope['etf']='510300.SH'
        with self.assertRaises(ValueError): NarrativeStore(self.store.path,self.docs,scope)

    def test_registration_is_not_backdated_to_news_publication(self):
        nid = self.register(); r = self.store.frozen(nid)['record']
        self.assertEqual(r['first_registered_at'],self.now)
        self.assertNotEqual(r['first_registered_at'],r['earliest_observed_in_panel']['published_at'])
        with self.assertRaises(ValueError): self.store.frozen(nid,'2026-10-12T12:00:00+08:00')

    def test_revisions_preserve_original_history_at_cutoff(self):
        nid = self.register(); old = self.store.frozen(nid)
        self.now='2026-10-13T12:01:00+08:00'
        self.definition = {**self.definition,'title':'更精确的待审名称'}
        p = self.preview('revise',narrative_id=nid)
        self.store.confirm(p['plan_id'],CONFIRM)
        self.assertEqual(self.store.frozen(nid,old['catalog_as_of'])['record']['version'],1)
        self.assertEqual(self.store.frozen(nid)['record']['version'],2)
        self.assertEqual(len(self.store.frozen(nid)['timeline']),2)

    def test_baseline_and_unchanged_check_stay_quiet_without_fake_dormancy(self):
        nid = self.register(); a = self.store.check(nid); rev = self.store.summary()['revision']
        b = self.store.check(nid)
        self.assertTrue(a['baseline']);self.assertFalse(a['notify']);self.assertTrue(b['reused'])
        self.assertEqual(rev,self.store.summary()['revision'])
        self.assertEqual(b['activity_status'],'unknown_without_fixed_panel')

    def test_changed_pending_candidates_are_tracked_not_automatically_attached(self):
        nid=self.register(); self.store.check(nid)
        x=copy.deepcopy(self.initial);x['causal_edges'][0]['effect']+='（不同措辞待审核）'
        self.now='2026-10-13T12:01:00+08:00'; new = self.store.discover(x,'new-candidate')[0]
        check=self.store.check(nid)
        self.assertIn(new,check['new_pending_candidates']);self.assertTrue(check['notify'])
        self.assertEqual(len(self.store.frozen(nid)['record']['evidence']),1)

    def test_implied_and_noncausal_relations_cannot_auto_enter_catalogue(self):
        for field,value in [('support_type','implied'),('relation_kind','purpose')]:
            x=copy.deepcopy(self.initial);x['causal_edges'][0][field]=value
            cid=self.store.discover(x,'pending')[0]
            with self.assertRaises(ValueError):
                self.store.preview('register',cid,definition=self.definition,reason='review',reviewer='test')

    def test_branch_keeps_parent_and_versions(self):
        nid=self.register();x=copy.deepcopy(self.initial);x['causal_edges'][0]['effect']+='（分支待审）'
        cid=self.store.discover(x,'branch-development')[0]
        definition={**self.definition,'title':'新分支','effect':'另一个目标待审'}
        p=self.store.preview('branch',cid,nid,definition,reason='目标不同，建立分支',reviewer='test')
        child=self.store.confirm(p['plan_id'],CONFIRM)['narrative_id']
        self.assertEqual(self.store.frozen(child)['record']['parent_id'],nid)
        self.assertEqual(self.store.frozen(nid)['record']['version'],1)

    def test_catalogue_tools_pin_snapshot_and_share_six_call_budget(self):
        nid=self.register();snapshot=self.store.frozen(nid)
        scope={**self.scope,'narrative_id':nid}
        tools=ResearchTools(self.docs,scope,'catalog-test',ROOT/'data/retrieval/knowledge.sqlite',catalog_snapshot=snapshot)
        self.store.check(nid)
        for i in range(6):
            result=tools.get_narrative(nid)
            self.assertIsNone(result['latest_check'])
            self.assertEqual(result['catalog_snapshot_id'],snapshot['snapshot_id'])
        with self.assertRaises(ValueError):tools.get_narrative_timeline(nid)
        with self.assertRaises(ValueError):tools._catalog('other-narrative')

    def test_model_http_service_has_no_write_routes(self):
        nid=self.register();snapshot=self.store.frozen(nid)
        server=create_server(self.docs,{**self.scope,'narrative_id':nid},'no-writes',
            index_path=ROOT/'data/retrieval/knowledge.sqlite',catalog_snapshot=snapshot)
        t=threading.Thread(target=server.serve_forever);t.start()
        try:
            req=urllib.request.Request(f'http://127.0.0.1:{server.server_port}/confirm',data=b'{}',
                headers={'Content-Type':'application/json'})
            with self.assertRaises(urllib.error.HTTPError) as err:urllib.request.urlopen(req)
            self.assertEqual(err.exception.code,404)
        finally:server.shutdown();server.server_close();t.join()

    def test_local_review_endpoint_rejects_cross_origin_writes(self):
        # Workbench loads its production corpus but uses an isolated test database.
        server=create_workbench(self.store.path)
        t=threading.Thread(target=server.serve_forever);t.start()
        try:
            req=urllib.request.Request(f'http://127.0.0.1:{server.server_port}/api/confirm',data=b'{}',
                headers={'Content-Type':'application/json','Origin':'https://unrelated.example'})
            with self.assertRaises(urllib.error.HTTPError) as err:urllib.request.urlopen(req)
            self.assertEqual(err.exception.code,403)
        finally:server.shutdown();server.server_close();t.join()

    def test_gate_rejects_nonoriginal_and_second_step_outside_selected_quotes(self):
        d=self.docs[self.initial['doc_id']];quote=self.initial['causal_edges'][0]['evidence'][0]['quote']
        gate=validate_gate({'schema_version':'narrative-relation-gate-v0.1','items':[
            {'relation_kind':'purpose','quote':quote,'rationale':'测试分类不进入叙事'}]},d)
        edge=copy.deepcopy(self.initial['causal_edges'][0])
        for k in ['record_id','evidence','attribution_evidence','fact_verification','model_record_id','decision','reason']:
            edge.pop(k,None)
        edge['evidence_quotes']=[quote]
        edge['attribution_quotes']=[s['quote'] for s in self.initial['causal_edges'][0]['attribution_evidence']]
        raw={'schema_version':'narrative-discovery-v0.1','causal_edges':[edge],'abstention_reasons':[]}
        with self.assertRaises(ValueError):compile_discovery(raw,gate,d,self.scope)
        with self.assertRaises(ValueError):validate_gate({'schema_version':'narrative-relation-gate-v0.1',
            'items':[{'relation_kind':'causal_explanation','quote':'伪造正文','rationale':'test'}]},d)

    def test_later_corpus_extends_same_narrative_without_rewriting_historical_cutoff(self):
        nid=self.register(); old=self.store.frozen(nid)
        self.now='2026-10-15T12:00:00+08:00'
        docs=copy.deepcopy(self.docs)
        new=copy.deepcopy(docs[self.initial['doc_id']])
        new.update(doc_id='synthetic-next-day-version',available_at='2026-10-14T12:00:00+08:00',
                   ingested_at='2026-10-14T12:00:00+08:00',published_at='2026-10-14T10:00:00+08:00')
        docs[new['doc_id']]=new
        scope={**self.scope,'as_of':'2026-10-15T10:00:00+08:00','dataset_id':'synthetic-expanded-test-union'}
        self.store.advance(docs,scope)
        self.store.check(nid)
        x=copy.deepcopy(self.initial);x.update(doc_id=new['doc_id'],as_of=scope['as_of'])
        cid=self.store.discover(x,'synthetic-test-not-real-followup')[0]
        p=self.store.preview('attach',cid,nid,reason='synthetic fixture',reviewer='test')
        self.store.confirm(p['plan_id'],CONFIRM)
        historical=self.store.frozen(nid,old['catalog_as_of'])
        current=self.store.frozen(nid)
        self.assertEqual(historical['evidence_as_of'],self.scope['as_of'])
        self.assertEqual(len(historical['record']['evidence']),1)
        self.assertEqual(len(current['record']['evidence']),2)
        self.assertEqual(current['evidence_as_of'],scope['as_of'])
        self.assertEqual(current['record']['narrative_id'],nid)

    def test_corpus_advance_rejects_old_original_mutation_and_future_cutoff(self):
        docs=copy.deepcopy(self.docs);docs[self.initial['doc_id']]['body']='changed'
        with self.assertRaises(ValueError):self.store.advance(docs,self.scope)
        scope={**self.scope,'as_of':'2026-10-14T12:00:00+08:00'}
        with self.assertRaises(ValueError):self.store.advance(self.docs,scope)

    def test_original_source_change_cannot_be_hidden_in_frozen_catalogue(self):
        nid=self.register()
        self.store.documents[self.initial['doc_id']]['url']='https://different.example'
        with self.assertRaises(ValueError):self.store.frozen(nid)

    def test_answer_cannot_use_another_snapshot_or_fabricated_source_quote(self):
        nid=self.register(); snapshot=self.store.frozen(nid)
        tools=ResearchTools(self.docs,{**self.scope,'narrative_id':nid},'answer-test',
            ROOT/'data/retrieval/knowledge.sqlite',catalog_snapshot=snapshot)
        c=snapshot['record']['evidence'][0]['candidate'];q=c['edge']['evidence'][0]
        receipts=[{'tool':'get_narrative','result':tools.get_narrative(nid)},
                  {'tool':'get_narrative_timeline','result':tools.get_narrative_timeline(nid)},
                  {'tool':'get_passage','result':tools.get_passage(c['doc_id'],c['body_hash'],q['start'],q['end'])}]
        answer={'answer_chinese':'有原文依据的候选解释，尚待事实核验。',
            'catalog_snapshot_id':snapshot['snapshot_id'],
            'evidence_citations':[{'item_id':c['doc_id'],'body_hash':c['body_hash'],'url':c['url'],**q}]}
        self.assertTrue(validate_dossier_answer(answer,receipts,snapshot)['exact_quote_checks_passed'])
        bad=copy.deepcopy(answer);bad['catalog_snapshot_id']='old-other-snapshot'
        with self.assertRaises(ValueError):validate_dossier_answer(bad,receipts,snapshot)
        bad=copy.deepcopy(answer);bad['evidence_citations'][0]['quote']='未取回的原文'
        with self.assertRaises(ValueError):validate_dossier_answer(bad,receipts,snapshot)

    def test_executed_plugin_has_three_or_five_tools_and_denies_model_writes(self):
        script='''import {apply} from './harness/retrieval-tools.mjs';
import {join} from 'node:path';
const run=enabled=>{const tools=[];let guard;
 const ctx={tools:{register:x=>tools.push(x),guard:x=>guard=x,schemas:()=>tools}};
 apply(ctx,{endpoint:'http://127.0.0.1:8765',narrativeEnabled:enabled,
 inventoryPath:join(process.argv[2],enabled?'extended.json':'basic.json'),tracePath:join(process.argv[2],'trace.jsonl')});
 return {names:tools.map(t=>t.name).sort(),denied:guard({name:'confirm'}),readAllowed:guard({name:enabled?'get_narrative':'get_passage'})===undefined};};
console.log(JSON.stringify({basic:run(false),extended:run(true)}));'''
        result=subprocess.run(['node','--input-type=module','-',self.tmp.name],input=script,
            text=True,capture_output=True,cwd=ROOT,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        data=json.loads(result.stdout)
        self.assertEqual(len(data['basic']['names']),3);self.assertEqual(len(data['extended']['names']),5)
        self.assertTrue(data['extended']['denied']);self.assertTrue(data['extended']['readAllowed'])


if __name__=='__main__':unittest.main()
