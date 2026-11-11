"""Versioned, bounded two-pool AI/labor news acquisition; no semantic metrics.

Reference retrieval and positively targeted discovery never share a denominator.
All provider rows survive; reported publisher labels are metadata, not verification.
"""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler
from uuid import uuid4

from backend.adapters.xueqiu_source import NoRedirect
from backend.collection.ai_labor_probe import (
    CN, MAX_BYTES, REFUSALS, _search_url, _text, approved_article_url, digest,
    now, parse_body, serialized, time_chronology, write_json,
)
from backend.collection.news import read_jsonp, source_time

VERSION = "ai_labor_expanded_v0.2"
CONTRACT_RELATIVE = "config/ai_labor_panel_v02.json"
CONTRACT_SHA256 = "f6089d7858404862804a627d3b473d31f81a49723a14af2041cad3acc5e7cabc"
MAX_SEARCH, MAX_BODY, MAX_TOTAL = 14, 140, 154
REFERENCE_QUERIES = ("人工智能", "就业", "招聘", "岗位")
DISCOVERY_QUERIES = ("AI 替代", "人工智能 替代", "AI 裁员", "人工智能 裁员", "AI 岗位变化", "人工智能 工作")


def load_contract(root, contract_path=None):
    path = Path(contract_path) if contract_path else Path(root) / CONTRACT_RELATIVE
    value = json.loads(path.read_text(encoding="utf8"))
    core = dict(value)
    expected = core.pop("contract_sha256_excluding_this_field", None)
    if expected != CONTRACT_SHA256 or digest(serialized(core)) != CONTRACT_SHA256:
        raise ValueError("Frozen v02 contract hash mismatch; no request permitted")
    pools = value["pools"]
    if len(pools) != 2 or [p["pool_id"] for p in pools] != ["reference", "targeted_discovery"]:
        raise ValueError("Frozen pool identities differ")
    identities = []
    for pool, keywords, pages in zip(pools, (REFERENCE_QUERIES, DISCOVERY_QUERIES), ([1, 2], [1])):
        if pool["page_size"] != 10 or pool["sort"] != "time":
            raise ValueError("Frozen page size or sort differs")
        if tuple(q["keyword"] for q in pool["queries"]) != keywords:
            raise ValueError("Frozen query keywords differ")
        if any(q["pages"] != pages for q in pool["queries"]):
            raise ValueError("Frozen query pages differ")
        identities.extend(q["query_id"] for q in pool["queries"])
    if len(set(identities)) != 10:
        raise ValueError("Frozen query identities must be unique")
    return value


def _slots(contract):
    return [{"pool_id": pool["pool_id"], "query_id": q["query_id"], "keyword": q["keyword"],
             "page": page, "page_size": 10, "sort": "time", "status": "not_attempted_pending",
             "row_count": None, "attempted": False}
            for pool in contract["pools"] for q in pool["queries"] for page in q["pages"]]


def _hold(root):
    # The provider-wide v1 hold is deliberately shared. New panel IDs cannot
    # evade an earlier access refusal or silently replace its evidence.
    return Path(root) / ".private-social/ai-labor-probe/refusal_hold.json"


def preview(root, contract_path=None):
    contract = load_contract(root, contract_path)
    return {"adapter_version": VERSION, "mode": "preview_no_requests", "panel_id": contract["panel_id"],
            "contract_sha256": CONTRACT_SHA256, "execution": "manual_only", "model_calls": 0,
            "production_writes": 0, "schedule_created": False, "network_requests": 0,
            "search_plan": [{**s, "url": _search_url(s["keyword"], s["page"])} for s in _slots(contract)],
            "request_bounds": {"search": MAX_SEARCH, "body": MAX_BODY, "total": MAX_TOTAL},
            "publisher_policy": "all_reported_labels_retained_no_publisher_filter_no_official_verification",
            "refusal_hold_present": _hold(root).exists(), "cache_reuse": False,
            "warning": "Reference and targeted discovery stay separate. No automatic semantics or denominator."}


