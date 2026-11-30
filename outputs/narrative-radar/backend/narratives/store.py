"""Local narrative catalogue with exact evidence, optimistic previews and append-only history.

The host owns all writes. Harness receives a frozen read-only projection. Semantic
review is recorded with its actor; it is never represented as human reference gold.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import sqlite3
import uuid

from backend.domain.schemas import parse_aware, QuoteSpan
from backend.text.corpus import digest, eligible_at
from backend.retrieval.store import canonical, tokens

BJC = timezone(timedelta(hours=8))
VERSION = 'narrative-record-v0.1'
READING_STOPWORDS = {'相关','需求','增长','带动','半导','导体','逻辑','与基','与逻',
                    '储与','辑与','求增','体设','备需','明显','市场','公司','行业','持续'}
BOUNDARY = {'A_S_G_enabled': False, 'metric_eligible': False, 'human_gold': False,
            'causal_ETF_effect_estimated': False, 'continuous_collection_enabled': False}


def now_iso():
    return datetime.now(BJC).isoformat(timespec='microseconds')


def text(value, name, limit=1000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{name}: nonempty text, maximum {limit} characters required')
    return value.strip()


class NarrativeStore:
    def __init__(self, path, documents, scope, clock=now_iso):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.documents = json.loads(canonical(documents))
        self.scope = json.loads(canonical(scope))
        self.clock = clock
        for d in self.documents.values():
            if digest(d['body']) != d['body_hash']:
                raise ValueError('Corpus body hash mismatch')
        with self.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS candidates(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    narrative_id TEXT, recorded_at TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, payload TEXT NOT NULL);
            ''')
            expected = {'dataset_id': self.scope['dataset_id'], 'etf': self.scope['etf'],
                        'evidence_as_of': self.scope['as_of'], 'schema_version': VERSION}
            old = db.execute("SELECT payload FROM metadata WHERE key='scope'").fetchone()
            if old and json.loads(old[0]) != expected:
                raise ValueError('Catalogue dataset/ETF/evidence cutoff differs; use a separate catalogue')
            db.execute("INSERT OR IGNORE INTO metadata VALUES ('scope',?)", (canonical(expected),))

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def revision(db):
        return db.execute('SELECT COALESCE(MAX(seq),0) FROM events').fetchone()[0]

    @staticmethod
    def row(db, table, key):
        result = db.execute(f'SELECT payload FROM {table} WHERE id=?', (key,)).fetchone()
        if not result:
            raise ValueError(f'Unknown {table} identity')
        return json.loads(result[0])

    def stamp(self, db):
        now = self.clock()
        current = parse_aware(now)
        last = db.execute('SELECT recorded_at FROM events ORDER BY seq DESC LIMIT 1').fetchone()
        if last and current < parse_aware(last[0]):
            raise ValueError('Host clock moved before the last recorded event')
        return now

    def event(self, db, record, kind, payload, now):
        payload = {**payload, 'evidence_scope': self.scope}
        db.execute('INSERT INTO events(narrative_id,recorded_at,kind,payload) VALUES (?,?,?,?)',
                   (record, now, kind, canonical(payload)))

    def advance(self, documents, scope):
        """Explicit host intake of a later local corpus snapshot for the SAME catalogue.

        Every older original must remain unchanged in the union corpus. Revised
        documents need distinct version IDs. Never rewrite the frozen retrieval
        database or the earlier project's scope files as an intake side effect.
        """
        if scope.get('etf') != self.scope['etf'] or scope.get('benchmark') != self.scope['benchmark']:
            raise ValueError('Cannot change the catalogue ETF or benchmark')
        if parse_aware(scope['as_of']) < parse_aware(self.scope['as_of']):
            raise ValueError('New evidence cutoff must not move backward')
        for key, doc in self.documents.items():
            if key not in documents or canonical(doc) != canonical(documents[key]):
                raise ValueError('Retain every immutable old original; revised text requires a version ID')
        for doc in documents.values():
            if digest(doc['body']) != doc['body_hash']:
                raise ValueError('New corpus body hash mismatch')
        with self.db() as db:
            now = self.stamp(db)
            if parse_aware(scope['as_of']) > parse_aware(now):
                raise ValueError('Intake cannot claim a future evidence cutoff')
            expected = {'dataset_id':scope['dataset_id'],'etf':scope['etf'],
                        'evidence_as_of':scope['as_of'],'schema_version':VERSION}
            previous = self.scope
            self.scope = json.loads(canonical(scope))
            self.event(db,None,'corpus_advanced',{'previous_scope':previous,
                'document_count':len(documents),'old_originals_preserved':True},now)
            db.execute("UPDATE metadata SET payload=? WHERE key='scope'",(canonical(expected),))
        self.documents = json.loads(canonical(documents))
        return {'revision':self.summary()['revision'],'scope':self.scope,
                'document_count':len(documents),'original_retrieval_snapshot_overwritten':False}

    def discover(self, extraction, provenance):
        """Stage compiled model/Codex candidates, preserving source and review identity.

        No inferred relation or purpose/definition/contractual rule is auto-admitted.
        A fresh two-step gate may label these separately before candidate import.
        """
        d = self.documents.get(extraction.get('doc_id'))
        if not d or d['body_hash'] != extraction.get('body_hash') or d['url'] != extraction.get('url'):
            raise ValueError('Extraction does not match the exact original document')
        if not eligible_at(d, self.scope['as_of'])[0]:
            raise ValueError('Document not available within the evidence cutoff')
        provenance = text(provenance, 'extraction provenance', 500)
        if extraction.get('target_etf') != self.scope['etf']:
            raise ValueError('Extraction ETF differs')
        imported = []
        with self.db() as db:
            now = self.stamp(db)
            for edge in extraction.get('causal_edges', []):
                evidence = edge.get('evidence', [])
                if not evidence:
                    raise ValueError('Narrative candidate requires original evidence')
                for span in evidence + edge.get('attribution_evidence', []):
                    QuoteSpan(**span).validate_against(d['body'])
                if len(edge.get('source_chain', [])) > 1 and not edge.get('attribution_evidence'):
                    raise ValueError('Attribution requires a source-introducing quote')
                kind = edge.get('relation_kind', 'unclassified_waiting_review')
                if kind not in {'causal_explanation','cooccurrence','purpose','definition',
                                'evidential_justification','contractual_trigger','unclassified_waiting_review'}:
                    raise ValueError('Unknown relation-kind gate')
                identity = digest(canonical({'doc': d['doc_id'], 'hash': d['body_hash'], 'edge': edge}))
                cid = 'candidate-' + identity[:24]
                if db.execute('SELECT 1 FROM candidates WHERE id=?', (cid,)).fetchone():
                    imported.append(cid)
                    continue
                candidate = {'candidate_id': cid, 'doc_id': d['doc_id'], 'body_hash': d['body_hash'],
                    'title': d['title'], 'url': d['url'], 'published_at': d['published_at'],
                    'available_at': d['available_at'], 'captured_at': d['ingested_at'],
                    'discovered_at': now, 'source_id': d['source_id'], 'origin_source': d['origin_source'],
                    'dedup_hash': d['dedup_hash'], 'edge': edge, 'relation_kind': kind,
                    'extraction_provenance': provenance,
                    'extraction_review': extraction.get('review_status', 'model_candidate'),
                    'status': 'pending_review', **BOUNDARY}
                if d.get('extraction_scope')=='captured_provider_text_development':
                    candidate.update(extraction_scope=d['extraction_scope'],body_complete=False,
                        formal_quote_eligible=False,development_excerpt_allowed=True,
                        captured_at=d['captured_at'],intake_available_at=d['available_at'],
                        coverage_note='仅已采文字字段；图片、外链文章与编辑历史未纳入完整性认证')
                db.execute('INSERT INTO candidates VALUES (?,?)', (cid, canonical(candidate)))
                self.event(db, None, 'candidate_discovered', {'candidate': candidate}, now)
                imported.append(cid)
        return imported

    def summary(self, *, include_history=True):
        record_payload = 'payload' if include_history else "json_remove(payload,'$.source_observations','$.checks')"
        with self.db() as db:
            return {'revision': self.revision(db), 'scope': self.scope,
                'candidates': [json.loads(r[0]) for r in db.execute('SELECT payload FROM candidates ORDER BY id')],
                'records': [json.loads(r[0]) for r in db.execute(f'SELECT {record_payload} FROM records ORDER BY id')],
                **BOUNDARY}

    def preview(self, operation, candidate_id=None, narrative_id=None, definition=None,
                relation='same_claim', reason='', reviewer='', reviewer_kind='user'):
        if operation not in {'register','attach','revise','branch','reject'}:
            raise ValueError('Unknown narrative operation')
        if relation not in {'same_claim','counterargument','related_context'}:
            raise ValueError('Unknown evidence relation')
        if reviewer_kind not in {'user','codex_demo_review'}:
            raise ValueError('Unknown reviewer kind')
        reason, reviewer = text(reason, 'review reason'), text(reviewer, 'reviewer', 100)
        with self.db() as db:
            now = self.stamp(db)
            c = self.row(db, 'candidates', candidate_id) if candidate_id else None
            record = self.row(db, 'records', narrative_id) if narrative_id else None
            if operation in {'register','attach','branch','reject'} and c is None:
                raise ValueError('This operation requires a candidate')
            if operation in {'attach','revise','branch'} and record is None:
                raise ValueError('Existing narrative required')
            if c and c['status'] == 'rejected':
                raise ValueError('Rejected candidate cannot be reused')
            if c and operation != 'reject':
                e = c['edge']
                if (e.get('support_type') != 'explicit' or e.get('decision') in {'context_only','needs_independent_review'}
                    or e.get('mode') not in {'affirmed','conditional','uncertain','negated'}):
                    raise ValueError('Implied or out-of-scope relations require separate review')
                if c['relation_kind'] not in {'causal_explanation','unclassified_waiting_review'}:
                    raise ValueError('Gate classified this as a non-causal relation')
            if operation in {'register','revise','branch'}:
                if not isinstance(definition, dict) or set(definition) != {'title','cause','effect','condition','horizon'}:
                    raise ValueError('Explicit title/cause/effect/condition/horizon definition required')
                definition = {k: text(v, k, 300) for k,v in definition.items()}
            else:
                definition = None
            if operation in {'register','branch'}:
                proposed = 'narrative-' + uuid.uuid4().hex[:16]
                duplicates = [json.loads(r[0])['narrative_id'] for r in db.execute('SELECT payload FROM records')
                              if json.loads(r[0])['definition'] == definition]
                if duplicates:
                    raise ValueError('Identical definition exists; attach evidence to the existing record')
            else:
                proposed = narrative_id
            if record and c and any(x['candidate_id'] == candidate_id for x in record['evidence']):
                raise ValueError('Candidate already linked to this record')
            if operation == 'reject' and c['status'] == 'linked':
                raise ValueError('Linked candidate cannot be rejected retrospectively')
            plan = {'plan_id': 'plan-' + uuid.uuid4().hex[:20], 'status': 'pending',
                    'operation': operation, 'candidate_id': candidate_id, 'narrative_id': narrative_id,
                    'proposed_narrative_id': proposed, 'definition': definition, 'relation': relation,
                    'reason': reason, 'reviewer': reviewer, 'reviewer_kind': reviewer_kind,
                    'expected_revision': self.revision(db), 'created_at': now,
                    'expires_at': (parse_aware(now) + timedelta(minutes=15)).isoformat(),
                    'requires_confirmation': True,
                    'confirmations': ['source_quote','causal_relation','scope_and_conditions','not_verified_ETF_effect'],
                    'candidate': c, 'current_record': record, **BOUNDARY}
            db.execute('INSERT INTO plans VALUES (?,?)', (plan['plan_id'], canonical(plan)))
            return plan

    def confirm(self, plan_id, confirmations):
        with self.db() as db:
            plan = self.row(db, 'plans', plan_id)
            if plan['status'] == 'confirmed':
                return plan['receipt']
            now = self.stamp(db)
            if parse_aware(now) > parse_aware(plan['expires_at']):
                raise ValueError('Preview expired; prepare it again')
            if self.revision(db) != plan['expected_revision']:
                raise ValueError('Catalogue changed; prepare a new preview')
            if set(confirmations) != set(plan['confirmations']):
                raise ValueError('Confirm source, causal relation, scope and ETF-effect boundary')
            op, c = plan['operation'], plan['candidate']
            record = plan['current_record']
            review = {k: plan[k] for k in ('reason','reviewer','reviewer_kind')}
            if op in {'register','branch'}:
                record = {'narrative_id': plan['proposed_narrative_id'], 'definition': plan['definition'],
                    'version': 1, 'episode': 1, 'first_registered_at': now,
                    'earliest_observed_in_panel': {'doc_id': c['doc_id'], 'available_at': c['available_at'],
                                                 'published_at': c['published_at']},
                    'parent_id': plan['narrative_id'] if op == 'branch' else None,
                    'etf': self.scope['etf'], 'etf_link_status': 'candidate_industry_link_not_validated_exposure',
                    'activity_status': 'unknown_without_fixed_panel', 'fact_status': 'not_checked',
                    'prediction_status': 'not_settled', 'coverage_status': 'selected_frozen_documents',
                    'evidence': [], 'checks': [], 'review': review, **BOUNDARY}
            if op in {'register','branch','attach'}:
                if op == 'attach' and plan['relation'] == 'same_claim':
                    # The reviewer confirms semantic compatibility; every attachment keeps
                    # original conditions/targets. We do not infer equivalence from similarity.
                    if c['edge'].get('mode') == 'negated':
                        raise ValueError('Negated relation cannot support the same claim')
                record['evidence'].append({'candidate_id': c['candidate_id'], 'linked_at': now,
                    'version': record['version'], 'relation': plan['relation'], 'review': review,
                    'candidate': c})
                c['status'] = 'linked'
                db.execute('UPDATE candidates SET payload=? WHERE id=?', (canonical(c), c['candidate_id']))
            if op == 'revise':
                record['definition'] = plan['definition']
                record['version'] += 1
                record['review'] = review
            if op == 'reject':
                c['status'] = 'rejected'
                c['review'] = review
                db.execute('UPDATE candidates SET payload=? WHERE id=?', (canonical(c), c['candidate_id']))
                self.event(db, None, 'candidate_rejected', {'candidate': c, 'review': review}, now)
            else:
                record['updated_at'] = now
                db.execute('INSERT OR REPLACE INTO records VALUES (?,?)',
                           (record['narrative_id'], canonical(record)))
                self.event(db, record['narrative_id'], op, {'record': record, 'review': review}, now)
            receipt = {'plan_id': plan_id, 'operation': op, 'narrative_id': plan['proposed_narrative_id'],
                       'recorded_at': now, 'revision': self.revision(db), 'idempotent_receipt': True,
                       'reviewer_kind': plan['reviewer_kind']}
            plan.update(status='confirmed', receipt=receipt)
            db.execute('UPDATE plans SET payload=? WHERE id=?', (canonical(plan), plan_id))
            return receipt

    def check(self, narrative_id):
        """Persist a repeatable check of the existing corpus, not a network refresh.

        First check is a baseline. Same inputs return the old receipt with no new
        event. Ranking suggests reading targets only; semantic links require review.
        """
        with self.db() as db:
            record = self.row(db, 'records', narrative_id)
            linked = {e['candidate_id'] for e in record['evidence']}
            linked_docs = {e['candidate']['doc_id'] for e in record['evidence']}
            drivers = set(tokens(record['definition']['cause'])) - READING_STOPWORDS
            outcomes = set(tokens(record['definition']['effect'])) - READING_STOPWORDS
            keywords = drivers | outcomes
            candidates = [json.loads(r[0]) for r in db.execute('SELECT payload FROM candidates')]
            matches = []
            for d in self.documents.values():
                if d['doc_id'] in linked_docs or not eligible_at(d, self.scope['as_of'])[0]:
                    continue
                doc_tokens = set(tokens(d['title'] + '\n' + d['body']))
                overlap = len(keywords & doc_tokens)
                if drivers & doc_tokens and outcomes & doc_tokens:
                    matches.append({'doc_id': d['doc_id'], 'title': d['title'], 'body_hash': d['body_hash'],
                        'available_at': d['available_at'], 'url': d['url'], 'reading_overlap': overlap,
                        'status': 'reading_candidate_not_same_narrative'})
            matches.sort(key=lambda x: (-x['reading_overlap'], x['doc_id']))
            payload = {'version': record['version'], 'definition': record['definition'],
                'evidence_as_of': self.scope['as_of'], 'dataset_id':self.scope['dataset_id'],
                'linked': sorted(linked), 'documents': matches,
                'pending_candidates': [c['candidate_id'] for c in candidates
                    if c['status'] == 'pending_review' and c['candidate_id'] not in linked
                    and drivers & set(tokens(c['edge']['cause']+c['edge']['effect']))
                    and outcomes & set(tokens(c['edge']['cause']+c['edge']['effect']))]}
            fp = digest(canonical(payload))
            if record['checks'] and record['checks'][-1]['input_fingerprint'] == fp:
                return {**record['checks'][-1], 'reused': True}
            now = self.stamp(db)
            prior = record['checks'][-1] if record['checks'] else None
            previous = set(prior['pending_candidates']) if prior else set()
            receipt = {'check_id': 'check-' + uuid.uuid4().hex[:16], 'checked_at': now,
                'input_fingerprint': fp, 'evidence_as_of': self.scope['as_of'],
                'baseline': prior is None, 'reused': False,
                'pending_candidates': payload['pending_candidates'],
                'new_pending_candidates': sorted(set(payload['pending_candidates']) - previous) if prior else [],
                'reading_candidates': matches[:10], 'reading_candidate_count': len(matches),
                'coverage_status': 'selected_frozen_documents_not_daily_panel',
                'source_access': 'existing_corpus_only_no_external_refresh',
                'activity_status': 'unknown_without_fixed_panel',
                'notify': bool(prior and set(payload['pending_candidates']) - previous), **BOUNDARY}
            record['checks'].append(receipt)
            record['updated_at'] = now
            db.execute('UPDATE records SET payload=? WHERE id=?', (canonical(record), narrative_id))
            self.event(db, narrative_id, 'tracking_check', {'record': record, 'check': receipt}, now)
            return receipt

    def annotate_source(self, narrative_id, candidate_id, definition_version, target_hash,
                        expected_revision, position, evidence, reason, reviewer,
                        reviewer_kind='user'):
        """Append a scoped author-position review, separate from linking and affect.

        Position is toward this exact conditional proposition. Quote verification
        is mechanical; the reviewer owns semantics. Never a latent-belief label.
        """
        if position not in {'accept','reject','withhold_judgment','no_expressed_position','undetermined'}:
            raise ValueError('Unknown proposition position')
        if reviewer_kind not in {'user','codex_demo_review'}:
            raise ValueError('Unknown reviewer kind')
        reason, reviewer = text(reason, 'review reason'), text(reviewer, 'reviewer', 100)
        if not isinstance(evidence, list) or not 1 <= len(evidence) <= 8:
            raise ValueError('One to eight original quote spans required')
        with self.db() as db:
            record = self.row(db, 'records', narrative_id)
            if (type(definition_version) is not int or definition_version != record['version']
                    or target_hash != digest(canonical(record['definition']))):
                raise ValueError('Proposition definition changed; review the new target')
            link = next((e for e in record['evidence'] if e['candidate_id'] == candidate_id
                         and e['version'] == definition_version and e['relation'] != 'related_context'), None)
            if not link:
                raise ValueError('Current explanation evidence required')
            candidate = link['candidate']
            doc = self.documents[candidate['doc_id']]
            if doc['body_hash'] != candidate['body_hash']:
                raise ValueError('Original evidence changed')
            for span in evidence:
                if (not isinstance(span, dict) or type(span.get('start')) is not int
                        or type(span.get('end')) is not int or not isinstance(span.get('quote'), str)):
                    raise ValueError('Exact original text and integer quote offsets required')
                QuoteSpan(**span).validate_against(doc['body'])
            # Validation returns no new semantic label; retain exact normalized fields.
            spans = [dict(quote=s['quote'], start=s['start'], end=s['end']) for s in evidence]
            payload = {'candidate_id': candidate_id, 'doc_id': doc['doc_id'], 'body_hash': doc['body_hash'],
                       'definition_version': definition_version, 'target': record['definition'],
                       'target_hash': target_hash, 'target_type': 'conditional_causal_proposition',
                       'subject_role': 'document_author', 'position_scope': 'selected_original_passages',
                       'method_basis_id': 'source-attribution-proposition-stance-v0.2-project-adaptation',
                       'position': position, 'evidence': spans, 'reason': reason, 'reviewer': reviewer,
                       'reviewer_kind': reviewer_kind, 'human_gold': False,
                       'latent_belief_inferred': False, 'metric_eligible': False}
            fingerprint = digest(canonical(payload))
            for prior in record.get('source_observations', []):
                if prior['input_fingerprint'] == fingerprint:
                    return {'annotation_id': prior['annotation_id'], 'recorded_at': prior['recorded_at'],
                            'revision': self.revision(db), 'reused': True}
            if type(expected_revision) is not int or expected_revision != self.revision(db):
                raise ValueError('Catalogue changed; refresh before saving source review')
            now = self.stamp(db)
            payload.update(annotation_id='source-review-' + uuid.uuid4().hex[:16],
                           recorded_at=now, input_fingerprint=fingerprint)
            record.setdefault('source_observations', []).append(payload)
            record['updated_at'] = now
            db.execute('UPDATE records SET payload=? WHERE id=?', (canonical(record), narrative_id))
            self.event(db, narrative_id, 'source_observation_review', {'record': record, 'review': payload}, now)
            return {'annotation_id': payload['annotation_id'], 'recorded_at': now,
                    'revision': self.revision(db), 'reused': False}

    def tracking_record(self, narrative_id, expected_revision):
        """Read current evidence and operation dates without replaying archive payloads."""
        cutoff = self.clock()
        instant = parse_aware(cutoff)
        with self.db() as db:
            if self.revision(db) != expected_revision:
                raise ValueError('已建档叙事读取期间发生变化，请重开')
            timeline = []
            version = 0
            for seq, recorded, kind in db.execute(
                'SELECT seq,recorded_at,kind FROM events WHERE narrative_id=? ORDER BY seq', (narrative_id,)):
                if parse_aware(recorded) > instant:
                    continue
                if kind in {'register', 'branch', 'revise'}:
                    version += 1
                timeline.append({'seq': seq, 'recorded_at': recorded, 'kind': kind, 'version': version})
            if not timeline:
                raise ValueError('Narrative was not registered by the catalogue cutoff')
            payload, = db.execute(
                """SELECT json_remove(json_extract(payload,'$.record'),'$.source_observations','$.checks')
                   FROM events WHERE seq=?""", (timeline[-1]['seq'],)).fetchone()
            record = json.loads(payload)
        self._validate_record_evidence(record, self.scope['as_of'])
        return {'record': record, 'timeline': timeline, 'catalog_as_of': cutoff, 'evidence_as_of': self.scope['as_of']}

    def _validate_record_evidence(self, record, evidence_as_of):
        for e in record['evidence']:
            candidate = e['candidate']
            doc = self.documents.get(candidate['doc_id'])
            if (not doc or not eligible_at(doc, evidence_as_of)[0]
                or candidate['body_hash'] != doc['body_hash'] or candidate['url'] != doc['url']
                or candidate['available_at'] != doc['available_at']):
                raise ValueError('Catalogue original version, provenance or evidence cutoff changed')
            for span in candidate['edge']['evidence'] + candidate['edge'].get('attribution_evidence',[]):
                QuoteSpan(**span).validate_against(doc['body'])

    def frozen(self, narrative_id, catalog_as_of=None):
        """Project only catalogue events known at the separate catalogue cutoff."""
        cutoff = catalog_as_of or self.clock()
        parse_aware(cutoff)
        with self.db() as db:
            events = []
            for seq, recorded, kind, raw in db.execute(
                'SELECT seq,recorded_at,kind,payload FROM events WHERE narrative_id=? ORDER BY seq', (narrative_id,)):
                if parse_aware(recorded) <= parse_aware(cutoff):
                    events.append({'seq': seq, 'recorded_at': recorded, 'kind': kind, 'payload': json.loads(raw)})
            if not events:
                raise ValueError('Narrative was not registered by the catalogue cutoff')
            record = events[-1]['payload']['record']
            evidence_scope = events[-1]['payload'].get('evidence_scope',self.scope) if catalog_as_of else self.scope
        self._validate_record_evidence(record, evidence_scope['as_of'])
        reviews = {review['annotation_id']: review for review in record.get('source_observations', [])}
        for review in reviews.values():
            doc = self.documents.get(review['doc_id'])
            if (not doc or review['body_hash'] != doc['body_hash']
                    or not eligible_at(doc, evidence_scope['as_of'])[0]
                    or review['target_hash'] != digest(canonical(review['target']))):
                raise ValueError('Source review original or target changed')
            for span in review['evidence']:
                QuoteSpan(**span).validate_against(doc['body'])
        for event in events:
            if event['kind'] == 'source_observation_review':
                review = event['payload']['review']
                if reviews.get(review['annotation_id']) != review:
                    raise ValueError('Archive review differs from the saved source review')
        timeline = [{'seq': e['seq'], 'recorded_at': e['recorded_at'], 'kind': e['kind'],
            'version': e['payload']['record']['version'], 'definition': e['payload']['record']['definition'],
            'review': e['payload'].get('review'), 'check': e['payload'].get('check')} for e in events]
        result = {'schema_version': VERSION, 'narrative_id': narrative_id, 'record': record,
            'timeline': timeline, 'catalog_as_of': cutoff, 'evidence_as_of': evidence_scope['as_of'],
            'dataset_id': evidence_scope['dataset_id'], 'etf': self.scope['etf'], **BOUNDARY}
        result['snapshot_id'] = digest(canonical(result))
        return result
