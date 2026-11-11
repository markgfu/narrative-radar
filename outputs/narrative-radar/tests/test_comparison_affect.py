from copy import deepcopy
import sqlite3
import unittest
from tests.test_narrative_comparison import ComparisonTests,SCOPE,WINDOW

class AffectTests(unittest.TestCase):
    setUp=ComparisonTests.setUp
    tearDown=ComparisonTests.tearDown
    view=ComparisonTests.view
    def save(self,**changes):
        current=self.view();entry=current['evidence'][0]
        body=self.tracking.document(self.watch['id'],entry['id'],current['scan_id'])['document']['body']
        args={'id':self.watch['id'],'evidence_id':entry['id'],'expected_token':current['token'],'scope':SCOPE,'window':WINDOW,
              'status':'references_detected','references':[{'label':'worry','experiencer':'测试主体','perspective':'reported_attributed_affect','reference_status':'negated','quote':{'start':0,'end':len(body),'text':body}}],'reason':'工程契约测试，不表示真实语义判断'}
        args.update(changes)
        return self.service.review_affect(**args)
    def test_affect_does_not_change_stance_or_direction(self):
        before=self.view();after=self.save()
        self.assertNotEqual(before['token'],after['token'])
        self.assertEqual([p['counts'] for p in before['platforms']],[p['counts'] for p in after['platforms']])
        self.assertIsNone(after['divergence']);self.assertFalse(after['research_metric_eligible'])
        refs=[r for p in after['platforms'] for u in p['units'] for r in u['affect_reviews']]
        self.assertEqual(refs[0]['references'][0]['reference_status'],'negated')
    def test_exact_quote_and_invalid_schema_fail(self):
        with self.assertRaises(ValueError):self.save(status='optimistic')
        with self.assertRaises(ValueError):self.save(references=[])
        ref={'label':'optimism','experiencer':'测试','perspective':'writer_expression','reference_status':'present','quote':{'start':0,'end':2,'text':'假文'}}
        with self.assertRaises(ValueError):self.save(references=[ref])
        with self.assertRaises(ValueError):self.save(status='no_explicit_expression')
    def test_revision_guard_and_immutable_history(self):
        first=self.save();frozen=self.service.freeze(self.watch['id'],first['token'],SCOPE,WINDOW)['snapshot']
        self.save(status='undetermined',references=[])
        with self.assertRaises(ValueError):self.save(expected_token=first['token'])
        old=self.service.snapshot(self.watch['id'],frozen['id'])['snapshot']
        self.assertEqual(old,frozen)
        refs=[r for p in self.view()['platforms'] for u in p['units'] for r in u['affect_reviews']]
        self.assertEqual(refs[0]['status'],'undetermined')
        with self.service.db() as db:
            with self.assertRaises(sqlite3.IntegrityError):db.execute('DELETE FROM affect_reviews')
    def test_definition_revision_never_inherits_old_affect(self):
        self.save()
        self.tracking.update(self.watch['id'],{'title':'新的观察','proposition':'AI改变工作'},1)
        self.tracking.scan(self.watch['id'],2)
        result=self.view()
        self.assertFalse(any(u['affect_reviews'] for p in result['platforms'] for u in p['units']))
    def test_old_snapshot_without_affect_stays_readable(self):
        result=self.view();frozen=self.service.freeze(self.watch['id'],result['token'],SCOPE,WINDOW)['snapshot']
        # Backward-compatible reader does not require the new optional affect data.
        from backend.product.narrative_comparison import packed,hashed
        old=deepcopy(frozen);old['id']='comparison-old-v1';old['rule_version']='claim-source-comparison-v1'
        old.pop('affect_revision',None)
        for p in old['platforms']:
            for u in p['units']:u.pop('affect_reviews',None)
        with self.service.db() as db:db.execute('INSERT INTO comparison_snapshots VALUES(?,?,?,?,?)',(old['id'],self.watch['id'],old['recorded_at'],packed(old),hashed(old)))
        self.assertEqual(self.service.snapshot(self.watch['id'],old['id'])['snapshot'],old)
    def test_absence_requires_complete_body_but_abstention_is_allowed(self):
        for row in self.product.rows.values():row['body_complete']=False
        self.tracking.scan(self.watch['id'],1)
        with self.assertRaises(ValueError):self.save(status='no_explicit_expression',references=[])
        self.save(status='undetermined',references=[])
    def test_no_explicit_affect_is_not_a_neutral_stance(self):
        after=self.save(status='no_explicit_expression',references=[])
        refs=[r for p in after['platforms'] for u in p['units'] for r in u['affect_reviews']]
        self.assertEqual(refs[0]['status'],'no_explicit_expression')
        self.assertTrue(all(p['reviewed_bodies']==0 for p in after['platforms']))

del ComparisonTests
if __name__=='__main__':unittest.main()
