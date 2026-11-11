"""Private, immutable reading/listening notes and quoted narrative candidates.

Notes discover user interests. They are never a market attention denominator,
an authenticated investor panel, a podcast transcript or a validated narrative.
This module performs no network or model calls.
"""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from backend.product.etf_onboarding import safe_url, stamp

CN = timezone(timedelta(hours=8))
KINDS = {"idea", "pasted_excerpt", "saved_excerpt", "podcast_note"}
STANCES = {"endorsed", "reported", "questioned", "rejected", "conditional", "unclear"}
REVIEW_STATUSES = {"pending", "returned", "accepted"}
PERSONAL_RELATIONSHIPS = {"support", "counterargument", "conditional", "related", "undetermined"}
CANDIDATE_FIELDS = {"title", "proposition", "cause", "effect", "condition", "horizon", "stance", "attribution", "term_groups", "quote", "start", "end"}
ANSWER_FIELDS = {"note_id", "note_hash", "candidates", "limitations"}
MAX_NOTES = 200
MAX_EXTRACTIONS_PER_NOTE = 10
TIME_PRECISIONS = {"day", "date_only", "minute", "second", "millisecond", "microsecond", "unknown"}


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(value.encode("utf8")).hexdigest()


def _bounded(value, label, maximum, minimum=0, strip=False):
    if (not isinstance(value, str) or len(value) > maximum or len(value.strip()) < minimum
            or any(ord(c) < 32 and c not in "\n\t\r" for c in value)):
        raise ValueError(label + "需要有界文字")
    return value.strip() if strip else value


def _identifier(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(re.escape(prefix) + r"-[a-f0-9]{24}", value):
        raise ValueError("随记身份不合法")
    return value


def _string_schema(maximum, minimum=0):
    return {"type": "string", "minLength": minimum, "maxLength": maximum}


def _calendar_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        date.fromisoformat(value)
        return value
    except ValueError:
        return None


ANSWER_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": sorted(ANSWER_FIELDS),
    "properties": {
        "note_id": {"type": "string", "pattern": "^note-[a-f0-9]{24}$"},
        "note_hash": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        "limitations": {"type": "array", "maxItems": 10, "items": _string_schema(500, 1)},
        "candidates": {"type": "array", "maxItems": 3, "items": {
            "type": "object", "additionalProperties": False, "required": sorted(CANDIDATE_FIELDS),
            "properties": {
                **{key: _string_schema(cap, 1) for key, cap in {"title": 120, "proposition": 1000, "cause": 300, "effect": 300, "quote": 6000, "attribution": 300}.items()},
                "condition": _string_schema(500), "horizon": _string_schema(300),
                "stance": {"type": "string", "enum": sorted(STANCES)},
                "term_groups": {"type": "array", "minItems": 1, "maxItems": 4,
                    "items": {"type": "array", "minItems": 1, "maxItems": 12, "items": _string_schema(40, 1)}},
                "start": {"type": "integer", "minimum": 0}, "end": {"type": "integer", "minimum": 1},
            },
        }},
    },
}


