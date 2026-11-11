"""Read-only, literal company mentions in saved narrative text.

This is a navigation/provenance view, not an exposure, sentiment, prevalence or
return statistic. In particular a company in an article's surrounding text is
not silently promoted to a participant in its linked causal explanation.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import re
import sqlite3

from backend.product.view import safe_url

CN = timezone(timedelta(hours=8))
MAX_NARRATIVES = 80
MAX_DOCUMENTS = 1500
MAX_BODY = 200_000
MAX_TEXT = 20_000_000
MAX_MATCHES = 100
MAX_EXCERPTS_PER_COMPANY_SOURCE = 3
KINDS = ('definition', 'linked_evidence', 'linked_source_context', 'candidate_material')
PRIORITY = {'linked_evidence': 0, 'definition': 1, 'linked_source_context': 2, 'candidate_material': 3}
LABELS = {'definition': '保存定义，非外部原文',
          'linked_evidence': '已关联叙事证据片段中出现',
          'linked_source_context': '关联原文背景提及，未认定为该叙事的核心解释',
          'candidate_material': '材料候选，未认定为已建档叙事证据'}


def digest(value):
    return sha256(value.encode('utf8')).hexdigest()


def _pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _stamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
        return parsed.isoformat() if isinstance(parsed, datetime) and parsed.tzinfo and parsed.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _pattern(name):
    # Disclosed security names only: no guessed aliases or numeric stock codes.
    if (not isinstance(name, str) or not 2 <= len(name) <= 100 or name.isdecimal()
            or not any(c.isalpha() for c in name)):
        return None
    left = r'(?<![A-Za-z0-9_])' if name[0].isascii() and name[0].isalnum() else ''
    right = r'(?![A-Za-z0-9_])' if name[-1].isascii() and name[-1].isalnum() else ''
    return re.compile(left + re.escape(name) + right, re.I)


@contextmanager
def _readonly(path):
    # mode=ro never creates a missing database or starts a write transaction.
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
    try:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        yield db
    finally:
        db.close()


def _spans(body, spans):
    result = []
    for span in spans or []:
        if not isinstance(span, dict):
            raise ValueError('Invalid evidence span')
        start, end, quote = span.get('start'), span.get('end'), span.get('quote')
        if (isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int)
                or not isinstance(end, int) or not 0 <= start < end <= len(body)
                or not isinstance(quote, str) or body[start:end] != quote):
            raise ValueError('Saved evidence span changed')
        result.append({'start': start, 'end': end, 'quote': quote})
    return result


class ETFCompanyMentions:
    """Reuse already validated holdings, current saved definitions and originals."""
    def __init__(self, root, product, tracking=None, *, clock=None):
        self.root, self.product, self.tracking = Path(root), product, tracking
        self.clock = clock or (lambda: datetime.now(CN))

    def view(self, symbol, holdings):
        if not isinstance(symbol, str) or not re.fullmatch(r'(?:5\d{5}\.SH|1\d{5}\.SZ)', symbol):
            raise ValueError('ETF symbol must be explicit')
        as_of = _stamp(self.clock())
        if as_of is None:
            raise ValueError('Company mention read clock must be timezone aware')
        gaps, documents, definitions, narrative_ids, narrative_states = [], {}, [], set(), {}
        stats = {'skipped_incomplete_source_count': 0, 'rejected_source_count': 0, 'truncated': False,
                 'max_excerpts_per_company_source': MAX_EXCERPTS_PER_COMPANY_SOURCE,
                 'excerpt_limit_basis': 'per_company_source_narrative_binding',
                 'snippet_truncated': False}
        total_bytes = 0
        skipped_versions = set()

        def gap(reason, message):
            if not any(item['reason'] == reason for item in gaps):
                gaps.append({'reason': reason, 'message': message})

        def add_document(ref, row):
            nonlocal total_bytes
            if not isinstance(row, dict) or row.get('body_complete') is not True:
                skipped_key = (str(ref), str(row.get('body_hash')) if isinstance(row, dict) else None)
                if skipped_key not in skipped_versions:
                    stats['skipped_incomplete_source_count'] += 1
                    skipped_versions.add(skipped_key)
                return None
            body = row.get('body')
            if (not isinstance(body, str) or not body or len(body) > MAX_BODY
                    or digest(body) != row.get('body_hash')):
                stats['rejected_source_count'] += 1
                return None
            key = (str(row.get('source_document_key') or safe_url(row.get('url')) or ref), row['body_hash'])
            if key in documents:
                return documents[key]
            if len(documents) >= MAX_DOCUMENTS or total_bytes + len(body.encode('utf8')) > MAX_TEXT:
                stats['truncated'] = True
                return None
            total_bytes += len(body.encode('utf8'))
            captured = _stamp(row.get('captured_at')) or _stamp(row.get('ingested_at'))
            available = _stamp(row.get('available_at')) or captured
            if captured and available:
                available = max(datetime.fromisoformat(captured), datetime.fromisoformat(available)).isoformat()
            if any(at and datetime.fromisoformat(at) > datetime.fromisoformat(as_of) for at in (captured, available)):
                stats['rejected_source_count'] += 1
                return None
            doc = {'source_id': str(ref), 'source_title': str(row.get('title') or '已保存原文')[:400],
                   'body': body, 'body_hash': row['body_hash'], 'url': safe_url(row.get('url')),
                   'published_at': _stamp(row.get('published_at')), 'published_date': row.get('published_date'),
                   'available_at': available, 'acquired_at': captured,
                   'source_name': str(row.get('source_name') or row.get('origin_source') or row.get('source_id') or '')[:200],
                   'bindings': []}
            documents[key] = doc
            return doc

        def add_definition(identifier, title, fields, revision, saved_at):
            saved = _stamp(saved_at)
            if saved and datetime.fromisoformat(saved) > datetime.fromisoformat(as_of):
                gap('future_definition_excluded', '晚于本次读取时点的定义未列入。')
                return
            narrative_ids.add(identifier)
            # Keep the independent personal-fragment layer bound to the exact
            # current definition without changing full-original matching.
            from backend.product.narrative_tracking import FIELDS
            personal = str(identifier).startswith('topic-')
            target = {key: fields.get(key) for key in FIELDS} if personal else fields
            narrative_states[identifier] = {'revision': revision, 'title': title,
                'definition_hash': digest(_pack(target)), 'kind': 'topic' if personal else 'registered',
                'fields': target}
            for field in ('title', 'cause', 'effect', 'condition', 'horizon', 'proposition'):
                body = fields.get(field)
                if isinstance(body, str) and 0 < len(body) <= 2000:
                    definitions.append({'source_id': f'definition:{identifier}:{revision}:{field}',
                        'source_title': '保存的叙事定义 · ' + field, 'body': body, 'body_hash': digest(body),
                        'url': None, 'published_at': None, 'published_date': None,
                        'available_at': _stamp(saved_at), 'acquired_at': _stamp(saved_at), 'source_name': '本地叙事定义',
                        'bindings': [{'narrative_id': identifier, 'narrative_title': title,
                                      'definition_version': revision, 'kind': 'definition', 'spans': []}],
                        'definition_field': field})

        def bind(doc, identifier, title, revision, spans, relation=None):
            binding = {'narrative_id': identifier, 'narrative_title': title,
                       'definition_version': revision, 'kind': 'linked_original',
                       'spans': spans, 'narrative_relation': relation}
            if binding not in doc['bindings']:
                doc['bindings'].append(binding)

        # ProductView.documents is an existing read-only saved-corpus projection.
        try:
            saved = self.product.documents()
            for ref, row in list(saved.items())[:MAX_DOCUMENTS]:
                add_document(ref, row)
            if len(saved) > MAX_DOCUMENTS:
                stats['truncated'] = True
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            gap('saved_material_unavailable', '部分已存材料回读失败，未当作没有公司提及。')

        catalog = getattr(self.product, 'catalog', None)
        if catalog is not None and Path(catalog.path).is_file():
            try:
                with _readonly(catalog.path) as db:
                    records = db.execute('SELECT id,payload FROM records ORDER BY id LIMIT ?', (MAX_NARRATIVES + 1,)).fetchall()
                if len(records) > MAX_NARRATIVES:
                    stats['truncated'] = True
                for record_id, raw in records[:MAX_NARRATIVES]:
                    try:
                        record = json.loads(raw)
                        if record.get('narrative_id') != record_id:
                            raise ValueError('Catalogue identity mismatch')
                        definition, revision = record['definition'], record['version']
                        title = str(definition.get('title') or record_id)[:200]
                        add_definition(record_id, title, definition, revision, record.get('updated_at') or record.get('first_registered_at'))
                        for link in record.get('evidence', []):
                            if link.get('version') != revision:
                                continue
                            candidate = link['candidate']
                            original = catalog.documents.get(candidate['doc_id'])
                            if (not original or candidate.get('body_hash') != original.get('body_hash')
                                    or candidate.get('url') != original.get('url')
                                    or candidate.get('available_at') != original.get('available_at')):
                                raise ValueError('Linked original mismatch')
                            body = original['body']
                            spans = _spans(body, candidate['edge'].get('evidence'))
                            _spans(body, candidate['edge'].get('attribution_evidence'))
                            doc = add_document('corpus:' + candidate['doc_id'], original)
                            if doc is not None:
                                bind(doc, record_id, title, revision, spans, link.get('relation'))
                    except (ValueError, TypeError, KeyError):
                        stats['rejected_source_count'] += 1
                        gap('catalogue_evidence_rejected', '部分档案原文或引用未通过一致性检查，未列作叙事证据。')
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                gap('catalogue_unavailable', '叙事档案未完整回读，不能据此认定未出现。')
        else:
            gap('catalogue_unavailable', '尚无可回读的叙事档案。')

        tracking_path = getattr(self.tracking, 'path', None)
        if tracking_path and Path(tracking_path).is_file():
            try:
                with _readonly(tracking_path) as db:
                    watches = db.execute('SELECT id,payload FROM watches ORDER BY id LIMIT ?', (MAX_NARRATIVES + 1,)).fetchall()
                    if len(watches) > MAX_NARRATIVES:
                        stats['truncated'] = True
                    for watch_id, raw in watches[:MAX_NARRATIVES]:
                        try:
                            watch = json.loads(raw)
                            if watch.get('id') != watch_id:
                                raise ValueError('Watch identity mismatch')
                            title, revision = str(watch.get('title') or watch_id)[:200], watch['revision']
                            add_definition(watch_id, title, watch, revision, watch.get('updated_at') or watch.get('created_at'))
                            row = db.execute('SELECT payload,payload_hash FROM scans WHERE watch_id=? ORDER BY rowid DESC LIMIT 1', (watch_id,)).fetchone()
                            if not row:
                                continue
                            if digest(row[0]) != row[1]:
                                raise ValueError('Frozen scan hash mismatch')
                            scan = json.loads(row[0])
                            if (scan.get('watch_id') != watch_id or scan['definition'].get('id') != watch_id
                                    or scan['definition'].get('revision') != scan.get('definition_revision')):
                                raise ValueError('Scan identity mismatch')
                            current = scan.get('definition_revision') == revision and _pack(scan['definition']) == _pack(watch)
                            reviews = {}
                            for review_raw, in db.execute('SELECT payload FROM reviews WHERE scan_id=? ORDER BY rowid', (scan['id'],)):
                                review = json.loads(review_raw)
                                reviews[review['evidence_id']] = review
                            for entry in scan.get('evidence', []):
                                spans = _spans(entry['body'], entry.get('match_passages'))
                                doc = add_document(entry.get('document_ref') or entry['id'], entry)
                                if doc is None:
                                    continue
                                review = reviews.get(entry['id'])
                                if review and (review.get('body_hash') != entry['body_hash']
                                        or review.get('definition_revision') != scan['definition_revision']
                                        or review.get('watch_id') != watch_id or review.get('scan_id') != scan['id']
                                        or review.get('definition_hash') != digest(_pack(scan['definition']))):
                                    raise ValueError('Review evidence mismatch')
                                if current and review and review.get('relation') in {'same_claim', 'counterargument', 'related_context'}:
                                    bind(doc, watch_id, title, revision, spans, review['relation'])
                        except (ValueError, TypeError, KeyError):
                            stats['rejected_source_count'] += 1
                            gap('personal_scan_rejected', '部分个人观察冻结材料未通过校验；未审材料只作为候选。')
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                gap('personal_tracking_unavailable', '个人观察材料未完整回读，未当作没有讨论。')

        companies, unmatched = [], []
        counters = {kind + '_match_count': 0 for kind in KINDS}
        rows = holdings.get('rows', []) if isinstance(holdings, dict) and holdings.get('status') in {'official_disclosure', 'third_party_disclosure'} else []
        for row in rows[:1000]:
            name, code = row.get('name'), row.get('code')
            pattern = _pattern(name)
            if not pattern or not isinstance(code, str) or not re.fullmatch(r'\d{6}', code):
                continue
            company = {'company_id': 'holding:' + code, 'name': name, 'code': code,
                       'holding_weight_pct_nav': row.get('weight_pct_nav'),
                       'holding_report_period_end': row.get('report_period_end') or holdings.get('report_period_end'),
                       'holding_source_url': safe_url(row.get('source_url') or holdings.get('source_url')),
                       'relation_kind': 'holding', 'matching_basis': 'exact_disclosed_security_name_ascii_boundaries_no_code_search',
                       'identity_status': 'literal_name_match_not_independent_entity_resolution',
                       'narrative_count': 0, 'excerpt_count': 0, 'candidate_excerpt_count': 0, 'matches': []}
            def priority(match):
                return (PRIORITY[match['match_kind']], match.get('narrative_id') or '', match['source_id'], match['match_start'])

            for doc in definitions + list(documents.values()):
                early = list(islice(pattern.finditer(doc['body']), MAX_EXCERPTS_PER_COMPANY_SOURCE + 1))
                if len(early) > MAX_EXCERPTS_PER_COMPANY_SOURCE:
                    stats['snippet_truncated'] = True
                for binding in doc['bindings'] or [{'narrative_id': None, 'narrative_title': None, 'kind': 'candidate_material', 'spans': []}]:
                    strong = []
                    if (binding['kind'] == 'linked_original'
                            and binding.get('narrative_relation') in {'same_claim', 'counterargument'}
                            and binding['spans']):
                        # A late causal-evidence mention must not be displaced
                        # by three earlier background mentions. Iterate only
                        # the already bounded saved body, storing at most 3.
                        strong = list(islice((found for found in pattern.finditer(doc['body'])
                            if any(span['start'] <= found.start() and found.end() <= span['end']
                                   for span in binding['spans'])), MAX_EXCERPTS_PER_COMPANY_SOURCE))
                    positions = {(found.start(), found.end()) for found in strong}
                    occurrences = (strong + [found for found in early
                        if (found.start(), found.end()) not in positions])[:MAX_EXCERPTS_PER_COMPANY_SOURCE]
                    for found in occurrences:
                        start, end = max(0, found.start() - 90), min(len(doc['body']), found.end() + 100)
                        if binding['kind'] == 'definition':
                            kind = 'definition'
                        elif binding['kind'] == 'linked_original':
                            kind = 'linked_evidence' if binding.get('narrative_relation') in {'same_claim', 'counterargument'} and any(span['start'] <= found.start() and found.end() <= span['end'] for span in binding['spans']) else 'linked_source_context'
                        else:
                            kind = 'candidate_material'
                        match = {key: doc.get(key) for key in ('source_id', 'source_title', 'url', 'published_at', 'published_date', 'available_at', 'acquired_at', 'source_name', 'body_hash', 'definition_field')}
                        match.update({key: binding.get(key) for key in ('narrative_id', 'narrative_title', 'definition_version', 'narrative_relation')})
                        match.update(quote=doc['body'][start:end], start=start, end=end,
                                     match_start=found.start(), match_end=found.end(), matched_name=doc['body'][found.start():found.end()],
                                     offset_unit='unicode_code_points', match_kind=kind, scope_label=LABELS[kind],
                                     source_kind='saved_definition' if kind == 'definition' else 'candidate_original' if kind == 'candidate_material' else 'linked_original',
                                     exposure_verified=False, causal_effect_estimated=False, narrative_stance_inferred=False)
                        if len(company['matches']) >= MAX_MATCHES:
                            stats['snippet_truncated'] = True
                            worst = max(company['matches'], key=priority)
                            if priority(match) < priority(worst):
                                company['matches'].remove(worst)
                                company['matches'].append(match)
                        else:
                            company['matches'].append(match)
            company['matches'].sort(key=priority)
            company['narrative_count'] = len({m['narrative_id'] for m in company['matches'] if m.get('narrative_id')})
            company['excerpt_count'] = len(company['matches'])
            company['candidate_excerpt_count'] = sum(m['match_kind'] == 'candidate_material' for m in company['matches'])
            for match in company['matches']:
                counters[match['match_kind'] + '_match_count'] += 1
            (companies if company['matches'] else unmatched).append(company)
        if not rows:
            gap('holdings_unavailable', '缺少这只ETF可展示的披露持仓，不能借用其他ETF的公司进行匹配。')
        gap('verified_supply_chain_missing', '尚无逐家公司核验的上下游关系证据，当前仅匹配披露持仓公司；同文出现不会自动建立供应链关系。')
        if stats['skipped_incomplete_source_count']:
            gap('incomplete_text_excluded', '未取得完整正文的材料未进入全文提及匹配；缺失不代表没有出现。')
        if stats['rejected_source_count']:
            gap('source_integrity_failures', '存在正文、冻结引用或档案一致性未通过的材料，已排除相应证据。')
        if stats['truncated']:
            gap('read_bound_reached', '本次已达到本地读取或展示上限，覆盖不完整。')
        if stats['snippet_truncated']:
            gap('snippet_limit_reached', '片段仅为有界阅读导航：每公司每来源每条叙事关联最多3处、每公司最多100条关联记录；同一片段可关联多个叙事，保留记录数不是全文全部出现次数。')
        summary = {'holding_company_count': len(companies) + len(unmatched),
                   'matched_holding_company_count': len(companies), 'unmatched_holding_company_count': len(unmatched),
                   **counters}
        summary['candidate_match_count'] = summary.pop('candidate_material_match_count')
        return {'schema_version': 'etf-company-mentions-v45.1', 'symbol': symbol,
                'status': 'holdings_unavailable' if not rows else 'matched' if companies else 'no_observed_mentions',
                'scope': {'label': '本地已存叙事定义、已关联完整原文及材料候选；不是全网覆盖或研究指标分母',
                          'as_of': as_of, 'narrative_count': len(narrative_ids),
                          'source_count': len(documents), 'candidate_source_count': sum(not doc['bindings'] for doc in documents.values()),
                          'coverage_complete': False, **stats},
                'summary': summary, 'companies': companies, 'unmatched_companies': unmatched,
                'personal_excerpts': self._personal_excerpts(rows, as_of, narrative_states,
                    holdings.get('report_period_end') if isinstance(holdings, dict) else None),
                'relations': {'status': 'pending_verified_relationships', 'upstream_count': 0, 'downstream_count': 0,
                              'reason': '上下游需有明确方向、公司身份和可核原文的独立关系证据，当前尚未建立。'},
                'gaps': gaps, 'source_requests': 0, 'model_calls': 0, 'catalogue_mutated': False,
                'exposure_verified': False, 'correlation': None, 'forecast_probability': None,
                'interpretation': '出现次数仅用于阅读导航；提及、立场、业务受影响、持仓暴露与收益关联分别核验。'}

    def _personal_excerpts(self, holdings, as_of, narrative_states, report_period_end=None):
        """A separate, bounded personal-note scope; never full-original counts."""
        from backend.product.narrative_tracking import NarrativeTracking
        path = getattr(self.tracking, 'path', None)
        texts, rejected, omitted, gaps, text_bytes = [], 0, 0, [], 0
        truncated = False
        if path and Path(path).is_file():
            try:
                with _readonly(path) as db:
                    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    for table in ('note_links', 'note_attachments'):
                        if table not in tables:
                            continue
                        rows = db.execute(f'SELECT payload,payload_hash,recorded_at,watch_id FROM {table} ORDER BY rowid LIMIT 2001')
                        for index, (raw, payload_hash, recorded_at, watch_id) in enumerate(rows):
                            if index >= 2000:
                                truncated = True; break
                            try:
                                if len(raw.encode('utf8')) > 300_000:
                                    raise ValueError('Personal attachment exceeds frozen bound')
                                seed = NarrativeTracking._project_note_seed((raw, payload_hash, recorded_at))
                                link = json.loads(raw)
                                state = narrative_states.get(watch_id)
                                if state is None or link.get('watch_id') != watch_id or link.get('recorded_at') != recorded_at:
                                    raise ValueError('Personal attachment target mismatch')
                                body = seed['body']
                                note_id, kind = seed.get('note_id'), seed.get('quote_kind')
                                if (not isinstance(note_id, str) or not re.fullmatch(r'note-[a-f0-9]{24}', note_id)
                                        or not isinstance(body, str) or not 1 <= len(body) <= 12000
                                        or digest(body) != seed.get('body_hash')
                                        or seed.get('body_complete') is not False
                                        or seed.get('market_denominator_eligible') is not False
                                        or kind not in {'saved_text_exact', 'user_pasted_unverified', 'user_idea', 'user_hearing_paraphrase'}):
                                    raise ValueError('Personal fragment identity or scope mismatch')
                                if {'saved_excerpt': 'saved_text_exact', 'pasted_excerpt': 'user_pasted_unverified',
                                    'idea': 'user_idea', 'podcast_note': 'user_hearing_paraphrase'}.get(link['note'].get('kind')) != kind:
                                    raise ValueError('Personal fragment quote kind changed')
                                _spans(body, seed.get('match_passages'))
                                if text_bytes + len(body.encode('utf8')) > MAX_TEXT:
                                    truncated = True; break
                                captured, available, confirmed = _stamp(seed.get('captured_at')), _stamp(seed.get('available_at')), _stamp(seed.get('confirmed_at'))
                                if not captured or not available or not confirmed or any(datetime.fromisoformat(at) > datetime.fromisoformat(as_of) for at in (captured, available, confirmed)):
                                    raise ValueError('Personal fragment clocks unavailable or future')
                                target = seed.get('target_definition')
                                if not isinstance(target, dict) or not target:
                                    raise ValueError('Personal fragment lacks frozen definition')
                                # Registered attachments store a hash of the
                                # full catalogue definition, not the projected
                                # tracking fields. Topic origins predate a hash
                                # field, so their frozen target itself is used.
                                bound_hash = seed.get('target_definition_hash')
                                if state['kind'] == 'registered':
                                    if seed.get('target_kind') != 'registered' or not isinstance(bound_hash, str) or not re.fullmatch(r'[a-f0-9]{64}', bound_hash):
                                        raise ValueError('Registered attachment lacks definition identity')
                                else:
                                    projected_hash = digest(_pack(target))
                                    if bound_hash is not None and bound_hash != projected_hash:
                                        raise ValueError('Personal target definition hash changed')
                                    bound_hash = projected_hash
                                revision = seed.get('origin_definition_revision')
                                if type(revision) is not int or revision < 1:
                                    raise ValueError('Personal target version unavailable')
                                current = revision == state['revision'] and bound_hash == state['definition_hash']
                                if state['kind'] == 'registered' and current:
                                    for field in ('title', 'cause', 'effect'):
                                        if field in state['fields'] and target.get(field) != state['fields'][field]:
                                            raise ValueError('Registered attachment projected definition changed')
                                source = seed.get('source') or {}
                                source_hash = source.get('body_hash')
                                if source_hash is not None and (not isinstance(source_hash, str) or not re.fullmatch(r'[a-f0-9]{64}', source_hash)):
                                    raise ValueError('Personal parent source hash unavailable')
                                if kind == 'saved_text_exact':
                                    start, end = seed.get('source_start'), seed.get('source_end')
                                    if type(start) is not int or type(end) is not int or start < 0 or end-start != len(body) or not source_hash:
                                        raise ValueError('Personal saved-excerpt source span changed')
                                texts.append({'source_id': 'note:' + note_id, 'note_id': note_id,
                                    'body': body, 'body_hash': seed['body_hash'],
                                    'source_title': str(seed.get('title') or '已保存线索')[:400],
                                    'source_name': str(seed.get('source_name') or '我的随手记')[:200],
                                    'url': safe_url(source.get('url')), 'published_at': _stamp(source.get('published_at')),
                                    'published_date': source.get('published_date'),
                                    'acquired_at': captured, 'available_at': available, 'confirmed_at': confirmed,
                                    'narrative_id': watch_id, 'narrative_title': state['title'],
                                    'definition_version': revision, 'current_definition_version': state['revision'],
                                    'target_definition_hash': bound_hash, 'current_definition_match': current,
                                    'narrative_relation': seed.get('personal_relationship_tag') if current else None,
                                    'personal_relationship_tag': seed.get('personal_relationship_tag'),
                                    'quote_kind': kind, 'original_source_body_hash': source_hash,
                                    'original_source_body_kind': source.get('body_kind'),
                                    'original_source_feed_kind': source.get('feed_kind'),
                                    'original_source_selection': source.get('selection'),
                                    'original_source_start': seed.get('source_start'), 'original_source_end': seed.get('source_end'),
                                    'original_source_reverified_in_this_view': False})
                                text_bytes += len(body.encode('utf8'))
                            except (ValueError, TypeError, KeyError, IndexError):
                                rejected += 1
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                gaps.append({'reason': 'personal_fragments_unavailable', 'message': '已保存线索片段未完整回读，不能判断是否提及公司。'})
        companies, matched_total = [], 0
        for row in holdings[:1000]:
            pattern, code = _pattern(row.get('name')), row.get('code')
            if pattern is None or not isinstance(code, str) or not re.fullmatch(r'\d{6}', code):
                continue
            matches = []
            for doc in texts:
                found = list(islice(pattern.finditer(doc['body']), MAX_EXCERPTS_PER_COMPANY_SOURCE + 1))
                if len(found) > MAX_EXCERPTS_PER_COMPANY_SOURCE:
                    truncated = True
                for item in found[:MAX_EXCERPTS_PER_COMPANY_SOURCE]:
                    if len(matches) >= MAX_MATCHES:
                        truncated = True; omitted += 1
                        break
                    start, end = max(0, item.start()-90), min(len(doc['body']), item.end()+100)
                    matches.append({key: value for key, value in doc.items() if key != 'body'} | {
                        'quote': doc['body'][start:end], 'start': start, 'end': end,
                        'match_start': item.start(), 'match_end': item.end(), 'matched_name': doc['body'][item.start():item.end()],
                        'offset_unit': 'unicode_code_points', 'match_kind': 'personal_excerpt',
                        'source_kind': 'personal_discovery_seed_not_market_document', 'body_complete': False,
                        'scope_label': '线索片段提及，非完整来源证据', 'market_denominator_eligible': False,
                        'exposure_verified': False, 'causal_effect_estimated': False, 'narrative_stance_inferred': False})
            if matches:
                matched_total += len(matches)
                companies.append({'company_id': 'holding:' + code, 'name': row['name'], 'code': code,
                    'holding_weight_pct_nav': row.get('weight_pct_nav'), 'holding_report_period_end': row.get('report_period_end') or report_period_end,
                    'relation_kind': 'holding', 'narrative_count': len({match['narrative_id'] for match in matches}),
                    'excerpt_count': len(matches), 'candidate_excerpt_count': 0, 'matches': matches})
        if rejected:
            gaps.append({'reason': 'personal_fragment_integrity_failures', 'message': '部分线索片段或定义绑定未通过校验，已排除。'})
        return {'status': 'unavailable' if any(gap['reason']=='personal_fragments_unavailable' for gap in gaps) else 'partial' if rejected or truncated else 'matched' if companies else 'no_observed_mentions', 'companies': companies,
            'scope': {'label': '已加入叙事的个人线索片段；完整来源提及另列', 'as_of': as_of,
                'source_count': len(texts), 'rejected_source_count': rejected, 'truncated': truncated,
                'omitted_matches': omitted, 'coverage_complete': False,
                'original_sources_reverified': False, 'market_denominator_eligible': False},
            'summary': {'matched_holding_company_count': len(companies), 'personal_excerpt_match_count': matched_total,
                'historical_definition_match_count': sum(not match['current_definition_match'] for company in companies for match in company['matches'])},
            'gaps': gaps, 'model_calls': 0, 'source_requests': 0, 'catalogue_mutated': False}
