"""Independent source, composition and immutable publication checks.

All mutations use temporary fixture directories. One explicit integration test
reads the previously saved real diagnostic/supplement only, without acquisition.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.collection.ai_labor_probe import serialized
from backend.product import ai_labor_direction as module
from backend.product.ai_labor_baseline import AILaborBaseline, WATCH_ID
from backend.product.ai_labor_daily_review import _seal
from tests import test_ai_labor_daily_review as fixtures

ROOT = Path(__file__).resolve().parents[1]


class DirectionTests(unittest.TestCase):
    def setUp(self):
        # Reuse the actual offline collector and its independently verified old
        # classification layer rather than fabricate publication gates.
        self.fixture = fixtures.DailyReviewTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.base = self.fixture.baseline
        config = self.root / 'config/ai_labor_direction_v01.json'
        config.write_bytes((ROOT / 'config/ai_labor_direction_v01.json').read_bytes())
        self.runs = []
        self.base_view = patch.object(self.base, 'view', side_effect=lambda identifier: {
            'daily': {'runs': [{'run_id':r['run_id'], 'status':r['status']} for r in self.runs],
                      'window':'21:00–21:30', 'today':None}})
        self.base_view.start()
        self.addCleanup(self.base_view.stop)
        self.adapter = module.AILaborDirection(self.root, self.base, clock=lambda: self.fixture.at)

    def capture(self, date='2026-10-15', kinds=('target','adjacent','NONE'), **kw):
        run = self.fixture.capture(date, kinds=kinds, **kw)
        self.runs.append(run)
        memberships = [{'target':'target_discussion','adjacent':'adjacent_only','NONE':'NONE'}[k] for k in kinds]
        self.fixture.finish(run, memberships)
        return run

    def review(self, doc, stance='reported', conditional=False):
        text = doc['body_text']
        return {'body_hash':doc['body_hash'],'author_stance':stance,'conditional':conditional,
                'condition_text':'仅限资料整理任务' if conditional else None,
                'reason':'逐字读取保存正文，区分报道引述与作者对具体替代命题的态度。',
                'full_text_read':True,'speaker':'报道作者及被引述主体已区分',
                'stance_target':{'subclaim':'task_substitution','proposition':'AI替代部分资料整理任务'},
                'quotes':[{'text':text,'start':0,'end':len(text),'body_hash':doc['body_hash']}]}

    def save_targets(self, run, stances=None, conditions=None):
        view = self.adapter._run(WATCH_ID,run['run_id'])[0]
        targets = [d for d in view['documents'] if d['membership']=='target_discussion']
        docs = {d['id']:d for d in run['documents']}
        for i, row in enumerate(targets):
            review = self.review(docs[row['id']], (stances or ['reported']*len(targets))[i],
                                 (conditions or [False]*len(targets))[i])
            self.adapter.save(WATCH_ID,run['run_id'],row['id'],i,review)
        return self.adapter._run(WATCH_ID,run['run_id'])[0]

    def test_real_saved_repaired_run_read_and_identity_without_new_acquisition(self):
        base = AILaborBaseline(ROOT,fixtures.Tracking(),clock=lambda:'2026-10-18T10:00:00+08:00')
        adapter = module.AILaborDirection(ROOT,base,clock=lambda:'2026-10-18T10:00:00+08:00')
        protected = {}
        for folder in (ROOT/'.private-social/ai-labor-daily/runs/ai-labor-diagnostic-20261015-01',
                       ROOT/'.private-social/ai-labor-daily/product-reviews/ai-labor-diagnostic-20261015-01',
                       ROOT/'.private-social/ai-labor-supplement/runs/ai-labor-supplement-20261015-01'):
            for path in folder.rglob('*'):
                if path.is_file():protected[path]=sha256(path.read_bytes()).hexdigest()
        with patch.object(module.daily,'collect',side_effect=AssertionError('no acquisition')):
            capture = adapter._capture(WATCH_ID,'ai-labor-diagnostic-20261015-01')
        doc = next(d for d in capture['documents'] if d['id']=='em:202610153896747553')
        self.assertEqual(doc['body_chars'],405)
        self.assertEqual(doc['published_at'],'2026-10-15T13:10:00+08:00')
        self.assertEqual(doc['available_at'],'2026-10-15T15:18:35.452797+08:00')
        self.assertEqual(doc['final_url'],'https://finance.eastmoney.com/a/202610153896747553.html')
        self.assertTrue(doc['_supplement'])
        counts,_,source_complete,_,_,missing,_=adapter._compose(capture,{})
        self.assertTrue(source_complete,missing)
        self.assertEqual(len(capture['documents']),67)
        self.assertEqual(capture['old']['reviews'][doc['id']]['membership'],'unknown')
        self.assertEqual(protected,{p:sha256(p.read_bytes()).hexdigest() for p in protected})

    def test_counts_keep_reported_and_unclear_separate_from_support(self):
        run = self.capture(kinds=('target',)*5)
        view = self.save_targets(run,list(module.STANCES),[True,False,False,False,False])
        self.assertTrue(view['can_publish'],view['reason'])
        self.assertEqual(view['counts']['target_T'],5)
        self.assertEqual({k:view['counts'][k+'_share'] for k in module.STANCES},{k:.2 for k in module.STANCES})
        self.assertEqual(view['counts']['conditional_share'],.2)
        self.assertIsNone(view['counts']['net_balance_all'])
        self.assertIsNone(view['counts']['net_balance_clear'])

    def test_unknown_condition_does_not_become_false_or_zero(self):
        run = self.capture(kinds=('target',))
        view = self.save_targets(run,['support'],[None])
        self.assertIsNone(view['counts']['support_share'])  # common M2 gate, even when this numerator is known
        self.assertIsNone(view['counts']['conditional_share'])
        self.assertEqual(view['counts']['conditional_counts'],{'present':0,'absent':0,'unknown':1})
        self.assertFalse(view['can_publish'])
        self.assertFalse(view['conditional_complete'])

    def test_unreviewed_target_and_unknown_membership_suppress_ratios(self):
        run = self.capture(kinds=('target',))
        view = self.adapter._run(WATCH_ID,run['run_id'])[0]
        self.assertFalse(view['stance_complete'])
        self.assertTrue(all(view['counts'][k] is None for k in module.RATIO_KEYS))
        doc=run['documents'][0]
        self.fixture.adapter.save(WATCH_ID,run['run_id'],doc['id'],self.fixture.review(run,doc,'unknown'),1)
        view = self.adapter._run(WATCH_ID,run['run_id'])[0]
        self.assertIsNone(view['counts']['domain_N'])
        self.assertIsNone(view['counts']['target_T'])
        self.assertTrue(all(view['counts'][k] is None for k in module.RATIO_KEYS))

    def test_T_zero_positive_N_is_NA_composition_and_not_fake_zero_share(self):
        run = self.capture(kinds=('adjacent',))
        view = self.adapter._run(WATCH_ID,run['run_id'])[0]
        self.assertEqual((view['counts']['target_T'],view['counts']['domain_N']),(0,1))
        self.assertTrue(all(view['counts'][k] is None for k in module.RATIO_KEYS))
        self.assertTrue(view['can_publish'],view['reason'])

    def test_unicode_quotes_invalid_ids_payload_and_provenance_reject(self):
        run=self.capture(kinds=('target',));doc=run['documents'][0]
        for mutation in [lambda r:r['quotes'][0].update(start=True),
                         lambda r:r['quotes'][0].update(end=len(doc['body_text'])+1),
                         lambda r:r['quotes'][0].update(text='AI替代部分工作'),
                         lambda r:r.update(body_hash='0'*64),
                         lambda r:r.update(reviewer_kind='codex_saved_text_review'),
                         lambda r:r.update(conditional=1),
                         lambda r:r.update(conditional=True,condition_text='')]:
            review=self.review(doc);mutation(review)
            with self.assertRaises(ValueError):self.adapter.save(WATCH_ID,run['run_id'],doc['id'],0,review)
        with self.assertRaises(ValueError):self.adapter.save(WATCH_ID,run['run_id'],'em:missing',0,self.review(doc))
        with self.assertRaises(ValueError):
            self.adapter.save_codex_review(WATCH_ID,run['run_id'],doc['id'],0,self.review(doc),'bad')
        text='😀条件是资料整理任务。';start=doc['body_text'].index(text)
        review=self.review(doc);review['quotes']=[{'text':text,'start':start,'end':start+len(text),'body_hash':doc['body_hash']}]
        value=self.adapter.save_codex_review(WATCH_ID,run['run_id'],doc['id'],0,review,'a'*64)
        self.assertEqual(value['existing_review']['quotes'][0]['text'],text)
        self.assertEqual(value['existing_review']['reviewer_kind'],'codex_saved_text_review')

    def test_revision_conflict_release_appendonly_and_frozen_review(self):
        run=self.capture(kinds=('target',));doc=run['documents'][0]
        self.save_targets(run)
        with self.assertRaises(ValueError):self.adapter.save(WATCH_ID,run['run_id'],doc['id'],0,self.review(doc))
        capture=self.adapter._capture(WATCH_ID,run['run_id']);directory=self.adapter._directory(capture)
        before=(directory/'000001.json').read_bytes()
        self.adapter.release(WATCH_ID,run['run_id'],1)
        original=(directory/'release.json').read_bytes()
        self.adapter.release(WATCH_ID,run['run_id'],1)
        self.assertEqual((directory/'release.json').read_bytes(),original)
        with self.assertRaises(ValueError):self.adapter.save(WATCH_ID,run['run_id'],doc['id'],1,self.review(doc))
        self.assertEqual((directory/'000001.json').read_bytes(),before)

    def test_diagnostic_and_permanent_prefix_failure_never_publish(self):
        for date,kw in [('2026-10-15',{'off_target':True}),('2026-10-16',{'prefix_fail':True})]:
            run=self.capture(date,kinds=('target',),**kw)
            view=self.save_targets(run)
            self.assertFalse(view['can_publish'])
            with self.assertRaises(ValueError):self.adapter.release(WATCH_ID,run['run_id'],1)

    def test_frozen_contract_future_release_and_review_clock_reject(self):
        run=self.capture(kinds=('target',));self.save_targets(run)
        capture=self.adapter._capture(WATCH_ID,run['run_id'])
        view,_,labels,revision,_=self.adapter._run(WATCH_ID,run['run_id'],capture)
        with self.assertRaises(ValueError):self.adapter._point(capture,view,labels,revision,'2099-01-01T00:00:00+08:00')
        with self.assertRaises(ValueError):self.adapter._point(capture,view,labels,revision,'2026-10-15T10:00:00+08:00')
        self.fixture.at='2026-10-15T14:00:00+08:00'
        with self.assertRaises(ValueError):self.adapter._run(WATCH_ID,run['run_id'])

    def test_rehashed_release_tamper_rejected_without_rewrite(self):
        run=self.capture(kinds=('target',));self.save_targets(run)
        self.adapter.release(WATCH_ID,run['run_id'],1)
        directory=self.adapter._directory(self.adapter._capture(WATCH_ID,run['run_id']))
        path=directory/'release.json';record=json.loads(path.read_text())
        record['point']['ratios']['support_share']=.99
        path.write_bytes(serialized(_seal({k:v for k,v in record.items() if k!='record_sha256'})))
        tampered=path.read_bytes()
        with self.assertRaises(ValueError):self.adapter._run(WATCH_ID,run['run_id'])
        self.assertEqual(path.read_bytes(),tampered)

    def test_source_review_fingerprint_change_new_segment_no_old_release_leak(self):
        run=self.capture(kinds=('target',));self.save_targets(run)
        self.adapter.release(WATCH_ID,run['run_id'],1)
        before=self.adapter._capture(WATCH_ID,run['run_id']);old_dir=self.adapter._directory(before)
        old_release=(old_dir/'release.json').read_bytes()
        doc=run['documents'][0]
        self.fixture.adapter.save(WATCH_ID,run['run_id'],doc['id'],self.fixture.review(run,doc),1)
        after=self.adapter._capture(WATCH_ID,run['run_id'])
        self.assertNotEqual(before['basis_sha256'],after['basis_sha256'])
        self.assertNotEqual(old_dir,self.adapter._directory(after))
        view=self.adapter._run(WATCH_ID,run['run_id'])[0]
        self.assertEqual(view['review_revision'],0)
        self.assertFalse(view['released'])
        self.assertFalse(view['can_publish'])
        self.assertEqual(self.adapter.view(WATCH_ID)['series']['point_count'],0)
        self.assertEqual((old_dir/'release.json').read_bytes(),old_release)

    def test_readonly_view_no_db_or_record_creation(self):
        self.capture(kinds=('target',))
        before={str(p.relative_to(self.root)):sha256(p.read_bytes()).hexdigest() for p in self.root.rglob('*') if p.is_file()}
        with patch.object(module.daily,'collect',side_effect=AssertionError('no network')):
            self.adapter.view(WATCH_ID)
        after={str(p.relative_to(self.root)):sha256(p.read_bytes()).hexdigest() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(before,after)
        self.assertFalse(self.adapter.path.exists())

    def test_source_metadata_failures_cannot_become_publishable(self):
        run=self.capture(kinds=('target',));self.save_targets(run)
        original=self.adapter._capture(WATCH_ID,run['run_id'])
        mutations=[lambda d:d.update(published_at=None,publication_precision='unknown'),
                   lambda d:d.update(captured_at='2026-10-14T10:00:00+08:00'),
                   lambda d:d.update(available_at='2099-01-01T10:00:00+08:00'),
                   lambda d:d.update(identity_status='conflicted_supplier_listing_id'),
                   lambda d:d.update(redirected_article_code_changed=True),
                   lambda d:d.update(source_listing_minute_independently_verified=False),
                   lambda d:d.update(final_url='https://finance.eastmoney.com/a/202610150000000000.html'),
                   lambda d:d.update(publication_time_conflict=True)]
        for mutation in mutations:
            capture=deepcopy(original);mutation(capture['documents'][0])
            labels=self.adapter._layer(original)[0]
            self.assertFalse(self.adapter._compose(capture,labels)[2])
            try:view=self.adapter._run(WATCH_ID,run['run_id'],capture)[0]
            except ValueError:continue # A future availability also invalidates review chronology.
            self.assertFalse(view['can_publish'])

    def test_raw_bytes_tamper_and_capture_review_body_binding_reject(self):
        run=self.capture(kinds=('target',))
        directory=Path(run['private_run_dir'])
        first=next(r for r in run['requests'] if r['operation'].startswith('body:'))
        raw=directory/first['private_response_file'];original=raw.read_bytes()
        raw.write_bytes(original+b'changed')
        with self.assertRaises(ValueError):self.adapter._capture(WATCH_ID,run['run_id'])
        raw.write_bytes(original)
        review_dir=self.fixture.adapter._directory(run['run_id'])
        path=review_dir/'000001.json';record=json.loads(path.read_text())
        # Preserve its public seal to show validation is source-bound, not just
        # a JSON checksum comparison.
        record['review']['body_hash']='0'*64
        path.write_bytes(serialized(_seal({k:v for k,v in record.items() if k!='record_sha256'})))
        with self.assertRaises(ValueError):self.adapter._capture(WATCH_ID,run['run_id'])

    def test_direction_stored_invalid_provenance_rejects_even_resealed(self):
        run=self.capture(kinds=('target',));doc=run['documents'][0]
        self.adapter.save_codex_review(WATCH_ID,run['run_id'],doc['id'],0,self.review(doc),'a'*64)
        directory=self.adapter._directory(self.adapter._capture(WATCH_ID,run['run_id']))
        path=directory/'000001.json';record=json.loads(path.read_text())
        record['review']['review_basis_sha256']='bad'
        path.write_bytes(serialized(_seal({k:v for k,v in record.items() if k!='record_sha256'})))
        with self.assertRaises(ValueError):self.adapter._run(WATCH_ID,run['run_id'])

    def test_shared_axis_consecutive_dates_gap_and_definition_breaks(self):
        for date in ['2026-10-15','2026-10-16','2026-10-18']:
            self.fixture.at=date+'T22:05:00+08:00'
            run=self.capture(date,kinds=('target',))
            self.save_targets(run)
            self.adapter.release(WATCH_ID,run['run_id'],1)
        self.fixture.at='2026-10-19T10:00:00+08:00'
        view=self.adapter.view(WATCH_ID)
        self.assertEqual(view['series']['point_count'],3)
        self.assertEqual([p['break_before'] for p in view['series']['points']],[True,False,True])
        self.assertTrue(all(p['at']==p['feature_available_at'] for p in view['series']['points']))
        self.assertEqual(view['series']['points'][1]['observed_at'],'2026-10-16T21:05:00+08:00')

    def test_diagnostic_has_explicit_permanent_guard_even_if_old_gate_set_expands(self):
        run=self.capture(kinds=('target',),off_target=True)
        self.save_targets(run)
        capture=self.adapter._capture(WATCH_ID,run['run_id'])
        capture['old']['gates']=[dict(g,passed=True) for g in capture['old']['gates']]
        view=self.adapter._run(WATCH_ID,run['run_id'],capture)[0]
        self.assertFalse(view['can_publish'])
        self.assertFalse(view['released'])

    def test_original_availability_failure_retained_despite_complete_body_and_stance(self):
        run=self.capture(kinds=('target',));self.save_targets(run)
        capture=self.adapter._capture(WATCH_ID,run['run_id'])
        self.assertTrue(self.adapter._run(WATCH_ID,run['run_id'],capture)[0]['can_publish'])
        gate=next(g for g in capture['old']['gates'] if g['key']=='availability')
        gate.update(passed=False,label='原始列表或请求可用时钟不成立')
        view=self.adapter._run(WATCH_ID,run['run_id'],capture)[0]
        self.assertTrue(view['source_complete'])
        self.assertTrue(view['stance_complete'])
        self.assertTrue(view['conditional_complete'])
        self.assertFalse(view['can_publish'])
        self.assertIn('原始列表或请求可用时钟不成立',view['reason'])

    def test_wrong_row_canonical_mapping_and_resealed_capture_cannot_publish(self):
        run=self.capture(kinds=('target','target'));self.save_targets(run)
        capture=self.adapter._capture(WATCH_ID,run['run_id'])
        self.assertTrue(self.adapter._run(WATCH_ID,run['run_id'],capture)[0]['can_publish'])
        rows=capture['result']['search_rows']
        rows[0]['canonical_id']=capture['documents'][1]['id']
        # Every original row is still assigned once, all source bodies and new
        # reviews are complete. Only ownership of this row has been falsified.
        view=self.adapter._run(WATCH_ID,run['run_id'],capture)[0]
        self.assertTrue(view['source_complete'])
        self.assertTrue(view['stance_complete'])
        self.assertFalse(view['can_publish'])
        self.assertIn('返回候选与供应商ID对应未齐',view['reason'])
        directory=Path(run['private_run_dir'])
        changed=deepcopy(run);changed['search_rows'][0]['canonical_id']=capture['documents'][1]['id']
        (directory/'result.json').write_bytes(serialized(changed))
        receipt=json.loads((directory/'receipt.json').read_text())
        receipt['result_sha256']=sha256(serialized(changed)).hexdigest()
        (directory/'receipt.json').write_bytes(serialized(receipt))
        # Re-sealing the capture cannot make the old source-bound review chain
        # approve a different mapping either.
        with self.assertRaises(ValueError):self.adapter._capture(WATCH_ID,run['run_id'])

    def test_public_repaired_document_preserves_minute_precision_and_unknown_edit_time(self):
        base=AILaborBaseline(ROOT,fixtures.Tracking(),clock=lambda:'2026-10-18T10:00:00+08:00')
        adapter=module.AILaborDirection(ROOT,base,clock=lambda:'2026-10-18T10:00:00+08:00')
        run_id='ai-labor-diagnostic-20261015-01';doc_id='em:202610153896747553'
        with patch.object(base,'view',return_value={'daily':{'runs':[{'run_id':run_id,'status':'completed'}],
                         'window':'21:00–21:30','today':None}}), \
             patch.object(module.daily,'collect',side_effect=AssertionError('no acquisition')):
            view=adapter.view(WATCH_ID)
            doc=adapter.document(WATCH_ID,run_id,doc_id)['document']
        self.assertFalse(view['series']['points'])
        self.assertEqual(len(view['supplements']),1)
        public=next(d for d in view['supplements'][0]['documents'] if d['id']==doc_id)
        for value in [public,doc]:
            self.assertEqual(value['publication_precision'],'minute')
            self.assertEqual(value['published_at'],'2026-10-15T13:10:00+08:00')
            self.assertEqual(value['available_at'],'2026-10-15T15:18:35.452797+08:00')
            self.assertIn('edited_at',value)
            self.assertIsNone(value['edited_at'])
            self.assertEqual(value['source_url'],'https://finance.eastmoney.com/a/202610153896747553.html')
        self.assertFalse(doc['body_complete'])


if __name__=='__main__':unittest.main()
