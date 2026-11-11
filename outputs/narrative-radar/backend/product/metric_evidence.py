"""Per-metric literature admission, separate from source/data completeness.

The pin is a reviewed deployment decision. Changing a JSON file, retaining its
mtime, or supplying a caller-authored assessment cannot grant computation.
Old publications are audited against their original arithmetic; they are never
retrospectively certified by this gate.
"""
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re

from backend.collection.ai_labor_probe import now, serialized

METRIC_IDS = ('discussion_share', 'support_share', 'reject_share', 'mixed_share',
              'reported_share', 'unclear_share', 'conditional_share')
SCHEMA = 'metric-evidence-runtime-v1'
MEASUREMENT_VERSION = 'narrative-literature-adapted-v2'
EXPECTED_REGISTRY_SHA256 = 'fa9ac8373e3a303da6f47a86a951abfceb702d7279356896814ac85ad69c0989'
EXPECTED_REGISTRY_VERSION = '2026-10-15-v1'
EXPECTED_FROZEN_AT = '2026-10-15T19:48:54.162535+08:00'
PINNED_DECISIONS = {key: key not in {'mixed_share', 'conditional_share'} for key in METRIC_IDS}
FORMULAS = {'discussion_share': 'T/N', 'support_share': 'support/T',
            'reject_share': 'reject/T', 'mixed_share': 'mixed/T',
            'reported_share': 'reported/T', 'unclear_share': 'unclear/T',
            'conditional_share': 'conditional_present/T'}
LEGACY = {'status': 'legacy_readonly', 'M1_pass_at_release': False,
          'reason': '旧发布仅保留原值、原口径与实际时间；未追认文献依据闸门通过。'}


def _hash(value):
    return sha256(serialized(value)).hexdigest()


def _time(value):
    if not isinstance(value, str):
        raise ValueError('文献依据时间缺失。')
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError('文献依据时间必须明确时区。')
    return result


def _text(value):
    return isinstance(value, str) and bool(value.strip())


