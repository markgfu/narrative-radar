from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from backend.product.narrative_comparison import NarrativeComparison,summarize,scope_value,window_value
from backend.product.narrative_tracking import NarrativeTracking
from tests.test_narrative_tracking import Product,Onboarding,Monitor,Research,Registry,doc,WHEN

SCOPE={'target':'半导体行业','variable':'盈利','condition':'需求增长','horizon':'未来一年'}
WINDOW={'start':'2026-10-01T00:00:00+08:00','end':'2026-10-14T00:00:00+08:00'}

class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.product=Product([doc(),doc('AI会替代工作，但盈利影响尚有争议。',identity='news:456',platform='news')])
        self.tracking=NarrativeTracking(self.tmp.name,self.product,Onboarding(),Monitor(),Research(),Registry(),clock=lambda:WHEN)
        self.watch=self.tracking.create('AI工作','AI替代工作',[['AI'],['工作']],'AI','工作',[],'研究观察')['watch']
        self.tracking.scan(self.watch['id'],1)
        self.service=NarrativeComparison(self.tracking)
    def tearDown(self):self.tmp.cleanup()
    def view(self):return self.service.view(self.watch['id'],SCOPE,WINDOW)
    def save(self,evidence=None,label='support',perspective='author',**overrides):
        view=self.view();e=evidence or view['evidence'][0]
        body=self.tracking.document(self.watch['id'],e['id'],view['scan_id'])['document']['body']
        args=dict(id=self.watch['id'],evidence_id=e['id'],expected_token=view['token'],scope=SCOPE,window=WINDOW,label=label,perspective=perspective,quote={'start':0,'end':len(body),'text':body},reason='工程测试中的显式标注，非真实研究结论')
        args.update(overrides)
        return self.service.review(**args)
    def test_existing_relationship_never_becomes_stance(self):
        v=self.tracking.view(self.watch['id']);e=v['evidence'][0]
        self.tracking.review(self.watch['id'],v['scan']['id'],e['id'],'same_claim','同一解释的关系复核')
        result=self.view()
        self.assertEqual(sum(p['reviewed_bodies'] for p in result['platforms']),0)
        self.assertIsNone(result['divergence'])
        self.assertFalse(result['research_metric_eligible'])
    def test_five_platforms_and_missing_are_not_zero_sentiment(self):
        rows={p['platform']:p for p in self.view()['platforms']}
        self.assertEqual(len(rows),5)
        self.assertEqual(rows['wechat']['coverage_status'],'no_linked_saved_text')
        self.assertIsNone(rows['wechat']['support_share'])
        self.assertEqual(rows['wechat']['live_collection_status'],'not_checked')
    def test_exact_quote_wrong_offsets_and_stale_tokens_rejected(self):
        old=self.view()
        with self.assertRaises(ValueError):self.save(quote={'start':0,'end':2,'text':'伪造'})
        self.save()
        with self.assertRaises(ValueError):self.save(expected_token=old['token'])
    def test_attributed_stance_does_not_count_as_author_support(self):
        value=self.save(perspective='attributed_speaker')
        self.assertEqual(sum(p['counts']['support'] for p in value['platforms']),0)
        units=[u for p in value['platforms'] for u in p['units']]
        self.assertEqual(sum(len(u['reviews']) for u in units),1)
    def test_approved_sample_shares_need_two_platforms_for_divergence(self):
        v=self.view();self.save(v['evidence'][0]);one=self.view()
        self.assertIsNone(one['divergence'])
        self.save(v['evidence'][1],label='oppose');two=self.view()
        self.assertEqual(two['divergence'],1)
        self.assertIsNone(two['formal_metrics']['S'])
    def test_unknown_dates_and_late_capture_are_separate(self):
        entries=deepcopy(self.tracking.view(self.watch['id'])['evidence'])
        entries[0]['published_at']=None;entries[1]['available_at']='2026-10-20T00:00:00+08:00'
        result=summarize(entries,{},SCOPE,window_value(WINDOW))
        self.assertEqual(sum(p['unknown_time_records'] for p in result['platforms']),1)
        self.assertEqual(sum(p['not_available_in_window'] for p in result['platforms']),1)
        self.assertEqual(sum(p['unique_bodies'] for p in result['platforms']),0)
    def test_versions_compare_actual_instants_across_timezones(self):
        e=deepcopy(self.tracking.view(self.watch['id'])['evidence'][0])
        older={**e,'id':'older','available_at':'2026-10-12T10:00:00+08:00'}
        newer={**e,'id':'newer','available_at':'2026-10-12T03:00:00+00:00','body_hash':'newer-body'}
        rows=summarize([older,newer],{},SCOPE,window_value(WINDOW))['platforms']
        row=next(p for p in rows if p['saved_records'])
        self.assertEqual(row['units'][0]['evidence_ids'],['newer'])
    def test_snapshot_changes_separate_reviews_from_sample_growth(self):
        before=self.view();left=self.service.freeze(self.watch['id'],before['token'],SCOPE,WINDOW)['snapshot']
        self.save();after=self.view();right=self.service.freeze(self.watch['id'],after['token'],SCOPE,WINDOW)['snapshot']
        delta=self.service.compare(self.watch['id'],left['id'],right['id'])
        self.assertEqual(delta['change_breakdown']['added_body_units'],0)
        self.assertEqual(delta['change_breakdown']['stance_updated_units'],1)
        self.assertEqual(delta['change_breakdown']['stance_label_changed_units'],1)
        self.assertEqual(delta['change_breakdown']['affect_updated_units'],0)
        self.assertFalse(delta['comparable'])
    def test_changed_scope_does_not_claim_stance_revision(self):
        before=self.view();left=self.service.freeze(self.watch['id'],before['token'],SCOPE,WINDOW)['snapshot']
        scope={**SCOPE,'horizon':'三年'};after=self.service.view(self.watch['id'],scope,WINDOW)
        right=self.service.freeze(self.watch['id'],after['token'],scope,WINDOW)['snapshot']
        delta=self.service.compare(self.watch['id'],left['id'],right['id'])
        self.assertIsNone(delta['change_breakdown']['stance_updated_units'])
        self.assertIn('比较对象、变量、条件或期限发生变化',delta['reasons'])
    def test_same_body_dedup_and_conflict(self):
        e=deepcopy(self.tracking.view(self.watch['id'])['evidence'][0]);other={**e,'id':'other','document_ref':'other','source_document_key':'other'}
        reviews={e['id']:{'label':'support','perspective':'author'},'other':{'label':'oppose','perspective':'author'}}
        row=next(p for p in summarize([e,other],reviews,SCOPE,window_value(WINDOW))['platforms'] if p['saved_records'])
        self.assertEqual(row['unique_bodies'],1);self.assertEqual(row['duplicate_records'],1)
        self.assertEqual(row['counts']['undetermined'],1);self.assertIsNone(row['support_share'])
    def test_personal_note_excluded_and_incomplete_suppresses_share(self):
        e=deepcopy(self.tracking.view(self.watch['id'])['evidence'][0]);e['body_complete']=False
        note={**e,'id':'note','platform':'personal_note'}
        result=summarize([e,note],{e['id']:{'label':'support','perspective':'author'}},SCOPE,window_value(WINDOW))
        self.assertEqual(result['excluded_personal_records'],1)
        self.assertIsNone(next(p for p in result['platforms'] if p['saved_records'])['support_share'])
    def test_definition_change_invalidates_current_review_preserves_history(self):
        self.save();v=self.view();frozen=self.service.freeze(self.watch['id'],v['token'],SCOPE,WINDOW)['snapshot']
        self.tracking.update(self.watch['id'],{'proposition':'另一条件命题'},1)
        current=self.view();self.assertTrue(current['definition_stale'])
        self.assertEqual(sum(p['reviewed_bodies'] for p in current['platforms']),0)
        self.assertEqual(self.service.snapshot(self.watch['id'],frozen['id'])['snapshot'],frozen)
        with self.assertRaises(ValueError):self.service.freeze(self.watch['id'],current['token'],SCOPE,WINDOW)
    def test_snapshots_immutable_idempotent_and_original_readback(self):
        self.save();v=self.view();first=self.service.freeze(self.watch['id'],v['token'],SCOPE,WINDOW)
        second=self.service.freeze(self.watch['id'],v['token'],SCOPE,WINDOW)
        self.assertTrue(second['reused']);self.assertEqual(first['snapshot'],second['snapshot'])
        e=v['evidence'][0];read=self.service.document(self.watch['id'],first['snapshot']['id'],e['id'])
        self.assertEqual(read['document']['body_hash'],e['body_hash'])
        with self.service.db() as db:
            with self.assertRaises(Exception):db.execute('DELETE FROM comparison_snapshots')
    def test_registered_comparison_token_ignores_read_clock_but_binds_catalogue_revision(self):
        catalogue = self.product.catalog
        original = doc()
        watch_id = 'narrative-existing'
        catalogue.records = [{
            'narrative_id': watch_id, 'version': 1, 'first_registered_at': WHEN,
            'definition': {'title': 'AI就业解释', 'cause': 'AI', 'effect': '就业'},
            'evidence': [{'version': 1, 'relation': 'same_claim', 'candidate_id': 'candidate-existing',
                          'candidate': {'doc_id': original['doc_id'], 'edge': {'evidence': [
                              {'quote': original['body'], 'start': 0, 'end': len(original['body'])}]}}}],
        }]
        read_time = WHEN
        tracking_record = catalogue.tracking_record
        catalogue.tracking_record = lambda identifier, revision: {
            **tracking_record(identifier, revision), 'catalog_as_of': read_time}
        first = self.service.view(watch_id, SCOPE, WINDOW)
        read_time = '2026-10-14T17:01:00+08:00'
        second = self.service.view(watch_id, SCOPE, WINDOW)
        self.assertEqual(first['scan_id'], second['scan_id'])
        self.assertEqual(first['token'], second['token'])
        snapshot = self.service.freeze(watch_id, first['token'], SCOPE, WINDOW)['snapshot']
        reviewed = self.service.review(watch_id, first['evidence'][0]['id'], first['token'], SCOPE, WINDOW,
                                       'undetermined', 'author', {'start': 0, 'end': len(original['body']), 'text': original['body']},
                                       '测试当前口径的作者复核')
        catalogue.revision += 1
        with self.assertRaisesRegex(ValueError, '材料或定义已变化'):
            self.service.freeze(watch_id, reviewed['token'], SCOPE, WINDOW)
        still_reviewed = self.service.view(watch_id, SCOPE, WINDOW)
        self.assertEqual(still_reviewed['definition_hash'], reviewed['definition_hash'])
        self.assertEqual(sum(p['reviewed_bodies'] for p in still_reviewed['platforms']), 1)
        catalogue.records[0]['definition']['condition'] = '仅限部分岗位'
        catalogue.records[0]['version'] = 2
        catalogue.records[0]['evidence'][0]['version'] = 2
        changed = self.service.view(watch_id, SCOPE, WINDOW)
        self.assertNotEqual(changed['definition_hash'], reviewed['definition_hash'])
        self.assertEqual(sum(p['reviewed_bodies'] for p in changed['platforms']), 0)
        self.assertEqual(self.service.snapshot(watch_id, snapshot['id'])['snapshot'], snapshot)
    def test_snapshot_cross_watch_read_rejected(self):
        v=self.view();snap=self.service.freeze(self.watch['id'],v['token'],SCOPE,WINDOW)['snapshot']
        other=self.tracking.create('另一条','另一个命题',[['AI']],'原因','结果',[],'研究观察')['watch']
        with self.assertRaises(ValueError):self.service.snapshot(other['id'],snap['id'])
    def test_history_difference_preserves_coverage_and_window_limits(self):
        v=self.view();a=self.service.freeze(self.watch['id'],v['token'],SCOPE,WINDOW)['snapshot']
        self.save();v=self.view();b=self.service.freeze(self.watch['id'],v['token'],SCOPE,WINDOW)['snapshot']
        result=self.service.compare(self.watch['id'],a['id'],b['id'])
        self.assertFalse(result['comparable']);self.assertIn('观察窗口重叠',result['reasons'])
        self.assertEqual(result['sample_changes']['reviewed_bodies'],1)
        self.assertIsNone(result['support_share_changes'])
    def test_contract_requires_timezone_and_known_scope_for_share(self):
        with self.assertRaises(ValueError):window_value({'start':'2026-10-01','end':'2026-10-02'})
        with self.assertRaises(ValueError):scope_value({'target':'只有对象'})
        v=self.save();entries=self.tracking.view(self.watch['id'])['evidence'];e=entries[0]
        result=summarize(entries,{e['id']:{'label':'support','perspective':'author'}},{**SCOPE,'horizon':'未知'},window_value(WINDOW))
        self.assertTrue(all(p['support_share'] is None for p in result['platforms']))

if __name__=='__main__':unittest.main()
