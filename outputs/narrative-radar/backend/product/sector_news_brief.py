"""Evidence-bound, verbatim daily ETF news briefs.

This layer never collects sources, calls a model or turns a search excerpt into
article text.  Publication dates must already have passed the collector's page
check.  A brief is a separate discovery product, not a narrative measurement.
"""
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from backend.product.etf_onboarding import safe_url
from backend.product.sector_news_web_import import (web_publication_valid, SOURCE_KIND, MACHINE_SOURCE_KIND, IDENTITY_STATUS,
    PROFILE_VERSION, validate_news_profile, profile_binding, profile_title)


VERSION = "sector-news-brief-v1"
GENERIC_VERSION = "sector-news-brief-v2"
CN = timezone(timedelta(hours=8))
TERMINAL = {"completed", "partial", "failed", "interrupted"}
SECTOR = "semiconductor"
ETF = ["159995.SZ"]
MAX_DOCUMENTS = 500
MAX_ITEMS = 24
MAX_QUOTE = 6000
MAX_SHORT_QUOTE = 25
GROUPS = (
    ("policy", "政策与制度", ("政策", "国务院", "工信部", "监管", "补贴", "出口管制")),
    ("industry", "行业与产业链", ("产能", "产业链", "晶圆", "设备", "材料", "封装", "制程", "订单", "供需")),
    ("company", "公司动态", ("公司", "股份", "财报", "业绩", "营收", "净利润", "收购", "并购")),
    ("other", "当日资讯", ()),
)
SENTENCE_END = re.compile(r"[。！？!?](?:[\"'”’）)】\]]*)$")


def _pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return sha256((value if isinstance(value, str) else _pack(value)).encode("utf8")).hexdigest()


def _copy(value):
    return json.loads(_pack(value))


def _profile_fields(profile):
    sector, tickers = profile_binding(profile)
    generic = profile.get('schema_version') == PROFILE_VERSION
    fields = {'schema_version': GENERIC_VERSION if generic else VERSION, 'sector_id': sector,
        'etf_tickers': tickers[:], 'title': profile_title(profile)}
    if generic:
        fields['news_profile'] = validate_news_profile(profile)
    return fields


def _validate_header(value):
    """Pure receipt metadata checks; this does not validate source evidence."""
    machine = value.get('generation_mode') == 'machine_source_summary'
    reviewed = value.get('generation_mode') in {'reviewed_source_summary', 'machine_source_summary'}
    if value.get('schema_version') == GENERIC_VERSION:
        expected_fields = _profile_fields(validate_news_profile(value.get('news_profile')))
    else:
        expected_fields = _profile_fields({'sector_id': SECTOR, 'etf_tickers': ETF})
        if 'news_profile' in value:
            raise ValueError('旧版资讯不能伪装成新ETF档案')
    if (any(value.get(key) != val for key, val in expected_fields.items())
            or value.get('generation_mode') not in {'deterministic_verbatim_excerpt', 'reviewed_source_summary', 'machine_source_summary'}
            or value.get('model_calls') != (1 if machine else 0) or value.get('investment_advice') is not False
            or value.get('research_denominator_eligible') is not False or value.get('metric_eligible') is not False
            or value.get('timezone') != 'Asia/Shanghai'):
        raise ValueError('资讯简报边界字段不合法')
    return machine, reviewed


