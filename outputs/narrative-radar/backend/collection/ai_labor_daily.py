"""Manual daily-cadence neutral-prefix captures; no automated narrative metrics.

One immutable attempt per target date and class prevents retries chosen by outcome.
Daily and explicit diagnostic slots are separate. Actual acquisition clocks remain
distinct from the planned 21:00 target and later independent review release.
"""
from collections import Counter
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
from uuid import uuid4

from backend.collection.ai_labor_probe import (
    CN, _search_url, _text, digest, now, serialized, time_chronology, write_json,
)
from backend.collection.news import read_jsonp, source_time
from backend.collection.news_transport_v03 import NewsClientV03, approved_url, article_code

VERSION = "ai_labor_daily_v0.3"
CONTRACT_RELATIVE = "config/ai_labor_daily_v03.json"
CONTRACT_SHA256 = "22e0cf47e2ec15ae2ac075730d3644704708bb1f39fdff9d25d915043e94248a"
KEYWORDS = ("人工智能", "就业", "招聘", "岗位")
BASE = ".private-social/ai-labor-daily"
SOURCE_FILES = {
    "ai_labor_daily.py": Path(__file__),
    "news_transport_v03.py": Path(__file__).with_name("news_transport_v03.py"),
    "ai_labor_probe.py": Path(__file__).with_name("ai_labor_probe.py"),
    "news.py": Path(__file__).with_name("news.py"),
    "xueqiu_source.py": Path(__file__).parents[1] / "adapters/xueqiu_source.py",
    "ai_labor_daily_cli.py": Path(__file__).parents[2] / "ai_labor_daily_cli.py",
    "手动采集AI叙事日级快照.ps1": Path(__file__).parents[2] / "手动采集AI叙事日级快照.ps1",
}


def load_contract(root, contract_path=None):
    path = Path(contract_path) if contract_path else Path(root) / CONTRACT_RELATIVE
    contract = json.loads(path.read_text(encoding="utf8"))
    core = dict(contract)
    expected = core.pop("contract_sha256_excluding_this_field", None)
    if expected != CONTRACT_SHA256 or digest(serialized(core)) != CONTRACT_SHA256:
        raise ValueError("Frozen daily v03 contract mismatch; no request permitted")
    queries = contract["queries"]
    if (tuple(q["keyword"] for q in queries) != KEYWORDS or
            any(q["pages"] != [1, 2] or q["page_size"] != 10 or q["sort"] != "time" for q in queries)):
        raise ValueError("Frozen daily queries differ")
    return contract


def _target_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Target date must be YYYY-MM-DD")
    return date.fromisoformat(value).isoformat()


def _run_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", value):
        raise ValueError("Invalid run ID")
    return value


def _timing(contract, target_date, started_at, off_target):
    dt = datetime.fromisoformat(started_at)
    if dt.tzinfo is None:
        raise ValueError("Actual collection clock requires timezone")
    dt = dt.astimezone(CN)
    planned = datetime.fromisoformat(target_date + "T" + contract["timing"]["planned_local_time"] + "+08:00")
    latest = planned + timedelta(minutes=contract["timing"]["accepted_start_minutes_after_target"])
    in_window = planned <= dt <= latest
    return {
        "target_date": target_date, "attempt_class": "diagnostic" if off_target else "daily",
        "planned_at": planned.isoformat(), "accepted_start_through": latest.isoformat(),
        "actual_started_at": started_at, "deviation_from_planned_seconds": (dt - planned).total_seconds(),
        "actual_start_in_operational_window": in_window,
        "daily_timing_eligible": in_window and not off_target,
        "off_target_explicit": bool(off_target),
        "timing_basis": "engineering_operational_window_not_exact_21h_or_full_publication_day",
    }


def _slots(contract):
    return [{"query_id": q["query_id"], "keyword": q["keyword"], "page": p,
             "page_size": q["page_size"], "sort": q["sort"],
             "status": "not_attempted_pending", "attempted": False, "row_count": None}
            for q in contract["queries"] for p in q["pages"]]


