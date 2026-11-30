"""Personal narrative hypotheses, frozen saved-text scans and evidence graphs.

This service reads captured material only. A literal match, an identical body,
an account reference, a user review and a verified narrative are distinct facts.
It never calls a collector/model or modifies the research catalogue.
"""
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from backend.product.etf_alignment import _daily_points, _intraday_points
from backend.product.etf_onboarding import safe_url, stamp
from backend.product.provenance import recover

CN = timezone(timedelta(hours=8))
RELATIONS = {"same_claim", "counterargument", "related_context", "undetermined"}
FIELDS = {"title", "proposition", "term_groups", "cause", "effect", "symbols", "reason"}
MAX_DOCUMENTS = 1500
MAX_SCAN_BYTES = 20_000_000


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(value.encode("utf8")).hexdigest()


def text(value, name, minimum=1, maximum=500):
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum or any(ord(c) < 32 and c not in "\n\t" for c in value):
        raise ValueError(name + "需要有界文字")
    return value.strip()


def pattern(term):
    # ASCII tokens such as AI must not match the middle of 'said'. Chinese
    # terms retain literal substring matching; this is recall, not NLP coding.
    escaped = re.escape(term)
    left = r"(?<![A-Za-z0-9_])" if term[0].isascii() and term[0].isalnum() else ""
    right = r"(?![A-Za-z0-9_])" if term[-1].isascii() and term[-1].isalnum() else ""
    return re.compile(left + escaped + right, re.I)


def match_passages(body, term_groups):
    passages = []
    for group, terms in enumerate(term_groups):
        matches = [(m.start(), m.end(), term) for term in terms for m in pattern(term).finditer(body)]
        if not matches:
            return []
        first, last, term = min(matches)
        start, end = max(0, first - 70), min(len(body), last + 90)
        passages.append({"group": group, "term": term, "quote": body[start:end], "start": start, "end": end})
    return passages


def public_evidence(row):
    return {k: v for k, v in row.items() if k not in {"body", "_original_doc", "_topic_identity"}}


def publication_day(entry):
    if entry.get('chronology_status') == 'publication_after_capture':
        return None
    if entry.get('published_at'):
        return datetime.fromisoformat(entry['published_at'].replace('Z', '+00:00')).astimezone(CN).date().isoformat()
    value = entry.get('published_date')
    try:
        if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            return None
        day = date.fromisoformat(value)
        if entry.get('captured_at') and day > datetime.fromisoformat(entry['captured_at'].replace('Z', '+00:00')).astimezone(CN).date():
            return None
        return day.isoformat()
    except ValueError:
        return None


def publication_problem_keys(entries):
    groups = defaultdict(list)
    for e in entries:
        groups[e.get("source_document_key") or e["document_ref"]].append(e)
    issues = {}
    for key, versions in groups.items():
        stamps = {datetime.fromisoformat(e["published_at"].replace("Z", "+00:00")) for e in versions if e["published_at"]}
        if len(stamps) > 1:
            issues[key] = "conflicting_reported_publication_versions"
        elif any(e.get("chronology_status") == "publication_after_capture" for e in versions):
            issues[key] = "publication_after_capture"
        elif any(not e["published_at"] for e in versions):
            issues[key] = "publication_unknown_in_some_saved_versions"
    return issues


def normalized_document(row, ref, scope, source_snapshot=None):
    body = row.get("body")
    if not isinstance(body, str) or not body or len(body) > 200_000:
        return None
    if digest(body) != row.get("body_hash"):
        raise ValueError("已保存正文哈希变化，不能进入追踪快照")
    published, captured, available = stamp(row.get("published_at")), stamp(row.get("captured_at")), stamp(row.get("available_at"))
    reported_availability_basis = row.get("availability_basis")
    basis = (reported_availability_basis[:400] if isinstance(reported_availability_basis, str) and reported_availability_basis else "recorded_project_availability") if available else "capture_time_only_not_prior_public_availability" if captured else "unknown"
    if not available:
        available = captured
    allowed = {key: row.get(key) for key in ("title", "platform", "source_name", "body_complete", "collection_revision", "collection_source_id", "collection_source_label", "collection_source_tags", "source_kind", "engagement", "heat_observed_at", "edited_at", "publication_basis", "time_precision", "published_date", "published_at_reported", "raw_sha256")}
    if not re.fullmatch(r"[a-f0-9]{64}", str(allowed.get("raw_sha256"))):
        allowed["raw_sha256"] = None
    identity = row.get("source_identity")
    original_id = row.get("doc_id") or row.get("document_id") or ref
    # Only explicit normalized provider identities are used. A URL with a
    # number is not turned into a post identity or a reference relationship.
    if not identity and isinstance(original_id, str):
        found = re.fullmatch(r"(?:corpus:)?(?:x|xueqiu|weibo|em):([1-9]\d+)(?:@version-[\w-]+)?", original_id)
        identity = found[1] if found else None
    source_key = str(allowed["platform"]) + ":" + str(identity) if identity else safe_url(row.get("url")) or ref.split("@version-")[0]
    chronology = "publication_after_capture" if published and captured and datetime.fromisoformat(published.replace("Z", "+00:00")) > datetime.fromisoformat(captured.replace("Z", "+00:00")) else "no_observed_timestamp_contradiction"
    return {**allowed, "title": row.get("title") or body[:65], "document_ref": ref,
            "doc_id": row.get("doc_id") or row.get("document_id") or ref, "scope": scope,
            "body": body, "body_hash": digest(body), "url": safe_url(row.get("url")), "source_document_key": source_key,
            "published_at": published, "captured_at": captured, "available_at": available,
            "availability_basis": basis, "source_snapshot": source_snapshot, "chronology_status": chronology,
            "semantic_status": "literal_match_pending_review", "metric_eligible": False,
            "narrative_accepted": False, "ETF_exposure_verified": False}


