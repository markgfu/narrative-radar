"""Explicit disposable M1 fixture; never a production evidence bypass.

These synthetic cards assert no scientific validity. Tests patch the deployment
pin only for their temporary directory, so real missing-source paths still fail.
"""
from copy import deepcopy
from hashlib import sha256
import json
from unittest.mock import patch
from backend.product import metric_evidence as evidence
from backend.collection.ai_labor_probe import serialized


def install(test, root, *, decisions=None):
    decisions = decisions or {key: True for key in evidence.METRIC_IDS}
    folder = root / 'synthetic-evidence'
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / 'not-a-real-paper.txt'
    source.write_text('SYNTHETIC TEST SOURCE. Not academic evidence.', encoding='utf8')
    registry = {'schema_version': evidence.SCHEMA, 'registry_version': 'synthetic-test-only',
                'measurement_version': evidence.MEASUREMENT_VERSION,
                'frozen_at': '2026-10-15T09:00:00+08:00',
                'sources': {'test': {'path': str(source), 'sha256': sha256(source.read_bytes()).hexdigest(),
                    'citation': 'SYNTHETIC TEST ONLY', 'source_type': 'synthetic test specimen',
                    'accepted_scope': 'software gates only; no research validity'}}, 'metrics': {}}
    for key in evidence.METRIC_IDS:
        card = {'schema_version': 'metric-evidence-card-v1', 'metric_id': key,
                'method_class': 'literature_grounded_adaptation_with_explicit_mapping',
                'reviewed_by': 'SYNTHETIC TEST ONLY', 'reviewed_at': '2026-10-15T08:00:00+08:00',
                'originals': [{'source_id': 'test', 'pdf_pages': [1], 'printed_pages': 'synthetic 1',
                    'section_anchor': 'synthetic anchor', 'original_definition': 'synthetic definition',
                    'original_formula': 'synthetic; no real original formula'}],
                'project': {field: 'synthetic test definition' for field in
                    ('numerator', 'denominator', 'unit', 'time', 'sampling', 'deduplication', 'missingness')},
                'adaptations': ['synthetic test mapping'], 'allowed_interpretations': ['test only'],
                'forbidden_interpretations': ['any scientific validity'],
                'validation': {'M3': 'not_validated', 'M4': 'not_validated'},
                'decision': {'enabled': decisions[key], 'reason': 'synthetic test only'}}
        card['project']['formula'] = evidence.FORMULAS[key]
        path = folder / (key + '.json')
        path.write_text(json.dumps(card, ensure_ascii=False), encoding='utf8')
        registry['metrics'][key] = {'enabled': decisions[key], 'card_path': str(path),
            'card_sha256': sha256(path.read_bytes()).hexdigest(), 'source_ids': ['test'],
            'formula': evidence.FORMULAS[key], 'reason': 'synthetic test only',
            'allowed_claim': 'test only, never scientific validity'}
    fingerprint = sha256(serialized(registry)).hexdigest()
    registry['contract_sha256_excluding_this_field'] = fingerprint
    config = root / 'config/metric_evidence_v1.json'
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps(registry, ensure_ascii=False), encoding='utf8')
    for key, value in [('EXPECTED_REGISTRY_SHA256', fingerprint), ('PINNED_DECISIONS', deepcopy(decisions)),
                       ('EXPECTED_REGISTRY_VERSION',registry['registry_version']),('EXPECTED_FROZEN_AT',registry['frozen_at'])]:
        p = patch.object(evidence, key, value)
        p.start()
        test.addCleanup(p.stop)
    return registry
