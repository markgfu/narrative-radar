"""Describe reviewed dossier evidence; never infer population heat or adoption.

Document identity, body equality, attribution and stance are different constructs.
This read-only projection does not modify the catalogue or promote a narrative.
"""
from collections import Counter, defaultdict
from datetime import timedelta, timezone

from backend.domain.schemas import parse_aware
from backend.text.corpus import digest
from backend.retrieval.store import canonical

BJC = timezone(timedelta(hours=8))


def observations(dossier, documents, identities=None):
    record = dossier['record']
    current = [e for e in record['evidence'] if e['version'] == record['version']]
    explanations = [e for e in current if e['relation'] in {'same_claim', 'counterargument'}]
    versions = {}
    relations = defaultdict(set)
    for entry in explanations:
        c = entry['candidate']
        d = documents[c['doc_id']]
        if c['body_hash'] != d['body_hash']:
            raise ValueError('Dossier original hash mismatch')
        versions[d['doc_id']] = d
        base = d.get('base_doc_id', d['doc_id']).split('@version-')[0]
        relations[base].add(entry['relation'])
    by_document = defaultdict(list)
    by_body = defaultdict(set)
    for d in versions.values():
        base = d.get('base_doc_id', d['doc_id']).split('@version-')[0]
        by_document[base].append(d)
        by_body[d['body_hash']].add(base)
    days = Counter()
    platforms = Counter()
    unknown_dates = 0
    conflicting_dates = 0
    for group in by_document.values():
        platforms.update(set(d['platform'] for d in group))
        known = {parse_aware(d['published_at']).astimezone(BJC).date().isoformat()
                 for d in group if d.get('published_at')}
        if len(known) == 1 and all(d.get('published_at') for d in group):
            days.update(known)
        else:
            unknown_dates += 1
            conflicting_dates += int(len(known) > 1)
    identities = identities or {}
    accounts = set()
    account_documents = 0
    verification_failures = 0
    references = []
    for base, group in by_document.items():
        values = [identities.get(d['doc_id'], {}) for d in group]
        keys = {v.get('account_key') for v in values if v.get('account_key')}
        if len(keys) == 1 and all(v.get('status') == 'raw_provider_fields_recovered' and v.get('account_key') for v in values):
            accounts.update(keys)
            account_documents += 1
        verification_failures += int(any(v.get('status') == 'raw_verification_failed' for v in values))
        refs = {(r['kind'], r['platform'], r['post_id']) for v in values for r in v.get('references', [])}
        references.extend({'source_document': base, 'kind': k, 'platform': p, 'post_id': i,
                           'endorsement_inferred': False} for k, p, i in sorted(refs))
    latest = {}
    for review in record.get('source_observations', []):
        if (review['definition_version'] == record['version']
                and review['target_hash'] == digest(canonical(record['definition']))):
            latest[review['candidate_id']] = review
    by_source_links = defaultdict(list)
    for link in explanations:
        d = documents[link['candidate']['doc_id']]
        base = d.get('base_doc_id', d['doc_id']).split('@version-')[0]
        by_source_links[base].append(link['candidate_id'])
    positions = Counter()
    partial_position_documents = 0
    for links in by_source_links.values():
        reviewed = [latest[cid]['position'] for cid in set(links) if cid in latest]
        if len(reviewed) != len(set(links)):
            partial_position_documents += 1
        else:
            values = set(reviewed)
            positions.update([next(iter(values)) if len(values) == 1 else 'mixed_passage_positions'])
    gaps = [
        '平台作者账号不同不证明独立表达或真实人物，原始出处仍需核验。',
        '同文只按正文相同分组；来源独立性和转载路径尚未核验。',
        '作者立场只描述所审片段对这个条件命题的表态，不代表真实信念或采用。',
        '当前是经选择和审核的档案证据，不能推算全平台讨论量或日频热度。',
        '重点跟踪与生命周期规则尚未校准；发布时间分布不证明持续传播。',
    ]
    if len(by_document) < 2:
        gaps.insert(0, '当前版本不足两份来源文本，尚无反复出现的证据。')
    if unknown_dates:
        gaps.append('部分来源的发布日期缺失或版本日期冲突，未计入出现日期。')
    if partial_position_documents:
        gaps.append('部分来源尚未完成作者立场复核，未自动按因果方向或转述关系补标签。')
    if verification_failures:
        gaps.append('部分原响应回读校验失败，作者与引用字段保持未知，未记为零。')
    return {
        'schema_version': 'dossier-observations-v0.1',
        'narrative_id': record['narrative_id'], 'definition_version': record['version'],
        'snapshot_id': dossier['snapshot_id'], 'dataset_id': dossier['dataset_id'],
        'definition_hash': digest(canonical(record['definition'])),
        'evidence_as_of': dossier['evidence_as_of'], 'catalog_as_of': dossier['catalog_as_of'],
        'display_status': 'circulation_unverified', 'automatic_promotion_enabled': False,
        'current_explanation_links': len(explanations),
        'current_context_links': sum(e['relation'] == 'related_context' for e in current),
        'historical_definition_links': len(record['evidence']) - len(current),
        'document_versions': len(versions), 'source_documents': len(by_document),
        'exact_body_groups': len(by_body),
        'identical_body_cross_document_groups': sum(len(group) > 1 for group in by_body.values()),
        'relation_documents': {kind: sum(kind in kinds for kinds in relations.values())
                               for kind in ('same_claim', 'counterargument')},
        'relation_counts_may_overlap': True,
        'platform_documents': dict(sorted(platforms.items())),
        'publication_days': [{'day': day, 'source_documents': n} for day, n in sorted(days.items())],
        'unknown_publication_documents': unknown_dates,
        'conflicting_publication_documents': conflicting_dates,
        'independent_origin_groups': None, 'verified_author_accounts': None,
        'recovered_provider_accounts': len(accounts) if account_documents else None,
        'provider_account_documents_recovered': account_documents,
        'provider_account_documents_unknown': len(by_document) - account_documents,
        'raw_verification_failed_documents': verification_failures,
        'reference_evidence': references,
        'source_projection_kind': 'retrospective_original_response_recovery_not_historical_acceptance',
        'author_position_documents': dict(positions) if positions else None,
        'author_position_documents_unreviewed': partial_position_documents,
        'author_position_reviews': list(latest.values()),
        'adoption_stance_counts': None, 'persistence_established': False,
        'priority_tracking_eligible': None, 'gaps': gaps,
        'basis': 'reviewed_links_in_current_definition_not_market_population',
        'method_note': '按已核主张关联进行档案描述；正文相同分组是项目工程规则，不是文献给定的叙事准入阈值。',
    }