class NarrativeTracking:
    def __init__(self, root, view, onboarding, monitor, research, registry=None, path=None, clock=None):
        self.root = Path(root).resolve()
        self.product, self.onboarding, self.monitor, self.research, self.registry = view, onboarding, monitor, research, registry
        self.path = Path(path).resolve() if path else self.root / ".private-social" / "narrative-tracking" / "tracking.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock or (lambda: datetime.now(CN).isoformat())
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS watches(id TEXT PRIMARY KEY, revision INTEGER NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS definitions(watch_id TEXT, revision INTEGER, recorded_at TEXT, payload TEXT,
                    PRIMARY KEY(watch_id,revision));
                CREATE TABLE IF NOT EXISTS scans(id TEXT PRIMARY KEY, watch_id TEXT, definition_revision INTEGER,
                    recorded_at TEXT, payload TEXT, payload_hash TEXT);
                CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY, watch_id TEXT, scan_id TEXT, evidence_id TEXT,
                    recorded_at TEXT, payload TEXT);
                CREATE TABLE IF NOT EXISTS note_links(origin_key TEXT PRIMARY KEY, watch_id TEXT UNIQUE NOT NULL,
                    recorded_at TEXT NOT NULL, payload TEXT NOT NULL, payload_hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS note_attachments(origin_key TEXT PRIMARY KEY, watch_id TEXT NOT NULL,
                    recorded_at TEXT NOT NULL, payload TEXT NOT NULL, payload_hash TEXT NOT NULL);
                CREATE TRIGGER IF NOT EXISTS definitions_no_update BEFORE UPDATE ON definitions BEGIN SELECT RAISE(ABORT,'Immutable definition'); END;
                CREATE TRIGGER IF NOT EXISTS definitions_no_delete BEFORE DELETE ON definitions BEGIN SELECT RAISE(ABORT,'Immutable definition'); END;
                CREATE TRIGGER IF NOT EXISTS scans_no_update BEFORE UPDATE ON scans BEGIN SELECT RAISE(ABORT,'Immutable scan'); END;
                CREATE TRIGGER IF NOT EXISTS scans_no_delete BEFORE DELETE ON scans BEGIN SELECT RAISE(ABORT,'Immutable scan'); END;
                CREATE TRIGGER IF NOT EXISTS reviews_no_update BEFORE UPDATE ON reviews BEGIN SELECT RAISE(ABORT,'Immutable review'); END;
                CREATE TRIGGER IF NOT EXISTS reviews_no_delete BEFORE DELETE ON reviews BEGIN SELECT RAISE(ABORT,'Immutable review'); END;
                CREATE TRIGGER IF NOT EXISTS note_links_no_update BEFORE UPDATE ON note_links BEGIN SELECT RAISE(ABORT,'Immutable note link'); END;
                CREATE TRIGGER IF NOT EXISTS note_links_no_delete BEFORE DELETE ON note_links BEGIN SELECT RAISE(ABORT,'Immutable note link'); END;
                CREATE TRIGGER IF NOT EXISTS note_attachments_no_update BEFORE UPDATE ON note_attachments BEGIN SELECT RAISE(ABORT,'Immutable note attachment'); END;
                CREATE TRIGGER IF NOT EXISTS note_attachments_no_delete BEFORE DELETE ON note_attachments BEGIN SELECT RAISE(ABORT,'Immutable note attachment'); END;
            """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def now(self):
        value = self.clock()
        value = value.isoformat() if isinstance(value, datetime) else value
        if not stamp(value):
            raise ValueError("追踪操作需要带时区的时间")
        return value

    def _watchlist(self):
        return self.monitor.state().get("watchlist", [])

    def _validate(self, values):
        if set(values) != FIELDS:
            raise ValueError("需要完整的叙事观察定义")
        result = {"title": text(values["title"], "标题", maximum=120),
                  "proposition": text(values["proposition"], "命题", maximum=1000),
                  "cause": text(values["cause"], "原因假说", minimum=0, maximum=300),
                  "effect": text(values["effect"], "结果假说", minimum=0, maximum=300),
                  "reason": text(values["reason"], "观察理由", minimum=0, maximum=500)}
        groups = values["term_groups"]
        if not isinstance(groups, list) or not 1 <= len(groups) <= 4:
            raise ValueError("需要1至4组召回词；组间AND、组内OR")
        result["term_groups"] = []
        for terms in groups:
            if not isinstance(terms, list) or not 1 <= len(terms) <= 12:
                raise ValueError("每组需要1至12个召回词")
            clean = [text(v, "召回词", maximum=40) for v in terms]
            if any(re.search(r"[\r\n\t:/\\<>]", v) for v in clean) or len({v.casefold() for v in clean}) != len(clean):
                raise ValueError("召回词须为不重复的文字，不是网址或查询指令")
            result["term_groups"].append(clean)
        symbols = values["symbols"]
        if not isinstance(symbols, list) or len(symbols) > 8 or any(not isinstance(s, str) for s in symbols) or len(set(symbols)) != len(symbols):
            raise ValueError("需要有界且不重复的自选ETF列表")
        admitted = {r["symbol"] for r in self._watchlist()}
        if any(s not in admitted for s in symbols):
            raise ValueError("只能关联已加入自选的ETF")
        result["symbols"] = symbols
        return result

    def _personal(self, db, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r"topic-[a-f0-9]{24}", identifier):
            raise ValueError("个人观察身份不合法")
        row = db.execute("SELECT payload FROM watches WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise ValueError("没有这个个人叙事观察")
        return json.loads(row[0])

    def _registered(self, identifier, summary=None):
        if summary is None:
            summary = self.product.catalog.summary(include_history=False)
        record = next((r for r in summary["records"] if r["narrative_id"] == identifier), None)
        if not record:
            raise ValueError("没有这个叙事档案")
        definition = record["definition"]
        current_hash = digest(pack(definition))
        observation_links = []
        for watched in self._watchlist():
            symbol = watched["symbol"]
            for link in self.research.links(symbol, summary):
                if (link.get("narrative_id") == identifier and link.get("definition_version") == record["version"]
                        and link.get("definition_hash") == current_hash
                        and link.get("status") == "hypothesis_pending_exposure_review"
                        and link.get("relationship") == "user_observation_hypothesis"):
                    observation_links.append({k: link.get(k) for k in ("id", "symbol", "narrative_id", "definition_version", "definition_hash",
                                                                        "catalogue_revision", "reason", "recorded_at", "relationship", "status")}
                                             | {"exposure_verified": False, "causal_effect_estimated": False, "eligible_for_forecast": False})
        return {"id": identifier, "kind": "registered", "title": definition["title"],
                "proposition": definition.get("cause", "") + " → " + definition.get("effect", ""),
                "cause": definition.get("cause", ""), "effect": definition.get("effect", ""),
                "term_groups": [], "symbols": list(dict.fromkeys(link["symbol"] for link in observation_links)),
                "observation_links": observation_links, "reason": "已建档开发叙事；以既有精确原文关联及版本一致的ETF观察假说为准",
                "revision": record["version"], "catalogue_revision": summary["revision"], "definition_hash": current_hash,
                "created_at": record.get("first_registered_at"), "updated_at": record.get("updated_at"),
                "condition": definition.get("condition"), "horizon": definition.get("horizon"),
                "review_scope": "existing_development_catalogue_confirmation_not_independent_gold",
                "status": "registered_development_dossier", "human_gold": False}

    def list(self):
        with self.db() as db:
            personal = [json.loads(row[0]) for row in db.execute("SELECT payload FROM watches ORDER BY rowid DESC")]
        summary = self.product.catalog.summary(include_history=False)
        registered = [self._registered(r["narrative_id"], summary) for r in summary["records"]]
        return {"items": personal + registered, "watchlist": self._watchlist(), "model_calls": 0,
                "collection_started": False, "catalogue_mutated": False}

    def listing(self):
        return self.list()

    def get_watch(self, identifier):
        if isinstance(identifier, str) and not identifier.startswith("topic-"):
            return self._registered(identifier)
        with self.db() as db:
            return self._personal(db, identifier)

    def create(self, title, proposition, term_groups, cause, effect, symbols, reason):
        values = self._validate(dict(title=title, proposition=proposition, term_groups=term_groups, cause=cause, effect=effect, symbols=symbols, reason=reason))
        at = self.now()
        watch = {**values, "id": "topic-" + uuid4().hex[:24], "kind": "topic", "revision": 1,
                 "created_at": at, "updated_at": at, "status": "user_hypothesis_pending_semantic_review",
                 "human_gold": False, "exposure_verified": False, "eligible_for_forecast": False}
        with self.db() as db:
            if db.execute("SELECT COUNT(*) FROM watches").fetchone()[0] >= 32:
                raise ValueError("首版最多保存32个个人观察")
            db.execute("INSERT INTO watches VALUES(?,?,?)", (watch["id"], 1, pack(watch)))
            db.execute("INSERT INTO definitions VALUES(?,?,?,?)", (watch["id"], 1, at, pack(watch)))
        return {"watch": watch, "model_calls": 0, "collection_started": False}

    def _note_link_payload(self, values, note, extraction, candidate, confirmation_key, candidate_review=None):
        values = self._validate(values)
        if not isinstance(note, dict) or not isinstance(extraction, dict) or not isinstance(candidate, dict):
            raise ValueError("需要冻结随记与提取结果")
        if not re.fullmatch(r"note-[a-f0-9]{24}", str(note.get("id"))) or not re.fullmatch(r"extract-[a-f0-9]{24}", str(extraction.get("id"))):
            raise ValueError("随记或提取身份不合法")
        self._validated_personal_note(note)
        body = note.get("text")
        if not isinstance(body, str) or not 1 <= len(body) <= 12000 or digest(body) != note.get("note_hash"):
            raise ValueError("随记文字哈希变化")
        if extraction.get("note_id") != note["id"] or extraction.get("note_hash") != note["note_hash"]:
            raise ValueError("提取结果不属于这份随记")
        # Validate both model original and optional human revision independently.
        # A revised candidate need not equal the model candidate, but its exact
        # quote and origin must remain bound to that immutable model record.
        from backend.product.narrative_notes import ANSWER_FIELDS, NarrativeNotes
        original = NarrativeNotes.validate_answer(note, {key: extraction[key] for key in ANSWER_FIELDS})
        if candidate_review is None:
            matches = [i for i, row in enumerate(original["candidates"]) if row == candidate]
            if len(matches) != 1:
                raise ValueError("需要唯一的冻结叙事候选")
            index = matches[0]
        else:
            r = candidate_review
            if (not isinstance(r, dict) or not re.fullmatch(r"candidate-review-[a-f0-9]{24}", str(r.get("id")))
                    or type(r.get("revision")) is not int or r["revision"] < 1 or r.get("status") != "accepted"
                    or r.get("note_id") != note["id"] or r.get("note_hash") != note["note_hash"]
                    or r.get("extraction_id") != extraction["id"] or type(r.get("candidate_index")) is not int
                    or not 0 <= r["candidate_index"] < len(original["candidates"])
                    or not stamp(r.get("created_at")) or r.get("human_gold") is not False
                    or r.get("market_denominator_eligible") is not False):
                raise ValueError("人工候选复核身份或确认状态不合法")
            index = r["candidate_index"]
            model_candidate = original["candidates"][index]
            validated = NarrativeNotes.validate_answer(note, {"note_id": note["id"], "note_hash": note["note_hash"],
                                                             "candidates": [r.get("candidate")], "limitations": []})["candidates"][0]
            if (validated != candidate or r["candidate"] != candidate
                    or r.get("original_candidate_hash") != digest(pack(model_candidate))
                    or any(candidate[key] != model_candidate[key] for key in ("quote", "start", "end"))):
                raise ValueError("人工修订必须绑定原候选与冻结原句")
        start, end, quote = candidate.get("start"), candidate.get("end"), candidate.get("quote")
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(body) or body[start:end] != quote:
            raise ValueError("叙事引用不匹配随记原文位置")
        if any(values.get(k) != candidate.get(k) for k in ("title", "proposition", "cause", "effect", "term_groups")):
            raise ValueError("确认设定必须对应冻结候选；确认后可另存观察新版本")
        if not stamp(note.get("created_at")) or not stamp(extraction.get("created_at")):
            raise ValueError("随记与提取需要可定位的记录时间")
        if note.get("quote_kind") not in {"saved_text_exact", "user_pasted_unverified", "user_idea", "user_hearing_paraphrase"}:
            raise ValueError("需要区分原文摘录、想法与收听转述")
        confirmation_key = text(confirmation_key, "确认身份", maximum=180)
        origin = digest(pack([note["id"], extraction["id"], index]))
        at = self.now()
        clocks = [note["created_at"], extraction["created_at"]] + ([candidate_review["created_at"]] if candidate_review else [])
        if any(datetime.fromisoformat(value.replace("Z", "+00:00")) > datetime.fromisoformat(at.replace("Z", "+00:00")) for value in clocks):
            raise ValueError("不能确认未来记录的随记或提取")
        payload = {"origin_key": origin, "note": note, "extraction": extraction, "candidate": candidate,
                   "candidate_index": index, "confirmation_key": confirmation_key,
                   "note_id": note["id"], "extraction_id": extraction["id"], "recorded_at": at,
                   "initial_definition": values, "relationship": "user_confirmed_model_candidate",
                   "human_gold": False, "market_denominator_eligible": False}
        if candidate_review is not None:
            payload["candidate_review"] = candidate_review
        return payload

    @staticmethod
    def _same_note_binding(saved, payload):
        return all(saved.get(k) == payload.get(k) for k in (
            "note", "extraction", "candidate", "initial_definition", "candidate_review",
            "personal_relationship_tag", "personal_relationship_reason"))

    @staticmethod
    def _origin_row(db, origin):
        return db.execute("SELECT payload,payload_hash,watch_id FROM note_links WHERE origin_key=? UNION ALL "
                          "SELECT payload,payload_hash,watch_id FROM note_attachments WHERE origin_key=?", (origin, origin)).fetchone()

    @staticmethod
    def _note_origin_row(db, note_id):
        # All payloads are canonical compact JSON. Match the exact quoted ID
        # first, so a different extraction cannot bypass note-level idempotency
        # when tracking committed but the notes confirmation receipt failed.
        needle = '"note_id":' + pack(note_id)
        rows = db.execute("SELECT payload,payload_hash,watch_id FROM note_links WHERE instr(payload,?)>0 UNION ALL "
                          "SELECT payload,payload_hash,watch_id FROM note_attachments WHERE instr(payload,?)>0", (needle, needle)).fetchall()
        if len(rows) > 1:
            raise ValueError("同一随记存在多个已提交关联，请先核对历史回执")
        return rows[0] if rows else None

    def note_origin(self, note_id):
        """Recover a committed binding after a notes-DB receipt failure.

        The immutable origin is deliberately not rewritten by a later review.
        This is a local receipt read, with no catalogue/model side effects.
        """
        if not isinstance(note_id, str) or not re.fullmatch(r"note-[a-f0-9]{24}", note_id):
            raise ValueError("需要准确随记身份")
        with self.db() as db:
            row = self._note_origin_row(db, note_id)
            if row is None:
                return None
            seed = self._project_note_seed(row)
            payload = json.loads(row[0])
            return {**self._origin_summary(payload), "evidence_id": seed["id"],
                    "review_id": (payload.get("candidate_review") or {}).get("id")}

    def create_from_note(self, values, note, extraction, candidate, confirmation_key, candidate_review=None):
        """Atomically confirm one frozen candidate as a new personal watch."""
        payload = self._note_link_payload(values, note, extraction, candidate, confirmation_key, candidate_review)
        values, origin, at = payload["initial_definition"], payload["origin_key"], payload["recorded_at"]
        with self.db() as db:
            committed = self._note_origin_row(db, note["id"])
            if committed and json.loads(committed[0]).get("origin_key") != origin:
                self._project_note_seed(committed)
                raise ValueError("这份随记已提交其他候选关联，请恢复原确认回执")
            existing = self._origin_row(db, origin)
            if existing:
                if digest(existing[0]) != existing[1]:
                    raise ValueError("冻结随记关联哈希变化")
                saved = json.loads(existing[0])
                if saved["relationship"] != "user_confirmed_model_candidate" or not self._same_note_binding(saved, payload):
                    raise ValueError("同一随记关联的确认内容变化")
                watch = self._personal(db, existing[2])
                return {"watch": watch, "origin_link": self._origin_summary(saved), "already_confirmed": True,
                        "model_calls": 0, "collection_started": False, "catalogue_mutated": False}
            if db.execute("SELECT COUNT(*) FROM watches").fetchone()[0] >= 32:
                raise ValueError("首版最多保存32个个人观察")
            watch = {**values, "id": "topic-" + uuid4().hex[:24], "kind": "topic", "revision": 1,
                     "created_at": at, "updated_at": at, "status": "user_confirmed_model_candidate_pending_source_review",
                     "human_gold": False, "exposure_verified": False, "eligible_for_forecast": False,
                     "origin_summary": self._origin_summary(payload)}
            payload["watch_id"] = watch["id"]
            payload["bound_revision"] = 1
            watch["origin_summary"] = self._origin_summary(payload)
            raw = pack(payload)
            if len(raw.encode("utf8")) > 300_000:
                raise ValueError("冻结随记关联超过保存边界")
            db.execute("INSERT INTO watches VALUES(?,?,?)", (watch["id"], 1, pack(watch)))
            db.execute("INSERT INTO definitions VALUES(?,?,?,?)", (watch["id"], 1, at, pack(watch)))
            db.execute("INSERT INTO note_links VALUES(?,?,?,?,?)", (origin, watch["id"], at, raw, digest(raw)))
        return {"watch": watch, "origin_link": self._origin_summary(payload), "already_confirmed": False,
                "model_calls": 0, "collection_started": False, "catalogue_mutated": False}

    def attach_from_note(self, values, note, extraction, candidate, confirmation_key, watch_id, expected_revision,
                         candidate_review=None, relationship_tag=None, relationship_reason=None, expected_definition_hash=None):
        """Attach a personally selected candidate without changing its target.

        The attachment is a user suggested relationship, not independent
        semantic coding or proof that the current watch is expressed.
        """
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("关联需要准确的目标定义版本")
        if not isinstance(watch_id, str) or not 1 <= len(watch_id) <= 150:
            raise ValueError("关联需要准确的目标叙事身份")
        payload = self._note_link_payload(values, note, extraction, candidate, confirmation_key, candidate_review)
        relationship = "user_suggested_related_candidate"
        if relationship_tag is not None:
            from backend.product.narrative_notes import PERSONAL_RELATIONSHIPS
            if not isinstance(relationship_tag, str) or relationship_tag not in PERSONAL_RELATIONSHIPS:
                raise ValueError("不支持的个人材料关系标签")
            relationship_reason = text(relationship_reason, "材料关系理由", maximum=1000)
            relationship = "user_annotated_personal_relationship"
            payload.update(personal_relationship_tag=relationship_tag, personal_relationship_reason=relationship_reason)
        elif relationship_reason is not None:
            raise ValueError("材料关系理由需要明确的个人标签")
        registered = not watch_id.startswith("topic-")
        if registered and (not isinstance(expected_definition_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_definition_hash)):
            raise ValueError("关联已建档叙事需要准确的定义哈希")
        with self.db() as db:
            committed = self._note_origin_row(db, note["id"])
            if committed and json.loads(committed[0]).get("origin_key") != payload["origin_key"]:
                self._project_note_seed(committed)
                raise ValueError("这份随记已提交其他候选关联，请恢复原确认回执")
            watch = self._registered(watch_id) if registered else self._personal(db, watch_id)
            existing = self._origin_row(db, payload["origin_key"])
            if existing:
                if digest(existing[0]) != existing[1]:
                    raise ValueError("冻结随记关联哈希变化")
                saved = json.loads(existing[0])
                if (existing[2] != watch_id or saved["relationship"] != relationship or not self._same_note_binding(saved, payload)
                        or saved.get("bound_revision") != expected_revision
                        or (expected_definition_hash is not None and saved.get("target_definition_hash") != expected_definition_hash)):
                    raise ValueError("同一随记关联的确认目标或内容变化")
                return {"watch": watch, "origin_link": self._origin_summary(saved), "already_confirmed": True,
                        "model_calls": 0, "collection_started": False, "catalogue_mutated": False}
            target_hash = watch["definition_hash"] if registered else digest(pack({k: watch[k] for k in FIELDS}))
            if registered and (not isinstance(expected_definition_hash, str) or expected_definition_hash != target_hash):
                raise ValueError("已建档叙事定义已变化，不能关联旧定义")
            if expected_definition_hash is not None and expected_definition_hash != target_hash:
                raise ValueError("叙事定义哈希已变化，请刷新后关联")
            if type(expected_revision) is not int or watch["revision"] != expected_revision:
                raise ValueError("叙事观察定义已变化，请刷新后关联随记")
            count = db.execute("SELECT COUNT(*) FROM note_links WHERE watch_id=?", (watch_id,)).fetchone()[0]
            count += db.execute("SELECT COUNT(*) FROM note_attachments WHERE watch_id=?", (watch_id,)).fetchone()[0]
            if count >= 64:
                raise ValueError("每个个人观察最多关联64份随记")
            payload.update(watch_id=watch_id, bound_revision=watch["revision"],
                           target_definition={k: watch[k] for k in FIELDS}, relationship=relationship,
                           target_kind=watch["kind"], target_definition_hash=target_hash,
                           target_catalogue_revision=watch.get("catalogue_revision"),
                           personal_layer="personal_supplement_not_registered_catalogue_evidence")
            if registered:
                latest = self._registered(watch_id)
                if latest["revision"] != watch["revision"] or latest["definition_hash"] != target_hash:
                    raise ValueError("已建档叙事在关联时发生变化，请重开")
            raw = pack(payload)
            if len(raw.encode("utf8")) > 300_000:
                raise ValueError("冻结随记关联超过保存边界")
            db.execute("INSERT INTO note_attachments VALUES(?,?,?,?,?)", (payload["origin_key"], watch_id, payload["recorded_at"], raw, digest(raw)))
        return {"watch": watch, "origin_link": self._origin_summary(payload), "already_confirmed": False,
                "model_calls": 0, "collection_started": False, "catalogue_mutated": False}

    @staticmethod
    def _validated_personal_note(note):
        """Verify frozen personal text without pretending to reread its source."""
        if not isinstance(note, dict) or not re.fullmatch(r"note-[a-f0-9]{24}", str(note.get("id"))):
            raise ValueError("需要冻结随记身份")
        body = note.get("text")
        if not isinstance(body, str) or not 1 <= len(body) <= 6000 or digest(body) != note.get("note_hash"):
            raise ValueError("个人材料正文哈希变化")
        if not body.strip() or any(ord(c) < 32 and c not in "\n\t\r" for c in body):
            raise ValueError("个人材料正文需要有界文字")
        kinds = {"idea": "user_idea", "pasted_excerpt": "user_pasted_unverified",
                 "saved_excerpt": "saved_text_exact", "podcast_note": "user_hearing_paraphrase"}
        if not isinstance(note.get("kind"), str) or note["kind"] not in kinds or note.get("quote_kind") != kinds[note["kind"]]:
            raise ValueError("个人材料类型与原文范围不一致")
        if not stamp(note.get("created_at")) or note.get("market_denominator_eligible") is not False:
            raise ValueError("个人材料需要记录时间，不能进入市场分母")
        source = note.get("source")
        if note["kind"] in {"idea", "pasted_excerpt"}:
            if source is not None or any(note.get(k) is not None for k in ("source_start", "source_end", "playback_seconds")):
                raise ValueError("个人构想与粘贴材料不能伪造已核来源位置")
        else:
            if (not isinstance(source, dict) or not isinstance(source.get("selection"), dict)
                    or not re.fullmatch(r"[a-f0-9]{64}", str(source.get("body_hash")))):
                raise ValueError("个人摘录需要原来源版本与正文哈希")
            cutoff = datetime.fromisoformat(note["created_at"].replace("Z", "+00:00"))
            for key in ("captured_at", "available_at"):
                value = source.get(key)
                if value is not None and (not stamp(value) or datetime.fromisoformat(value.replace("Z", "+00:00")) > cutoff):
                    raise ValueError("不能提前引用未来才收录的来源版本")
            if note["kind"] == "saved_excerpt":
                a, b = note.get("source_start"), note.get("source_end")
                if type(a) is not int or type(b) is not int or not 0 <= a < b or b-a != len(body) or note.get("playback_seconds") is not None:
                    raise ValueError("已存摘录需要准确Unicode范围")
            else:
                seconds = note.get("playback_seconds")
                if (source["selection"].get("kind") != "subscription" or source.get("feed_kind") != "podcast"
                        or isinstance(seconds, bool) or not isinstance(seconds, (float, int)) or not math.isfinite(seconds)
                        or not 0 <= seconds <= 604800 or note.get("source_start") is not None or note.get("source_end") is not None):
                    raise ValueError("播客转述需要真实订阅与播放位置，不能伪装逐字稿")
        return note

    def attach_material(self, note, confirmation_key, watch_id, expected_revision, relationship_tag, relationship_reason,
                        expected_definition_hash=None):
        """Attach personal context without inventing a model explanation."""
        from backend.product.narrative_notes import PERSONAL_RELATIONSHIPS
        self._validated_personal_note(note)
        if not isinstance(watch_id, str) or not 1 <= len(watch_id) <= 150 or type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("材料关联需要准确的叙事与定义版本")
        if not isinstance(relationship_tag, str) or relationship_tag not in PERSONAL_RELATIONSHIPS:
            raise ValueError("需要明确的个人材料关系标签")
        reason = text(relationship_reason, "材料关系理由", maximum=1000)
        confirmation_key = text(confirmation_key, "确认身份", maximum=180)
        registered = not watch_id.startswith("topic-")
        origin = digest(pack([note["id"], "personal_material"]))
        at = self.now()
        if datetime.fromisoformat(note["created_at"].replace("Z", "+00:00")) > datetime.fromisoformat(at.replace("Z", "+00:00")):
            raise ValueError("不能确认未来记录的个人材料")
        with self.db() as db:
            watch = self._registered(watch_id) if registered else self._personal(db, watch_id)
            target_hash = watch["definition_hash"] if registered else digest(pack({k: watch[k] for k in FIELDS}))
            existing = self._note_origin_row(db, note["id"])
            if existing:
                self._project_note_seed(existing)
                saved = json.loads(existing[0])
                if (saved.get("kind") != "personal_material" or saved.get("origin_key") != origin
                        or saved["note"] != note or saved["watch_id"] != watch_id or saved["bound_revision"] != expected_revision
                        or (expected_definition_hash is not None and saved.get("target_definition_hash") != expected_definition_hash)
                        or (registered and expected_definition_hash is None) or saved.get("personal_relationship_tag") != relationship_tag
                        or saved.get("personal_relationship_reason") != reason):
                    raise ValueError("这份随记已提交其他动作或材料关系，请恢复原确认回执")
                return {"watch": watch, "origin_link": self._origin_summary(saved), "already_confirmed": True,
                        "model_calls": 0, "collection_started": False, "catalogue_mutated": False}
            if (watch["revision"] != expected_revision or (registered and expected_definition_hash != target_hash)
                    or (expected_definition_hash is not None and expected_definition_hash != target_hash)):
                raise ValueError("材料关联目标定义已变化，请刷新后核对")
            count = db.execute("SELECT COUNT(*) FROM note_links WHERE watch_id=?", (watch_id,)).fetchone()[0]
            count += db.execute("SELECT COUNT(*) FROM note_attachments WHERE watch_id=?", (watch_id,)).fetchone()[0]
            if count >= 64:
                raise ValueError("每个叙事最多关联64份个人材料")
            payload = {"kind": "personal_material", "origin_key": origin, "note": note, "note_id": note["id"],
                       "confirmation_key": confirmation_key, "recorded_at": at, "watch_id": watch_id,
                       "bound_revision": watch["revision"], "target_kind": watch["kind"],
                       "target_definition": {k: watch[k] for k in FIELDS}, "target_definition_hash": target_hash,
                       "target_catalogue_revision": watch.get("catalogue_revision"),
                       "relationship": "user_annotated_personal_relationship", "personal_relationship_tag": relationship_tag,
                       "personal_relationship_reason": reason, "personal_layer": "personal_supplement_not_registered_catalogue_evidence",
                       "human_gold": False, "market_denominator_eligible": False}
            if registered:
                latest = self._registered(watch_id)
                if latest["revision"] != watch["revision"] or latest["definition_hash"] != target_hash:
                    raise ValueError("已建档叙事在关联时发生变化，请重开")
            raw = pack(payload)
            if len(raw.encode("utf8")) > 300_000:
                raise ValueError("冻结个人材料超过保存边界")
            db.execute("INSERT INTO note_attachments VALUES(?,?,?,?,?)", (origin, watch_id, at, raw, digest(raw)))
        return {"watch": watch, "origin_link": self._origin_summary(payload), "already_confirmed": False,
                "model_calls": 0, "collection_started": False, "catalogue_mutated": False}

    @staticmethod
    def _origin_summary(payload):
        return {k: payload.get(k) for k in ("origin_key", "note_id", "extraction_id", "candidate_index", "watch_id", "recorded_at", "relationship", "bound_revision",
                                          "target_definition_hash", "personal_relationship_tag", "personal_relationship_reason", "personal_layer")} | {
            "quote_kind": payload["note"]["quote_kind"], "kind": payload.get("kind", "model_candidate"),
            "review_id": (payload.get("candidate_review") or {}).get("id"),
            "review_revision": (payload.get("candidate_review") or {}).get("revision"),
            "human_gold": False, "market_denominator_eligible": False}

    def _note_seed(self, db, watch_id):
        seeds = self._note_seeds(db, watch_id)
        return seeds[0] if seeds else None

    def _note_seeds(self, db, watch_id):
        rows = db.execute("SELECT payload,payload_hash,recorded_at FROM note_links WHERE watch_id=? UNION ALL "
                          "SELECT payload,payload_hash,recorded_at FROM note_attachments WHERE watch_id=? ORDER BY recorded_at", (watch_id, watch_id)).fetchall()
        return [self._project_note_seed(row) for row in rows]

    @staticmethod
    def _project_note_seed(row):
        if digest(row[0]) != row[1]:
            raise ValueError("冻结随记关联哈希变化")
        link = json.loads(row[0])
        if link.get("kind") == "personal_material":
            return NarrativeTracking._project_material_seed(link)
        note, candidate = NarrativeTracking._validated_personal_note(link["note"]), link["candidate"]
        body = note["text"]
        from backend.product.narrative_notes import ANSWER_FIELDS, NarrativeNotes
        extraction = link["extraction"]
        original = NarrativeNotes.validate_answer(note, {key: extraction[key] for key in ANSWER_FIELDS})
        index = link["candidate_index"]
        if (link.get("note_id") != note["id"] or link.get("extraction_id") != extraction["id"]
                or type(index) is not int or not 0 <= index < len(original["candidates"])
                or link.get("origin_key") != digest(pack([note["id"], extraction["id"], index]))):
            raise ValueError("冻结随记关联身份变化")
        model = original["candidates"][index]
        reviewed = link.get("candidate_review")
        if reviewed is None:
            if candidate != model:
                raise ValueError("冻结随记候选不匹配模型原件")
        else:
            corrected = NarrativeNotes.validate_answer(note, {"note_id": note["id"], "note_hash": note["note_hash"],
                                                              "candidates": [candidate], "limitations": []})["candidates"][0]
            if (not re.fullmatch(r"candidate-review-[a-f0-9]{24}", str(reviewed.get("id")))
                    or reviewed.get("status") != "accepted" or type(reviewed.get("revision")) is not int or reviewed["revision"] < 1
                    or type(reviewed.get("candidate_index")) is not int or reviewed["candidate_index"] != index or reviewed.get("note_id") != note["id"]
                    or reviewed.get("note_hash") != note["note_hash"] or reviewed.get("extraction_id") != extraction["id"]
                    or reviewed.get("original_candidate_hash") != digest(pack(model))
                    or reviewed.get("candidate") != candidate or corrected != candidate
                    or any(candidate[key] != model[key] for key in ("quote", "start", "end"))
                    or not stamp(reviewed.get("created_at"))
                    or reviewed.get("human_gold") is not False or reviewed.get("market_denominator_eligible") is not False):
                raise ValueError("冻结人工修订与原件绑定变化")
        if digest(body) != note["note_hash"] or body[candidate["start"]:candidate["end"]] != candidate["quote"]:
            raise ValueError("冻结随记或引用变化")
        source = note.get("source") or {}
        at = note["created_at"]
        return {"id": "evidence-" + digest(link["origin_key"])[:24], "document_ref": "note:" + note["id"],
                "doc_id": note["id"], "title": source.get("title") or link["initial_definition"]["title"],
                "platform": "personal_note", "source_name": source.get("source_name") or "我的随手记",
                "source_kind": "personal_discovery_seed_not_market_document", "scope": "watch_owned_personal_seed",
                "source_document_key": "note:" + note["id"], "body": body, "body_hash": note["note_hash"],
                "body_complete": False, "url": safe_url(source.get("url")), "published_at": None, "published_date": None,
                "source_published_at": stamp(source.get("published_at")), "captured_at": at, "available_at": at,
                "availability_basis": "personal_note_saved_at_not_original_publication_or_first_public_availability",
                "chronology_status": "personal_observation_not_publication", "publication_basis": "personal_note_has_no_publisher_publication_date",
                "relation": link["relationship"] if link["relationship"] in {"user_suggested_related_candidate", "user_annotated_personal_relationship"} else "user_confirmed_candidate", "review": None, "semantic_status": "user_confirmation_not_independent_source_coding",
                "match_passages": [{"quote": candidate["quote"], "start": candidate["start"], "end": candidate["end"],
                                    "group": -1, "term": "已确认候选的随记引用"}],
                "provider_identity": {"status": "personal_note_not_provider_author", "account_key": None, "references": [], "independent_origin_verified": False},
                "note_id": note["id"], "quote_kind": note["quote_kind"], "source": source,
                "source_start": note.get("source_start"), "source_end": note.get("source_end"),
                "playback_seconds": note.get("playback_seconds"), "comment": note.get("comment"),
                "extraction_id": link["extraction_id"], "candidate_index": link["candidate_index"],
                "candidate": candidate, "confirmed_at": link["recorded_at"], "origin_definition_revision": link.get("bound_revision", 1),
                "model_candidate": link["extraction"]["candidates"][link["candidate_index"]],
                "candidate_review": link.get("candidate_review"),
                "target_definition": link.get("target_definition", link["initial_definition"]),
                "target_kind": link.get("target_kind", "topic"), "target_definition_hash": link.get("target_definition_hash"),
                "target_catalogue_revision": link.get("target_catalogue_revision"),
                "personal_relationship_tag": link.get("personal_relationship_tag"),
                "personal_relationship_reason": link.get("personal_relationship_reason"),
                "personal_layer": link.get("personal_layer", "personal_observation_origin"),
                "relationship": link["relationship"],
                "metric_eligible": False, "market_denominator_eligible": False,
                "narrative_accepted": False, "ETF_exposure_verified": False, "human_gold": False}

    @staticmethod
    def _project_material_seed(link):
        from backend.product.narrative_notes import PERSONAL_RELATIONSHIPS
        note = NarrativeTracking._validated_personal_note(link.get("note"))
        if (link.get("origin_key") != digest(pack([note["id"], "personal_material"])) or link.get("note_id") != note["id"]
                or link.get("relationship") != "user_annotated_personal_relationship"
                or not isinstance(link.get("personal_relationship_tag"), str) or link["personal_relationship_tag"] not in PERSONAL_RELATIONSHIPS
                or type(link.get("bound_revision")) is not int or link["bound_revision"] < 1
                or not re.fullmatch(r"[a-f0-9]{64}", str(link.get("target_definition_hash")))
                or not stamp(link.get("recorded_at")) or link.get("human_gold") is not False or link.get("market_denominator_eligible") is not False
                or any(k in link for k in ("extraction", "candidate", "candidate_review", "extraction_id", "candidate_index"))):
            raise ValueError("个人材料附件身份或边界变化")
        text(link.get("personal_relationship_reason"), "材料关系理由", maximum=1000)
        source, at, body = note.get("source") or {}, note["created_at"], note["text"]
        return {"id": "evidence-" + digest(link["origin_key"])[:24], "document_ref": "note:" + note["id"],
                "doc_id": note["id"], "title": source.get("title") or (link.get("target_definition") or {}).get("title") or "个人补充材料",
                "platform": "personal_note", "source_name": source.get("source_name") or "我的随手记",
                "source_kind": "personal_discovery_seed_not_market_document", "scope": "watch_owned_personal_seed",
                "evidence_kind": "personal_material", "source_document_key": "note:" + note["id"],
                "body": body, "body_hash": note["note_hash"], "body_complete": False,
                "url": safe_url(source.get("url")), "published_at": None, "published_date": None,
                "source_published_at": stamp(source.get("published_at")), "captured_at": at, "available_at": at,
                "availability_basis": "personal_note_saved_at_not_original_publication_or_first_public_availability",
                "chronology_status": "personal_observation_not_publication", "publication_basis": "personal_note_has_no_publisher_publication_date",
                "relation": "user_annotated_personal_relationship", "review": None, "semantic_status": "personal_material_not_model_explanation",
                "match_passages": [{"quote": body, "start": 0, "end": len(body), "group": -1, "term": "个人补充材料原文"}],
                "provider_identity": {"status": "personal_note_not_provider_author", "account_key": None, "references": [], "independent_origin_verified": False},
                "note_id": note["id"], "quote_kind": note["quote_kind"], "source": source,
                "source_start": note.get("source_start"), "source_end": note.get("source_end"),
                "playback_seconds": note.get("playback_seconds"), "comment": note.get("comment"),
                "candidate": None, "model_candidate": None, "candidate_review": None, "explanations": [],
                "confirmed_at": link["recorded_at"], "origin_definition_revision": link["bound_revision"],
                "target_definition": link.get("target_definition"), "target_kind": link.get("target_kind"),
                "target_definition_hash": link["target_definition_hash"], "target_catalogue_revision": link.get("target_catalogue_revision"),
                "personal_relationship_tag": link["personal_relationship_tag"], "personal_relationship_reason": link["personal_relationship_reason"],
                "personal_layer": link.get("personal_layer"), "relationship": link["relationship"],
                "metric_eligible": False, "market_denominator_eligible": False, "narrative_accepted": False,
                "ETF_exposure_verified": False, "human_gold": False}

    def update(self, id, changes, expected_revision):
        if not isinstance(changes, dict) or not changes or not set(changes) <= FIELDS:
            raise ValueError("只能修改观察定义字段")
        with self.db() as db:
            old = self._personal(db, id)
            if type(expected_revision) is not int or old["revision"] != expected_revision:
                raise ValueError("叙事观察定义已变化，请刷新")
            values = self._validate({**{k: old[k] for k in FIELDS}, **changes})
            watch = {**old, **values, "revision": old["revision"] + 1, "updated_at": self.now()}
            db.execute("UPDATE watches SET revision=?,payload=? WHERE id=?", (watch["revision"], pack(watch), id))
            db.execute("INSERT INTO definitions VALUES(?,?,?,?)", (id, watch["revision"], watch["updated_at"], pack(watch)))
        return {"watch": watch, "model_calls": 0, "collection_started": False}

    def _saved_documents(self, watch_id=None):
        documents, scopes, gaps = [], [], []
        material = self.product.documents()
        for ref, row in list(material.items())[:MAX_DOCUMENTS]:
            d = normalized_document(row, ref, row.get("scope", "saved_text"))
            if d:
                documents.append(d)
        scopes.append({"kind": "saved_product_text", "documents": len(material),
                       "snapshot_sha256": digest(pack([{k: d.get(k) for k in ("document_ref", "body_hash", "published_at", "available_at")} for d in documents])),
                       "snapshot_hash_basis": "saved_document_identity_body_hash_and_publication_availability_projection_not_raw_file_hash",
                       "catalogue_scope": {k: self.product.catalog.scope.get(k) for k in ("dataset_id", "as_of", "source_panel_version", "index_payload_hash")} if hasattr(self.product.catalog, "scope") else None,
                       "current_list_membership": "legacy_material_may_not_belong_to_current_collection_list"})
        # One verified projection per job, rather than re-reading its raw entities
        # for every document. These methods only read saved SQLite/files.
        for symbol in [r["symbol"] for r in self._watchlist()]:
            try:
                with self.onboarding.db() as db:
                    job = self.onboarding._latest(symbol, db)
                if not job:
                    continue
                _, sources, rows, _, source_gaps = self.onboarding._contents(job)
                spec = json.loads(job["spec"])
                collection = spec.get("collection_list")
                scopes.append({"kind": "saved_etf_initialization", "symbol": symbol, "job_id": job["id"],
                               "job_state": job["state"], "collection_list": collection,
                               "documents": len(rows), "source_statuses": [{k: s.get(k) for k in ("source_id", "status", "query")} for s in sources],
                               "snapshot_hash_basis": "verified_saved_job_record_identity_body_hash_and_timestamps_projection_not_raw_file_hash",
                               "snapshot_sha256": digest(pack([{k: r.get(k) for k in ("doc_id", "body_hash", "published_at", "available_at", "captured_at")} for r in rows]))})
                for row in rows:
                    d = normalized_document(row, "seed:" + job["id"] + ":" + row["doc_id"], "saved_etf_initialization_unreviewed",
                                            {"job_id": job["id"], "symbol": symbol, "collection_revision": collection.get("revision") if collection else None})
                    if d:
                        documents.append(d)
                if source_gaps:
                    gaps.append({"symbol": symbol, "gaps": source_gaps})
            except (ValueError, KeyError, OSError, sqlite3.Error):
                gaps.append({"symbol": symbol, "gaps": ["这只ETF已存资料回读校验失败，未当作无讨论。"]})
        if watch_id and getattr(self, 'materials', None) is not None:
            try:
                shared = self.materials.documents()
                scopes.append({'kind': 'shared_news_materials', 'documents': len(shared['documents']),
                               'sync': shared['sync'], 'omitted_observations': shared['omitted_observations'],
                               'unknown_availability': shared['unknown_availability'],
                               'future_availability': shared['future_availability'],
                               'purpose_excluded_observations': shared['purpose_excluded_observations'],
                               'coverage_complete': False, 'external_requests': 0})
                gaps.extend({'batch': e['batch_id'], 'gaps': ['共享资料原件校验失败，未当作零讨论。']} for e in shared['errors'])
                from backend.product.news_materials import article_url
                existing = {(d.get('platform'), article_url(d.get('url')) or d['source_document_key'], d['body_hash']): d for d in documents}
                for row in shared['documents']:
                    d = normalized_document(row, 'material:' + row['material_id'], 'shared_saved_material_review', row.get('source_snapshot'))
                    if d:
                        key = (d.get('platform'), article_url(d.get('url')) or d['source_document_key'], d['body_hash'])
                        if key in existing:
                            existing[key]['shared_material_snapshot'] = row.get('source_snapshot')
                            continue
                        d['_topic_identity'] = row.get('verified_provider_identity')
                        documents.append(d)
                        existing[key] = d
            except (ValueError, KeyError, OSError, sqlite3.Error):
                gaps.append({'kind': 'shared_news_materials', 'gaps': ['共享资料暂不可读，原始采集仍保留。']})
        if watch_id:
            from backend.product.public_sources import saved_documents
            public_rows, public_scopes, public_gaps = ([], [], []) if getattr(self, 'materials', None) is not None else saved_documents(self.path.parent / 'public-sources.sqlite', watch_id)
            scopes.extend(public_scopes)
            gaps.extend(public_gaps)
            for row in public_rows:
                d = normalized_document(row, 'public:' + row['doc_id'], 'manual_public_source_review', row.get('source_snapshot'))
                if d:
                    d['_topic_identity'] = row.get('verified_provider_identity')
                    documents.append(d)
            from backend.product.topic_collection import read_batches
            rows, topic_scopes, topic_gaps = read_batches(self.root, watch_id)
            scopes.extend(topic_scopes)
            gaps.extend(topic_gaps)
            for row in rows:
                d = normalized_document(row, 'topic:' + row['doc_id'], 'topic_collection_development_review')
                if d:
                    d['_topic_identity'] = row.get('verified_provider_identity')
                    documents.append(d)
            with self.db() as db:
                seeds = self._note_seeds(db, watch_id)
            documents = seeds + documents
            for seed in seeds:
                scopes.append({"kind": "watch_owned_personal_seed", "note_id": seed["note_id"],
                               "bound_revision": seed["origin_definition_revision"],
                               "snapshot_sha256": seed["body_hash"], "documents": 1,
                               "market_denominator_eligible": False})
        return documents[:MAX_DOCUMENTS], scopes, gaps, max(0, len(documents) - MAX_DOCUMENTS) + max(0, len(material) - MAX_DOCUMENTS)

    def _identity(self, row):
        unresolved = {"status": "unresolved", "account_key": None, "references": [], "independent_origin_verified": False}
        if row.get('_topic_identity'):
            return row['_topic_identity']
        ref = row["document_ref"]
        if not ref.startswith("corpus:"):
            return unresolved
        original = self.product.catalog.documents.get(ref[7:])
        if not original or original.get("body_hash") != row["body_hash"]:
            return unresolved
        try:
            recovered = recover(self.root, original)
            return {"status": recovered.get("status"), "account_key": recovered.get("account_key"),
                    "references": recovered.get("references", []), "independent_origin_verified": False}
        except (ValueError, KeyError, OSError, StopIteration, TypeError):
            return {**unresolved, "status": "raw_verification_failed"}

    def scan(self, id, expected_revision):
        with self.db() as db:
            watch = self._personal(db, id)
        if type(expected_revision) is not int or watch["revision"] != expected_revision:
            raise ValueError("叙事观察定义已变化，请刷新")
        cutoff = self.now()
        documents, scopes, gaps, omitted = self._saved_documents(watch['id'])
        entries, bytes_used, future, unknown_available = [], 0, 0, 0
        context_targets = set()
        identities = {}
        for d in documents:
            if not d['available_at'] or datetime.fromisoformat(d['available_at'].replace('Z', '+00:00')) > datetime.fromisoformat(cutoff.replace('Z', '+00:00')):
                continue
            if match_passages(d['body'], watch['term_groups']):
                identities[d['document_ref']] = self._identity(d)
                identity = identities[d['document_ref']]
                if identity.get('status') == 'raw_provider_fields_recovered':
                    context_targets.update(r['platform'] + ':' + r['post_id'] for r in identity.get('references', []))
        seen = set()
        for d in documents:
            if not d["available_at"]:
                unknown_available += 1
                continue
            if datetime.fromisoformat(d["available_at"].replace("Z", "+00:00")) > datetime.fromisoformat(cutoff.replace("Z", "+00:00")):
                future += 1
                continue
            personal = d.get("source_kind") == "personal_discovery_seed_not_market_document"
            passages = d["match_passages"] if personal else match_passages(d["body"], watch["term_groups"])
            context_only = False
            if not passages and d.get('source_document_key') in context_targets:
                # One hop of explicit raw-provider references, never same-body
                # inference or an inferred endorsement.
                quote = d['body'][:180]
                passages = [{'group': -1, 'term': '已核原响应引用上下文，主张归属仍待核', 'quote': quote, 'start': 0, 'end': len(quote)}]
                context_only = True
            if not passages:
                continue
            key = (d["document_ref"], d["body_hash"])
            if key in seen:
                continue
            seen.add(key)
            size = len(d["body"].encode("utf8"))
            if bytes_used + size > MAX_SCAN_BYTES or len(entries) >= 300:
                omitted += 1
                continue
            bytes_used += size
            entries.append({**d, "id": d["id"] if personal else "evidence-" + digest(pack(key))[:24], "match_passages": passages,
                            "relation": (d["relation"] if watch["revision"] == d["origin_definition_revision"] else "origin_for_previous_definition") if personal else "literal_match_pending_review", "review": None,
                            "recall_basis": "personal_seed_exact_frozen_quote_not_keyword_match" if personal else "one_hop_provider_reference_context_not_shared_claim" if context_only else "literal_AND_groups_OR_terms",
                            "provider_identity": d["provider_identity"] if personal else identities.get(d['document_ref']) or self._identity(d)})
        self._link_daily_columns(entries, cutoff)
        at = self.now()
        snapshot = {"id": "scan-" + uuid4().hex[:24], "watch_id": id, "definition_revision": watch["revision"],
                    "definition": watch, "recorded_at": at, "evidence_cutoff": cutoff, "input_scope": scopes,
                    "current_collection_list": self.registry.snapshot() if self.registry else None,
                    "input_documents": len(documents), "matched_candidates": len(entries), "omitted_documents": omitted,
                    "future_availability_excluded": future, "unknown_availability_excluded": unknown_available,
                    "source_gaps": gaps, "evidence": entries,
                    "mode": "literal_AND_groups_OR_terms_from_saved_text_not_new_collection_or_narrative_coding",
                    "current_list_was_not_executed": True, "model_calls": 0}
        raw = pack(snapshot)
        if len(raw.encode("utf8")) > MAX_SCAN_BYTES + 1_000_000:
            raise ValueError("追踪扫描快照过大")
        with self.db() as db:
            current = self._personal(db, id)
            if current["revision"] != watch["revision"]:
                raise ValueError("读取期间观察定义发生变化，请重扫")
            db.execute("INSERT INTO scans VALUES(?,?,?,?,?,?)", (snapshot["id"], id, watch["revision"], at, raw, digest(raw)))
        return {"watch": watch, "scan": self._scan_summary(snapshot), "evidence_count": len(entries), "model_calls": 0,
                "collection_started": False, "catalogue_mutated": False}

    def _link_daily_columns(self, entries, cutoff):
        columns = getattr(getattr(self, 'materials', None), 'columns', None)
        if columns is None:
            return
        by_material = defaultdict(list)
        for entry in entries:
            source = entry.get('shared_material_snapshot') or entry.get('source_snapshot') or {}
            if source.get('material_id'):
                by_material[source['material_id']].append(entry)
        if not by_material:
            return
        try:
            references = columns.provenance(list(by_material), cutoff=cutoff)
        except (ValueError, OSError, sqlite3.Error):
            # Report references are optional context for verified original text.
            return
        for material_id, matching_entries in by_material.items():
            if reports := references.get(material_id):
                for entry in matching_entries:
                    entry['daily_columns'] = reports[:3]

    @staticmethod
    def _scan_summary(scan):
        return {k: v for k, v in scan.items() if k not in {"evidence", "definition"}} | {"definition_snapshot": scan.get("definition")}

    def _followups(self, db, watch):
        rows = db.execute("SELECT id FROM scans WHERE watch_id=? ORDER BY rowid DESC LIMIT 10", (watch["id"],)).fetchall()
        history, previous = [], None
        for row in reversed(rows):
            scan = self._scan(db, watch, row[0])
            bodies = defaultdict(set)
            external_sources, personal_notes = set(), set()
            for e in scan["evidence"]:
                bodies[e["source_document_key"]].add(e["body_hash"])
                identity = (e["source_document_key"], e.get("source_kind"))
                if e.get("source_kind") == "personal_discovery_seed_not_market_document":
                    personal_notes.add(identity)
                else:
                    external_sources.add(identity)
            scope = [{k: s.get(k) for k in ("kind", "symbol", "job_id", "job_state", "batch_id", "definition_revision", "catalogue_scope", "source_statuses")} for s in scan["input_scope"]]
            scope_key = pack([scope, (scan.get("current_collection_list") or {}).get("revision")])
            same_definition = previous is not None and previous["definition_revision"] == scan["definition_revision"]
            same_scope = same_definition and previous["scope_key"] == scope_key
            complete = not any(scan.get(k) for k in ("omitted_documents", "source_gaps", "unknown_availability_excluded", "future_availability_excluded"))
            current_keys = set(bodies)
            old_keys = set(previous["bodies"]) if same_definition else set()
            changes = None if not same_definition else {
                "new_observed_documents": len(current_keys - old_keys),
                "changed_saved_text_documents": sum(bodies[k] != previous["bodies"][k] for k in current_keys & old_keys),
                "absent_from_current_input": len(old_keys - current_keys),
                "scope_unchanged": same_scope,
                "coverage_complete": bool(complete and previous["complete"]),
                "interpretation": "saved_input_differences_not_narrative_growth_decline_or_extinction"}
            history.append({"scan_id": scan["id"], "recorded_at": scan["recorded_at"],
                            "definition_revision": scan["definition_revision"], "source_documents": len(bodies),
                            "external_source_documents": len(external_sources), "personal_note_documents": len(personal_notes),
                            "input_documents": scan["input_documents"], "changes": changes,
                            "comparison_status": "first_retained_scan" if previous is None else "definition_changed" if not same_definition else "same_scope" if same_scope else "input_scope_changed",
                            "lifecycle_estimated": False})
            previous = {"definition_revision": scan["definition_revision"], "scope_key": scope_key, "bodies": bodies, "complete": complete}
        return {"items": history, "display_limit": 10, "scope": "manual_saved_text_scan_history_not_continuous_population_panel", "lifecycle_estimated": False}

    def _scan(self, db, watch, scan_id=None):
        if scan_id is not None and (not isinstance(scan_id, str) or not re.fullmatch(r"scan-[a-f0-9]{24}", scan_id)):
            raise ValueError("需要已保存的扫描身份")
        row = db.execute("SELECT payload,payload_hash FROM scans WHERE watch_id=? AND id=?", (watch["id"], scan_id)).fetchone() if scan_id else db.execute("SELECT payload,payload_hash FROM scans WHERE watch_id=? ORDER BY rowid DESC LIMIT 1", (watch["id"],)).fetchone()
        if row is None:
            if scan_id:
                raise ValueError("扫描不属于这条观察")
            return None
        if digest(row[0]) != row[1]:
            raise ValueError("保存的扫描快照哈希变化")
        scan = json.loads(row[0])
        for e in scan["evidence"]:
            if digest(e["body"]) != e["body_hash"]:
                raise ValueError("冻结正文哈希变化")
            for p in e["match_passages"]:
                if e["body"][p["start"]:p["end"]] != p["quote"]:
                    raise ValueError("冻结引用位置变化")
        return scan

    def review(self, id, scan_id, evidence_id, relation, reason):
        if relation not in RELATIONS:
            raise ValueError("需要明确的片段与命题关系")
        reason = text(reason, "复核理由", minimum=3, maximum=500)
        with self.db() as db:
            watch = self._personal(db, id)
            scan = self._scan(db, watch, scan_id)
            if scan["definition_revision"] != watch["revision"]:
                raise ValueError("命题已变化，先按当前定义重扫再复核")
            e = next((e for e in scan["evidence"] if e["id"] == evidence_id), None)
            if not e:
                raise ValueError("原文不属于这份冻结扫描")
            if e.get("source_kind") == "personal_discovery_seed_not_market_document":
                raise ValueError("随记来源保存为个人确认；不能当作独立来源复核标签")
            receipt = {"id": "review-" + uuid4().hex[:24], "watch_id": id, "scan_id": scan_id,
                       "evidence_id": evidence_id, "definition_revision": watch["revision"], "definition_hash": digest(pack(scan["definition"])),
                       "body_hash": e["body_hash"], "relation": relation, "reason": reason, "recorded_at": self.now(),
                       "actor": "local_interface_annotation", "reviewer_kind": "identity_unverified_local_annotation", "human_gold": False,
                       "adoption_verified": False, "exposure_verified": False, "eligible_for_forecast": False}
            db.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?)", (receipt["id"], id, scan_id, evidence_id, receipt["recorded_at"], pack(receipt)))
        return {"review": receipt, "model_calls": 0, "catalogue_mutated": False}

    def _reviews(self, db, scan):
        result = {}
        for row in db.execute("SELECT payload FROM reviews WHERE scan_id=? ORDER BY rowid", (scan["id"],)):
            review = json.loads(row[0])
            result[review["evidence_id"]] = review
        entries = []
        for e in scan["evidence"]:
            review = result.get(e["id"])
            if review and (review["body_hash"] != e["body_hash"] or review["definition_revision"] != scan["definition_revision"]):
                raise ValueError("复核与冻结定义或正文不一致")
            entries.append({**e, "review": review, "relation": review["relation"] if review else e["relation"]})
        return entries

    def _registered_entries(self, watch, *, legacy_archive=False):
        catalogue = self.product.catalog
        dossier = (catalogue.frozen(watch["id"]) if legacy_archive else
                   catalogue.tracking_record(watch["id"], watch["catalogue_revision"]))
        if (dossier["record"]["version"] != watch["revision"]
                or digest(pack(dossier["record"]["definition"])) != watch["definition_hash"]):
            raise ValueError("已建档叙事读取期间发生变化，请重开")
        entries, grouped = [], {}
        for link in dossier["record"]["evidence"]:
            if link["version"] != dossier["record"]["version"]:
                continue
            c = link["candidate"]
            key = (c["doc_id"], link["relation"])
            original = self.product.catalog.documents[c["doc_id"]]
            d = normalized_document({**original, "source_name": original.get("origin_source") or original.get("source_id")}, "corpus:" + c["doc_id"], "registered_dossier_exact_evidence")
            if not d:
                continue
            passages = [{"group": None, "term": None, **p} for p in c["edge"]["evidence"]]
            explanation = {k: c["edge"].get(k) for k in ("cause", "effect", "condition_text", "horizon", "time_orientation", "mechanism", "relation_sign", "mode", "support_type", "epistemic_commitment", "author_stance", "source_chain", "fact_verification", "evidence", "attribution_evidence")}
            for p in passages + (explanation.get("attribution_evidence") or []):
                if d["body"][p["start"]:p["end"]] != p["quote"]:
                    raise ValueError("已建档解释引用不匹配原文")
            explanation.update(candidate_id=link.get("candidate_id"), relation=link["relation"],
                               review_scope="existing_development_catalogue_link_not_independent_gold",
                               definition_condition=dossier["record"]["definition"].get("condition"),
                               definition_horizon=dossier["record"]["definition"].get("horizon"))
            if key in grouped:
                existing = grouped[key]
                existing["explanations"].append(explanation)
                existing["match_passages"].extend(p for p in passages if p not in existing["match_passages"])
            else:
                entry = {**d, "id": "evidence-" + digest(pack(key))[:24], "match_passages": passages,
                         "relation": link["relation"], "review": None, "semantic_status": "registered_development_link_not_independent_gold",
                         "provider_identity": self._identity(d), "explanations": [explanation]}
                grouped[key] = entry
                entries.append(entry)
        archive = [{"id": "archive-" + str(e["seq"]), "at": e["recorded_at"], "kind": "catalogue_" + e["kind"],
                    "label": "档案操作：" + e["kind"], "evidence_id": None, "version": e["version"]} for e in dossier["timeline"]]
        if catalogue.summary(include_history=False)["revision"] != watch["catalogue_revision"]:
            raise ValueError("已建档叙事读取期间发生变化，请重开")
        # A fresh dossier includes the current read cutoff in its snapshot hash.
        # Keep that global snapshot semantics, but bind the reader to actual
        # catalogue, evidence and source versions rather than elapsed read time.
        reader_identity = digest(pack({
            "catalogue_revision": watch["catalogue_revision"],
            "dossier": {k: v for k, v in dossier.items() if k not in {"snapshot_id", "catalog_as_of"}},
            "sources": [{k: v for k, v in entry.items() if k != "body"} for entry in entries],
        }))
        if not legacy_archive:
            reader_identity = "registered-" + reader_identity
        return entries, {"id": reader_identity, "watch_id": watch["id"], "definition_revision": watch["revision"],
                         "recorded_at": dossier["catalog_as_of"], "evidence_cutoff": dossier["evidence_as_of"],
                         "matched_candidates": len(entries), "mode": "registered_dossier_exact_links_not_keyword_scan",
                         "current_list_was_not_executed": True, "model_calls": 0}, archive

    @staticmethod
    def _timeline(entries, archive):
        pub, available, unknown = [], [], []
        publication_issues = publication_problem_keys(entries)
        for e in entries:
            quote = e["match_passages"][0]["quote"] if e["match_passages"] else None
            if e.get("source_kind") == "personal_discovery_seed_not_market_document":
                available.append({"id": "personal-note:" + e["id"], "at": e["available_at"], "kind": "personal_note_created",
                                  "evidence_id": e["id"], "label": e["title"], "quote": quote,
                                  "body_hash": e["body_hash"], "url": e["url"], "relation": e["relation"],
                                  "time_basis": "personal_note_saved_at_not_original_publication",
                                  "market_denominator_eligible": False})
                continue
            for field, kind, dest in (("published_at", "source_publication", pub), ("available_at", "source_availability", available)):
                row = {"id": kind + ":" + e["id"], "at": e.get(field), "kind": kind,
                       "evidence_id": e["id"], "label": e["title"], "quote": quote,
                       "body_hash": e["body_hash"], "url": e["url"], "relation": e["relation"],
                       "title": e["title"], "time_basis": e.get("publication_basis") or e.get("time_precision") or "reported_publication_not_verified_historical_first_publication" if field == "published_at" else e["availability_basis"]}
                problem = publication_issues.get(e.get("source_document_key") or e["document_ref"]) if field == "published_at" else None
                if problem:
                    row["time_status"] = problem
                (dest if row["at"] and not problem else unknown).append(row)
        by_time = lambda row: datetime.fromisoformat(row["at"].replace("Z", "+00:00"))
        pub.sort(key=by_time)
        available.sort(key=by_time)
        return {"publication_events": pub, "availability_events": available, "archive_events": archive, "unknown_dates": unknown}

    @staticmethod
    def _spread(entries):
        entries = [e for e in entries if e.get("source_kind") != "personal_discovery_seed_not_market_document"]
        documents, body_groups, platforms, days = {}, defaultdict(set), Counter(), defaultdict(list)
        for e in entries:
            base = e.get("source_document_key") or e["document_ref"].split("@version-")[0]
            documents.setdefault(base, []).append(e)
            body_groups[e["body_hash"]].add(base)
        unknown, conflict = 0, 0
        publication_issues = publication_problem_keys(entries)
        for base, versions in documents.items():
            platforms.update({e["platform"] for e in versions})
            dates = {publication_day(e) for e in versions if publication_day(e)}
            issue = publication_issues.get(base)
            if issue not in {'conflicting_reported_publication_versions', 'publication_after_capture'} and len(dates) == 1 and all(publication_day(e) for e in versions):
                days[next(iter(dates))].append(versions)
            else:
                unknown += 1
                conflict += int(publication_issues.get(base) == "conflicting_reported_publication_versions")
        accounts = {e["provider_identity"]["account_key"] for e in entries if e["provider_identity"].get("account_key")}
        relations = Counter(e["relation"] for e in entries)
        return {"source_documents": len(documents), "document_versions": len({(e["document_ref"], e["body_hash"]) for e in entries}), "evidence_entries": len(entries), "exact_body_groups": len(body_groups),
                "identical_body_cross_document_groups": sum(len(v) > 1 for v in body_groups.values()),
                "platform_documents": dict(platforms),
                "publication_days": [{"day": day, "source_documents": len(groups),
                                      "exact_body_groups": len({e["body_hash"] for group in groups for e in group}),
                                      "platforms": dict(Counter(e["platform"] for group in groups for e in group[:1]))}
                                     for day, groups in sorted(days.items())],
                "unknown_publication_documents": unknown, "conflicting_publication_documents": conflict,
                "relation_evidence": dict(relations), "recovered_provider_accounts": len(accounts) if accounts else None,
                "independent_origin_groups": None, "adoption_stance_counts": None, "传播率": None,
                "sampling": "selected_saved_evidence_retrospective_counts_not_fixed_panel_attention_or_population_prevalence",
                "missing_day_policy": "no_interpolation_no_zero_for_unobserved_days", "eligible_for_forecast": False}

    @staticmethod
    def _observational_series(entries):
        """Selected evidence counts, never market attention or adoption.

        A point exists only on an observed publication day. Re-reading the same
        snapshot and user clipping activity cannot create market growth.
        """
        market = [e for e in entries if e.get("source_kind") != "personal_discovery_seed_not_market_document"]
        issues = publication_problem_keys(market)
        groups = defaultdict(list)
        for e in market:
            groups[e.get("source_document_key") or e["document_ref"]].append(e)
        days = defaultdict(lambda: {"documents": set(), "reviewed": set(), "same": set(), "counter": set()})
        for key, versions in groups.items():
            observed = {publication_day(e) for e in versions}
            if None in observed or len(observed) != 1 or issues.get(key) in {"conflicting_reported_publication_versions", "publication_after_capture"}:
                continue
            day = next(iter(observed)); bucket = days[day]; bucket["documents"].add(key)
            for e in versions:
                if e["relation"] in {"same_claim", "counterargument"}:
                    bucket["reviewed"].add(key)
                    bucket["same" if e["relation"] == "same_claim" else "counter"].add(key)
        notes = [e for e in entries if e.get("source_kind") == "personal_discovery_seed_not_market_document"]
        return {"scope": "current_selected_saved_evidence_not_fixed_market_panel",
                "publication_day_points": [{"day": day, "at": day + "T23:59:59+08:00",
                    "source_documents": len(bucket["documents"]), "reviewed_explanation_documents": len(bucket["reviewed"]),
                    "same_claim_documents": len(bucket["same"]), "counterargument_documents": len(bucket["counter"])} for day, bucket in sorted(days.items())],
                "personal_note_points": [{"at": e["available_at"], "note_id": e["note_id"], "count": 1, "quote_kind": e["quote_kind"]} for e in notes],
                "growth_decline": None, "growth_decline_status": "continuous_comparable_panel_required",
                "market_denominator_eligible": False, "eligible_for_forecast": False,
                "day_display_convention": "23:59:59_is_bin_display_only_not_source_timestamp",
                "missing_day_policy": "no_zero_or_interpolation_for_unobserved_days"}

    @staticmethod
    def _metric_readiness():
        # These cards reproduce the scoped v12 audit distinction between a
        # source claim and our proposed document-level/industry adaptation.
        return {"audit_ref": "etf_literature_audit_20261014_v12", "cards": [
            {"id": "attention-document-share", "label": "叙事文档出现份额 A_doc", "paper": "Bybee等，Journal of Finance，2024",
             "source_claim": "原研究按文章主题混合聚合媒体关注；精确聚合式指向尚缺的正式IA.3。",
             "project_adaptation": "固定来源范围内，表达叙事的有效文档数 / 全部有效文档数；分母为空则未知。",
             "requirements": "固定完整面板、稳定筛选规则、独立中文标签与真实分母；随手摘录不满足市场分母。", "value": None, "ready": False},
            {"id": "target-direction", "label": "目标变量方向 S", "paper": "Kwon等，BIS Working Paper 1294，2025",
             "source_claim": "按增长、通胀等明确对象区分上行、下行、抵消或无关，不是通用好坏情绪。",
             "project_adaptation": "对就业、需求、收入、成本等分别保留方向、条件和说话人；不换算为ETF涨跌。",
             "requirements": "独立行业方向标签、可比时间序列、预先冻结的行业聚合规则。", "value": None, "ready": False},
            {"id": "edge-share", "label": "解释边文档出现份额 G_doc", "paper": "André等，Review of Economic Studies，2026",
             "source_claim": "原研究图中连线表示样本或簇内包含该因果联系的叙事份额。",
             "project_adaptation": "有效叙事文档中含某解释边的文档数 / 有效叙事文档数；文档不是调查参与者。",
             "requirements": "稳定面板、逐边独立复核、可比叙事定义；用户确认一条候选不构成独立编码。", "value": None, "ready": False},
            {"id": "structure-distance", "label": "解释结构变化", "paper": "André等，2025作者稿附录E.1（区别于2026最终附录）",
             "source_claim": "该作者稿采用有向边集合的Jaccard距离；最终刊版附录E尚缺。",
             "project_adaptation": "候选比较式 1−共同边数/并集边数；两个空集合保持未知。",
             "requirements": "连续、有效且已复核的有向边集合；版本一致及语义稳定性验证。", "value": None, "ready": False},
            {"id": "life-cycle-concept", "label": "增长 / 衰弱与生命周期", "paper": "Shiller，American Economic Review，2017",
             "source_claim": "叙事的传播与兴衰属于研究对象，传播率及传播成功受难观测因素影响。",
             "project_adaptation": "先观察固定范围的关注份额变化与覆盖情况；阈值需要另行验证。",
             "requirements": "连续日频覆盖与有效叙事序列；未摘录、未采到和死亡不能互相替代。", "value": None, "ready": False},
            {"id": "time-and-reverse-link", "label": "叙事—ETF的先后关系与预测", "paper": "Tetlock，Journal of Finance，2007；Giacomini–White，Econometrica，2006",
             "source_claim": "文本与行情可能互相先行；预测比较需要检验适用条件下的样本外损失。",
             "project_adaptation": "将叙事指标变化与ETF收益变化配对，区分原发表与本项目可得时间，并检验宽基基准。",
             "requirements": "ETF暴露、总收益、稳定特征、共同有效时点与冻结样本外评估；水平曲线相似不等于因果。", "value": None, "ready": False}]}

    @staticmethod
    def _graph(watch, entries):
        topic = "watch:" + watch["id"]
        nodes = {topic: {"id": topic, "kind": "topic", "label": watch["title"]}}
        edges = []
        def edge(a, b, kind, label, ids, **extras):
            edges.append({"id": "edge-" + digest(pack([a, b, kind, ids]))[:20], "source": a, "target": b,
                          "from": a, "to": b, "kind": kind, "label": label, "evidence_ids": ids,
                          "evidence_id": ids[0] if ids else None, "endorsement_inferred": False,
                          "causal_effect_estimated": False, **extras})
        existing_posts = defaultdict(list)
        for item in entries:
            existing_posts[item.get("source_document_key")].append("doc:" + item["id"])
        for e in entries:
            doc = "doc:" + e["id"]
            nodes[doc] = {"id": doc, "kind": "document", "label": e["title"], "evidence_id": e["id"], "platform": e["platform"]}
            if e.get("daily_columns"):
                nodes[doc]["daily_columns"] = e["daily_columns"]
            personal = e.get("source_kind") == "personal_discovery_seed_not_market_document"
            material_only = e.get("evidence_kind") == "personal_material"
            edge(topic, doc, "personal_material_attachment" if material_only else "personal_seed_candidate" if personal else "candidate_topic_match" if e["relation"] == "literal_match_pending_review" else "reviewed_claim_relationship",
                 "个人补充材料" if material_only else "随记确认候选" if personal else "词组命中·待核" if e["relation"] == "literal_match_pending_review" else e["relation"], [e["id"]],
                 status=e["relation"], hypothesis=True, quote=e["match_passages"][0]["quote"] if e["match_passages"] else None)
            source_label = e.get("source_name") or e["platform"] or "来源未明"
            source = "source:" + digest(pack([e["platform"], source_label]))[:20]
            nodes.setdefault(source, {"id": source, "kind": "source", "label": source_label, "verification_scope": "observed_label_not_independent_original", "evidence_ids": []})["evidence_ids"].append(e["id"])
            edge(source, doc, "observed_source_label", "采得来源标签", [e["id"]], hypothesis=False)
            body = "body:" + e["body_hash"][:20]
            nodes.setdefault(body, {"id": body, "kind": "identical_body_group", "label": "同文 " + e["body_hash"][:8], "evidence_ids": []})["evidence_ids"].append(e["id"])
            edge(doc, body, "exact_body_identity", "正文哈希相同分组", [e["id"]], hypothesis=False, republication_verified=False)
            identity = e["provider_identity"]
            if identity.get("account_key") and identity.get("status") == "raw_provider_fields_recovered":
                account = "account:" + identity["account_key"]
                nodes.setdefault(account, {"id": account, "kind": "platform_account", "label": e["platform"] + "账号 " + identity["account_key"][:8], "evidence_ids": []})["evidence_ids"].append(e["id"])
                edge(account, doc, "provider_author_field", "原响应账号字段", [e["id"]], hypothesis=False, real_person_verified=False)
            if identity.get("status") == "raw_provider_fields_recovered":
                for ref in identity.get("references", []):
                    candidates = existing_posts.get(ref["platform"] + ":" + ref["post_id"], [])
                    target = candidates[0] if len(candidates) == 1 else "reference:" + ref["platform"] + ":" + ref["post_id"]
                    if not candidates or len(candidates) != 1:
                        nodes.setdefault(target, {"id": target, "kind": "referenced_post", "label": ref["platform"] + "引用帖 " + ref["post_id"], "body_captured": bool(candidates), "ambiguous_saved_versions": len(candidates) if candidates else None})
                    edge(doc, target, ref["kind"], "原响应 " + ref["kind"], [e["id"]], hypothesis=False,
                         referenced_body_verified=False, at=e["published_at"])
        for symbol in watch["symbols"]:
            etf = "etf:" + symbol
            nodes[etf] = {"id": etf, "kind": "ETF", "label": symbol}
            links = [link for link in watch.get("observation_links", []) if link["symbol"] == symbol]
            edge(topic, etf, "user_ETF_observation_hypothesis", "用户观察假说", [], hypothesis=True, exposure_verified=False,
                 observation_links=links, reason=links[0]["reason"] if links else watch["reason"],
                 recorded_at=links[0]["recorded_at"] if links else watch.get("created_at"))
        return {"nodes": list(nodes.values()), "edges": edges,
                "scope": "documentary_evidence_graph_not_reconstructed_full_diffusion_or_economic_causal_network",
                "historical_origin_verified": False, "adoption_inferred": False}

    def _alignment(self, symbol, entries, timeline):
        if symbol is None:
            return None
        if symbol not in {r["symbol"] for r in self._watchlist()}:
            raise ValueError("请选择当前自选ETF")
        saved = self.research.view(symbol)
        daily, daily_coverage = _daily_points(symbol, saved.get("market_context"))
        intraday, intraday_coverage = _intraday_points(symbol, saved.get("intraday"))
        events = timeline["publication_events"] + timeline["availability_events"]
        unknown = timeline["unknown_dates"]
        observations = self._observational_series(entries)
        return {"symbol": symbol, "selected_symbol": symbol, "price_points": daily, "intraday_points": intraday,
                "events": events, "unknown_events": unknown,
                "modes": {"daily": {"points": daily, "events": events, "unknown_events": unknown,
                                     "observation_points": observations["publication_day_points"]},
                          "intraday": {"points": intraday, "events": events, "unknown_events": unknown,
                                       "observation_points": []}},
                "price_basis": "existing_verified_split_unit_corrected_rebased_prices_not_total_return",
                "intraday_basis": "saved_quote_vs_supplier_previous_close_percent_not_minute_Kline",
                "benchmark_symbol": "510300.SH" if symbol in {"159995.SZ", "510300.SH"} else None,
                "coverage": {"daily": daily_coverage, "intraday": intraday_coverage},
                "narrative_count_series": None, "correlation": None, "causal_effect": None,
                "observational_series": observations,
                "model_calls": 0, "external_requests": 0}

    @staticmethod
    def _explanation_graph(watch, entries):
        nodes, edges = {}, []
        if watch["kind"] == "topic":
            cause, effect = watch.get("cause"), watch.get("effect")
            if cause:
                nodes["hypothesis-cause"] = {"id": "hypothesis-cause", "kind": "cause", "label": cause, "status": "user_defined_hypothesis"}
            if effect:
                nodes["hypothesis-effect"] = {"id": "hypothesis-effect", "kind": "effect", "label": effect, "status": "user_defined_hypothesis"}
            if cause and effect:
                edges.append({"id": "user-defined-mechanism", "source": "hypothesis-cause", "target": "hypothesis-effect",
                              "kind": "user_defined_mechanism_hypothesis", "label": "用户定义·尚无已核原文机制", "hypothesis": True,
                              "status": "user_defined_hypothesis", "evidence_ids": [], "evidence_id": None,
                              "causal_effect_estimated": False, "original_explanation_verified": False})
            for e in entries:
                if e.get("source_kind") != "personal_discovery_seed_not_market_document":
                    continue
                candidate = e["candidate"]
                if not isinstance(candidate, dict):
                    continue
                source, target = "note-cause:" + e["id"], "note-effect:" + e["id"]
                nodes[source] = {"id": source, "kind": "cause", "label": candidate["cause"], "status": "user_defined_hypothesis", "evidence_id": e["id"]}
                nodes[target] = {"id": target, "kind": "effect", "label": candidate["effect"], "status": "user_defined_hypothesis", "evidence_id": e["id"]}
                edges.append({"id": "note-explanation:" + e["id"], "source": source, "target": target,
                              "kind": "personal_candidate_explanation", "label": "随记提取 · 用户确认候选",
                              "hypothesis": True, "status": "user_confirmed_candidate_not_independent_source_coding",
                              "evidence_ids": [e["id"]], "evidence_id": e["id"], "quote": candidate["quote"],
                              "body_hash": e["body_hash"], "quote_kind": e["quote_kind"], "details": candidate,
                              "original_explanation_verified": False, "causal_effect_estimated": False})
        else:
            for e in entries:
                for i, explanation in enumerate(e.get("explanations", [])):
                    cause, effect = explanation.get("cause"), explanation.get("effect")
                    if not isinstance(cause, str) or not cause or not isinstance(effect, str) or not effect:
                        continue
                    key = e["id"] + ":" + str(i)
                    source, target = "cause:" + key, "effect:" + key
                    nodes[source] = {"id": source, "kind": "cause", "label": cause, "evidence_id": e["id"]}
                    nodes[target] = {"id": target, "kind": "effect", "label": effect, "evidence_id": e["id"]}
                    edges.append({"id": "explanation:" + key, "source": source, "target": target,
                                  "kind": "quoted_causal_explanation", "label": "原文中的因果解释·开发复核",
                                  "hypothesis": False, "status": "registered_development_explanation_not_fact_or_market_cause",
                                  "evidence_id": e["id"], "evidence_ids": [e["id"]], "body_hash": e["body_hash"],
                                  "quote": (explanation.get("evidence") or [{}])[0].get("quote"),
                                  "source_url": e["url"], "published_at": e["published_at"], "available_at": e["available_at"],
                                  "details": explanation, "author_adoption_verified": False, "causal_effect_estimated": False})
        return {"nodes": list(nodes.values()), "edges": edges,
                "scope": "user_hypothesis_or_exact_quoted_explanations_not_verified_economic_causal_effects",
                "fact_verified": False, "human_gold": False}

    def view(self, id, symbol=None):
        if not isinstance(id, str) or len(id) > 150:
            raise ValueError("需要已保存观察或档案身份")
        if id.startswith("topic-"):
            with self.db() as db:
                watch = self._personal(db, id)
                scan = self._scan(db, watch)
                entries = self._reviews(db, scan) if scan else []
                seeds = self._note_seeds(db, id)
                for seed in seeds:
                    if watch["revision"] != seed["origin_definition_revision"]:
                        seed["relation"] = "origin_for_previous_definition"
                    if not any(e["id"] == seed["id"] for e in entries):
                        entries.append(seed)
                seed = seeds[0] if seeds else None
                definitions = [json.loads(r[0]) for r in db.execute("SELECT payload FROM definitions WHERE watch_id=? ORDER BY revision", (id,))]
                followups = self._followups(db, watch)
                scans = [{"id": r[0], "at": r[1], "kind": "saved_text_scan", "label": "读取已存材料", "evidence_id": None} for r in db.execute("SELECT id,recorded_at FROM scans WHERE watch_id=? ORDER BY rowid", (id,))]
            archive = [{"id": "definition-" + str(d["revision"]), "at": d["updated_at"], "kind": "watch_created" if d["revision"] == 1 else "definition_updated", "label": "个人观察定义 v" + str(d["revision"]), "evidence_id": None} for d in definitions] + scans
            scan_summary = self._scan_summary(scan) if scan else None
        else:
            watch = self._registered(id)
            entries, scan_summary, archive = self._registered_entries(watch)
            followups = {"items": [], "scope": "registered_dossier_archive_events_shown_separately", "lifecycle_estimated": False}
            scan = None
            with self.db() as db:
                seeds = self._note_seeds(db, id)
            for personal in seeds:
                if (personal["origin_definition_revision"] != watch["revision"]
                        or personal.get("target_definition_hash") != watch["definition_hash"]):
                    personal["relation"] = "origin_for_previous_definition"
                    personal["target_definition_current"] = False
                else:
                    personal["target_definition_current"] = True
                if not any(e["id"] == personal["id"] for e in entries):
                    entries.append(personal)
            seed = seeds[0] if seeds else None
        evidence_watch = scan["definition"] if scan else watch
        stale = bool(scan and scan["definition_revision"] != watch["revision"])
        timeline = self._timeline(entries, archive)
        pub = timeline["publication_events"]
        available = [e for e in timeline["availability_events"] if e["kind"] != "personal_note_created"]
        earliest = {"publication": pub[0] if pub else None, "availability": available[0] if available else None,
                    "scope": "earliest_keyword_candidate_in_frozen_selected_saved_evidence_not_historical_origin" if watch["kind"] == "topic" else "earliest_registered_development_evidence_not_historical_origin"} if entries else None
        eligible = {e["id"] for e in entries if e["relation"] in {"same_claim", "counterargument"}}
        reviewed_pub = [e for e in pub if e["evidence_id"] in eligible]
        reviewed_available = [e for e in available if e["evidence_id"] in eligible]
        reviewed = {"publication": reviewed_pub[0] if reviewed_pub else None, "availability": reviewed_available[0] if reviewed_available else None,
                    "scope": "local_personal_relationship_annotation_not_independent_gold" if watch["kind"] == "topic" else "registered_development_links_not_independent_gold"} if eligible else None
        gaps = ["最早已采证据不等于历史起源；没有原始出处就保持未知。",
                "当前材料以半导体为主，旧资料未必属于当前采集清单；扫描没有执行清单或发起新请求。",
                "词组命中、同文、引用/转发与作者采用不同；候选命中须复核，引用边不表示赞同。",
                "缺固定完整日频面板及独立中文编码，不能把回看篇数作为正式关注度A或把互动量当采用。",
                "ETF业务/持仓暴露、连续冻结特征与样本外检验未就绪，相关系数、因果影响和预测保持未知。",
                "没有观测到新增材料不能证明叙事衰减或消亡。"]
        if not any(e.get("source_kind") != "personal_discovery_seed_not_market_document" for e in entries):
            gaps.insert(0, "当前尚无匹配且已保存的正文证据；不能据此认定叙事不存在。")
        if stale:
            gaps.insert(0, "观察定义已改变，展示上一版冻结扫描；复核关系不适用于新定义，请重新扫描。")
        if symbol is None:
            symbol = next((s for s in evidence_watch["symbols"] if s in {r["symbol"] for r in self._watchlist()}), None)
        association = {"correlation": None, "lag": None, "causal_effect": None, "forecast_probability": None,
                       "status": "requirements_not_met", "reason": "叙事连续特征、面板覆盖和ETF暴露尚未核验；曲线先后或相似不表示影响。",
                       "eligible_for_forecast": False}
        return {"schema_version": "personal-narrative-tracking-v0.1", "watch": watch, "scan": scan_summary,
                "evidence_watch": evidence_watch, "definition_stale": stale,
                "evidence": [public_evidence(e) for e in entries], "earliest_observed": earliest,
                "earliest_candidate": earliest, "earliest_reviewed": reviewed,
                "current_definition_earliest_reviewed": None if stale else reviewed, "historical_origin": None,
                "lifecycle": {"status": "watching_unverified", "born_at": None, "growing_at": None, "faded_at": None, "extinct_at": None},
                "timeline": timeline, "spread": self._spread(entries), "graph": self._graph(evidence_watch, entries),
                "followups": followups,
                "personal_seed": public_evidence(seed) if seed else None,
                "personal_seeds": [public_evidence(s) for s in seeds],
                "observational_series": self._observational_series(entries),
                "metric_readiness": self._metric_readiness(),
                "explanation_graph": self._explanation_graph(evidence_watch, entries),
                "etf_links": evidence_watch.get("observation_links", []) if evidence_watch["kind"] == "registered" else [{"symbol": s, "reason": evidence_watch["reason"], "definition_revision": evidence_watch["revision"], "relationship": "user_observation_hypothesis", "exposure_verified": False, "causal_effect_estimated": False} for s in evidence_watch["symbols"]],
                "etf_alignment": self._alignment(symbol, entries, timeline), "association": association,
                "formal_metrics": {"A": None, "S": None, "G": None}, "gaps": gaps, "model_calls": 0,
                "external_requests": 0, "catalogue_mutated": False, "human_gold": False}

    def document(self, id, evidence_id, scan_id=None):
        if not isinstance(id, str) or len(id) > 150:
            raise ValueError("需要已保存观察或档案身份")
        if not isinstance(evidence_id, str) or not re.fullmatch(r"evidence-[a-f0-9]{24}", evidence_id):
            raise ValueError("需要冻结证据身份")
        if id.startswith("topic-"):
            with self.db() as db:
                watch = self._personal(db, id)
                scan = self._scan(db, watch, scan_id)
                seeds = self._note_seeds(db, id)
                if scan is None and not any(seed["id"] == evidence_id for seed in seeds):
                    raise ValueError("观察尚未读取已存证据")
                entries = self._reviews(db, scan) if scan else []
                for seed in seeds:
                    if not any(e["id"] == seed["id"] for e in entries):
                        entries.append(seed)
                identity = scan["id"] if scan else None
        else:
            watch = self._registered(id)
            # Saved snapshots and excerpts can carry the original archive-based ID.
            legacy = isinstance(scan_id, str) and re.fullmatch(r"[a-f0-9]{64}", scan_id) is not None
            entries, summary, _ = self._registered_entries(watch, legacy_archive=legacy)
            identity = summary["id"]
            if scan_id is not None and scan_id != identity:
                raise ValueError("档案快照已变化，请重新打开")
            with self.db() as db:
                seeds = self._note_seeds(db, id)
            for seed in seeds:
                seed["target_definition_current"] = (seed["origin_definition_revision"] == watch["revision"]
                                                     and seed.get("target_definition_hash") == watch["definition_hash"])
                if not seed["target_definition_current"]:
                    seed["relation"] = "origin_for_previous_definition"
            entries.extend(seeds)
        row = next((e for e in entries if e["id"] == evidence_id), None)
        if not row:
            raise ValueError("这份证据不属于当前观察与扫描")
        return {"watch_id": id, "scan_id": identity, "document": row, "model_calls": 0,
                "catalogue_mutated": False, "external_requests": 0}

    def forecast_candidates(self, id):
        """Expose the frozen source references without promoting tracking labels."""
        with self.db() as db:
            watch = self._personal(db, id)
            scan = self._scan(db, watch)
            if scan is None or scan["definition_revision"] != watch["revision"]:
                raise ValueError("请先按当前叙事定义扫描已存原文")
            return watch, scan["id"], [public_evidence(e) for e in scan["evidence"]
                if e.get("source_kind") != "personal_discovery_seed_not_market_document"
                and e.get("evidence_kind") != "personal_material"]