class AILaborExpanded:
    def __init__(self, root, *, transport=None, clock=None, contract_path=None):
        self.root = Path(root)
        self.contract = load_contract(root, contract_path)
        self.transport, self.clock = transport, clock or now
        self.base = self.root / ".private-social/ai-labor-expanded"
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.provider_stopped, self.stopped_hosts = None, {}
        self.result, self.directory = None, None

    def _persist(self):
        for filename, value in (("requests.json", self.result["requests"]),
                                ("search_rows.json", self.result["search_rows"]), ("result.json", self.result)):
            write_json(self.directory / filename, value)
        write_json(self.directory / "receipt.json", {
            "run_id": self.result["run_id"], "contract_sha256": CONTRACT_SHA256,
            "result_sha256": digest(serialized(self.result)), "saved_at": self.clock(),
            "requests_count": len(self.result["requests"]),
            "raw_hashes": [r["response_sha256"] for r in self.result["requests"] if r.get("response_sha256")]})

    def _request(self, url, operation):
        p = urlsplit(url)
        valid = ((p.hostname == "search-api-web.eastmoney.com" and p.path == "/search/jsonp") or
                 (p.hostname in {"finance.eastmoney.com", "stock.eastmoney.com"}
                  and re.fullmatch(r"/a/\d{15,24}\.html", p.path) and not p.query))
        if p.scheme != "https" or not valid or p.username or p.password or p.port not in (None, 443) or p.fragment:
            raise ValueError("Unapproved public destination")
        stopped = self.provider_stopped or self.stopped_hosts.get(p.hostname)
        if stopped:
            return None, {"status": "not_attempted_provider_stopped" if self.provider_stopped else "not_attempted_host_stopped",
                          "stop_reason": stopped, "captured_at": None, "decided_at": self.clock(), "attempted": False}
        requests = self.result["requests"]
        operation_count = sum(r["operation"].startswith(operation.split(":", 1)[0] + ":") for r in requests)
        if len(requests) >= MAX_TOTAL or operation_count >= (MAX_BODY if operation.startswith("body:") else MAX_SEARCH):
            return None, {"status": "not_attempted_budget_exhausted", "captured_at": None, "decided_at": self.clock(), "attempted": False}
        receipt = {"sequence": len(requests) + 1, "url": url, "host": p.hostname, "operation": operation,
                   "requested_at": self.clock(), "captured_at": None, "status": "request_in_progress",
                   "attempted": True, "http_status": None, "response_sha256": None}
        requests.append(receipt)
        self._persist()
        raw, caught = b"", None
        try:
            if self.transport is not None:
                value = self.transport(url, operation=operation)
                status, raw = value if isinstance(value, tuple) else (200, value)
                if not isinstance(raw, bytes):
                    raw = b""
                    raise TypeError("Transport response must be bytes")
                receipt["http_status"] = int(status)
            else:
                try:
                    with self.opener.open(Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/javascript,application/json,text/html,*/*"}), timeout=12) as response:
                        receipt["http_status"] = response.status
                        raw = response.read(MAX_BYTES + 1)
                except HTTPError as exc:
                    receipt["http_status"] = exc.code
                    raw = exc.read(MAX_BYTES + 1)
            status = receipt["http_status"]
            receipt["status"] = ("response_size_exceeded" if len(raw) > MAX_BYTES else "ok" if status == 200 else
                                 REFUSALS.get(status, "redirect_not_followed" if 300 <= status < 400 else "http_error_no_retry"))
        except BaseException as exc:
            receipt["status"] = "interrupted" if not isinstance(exc, Exception) else "transport_error_no_retry"
            receipt["error_type"] = type(exc).__name__
            caught = exc if not isinstance(exc, Exception) else None
        finally:
            receipt.update(captured_at=self.clock(), bytes=len(raw), response_sha256=digest(raw),
                           response_read_may_be_truncated=len(raw) > MAX_BYTES,
                           private_response_file=f"raw/{receipt['sequence']:03d}.raw")
            raw_path = self.directory / receipt["private_response_file"]
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            with raw_path.open("xb") as handle:
                handle.write(raw)
            if receipt["http_status"] in REFUSALS:
                self.provider_stopped = receipt["status"]
                hold = {"run_id": self.result["run_id"], "panel_id": self.result["panel_id"],
                        "held_at": self.clock(), "host": p.hostname, "status": receipt["status"],
                        "http_status": receipt["http_status"], "reason": "Persistent provider refusal; no retry or proxy/source rotation."}
                self.result.setdefault("refusals", []).append(hold)
                earlier = []
                if _hold(self.root).exists():
                    try:
                        earlier = json.loads(_hold(self.root).read_text(encoding="utf8")).get("refusals", [])
                    except (ValueError, TypeError, OSError):
                        earlier = [{"earlier_hold_unreadable": True}]
                write_json(_hold(self.root), {"active": True, "refusals": earlier + [hold]})
            self._persist()
        if caught:
            raise caught
        return (raw if receipt["status"] == "ok" else None), receipt

    def _row(self, item, slot, rank, receipt):
        row_dict = item if isinstance(item, dict) else {}
        code = row_dict.get("code")
        valid_code = isinstance(code, str) and re.fullmatch(r"\d{15,24}", code)
        row_id = f"{slot['pool_id']}:{slot['query_id']}:p{slot['page']}:r{rank}"
        reported = source_time(row_dict.get("date"))
        row = {"row_id": row_id, "pool_id": slot["pool_id"], "query_id": slot["query_id"],
               "keyword": slot["keyword"], "page": slot["page"], "rank_in_page": rank,
               "provider_rank": (slot["page"] - 1) * 10 + rank, "raw_row": item,
               "raw_row_sha256": digest(serialized(item)), "raw_response_sha256": receipt["response_sha256"],
               "canonical_id": "em:" + code if valid_code else "unresolved:" + row_id,
               "source_id_reported": code if isinstance(code, (str, int)) else None,
               "title": _text(row_dict.get("title")), "publisher_reported": _text(row_dict.get("mediaName")) or None,
               "publisher_raw": row_dict.get("mediaName"), "publisher_verified": False,
               "source_family_status": "reported_label_only_unverified_not_independent_vote",
               "approved_url": approved_article_url(row_dict.get("url"), code),
               "provider_publication_raw": row_dict.get("date"), "provider_publication_at": reported,
               "provider_publication_precision": "reported_second_not_independently_verified" if reported else "unknown",
               "provider_publication_chronology": time_chronology(reported, receipt["captured_at"]),
               "captured_at": receipt["captured_at"], "available_at": receipt["captured_at"],
               "row_status": "retained" if isinstance(item, dict) else "malformed_row_retained_unknown_potential",
               "semantic_status": "not_reviewed_no_keyword_domain_inference"}
        row["url_status"] = "approved_observed_URL_HTTPS_normalized" if row["approved_url"] else "missing_invalid_or_unapproved_observed_url"
        self.result["search_rows"].append(row)
        return row

    def _documents(self):
        groups = {}
        for row in self.result["search_rows"]:
            groups.setdefault(row["canonical_id"], []).append(row)
        documents = []
        for identity, rows in groups.items():
            labels = sorted({r["publisher_reported"] for r in rows if r["publisher_reported"]})
            urls = list(dict.fromkeys(r["approved_url"] for r in rows if r["approved_url"]))
            minutes = {r["provider_publication_at"][:16] for r in rows if r["provider_publication_at"]}
            valid_id = identity.startswith("em:")
            memberships = [{k: r[k] for k in ("row_id", "pool_id", "query_id", "keyword", "page", "provider_rank", "captured_at")} for r in rows]
            documents.append({"id": identity, "entry_id": identity, "row_ids": [r["row_id"] for r in rows],
                              "pool_memberships": sorted({r["pool_id"] for r in rows}), "query_memberships": memberships,
                              "title": next((r["title"] for r in rows if r["title"]), ""),
                              "publisher_reported": labels[0] if len(labels) == 1 else None,
                              "publisher_labels_reported": labels, "publisher_verified": False,
                              "publisher_label_conflict": len(labels) > 1, "source_family_status": "unverified_not_independent_vote",
                              "canonical_identity_status": "stable_provider_code" if valid_id else "unresolved_missing_or_invalid_code",
                              "canonical_identity_conflict": len(urls) > 1, "url": urls[0] if len(urls) == 1 else None,
                              "approved_observed_urls": urls,
                              "provider_publication_times": [r["provider_publication_at"] for r in rows],
                              "provider_publication_time_conflict": len(minutes) > 1 or any(r["provider_publication_chronology"]["future_minute_conflict"] is True for r in rows),
                              "first_candidate_available_at": min(r["available_at"] for r in rows),
                              "available_at": None, "captured_at": None, "body_text": "", "body_hash": digest(b""), "body_chars": 0,
                              "body_fetch_status": "queued" if valid_id and len(urls) == 1 else "body_not_attempted_route_unsupported" if valid_id and not urls else "not_attempted_unresolved_identity_or_url",
                              "body_complete": False, "quote_eligible": False, "captured_text_usability": "pending_review",
                              "domain_eligible": None, "target_membership": None, "author_stance": None,
                              "metric_eligible": False, "edited_at": None, "edit_time_status": "unknown"})
        self.result["documents"] = documents
        self._persist()

    def collect(self, run_id=None):
        run_id = run_id or datetime.now(CN).strftime("ai-labor-expanded-%Y%m%d-%H%M%S-") + uuid4().hex[:8]
        _validate_run_id(run_id)
        self.directory = self.base / "runs" / run_id
        self.directory.mkdir(parents=True, exist_ok=False)
        self.result = {"schema_version": "ai-labor-expanded-run-v0.2", "adapter_version": VERSION,
                       "run_id": run_id, "panel_id": self.contract["panel_id"], "contract_sha256": CONTRACT_SHA256,
                       "started_at": self.clock(), "completed_at": None, "status": "running", "cache_reused": False,
                       "time_unit": "actual_manual_retrieval_snapshot_not_publication_day_flow",
                       "sampling": "reference_snapshot_separate_from_purposive_targeted_discovery",
                       "requests": [], "search_pages": _slots(self.contract), "search_rows": [], "documents": [],
                       "baseline_status": "not_validated", "metrics": {"A_reference_snapshot": None, "A_main": None, "B": None, "R": None},
                       "model_calls": 0, "production_writes": 0, "schedule_created": False,
                       "private_run_dir": str(self.directory),
                       "public_summary_path": str(self.root / "artifacts/manual-ai-labor-expanded" / run_id / "news_summary.json")}
        write_json(self.directory / "frozen_contract.json", self.contract)
        source_files = {"ai_labor_expanded.py": Path(__file__), "ai_labor_probe_helpers.py": Path(__file__).with_name("ai_labor_probe.py")}
        for filename, path in source_files.items():
            value = path.read_bytes()
            (self.directory / filename).write_bytes(value)
            self.result.setdefault("capture_source_sha256", {})[filename] = digest(value)
        self._persist()
        if _hold(self.root).exists():
            for slot in self.result["search_pages"]:
                slot.update(status="not_attempted_persistent_refusal_hold", stop_reason="Shared provider refusal hold exists")
            self.result.update(status="blocked_persistent_refusal_hold", completed_at=self.clock())
            self._finish()
            return self.result
        emptied, last_times = set(), {}
        try:
            for slot in self.result["search_pages"]:
                qid = slot["query_id"]
                if qid in emptied:
                    slot.update(status="not_attempted_after_verified_empty_page", stop_reason="frozen_stop_if_empty_page")
                    self._persist()
                    continue
                raw, receipt = self._request(_search_url(slot["keyword"], slot["page"]), f"search:{qid}:{slot['page']}")
                slot.update(attempted=receipt["attempted"], request_sequence=receipt.get("sequence"),
                            captured_at=receipt["captured_at"], decided_at=receipt.get("decided_at"))
                if raw is None:
                    slot.update(status=receipt["status"], stop_reason=receipt.get("stop_reason"))
                    self._persist()
                    continue
                try:
                    rows = read_jsonp(raw.decode("utf8"))
                except (ValueError, UnicodeDecodeError, TypeError, AttributeError) as exc:
                    slot.update(status="invalid_search_schema_not_empty", error_type=type(exc).__name__)
                    self.stopped_hosts["search-api-web.eastmoney.com"] = slot["status"]
                    self._persist()
                    continue
                parsed_rows = [self._row(item, slot, rank, receipt) for rank, item in enumerate(rows, 1)]
                times = [r["provider_publication_at"] for r in parsed_rows if r["provider_publication_at"]]
                sequence = ([last_times[qid]] if qid in last_times else []) + times
                bad_order = any(a < b for a, b in zip(sequence, sequence[1:]))
                missing = sum(not r["provider_publication_at"] for r in parsed_rows)
                slot.update(row_count=len(rows), returned_rows_retained=len(rows), missing_provider_time_count=missing,
                            date_order_status="violates_descending_time" if bad_order else "unknown_missing_timestamps" if missing else "verified_descending_reported_time",
                            status="oversized_response_invalid_all_rows_retained" if len(rows) > 10 else "verified_empty" if not rows else "captured")
                if times:
                    last_times[qid] = times[-1]
                if not rows:
                    emptied.add(qid)
                if len(rows) > 10:
                    self.stopped_hosts["search-api-web.eastmoney.com"] = "oversized_response_invalid"
                self._persist()
            self._documents()
            for doc in self.result["documents"]:
                if doc["body_fetch_status"] != "queued":
                    continue
                raw, receipt = self._request(doc["url"], "body:" + doc["id"])
                doc.update(body_fetch_status=receipt["status"], body_request_sequence=receipt.get("sequence"),
                           captured_at=receipt["captured_at"], available_at=receipt["captured_at"] if raw is not None else None,
                           body_decided_at=receipt.get("decided_at"), body_raw_sha256=receipt.get("response_sha256"))
                if raw is not None:
                    try:
                        parsed = parse_body(raw, doc["provider_publication_times"], captured_at=receipt["captured_at"])
                        if doc["provider_publication_time_conflict"]:
                            parsed.update(published_at=None, publication_precision="unknown", publication_time_conflict=True)
                        parsed["parser_version"] = VERSION + ":shared_v1_ContentBody_bs4"
                        doc.update(parsed, body_fetch_status="captured_text_completeness_unverified")
                        page_label = doc["page_publisher_reported"]
                        doc["publisher_page_consistent"] = doc["publisher_reported"] == page_label if doc["publisher_reported"] and page_label else None
                    except (ValueError, UnicodeDecodeError, TypeError) as exc:
                        doc.update(body_fetch_status="article_parse_failed_no_retry", body_parse_error_type=type(exc).__name__)
                self._persist()
            duplicates = {}
            for doc in self.result["documents"]:
                if doc["body_text"]:
                    duplicates.setdefault(doc["body_hash"], []).append(doc["id"])
            self.result["exact_body_duplicate_alerts"] = [ids for ids in duplicates.values() if len(ids) > 1]
            self.result.update(status="completed_capture_review_pending", completed_at=self.clock())
        except BaseException as exc:
            self.result.update(status="interrupted_partial_preserved" if not isinstance(exc, Exception) else "unexpected_error_partial_preserved",
                               completed_at=self.clock(), error_type=type(exc).__name__)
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
        metadata_path = Path(self.result["public_summary_path"]).with_name("all_candidate_metadata.jsonl")
        with metadata_path.open("xb") as handle:
            for row in self.result["search_rows"]:
                handle.write(serialized(_public_row(row)) + b"\n")
        write_json(self.directory / "review_staging.json", {
            "run_id": self.result["run_id"], "contract_sha256": CONTRACT_SHA256, "status": "not_reviewed",
            "scope": "captured_text_only_reference_and_discovery_separate",
            "documents": [{"document_id": d["id"], "body_hash": d["body_hash"], "row_ids": d["row_ids"],
                           "pool_memberships": d["pool_memberships"], "domain_eligible": None,
                           "target_membership": None, "author_stance": None, "source_family": None,
                           "conditions": None, "horizon": None, "quotes": [], "reviewed_at": None,
                           "body_complete": False, "metric_eligible": False} for d in self.result["documents"]]})


def _public_row(row):
    return {k: v for k, v in row.items() if k not in {"raw_row", "publisher_raw"}}


def coverage_summary(result):
    page_ok = {"captured", "verified_empty", "not_attempted_after_verified_empty_page"}
    pools = {}
    for pool_id, expected in (("reference", 8), ("targeted_discovery", 6)):
        pages = [p for p in result["search_pages"] if p["pool_id"] == pool_id]
        rows = [r for r in result["search_rows"] if r["pool_id"] == pool_id]
        docs = [d for d in result["documents"] if pool_id in d["pool_memberships"]]
        complete = len(pages) == expected and all(p["status"] in page_ok for p in pages)
        order_unknown = any(p.get("date_order_status") in {"violates_descending_time", "unknown_missing_timestamps"} for p in pages)
        pools[pool_id] = {"prefix_search_complete": complete, "provider_date_order_verified": complete and not order_unknown,
                          "all_candidate_rows": len(rows), "unique_provider_identities": len(docs),
                          "missing_captured_body_documents": [d["id"] for d in docs if not d["body_text"]],
                          "unresolved_identity_documents": [d["id"] for d in docs if d["canonical_identity_status"] != "stable_provider_code" or d["canonical_identity_conflict"]],
                          "unresolved_publication_time_documents": [d["id"] for d in docs if d.get("publication_precision") != "minute" or d.get("publication_time_conflict")],
                          "denominator_known": False, "eligible_denominator": None, "target_numerator": None,
                          "metric_status": "review_pending" if pool_id == "reference" else "purposive_discovery_no_attention_denominator"}
    return {"pools": pools, "denominator_known": False, "eligible_denominator": None,
            "target_numerator": None, "baseline_status": "not_validated",
            "metric_unit": "stable_provider_ID_not_verified_original_content_or_independent_source_family",
            "scope_warning": "No cross-pool denominator; reference is a fixed retrieval prefix, not all news or publication-day flow. Targeted-only unknowns never suppress reference by themselves. Reposts/source families require separate review."}


def public_summary(result):
    document_fields = ("id", "entry_id", "row_ids", "pool_memberships", "query_memberships", "title", "url",
                       "publisher_reported", "publisher_labels_reported", "publisher_verified", "publisher_label_conflict",
                       "source_family_status", "canonical_identity_status", "canonical_identity_conflict", "body_fetch_status",
                       "body_hash", "body_chars", "body_complete", "captured_text_usability", "content_image_count",
                       "truncation_marker_alerts", "provider_publication_times", "page_headline_reported", "page_title_reported",
                       "page_publication_minute", "publication_precision", "publication_time_conflict", "provider_second_precision_independently_verified",
                       "first_candidate_available_at", "available_at", "captured_at", "edited_at", "edit_time_status", "publisher_page_consistent")
    return {"schema_version": "ai-labor-expanded-public-summary-v0.2",
            **{k: result[k] for k in ("adapter_version", "run_id", "panel_id", "contract_sha256", "started_at", "completed_at", "status",
                                     "baseline_status", "private_run_dir", "public_summary_path", "sampling", "time_unit", "metrics")},
            "capture_source_sha256": result["capture_source_sha256"],
            "search_pages": result["search_pages"], "requests": result["requests"],
            "documents": [{k: d.get(k) for k in document_fields} for d in result["documents"]],
            "counts": {"requests": len(result["requests"]), "search_requests": sum(r["operation"].startswith("search:") for r in result["requests"]),
                       "body_requests": sum(r["operation"].startswith("body:") for r in result["requests"]),
                       "all_returned_rows": len(result["search_rows"]), "unique_documents": len(result["documents"]),
                       "body_captured": sum(bool(d["body_text"]) for d in result["documents"]),
                       "body_statuses": dict(Counter(d["body_fetch_status"] for d in result["documents"]))},
            "coverage": coverage_summary(result), "cache_reused": False, "model_calls": 0,
            "production_writes": 0, "schedule_created": False,
            "warning": "All raw rows retained privately. Labels are reported, not official-source or independent-family verification. Capture is not semantic review."}


def _validate_run_id(run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", run_id) or run_id in {".", ".."}:
        raise ValueError("Invalid run ID")


def collect(root, *, transport=None, clock=None, run_id=None, contract_path=None):
    return AILaborExpanded(root, transport=transport, clock=clock, contract_path=contract_path).collect(run_id)


def read_saved(root, run_id):
    _validate_run_id(run_id)
    directory = Path(root) / ".private-social/ai-labor-expanded/runs" / run_id
    raw = (directory / "result.json").read_bytes()
    receipt = json.loads((directory / "receipt.json").read_text(encoding="utf8"))
    if receipt["result_sha256"] != digest(raw):
        raise ValueError("Saved result hash mismatch")
    result = json.loads(raw)
    if result.get("run_id") != run_id or result.get("contract_sha256") != CONTRACT_SHA256:
        raise ValueError("Saved run/contract identity mismatch")
    frozen = json.loads((directory / "frozen_contract.json").read_text(encoding="utf8"))
    frozen_expected = frozen.pop("contract_sha256_excluding_this_field", None)
    if frozen_expected != CONTRACT_SHA256 or digest(serialized(frozen)) != CONTRACT_SHA256:
        raise ValueError("Saved contract hash mismatch")
    for filename, expected in result["capture_source_sha256"].items():
        if filename not in {"ai_labor_expanded.py", "ai_labor_probe_helpers.py"} or digest((directory / filename).read_bytes()) != expected:
            raise ValueError("Saved capture source hash mismatch")
    for request in result["requests"]:
        relative = request.get("private_response_file")
        if not relative or not re.fullmatch(r"raw/\d{3}\.raw", relative) or digest((directory / relative).read_bytes()) != request["response_sha256"]:
            raise ValueError("Saved raw-response hash mismatch")
    for doc in result["documents"]:
        if digest(doc["body_text"].encode("utf8")) != doc["body_hash"]:
            raise ValueError("Saved captured-text hash mismatch")
    return result