class NarrativeNotes:
    def __init__(self, root, resolver, tracking, clock=None, path=None):
        self.root = Path(root).resolve()
        self.path = Path(path).resolve() if path else self.root / ".private-social" / "narrative-notes" / "notes.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.resolver, self.tracking = resolver, tracking
        self.clock = clock or (lambda: datetime.now(CN).isoformat())
        with self.db() as db:
            for table in ("notes", "extractions", "confirmations", "candidate_reviews"):
                db.execute(f"CREATE TABLE IF NOT EXISTS {table}(id TEXT PRIMARY KEY, note_id TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL, payload_hash TEXT NOT NULL)")
                for operation in ("UPDATE", "DELETE"):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable personal note record'); END")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_confirmation_per_note ON confirmations(note_id)")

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
        if isinstance(value, datetime):
            value = value.isoformat()
        if not stamp(value):
            raise ValueError("随记需要带时区的记录时间")
        return value

    @staticmethod
    def _read(row):
        if row is None:
            raise ValueError("没有这个随记记录")
        if digest(row["payload"]) != row["payload_hash"]:
            raise ValueError("随记记录完整性检查失败")
        payload = json.loads(row["payload"])
        if not isinstance(payload, dict) or payload.get("id") != row["id"] or payload.get("created_at") != row["created_at"]:
            raise ValueError("随记记录身份检查失败")
        if payload.get("note_id", payload["id"]) != row["note_id"]:
            raise ValueError("随记关联身份检查失败")
        if "text" in payload and digest(payload["text"]) != payload.get("note_hash"):
            raise ValueError("随记文字哈希检查失败")
        return payload

    @staticmethod
    def _insert(db, table, payload):
        encoded = pack(payload)
        db.execute(f"INSERT INTO {table}(id,note_id,created_at,payload,payload_hash) VALUES(?,?,?,?,?)",
                   (payload["id"], payload.get("note_id", payload["id"]), payload["created_at"], encoded, digest(encoded)))

    def _note(self, db, identifier):
        _identifier(identifier, "note")
        return self._read(db.execute("SELECT * FROM notes WHERE id=?", (identifier,)).fetchone())

    def _source(self, selection):
        if not isinstance(selection, dict) or len(pack(selection).encode("utf8")) > 4000:
            raise ValueError("需要已保存信源的准确身份")
        source = self.resolver(selection)
        if not isinstance(source, dict):
            raise ValueError("信源没有准确保存版本")
        body = source.get("body")
        if not isinstance(body, str) or len(body) > 200_000 or digest(body) != source.get("body_hash"):
            raise ValueError("信源正文哈希检查失败")
        canonical_selection = source.get("selection")
        if not isinstance(canonical_selection, dict) or len(pack(canonical_selection).encode("utf8")) > 4000:
            raise ValueError("信源缺少准确版本身份")
        # Only the resolver's validated identity is retained. Neither request
        # headers nor arbitrary caller-supplied source fields enter storage.
        if re.search(r'"[^"\\]*(?:cookie|token|password|secret|session)[^"\\]*"\s*:', pack(canonical_selection), re.I):
            raise ValueError("信源身份不能包含登录配置")
        metadata = {"title": _bounded(source.get("title") or "", "信源标题", 500),
                    "url": safe_url(source.get("url")),
                    "source_name": _bounded(source.get("source_name") or "", "信源名称", 200),
                    "published_at": stamp(source.get("published_at")),
                    "published_date": _calendar_day(source.get("published_date")),
                    "time_precision": source.get("time_precision") if isinstance(source.get("time_precision"), str) and source["time_precision"] in TIME_PRECISIONS else None,
                    "captured_at": stamp(source.get("captured_at")),
                    "available_at": stamp(source.get("available_at")),
                    "edited_at": stamp(source.get("edited_at")),
                    "body_kind": _bounded(source.get("body_kind") or "saved_text", "正文类型", 100, 1),
                    "feed_kind": _bounded(source.get("feed_kind") or "", "订阅类型", 40),
                    "selection": json.loads(pack(canonical_selection)), "body_hash": digest(body)}
        # Publication/edit metadata remain separate reported facts. A conflict
        # is labelled rather than silently replacing one date with another.
        metadata["chronology_status"] = "source_capture_unknown"
        if metadata["captured_at"]:
            captured = datetime.fromisoformat(metadata["captured_at"].replace("Z", "+00:00"))
            metadata["chronology_status"] = "no_observed_timestamp_contradiction"
            if metadata["published_at"] and datetime.fromisoformat(metadata["published_at"].replace("Z", "+00:00")) > captured:
                metadata["chronology_status"] = "publication_after_capture"
            elif metadata["published_date"] and date.fromisoformat(metadata["published_date"]) > captured.astimezone(CN).date():
                metadata["chronology_status"] = "publication_day_after_capture"
            elif metadata["edited_at"] and datetime.fromisoformat(metadata["edited_at"].replace("Z", "+00:00")) > captured:
                metadata["chronology_status"] = "edit_after_capture"
        return body, metadata

    def create(self, kind, text, comment, selection, source_start, source_end, playback_seconds):
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError("随记类型不支持")
        text = _bounded(text, "随记正文", 6000, 1)
        comment = _bounded(comment, "个人批注", 2000)
        source = None
        if kind in {"idea", "pasted_excerpt"}:
            if selection is not None or source_start is not None or source_end is not None or playback_seconds is not None:
                raise ValueError("构想与粘贴文字不具有已核验信源位置")
        else:
            body, source = self._source(selection)
            if kind == "saved_excerpt":
                if (type(source_start) is not int or type(source_end) is not int or not 0 <= source_start < source_end <= len(body)
                        or body[source_start:source_end] != text or playback_seconds is not None):
                    raise ValueError("摘录须与已保存正文和准确位置一致")
            else:
                if source["selection"].get("kind") != "subscription" or source["feed_kind"] != "podcast":
                    raise ValueError("播客随记须关联准确订阅版本")
                if (source_start is not None or source_end is not None or isinstance(playback_seconds, bool)
                        or not isinstance(playback_seconds, (int, float)) or not math.isfinite(playback_seconds)
                        or not 0 <= playback_seconds <= 604800):
                    raise ValueError("播客随记需要真实且有界的播放位置")
                playback_seconds = float(playback_seconds)
        created_at = self.now()
        if source:
            cutoff = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            if any(datetime.fromisoformat(source[key].replace("Z", "+00:00")) > cutoff
                   for key in ("captured_at", "available_at") if source[key]):
                raise ValueError("信源保存或可用时间晚于随记时间，不能提前引用该版本")
        note = {"id": "note-" + uuid4().hex[:24], "kind": kind, "text": text, "comment": comment,
                "created_at": created_at, "note_hash": digest(text), "source": source,
                "source_start": source_start, "source_end": source_end, "playback_seconds": playback_seconds,
                "quote_kind": {"idea": "user_idea", "pasted_excerpt": "user_pasted_unverified",
                               "saved_excerpt": "saved_text_exact", "podcast_note": "user_hearing_paraphrase"}[kind],
                "market_denominator_eligible": False}
        with self.db() as db:
            if db.execute("SELECT COUNT(*) FROM notes").fetchone()[0] >= MAX_NOTES:
                raise ValueError("首版最多保存200条随记")
            self._insert(db, "notes", note)
        return {"note": note}

    def list(self):
        with self.db() as db:
            items = []
            for row in db.execute("SELECT * FROM notes ORDER BY created_at DESC,rowid DESC LIMIT ?", (MAX_NOTES,)).fetchall():
                note = self._read(row)
                extraction_row = db.execute("SELECT * FROM extractions WHERE note_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1", (note["id"],)).fetchone()
                confirmation_row = db.execute("SELECT * FROM confirmations WHERE note_id=?", (note["id"],)).fetchone()
                reviews = self._candidate_reviews(db, note["id"])
                latest = self._read(extraction_row) if extraction_row else None
                current_reviews = {}
                for review in reviews:
                    if latest and review["extraction_id"] == latest["id"]:
                        current_reviews.setdefault(review["candidate_index"], review)
                items.append({**note, "latest_extraction": latest,
                              "confirmation": self._read(confirmation_row) if confirmation_row else None,
                              "candidate_review_summary": [{k: v for k, v in review.items() if k != "candidate"} for review in current_reviews.values()],
                              "candidate_review_count": len(reviews)})
        return {"items": items, "count": len(items)}

    def get(self, identifier):
        with self.db() as db:
            note = self._note(db, identifier)
            extractions = [self._read(row) for row in db.execute("SELECT * FROM extractions WHERE note_id=? ORDER BY created_at DESC,rowid DESC", (identifier,)).fetchall()]
            confirmation_row = db.execute("SELECT * FROM confirmations WHERE note_id=?", (identifier,)).fetchone()
            reviews = self._candidate_reviews(db, identifier)
        return {"note": note, "extractions": extractions, "confirmation": self._read(confirmation_row) if confirmation_row else None,
                "candidate_reviews": reviews}

    def _candidate_reviews(self, db, note_id):
        return [self._read(row) for row in db.execute(
            "SELECT * FROM candidate_reviews WHERE note_id=? ORDER BY rowid DESC", (note_id,)).fetchall()]

    def review(self, note_id, extraction_id, candidate_index, candidate, status, reason, expected_revision):
        """Append a human correction without altering model output or its quote.

        Revision is scoped to one immutable model candidate. Acceptance records
        a personal semantic judgement, never independent source gold or N.
        """
        _identifier(extraction_id, "extract")
        if type(candidate_index) is not int or not 0 <= candidate_index <= 2:
            raise ValueError("请选择一个候选叙事")
        if not isinstance(status, str) or status not in REVIEW_STATUSES:
            raise ValueError("需要待定、退回或确认的复核状态")
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("需要准确的候选复核版本")
        reason = _bounded(reason, "复核理由", 1000, 1, strip=True)
        with self.db() as db:
            note = self._note(db, note_id)
            extraction = self._read(db.execute("SELECT * FROM extractions WHERE id=? AND note_id=?", (extraction_id, note_id)).fetchone())
            original = self.validate_answer(note, {key: extraction[key] for key in ANSWER_FIELDS})
            if candidate_index >= len(original["candidates"]):
                raise ValueError("没有这个候选叙事")
            if db.execute("SELECT 1 FROM confirmations WHERE note_id=?", (note_id,)).fetchone():
                raise ValueError("随记已入档，不能修改既有确认；请记录新的补充材料")
            if hasattr(self.tracking, "note_origin") and self.tracking.note_origin(note_id) is not None:
                raise ValueError("叙事关联已提交，随记确认回执待恢复；请按原复核版本重试入档，不要改写已提交版本")
            current = next((r for r in self._candidate_reviews(db, note_id)
                            if r["extraction_id"] == extraction_id and r["candidate_index"] == candidate_index), None)
            if expected_revision != (current["revision"] if current else 0):
                raise ValueError("候选复核版本已变化，请刷新后重新核对")
            if current and current["revision"] >= 50:
                raise ValueError("每个候选首版最多保存50次复核")
            clean = self.validate_answer(note, {"note_id": note_id, "note_hash": note["note_hash"],
                                               "candidates": [candidate], "limitations": []})["candidates"][0]
            model_candidate = original["candidates"][candidate_index]
            if any(clean[key] != model_candidate[key] for key in ("quote", "start", "end")):
                raise ValueError("复核不能改动模型原句或Unicode位置；请另记准确片段")
            review = {"id": "candidate-review-" + uuid4().hex[:24], "note_id": note_id, "note_hash": note["note_hash"],
                      "extraction_id": extraction_id, "candidate_index": candidate_index,
                      "revision": expected_revision + 1, "previous_review_id": current["id"] if current else None,
                      "status": status, "reason": reason, "candidate": clean,
                      "original_candidate_hash": digest(pack(model_candidate)), "created_at": self.now(),
                      "actor": "local_interface_candidate_review", "reviewer_kind": "identity_unverified_local_annotation",
                      "human_gold": False, "market_denominator_eligible": False}
            if datetime.fromisoformat(review["created_at"].replace("Z", "+00:00")) < datetime.fromisoformat(extraction["created_at"].replace("Z", "+00:00")):
                raise ValueError("复核时间不能早于模型提取时间")
            self._insert(db, "candidate_reviews", review)
        return {"review": review, "model_calls": 0, "catalogue_mutated": False}

    @staticmethod
    def validate_answer(note, answer):
        if not isinstance(answer, dict) or set(answer) != ANSWER_FIELDS:
            raise ValueError("模型结果结构不完整")
        if answer["note_id"] != note["id"] or answer["note_hash"] != note["note_hash"]:
            raise ValueError("模型结果引用了其他随记或旧版本")
        candidates, limitations = answer["candidates"], answer["limitations"]
        if not isinstance(candidates, list) or len(candidates) > 3:
            raise ValueError("一条随记最多提供3个候选叙事")
        if not isinstance(limitations, list) or len(limitations) > 10:
            raise ValueError("模型结果需要有界局限说明")
        clean_limits = [_bounded(value, "局限说明", 500, 1) for value in limitations]
        clean_candidates = []
        for candidate in candidates:
            if not isinstance(candidate, dict) or set(candidate) != CANDIDATE_FIELDS:
                raise ValueError("候选叙事结构不完整")
            clean = {key: _bounded(candidate[key], key, cap, minimum, strip=key != "quote")
                     for key, cap, minimum in (("title", 120, 1), ("proposition", 1000, 1), ("cause", 300, 1),
                        ("effect", 300, 1), ("condition", 500, 0), ("horizon", 300, 0), ("attribution", 300, 1), ("quote", 6000, 1))}
            if not isinstance(candidate["stance"], str) or candidate["stance"] not in STANCES:
                raise ValueError("候选叙事立场不支持")
            start, end = candidate["start"], candidate["end"]
            if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(note["text"]) or note["text"][start:end] != clean["quote"]:
                raise ValueError("候选叙事引文须与随记的Unicode位置准确一致")
            allowed_labels = {"未注明"}
            if note["kind"] == "idea":
                allowed_labels.add("用户构想")
                if clean["attribution"] != "用户构想":
                    raise ValueError("用户构想不能标记为信源原话")
            if note["kind"] == "podcast_note":
                allowed_labels.add("用户听后转述")
                if clean["attribution"] != "用户听后转述":
                    raise ValueError("播客随记不能标记为已核验转录")
            if clean["attribution"] not in allowed_labels and clean["attribution"] not in clean["quote"]:
                raise ValueError("归属只能引用随记原文或明确未知，不能编造作者")
            groups = candidate["term_groups"]
            if not isinstance(groups, list) or not 1 <= len(groups) <= 4:
                raise ValueError("候选需要1至4组召回词")
            clean_groups = []
            for group in groups:
                if not isinstance(group, list) or not 1 <= len(group) <= 12:
                    raise ValueError("每组需要1至12个召回词")
                terms = [_bounded(term, "召回词", 40, 1, strip=True) for term in group]
                if any(re.search(r"[\r\n\t:/\\<>]", term) for term in terms) or len({term.casefold() for term in terms}) != len(terms):
                    raise ValueError("召回词须是不重复的文字")
                clean_groups.append(terms)
            clean.update(stance=candidate["stance"], term_groups=clean_groups, start=start, end=end)
            if clean in clean_candidates:
                raise ValueError("同一次提取不能重复提供候选")
            clean_candidates.append(clean)
        return {"note_id": note["id"], "note_hash": note["note_hash"], "candidates": clean_candidates, "limitations": clean_limits}

    def add_extraction(self, note_id, answer, report_ref=None):
        if report_ref is not None and (not isinstance(report_ref, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", report_ref)
                                       or report_ref in {".", ".."}):
            raise ValueError("提取报告身份须为本地安全名称")
        with self.db() as db:
            note = self._note(db, note_id)
            clean = self.validate_answer(note, answer)
            if db.execute("SELECT COUNT(*) FROM extractions WHERE note_id=?", (note_id,)).fetchone()[0] >= MAX_EXTRACTIONS_PER_NOTE:
                raise ValueError("首版每条随记最多保留10次提取")
            extraction = {**clean, "id": "extract-" + uuid4().hex[:24], "created_at": self.now(),
                          "report_ref": report_ref, "semantic_status": "model_candidate_pending_user_confirmation", "human_gold": False}
            self._insert(db, "extractions", extraction)
        return {"extraction": extraction}

    def confirm(self, note_id, extraction_id, candidate_index, symbols, reason, watch_id=None, expected_revision=None,
                review_id=None, relationship_tag=None, relationship_reason=None, expected_definition_hash=None):
        _identifier(extraction_id, "extract")
        attaching = watch_id is not None or expected_revision is not None
        if attaching:
            if not isinstance(watch_id, str) or not 1 <= len(watch_id) <= 150:
                raise ValueError("关联需要准确的叙事身份")
            if type(expected_revision) is not int or expected_revision < 1:
                raise ValueError("关联现有观察需要准确的定义版本")
            if not watch_id.startswith("topic-") and (not isinstance(expected_definition_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_definition_hash)):
                raise ValueError("关联已建档叙事需要准确的定义哈希")
        elif expected_definition_hash is not None:
            raise ValueError("定义哈希需要与关联目标一起提供")
        if review_id is not None:
            _identifier(review_id, "candidate-review")
        if relationship_tag is not None:
            if not attaching or not isinstance(relationship_tag, str) or relationship_tag not in PERSONAL_RELATIONSHIPS:
                raise ValueError("需要有界的个人材料关系标签与关联目标")
            relationship_reason = _bounded(relationship_reason, "材料关系理由", 1000, 1, strip=True)
        elif relationship_reason is not None:
            raise ValueError("材料关系理由需要明确的个人标签")
        if type(candidate_index) is not int or not 0 <= candidate_index <= 2:
            raise ValueError("请选择一个候选叙事")
        if not isinstance(symbols, list) or len(symbols) > 8 or any(not isinstance(s, str) for s in symbols) or len(set(symbols)) != len(symbols):
            raise ValueError("需要有界且不重复的ETF列表")
        reason = _bounded(reason, "观察理由", 500, strip=True)
        with self.db() as db:
            note = self._note(db, note_id)
            extraction = self._read(db.execute("SELECT * FROM extractions WHERE id=? AND note_id=?", (extraction_id, note_id)).fetchone())
            # Reading again validates the immutable candidate reference even if
            # storage was modified outside this service.
            clean = self.validate_answer(note, {key: extraction[key] for key in ANSWER_FIELDS})
            if candidate_index >= len(clean["candidates"]):
                raise ValueError("没有这个候选叙事")
            reviews = [r for r in self._candidate_reviews(db, note_id)
                       if r["extraction_id"] == extraction_id and r["candidate_index"] == candidate_index]
            review = None
            if review_id is not None:
                review = next((r for r in reviews if r["id"] == review_id), None)
                if not review or review != reviews[0] or review["status"] != "accepted":
                    raise ValueError("只能使用当前已确认的候选复核版本入档")
                if (review["note_hash"] != note["note_hash"]
                        or review["original_candidate_hash"] != digest(pack(clean["candidates"][candidate_index]))):
                    raise ValueError("候选复核与冻结模型原件不一致")
            elif reviews:
                raise ValueError("已有人工复核，入档须明确绑定当前已确认的复核版本")
            existing_row = db.execute("SELECT * FROM confirmations WHERE note_id=?", (note_id,)).fetchone()
            if existing_row:
                existing = self._read(existing_row)
                if existing.get("action") == "attach_material":
                    raise ValueError("这份随记已作为个人材料入档，不能改为模型候选确认")
                if (existing["extraction_id"], existing["candidate_index"], existing["symbols"], existing["reason"]) != (extraction_id, candidate_index, symbols, reason):
                    raise ValueError("这条随记已确认，不能改变历史确认结果")
                if attaching and (existing["watch_id"] != watch_id or existing.get("bound_revision") != expected_revision):
                    raise ValueError("这条随记已经关联其他观察或定义版本")
                if (existing.get("review_id") != review_id or existing.get("personal_relationship_tag") != relationship_tag
                        or existing.get("personal_relationship_reason") != relationship_reason
                        or (expected_definition_hash is not None and existing.get("target_definition_hash") != expected_definition_hash)):
                    raise ValueError("这条随记已确认，不能改变冻结复核或材料关系")
                return {"confirmation": existing, "watch": self.tracking.get_watch(existing["watch_id"]) if hasattr(self.tracking, "get_watch") else {"id": existing["watch_id"]}}
            candidate = review["candidate"] if review else clean["candidates"][candidate_index]
            values = {key: candidate[key] for key in ("title", "proposition", "term_groups", "cause", "effect")}
            values.update(symbols=symbols, reason=reason)
            # Tracking owns an atomic watch+definition+origin transaction and
            # an idempotency key. A failure writes neither an orphan watch nor
            # a confirmation; replay after a notes-DB failure finds that watch.
            confirmation_key = "note-confirm-" + digest(note_id)[:24]
            confirmed_at = self.now()
            extras = {"candidate_review": review} if review is not None else {}
            if relationship_tag is not None:
                extras.update(relationship_tag=relationship_tag, relationship_reason=relationship_reason)
            if expected_definition_hash is not None:
                extras["expected_definition_hash"] = expected_definition_hash
            if attaching:
                result = self.tracking.attach_from_note(values, note, extraction, candidate, confirmation_key, watch_id, expected_revision, **extras)
            else:
                result = self.tracking.create_from_note(values, note, extraction, candidate, confirmation_key, **extras)
            watch = result["watch"]
            if not isinstance(watch, dict) or (attaching and watch.get("id") != watch_id) or (not attaching and not re.fullmatch(r"topic-[a-f0-9]{24}", str(watch.get("id")))):
                raise ValueError("追踪服务没有返回准确的叙事身份")
            origin = result.get("origin_link")
            if origin is not None and (not isinstance(origin, dict) or origin.get("note_id") != note_id
                    or origin.get("extraction_id") != extraction_id or type(origin.get("candidate_index")) is not int or origin["candidate_index"] != candidate_index
                    or origin.get("review_id") != review_id or origin.get("watch_id") != watch["id"]
                    or type(origin.get("bound_revision")) is not int or origin["bound_revision"] < 1
                    or (relationship_tag is not None and (origin.get("personal_relationship_tag") != relationship_tag
                                                         or origin.get("personal_relationship_reason") != relationship_reason))
                    or (expected_definition_hash is not None and origin.get("target_definition_hash") != expected_definition_hash)):
                raise ValueError("追踪服务冻结原件回执身份不一致")
            bound_revision = origin["bound_revision"] if origin is not None else watch.get("revision")
            if attaching and (watch["id"] != watch_id or bound_revision != expected_revision):
                raise ValueError("追踪服务返回了其他观察或定义版本")
            confirmation = {"id": "confirm-" + uuid4().hex[:24], "note_id": note_id,
                            "extraction_id": extraction_id, "candidate_index": candidate_index,
                            "watch_id": watch["id"], "created_at": confirmed_at, "symbols": symbols, "reason": reason,
                            "action": "attach" if attaching else "new", "bound_revision": bound_revision,
                            "relationship": "user_selected_related_material_hypothesis" if attaching else "user_confirmed_model_candidate",
                            "actor": "local_interface_confirmation", "reviewer_kind": "identity_unverified_local_annotation",
                            "status": "user_confirmed_personal_observation_hypothesis", "human_gold": False,
                            "market_denominator_eligible": False}
            if review is not None:
                confirmation.update(review_id=review["id"], review_revision=review["revision"], candidate=candidate,
                                    original_candidate_hash=review["original_candidate_hash"])
            if relationship_tag is not None:
                confirmation.update(personal_relationship_tag=relationship_tag, personal_relationship_reason=relationship_reason)
            if attaching:
                confirmation["target_definition_hash"] = result.get("origin_link", {}).get("target_definition_hash") or expected_definition_hash
            self._insert(db, "confirmations", confirmation)
        return {"confirmation": confirmation, "watch": watch}

    def attach_material(self, note_id, watch_id, expected_revision, relationship_tag, relationship_reason,
                        expected_definition_hash=None):
        """Personally attach context or counterevidence without a model call.

        Absence of a causal model candidate does not prevent retaining useful
        material. This action does not assert a quoted causal explanation.
        """
        if not isinstance(watch_id, str) or not 1 <= len(watch_id) <= 150 or type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("材料关联需要准确的叙事与定义版本")
        if not isinstance(relationship_tag, str) or relationship_tag not in PERSONAL_RELATIONSHIPS:
            raise ValueError("需要明确的个人材料关系标签")
        relationship_reason = _bounded(relationship_reason, "材料关系理由", 1000, 1, strip=True)
        if not watch_id.startswith("topic-") and (not isinstance(expected_definition_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_definition_hash)):
            raise ValueError("关联已建档叙事需要准确的定义哈希")
        with self.db() as db:
            note = self._note(db, note_id)
            existing_row = db.execute("SELECT * FROM confirmations WHERE note_id=?", (note_id,)).fetchone()
            if existing_row:
                existing = self._read(existing_row)
                if (existing.get("action") != "attach_material" or existing["watch_id"] != watch_id
                        or existing.get("bound_revision") != expected_revision
                        or existing.get("personal_relationship_tag") != relationship_tag
                        or existing.get("personal_relationship_reason") != relationship_reason
                        or (expected_definition_hash is not None and existing.get("target_definition_hash") != expected_definition_hash)):
                    raise ValueError("这份随记已入档，不能改变历史动作、目标或材料关系")
                return {"confirmation": existing, "watch": self.tracking.get_watch(existing["watch_id"])}
            result = self.tracking.attach_material(note, "note-confirm-" + digest(note_id)[:24], watch_id, expected_revision,
                                                   relationship_tag, relationship_reason, expected_definition_hash)
            watch = result["watch"]
            origin = result.get("origin_link")
            if (not isinstance(watch, dict) or watch.get("id") != watch_id or not isinstance(origin, dict)
                    or origin.get("note_id") != note_id or origin.get("watch_id") != watch_id
                    or origin.get("kind") != "personal_material" or type(origin.get("bound_revision")) is not int or origin["bound_revision"] != expected_revision
                    or origin.get("personal_relationship_tag") != relationship_tag
                    or origin.get("personal_relationship_reason") != relationship_reason
                    or (expected_definition_hash is not None and origin.get("target_definition_hash") != expected_definition_hash)):
                raise ValueError("追踪服务返回了其他叙事或定义版本")
            confirmation = {"id": "confirm-" + uuid4().hex[:24], "note_id": note_id, "note_hash": note["note_hash"],
                            "watch_id": watch_id, "created_at": self.now(), "action": "attach_material", "bound_revision": expected_revision,
                            "target_definition_hash": result["origin_link"]["target_definition_hash"],
                            "personal_relationship_tag": relationship_tag, "personal_relationship_reason": relationship_reason,
                            "relationship": "user_annotated_personal_relationship", "status": "personal_material_not_model_explanation",
                            "actor": "local_interface_material_attachment", "reviewer_kind": "identity_unverified_local_annotation",
                            "human_gold": False, "market_denominator_eligible": False}
            self._insert(db, "confirmations", confirmation)
        return {"confirmation": confirmation, "watch": watch}