def preview(root, target_date, *, off_target=False, contract_path=None, clock=None):
    contract = load_contract(root, contract_path)
    target_date = _target_date(target_date)
    timing = _timing(contract, target_date, (clock or now)(), off_target)
    slot = Path(root) / BASE / "days" / (target_date + "." + timing["attempt_class"] + ".json")
    return {"adapter_version": VERSION, "mode": "preview_no_requests", "panel_id": contract["panel_id"],
            "contract_sha256": CONTRACT_SHA256, "timing": timing,
            "same_day_class_receipt_exists": slot.exists(), "request_bounds": contract["bounds"],
            "search_plan": [{**s, "url": _search_url(s["keyword"], s["page"])} for s in _slots(contract)],
            "refusal_hold_present": (Path(root) / contract["shared_refusal_hold"]).exists(),
            "network_requests": 0, "model_calls": 0, "production_writes": 0, "schedule_created": False,
            "eligible_daily_point": False, "warning": "Fixed prefix snapshot, not complete daily publication flow; separate review required."}


def _public_row(row):
    return {k: v for k, v in row.items() if k not in {"raw_row", "publisher_raw"}}


def coverage_summary(result):
    allowed = {"captured", "verified_empty", "not_attempted_after_verified_empty_page"}
    pages, rows, docs = result["search_pages"], result["search_rows"], result["documents"]
    prefix_complete = len(pages) == 8 and all(p["status"] in allowed for p in pages)
    date_order = prefix_complete and all(p.get("date_order_status") in {
        "verified_descending_reported_time", "verified_empty", "not_applicable_after_empty"} for p in pages)
    spans = {}
    for keyword in KEYWORDS:
        selected = [r for r in rows if r["keyword"] == keyword]
        times = [r["provider_publication_at"] for r in selected if r["provider_publication_at"]]
        spans[keyword] = {"candidate_rows": len(selected), "known_timestamp_rows": len(times),
                          "oldest_reported_publication": min(times) if times else None,
                          "newest_reported_publication": max(times) if times else None,
                          "actual_page_capture_times": [p.get("captured_at") for p in pages if p["keyword"] == keyword]}
    return {"prefix_search_complete": prefix_complete, "provider_date_order_verified": date_order,
            "query_age_spans": spans, "reported_publisher_label_counts": dict(Counter(r["publisher_reported"] or "UNKNOWN" for r in rows)),
            "missing_body_document_ids": [d["id"] for d in docs if not d["body_text"]],
            "unresolved_identity_document_ids": [d["id"] for d in docs if d["identity_status"] != "stable_supplier_listing_id" or d.get("redirected_article_code_changed")],
            "unresolved_time_document_ids": [d["id"] for d in docs if d.get("publication_precision") != "minute" or d.get("publication_time_conflict") or d["provider_publication_time_conflict"]],
            "denominator_known": False, "N": None, "T": None, "A_snapshot": None,
            "status": "independent_text_time_identity_label_review_required",
            "scope": "fixed_query_prefix_not_full_day_or_independent_content_events"}


