"""One explicit, append-only repair of one already observed diagnostic article.

The frozen daily collector and all its captures remain untouched. This adapter
does not add a daily observation, search, retry, replace an article, or infer an
edit time. A persistent claim prevents a second acquisition chosen by outcome.
"""
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener, ProxyHandler

from backend.adapters.xueqiu_source import NoRedirect
from backend.collection.ai_labor_daily import read_saved as parent_saved, _run_id
from backend.collection.ai_labor_probe import MAX_BYTES, REFUSALS, digest, now, parse_body, serialized, write_json
from backend.collection.news_transport_v03 import ARTICLE_HOSTS, REDIRECTS, article_code

HASH = "01a527fb7ba4628c5283f6f960bcf45b049b81356873da2c5f33aadf4b821b54"
CONTRACT = "config/ai_labor_supplement_v01.json"
BASE = ".private-social/ai-labor-supplement"
TARGET_ID = "em:202610153896747553"
TARGET_CODE = "202610153896747553"


def load_contract(root, path=None):
    value = json.loads((Path(path) if path else Path(root) / CONTRACT).read_text(encoding="utf8"))
    core = dict(value)
    if core.pop("contract_sha256_excluding_this_field", None) != HASH or digest(serialized(core)) != HASH:
        raise ValueError("Frozen exact supplement contract mismatch")
    return value


def _parent(root, contract):
    parent = parent_saved(root, contract["source_run_id"])
    directory = Path(parent["private_run_dir"])
    if digest((directory / "result.json").read_bytes()) != contract["source_result_sha256"]:
        raise ValueError("Supplement parent result changed")
    doc = next((d for d in parent["documents"] if d["id"] == TARGET_ID), None)
    target = contract["target"]
    if doc is None or any(doc.get(k) != target[k] for k in target):
        raise ValueError("Supplement target no longer exactly matches observed parent")
    return parent, doc


def exact_url(value):
    """Only this article code; the new auto host is not generally enabled."""
    if not isinstance(value, str) or re.search(r"[\x00-\x20\x7f]", value):
        return None
    try:
        p = urlsplit(value)
        if (p.scheme not in {"http", "https"} or p.username is not None or p.password is not None or
                p.port not in (None, 443) or p.query or p.fragment or
                p.hostname not in (*ARTICLE_HOSTS, "auto.eastmoney.com") or
                p.path != f"/a/{TARGET_CODE}.html"):
            return None
        return "https://" + p.hostname + p.path
    except ValueError:
        return None


