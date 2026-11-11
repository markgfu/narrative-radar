"""Evidence gate failures and partial admission using explicit offline specimens."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.product import metric_evidence as module
from backend.collection.ai_labor_probe import serialized
from tests.metric_evidence_fixture import install


class MetricEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.decisions = {key: key not in {'mixed_share', 'conditional_share'} for key in module.METRIC_IDS}
        self.registry = install(self, self.root, decisions=self.decisions)
        self.service = module.MetricEvidence(self.root, clock=lambda: '2026-10-15T20:00:00+08:00')

    def config(self):
        return self.root/'config/metric_evidence_v1.json'

    def update_registry(self, mutation, *, repin=False):
        value = json.loads(self.config().read_text(encoding='utf8'))
        mutation(value)
        value.pop('contract_sha256_excluding_this_field')
        fingerprint = sha256(serialized(value)).hexdigest()
        value['contract_sha256_excluding_this_field'] = fingerprint
        self.config().write_text(json.dumps(value, ensure_ascii=False), encoding='utf8')
        if repin:
            p=patch.object(module, 'EXPECTED_REGISTRY_SHA256', fingerprint);p.start();self.addCleanup(p.stop)

    def update_card(self, key, mutation):
        path=Path(self.registry['metrics'][key]['card_path'])
        value=json.loads(path.read_text(encoding='utf8'));mutation(value)
        path.write_text(json.dumps(value,ensure_ascii=False),encoding='utf8')
        self.update_registry(lambda r:r['metrics'][key].update(card_sha256=sha256(path.read_bytes()).hexdigest()),repin=True)

    def blocked(self):
        result=self.service.assessment()
        self.assertEqual(result['status'],'blocked')
        self.assertTrue(all(not m['M1_pass'] for m in result['metrics'].values()))
        with self.assertRaises(ValueError):self.service.snapshot()
        values,snapshot,_=module.gated_calculation(self.service,5,5,{'support':5},M2_pass=True)
        self.assertTrue(all(v is None for v in values.values()));self.assertIsNone(snapshot)
        return result

    def test_partial_mask_preserves_T_and_does_not_renormalize(self):
        values,snapshot,assessment=module.gated_calculation(self.service,7,5,dict.fromkeys(('support','reject','mixed','reported','unclear'),1),1,M2_pass=True)
        self.assertEqual(assessment['status'],'ready')
        self.assertEqual(values['discussion_share'],5/7)
        self.assertEqual(values['support_share'],.2)
        self.assertEqual(values['reject_share'],.2)
        self.assertEqual(values['reported_share'],.2)
        self.assertEqual(values['unclear_share'],.2)
        self.assertIsNone(values['mixed_share']);self.assertIsNone(values['conditional_share'])
        self.assertEqual(sum(v for k,v in values.items() if k.endswith('_share') and k!='discussion_share' and v is not None),.8)
        self.assertEqual(module.validate_snapshot(snapshot),snapshot)

    def test_N_zero_and_T_zero_remain_distinct(self):
        snapshot=self.service.snapshot()
        self.assertTrue(all(v is None for v in module.ratios(0,0,snapshot=snapshot).values()))
        zero=module.ratios(3,0,snapshot=snapshot)
        self.assertEqual(zero['discussion_share'],0)
        self.assertTrue(all(v is None for k,v in zero.items() if k!='discussion_share'))
        with self.assertRaises(ValueError):module.ratios(3,0,{'support':1},snapshot=snapshot)
        with self.assertRaises(ValueError):module.ratios(3,0,{'support':False},snapshot=snapshot)

    def test_M2_failure_returns_all_null_even_when_M1_passes(self):
        values,snapshot,_=module.gated_calculation(self.service,5,5,{'support':5},M2_pass=False)
        self.assertTrue(all(v is None for v in values.values()));self.assertIsNone(snapshot)

    def test_missing_registry(self):
        self.config().unlink();self.blocked()

    def test_unreviewed_resealed_registry_cannot_change_pin(self):
        self.update_registry(lambda r:r.update(registry_version='unreviewed-change'))
        self.blocked()

    def test_missing_paper(self):
        Path(self.registry['sources']['test']['path']).unlink();self.blocked()

    def test_same_mtime_source_byte_change_is_rejected(self):
        path=Path(self.registry['sources']['test']['path']);stat=path.stat();raw=path.read_bytes()
        path.write_bytes(bytes([raw[0]^1])+raw[1:]);os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        self.blocked()

    def test_card_byte_change_is_rejected(self):
        path=Path(self.registry['metrics']['support_share']['card_path'])
        path.write_bytes(path.read_bytes()+b' ');self.blocked()

    def test_future_freeze_and_naive_clock_are_rejected(self):
        for frozen in ('2026-10-16T09:00:00+08:00','2026-10-15T09:00:00'):
            with self.subTest(frozen=frozen):
                self.update_registry(lambda r:r.update(frozen_at=frozen),repin=True);self.blocked()

    def test_unknown_runtime_version_and_missing_metric_fail(self):
        self.update_registry(lambda r:r.update(schema_version='future-v9'),repin=True);self.blocked()

    def test_incomplete_card_fields_are_not_title_only_evidence(self):
        self.update_card('support_share',lambda c:c['originals'][0].update(original_definition=''))
        self.blocked()

    def test_original_page_and_formula_are_mandatory(self):
        self.update_card('discussion_share',lambda c:c['originals'][0].update(pdf_pages=[0]))
        self.blocked()

    def test_unvalidated_M3_M4_cannot_be_promoted_by_card(self):
        self.update_card('support_share',lambda c:c['validation'].update(M3='validated'))
        self.blocked()

    def test_disabled_mask_cannot_be_reenabled_by_resealed_registry(self):
        self.update_registry(lambda r:r['metrics']['mixed_share'].update(enabled=True),repin=True)
        self.blocked()

    def test_public_view_never_contains_private_source_or_card_paths(self):
        value=self.service.public_view();text=json.dumps(value,ensure_ascii=False)
        self.assertNotIn(str(self.root),text)
        self.assertNotIn('card_path',text);self.assertNotIn('source_path',text)

    def test_snapshot_cannot_claim_unsupported_metric_enabled(self):
        value=self.service.snapshot();value['metric_states']['mixed_share'].update(enabled=True,M1_pass=True)
        with self.assertRaises(ValueError):module.validate_snapshot(value)

    def test_new_snapshot_rechecks_after_prior_assessment(self):
        self.assertEqual(self.service.assessment()['status'],'ready')
        Path(self.registry['sources']['test']['path']).write_text('changed',encoding='utf8')
        self.blocked()

    def test_declared_formula_must_match_runtime_operation(self):
        self.update_registry(lambda r:r['metrics']['support_share'].update(formula='support/(support+reject)'),repin=True)
        self.blocked()


if __name__=='__main__':unittest.main()