class MetricEvidence:
    def __init__(self, root, *, clock=None):
        self.root = Path(root)
        self.clock = clock or now

    def _file(self, path):
        if not _text(path):
            raise ValueError('文献依据文件定位缺失。')
        path = Path(path)
        return path if path.is_absolute() else self.root / path

    def _registry(self):
        raw = (self.root / 'config/metric_evidence_v1.json').read_bytes()
        registry = json.loads(raw)
        core = dict(registry)
        declared = core.pop('contract_sha256_excluding_this_field', None)
        if declared != EXPECTED_REGISTRY_SHA256 or _hash(core) != declared:
            raise ValueError('文献依据登记指纹与已审阅版本不符。')
        if (registry.get('schema_version') != SCHEMA or
                registry.get('measurement_version') != MEASUREMENT_VERSION or
                registry.get('registry_version') != EXPECTED_REGISTRY_VERSION or
                registry.get('frozen_at') != EXPECTED_FROZEN_AT):
            raise ValueError('文献依据登记版本尚不支持。')
        if _time(registry['frozen_at']) > _time(self.clock()):
            raise ValueError('文献依据冻结时间尚未发生。')
        if set(registry.get('metrics', {})) != set(METRIC_IDS):
            raise ValueError('七项指标的文献依据登记未齐。')
        return raw, registry

    def assessment(self):
        blocked = {key: {'metric_id': key, 'enabled': False, 'M1_pass': False,
                        'status': 'blocked', 'reason': '文献依据尚未核验。',
                        'formula': FORMULAS[key], 'allowed_claim': None,
                        'validation': {'M3': 'not_validated', 'M4': 'not_validated'}}
                   for key in METRIC_IDS}
        base = {'schema_version': 'metric-evidence-assessment-v1',
                'registry_version': None, 'registry_sha256': None,
                'measurement_version': MEASUREMENT_VERSION, 'frozen_at': None,
                'status': 'blocked', 'reason': '', 'metrics': blocked,
                'independent_human_gold': False}
        try:
            registry_raw, registry = self._registry()
            sources = registry.get('sources')
            if not isinstance(sources, dict) or not sources:
                raise ValueError('文献原文来源登记缺失。')
            source_bytes = {}
            for sid, source in sources.items():
                if (not all(_text(source.get(k)) for k in
                            ('path', 'sha256', 'citation', 'source_type', 'accepted_scope')) or
                        not re.fullmatch('[a-f0-9]{64}', source['sha256'])):
                    raise ValueError('文献来源的版本、引文或范围缺失。')
                raw = self._file(source['path']).read_bytes()
                if sha256(raw).hexdigest() != source['sha256']:
                    raise ValueError('文献原文指纹发生变化。')
                source_bytes[sid] = raw
            cards = {}
            card_bytes = {}
            for key in METRIC_IDS:
                entry = registry['metrics'][key]
                if (type(entry.get('enabled')) is not bool or
                        entry['enabled'] is not PINNED_DECISIONS[key] or
                        entry.get('formula') != FORMULAS[key] or
                        not _text(entry.get('reason')) or
                        not _text(entry.get('allowed_claim')) or
                        not isinstance(entry.get('source_ids'), list) or
                        not entry['source_ids'] or
                        len(set(entry['source_ids'])) != len(entry['source_ids']) or
                        any(sid not in sources for sid in entry['source_ids'])):
                    raise ValueError('逐指标启用决定或计算公式与审阅版本不符。')
                raw = self._file(entry.get('card_path')).read_bytes()
                if sha256(raw).hexdigest() != entry.get('card_sha256'):
                    raise ValueError('逐指标依据卡指纹发生变化。')
                card = json.loads(raw)
                self._validate_card(key, card, entry, registry)
                card_bytes[key] = raw
                cards[key] = card
            # A stable mtime is insufficient; all admitted bytes are re-read.
            if registry_raw != (self.root / 'config/metric_evidence_v1.json').read_bytes():
                raise ValueError('文献依据核验期间登记发生变化。')
            if any(raw != self._file(sources[sid]['path']).read_bytes()
                   for sid, raw in source_bytes.items()):
                raise ValueError('文献依据核验期间原文发生变化。')
            if any(raw != self._file(registry['metrics'][key]['card_path']).read_bytes()
                   for key, raw in card_bytes.items()):
                raise ValueError('文献依据核验期间依据卡发生变化。')
            metrics = {}
            for key, card in cards.items():
                entry = registry['metrics'][key]
                metrics[key] = {'metric_id': key, 'enabled': entry['enabled'],
                    'M1_pass': entry['enabled'],
                    'status': 'exploratory_descriptive_adaptation' if entry['enabled'] else 'disabled',
                    'reason': entry['reason'], 'allowed_claim': entry['allowed_claim'],
                    'formula': entry['formula'], 'method_class': card['method_class'],
                    'card_sha256': entry['card_sha256'], 'reviewed_by': card['reviewed_by'],
                    'reviewed_at': card['reviewed_at'],
                    'evidence': [{**{field: deepcopy(item[field]) for field in
                        ('source_id', 'pdf_pages', 'printed_pages', 'section_anchor',
                         'original_definition', 'original_formula', 'original_quote',
                         'quote', 'locator', 'exact_excerpt', 'excerpt') if field in item},
                        'citation': sources[item['source_id']]['citation'],
                        'source_type': sources[item['source_id']]['source_type'],
                        'source_pdf_sha256': sources[item['source_id']]['sha256'],
                        **{field: sources[item['source_id']][field] for field in
                           ('doi', 'source_version', 'source_url') if field in sources[item['source_id']]}}
                        for item in card['originals']],
                    'project': deepcopy(card['project']),
                    'adaptations': deepcopy(card['adaptations']),
                    'allowed_interpretations': deepcopy(card['allowed_interpretations']),
                    'forbidden_interpretations': deepcopy(card['forbidden_interpretations']),
                    'validation': deepcopy(card['validation'])}
            return {**base, 'registry_version': registry['registry_version'],
                    'registry_sha256': EXPECTED_REGISTRY_SHA256,
                    'frozen_at': registry['frozen_at'], 'status': 'ready',
                    'reason': '逐项文献映射已核验；仅限卡片允许的探索性描述。',
                    'metrics': metrics}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            # Do not leak local paper/config paths through public errors.
            base['reason'] = '文献依据登记、原文、依据卡、版本或时间未通过完整核验；暂停新指标计算与发布。'
            for metric in blocked.values():
                metric['reason'] = base['reason']
            return base

    def _validate_card(self, key, card, entry, registry):
        if (card.get('schema_version') != 'metric-evidence-card-v1' or
                card.get('metric_id') != key or
                not _text(card.get('reviewed_by')) or
                _time(card['reviewed_at']) > _time(registry['frozen_at']) or
                _time(card['reviewed_at']) > _time(self.clock())):
            raise ValueError('依据卡身份或实际复核时间无效。')
        decision = card.get('decision', {})
        if (decision.get('enabled') is not entry['enabled'] or
                not _text(decision.get('reason'))):
            raise ValueError('依据卡启用决定缺失。')
        if card.get('method_class') not in {
                'literature_grounded_adaptation_with_explicit_mapping',
                'unsupported_project_index_disabled'}:
            raise ValueError('该版本不支持将项目改写宣称为原论文公式。')
        if entry['enabled'] and card['method_class'] != 'literature_grounded_adaptation_with_explicit_mapping':
            raise ValueError('无依据候选指标不能启用。')
        originals = card.get('originals')
        if (not isinstance(originals, list) or not originals or
                set(x.get('source_id') for x in originals) != set(entry['source_ids'])):
            raise ValueError('依据卡原始文献映射不完整。')
        for original in originals:
            pages = original.get('pdf_pages')
            if (not isinstance(pages, list) or not pages or
                    any(type(p) is not int or p < 1 for p in pages) or
                    any(not _text(original.get(k)) for k in
                        ('printed_pages', 'section_anchor', 'original_definition', 'original_formula'))):
                raise ValueError('原始定义、页码和原公式说明未齐。')
        project = card.get('project', {})
        if (project.get('formula') != FORMULAS[key] or
                any(not _text(project.get(k)) for k in
                    ('numerator', 'denominator', 'unit', 'time', 'sampling',
                     'deduplication', 'missingness'))):
            raise ValueError('项目计算与采样缺失规则未齐。')
        for field in ('adaptations', 'allowed_interpretations', 'forbidden_interpretations'):
            value = card.get(field)
            if not isinstance(value, list) or not value or any(not _text(x) for x in value):
                raise ValueError('项目适配改动和解释边界未齐。')
        if card.get('validation') != {'M3': 'not_validated', 'M4': 'not_validated'}:
            raise ValueError('该版本没有独立中文或ETF实证验证，不能追认通过。')

    def public_view(self):
        return self.assessment()

    def snapshot(self):
        assessment = self.assessment()
        if assessment['status'] != 'ready' or not any(m['M1_pass'] for m in assessment['metrics'].values()):
            raise ValueError(assessment['reason'])
        return {'registry_version': assessment['registry_version'],
                'registry_sha256': assessment['registry_sha256'],
                'measurement_version': MEASUREMENT_VERSION,
                'frozen_at': assessment['frozen_at'],
                'status': 'evidence_gated_descriptive',
                'metric_states': {key: {'enabled': m['enabled'], 'M1_pass': m['M1_pass'],
                                       'status': m['status']}
                                  for key, m in assessment['metrics'].items()}}


