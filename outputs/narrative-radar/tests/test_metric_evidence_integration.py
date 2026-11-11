"""New write/preview gates and immutable legacy reads, entirely disposable."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import unittest

from backend.product import metric_evidence as evidence
from backend.product.ai_labor_daily_review import _seal, _exclusive_json
from backend.product.ai_labor_baseline import WATCH_ID
from backend.collection.ai_labor_probe import serialized
from tests import test_ai_labor_daily_review as daily_fixtures
from tests import test_ai_labor_direction as direction_fixtures
from tests.metric_evidence_fixture import install


class DailyEvidenceIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.f=daily_fixtures.DailyReviewTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.root=self.f.root;self.adapter=self.f.adapter

    def block(self):
        (self.root/'config/metric_evidence_v1.json').unlink()

    def test_missing_M1_retains_new_labels_counts_and_quotes_but_no_value_or_release(self):
        run=self.f.capture();self.block();view=self.f.finish(run)
        self.assertEqual(view['revision'],3)
        self.assertEqual((view['calculation']['N'],view['calculation']['T']),(2,1))
        self.assertIsNone(view['metric']['value']);self.assertFalse(view['can_release'])
        doc=self.adapter.document(WATCH_ID,run['run_id'],run['documents'][0]['id'])
        self.assertTrue(doc['review']['quotes'])
        with self.assertRaises(ValueError):self.adapter.release(WATCH_ID,run['run_id'],3)
        self.assertFalse((self.adapter._directory(run['run_id'])/'release.json').exists())

    def test_new_release_has_independent_measurement_fingerprint_and_snapshot(self):
        run=self.f.capture();self.f.finish(run)
        value=self.adapter.release(WATCH_ID,run['run_id'],3)
        point=value['point'];snapshot=point['metric_evidence']
        self.assertTrue(point['measurement_version'].endswith(evidence.MEASUREMENT_VERSION))
        self.assertEqual(snapshot['registry_sha256'],evidence.EXPECTED_REGISTRY_SHA256)
        self.assertNotEqual(point['measurement_definition_sha256'],value['gates'][0].get('sha256'))
        path=self.adapter._directory(run['run_id'])/'release.json';before=path.read_bytes()
        self.block();read=self.adapter.view(WATCH_ID,run['run_id'])
        self.assertEqual(read['point'],point);self.assertEqual(read['metric_evidence']['status'],'blocked')
        self.assertEqual(path.read_bytes(),before)

    def test_legacy_release_keeps_original_seal_and_readonly_identity_after_M1_loss(self):
        run=self.f.capture();self.f.finish(run)
        scope,result,result_hash,definition,reviews,revision,chain,_=self.adapter._state(WATCH_ID,run['run_id'])
        point=self.adapter._publication_point(result,reviews,revision,definition,self.f.at,'a'*64,legacy=True)
        record=_seal({'schema_version':'ai-labor-daily-publication-v1','run_id':run['run_id'],'revision':revision,
                      'capture_result_sha256':result_hash,'review_chain_sha256':chain,
                      'measurement_definition_sha256':sha256(serialized(definition)).hexdigest(),
                      'released_at':self.f.at,'point':point})
        path=self.adapter._directory(run['run_id'])/'release.json';_exclusive_json(path,record);before=path.read_bytes()
        self.block();view=self.adapter.view(WATCH_ID,run['run_id'])
        self.assertEqual(view['point'],point);self.assertEqual(view['calculation']['value'],.5)
        self.assertEqual(view['legacy_release']['status'],'legacy_readonly')
        self.assertFalse(view['can_release']);self.assertEqual(path.read_bytes(),before)


class DirectionEvidenceIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.f=direction_fixtures.DirectionTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.root=self.f.root;self.adapter=self.f.adapter
        self.mask={key:key not in {'mixed_share','conditional_share'} for key in evidence.METRIC_IDS}
        install(self,self.root,decisions=self.mask)

    def test_partial_admission_preserves_old_T_and_disabled_counts(self):
        run=self.f.capture(kinds=('target',)*5)
        view=self.f.save_targets(run,list(('support','reject','mixed','reported','unclear')),[True,False,False,False,False])
        self.assertTrue(view['can_publish'],view['reason'])
        self.assertEqual(view['counts']['target_T'],5)
        self.assertEqual(view['counts']['stance_counts']['mixed'],1)
        self.assertEqual(view['counts']['conditional_counts']['present'],1)
        self.assertEqual(view['counts']['support_share'],.2)
        self.assertIsNone(view['counts']['mixed_share']);self.assertIsNone(view['counts']['conditional_share'])
        self.adapter.release(WATCH_ID,run['run_id'],5)
        point=self.adapter._run(WATCH_ID,run['run_id'])[0]['point']
        self.assertIsNone(point['ratios']['mixed_share'])
        self.assertIn('metric_evidence',point)

    def test_missing_method_does_not_destroy_direction_review(self):
        run=self.f.capture(kinds=('target',))
        (self.root/'config/metric_evidence_v1.json').unlink()
        view=self.f.save_targets(run,['reported'],[False])
        self.assertEqual(view['review_revision'],1)
        self.assertFalse(view['can_publish'])
        self.assertTrue(all(view['counts'][key] is None for key in self.f.adapter._contract()['ratios']))
        with self.assertRaises(ValueError):self.adapter.release(WATCH_ID,run['run_id'],1)

    def test_disabled_condition_metric_does_not_relax_common_M2(self):
        run=self.f.capture(kinds=('target',))
        view=self.f.save_targets(run,['support'],[None])
        self.assertFalse(view['can_publish']);self.assertFalse(view['conditional_complete'])
        self.assertTrue(all(view['counts'][key] is None for key in self.f.adapter._contract()['ratios']))

    def test_new_snapshot_read_after_source_loss_does_not_regrant_current_M1(self):
        run=self.f.capture(kinds=('target',));self.f.save_targets(run,['reported'],[False])
        self.adapter.release(WATCH_ID,run['run_id'],1)
        point=deepcopy(self.adapter._run(WATCH_ID,run['run_id'])[0]['point'])
        (self.root/'config/metric_evidence_v1.json').unlink()
        view=self.adapter._run(WATCH_ID,run['run_id'])[0]
        self.assertEqual(view['point'],point)
        self.assertEqual(view['metric_evidence']['status'],'blocked')
        self.assertIsNone(view['legacy_release'])


if __name__=='__main__':unittest.main()
