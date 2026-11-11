"""Validate model proposals, not their truth or classification accuracy."""
import json
from backend.domain.schemas import QuoteSpan, parse_aware

SCHEMA_VERSION = 'text-extraction-v0.1'
ENUMS = {
    'relation': {'direct_mention', 'industry_candidate', 'unrelated', 'unknown'},
    'polarity': {'positive', 'negative', 'neutral', 'mixed', 'unknown'},
    'emotion': {'joy', 'fear', 'anger', 'disappointment', 'mixed', 'not_explicit', 'unknown'},
    'direction': {'up', 'down', 'unchanged', 'uncertain'},
    'mode': {'affirmed', 'negated', 'conditional', 'uncertain'},
    'time_orientation': {'past', 'present', 'future', 'unclear'},
    'narrative_status': {'candidate', 'none', 'unknown'},
    'attribution': {'author', 'quoted_other', 'unspecified'},
}


def require_keys(value, required, optional=()):
    if not isinstance(value, dict) or set(value) - set(required) - set(optional) or set(required) - set(value):
        raise ValueError('Invalid keys; required=' + ','.join(required))


def choice(value, enum):
    if value not in ENUMS[enum]:
        raise ValueError('Invalid ' + enum)


def nonempty(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Nonempty string required')


def evidence(spans, document, required=True):
    if not isinstance(spans, list) or len(spans) > 12 or (required and not spans):
        raise ValueError('Evidence list required, at most 12 spans')
    for span in spans:
        require_keys(span, ('quote', 'start', 'end'))
        if type(span['start']) is not int or type(span['end']) is not int or not isinstance(span['quote'], str):
            raise ValueError('Offsets are integer Python Unicode code-point offsets')
        QuoteSpan(**span).validate_against(document['body'])


def validate_extraction(result, document, scope):
    require_keys(result, ('schema_version', 'doc_id', 'body_hash', 'target_etf', 'as_of',
                         'object_assessments', 'emotions', 'expectations', 'causal_edges',
                         'narrative_status', 'abstention_reasons'))
    if result['schema_version'] != SCHEMA_VERSION:
        raise ValueError('Schema version mismatch')
    for key in ('doc_id', 'body_hash'):
        if result[key] != document[key]:
            raise ValueError('Wrong document version')
    if result['target_etf'] != scope['etf'] or result['as_of'] != scope['as_of']:
        raise ValueError('Wrong research scope')
    parse_aware(result['as_of'])
    for group in ('object_assessments', 'emotions', 'expectations', 'causal_edges', 'abstention_reasons'):
        if not isinstance(result[group], list) or len(result[group]) > 30:
            raise ValueError('Bounded list required: ' + group)
    for reason in result['abstention_reasons']:
        nonempty(reason)
    if not result['object_assessments']:
        raise ValueError('Explicit object assessment including unknown is required')
    for item in result['object_assessments']:
        require_keys(item, ('object', 'relation', 'polarity', 'evidence'))
        nonempty(item['object']); choice(item['relation'], 'relation'); choice(item['polarity'], 'polarity')
        evidence(item['evidence'], document, item['relation'] not in {'unknown', 'unrelated'} or item['polarity'] != 'unknown')
        if item['relation'] == 'direct_mention':
            if item['object'] != scope['etf']:
                raise ValueError('Direct mention relation is relative to the configured target ETF')
            # A text match establishes a mention only; it does not prove economic exposure.
            codes = [scope['etf'], scope['etf'].split('.')[0], '芯片ETF华夏']
            if not any(code in s['quote'] for s in item['evidence'] for code in codes):
                raise ValueError('Direct ETF relation lacks an explicit identifier')
    for item in result['emotions']:
        require_keys(item, ('experiencer', 'label', 'attribution', 'evidence'))
        nonempty(item['experiencer']); choice(item['label'], 'emotion'); choice(item['attribution'], 'attribution')
        evidence(item['evidence'], document, item['label'] not in {'not_explicit', 'unknown'})
    for item in result['expectations']:
        require_keys(item, ('object', 'variable', 'direction', 'horizon', 'time_orientation', 'attribution', 'evidence'))
        for field in ('object', 'variable', 'horizon'):
            nonempty(item[field])
        choice(item['direction'], 'direction'); choice(item['time_orientation'], 'time_orientation')
        choice(item['attribution'], 'attribution'); evidence(item['evidence'], document)
    for item in result['causal_edges']:
        require_keys(item, ('cause', 'effect', 'mode', 'time_orientation', 'attribution', 'speaker', 'evidence'))
        for field in ('cause', 'effect', 'speaker'):
            nonempty(item[field])
        choice(item['mode'], 'mode'); choice(item['time_orientation'], 'time_orientation')
        choice(item['attribution'], 'attribution'); evidence(item['evidence'], document)
    choice(result['narrative_status'], 'narrative_status')
    if (result['narrative_status'] == 'candidate') != bool(result['causal_edges']):
        raise ValueError('Candidate narrative requires edges; none/unknown requires no edges')
    if result['narrative_status'] == 'unknown' and not result['abstention_reasons']:
        raise ValueError('Unknown requires an abstention reason')
    return {
        'structurally_valid': True,
        'semantic_validation': 'pending_human_review',
        'human_review_status': 'waiting_review',
        'fact_verification': 'not_checked',
        'metric_eligible': False,
        'doc_id': document['doc_id'],
        'body_hash': document['body_hash'],
        'schema_version': SCHEMA_VERSION,
    }


def parse_model_json(text):
    """Require one exact JSON value; never eval or silently repair fabricated text."""
    return json.loads(text)