def validate_snapshot(snapshot):
    if (not isinstance(snapshot, dict) or
            snapshot.get('registry_sha256') != EXPECTED_REGISTRY_SHA256 or
            snapshot.get('measurement_version') != MEASUREMENT_VERSION or
            snapshot.get('status') != 'evidence_gated_descriptive' or
            snapshot.get('registry_version') != EXPECTED_REGISTRY_VERSION or
            snapshot.get('frozen_at') != EXPECTED_FROZEN_AT or
            set(snapshot.get('metric_states', {})) != set(METRIC_IDS)):
        raise ValueError('已发布指标的文献依据版本快照无效。')
    for key, enabled in PINNED_DECISIONS.items():
        m = snapshot['metric_states'][key]
        expected = {'enabled': enabled, 'M1_pass': enabled,
                    'status': 'exploratory_descriptive_adaptation' if enabled else 'disabled'}
        if m != expected:
            raise ValueError('已发布指标启用范围与冻结依据不符。')
    return snapshot


def ratios(N, T, stances=None, conditional_present=0, *, snapshot):
    """Arithmetic is reachable only with a verified, pinned decision snapshot."""
    validate_snapshot(snapshot)
    stances = stances or {}
    if type(N) is not int or type(T) is not int or N < 0 or not 0 <= T <= N:
        raise ValueError('N/T计数无效。')
    classes = ('support', 'reject', 'mixed', 'reported', 'unclear')
    if T and (any(key not in stances or type(stances[key]) is not int or stances[key] < 0 for key in classes)
              or sum(stances[key] for key in classes) != T):
        raise ValueError('全部目标材料的五类立场计数未齐或与T不符。')
    if not T and any(type(stances.get(key, 0)) is not int or stances.get(key, 0) != 0 for key in classes):
        raise ValueError('T为零时不能存在非零或未知的立场计数。')
    if type(conditional_present) is not int or not 0 <= conditional_present <= T:
        raise ValueError('附条件计数无效。')
    values = {key: None for key in METRIC_IDS}
    for key in METRIC_IDS:
        if not snapshot['metric_states'][key]['M1_pass']:
            continue
        if key == 'discussion_share':
            values[key] = T / N if N else None
        elif T:
            numerator = conditional_present if key == 'conditional_share' else stances.get(key.removesuffix('_share'), 0)
            if type(numerator) is not int or not 0 <= numerator <= T:
                raise ValueError('立场或附条件计数无效。')
            values[key] = numerator / T
    return values


def gated_calculation(evidence, N, T, stances=None, conditional_present=0, *, M2_pass):
    assessment = evidence.assessment()
    empty = {key: None for key in METRIC_IDS}
    if not M2_pass or assessment['status'] != 'ready':
        return empty, None, assessment
    snapshot = evidence.snapshot()  # Re-read all bytes at the calculation boundary.
    return ratios(N, T, stances, conditional_present, snapshot=snapshot), snapshot, assessment