class ExactClient:
    def __init__(self, root, directory, *, transport=None, clock=None):
        self.directory = Path(directory)
        self.transport = transport
        self.clock = clock or now
        self.hold = Path(root) / ".private-social/ai-labor-probe/refusal_hold.json"
        self.requests = []
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        write_json(self.directory / "requests.json", self.requests)

    def get(self, url):
        if exact_url(url) != url:
            raise ValueError("Only normalized observed exact-article route is permitted")
        if self.hold.exists() or len(self.requests) >= 3:
            return None, {"status": "not_attempted_shared_refusal_hold" if self.hold.exists() else "not_attempted_budget_exhausted",
                          "attempted": False, "captured_at": None}
        rec = {"sequence": len(self.requests) + 1, "url": url, "operation": "exact_supplement_body",
               "attempted": True, "requested_at": self.clock(), "captured_at": None,
               "http_status": None, "status": "request_in_progress", "location_observed": None,
               "content_type_reported": None, "last_modified_reported": None}
        self.requests.append(rec)
        write_json(self.directory / "requests.json", self.requests)
        raw = b""
        caught = None
        try:
            if self.transport is not None:
                status, raw, headers = self.transport(url)
                if not isinstance(raw, bytes):
                    raise TypeError("Response must be bytes")
            else:
                try:
                    with self.opener.open(Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/html"}), timeout=15) as response:
                        status, raw, headers = response.status, response.read(MAX_BYTES + 1), dict(response.headers)
                except HTTPError as exc:
                    status, raw, headers = exc.code, exc.read(MAX_BYTES + 1), dict(exc.headers)
            headers = {str(k).lower(): v for k, v in headers.items()}
            rec.update(http_status=int(status), location_observed=headers.get("location"),
                       content_type_reported=headers.get("content-type"), last_modified_reported=headers.get("last-modified"))
            rec["status"] = ("response_size_exceeded" if len(raw) > MAX_BYTES else "ok" if status == 200 else
                             REFUSALS.get(status, "redirect_observed" if status in REDIRECTS else "http_error_no_retry"))
        except BaseException as exc:
            rec.update(status="transport_error_no_retry" if isinstance(exc, Exception) else "interrupted",
                       error_type=type(exc).__name__)
            if not isinstance(exc, Exception):
                caught = exc
        finally:
            rec.update(captured_at=self.clock(), response_sha256=digest(raw), bytes=len(raw),
                       response_may_be_truncated=len(raw) > MAX_BYTES,
                       private_response_file=f"raw/{rec['sequence']:03d}.raw")
            path = self.directory / rec["private_response_file"]
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as handle:
                handle.write(raw)
            if rec["http_status"] in REFUSALS:
                # Exclusive create never replaces an earlier provider-wide refusal.
                self.hold.parent.mkdir(parents=True, exist_ok=True)
                hold = {"active": True, "held_at": self.clock(), "host": urlsplit(url).hostname,
                        "status": rec["status"], "http_status": rec["http_status"], "request_url": url,
                        "reason": "Provider refusal; all fixed article/search hosts stopped, no automatic retry or rotation"}
                try:
                    with self.hold.open("xb") as handle:
                        handle.write(serialized(hold))
                except FileExistsError:
                    pass
            write_json(self.directory / "requests.json", self.requests)
        if caught:
            raise caught
        return (raw if rec["status"] == "ok" else None), rec

    def fetch(self, observed_url, provider_times):
        current = exact_url(observed_url)
        result = {"observed_source_url": observed_url, "requested_source_url": current, "final_url": None,
                  "source_listing_times": list(provider_times), "request_sequences": [], "redirect_chain": [],
                  "body_text": "", "body_hash": digest(b""), "body_chars": 0, "body_complete": False,
                  "quote_eligible": False, "available_at": None, "captured_at": None, "published_at": None,
                  "edited_at": None, "edit_time_status": "unknown_not_inferred", "body_fetch_status": "not_attempted",
                  "article_identity_review_status": "pending", "metric_eligible": False, "denominator_eligible": False}
        seen = set()
        for hop in range(3):
            if current in seen:
                result["body_fetch_status"] = "redirect_loop_preserved"
                break
            seen.add(current)
            raw, rec = self.get(current)
            result["captured_at"] = rec["captured_at"]
            if rec.get("sequence"):
                result["request_sequences"].append(rec["sequence"])
            if rec.get("http_status") in REDIRECTS:
                location = rec.get("location_observed")
                target = exact_url(urljoin(current, location)) if isinstance(location, str) and not re.search(r"[\x00-\x20\x7f]", location) else None
                result["redirect_chain"].append({"from": current, "location_observed": location,
                                                  "approved_target": target, "request_sequence": rec["sequence"],
                                                  "http_status": rec["http_status"], "observed_at": rec["captured_at"]})
                if not target:
                    result["body_fetch_status"] = "redirect_outside_exact_article_preserved"
                    break
                if hop == 2:
                    result["body_fetch_status"] = "redirect_hop_budget_exhausted"
                    break
                current = target
                continue
            if raw is None:
                result["body_fetch_status"] = rec["status"]
                break
            result.update(final_url=current, available_at=rec["captured_at"], body_raw_sha256=rec["response_sha256"],
                          source_article_code=TARGET_CODE, destination_article_code=article_code(current),
                          redirected_article_code_changed=False)
            try:
                result.update(parse_body(raw, provider_times, captured_at=rec["captured_at"]),
                              body_fetch_status="captured_text_completeness_unverified")
            except (ValueError, UnicodeDecodeError, TypeError, AttributeError) as exc:
                result.update(body_fetch_status="article_parse_failed_no_retry", body_parse_error_type=type(exc).__name__)
            break
        return result


def collect(root, *, run_id="ai-labor-supplement-20261015-01", transport=None, clock=None):
    root, clock = Path(root), clock or now
    contract = load_contract(root)
    _, original = _parent(root, contract)
    _run_id(run_id)
    directory = root / BASE / "runs" / run_id
    # A single durable target claim prevents repetition with a different run ID.
    claim = root / BASE / "claims" / (contract["source_run_id"] + "-" + TARGET_CODE + ".json")
    claim.parent.mkdir(parents=True, exist_ok=True)
    with claim.open("xb") as handle:
        handle.write(serialized({"run_id": run_id, "claimed_at": clock(), "contract_sha256": HASH}))
    directory.mkdir(parents=True, exist_ok=False)
    write_json(directory / "frozen_contract.json", contract)
    result = {"run_id": run_id, "contract_sha256": HASH, "source_run_id": contract["source_run_id"],
              "source_result_sha256": contract["source_result_sha256"], "status": "running",
              "started_at": clock(), "completed_at": None, "documents": [], "requests": [],
              "private_run_dir": str(directory), "daily_timing_eligible": False, "metric_eligible": False,
              "denominator_eligible": False, "model_calls": 0, "production_writes": 0}
    for filename in ("ai_labor_supplement.py", "ai_labor_daily.py", "news_transport_v03.py", "ai_labor_probe.py", "news.py"):
        raw = Path(__file__).with_name(filename).read_bytes()
        path = directory / "source" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        result.setdefault("capture_source_sha256", {})[filename] = digest(raw)
    client = ExactClient(root, directory, transport=transport, clock=clock)

    def persist():
        result["requests"] = client.requests
        write_json(directory / "result.json", result)
        write_json(directory / "receipt.json", {"run_id": run_id, "result_sha256": digest(serialized(result)),
                                                "contract_sha256": HASH, "saved_at": clock()})
    persist()
    try:
        doc = dict(original)
        doc.update(client.fetch(contract["target"]["observed_urls"][0], original["provider_publication_times"]))
        doc.update(supplements_parent_missing_body=True, original_body_hash=original["body_hash"],
                   original_body_fetch_status=original["body_fetch_status"], original_captured_at=original["captured_at"],
                   metric_eligible=False, denominator_eligible=False)
        result["documents"].append(doc)
        result["status"] = "completed_supplement_review_pending" if doc["body_text"] else "missing_preserved_no_retry"
    except BaseException as exc:
        result.update(status="unexpected_error_partial_preserved" if isinstance(exc, Exception) else "interrupted_partial_preserved",
                      error_type=type(exc).__name__)
        if not isinstance(exc, Exception):
            result["completed_at"] = clock()
            persist()
            raise
    result["completed_at"] = clock()
    persist()
    return read_saved(root, run_id)


def read_saved(root, run_id):
    """Verify the immutable parent, exact route chain, raw bytes and parsed text."""
    root = Path(root)
    _run_id(run_id)
    directory = root / BASE / "runs" / run_id
    raw = (directory / "result.json").read_bytes()
    receipt = json.loads((directory / "receipt.json").read_text(encoding="utf8"))
    if digest(raw) != receipt.get("result_sha256"):
        raise ValueError("Supplement result hash mismatch")
    result = json.loads(raw)
    contract = load_contract(root, directory / "frozen_contract.json")
    _, original = _parent(root, contract)
    if (result.get("run_id") != run_id or result.get("contract_sha256") != HASH or
            result.get("source_run_id") != contract["source_run_id"] or
            result.get("source_result_sha256") != contract["source_result_sha256"] or
            Path(result.get("private_run_dir", "")).resolve() != directory.resolve() or
            receipt.get("run_id") != run_id or receipt.get("contract_sha256") != HASH):
        raise ValueError("Supplement run identity mismatch")
    if json.loads((directory / "requests.json").read_text(encoding="utf8")) != result["requests"]:
        raise ValueError("Supplement request ledger mismatch")
    if len(result["requests"]) > 3:
        raise ValueError("Supplement request budget violated")
    previous_url = exact_url(original["observed_urls"][0])
    for index, rec in enumerate(result["requests"], 1):
        rel = f"raw/{index:03d}.raw"
        if (rec["sequence"] != index or rec.get("private_response_file") != rel or rec["url"] != previous_url or
                exact_url(rec["url"]) != rec["url"] or digest((directory / rel).read_bytes()) != rec["response_sha256"]):
            raise ValueError("Supplement raw or exact route mismatch")
        if index < len(result["requests"]):
            location = rec.get("location_observed")
            if rec["http_status"] not in REDIRECTS or not isinstance(location, str) or re.search(r"[\x00-\x20\x7f]", location):
                raise ValueError("Supplement unobserved redirect request")
            previous_url = exact_url(urljoin(rec["url"], location))
            if previous_url is None:
                raise ValueError("Supplement request changed article identity")
    allowed = {"ai_labor_supplement.py", "ai_labor_daily.py", "news_transport_v03.py", "ai_labor_probe.py", "news.py"}
    if set(result["capture_source_sha256"]) != allowed:
        raise ValueError("Supplement source manifest incomplete")
    for name, expected in result["capture_source_sha256"].items():
        if digest((directory / "source" / name).read_bytes()) != expected:
            raise ValueError("Supplement source hash mismatch")
    if len(result["documents"]) > 1 or (result["status"] == "completed_supplement_review_pending" and len(result["documents"]) != 1):
        raise ValueError("Supplement target cardinality mismatch")
    for doc in result["documents"]:
        if doc["id"] != TARGET_ID or digest(doc["body_text"].encode("utf8")) != doc["body_hash"]:
            raise ValueError("Supplement body identity or hash mismatch")
        for key in ("id", "title", "observed_urls", "provider_publication_times", "row_ids",
                    "first_candidate_available_at", "publisher_labels_reported"):
            if doc.get(key) != original.get(key):
                raise ValueError("Supplement observed parent metadata changed")
        if doc["body_text"]:
            rec = result["requests"][-1]
            if (rec["status"] != "ok" or doc["final_url"] != rec["url"] or
                    doc["available_at"] != rec["captured_at"] or doc["captured_at"] != rec["captured_at"] or
                    doc.get("body_raw_sha256") != rec["response_sha256"]):
                raise ValueError("Supplement successful response binding mismatch")
            parsed = parse_body((directory / rec["private_response_file"]).read_bytes(), original["provider_publication_times"], captured_at=rec["captured_at"])
            if any(doc.get(k) != v for k, v in parsed.items()):
                raise ValueError("Supplement parsed text or time differs from saved raw")
        if doc.get("edited_at") is not None or doc.get("metric_eligible") is not False or doc.get("denominator_eligible") is not False:
            raise ValueError("Supplement cannot publish historical metrics or infer edits")
    return result
