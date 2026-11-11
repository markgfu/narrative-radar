"""Manual, frozen AI-labor X prefix pilot around the existing guarded runtime.

Run only in .venv-x. The lower runtime owns credentials, its persistent stop guard,
and the already configured network route. No requests are made by plan/audit.
Bodies, full returned entry receipts and cursor values remain in private storage.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import uuid

VERSION = "ai-labor-x-prefix-executor-v0.1"
POOL = "x-neutral-prefix-probe-v01"
QUERIES = ["(AI OR 人工智能) lang:zh -is:retweet", "(就业 OR 招聘 OR 岗位) lang:zh -is:retweet"]
ROOT = Path(__file__).resolve().parents[2]
FROZEN = ROOT / "artifacts/research-20261015-ai-work-review-v01/collection_panel_v01.json"
FROZEN_CONTRACT_SHA256 = "dd3df9fb2189a45762761bee3b0ffe270e4c303e08aa21d72c1abff94253e267"
BEIJING = timezone(timedelta(hours=8))


def now():
    return datetime.now(BEIJING).isoformat()


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf8")).hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def write_jsonl(path, rows):
    Path(path).write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf8")


def plan(root=ROOT, panel_path=None):
    """Validate the exact frozen pool, without touching a session or making requests."""
    root = Path(root).resolve()
    panel_path = Path(panel_path or root / FROZEN.relative_to(ROOT)).resolve()
    raw = panel_path.read_bytes()
    panel = json.loads(raw.decode("utf-8-sig"))
    contract = {key: value for key, value in panel.items() if key != "contract_sha256_excluding_this_field"}
    if digest(contract) != panel.get("contract_sha256_excluding_this_field") or digest(contract) != FROZEN_CONTRACT_SHA256:
        raise ValueError("Frozen full collection and denominator contract hash mismatch")
    matches = [p for p in panel.get("supplementary_pools", []) if p.get("pool_id") == POOL]
    if len(matches) != 1:
        raise ValueError("Frozen X pool identity missing or ambiguous")
    frozen = matches[0]
    if (frozen.get("queries") != QUERIES or frozen.get("sort") != "Latest"
            or frozen.get("pages_per_query") != 1 or frozen.get("max_primary_records_per_query") != 10
            or frozen.get("authors") != [] or frozen.get("publication_filter") != "none in probe-v01; preserve provider UTC time and Beijing date"):
        raise ValueError("Frozen X query, pagination, author or time contract changed")
    return {
        "schema_version": VERSION, "pool_id": POOL,
        "panel_path": str(panel_path.relative_to(root)) if panel_path.is_relative_to(root) else str(panel_path),
        "panel_file_sha256": sha256(raw).hexdigest(), "frozen_pool_sha256": digest(frozen),
        "contract_sha256_excluding_this_field": digest(contract),
        "queries": list(QUERIES), "authors": [], "sort": "Latest",
        "pages_per_query": 1, "max_primary_records_per_query": 10,
        "publication_filter": None, "publication_filter_basis": "none in frozen probe-v01",
        "exact_search_variables": [
            {"rawQuery": q, "count": 10, "product": "Latest", "querySource": "typed_query"}
            for q in QUERIES
        ],
        "data_request_budget": 2, "bootstrap_request_budget": 24,
        "pagination": "one actual response per query; returned cursor never followed",
        "execution": "manual_once_no_retry_no_route_or_account_rotation",
        "source_coverage": "provider prefix only; not complete X history or investor population",
        "news_denominator_inclusion": False, "model_calls": 0, "network_requests": 0,
    }


def _pointer_part(value):
    return str(value).replace("~", "~0").replace("/", "~1")


def _instruction_lists(payload):
    """Return all response instruction arrays, with bounds and original pointers."""
    found, visited = [], 0

    def walk(value, pointer="", depth=0):
        nonlocal visited
        visited += 1
        if visited > 100000 or depth > 64:
            raise ValueError("Response tree too large")
        if isinstance(value, dict):
            for key, child in value.items():
                loc = pointer + "/" + _pointer_part(key)
                if key == "instructions" and isinstance(child, list):
                    found.append((loc, child))
                else:
                    walk(child, loc, depth + 1)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, pointer + "/" + str(index), depth + 1)

    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        walk(payload["data"], "/data")
    return found


def _entry_items(entry, pointer):
    if not isinstance(entry, dict):
        return [(entry, pointer)]
    content = entry.get("content")
    if isinstance(content, dict) and content.get("entryType") == "TimelineTimelineModule":
        items = content.get("items")
        if isinstance(items, list) and items:
            return [(item, pointer + "/content/items/" + str(i)) for i, item in enumerate(items)]
    return [(entry, pointer)]


def _tweet_from_item(row, pointer):
    """Resolve only the primary item; never descend into quoted/RT reference posts."""
    if not isinstance(row, dict):
        return None, None
    content = row.get("content", row.get("item", row))
    if not isinstance(content, dict):
        return None, None
    suffix = "/content" if "content" in row else "/item" if "item" in row else ""
    item = content.get("itemContent", content)
    if not isinstance(item, dict):
        return None, None
    if "itemContent" in content:
        suffix += "/itemContent"
    results = item.get("tweet_results")
    if not isinstance(results, dict) or not isinstance(results.get("result"), dict):
        return None, None
    tweet = results["result"]
    suffix += "/tweet_results/result"
    if tweet.get("__typename") == "TweetWithVisibilityResults" and isinstance(tweet.get("tweet"), dict):
        tweet = tweet["tweet"]
        suffix += "/tweet"
    return tweet, pointer + suffix


def _raw_provider_fields(tweet, captured_at):
    """Keep identity, text and time even when the legacy normalizer rejects a body."""
    legacy = tweet.get("legacy") if isinstance(tweet.get("legacy"), dict) else {}
    pid = tweet.get("rest_id") or legacy.get("id_str")
    pid = pid if isinstance(pid, str) and re.fullmatch(r"[1-9]\d{0,19}", pid) else None
    note = tweet.get("note_tweet")
    note = note.get("note_tweet_results") if isinstance(note, dict) else None
    note = note.get("result") if isinstance(note, dict) else None
    note_body = note.get("text") if isinstance(note, dict) else None
    body = note_body if isinstance(note_body, str) else legacy.get("full_text")
    body = body if isinstance(body, str) else None
    rawdate = legacy.get("created_at")
    published, utc, local_date = None, None, None
    try:
        dt = parsedate_to_datetime(rawdate)
        if dt.tzinfo and dt <= datetime.fromisoformat(captured_at):
            published = dt.isoformat()
            utc, local_date = dt.astimezone(timezone.utc).isoformat(), dt.astimezone(BEIJING).date().isoformat()
    except (TypeError, ValueError, OverflowError):
        pass
    return {"doc_id": "x:" + pid if pid else None, "post_id": pid,
        "body": body, "body_hash": sha256(body.encode("utf8")).hexdigest() if body is not None else None,
        "text_field_selected": "note_tweet.note_tweet_results.result.text" if isinstance(note_body, str) else "legacy.full_text",
        "publication_raw": rawdate, "published_at": published, "provider_created_at_utc": utc,
        "publication_beijing_date": local_date,
        "publication_basis": "provider_current_post_created_at_not_original_edit_history_date"}


def parse_response(payload, receipt, query_index):
    """Offline, loss-aware ledger for every returned timeline entry and primary row.

    The HTTP raw response remains the authoritative receipt. Missing/tombstoned
    primary rows are retained, and oversized responses invalidate this prefix.
    """
    if query_index not in (0, 1):
        raise ValueError("Unknown frozen query index")
    from backend.adapters.x_twscrape import normalize
    instructions = _instruction_lists(payload)
    rows, entries, cursors, errors = [], [], [], []
    if not instructions:
        errors.append("missing_timeline_instructions")
    for list_pointer, items in instructions:
        for ii, instruction in enumerate(items):
            ip = list_pointer + "/" + str(ii)
            if not isinstance(instruction, dict):
                errors.append("malformed_instruction")
                continue
            source_entries = instruction.get("entries")
            pointer = ip + "/entries"
            if source_entries is None and "entry" in instruction:
                source_entries, pointer = [instruction["entry"]], ip + "/entry"
            if source_entries is None:
                # TimelineTerminateTimeline is a legitimate instruction, not a post.
                entries.append({"instruction_pointer": ip, "instruction_type": instruction.get("type"), "entry_count": 0})
                if instruction.get("type") not in {"TimelineTerminateTimeline", "TimelineClearCache", "TimelineShowAlert"}:
                    errors.append("unrecognized_nonentry_instruction")
                continue
            if not isinstance(source_entries, list):
                errors.append("malformed_entries_array")
                continue
            for ei, entry in enumerate(source_entries):
                ep = pointer + ("/" + str(ei) if pointer.endswith("/entries") else "")
                entry_receipt = {"raw_json_pointer": ep, "instruction_type": instruction.get("type"),
                    "entry_id": entry.get("entryId") if isinstance(entry, dict) else None,
                    "sort_index": entry.get("sortIndex") if isinstance(entry, dict) else None,
                    "raw_entry_sha256": digest(entry), "query_index": query_index}
                entries.append(entry_receipt)
                content = entry.get("content") if isinstance(entry, dict) else None
                if isinstance(content, dict) and content.get("entryType") == "TimelineTimelineCursor":
                    cursors.append({**entry_receipt, "cursor_type": content.get("cursorType"), "cursor_value": content.get("value"), "followed": False})
                    continue
                for item, item_pointer in _entry_items(entry, ep):
                    rank = len(rows) + 1
                    tweet, tweet_pointer = _tweet_from_item(item, item_pointer)
                    row = {
                        "candidate_id": f"x-query-{query_index}-row-{rank}",
                        "query_index": query_index, "query": QUERIES[query_index],
                        "page": 1, "sort": "Latest", "returned_rank": rank,
                        "entry_id": entry_receipt["entry_id"], "sort_index": entry_receipt["sort_index"],
                        "raw_entry_pointer": item_pointer, "raw_tweet_pointer": tweet_pointer,
                        "raw_entry_sha256": digest(item),
                        "response_sha256": receipt.get("response_sha256"),
                        "private_response_file": receipt.get("private_response_file"),
                        "requested_at": receipt.get("requested_at"), "captured_at": receipt.get("captured_at"),
                        "project_available_at": receipt.get("captured_at"), "body": None,
                        "body_hash": None, "published_at": None, "provider_created_at_utc": None,
                        "publication_beijing_date": None, "edited_at": None,
                        "body_complete": False, "primary_operation_sample": True,
                        "embedded_quoted_posts_are_context_only": True,
                        "domain_status": "unreviewed", "target_membership": "unreviewed",
                        "author_stance": "unreviewed", "conditions": None, "horizon": None,
                        "quote_eligible": False, "metric_eligible": False,
                        "denominator_eligibility": "unknown_pending_body_time_domain_target_review",
                    }
                    ic = item.get("content", item.get("item", item)) if isinstance(item, dict) else {}
                    ic = ic.get("itemContent", ic) if isinstance(ic, dict) else {}
                    promoted = bool(isinstance(ic, dict) and ic.get("promotedMetadata"))
                    row["provider_promoted"] = promoted
                    if promoted:
                        row["denominator_eligibility"] = "excluded_provider_promoted_metadata"
                    if isinstance(tweet, dict):
                        legacy = tweet.get("legacy") if isinstance(tweet.get("legacy"), dict) else {}
                        row.update(_raw_provider_fields(tweet, receipt["captured_at"]))
                        row.update(provider_typename=tweet.get("__typename"),
                            primary_payload_status="provider_tweet" if tweet.get("__typename") == "Tweet" else "provider_unavailable_or_other_type",
                            provider_retweet_present=bool(legacy.get("retweeted_status_result") or tweet.get("retweeted_status_result") or legacy.get("retweeted_status_id_str")),
                            provider_quoted_reference_present=bool(tweet.get("quoted_status_result") or legacy.get("quoted_status_id_str")),
                            provider_longnote_present=isinstance(tweet.get("note_tweet"), dict),
                            provider_entities=legacy.get("entities"),
                            provider_extended_entities=legacy.get("extended_entities"),
                            provider_truncated=legacy.get("truncated") if type(legacy.get("truncated")) is bool else None,
                            provider_display_text_range=legacy.get("display_text_range"))
                        try:
                            normalized = normalize(tweet, receipt["captured_at"], tweet_pointer, False)
                            row.update(normalized)
                            row["primary_operation_sample"] = True
                            row["body_status"] = "provider_text_field_saved_source_scope_pending_review"
                            if row["published_at"]:
                                dt = datetime.fromisoformat(row["published_at"])
                                row["provider_created_at_utc"] = dt.astimezone(timezone.utc).isoformat()
                                row["publication_beijing_date"] = dt.astimezone(BEIJING).date().isoformat()
                            row["time_status"] = "known_provider_current_post_time" if row["published_at"] else "unknown_or_invalid_provider_time"
                        except (TypeError, ValueError, AttributeError, KeyError) as exc:
                            row["body_status"] = "unavailable_or_invalid_provider_text_retained"
                            row["normalization_error_type"] = type(exc).__name__
                            row["time_status"] = "known_provider_current_post_time" if row["published_at"] else "unknown"
                    else:
                        row.update(body_status="missing_primary_tweet_payload_retained", time_status="unknown",
                            primary_payload_status="missing_or_non_tweet_primary_item",
                            provider_item_type=ic.get("itemType") if isinstance(ic, dict) else None)
                    if row.get("provider_retweet_present"):
                        row["denominator_eligibility"] = "unknown_query_retweet_filter_mismatch_requires_review"
                    rows.append(row)
    if len(rows) > 10:
        errors.append("oversized_primary_response_not_truncated")
    if isinstance(payload, dict) and payload.get("errors"):
        errors.append("provider_errors_present")
    return {
        "query_index": query_index, "query": QUERIES[query_index], "sort": "Latest", "page": 1,
        "all_primary_rows": rows, "all_timeline_entries": entries, "cursors": cursors,
        "schema_errors": sorted(set(errors)), "primary_rows_returned": len(rows),
        "structurally_verified_empty": bool(instructions) and not rows and not errors,
        "prefix_schema_verified": bool(instructions) and not errors,
        "complete_history": False, "embedded_reference_primary_votes": 0,
    }


def _public_row(row):
    # Exact bodies, provider account identifiers, raw cursor values stay private.
    omit = {"body", "author_id", "author_handle", "provider_display_text_range", "provider_entities", "provider_extended_entities"}
    return {key: value for key, value in row.items() if key not in omit}


def audit_runtime(root, runtime_manifest, frozen_plan):
    """Read immutable runtime receipts. Never request a missing page/body again."""
    root = Path(root).resolve()
    rid = runtime_manifest.get("run_id", "")
    if not re.fullmatch(r"x-twscrape-[0-9a-f]{12}", rid):
        raise ValueError("Invalid guarded runtime receipt identity")
    private = root / ".private-social" / rid
    queries, candidates, failures = [], [], []
    requests = runtime_manifest.get("requests", [])
    if runtime_manifest.get("data_requests", 0) > 2 or runtime_manifest.get("bootstrap_requests", 0) > 24:
        raise ValueError("Runtime request budget exceeded")
    for qi, query in enumerate(QUERIES):
        op = "search_" + str(qi)
        receipts = [row for row in requests if row.get("kind") == "data" and row.get("operation") == op]
        summary = {"query_index": qi, "query": query, "exact_variables": frozen_plan["exact_search_variables"][qi],
            "requests": receipts, "requested_cursor": None, "pagination_followed": False,
            "primary_rows_returned": None, "prefix_transport_complete": False, "prefix_schema_verified": False}
        if len(receipts) != 1:
            summary["status"] = "missing_query_response" if not receipts else "multiple_query_responses_contract_invalid"
            failures.append({"query_index": qi, "status": summary["status"], "runtime_stop": runtime_manifest.get("status")})
        else:
            receipt = receipts[0]
            name = receipt.get("private_response_file")
            raw_path = private / "responses" / name if isinstance(name, str) and re.fullmatch(r"\d{3}\.raw", name) else None
            if raw_path is None or not raw_path.is_file():
                summary["status"] = "missing_raw_response_receipt"
                failures.append({"query_index": qi, "status": summary["status"], "http_status": receipt.get("http_status")})
            else:
                raw = raw_path.read_bytes()
                if sha256(raw).hexdigest() != receipt.get("response_sha256"):
                    raise ValueError("Runtime raw response hash mismatch")
                try:
                    payload = json.loads(raw)
                    parsed = parse_response(payload, receipt, qi)
                    candidates.extend(parsed["all_primary_rows"])
                    summary.update(parsed)
                    # A rejected response may contain rows but is never valid coverage.
                    complete = receipt.get("http_status") == 200 and not parsed["schema_errors"] and runtime_manifest.get("status") == "bounded_probe_completed"
                    summary.update(prefix_transport_complete=receipt.get("http_status") == 200,
                        status="captured_prefix_pending_content_review" if complete else "partial_or_refused_response",
                        source_scope_coverage_complete=complete)
                    if not complete:
                        failures.append({"query_index": qi, "status": summary["status"],
                            "http_status": receipt.get("http_status"), "schema_errors": parsed["schema_errors"], "runtime_stop": runtime_manifest.get("status")})
                except (ValueError, TypeError, KeyError) as exc:
                    summary["status"] = "response_parse_failure_no_retry"
                    failures.append({"query_index": qi, "status": summary["status"], "error_type": type(exc).__name__})
        queries.append(summary)
    identities = {row["doc_id"] for row in candidates if row.get("doc_id")}
    for row in candidates:
        row["canonical_identity"] = row.get("doc_id")
        row["identity_status"] = "provider_stable_post_id" if row.get("doc_id") else "unknown_no_title_identity_inference"
        row["cross_query_receipts_retained"] = True
    return {"queries": queries, "candidate_receipts": candidates, "failures": failures,
        "candidate_receipt_count": len(candidates), "known_unique_post_identities": len(identities),
        "unknown_identity_candidates": sum(not bool(row.get("doc_id")) for row in candidates),
        "body_missing_candidates": sum(not bool(row.get("body")) for row in candidates),
        "time_unknown_candidates": sum(not bool(row.get("published_at")) for row in candidates),
        "source_scope_complete": all(q.get("source_scope_coverage_complete", False) for q in queries),
        "eligible_domain_denominator": None, "target_numerator": None, "A_x_probe_snapshot": None,
        "B_x_probe_clear_stance": None, "coverage_gate": "closed_pending_independent_content_review",
        "news_denominator_inclusion": False, "metric_eligible": False}


async def execute(root=ROOT, panel_path=None, linked_run_id=None, config=None):
    """One bounded live attempt. Caller must use a dedicated .venv-x process."""
    root = Path(root).resolve()
    frozen = plan(root, panel_path)
    if linked_run_id is not None and (not isinstance(linked_run_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", linked_run_id)):
        raise ValueError("Invalid linked manual-run identity")
    rid = "ai-labor-x-" + uuid.uuid4().hex[:12]
    private = root / ".private-social" / rid
    public = root / "data/acquisition" / rid
    private.mkdir(parents=True, exist_ok=False)
    public.mkdir(parents=True, exist_ok=False)
    started = now()
    write_json(public / "plan.json", frozen)
    runtime_result, audit, safe_error = None, None, None
    try:
        from backend.adapters import x_twscrape_runtime as runtime
        original_settings = runtime.settings

        def bounded_settings(path):
            settings = original_settings(path)
            settings.update(budget=2, limit=10, queries=list(QUERIES), authors=[])
            return settings

        # This module must run in an isolated process: no concurrent probe can use
        # the temporary in-memory override. The session file itself is unchanged.
        runtime.settings = bounded_settings
        try:
            runtime_result = await runtime.probe(config or root / "config/x.session.local.json", root,
                {"queries": list(QUERIES), "authors": []})
        finally:
            runtime.settings = original_settings
        audit = audit_runtime(root, runtime_result, frozen)
        write_json(private / "query_receipts.json", audit["queries"])
        write_jsonl(private / "all_candidate_receipts.jsonl", audit["candidate_receipts"])
        write_json(public / "failures.json", audit["failures"])
        write_jsonl(public / "candidate_metadata.jsonl", [_public_row(row) for row in audit["candidate_receipts"]])
    except Exception as exc:
        safe_error = {"status": "local_configuration_or_audit_error", "error_type": type(exc).__name__, "values_withheld": True}
        write_json(public / "failures.json", [safe_error])
        write_jsonl(private / "all_candidate_receipts.jsonl", [])
        write_jsonl(public / "candidate_metadata.jsonl", [])
    summary = {key: value for key, value in (audit or {}).items() if key not in {"queries", "candidate_receipts", "failures"}}
    manifest = {
        "run_id": rid, "linked_manual_run_id": linked_run_id, "adapter_version": VERSION,
        "pool_id": POOL, "panel_file_sha256": frozen["panel_file_sha256"],
        "contract_sha256_excluding_this_field": frozen["contract_sha256_excluding_this_field"],
        "frozen_pool_sha256": frozen["frozen_pool_sha256"], "started_at": started, "completed_at": now(),
        "status": safe_error["status"] if safe_error else runtime_result["status"],
        "runtime_run_id": runtime_result.get("run_id") if runtime_result else None,
        "data_requests": runtime_result.get("data_requests", 0) if runtime_result else 0,
        "bootstrap_requests": runtime_result.get("bootstrap_requests", 0) if runtime_result else 0,
        "data_request_budget": 2, "bootstrap_request_budget": 24,
        "runtime_requests": runtime_result.get("requests", []) if runtime_result else [],
        "persistent_refusal_guard_enforced": True, "session_file_modified": False,
        "route_policy": "existing_configuration_only_no_auto_switch", "credentials_exported": False,
        "private_candidate_ledger": str((private / "all_candidate_receipts.jsonl").relative_to(root)),
        "public_metadata": str((public / "candidate_metadata.jsonl").relative_to(root)),
        "private_query_receipts": str((private / "query_receipts.json").relative_to(root)) if audit else None,
        "model_calls": 0, "official_paid_API_calls": 0, "production_database_writes": 0,
        "old_panel_or_corpus_advanced": False, "new_schedule_created": False,
        **summary,
    }
    manifest["query_statuses"] = [{key: value for key, value in q.items() if key not in {"all_primary_rows", "all_timeline_entries", "cursors"}} for q in audit["queries"]] if audit else []
    manifest["private_candidate_ledger_sha256"] = sha256((private / "all_candidate_receipts.jsonl").read_bytes()).hexdigest()
    manifest["public_metadata_sha256"] = sha256((public / "candidate_metadata.jsonl").read_bytes()).hexdigest()
    write_json(public / "manifest.json", manifest)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "execute", "preview", "run"])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--panel", type=Path)
    parser.add_argument("--linked-run-id", "--parent-run-id", dest="linked_run_id")
    args = parser.parse_args()
    try:
        if args.command in {"plan", "preview"}:
            result = plan(args.root, args.panel)
        else:
            result = asyncio.run(execute(args.root, args.panel, args.linked_run_id))
            result = {key: result.get(key) for key in ("run_id", "status", "runtime_run_id", "data_requests", "bootstrap_requests",
                "candidate_receipt_count", "known_unique_post_identities", "source_scope_complete", "coverage_gate",
                "private_candidate_ledger", "public_metadata", "private_candidate_ledger_sha256")}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        print(json.dumps({"status": "local_configuration_or_contract_error", "error_type": type(exc).__name__, "values_withheld": True}, ensure_ascii=False))


if __name__ == "__main__":
    main()