class AILaborDaily:
    def __init__(self, root, *, transport=None, clock=None, contract_path=None):
        self.root = Path(root)
        self.contract = load_contract(root, contract_path)
        self.clock, self.transport = clock or now, transport
        self.directory = self.result = self.client = None

    def _persist(self):
        if self.client is not None:
            self.result["requests"] = self.client.requests
        write_json(self.directory / "requests.json", self.result["requests"])
        write_json(self.directory / "search_rows.json", self.result["search_rows"])
        write_json(self.directory / "result.json", self.result)
        write_json(self.directory / "receipt.json", {
            "run_id": self.result["run_id"], "target_date": self.result["timing"]["target_date"],
            "attempt_class": self.result["timing"]["attempt_class"], "contract_sha256": CONTRACT_SHA256,
            "result_sha256": digest(serialized(self.result)), "saved_at": self.clock(),
            "requests_count": len(self.result["requests"])})

    def _reuse(self, day_slot):
        claim = json.loads(day_slot.read_text(encoding="utf8"))
        if claim.get("contract_sha256") != CONTRACT_SHA256:
            raise ValueError("Existing daily slot contract mismatch; no request permitted")
        result = read_saved(self.root, claim["run_id"])
        if (result["timing"]["target_date"] != claim["target_date"] or
                result["timing"]["attempt_class"] != claim["attempt_class"]):
            raise ValueError("Daily slot and receipt identity mismatch")
        return {**result, "same_day_receipt_reused": True, "reuse_decided_at": self.clock(), "new_network_requests": 0}

    def _row(self, item, slot, rank, rec):
        raw = item if isinstance(item, dict) else {}
        code = raw.get("code")
        valid = isinstance(code, str) and re.fullmatch(r"\d{15,24}", code)
        rid = slot["query_id"] + ":p" + str(slot["page"]) + ":r" + str(rank)
        url = approved_url(raw.get("url"))
        mismatch = bool(valid and url and article_code(url) != code)
        reported = source_time(raw.get("date"))
        row = {"row_id": rid, "query_id": slot["query_id"], "keyword": slot["keyword"],
               "page": slot["page"], "rank_in_page": rank, "provider_rank": (slot["page"] - 1) * 10 + rank,
               "raw_row": item, "raw_row_sha256": digest(serialized(item)), "raw_response_sha256": rec["response_sha256"],
               "canonical_id": "em:" + code if valid else "unresolved:" + rid,
               "source_id_reported": code if isinstance(code, (str, int)) else None,
               "title": _text(raw.get("title")), "publisher_reported": _text(raw.get("mediaName")) or None,
               "publisher_raw": raw.get("mediaName"), "publisher_verified": False,
               "observed_url": raw.get("url") if isinstance(raw.get("url"), str) else None,
               "approved_url": url, "listing_url_code_conflict": mismatch,
               "provider_publication_raw": raw.get("date"), "provider_publication_at": reported,
               "provider_publication_precision": "reported_second_unverified" if reported else "unknown",
               "provider_publication_chronology": time_chronology(reported, rec["captured_at"]),
               "captured_at": rec["captured_at"], "row_status": "retained" if isinstance(item, dict) else "malformed_row_retained_unknown",
               "semantic_status": "not_reviewed_no_keyword_inference"}
        self.result["search_rows"].append(row)
        return row

    def _documents(self):
        grouped = {}
        for row in self.result["search_rows"]:
            grouped.setdefault(row["canonical_id"], []).append(row)
        for identity, rows in grouped.items():
            urls = list(dict.fromkeys(r["approved_url"] for r in rows if r["approved_url"]))
            labels = sorted({r["publisher_reported"] for r in rows if r["publisher_reported"]})
            times = [r["provider_publication_at"] for r in rows]
            minutes = {t[:16] for t in times if t}
            identity_ok = identity.startswith("em:") and not any(r["listing_url_code_conflict"] for r in rows) and len(urls) <= 1
            self.result["documents"].append({
                "id": identity, "row_ids": [r["row_id"] for r in rows],
                "query_memberships": [{k: r[k] for k in ("row_id", "query_id", "keyword", "page", "provider_rank", "captured_at")} for r in rows],
                "title": next((r["title"] for r in rows if r["title"]), ""),
                "publisher_labels_reported": labels, "publisher_verified": False,
                "publisher_label_conflict": len(labels) > 1, "observed_urls": [r["observed_url"] for r in rows],
                "approved_observed_urls": urls, "url": urls[0] if len(urls) == 1 else None,
                "identity_status": "stable_supplier_listing_id" if identity_ok else "unresolved_listing_identity_or_url_conflict",
                "provider_publication_times": times,
                "provider_publication_time_conflict": len(minutes) > 1 or any(r["provider_publication_chronology"]["future_minute_conflict"] is True for r in rows),
                "first_candidate_available_at": min(r["captured_at"] for r in rows),
                "body_text": "", "body_hash": digest(b""), "body_chars": 0, "body_complete": False,
                "available_at": None, "captured_at": None, "edited_at": None, "edit_time_status": "unknown_not_inferred",
                "body_fetch_status": "queued" if identity_ok and len(urls) == 1 else "not_attempted_route_unsupported" if identity_ok and not urls else "not_attempted_unresolved_identity",
                "domain_eligible": None, "target_membership": None, "author_stance": None, "metric_eligible": False,
                "label_release_at": None, "feature_available_at": None})

    def collect(self, target_date, *, off_target=False, run_id=None):
        target_date = _target_date(target_date)
        started = self.clock()
        timing = _timing(self.contract, target_date, started, off_target)
        day_slot = self.root / BASE / "days" / (target_date + "." + timing["attempt_class"] + ".json")
        if day_slot.exists():
            return self._reuse(day_slot)
        run_id = _run_id(run_id or "ai-labor-daily-" + target_date.replace("-", "") + "-" + uuid4().hex[:10])
        self.result = {"schema_version": "ai-labor-daily-run-v0.3", "adapter_version": VERSION,
                       "run_id": run_id, "panel_id": self.contract["panel_id"], "contract_sha256": CONTRACT_SHA256,
                       "timing": timing, "started_at": started, "completed_at": None, "status": "running",
                       "same_day_receipt_reused": False, "requests": [], "search_pages": _slots(self.contract),
                       "search_rows": [], "documents": [], "capture_source_sha256": {},
                       "eligible_daily_point": False, "label_release_at": None, "feature_available_at": None,
                       "baseline_status": "not_reviewed", "metrics": {"A_snapshot": None, "A_main": None, "B": None, "R": None},
                       "model_calls": 0, "production_writes": 0, "schedule_created": False,
                       "time_unit": "actual_fixed_prefix_snapshot_not_full_publication_day", "private_run_dir": None,
                       "public_summary_path": None}
        if not off_target and not timing["actual_start_in_operational_window"]:
            self.result.update(status="timing_not_in_window", completed_at=self.clock())
            path = self.root / BASE / "timing_rejections" / (run_id + ".json")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as handle:
                handle.write(serialized(public_summary(self.result)))
            return self.result
        self.directory = self.root / BASE / "runs" / run_id
        self.directory.mkdir(parents=True, exist_ok=False)
        self.result.update(private_run_dir=str(self.directory),
                           public_summary_path=str(self.root / "artifacts/manual-ai-labor-daily" / run_id / "news_summary.json"))
        write_json(self.directory / "frozen_contract.json", self.contract)
        for filename, path in SOURCE_FILES.items():
            raw = path.read_bytes()
            target = self.directory / "source" / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as handle:
                handle.write(raw)
            self.result["capture_source_sha256"][filename] = digest(raw)
        self._persist()
        day_slot.parent.mkdir(parents=True, exist_ok=True)
        try:
            with day_slot.open("xb") as handle:
                handle.write(serialized({"run_id": run_id, "target_date": target_date,
                                         "attempt_class": timing["attempt_class"], "contract_sha256": CONTRACT_SHA256,
                                         "claimed_at": started, "result_path": str(self.directory / "result.json")}))
        except FileExistsError:
            self.result.update(status="not_attempted_same_day_claimed_elsewhere", completed_at=self.clock())
            self._finish()
            return self._reuse(day_slot)
        self.client = NewsClientV03(self.root, self.directory, max_requests=self.contract["bounds"]["total"],
                                    transport=self.transport, clock=self.clock)
        emptied, last_times, search_stopped = set(), {}, None
        try:
            for slot in self.result["search_pages"]:
                qid = slot["query_id"]
                if qid in emptied:
                    slot.update(status="not_attempted_after_verified_empty_page", date_order_status="not_applicable_after_empty")
                    self._persist()
                    continue
                if search_stopped:
                    slot.update(status="not_attempted_after_invalid_search_response", stop_reason=search_stopped)
                    self._persist()
                    continue
                raw, rec = self.client.get(_search_url(slot["keyword"], slot["page"]), "search:" + qid + ":" + str(slot["page"]), allow_search=True)
                slot.update(attempted=rec["attempted"], request_sequence=rec.get("sequence"),
                            captured_at=rec.get("captured_at"), decided_at=rec.get("decided_at"))
                if raw is None:
                    slot["status"] = rec["status"]
                    self._persist()
                    continue
                try:
                    items = read_jsonp(raw.decode("utf8"))
                except (ValueError, UnicodeDecodeError, TypeError, AttributeError) as exc:
                    slot.update(status="invalid_search_schema_not_empty", error_type=type(exc).__name__)
                    search_stopped = slot["status"]
                    self._persist()
                    continue
                rows = [self._row(item, slot, rank, rec) for rank, item in enumerate(items, 1)]
                times = [r["provider_publication_at"] for r in rows if r["provider_publication_at"]]
                sequence = ([last_times[qid]] if qid in last_times else []) + times
                bad_order = any(a < b for a, b in zip(sequence, sequence[1:]))
                missing = sum(not r["provider_publication_at"] for r in rows)
                slot.update(row_count=len(items), returned_rows_retained=len(items), missing_provider_time_count=missing,
                            date_order_status="violates_descending_time" if bad_order else "unknown_missing_timestamps" if missing else "verified_descending_reported_time" if rows else "verified_empty",
                            status="oversized_response_invalid_all_rows_retained" if len(items) > 10 else "captured" if items else "verified_empty")
                if times:
                    last_times[qid] = times[-1]
                if not items:
                    emptied.add(qid)
                if len(items) > 10:
                    search_stopped = slot["status"]
                self._persist()
            self._documents()
            self._persist()
            queued = 0
            for doc in self.result["documents"]:
                if doc["body_fetch_status"] != "queued":
                    continue
                if queued >= self.contract["bounds"]["body_documents"]:
                    doc["body_fetch_status"] = "not_attempted_document_budget_exhausted"
                else:
                    queued += 1
                    parsed = self.client.fetch_article(doc["url"], doc["provider_publication_times"],
                                                       max_hops=self.contract["redirect_policy"]["max_hops"])
                    doc.update(parsed)
                    if doc["provider_publication_time_conflict"] and not doc.get("redirected_article_code_changed"):
                        doc.update(published_at=None, publication_precision="unknown", publication_time_conflict=True)
                self._persist()
            groups = {}
            for doc in self.result["documents"]:
                if doc["body_text"]:
                    groups.setdefault(doc["body_hash"], []).append(doc["id"])
            self.result["exact_body_duplicate_alerts"] = [ids for ids in groups.values() if len(ids) > 1]
            self.result.update(status="blocked_persistent_refusal_hold" if (self.root / self.contract["shared_refusal_hold"]).exists()
                               else "completed_capture_review_pending", completed_at=self.clock())
        except BaseException as exc:
            self.result.update(status="interrupted_partial_preserved" if not isinstance(exc, Exception) else "unexpected_error_partial_preserved",
                               error_type=type(exc).__name__, completed_at=self.clock())
            for slot in self.result["search_pages"]:
                if slot["status"] == "not_attempted_pending":
                    slot["status"] = "not_attempted_after_interruption"
            for doc in self.result["documents"]:
                if doc["body_fetch_status"] == "queued":
                    doc["body_fetch_status"] = "not_attempted_after_interruption"
            self._finish()
            if not isinstance(exc, Exception):
                raise
            return self.result
        self._finish()
        return self.result

    def _finish(self):
        self.result["coverage"] = coverage_summary(self.result)
        self._persist()
        write_json(Path(self.result["public_summary_path"]), public_summary(self.result))
        with (Path(self.result["public_summary_path"]).with_name("all_candidate_metadata.jsonl")).open("wb") as handle:
            for row in self.result["search_rows"]:
                handle.write(serialized(_public_row(row)) + b"\n")
        write_json(self.directory / "review_staging.json", {
            "run_id": self.result["run_id"], "contract_sha256": CONTRACT_SHA256, "status": "not_reviewed",
            "scope": "captured_text_reference_prefix_supplier_listing_ID_only",
            "documents": [{"document_id": d["id"], "row_ids": d["row_ids"], "body_hash": d["body_hash"],
                           "domain_eligible": None, "target_membership": None, "subclaims": [], "speaker_stance": None,
                           "author_stance": None, "conditions": None, "horizon": None, "quotes": [],
                           "reviewed_at": None, "label_release_at": None, "metric_eligible": False} for d in self.result["documents"]]})