def _identity(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(re.escape(prefix) + r"[a-f0-9]{32}", value):
        raise ValueError("资讯简报身份不合法")
    return value


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("资讯日期需要完整年月日")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError("资讯日期不合法") from None


def _clock(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None and parsed.utcoffset() is not None else None
    except ValueError:
        return None


def _quote(body):
    """Keep contiguous source sentence blocks, including inline-link newlines.

    The saved HTML parser inserts a newline around inline anchors, so one line
    cannot be treated as a paragraph.  Single newlines remain inside the quote;
    only a blank line is a reliable paragraph boundary in this representation.
    """
    short = None
    for block in re.finditer(r"(?s)(?:[^\r\n]|\r?\n(?![ \t]*\r?\n))+", body):
        start, block_end = block.span()
        while start < block_end and body[start].isspace():
            start += 1
        if start == block_end:
            continue
        local_short = None
        for line in re.finditer(r"[^\r\n]+", body[start:block_end]):
            end = start + line.end()
            while end > start and body[end - 1].isspace():
                end -= 1
            if end - start > MAX_QUOTE:
                # A very long physical line can contain several full sentences.
                # Keep only complete boundaries already inside the budget; never
                # cut a long sentence, number, negation or condition in half.
                boundaries = [m.end() for m in re.finditer(r"[。！？!?](?:[\"'”’）)】\]]*)", body[start:start + MAX_QUOTE])]
                end = start + next((n for n in boundaries if n >= 60), boundaries[-1] if boundaries else 0)
                if end > start:
                    candidate = {"start": start, "end": end, "quote": body[start:end]}
                    if end - start >= 60:
                        return candidate
                    local_short = candidate
                break
            if SENTENCE_END.search(body[start:end]):
                candidate = {"start": start, "end": end, "quote": body[start:end]}
                if end - start >= 60:
                    return candidate
                local_short = candidate
        short = short or local_short
    if short is not None:
        return short
    raise ValueError("已保存正文没有可完整摘录的连续句块")


def _excerpt_spans(value, docs, selected=None):
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > MAX_ITEMS:
        raise ValueError("资讯摘录位置需要有界的正文身份映射")
    by_id = {doc["document_id"]: doc for doc in docs}
    result = {}
    for doc_id, span in value.items():
        _identity(doc_id, "sector-doc-")
        doc = by_id.get(doc_id)
        if (doc is None or selected is not None and doc_id not in selected
                or not isinstance(span, dict) or set(span) != {"start", "end"}):
            raise ValueError("资讯摘录必须属于本轮明确选择的正文")
        start, end = span["start"], span["end"]
        if (type(start) is not int or type(end) is not int
                or not 0 <= start < end <= len(doc["body"]) or end - start > MAX_QUOTE
                or not doc["body"][start:end].strip()
                or not SENTENCE_END.search(doc["body"][start:end])
                or start and not doc["body"][start - 1].isspace() and doc["body"][start - 1] not in "。！？!?\"'”’）)】]"):
            raise ValueError("资讯摘录需要完整连续句块及原始Unicode位置")
        result[doc_id] = {"start": start, "end": end}
    return result


def _group(doc, quote):
    if doc.get("source_kind") == MACHINE_SOURCE_KIND and doc.get("machine_category") in {key for key, _, _ in GROUPS}:
        key = doc["machine_category"]
        return key, next(label for candidate, label, _ in GROUPS if candidate == key), []
    if doc.get("source_kind") == SOURCE_KIND and doc.get("reviewed_category") in {key for key, _, _ in GROUPS}:
        key = doc["reviewed_category"]
        return key, next(label for candidate, label, _ in GROUPS if candidate == key), []
    text = doc["title"] + "\n" + quote
    for key, label, words in GROUPS:
        matched = [word for word in words if word in text]
        if matched:
            return key, label, matched
    return "other", "当日资讯", []


def _classification_basis(doc):
    if doc.get("source_kind") == MACHINE_SOURCE_KIND and doc.get("machine_category") in {key for key, _, _ in GROUPS}:
        return "machine_suggested_category"
    return ("editorial_reviewed_category" if doc.get("source_kind") == SOURCE_KIND and doc.get("reviewed_category") in {key for key, _, _ in GROUPS}
            else "literal_keyword_routing_not_semantic_review")


def _checked(doc):
    """Do not substitute capture, edit or search-provider clocks for publication."""
    published = _clock(doc.get("published_at"))
    if doc.get("source_kind") in {SOURCE_KIND, MACHINE_SOURCE_KIND}:
        return published if web_publication_valid(doc) else None
    return published if published and doc.get("page_search_minute_matches") is True else None


def _checked_day(doc):
    if doc.get("source_kind") in {SOURCE_KIND, MACHINE_SOURCE_KIND}:
        return doc.get("published_date") if web_publication_valid(doc) else None
    published = _checked(doc)
    return published.astimezone(CN).date().isoformat() if published else None


def _web_fields(doc):
    if doc.get("source_kind") not in {SOURCE_KIND, MACHINE_SOURCE_KIND}:
        return {}
    value = {key: _copy(doc.get(key)) for key in ("source_kind", "source_identity_status", "published_date",
        "publication_contract", "publication_verification_status", "publication_evidence", "raw_sha256",
        "page_search_minute_matches")}
    if "reviewed_category" in doc:
        value["reviewed_category"] = doc["reviewed_category"]
    if "machine_category" in doc:
        value["machine_category"] = doc["machine_category"]
    return value


def _editorial(items, headline, overview, review_reason):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise ValueError("编辑资讯需要1至24条明确选择的材料")
    for text, cap in ((headline, 500), (overview, 500), (review_reason, 2000)):
        if not isinstance(text, str) or not text.strip() or len(text) > cap or "\x00" in text:
            raise ValueError("编辑标题、概览和复核理由需要有界非空文字")
    seen = set()
    normalized = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"document_id", "summary", "short_quote"}:
            raise ValueError("编辑条目仅接受正文身份、综述和短引位置")
        doc_id = _identity(item["document_id"], "sector-doc-")
        if doc_id in seen:
            raise ValueError("编辑资讯不能重复同一正文")
        seen.add(doc_id)
        summary, span = item["summary"], item["short_quote"]
        if not isinstance(summary, str) or not summary.strip() or len(summary) > 400 or "\x00" in summary:
            raise ValueError("每条编辑综述需要不超过400字的非空文字")
        if (not isinstance(span, dict) or set(span) != {"start", "end"}
                or type(span["start"]) is not int or type(span["end"]) is not int
                or not 0 <= span["start"] < span["end"] or span["end"] - span["start"] > MAX_SHORT_QUOTE):
            raise ValueError("编辑短引需要至多25字的原始Unicode位置")
        normalized.append({"document_id": doc_id, "summary": summary, "short_quote": _copy(span)})
    return {"items": normalized, "headline": headline, "overview": overview, "review_reason": review_reason}


class SectorNewsBrief:
    def __init__(self, root, collector, path=None, clock=None):
        self.root = Path(root).resolve()
        self.path = Path(path).resolve() if path else self.root / ".private-social/sector-news/briefs.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.collector = collector
        self.clock = clock or (lambda: datetime.now(CN))
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS sector_news_briefs(
                brief_id TEXT PRIMARY KEY, sector_id TEXT NOT NULL, day TEXT NOT NULL,
                evidence_hash TEXT NOT NULL UNIQUE, payload TEXT NOT NULL, payload_hash TEXT NOT NULL);
              CREATE TRIGGER IF NOT EXISTS sector_news_briefs_no_update BEFORE UPDATE ON sector_news_briefs
                BEGIN SELECT RAISE(ABORT,'Immutable sector news brief'); END;
              CREATE TRIGGER IF NOT EXISTS sector_news_briefs_no_delete BEFORE DELETE ON sector_news_briefs
                BEGIN SELECT RAISE(ABORT,'Immutable sector news brief'); END;""")
            db.commit()

    def _snapshot(self, run_id, day, document_ids=None, selection_reason="", excerpt_spans=None, editorial=None, machine=False):
        _identity(run_id, "sector-run-")
        day = _day(day)
        view = self.collector.view(run_id)
        run = view.get("run") if isinstance(view, dict) else None
        profile = run.get("profile") if isinstance(run, dict) else None
        if not isinstance(profile, dict) or run.get("run_id") != run_id:
            raise ValueError("资讯简报需要冻结的ETF板块绑定")
        fields = _profile_fields(profile)
        if run.get("status") not in TERMINAL:
            raise ValueError("请等待本轮采集结束后生成简报")
        _identity(run.get("plan_id"), "sector-plan-")
        summaries = view.get("documents")
        if not isinstance(summaries, list) or len(summaries) > MAX_DOCUMENTS:
            raise ValueError("资讯候选结构或数量不合法")
        if document_ids is not None:
            if (not isinstance(document_ids, list) or len(document_ids) > MAX_ITEMS
                    or any(not isinstance(doc_id, str) for doc_id in document_ids)
                    or len(set(document_ids)) != len(document_ids)):
                raise ValueError("资讯选择需要不重复且有界的正文身份清单")
            document_ids = sorted(_identity(doc_id, "sector-doc-") for doc_id in document_ids)
        if (not isinstance(selection_reason, str) or len(selection_reason) > 2000
                or "\x00" in selection_reason):
            raise ValueError("资讯选择理由需要有界文字")
        documents, seen = [], set()
        for summary in summaries:
            if not isinstance(summary, dict):
                raise ValueError("资讯候选结构不合法")
            doc_id = _identity(summary.get("document_id"), "sector-doc-")
            if doc_id in seen:
                raise ValueError("资讯候选身份重复")
            seen.add(doc_id)
            doc = self.collector.document(run_id, doc_id)
            if not isinstance(doc, dict):
                raise ValueError("资讯正文结构不合法")
            body = doc.get("body") if isinstance(doc, dict) else None
            if (doc.get("document_id") != doc_id or not isinstance(body, str)
                    or len(body) > 100_000 or doc.get("body_hash") != _digest(body)
                    or summary.get("body_hash") != doc.get("body_hash")):
                raise ValueError("资讯正文身份或哈希核验失败")
            # A projection must not disagree with its own saved document clocks.
            for key in ("published_at", "page_search_minute_matches", "title", "url"):
                if key in summary and summary.get(key) != doc.get(key):
                    raise ValueError("资讯摘要与保存正文的出处或时间不一致")
            documents.append(doc)
        if document_ids is not None and not set(document_ids) <= seen:
            raise ValueError("资讯选择包含本轮不存在的正文")
        excerpt_spans = _excerpt_spans(excerpt_spans, documents, document_ids)
        evidence = {"schema_version": fields['schema_version'], "day": day, "run": {
            key: run.get(key) for key in ("run_id", "plan_id", "plan_hash", "profile", "window", "status", "finished_at")},
            "documents": [{**{key: doc.get(key) for key in (
                "document_id", "article_id", "body_hash", "title", "url", "publisher_reported",
                "published_at", "published_at_reported", "publication_basis", "publication_precision",
                "page_publication_display", "page_search_minute_matches", "edited_at", "captured_at",
                "body_status", "body_complete", "gaps")}, **_web_fields(doc)}
                for doc in sorted(documents, key=lambda row: row["document_id"])],
            "coverage": view.get("coverage", {}), "gaps": view.get("gaps", []),
            "selected_document_ids": document_ids, "selection_reason": selection_reason,
            "excerpt_spans": excerpt_spans}
        if editorial is not None:
            evidence["editorial_input"] = editorial
        if machine:
            evidence["generation_mode"] = "machine_source_summary"
        return view, documents, _digest(evidence)

    def build(self, run_id, day=None, document_ids=None, selection_reason="", excerpt_spans=None):
        day = _day(day or self.clock().astimezone(CN).date().isoformat())
        view, docs, evidence_hash = self._snapshot(run_id, day, document_ids, selection_reason, excerpt_spans)
        document_ids = sorted(document_ids) if document_ids is not None else None
        excerpt_spans = _excerpt_spans(excerpt_spans, docs, document_ids)
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            row = db.execute("SELECT brief_id FROM sector_news_briefs WHERE evidence_hash=?", (evidence_hash,)).fetchone()
        if row:
            return self.get(row[0])
        included, excluded, excerpts = [], [], {}
        for doc in docs:
            reasons = []
            if document_ids is not None and doc["document_id"] not in document_ids:
                reasons.append("not_selected_for_editorial_brief")
            if not doc["body"].strip():
                reasons.append("missing_captured_body")
            published_day = _checked_day(doc)
            published = _checked(doc) or _clock(doc.get("captured_at"))
            if published_day is None:
                reasons.append("publication_date_not_checked")
            elif published_day != day:
                reasons.append("not_same_shanghai_publication_day")
            if safe_url(doc.get("url")) is None:
                reasons.append("missing_safe_source_url")
            if not isinstance(doc.get("title"), str) or not doc["title"].strip():
                reasons.append("missing_source_title")
            if not reasons:
                try:
                    span = excerpt_spans.get(doc["document_id"])
                    excerpts[doc["document_id"]] = ({**span, "quote": doc["body"][span["start"]:span["end"]]}
                        if span is not None else _quote(doc["body"]))
                except ValueError:
                    reasons.append("whole_paragraph_exceeds_display_limit" if not any(
                        part.group().strip() and len(part.group().strip()) <= MAX_QUOTE
                        for part in re.finditer(r"[^\r\n]+", doc["body"])) else "missing_complete_sentence_excerpt")
            if reasons:
                excluded.append({"document_id": doc["document_id"], "reasons": reasons})
                continue
            included.append((published, doc))
        included.sort(key=lambda row: (row[0], _clock(row[1].get("captured_at")) or row[0], row[1]["document_id"]), reverse=True)
        # Multiple captures of a changed article are evidence versions, not two
        # independent news events.  Keep the newest capture without merging text.
        selected, identities = [], set()
        for published, doc in included:
            identity = doc.get("article_id") or doc["url"]
            if identity in identities:
                excluded.append({"document_id": doc["document_id"], "reasons": ["same_article_other_saved_version"]})
                continue
            if len(selected) >= MAX_ITEMS:
                excluded.append({"document_id": doc["document_id"], "reasons": ["brief_display_item_limit"]})
                continue
            identities.add(identity)
            selected.append((published, doc))
        groups = {key: {"id": key, "title": label, "items": []} for key, label, _ in GROUPS}
        for number, (published, doc) in enumerate(selected, 1):
            anchor = {"run_id": run_id, "document_id": doc["document_id"],
                      "body_hash": doc["body_hash"], **excerpts[doc["document_id"]]}
            key, _, words = _group(doc, anchor["quote"])
            item = {"item_id": f"news-{number:02d}", "title": doc["title"],
                "summary": anchor["quote"], "summary_kind": "verbatim_saved_text_excerpt",
                "source": doc.get("publisher_reported") or "来源标注待核", "source_url": doc["url"],
                "source_identity_status": "reported_label_original_publisher_unverified",
                "published_at": doc["published_at"], "published_day": day,
                "publication_basis": doc.get("publication_basis"),
                "publication_precision": doc.get("publication_precision"),
                "page_publication_display": doc.get("page_publication_display"),
                "page_search_minute_matches": True,
                "edited_at": doc.get("edited_at"), "captured_at": doc.get("captured_at"),
                "body_complete": doc.get("body_complete") is True,
                "body_status": doc.get("body_status"), "quotes": [anchor],
                "classification_basis": _classification_basis(doc), "matched_terms": words,
                "fact_independently_verified": False, "etf_exposure_verified": False,
                "research_denominator_eligible": False, "metric_eligible": False}
            groups[key]["items"].append(item)
            item.update(_web_fields(doc))
        count = len(selected)
        run = view["run"]
        at = self.clock()
        if not isinstance(at, datetime) or at.tzinfo is None:
            raise ValueError("简报生成时钟需要明确时区")
        value = {**_profile_fields(run['profile']), "brief_id": "sector-brief-" + evidence_hash[:32],
            "run_id": run_id, "plan_id": run["plan_id"], "plan_hash": run.get("plan_hash"),
            "day": day, "timezone": "Asia/Shanghai",
            "status": "ready" if count else "insufficient_checked_text", "generated_at": at.astimezone(CN).isoformat(),
            "headline": "；".join(doc["title"] for _, doc in selected[:2]),
            "overview": f"本期收录{count}篇北京时间{day}发布、已保存文字且完成页面日期核对的资讯。下列为原文摘读，点击可查保存文字与出处。" if count
                else "当日尚无同时具备保存正文与已核发布日期的资讯，暂不生成内容摘要。",
            "sections": [groups[key] for key, _, _ in GROUPS if groups[key]["items"]],
            "coverage": {"candidate_count": len(docs), "included_article_count": count,
                "excluded_count": len(excluded), "source_run_status": run["status"],
                "source_collection": _copy(view.get("coverage", {})), "coverage_complete": False},
            "excluded": excluded, "gaps": _copy(view.get("gaps", [])),
            "disclosure": "定向采集的当日摘读；保留来源标注、原文和独立时间。未认证全文完整性、事实真伪、媒体独立性或ETF影响。",
            "evidence_hash": evidence_hash, "generation_mode": "deterministic_verbatim_excerpt",
            "selection": {"mode": "all_eligible" if document_ids is None else "explicit_host_document_selection",
                "document_ids": document_ids, "reason": selection_reason,
                "excerpt_spans": excerpt_spans,
                "semantic_relevance_automatically_certified": False},
            "model_calls": 0, "research_denominator_eligible": False, "metric_eligible": False,
            "investment_advice": False}
        self._validate(value, docs)
        value["hash"] = _digest(value)
        raw = _pack(value)
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.execute("INSERT OR IGNORE INTO sector_news_briefs VALUES(?,?,?,?,?,?)",
                (value["brief_id"], value['sector_id'], day, evidence_hash, raw, _digest(raw)))
            db.commit()
        return self.get(value["brief_id"])

    def publish_reviewed(self, run_id, day, items, headline, overview, review_reason, *, _machine=False, _events=None, _inherited=None, _event_review=None):
        """Publish a human-readable Codex edit without certifying its semantics.

        The host recovers immutable source titles, clocks and text.  An editor's
        supplied wording is frozen separately and is never relabelled verbatim.
        """
        editorial = _editorial(items, headline, overview, review_reason)
        if _machine:
            if (not isinstance(_events, dict) or set(_events) != {item["document_id"] for item in items}
                    or any(not isinstance(key, str) or not key.strip() or len(key) > 120 for key in _events.values())
                    or len(set(_events.values())) != len(_events)):
                raise ValueError("机器日报需要不重复且明确的事件分组身份")
            editorial["machine_events"] = _copy(_events)
            editorial["inherited_summaries"] = _copy(_inherited or {})
            if _event_review is not None:
                if not isinstance(_event_review, dict) or _event_review.get('schema_version') != 'sector-event-review-v1':
                    raise ValueError('机器事件复核回执不合法')
                editorial['semantic_event_review'] = _copy(_event_review)
        day = _day(day)
        selected_ids = sorted(item["document_id"] for item in editorial["items"])
        view, docs, evidence_hash = self._snapshot(run_id, day, selected_ids, review_reason, editorial=editorial, machine=_machine)
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            row = db.execute("SELECT brief_id FROM sector_news_briefs WHERE evidence_hash=?", (evidence_hash,)).fetchone()
        if row:
            return self.get(row[0])
        by_id = {doc["document_id"]: doc for doc in docs}
        groups = {key: {"id": key, "title": label, "items": []} for key, label, _ in GROUPS}
        articles = set()
        for number, supplied in enumerate(editorial["items"], 1):
            doc = by_id[supplied["document_id"]]
            span = supplied["short_quote"]
            start, end = span["start"], span["end"]
            if (not doc["body"].strip() or _checked_day(doc) != day
                    or safe_url(doc.get("url")) is None or not isinstance(doc.get("title"), str) or not doc["title"].strip()
                    or end > len(doc["body"]) or not doc["body"][start:end].strip()):
                raise ValueError("编辑材料缺少当日已核日期、保存正文、有效出处或短引")
            identity = doc.get("article_id") or doc["url"]
            if identity in articles:
                raise ValueError("编辑资讯不能把同一文章的保存版本重复计数")
            articles.add(identity)
            anchor = {"run_id": run_id, "document_id": doc["document_id"], "body_hash": doc["body_hash"],
                      "start": start, "end": end, "quote": doc["body"][start:end]}
            key, _, words = _group(doc, anchor["quote"])
            groups[key]["items"].append({"item_id": f"news-{number:02d}", "title": doc["title"],
                "summary": supplied["summary"], "summary_kind": "reviewed_source_summary",
                "source": doc.get("publisher_reported") or "来源标注待核", "source_url": doc["url"],
                "source_identity_status": "reported_label_original_publisher_unverified",
                "published_at": doc["published_at"], "published_day": day,
                "publication_basis": doc.get("publication_basis"), "publication_precision": doc.get("publication_precision"),
                "page_publication_display": doc.get("page_publication_display"), "page_search_minute_matches": True,
                "edited_at": doc.get("edited_at"), "captured_at": doc.get("captured_at"),
                "body_complete": doc.get("body_complete") is True, "body_status": doc.get("body_status"),
                "quotes": [anchor], "classification_basis": _classification_basis(doc), "matched_terms": words,
                "fact_independently_verified": False, "etf_exposure_verified": False,
                "research_denominator_eligible": False, "metric_eligible": False,
                "reviewer": "codex_editor", "semantic_support_automatically_certified": False})
            groups[key]["items"][-1].update(_web_fields(doc))
            if _machine:
                groups[key]["items"][-1].update(summary_kind="machine_source_summary", reviewer="deepseek_harness",
                    event_key=_events[doc["document_id"]], event_grouping_automatically_certified=False,
                    summary_origin="inherited_published_summary" if doc["document_id"] in (_inherited or {}) else "current_harness_summary")
                if doc["document_id"] in (_inherited or {}):
                    groups[key]["items"][-1]["inherited_summary_from"] = _copy(_inherited[doc["document_id"]])
        run = view["run"]
        at = self.clock()
        if not isinstance(at, datetime) or at.tzinfo is None:
            raise ValueError("简报生成时钟需要明确时区")
        excluded = [{"document_id": doc["document_id"], "reasons": ["not_selected_for_editorial_brief"]}
                    for doc in docs if doc["document_id"] not in selected_ids]
        value = {**_profile_fields(run['profile']), "brief_id": "sector-brief-" + evidence_hash[:32],
            "run_id": run_id, "plan_id": run["plan_id"], "plan_hash": run.get("plan_hash"),
            "day": day, "timezone": "Asia/Shanghai",
            "status": "ready", "generated_at": at.astimezone(CN).isoformat(),
            "headline": headline, "overview": overview,
            "sections": [groups[key] for key, _, _ in GROUPS if groups[key]["items"]],
            "coverage": {"candidate_count": len(docs), "included_article_count": len(editorial["items"]),
                "excluded_count": len(excluded), "source_run_status": run["status"],
                "source_collection": _copy(view.get("coverage", {})), "coverage_complete": False},
            "excluded": excluded, "gaps": _copy(view.get("gaps", [])),
            "disclosure": "依据保存原文逐条编辑的当日资讯；短引用于定位，完整采集文字保留在本地。语义支持经编辑复核，不由程序自动认证；未认证事实真伪或ETF影响。",
            "evidence_hash": evidence_hash, "generation_mode": "reviewed_source_summary",
            "selection": {"mode": "explicit_host_document_selection", "document_ids": selected_ids,
                "reason": review_reason, "excerpt_spans": {}, "semantic_relevance_automatically_certified": False},
            "editorial_input": editorial, "reviewer": "codex_editor", "review_reason": review_reason,
            "semantic_support_automatically_certified": False, "model_calls": 0,
            "research_denominator_eligible": False, "metric_eligible": False, "investment_advice": False}
        if _machine:
            value.update(generation_mode="machine_source_summary", reviewer="deepseek_harness",
                disclosure="DeepSeek依据实际工具取得的页面生成，并可继承本日已发布稿；程序核对原文、日期和引用，不自动认证摘要语义、事件分组或事实真伪。",
                model_calls=1)
            if _event_review is not None:
                value['model_turns_completed'] = 2
                value['semantic_event_review'] = {'reviewer': 'deepseek_harness', 'status': 'completed',
                    'review_input_hash': _event_review.get('review_input_hash'), 'result_sha256': _digest(_event_review),
                    'semantic_support_automatically_certified': False}
        self._validate(value, docs)
        if _machine:
            self._validate_inherited_summaries(value)
        value["hash"] = _digest(value)
        raw = _pack(value)
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.execute("INSERT OR IGNORE INTO sector_news_briefs VALUES(?,?,?,?,?,?)",
                (value["brief_id"], value['sector_id'], day, evidence_hash, raw, _digest(raw)))
            db.commit()
        return self.get(value["brief_id"])

    def publish_machine(self, run_id, day, items, headline, overview, event_keys, inherited_summaries=None, semantic_event_review=None):
        return self.publish_reviewed(run_id, day, items, headline, overview,
            "DeepSeek工具证据约束生成；程序仅核验保存正文、发布日期、引用与明确事件分组，不自动认证语义或投资影响。",
            _machine=True, _events=event_keys, _inherited=inherited_summaries, _event_review=semantic_event_review)

    def _validate_inherited_summaries(self, value):
        refs = value.get('editorial_input', {}).get('inherited_summaries', {})
        selected = {item['quotes'][0]['document_id']: item for section in value['sections'] for item in section['items']}
        if not isinstance(refs, dict) or not set(refs) <= set(selected):
            raise ValueError('继承摘要的来源清单不合法')
        # This dictionary lives for this validation call only.  Repeated items
        # from one immutable prior brief share its verified receipt, while each
        # reference, summary and quote is still checked independently below.
        prior_cache = {}
        for doc_id, reference in refs.items():
            if not isinstance(reference, dict) or set(reference) != {'brief_id', 'brief_hash', 'original_reviewer'}:
                raise ValueError('继承摘要缺少原稿身份与哈希')
            _identity(reference['brief_id'], 'sector-brief-')
            prior_id = reference['brief_id']
            if prior_id not in prior_cache:
                with closing(sqlite3.connect(self.path, timeout=15)) as db:
                    row = db.execute('SELECT payload,payload_hash FROM sector_news_briefs WHERE brief_id=?', (prior_id,)).fetchone()
                if not row or _digest(row[0]) != row[1]:
                    raise ValueError('继承摘要的原稿回执不可核对')
                prior = json.loads(row[0])
                if (prior.get('brief_id') != prior_id
                        or prior.get('hash') != _digest({k: v for k, v in prior.items() if k != 'hash'})):
                    raise ValueError('继承摘要的原稿内容哈希不可核对')
                prior_cache[prior_id] = (prior, {item['quotes'][0]['document_id']: item
                    for section in prior['sections'] for item in section['items']})
            prior, originals = prior_cache[prior_id]
            if (prior.get('hash') != reference['brief_hash']
                    or prior.get('reviewer') != reference['original_reviewer'] or prior.get('day') != value['day']
                    or (prior.get('sector_id'), prior.get('etf_tickers')) != (value.get('sector_id'), value.get('etf_tickers'))):
                raise ValueError('继承摘要的原稿哈希、日期或原编辑身份不一致')
            original = originals.get(doc_id)
            current = selected[doc_id]
            if (not original or current['summary'] != original['summary'] or current.get('inherited_summary_from') != reference
                    or any(current['quotes'][0][key] != original['quotes'][0][key] for key in ('document_id', 'body_hash', 'start', 'end', 'quote'))):
                raise ValueError('继承摘要或引用与冻结原稿不一致')

    @staticmethod
    def _validate(value, documents):
        machine, reviewed = _validate_header(value)
        day = _day(value.get("day"))
        supplied_by_id = {}
        if reviewed:
            original = value.get("editorial_input")
            editorial_fields = {"items", "headline", "overview", "review_reason"}
            if not isinstance(original, dict) or set(original) != editorial_fields | ({"machine_events", "inherited_summaries"} if machine else set()) | ({'semantic_event_review'} if machine and 'semantic_event_review' in original else set()):
                raise ValueError("编辑输入回执缺失")
            editorial = _editorial(**{key: original[key] for key in editorial_fields})
            supplied_by_id = {item["document_id"]: item for item in editorial["items"]}
            if (value.get("reviewer") != ("deepseek_harness" if machine else "codex_editor") or value.get("semantic_support_automatically_certified") is not False
                    or value.get("review_reason") != editorial["review_reason"]
                    or value.get("selection", {}).get("document_ids") != sorted(supplied_by_id)
                    or value.get("selection", {}).get("reason") != editorial["review_reason"]):
                raise ValueError("编辑身份、复核理由或明确选择不一致")
        by_id = {doc["document_id"]: doc for doc in documents}
        sections = value.get("sections")
        if not isinstance(sections, list) or len(sections) > len(GROUPS):
            raise ValueError("资讯分类结构不合法")
        seen, section_ids, item_ids = set(), set(), set()
        group_labels = {key: label for key, label, _ in GROUPS}
        for section in sections:
            if not isinstance(section, dict) or not isinstance(section.get("items"), list):
                raise ValueError("资讯条目结构不合法")
            if (section.get("id") not in group_labels or section["id"] in section_ids
                    or section.get("title") != group_labels[section["id"]] or not section["items"]):
                raise ValueError("资讯分类不在固定目录中或重复")
            section_ids.add(section["id"])
            for item in section["items"]:
                if not isinstance(item, dict) or not isinstance(item.get("quotes"), list) or len(item["quotes"]) != 1:
                    raise ValueError("资讯条目需要唯一连续原文引用")
                anchor = item["quotes"][0]
                doc = by_id.get(anchor.get("document_id")) if isinstance(anchor, dict) else None
                if not doc or doc["document_id"] in seen:
                    raise ValueError("资讯原文身份不存在或重复")
                seen.add(doc["document_id"])
                start, end = anchor.get("start"), anchor.get("end")
                web = doc.get("source_kind") in {SOURCE_KIND, MACHINE_SOURCE_KIND}
                if (anchor.get("run_id") != value["run_id"] or anchor.get("body_hash") != doc["body_hash"]
                        or type(start) is not int or type(end) is not int
                        or not 0 <= start < end <= len(doc["body"]) or end - start > (MAX_SHORT_QUOTE if reviewed else MAX_QUOTE)
                        or anchor.get("quote") != doc["body"][start:end] or not anchor["quote"].strip()
                        or not reviewed and (item.get("summary") != anchor["quote"] or not SENTENCE_END.search(anchor["quote"]))
                        or item.get("title") != doc["title"] or item.get("source_url") != safe_url(doc.get("url"))
                        or _checked_day(doc) != day
                        or item.get("published_at") != doc.get("published_at") or item.get("published_day") != day):
                    raise ValueError("资讯引文、正文哈希或发布日期核验失败")
                selected_span = value.get("selection", {}).get("excerpt_spans", {}).get(doc["document_id"])
                if selected_span is not None and selected_span != {"start": start, "end": end}:
                    raise ValueError("资讯引文没有采用冻结的明确摘录位置")
                if reviewed:
                    supplied = supplied_by_id.get(doc["document_id"])
                    if (not supplied or supplied["summary"] != item.get("summary")
                            or supplied["short_quote"] != {"start": start, "end": end}
                            or item.get("reviewer") != ("deepseek_harness" if machine else "codex_editor")
                            or item.get("semantic_support_automatically_certified") is not False):
                        raise ValueError("编辑综述或短引与冻结输入不一致")
                if (not isinstance(item.get("item_id"), str) or not re.fullmatch(r"news-\d{2}", item["item_id"])
                        or item["item_id"] in item_ids or item.get("summary_kind") != ("machine_source_summary" if machine else "reviewed_source_summary" if reviewed else "verbatim_saved_text_excerpt")
                        or item.get("source") != (doc.get("publisher_reported") or "来源标注待核")
                        or item.get("source_identity_status") != (IDENTITY_STATUS if web else "reported_label_original_publisher_unverified")
                        or item.get("body_complete") is not (doc.get("body_complete") is True)
                        or (item.get("page_search_minute_matches") is not None if web else item.get("page_search_minute_matches") is not True)
                        or web and any(item.get(key) != val for key, val in _web_fields(doc).items())
                        or any(item.get(key) != doc.get(key) for key in (
                            "body_status", "publication_basis", "publication_precision", "page_publication_display", "edited_at", "captured_at"))
                        or any(item.get(key) is not False for key in (
                            "fact_independently_verified", "etf_exposure_verified", "research_denominator_eligible", "metric_eligible"))):
                    raise ValueError("资讯来源或校验状态与保存证据不一致")
                item_ids.add(item["item_id"])
                group_id, _, matched = _group(doc, anchor["quote"])
                if (section["id"] != group_id or item.get("matched_terms") != matched
                        or item.get("classification_basis") != _classification_basis(doc)):
                    raise ValueError("资讯分类与保存的字面依据不一致")
        if len(seen) > MAX_ITEMS or value.get("coverage", {}).get("included_article_count") != len(seen):
            raise ValueError("资讯条目计数不一致")
        count = len(seen)
        if reviewed:
            if (set(supplied_by_id) != seen or not count or value.get("status") != "ready"
                    or value.get("overview") != editorial["overview"] or value.get("headline") != editorial["headline"]):
                raise ValueError("编辑资讯与冻结的概览、标题或完整选择不一致")
            if machine:
                events = original.get("machine_events")
                if (not isinstance(events, dict) or set(events) != seen or len(set(events.values())) != len(events)
                        or any(not isinstance(key, str) or not key.strip() or len(key) > 120 for key in events.values())):
                    raise ValueError("机器事件分组回执不合法")
                for section in sections:
                    for item in section["items"]:
                        doc_id = item["quotes"][0]["document_id"]
                        if item.get("event_key") != events[doc_id] or item.get("event_grouping_automatically_certified") is not False:
                            raise ValueError("机器事件分组未按冻结输入保留")
                        inherited = original.get('inherited_summaries', {})
                        if item.get('summary_origin') != ('inherited_published_summary' if doc_id in inherited else 'current_harness_summary'):
                            raise ValueError('机器摘要与继承摘要的来源标记不一致')
                if 'semantic_event_review' in original:
                    review = original['semantic_event_review']; receipt = value.get('semantic_event_review')
                    if (not isinstance(receipt, dict) or receipt.get('reviewer') != 'deepseek_harness'
                            or receipt.get('status') != 'completed' or receipt.get('result_sha256') != _digest(review)
                            or receipt.get('review_input_hash') != review.get('review_input_hash')
                            or receipt.get('semantic_support_automatically_certified') is not False
                            or value.get('model_turns_completed') != 2):
                        raise ValueError('机器事件复核摘要回执与冻结结果不一致')
            return
        expected_overview = (f"本期收录{count}篇北京时间{day}发布、已保存文字且完成页面日期核对的资讯。下列为原文摘读，点击可查保存文字与出处。" if count
            else "当日尚无同时具备保存正文与已核发布日期的资讯，暂不生成内容摘要。")
        if (value.get("status") != ("ready" if count else "insufficient_checked_text")
                or value.get("overview") != expected_overview):
            raise ValueError("资讯概览与当日证据计数不一致")

    def get(self, brief_id):
        _identity(brief_id, "sector-brief-")
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            row = db.execute("SELECT payload,payload_hash,evidence_hash FROM sector_news_briefs WHERE brief_id=?", (brief_id,)).fetchone()
        if not row or _digest(row[0]) != row[1]:
            raise ValueError("资讯简报不存在或回执哈希不一致")
        value = json.loads(row[0])
        if value.get("brief_id") != brief_id or value.get("hash") != _digest({k: v for k, v in value.items() if k != "hash"}):
            raise ValueError("资讯简报内容哈希不一致")
        selection = value.get("selection", {})
        view, documents, evidence_hash = self._snapshot(value["run_id"], value["day"],
            selection.get("document_ids"), selection.get("reason", ""), selection.get("excerpt_spans"),
            value.get("editorial_input") if value.get("generation_mode") in {"reviewed_source_summary", "machine_source_summary"} else None,
            machine=value.get("generation_mode") == "machine_source_summary")
        if value.get("evidence_hash") != evidence_hash or row[2] != evidence_hash:
            raise ValueError("资讯简报引用的采集证据已经变化")
        if any(value.get(key) != val for key, val in _profile_fields(view['run']['profile']).items()):
            raise ValueError('资讯简报与来源运行的ETF档案不一致')
        self._validate(value, documents)
        if value.get('generation_mode') == 'machine_source_summary':
            self._validate_inherited_summaries(value)
        return value

    def latest(self, sector_id=SECTOR, day=None):
        if not isinstance(sector_id, str) or re.fullmatch(r'(?:semiconductor|etf-\d{6}-(?:sh|sz))', sector_id) is None:
            raise ValueError("资讯简报板块身份不合法")
        day = _day(day or self.clock().astimezone(CN).date().isoformat())
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            row = db.execute("SELECT brief_id FROM sector_news_briefs WHERE sector_id=? AND day=? ORDER BY rowid DESC LIMIT 1", (sector_id, day)).fetchone()
        return self.get(row[0]) if row else None

    def latest_reference(self, sector_id=SECTOR, day=None):
        """Return an intact publication receipt pointer, never certify sources.

        Catalogue routing can use this small result.  Rendering the selected
        brief must still call get(), with all body/date/quote checks intact.
        """
        if not isinstance(sector_id, str) or re.fullmatch(r'(?:semiconductor|etf-\d{6}-(?:sh|sz))', sector_id) is None:
            raise ValueError('资讯简报板块身份不合法')
        day = _day(day or self.clock().astimezone(CN).date().isoformat())
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            rows = db.execute('SELECT brief_id,sector_id,day,evidence_hash,payload,payload_hash FROM sector_news_briefs '
                'WHERE sector_id=? AND day=? ORDER BY rowid DESC', (sector_id, day))
            for brief_id, saved_sector, saved_day, evidence_hash, raw, payload_hash in rows:
                if _digest(raw) != payload_hash:
                    raise ValueError('资讯简报引用的回执哈希不一致')
                value = json.loads(raw)
                if (not isinstance(value, dict) or value.get('brief_id') != brief_id
                        or value.get('hash') != _digest({k: v for k, v in value.items() if k != 'hash'})
                        or value.get('sector_id') != saved_sector or saved_sector != sector_id
                        or value.get('day') != saved_day or saved_day != day
                        or not isinstance(evidence_hash, str) or re.fullmatch(r'[a-f0-9]{64}', evidence_hash) is None
                        or value.get('evidence_hash') != evidence_hash or brief_id != 'sector-brief-' + evidence_hash[:32]):
                    raise ValueError('资讯简报引用的身份、日期或证据哈希不一致')
                _identity(value.get('run_id'), 'sector-run-')
                _identity(value.get('plan_id'), 'sector-plan-')
                _validate_header(value)
                if _clock(value.get('generated_at')) is None or value.get('status') not in {'ready', 'insufficient_checked_text'}:
                    raise ValueError('资讯简报引用的发布状态或时钟不合法')
                if value['status'] != 'ready':
                    continue
                result = {key: _copy(value[key]) for key in ('brief_id', 'run_id', 'plan_id', 'sector_id', 'day',
                    'etf_tickers', 'status', 'title', 'generated_at', 'hash', 'evidence_hash', 'generation_mode')}
                result.update(reference_kind='saved_publication_receipt', receipt_hash_verified=True,
                    source_evidence_revalidated=False, profile_hash=(value.get('news_profile') or {}).get('profile_hash'))
                return result
        return None

    def for_run(self, run_id):
        """Return a saved result only; viewing a run must never generate one."""
        _identity(run_id, "sector-run-")
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            rows = db.execute("SELECT brief_id,payload,payload_hash FROM sector_news_briefs ORDER BY rowid DESC").fetchall()
        for brief_id, raw, payload_hash in rows:
            if _digest(raw) != payload_hash:
                raise ValueError("资讯简报回执哈希不一致")
            if json.loads(raw).get("run_id") == run_id:
                return self.get(brief_id)
        return None
