"""Explicitly optional baseline. No download, invocation or fake scores by default."""
import math


def baseline_input(document):
    return {'doc_id': document['doc_id'], 'body_hash': document['body_hash'],
            'input_field': 'body', 'text': document['body'], 'language': 'zh',
            'target_specific': False}


def normalize_baseline_output(document, probabilities, model_id, revision, truncated):
    labels = ('very_negative', 'negative', 'neutral', 'positive', 'very_positive')
    if set(probabilities) != set(labels):
        raise ValueError('Explicit model-label mapping required')
    if any(type(p) not in (float, int) or not math.isfinite(p) or not 0 <= p <= 1 for p in probabilities.values()):
        raise ValueError('Invalid probabilities')
    if abs(sum(probabilities.values()) - 1) > 1e-5:
        raise ValueError('Probabilities must sum to one')
    if not model_id or not revision or type(truncated) is not bool:
        raise ValueError('Model revision and truncation status required')
    return {**{k: v for k, v in baseline_input(document).items() if k != 'text'},
            'status': 'analyzed', 'model_id': model_id, 'model_revision': revision,
            'label': max(probabilities, key=probabilities.get), 'probabilities': probabilities,
            'max_softmax_probability': max(probabilities.values()), 'confidence_calibrated': False,
            'input_truncated': truncated, 'metric_eligible': False}


def pending_baseline(document):
    return {**{k: v for k, v in baseline_input(document).items() if k != 'text'},
            'status': 'not_run', 'reason': 'no_pinned_licensed_model_configured',
            'label': None, 'probabilities': None, 'metric_eligible': False}