def public_summary(result):
    keep = ("adapter_version", "run_id", "panel_id", "contract_sha256", "timing", "started_at", "completed_at", "status",
            "same_day_receipt_reused", "capture_source_sha256", "eligible_daily_point", "label_release_at", "feature_available_at",
            "baseline_status", "metrics", "private_run_dir", "public_summary_path", "time_unit")
    docs = [{k: v for k, v in d.items() if k != "body_text"} for d in result["documents"]]
    return {"schema_version": "ai-labor-daily-public-summary-v0.3", **{k: result.get(k) for k in keep},
            "search_pages": result["search_pages"], "documents": docs, "requests": result["requests"],
            "counts": {"requests": len(result["requests"]), "search_requests": sum(r["operation"].startswith("search:") for r in result["requests"]),
                       "body_requests": sum(r["operation"].startswith("body:") for r in result["requests"]),
                       "all_returned_rows": len(result["search_rows"]), "unique_documents": len(docs),
                       "body_captured": sum(bool(d["body_text"]) for d in result["documents"]),
                       "body_statuses": dict(Counter(d["body_fetch_status"] for d in result["documents"]))},
            "coverage": coverage_summary(result), "new_network_requests": result.get("new_network_requests", len(result["requests"])),
            "model_calls": 0, "production_writes": 0, "schedule_created": False,
            "warning": "Actual bounded-prefix snapshot; no automatic narrative labels, complete daily flow or ETF predictions."}


