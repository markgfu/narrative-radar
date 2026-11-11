"""Immutable manual AI-labor retrieval pilot, separate from production panels.

The frozen contract defines a bounded search sample, not a newspaper universe or
daily market attention.  Every returned row is retained; classification is a
separate, hash-bound review.  This module never loads social credentials or DBs.
"""
from collections import Counter
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, ProxyHandler
from uuid import uuid4

from backend.adapters.xueqiu_source import NoRedirect
from backend.collection.news import clean_search, parse_article, read_jsonp, source_time

VERSION = "ai_labor_probe_v0.1"
CONTRACT_SHA256 = "dd3df9fb2189a45762761bee3b0ffe270e4c303e08aa21d72c1abff94253e267"
CONTRACT_RELATIVE = "artifacts/research-20261015-ai-work-review-v01/collection_panel_v01.json"
MAX_BYTES = 4_000_000
CN = timezone(timedelta(hours=8))
PUBLISHERS = ("中国证券报", "上海证券报", "证券时报", "证券日报")
REFUSALS = {401: "auth_required", 403: "access_denied", 429: "rate_limited"}


def now():
    return datetime.now(CN).isoformat()


def serialized(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf8")


def digest(value):
    return sha256(value).hexdigest()


def write_json(path, value):
    """Replace one receipt atomically. Raw files are immutable exclusive writes."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(serialized(value))
    temporary.replace(path)


def load_contract(root, contract_path=None):
    path = Path(contract_path) if contract_path else Path(root) / CONTRACT_RELATIVE
    value = json.loads(path.read_text(encoding="utf8"))
    core = dict(value)
    expected = core.pop("contract_sha256_excluding_this_field", None)
    actual = digest(serialized(core))
    if expected != CONTRACT_SHA256 or actual != CONTRACT_SHA256:
        raise ValueError("Frozen AI-labor contract hash mismatch; no request permitted")
    return value


def _text(value):
    return clean_search(value) if isinstance(value, str) else ""


def approved_article_url(value, code):
    """Only an observed stable-code link; never manufacture/follow alternatives."""
    if not isinstance(code, str) or not re.fullmatch(r"\d{15,24}", code) or not isinstance(value, str):
        return None
    try:
        p = urlsplit(value)
        if (p.scheme not in {"http", "https"} or p.hostname not in {"finance.eastmoney.com", "stock.eastmoney.com"}
                or p.username or p.password or p.port not in (None, 443) or p.query or p.fragment
                or p.path != "/a/" + code + ".html"):
            return None
        return "https://" + p.hostname + p.path
    except ValueError:
        return None


def _search_url(keyword, page):
    inner = {"uid": "", "keyword": keyword, "type": ["cmsArticleWebOld"], "client": "web", "clientType": "web", "clientVersion": "curr",
             "param": {"cmsArticleWebOld": {"searchScope": "default", "sort": "time", "pageIndex": page, "pageSize": 10, "preTag": "", "postTag": ""}}}
    return "https://search-api-web.eastmoney.com/search/jsonp?" + urlencode({"cb": "narrativeCallback", "param": json.dumps(inner, ensure_ascii=False)})


def preview(root, contract_path=None):
    contract = load_contract(root, contract_path)
    panel = contract["bounded_retrieval_panel"]
    hold = Path(root) / ".private-social/ai-labor-probe/refusal_hold.json"
    return {"adapter_version": VERSION, "mode": "preview_no_requests", "panel_id": panel["panel_id"],
            "contract_sha256": CONTRACT_SHA256, "execution": "manual_only", "new_schedule_created": False,
            "search_plan": [{"query_id": q["query_id"], "keyword": q["keyword"], "page": page, "page_size": 10,
                             "sort": "time", "url": _search_url(q["keyword"], page)} for q in panel["queries"] for page in (1, 2)],
            "publisher_labels": list(PUBLISHERS), "request_bounds": {"search": 4, "body": 40, "total": 44},
            "stop_if_empty_page": True, "refusal_hold_present": hold.exists(), "cache_reuse": False,
            "production_writes": 0, "model_calls": 0,
            "sampling": panel["estimand"], "warning": "All candidate rows and failures retained. Captured text requires separate review; A_main/R/B remain uncomputed."}


def time_chronology(reported_at, captured_at, *, precision="second"):
    """Reported seconds are not independently verified by a minute display."""
    if not reported_at or not captured_at:
        return {"status": "unknown_missing_timestamp", "future_minute_conflict": None}
    try:
        published, captured = datetime.fromisoformat(reported_at), datetime.fromisoformat(captured_at)
        if published.tzinfo is None or captured.tzinfo is None:
            raise ValueError("Missing timezone")
        if published.replace(second=0, microsecond=0) > captured.replace(second=0, microsecond=0):
            return {"status": "reported_minute_after_actual_capture_minute", "future_minute_conflict": True}
        if precision == "second" and published > captured:
            return {"status": "provider_second_after_capture_same_minute_precision_unverified", "future_minute_conflict": False}
        return {"status": "not_future_at_reported_precision", "future_minute_conflict": False}
    except (ValueError, TypeError):
        return {"status": "unknown_invalid_or_timezone_missing", "future_minute_conflict": None}


def parse_body(raw, search_times, *, captured_at=None):
    """Keep provider seconds and page minutes distinct, even on agreement."""
    from bs4 import BeautifulSoup
    primary = next((t for t in search_times if t), None)
    parsed = parse_article(raw, primary)
    encoding = "gb18030" if re.search(br'charset=["\s]*(gb2312|gbk)', raw[:5000], re.I) else "utf8"
    soup = BeautifulSoup(raw.decode(encoding), "html.parser")
    node = soup.select_one("#ContentBody")
    headline = soup.select_one("h1")
    page_title = soup.select_one("title")
    displays, page_publishers = [], []
    for item in soup.select(".item, .time"):
        text = item.get_text(" ", strip=True)
        if re.fullmatch(r"\d{4}年\d{1,2}月\d{1,2}日 \d{2}:\d{2}", text) or re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", text):
            displays.append(text)
        match = re.fullmatch(r"来源[：:]\s*(.{1,100})", text)
        if match:
            page_publishers.append(match.group(1).strip())
    displays = list(dict.fromkeys(displays))
    page_publishers = list(dict.fromkeys(page_publishers))
    minute = None
    if len(displays) == 1:
        try:
            fmt = "%Y年%m月%d日 %H:%M" if "年" in displays[0] else "%Y-%m-%d %H:%M"
            minute = datetime.strptime(displays[0], fmt).replace(tzinfo=CN).isoformat()
        except ValueError:
            pass
    search_minutes = {datetime.fromisoformat(t).replace(second=0, microsecond=0).isoformat() for t in search_times if t}
    matched = bool(minute in search_minutes) if minute and search_minutes else None
    chronology = time_chronology(minute, captured_at, precision="minute")
    conflict = len(search_minutes) > 1 or len(displays) > 1 or matched is False or chronology["future_minute_conflict"] is True
    body = parsed["body"]
    markers = [m for m in ("阅读全文", "点击展开", "展开全文", "加载更多") if m in body]
    return {"body_text": body, "body_hash": parsed["body_hash"], "body_chars": len(body),
            "body_complete": False, "quote_eligible": False,
            "captured_text_scope": "ContentBody_text_only_images_links_attachments_edit_history_unverified",
            "captured_text_usability": "pending_review", "parser_version": VERSION + ":ContentBody_bs4",
            "page_headline_reported": headline.get_text(" ", strip=True) if headline else None,
            "page_title_reported": page_title.get_text(" ", strip=True) if page_title else None,
            "article_identity_review_status": "pending_scope_and_title_review",
            "content_image_count": len(node.select("img")), "content_iframe_count": len(node.select("iframe, video, audio")),
            "truncation_marker_alerts": markers, "image_text_completeness": "not_verified_ignored_text_only",
            "page_publication_displays": displays, "page_publication_minute": minute,
            "page_publisher_reported": page_publishers[0] if len(page_publishers) == 1 else None,
            "page_publisher_labels": page_publishers,
            "search_page_minute_matches": matched, "publication_time_conflict": conflict,
            "page_publication_chronology": chronology,
            "published_at": None if conflict else minute,
            "publication_precision": "minute" if minute and not conflict else "unknown",
            "provider_second_precision_independently_verified": False,
            "publication_basis": "provider_reported_seconds_and_page_display_minute_kept_separate",
            "edited_at": None, "edit_time_status": "unknown_not_extracted_or_inferred"}


class AILaborProbe:
    def __init__(self, root, *, transport=None, clock=None, contract_path=None):
        self.root = Path(root)
        self.contract = load_contract(self.root, contract_path)
        self.transport = transport
        self.clock = clock or now
        self.base = self.root / ".private-social/ai-labor-probe"
        # Explicit direct public requests: do not discover/read credentials or
        # switch an existing proxy. Refusal persists across run IDs.
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.result = None
        self.directory = None
        self.stopped_hosts = {}
        self.provider_stopped = None

    def preview(self):
        panel = self.contract["bounded_retrieval_panel"]
        return {"adapter_version": VERSION, "panel_id": panel["panel_id"], "contract_sha256": CONTRACT_SHA256,
                "search_requests_max": 4, "body_requests_max": 40, "total_requests_max": 44,
                "network_requests": 0, "queries": panel["queries"], "refusal_hold_present": (self.base / "refusal_hold.json").exists()}

    def _persist(self):
        result = self.result
        write_json(self.directory / "requests.json", result["requests"])
        write_json(self.directory / "search_rows.json", result["search_rows"])
        write_json(self.directory / "result.json", result)
        write_json(self.directory / "receipt.json", {"run_id": result["run_id"], "contract_sha256": CONTRACT_SHA256,
                                                   "result_sha256": digest(serialized(result)), "saved_at": self.clock(),
                                                   "requests_count": len(result["requests"]), "raw_hashes": [r["response_sha256"] for r in result["requests"] if r.get("response_sha256")]})

    def _request(self, url, operation):
        p = urlsplit(url)
        valid = ((p.hostname == "search-api-web.eastmoney.com" and p.path == "/search/jsonp") or
                 (p.hostname in {"finance.eastmoney.com", "stock.eastmoney.com"} and re.fullmatch(r"/a/\d{15,24}\.html", p.path) and not p.query))
        if p.scheme != "https" or not valid or p.username or p.password or p.port not in (None, 443) or p.fragment:
            raise ValueError("Unapproved public destination")
        if self.provider_stopped:
            return None, {"status": "not_attempted_provider_stopped", "stop_reason": self.provider_stopped,
                          "captured_at": None, "decided_at": self.clock(), "attempted": False}
        if p.hostname in self.stopped_hosts:
            return None, {"status": "not_attempted_host_stopped", "stop_reason": self.stopped_hosts[p.hostname], "captured_at": None, "decided_at": self.clock(), "attempted": False}
        requests = self.result["requests"]
        if len(requests) >= 44 or (operation.startswith("body:") and sum(r["operation"].startswith("body:") for r in requests) >= 40):
            return None, {"status": "not_attempted_budget_exhausted", "captured_at": None, "decided_at": self.clock(), "attempted": False}
        receipt = {"sequence": len(requests) + 1, "url": url, "host": p.hostname, "operation": operation,
                   "requested_at": self.clock(), "captured_at": None, "status": "request_in_progress", "attempted": True,
                   "http_status": None, "response_sha256": None}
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
            # Keep all bytes returned by the bounded transport (including limit+1
            # sentinel); never present them as a complete oversized response.
            receipt.update(captured_at=self.clock(), bytes=len(raw), response_sha256=digest(raw),
                           response_read_may_be_truncated=len(raw) > MAX_BYTES,
                           private_response_file=f"raw/{receipt['sequence']:03d}.raw")
            path = self.directory / receipt["private_response_file"]
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as handle:
                handle.write(raw)
            if receipt["http_status"] in REFUSALS:
                self.stopped_hosts[p.hostname] = receipt["status"]
                # All approved search/finance/stock hosts belong to the same
                # provider. A refusal cannot be worked around by continuing
                # with another already-listed host in this run.
                self.provider_stopped = receipt["status"]
                hold = {"run_id": self.result["run_id"], "held_at": self.clock(), "host": p.hostname,
                        "status": receipt["status"], "http_status": receipt["http_status"],
                        "reason": "Persistent refusal; no retry/account/proxy/route rotation. Investigate normally before any later collection."}
                # Keep earlier refusal evidence too; never clear it on a new run.
                holds = self.result.setdefault("refusals", [])
                holds.append(hold)
                write_json(self.base / "refusal_hold.json", {"active": True, "refusals": holds})
            self._persist()
        if caught:
            raise caught
        return (raw if receipt["status"] == "ok" else None), receipt

    def _row(self, item, slot, rank, receipt):
        is_dict = isinstance(item, dict)
        item_dict = item if is_dict else {}
        code = item_dict.get("code")
        valid_code = isinstance(code, str) and re.fullmatch(r"\d{15,24}", code)
        publisher_raw = item_dict.get("mediaName")
        publisher = _text(publisher_raw)
        scope = "selected_reported_label" if publisher in PUBLISHERS else "outside_reported_publisher_frame" if publisher else "unknown_potential_publisher"
        row_id = f"{slot['query_id']}:p{slot['page']}:r{rank}"
        canonical = "em:" + code if valid_code else "unresolved:" + row_id
        url = approved_article_url(item_dict.get("url"), code)
        reported_time = source_time(item_dict.get("date"))
        chronology = time_chronology(reported_time, receipt["captured_at"])
        row = {"row_id": row_id, "query_id": slot["query_id"], "keyword": slot["keyword"], "page": slot["page"],
               "provider_rank": (slot["page"] - 1) * 10 + rank, "rank_in_page": rank,
               "raw_row": item, "raw_row_sha256": digest(serialized(item)), "raw_response_sha256": receipt["response_sha256"],
               "canonical_id": canonical, "source_id_reported": code if isinstance(code, (str, int)) else None,
               "title": _text(item_dict.get("title")), "publisher_reported": publisher or None,
               "publisher_scope": scope, "publisher_verified": False, "approved_url": url,
               "url_status": "approved_observed_URL_HTTPS_normalized" if url else "missing_invalid_or_unapproved_observed_url",
               "provider_publication_raw": item_dict.get("date"), "provider_publication_at": reported_time,
               "provider_publication_precision": "reported_second_not_independently_verified" if reported_time else "unknown",
               "provider_publication_chronology": chronology,
               "captured_at": receipt["captured_at"], "available_at": receipt["captured_at"],
               "row_status": "retained" if is_dict else "malformed_row_retained_unknown_potential",
               "semantic_status": "not_reviewed_no_keyword_domain_inference"}
        self.result["search_rows"].append(row)
        return row

    def _documents(self):
        grouped = {}
        for row in self.result["search_rows"]:
            grouped.setdefault(row["canonical_id"], []).append(row)
        documents = []
        for identity, rows in grouped.items():
            if all(r["publisher_scope"] == "outside_reported_publisher_frame" for r in rows):
                continue
            labels = {r["publisher_reported"] for r in rows if r["publisher_reported"]}
            selected = any(r["publisher_scope"] == "selected_reported_label" for r in rows)
            urls = list(dict.fromkeys(r["approved_url"] for r in rows if r["approved_url"]))
            minutes = {t[:16] for r in rows if (t := r["provider_publication_at"])}
            valid_ids = not identity.startswith("unresolved:")
            unknown_pub = any(r["publisher_scope"] == "unknown_potential_publisher" for r in rows)
            identity_conflict = len(labels) > 1 or len(urls) > 1
            doc = {"id": identity, "row_ids": [r["row_id"] for r in rows], "title": next((r["title"] for r in rows if r["title"]), ""),
                   "publisher_reported": next(iter(labels)) if len(labels) == 1 else None, "publisher_labels_reported": sorted(labels),
                   "publisher_verified": False, "publisher_scope_status": "selected_reported_label" if selected and not unknown_pub and not identity_conflict else "unknown_potential_publisher",
                   "has_selected_publisher_row": selected, "canonical_identity_status": "stable_provider_code" if valid_ids else "unresolved_missing_or_invalid_code",
                   "canonical_identity_conflict": identity_conflict, "url": urls[0] if len(urls) == 1 else None,
                   "approved_observed_urls": urls, "provider_publication_times": [r["provider_publication_at"] for r in rows],
                   "provider_publication_time_conflict": len(minutes) > 1 or any(r["provider_publication_chronology"]["future_minute_conflict"] is True for r in rows),
                   "provider_publication_chronology": [r["provider_publication_chronology"] for r in rows],
                   "first_candidate_available_at": min(r["available_at"] for r in rows),
                   "available_at": None, "captured_at": None, "body_text": "", "body_hash": digest(b""), "body_chars": 0,
                   "body_fetch_status": "queued" if selected and len(urls) == 1 and valid_ids else "not_attempted_unresolved_identity_url_or_publisher",
                   "body_complete": False, "quote_eligible": False, "captured_text_usability": "pending_review",
                   "domain_eligible": None, "target_membership": None, "author_stance": None,
                   "metric_eligible": False, "edited_at": None, "edit_time_status": "unknown"}
            documents.append(doc)
        self.result["documents"] = documents
        self._persist()

    def collect(self, run_id=None):
        run_id = run_id or datetime.now(CN).strftime("ai-labor-%Y%m%d-%H%M%S-") + uuid4().hex[:8]
        if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", run_id) or run_id in {".", ".."}:
            raise ValueError("Invalid run ID")
        self.directory = self.base / "runs" / run_id
        self.directory.mkdir(parents=True, exist_ok=False)
        panel = self.contract["bounded_retrieval_panel"]
        started = self.clock()
        self.result = {"schema_version": "ai-labor-manual-run-v0.1", "adapter_version": VERSION, "run_id": run_id,
                       "panel_id": panel["panel_id"], "contract_sha256": CONTRACT_SHA256, "started_at": started,
                       "completed_at": None, "status": "running", "cache_reused": False,
                       "sampling": panel["estimand"], "time_unit": "actual_manual_retrieval_snapshot_not_publication_day_flow",
                       "requests": [], "search_pages": [{"query_id": q["query_id"], "keyword": q["keyword"], "page": page, "page_size": 10,
                                                           "status": "not_attempted_pending", "row_count": None, "attempted": False}
                                                          for q in panel["queries"] for page in (1, 2)],
                       "search_rows": [], "documents": [], "baseline_status": "not_validated", "metrics": {"A_probe_snapshot": None, "B_probe_clear_stance": None, "R": None, "A_main": None},
                       "model_calls": 0, "production_writes": 0, "schedule_created": False,
                       "private_run_dir": str(self.directory), "public_summary_path": str(self.root / "artifacts/manual-ai-labor" / run_id / "news_summary.json")}
        write_json(self.directory / "frozen_contract.json", self.contract)
        self._persist()
        if (self.base / "refusal_hold.json").exists():
            for slot in self.result["search_pages"]:
                slot.update(status="not_attempted_persistent_refusal_hold", stop_reason="Earlier refusal requires normal investigation; changing run ID does not refresh permission")
            self.result.update(status="blocked_persistent_refusal_hold", completed_at=self.clock())
            self._finish()
            return self.result
        last_times, emptied = {}, set()
        try:
            for slot in self.result["search_pages"]:
                qid = slot["query_id"]
                if qid in emptied:
                    slot.update(status="not_attempted_after_verified_empty_page", row_count=None, stop_reason="frozen_stop_if_empty_page")
                    self._persist()
                    continue
                raw, receipt = self._request(_search_url(slot["keyword"], slot["page"]), f"search:{qid}:{slot['page']}")
                slot.update(attempted=receipt["attempted"], request_sequence=receipt.get("sequence"), captured_at=receipt["captured_at"], decided_at=receipt.get("decided_at"))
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
                valid_times = [r["provider_publication_at"] for r in parsed_rows if r["provider_publication_at"]]
                prior = last_times.get(qid)
                sequence = ([prior] if prior else []) + valid_times
                order_bad = any(a < b for a, b in zip(sequence, sequence[1:]))
                missing_times = sum(not r["provider_publication_at"] for r in parsed_rows)
                slot.update(row_count=len(rows), returned_rows_retained=len(parsed_rows),
                            date_order_status="violates_descending_time" if order_bad else "unknown_missing_timestamps" if missing_times else "verified_descending_reported_time",
                            missing_provider_time_count=missing_times,
                            status="oversized_response_invalid_all_rows_retained" if len(rows) > 10 else "verified_empty" if not rows else "captured")
                if valid_times:
                    last_times[qid] = valid_times[-1]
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
                        doc.update(parsed, body_fetch_status="captured_text_completeness_unverified", body_raw_sha256=receipt["response_sha256"])
                        page_label = doc["page_publisher_reported"]
                        doc["publisher_page_consistent"] = doc["publisher_reported"] == page_label if doc["publisher_reported"] and page_label else None
                    except (ValueError, UnicodeDecodeError, TypeError) as exc:
                        doc.update(body_fetch_status="article_parse_failed_no_retry", body_parse_error_type=type(exc).__name__)
                self._persist()
            groups = {}
            for doc in self.result["documents"]:
                if doc["body_text"]:
                    groups.setdefault(doc["body_hash"], []).append(doc["id"])
            self.result["exact_body_duplicate_alerts"] = [ids for ids in groups.values() if len(ids) > 1]
            self.result.update(status="completed_capture_review_pending", completed_at=self.clock())
        except BaseException as exc:
            self.result.update(status="interrupted_partial_preserved" if not isinstance(exc, Exception) else "unexpected_error_partial_preserved", completed_at=self.clock(), error_type=type(exc).__name__)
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
        result = self.result
        result["coverage"] = coverage_summary(result)
        self._persist()
        staging = {"review_version": "ai-labor-captured-text-review-v0.1", "run_id": result["run_id"], "contract_sha256": CONTRACT_SHA256,
                   "status": "not_reviewed", "scope": "captured_ContentBody_text_sample_not_certified_whole_articles", "reviewer": None,
                   "documents": [{"document_id": d["id"], "body_hash": d["body_hash"], "row_ids": d["row_ids"],
                                  "captured_text_usability": "pending", "usability_reason": None, "domain_eligible": None,
                                  "target_membership": None, "subclaims": [], "author_stance": None,
                                  "conditions": None, "horizon": None, "quotes": [], "reviewed_at": None,
                                  "body_complete": False} for d in result["documents"]]}
        target = self.directory / "review_staging.json"
        if not target.exists():
            write_json(target, staging)
        summary = public_summary(result)
        write_json(Path(result["public_summary_path"]), summary)


def coverage_summary(result):
    pages, docs = result["search_pages"], result["documents"]
    page_ok = {"captured", "verified_empty", "not_attempted_after_verified_empty_page"}
    search_complete = len(pages) == 4 and all(p["status"] in page_ok for p in pages)
    order_unknown = any(p.get("date_order_status") in {"violates_descending_time", "unknown_missing_timestamps"} for p in pages)
    missing_body = [d["id"] for d in docs if not d["body_text"]]
    unknown_frame = [d["id"] for d in docs if d["publisher_scope_status"] != "selected_reported_label" or d["canonical_identity_status"] != "stable_provider_code" or d["canonical_identity_conflict"]]
    time_unknown = [d["id"] for d in docs if d.get("publication_precision") != "minute" or d.get("publication_time_conflict") or d["provider_publication_time_conflict"]]
    return {"prefix_search_complete": search_complete, "prefix_is_complete_publication_history": False,
            "provider_date_order_verified": not order_unknown and search_complete,
            "potential_unknown_frame_documents": unknown_frame, "missing_captured_body_documents": missing_body,
            "unresolved_publication_time_documents": time_unknown,
            "captured_text_review_required": bool(docs), "pending_domain_target_review_count": len(docs),
            "denominator_known": False, "eligible_denominator": None, "target_numerator": None,
            "baseline_status": "not_validated", "A_probe_snapshot": None,
            "gate_reasons": (["prefix_search_incomplete"] if not search_complete else []) +
                            (["provider_sort_or_time_unknown"] if order_unknown else []) +
                            (["unknown_potential_frame_members"] if unknown_frame else []) +
                            (["missing_candidate_text"] if missing_body else []) +
                            (["publication_time_unresolved"] if time_unknown else []) +
                            (["captured_text_domain_target_and_dedup_review_pending"] if docs else ["zero_possible_domain_denominator_requires_explicit_review"]),
            "scope_warning": "Only the declared manual retrieval prefix. No daily market propagation or A_main; source body_complete remains false."}


def public_summary(result):
    """Allowlisted metadata only: no raw rows, excerpts, full text or config."""
    pages = [{k: v for k, v in p.items() if k not in {"raw", "body", "raw_row"}} for p in result["search_pages"]]
    documents = []
    for d in result["documents"]:
        documents.append({k: d.get(k) for k in ("id", "row_ids", "title", "url", "publisher_reported", "publisher_scope_status", "publisher_verified",
                                               "canonical_identity_status", "canonical_identity_conflict", "body_fetch_status", "body_hash", "body_chars", "body_complete",
                                               "captured_text_usability", "content_image_count", "truncation_marker_alerts", "provider_publication_times",
                                               "page_headline_reported", "page_title_reported", "article_identity_review_status",
                                               "page_publication_minute", "publication_precision", "publication_time_conflict", "provider_second_precision_independently_verified",
                                               "provider_publication_chronology", "page_publication_chronology",
                                               "first_candidate_available_at", "available_at", "edited_at", "edit_time_status", "publisher_page_consistent")})
    return {"schema_version": "ai-labor-public-run-summary-v0.1", "adapter_version": result["adapter_version"], "run_id": result["run_id"],
            "panel_id": result["panel_id"], "contract_sha256": result["contract_sha256"], "started_at": result["started_at"],
            "completed_at": result["completed_at"], "status": result["status"], "baseline_status": result["baseline_status"],
            "private_run_dir": result["private_run_dir"], "public_summary_path": result["public_summary_path"],
            "search_pages": pages, "documents": documents, "requests": result["requests"],
            "counts": {"requests": len(result["requests"]), "search_requests": sum(r["operation"].startswith("search:") for r in result["requests"]),
                       "body_requests": sum(r["operation"].startswith("body:") for r in result["requests"]),
                       "all_returned_rows": len(result["search_rows"]), "unique_selected_or_unknown_documents": len(result["documents"]),
                       "outside_publisher_rows_retained": sum(r["publisher_scope"] == "outside_reported_publisher_frame" for r in result["search_rows"]),
                       "unknown_publisher_rows_retained": sum(r["publisher_scope"] == "unknown_potential_publisher" for r in result["search_rows"]),
                       "body_captured": sum(bool(d["body_text"]) for d in result["documents"]),
                       "body_statuses": dict(Counter(d["body_fetch_status"] for d in result["documents"]))},
            "coverage": coverage_summary(result), "metrics": result["metrics"], "cache_reused": False,
            "model_calls": 0, "production_writes": 0, "schedule_created": False,
            "sampling": result["sampling"], "time_unit": result["time_unit"],
            "warning": "Publication timestamps are reported separately from actual availability. Completeness and labels require hash-bound review; original publisher unverified."}


def collect(root, *, transport=None, clock=None, run_id=None, contract_path=None):
    return AILaborProbe(root, transport=transport, clock=clock, contract_path=contract_path).collect(run_id)


def read_saved(root, run_id):
    """Read-only integrity check; a broken receipt never triggers recollection."""
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", run_id) or run_id in {".", ".."}:
        raise ValueError("Invalid run ID")
    directory = Path(root) / ".private-social/ai-labor-probe/runs" / run_id
    result_raw = (directory / "result.json").read_bytes()
    receipt = json.loads((directory / "receipt.json").read_text(encoding="utf8"))
    if receipt["result_sha256"] != digest(result_raw):
        raise ValueError("Saved result hash mismatch")
    result = json.loads(result_raw)
    if result.get("run_id") != run_id or result.get("contract_sha256") != CONTRACT_SHA256:
        raise ValueError("Saved run/contract identity mismatch")
    for request in result["requests"]:
        relative = request.get("private_response_file")
        if not relative or not re.fullmatch(r"raw/\d{3}\.raw", relative) or digest((directory / relative).read_bytes()) != request["response_sha256"]:
            raise ValueError("Saved raw-response hash mismatch")
    for doc in result["documents"]:
        if digest(doc["body_text"].encode("utf8")) != doc["body_hash"]:
            raise ValueError("Saved captured-text hash mismatch")
    return result
