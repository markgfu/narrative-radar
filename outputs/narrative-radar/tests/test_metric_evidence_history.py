"""Retrospective evidence gates; frozen capture/review fixtures remain separate."""
from copy import deepcopy
import unittest

from backend.product import metric_evidence as evidence
from backend.product.ai_labor_daily_review import _exclusive_json, _seal
from backend.product.ai_labor_baseline import WATCH_ID
from tests import test_ai_labor_history_product as fixtures
from tests.metric_evidence_fixture import install


class HistoryEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.HistoryProductTests.setUpClass()

    @classmethod
    def tearDownClass(cls):fixtures.HistoryProductTests.tearDownClass()

    def setUp(self):
        self.f=fixtures.HistoryProductTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.root=self.f.root;self.adapter=self.f.adapter
        self.mask={key:key not in {'mixed_share','conditional_share'} for key in evidence.METRIC_IDS}
        install(self,self.root,decisions=self.mask)

    def block(self):
        (self.root/'config/metric_evidence_v1.json').unlink()

    def make_legacy(self):
        capture=self.f.capture();labels,revision,chain=self.adapter._layer(capture)
        groups=self.adapter._groups(capture,labels,revision,self.f.at,legacy=True)
        record=_seal({'schema_version':'ai-labor-history-release-v1','version':1,'run_id':fixtures.RUN,
            'basis_sha256':capture['basis_sha256'],'review_revision':revision,'review_chain_sha256':chain,
            'reconstructed_at':self.f.at,**groups['all'],'group_series':groups})
        path=self.adapter._directory(capture)/'releases/000001.json';_exclusive_json(path,record)
        return path,groups

    def test_unreleased_history_preview_and_direct_release_cannot_bypass_missing_M1(self):
        self.block();value=self.adapter.view(WATCH_ID)
        self.assertFalse(value['series']['points'])
        self.assertTrue(all(any('文献' in reason for reason in day['reasons']) for day in value['days']))
        self.assertEqual(value['review_revision'],35)
        with self.assertRaises(ValueError):self.f.release()
        self.assertFalse((self.f.directory()/'releases').exists())

    def test_labels_still_saved_and_original_body_readable_when_M1_fails(self):
        self.block();doc=self.f.result['documents'][0]
        self.f.save(doc,stance='reported')
        result=self.adapter.document(WATCH_ID,fixtures.RUN,doc['id'])
        self.assertEqual(result['review']['author_stance'],'reported')
        self.assertEqual(result['document']['body'],doc['body_text'])

    def test_new_history_has_two_disabled_ratios_and_keeps_T(self):
        day=self.f.affected_day()
        docs=[d for d in self.f.result['documents'] if d['published_at'][:10]==day]
        for index,stance in enumerate(('support','reject','mixed','reported','unclear')):
            self.f.save(docs[index],stance=stance,conditional=index==0)
        self.f.release();view=self.adapter.view(WATCH_ID)
        point=next(p for p in view['series']['points'] if p['period_date']==day)
        self.assertEqual(point['counts']['target_T'],5)
        self.assertEqual(point['ratios']['support_share'],.2)
        self.assertEqual(point['ratios']['reported_share'],.2)
        self.assertIsNone(point['ratios']['mixed_share']);self.assertIsNone(point['ratios']['conditional_share'])
        self.assertEqual(point['metric_evidence']['status'],'evidence_gated_descriptive')
        self.assertEqual(view['dataset']['measurement_definition_sha256'],point['measurement_definition_sha256'])

    def test_existing_legacy_all_seven_values_are_kept_without_M1_reinterpretation(self):
        path,groups=self.make_legacy();before=path.read_bytes();self.block()
        view=self.adapter.view(WATCH_ID,group='history-3')
        self.assertEqual(view['series']['points'],groups['history-3']['points'])
        self.assertEqual(view['legacy_release']['status'],'legacy_readonly')
        self.assertEqual(view['metric_evidence']['status'],'blocked')
        self.assertEqual(path.read_bytes(),before)
        self.assertTrue(all('metric_evidence' not in p for p in view['series']['points']))

    def test_old_release_cannot_authorize_a_new_release_when_M1_fails(self):
        path,_=self.make_legacy();before=path.read_bytes();self.block()
        with self.assertRaises(ValueError):self.f.release()
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual(len(list(path.parent.glob('*.json'))),1)

    def test_published_new_history_survives_current_card_loss_with_original_snapshot(self):
        self.f.release();view=self.adapter.view(WATCH_ID);points=deepcopy(view['series']['points'])
        self.block();current=self.adapter.view(WATCH_ID)
        self.assertEqual(current['series']['points'],points)
        self.assertEqual(current['metric_evidence']['status'],'blocked')
        self.assertIsNone(current['legacy_release'])


if __name__=='__main__':unittest.main()