def collect(root, target_date, *, off_target=False, transport=None, clock=None, run_id=None, contract_path=None):
    return AILaborDaily(root, transport=transport, clock=clock, contract_path=contract_path).collect(
        target_date, off_target=off_target, run_id=run_id)


def read_saved(root, run_id):
    run_id = _run_id(run_id)
    directory = Path(root) / BASE / "runs" / run_id
    raw = (directory / "result.json").read_bytes()
    receipt = json.loads((directory / "receipt.json").read_text(encoding="utf8"))
    if receipt.get("result_sha256") != digest(raw):
        raise ValueError("Saved daily result hash mismatch")
    result = json.loads(raw)
    if result.get("run_id") != run_id or result.get("contract_sha256") != CONTRACT_SHA256:
        raise ValueError("Saved daily run identity mismatch")
    try:
        request_ledger = json.loads((directory / "requests.json").read_text(encoding="utf8"))
    except (OSError, ValueError) as exc:
        raise ValueError("Saved daily request ledger unavailable; partial capture cannot be reused as complete") from exc
    if serialized(request_ledger) != serialized(result["requests"]):
        raise ValueError("Saved daily request ledger mismatch; partial capture retained without retry")
    load_contract(root, directory / "frozen_contract.json")
    for filename, expected in result["capture_source_sha256"].items():
        if filename not in SOURCE_FILES or digest((directory / "source" / filename).read_bytes()) != expected:
            raise ValueError("Saved daily source hash mismatch")
    for request in result["requests"]:
        relative = request.get("private_response_file")
        if not relative or not re.fullmatch(r"raw/\d{3}\.raw", relative) or digest((directory / relative).read_bytes()) != request["response_sha256"]:
            raise ValueError("Saved daily raw response hash mismatch")
    for doc in result["documents"]:
        if digest(doc["body_text"].encode("utf8")) != doc["body_hash"]:
            raise ValueError("Saved daily text hash mismatch")
    return result
