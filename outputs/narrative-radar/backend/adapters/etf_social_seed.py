"""Bounded, private ETF discovery samples; engagement is observed, never a narrative score.

Synchronous collect_social is intended for the existing isolated data / X workers.
No model, catalogue admission, account rotation, paginator, or scheduler is used.
"""
import asyncio
from datetime import timedelta, timezone
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import re

from backend.adapters.xueqiu_source import XueqiuClient, load_settings, normalize_post
from backend.domain.schemas import parse_aware
from backend.collection.sources import prior_stop, save_stop
from backend.collection.store import now

VERSION = "etf-social-seed-v0.1"
PLATFORMS = {"xueqiu", "x", "weibo", "xiaohongshu"}
LIMITATIONS = {
    "sample_scope": "one_bounded_search_response_per_query_not_platform_hot_list",
    "engagement_scope": "current_capture_counts_not_historical_counts_or_expressed_affect",
    "comparison_policy": "no_cross_platform_sum_or_composite_heat_score",
    "relevance_status": "pending_review_not_verified_ETF_exposure",
    "metric_eligible": False, "narrative_accepted": False, "model_calls": 0,
}


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")


def validate_spec(spec):
    if not isinstance(spec, dict) or set(spec) - {"symbol", "industry_keywords", "max_per_query", "lookback_days", "history_days", "publication_window_start", "publication_window_end", "collection_mode", "query_languages"}:
        raise ValueError("Bounded ETF and literal industry keywords required")
    symbol = spec.get("symbol")
    if not isinstance(symbol, str) or not re.fullmatch(r"\d{6}\.(SZ|SH)", symbol):
        raise ValueError("Exchange-qualified ETF required; admission validated by caller")
    keywords = spec.get("industry_keywords", [])
    if not isinstance(keywords, list) or len(keywords) > 2 or not all(
        isinstance(q, str) and 1 <= len(q.strip()) <= 60 and
        not any(ord(c) < 32 for c in q) and not re.search(r"[:/\\\"'<>]", q)
        for q in keywords
    ):
        raise ValueError("At most two literal industry keywords required")
    cap = spec.get("max_per_query", 10)
    days = spec.get("lookback_days", spec.get("history_days", 30))
    if type(cap) is not int or not 1 <= cap <= 10 or type(days) is not int or not 1 <= days <= 90:
        raise ValueError("Per-query cap 1..10 and lookback 1..90 days required")
    result = {"symbol": symbol, "industry_keywords": list(dict.fromkeys(q.strip() for q in keywords)),
              "max_per_query": cap, "lookback_days": days}
    mode = spec.get("collection_mode", "etf")
    if mode not in {"etf", "topic"}:
        raise ValueError("Known ETF or topic acquisition mode required")
    if mode == "topic":
        if not result["industry_keywords"]:
            raise ValueError("Topic acquisition requires explicit queries")
        languages = spec.get("query_languages", ["zh"] * len(result["industry_keywords"]))
        if not isinstance(languages, list) or len(languages) != len(result["industry_keywords"]) or any(x not in {"zh", "en"} for x in languages):
            raise ValueError("One explicit zh/en language per topic query required")
        result.update(collection_mode=mode, query_languages=languages)
    elif "query_languages" in spec:
        raise ValueError("Language override only applies to explicit topic acquisition")
    if ("publication_window_start" in spec) != ("publication_window_end" in spec):
        raise ValueError("Both aware window bounds required")
    if "publication_window_start" in spec:
        start, end = parse_aware(spec["publication_window_start"]), parse_aware(spec["publication_window_end"])
        if not timedelta(0) < end - start <= timedelta(days=90) or end > parse_aware(now()):
            raise ValueError("Positive nonfuture window up to 90 days required")
        result.update(publication_window_start=start.isoformat(), publication_window_end=end.isoformat())
    return result


def _count(value, string_digits=False):
    if type(value) is int and value >= 0:
        return value
    if string_digits and isinstance(value, str) and re.fullmatch(r"\d{1,20}", value):
        return int(value)
    return None


def engagement(record, views=None):
    return {"likes": _count(record.get("likes")), "comments": _count(record.get("replies")),
            "reposts": _count(record.get("reposts")), "views": _count(views, True)}


def rank_within_sample(records):
    """Lexicographic available reply / like / repost counts. Missing is never zero.

    This ordering is a reversible discovery aid, not a literature-defined variable.
    """
    def key(r):
        e = r["engagement"]
        return tuple((e[k] is not None, e[k] if e[k] is not None else -1)
                     for k in ("comments", "likes", "reposts"))
    ordered = sorted(records, key=key, reverse=True)
    for i, record in enumerate(ordered, 1):
        record["sample_engagement_rank"] = i if any(record["engagement"][k] is not None for k in ("comments", "likes", "reposts")) else None
        record["selection_basis"] = {
            "candidate_selection": "provider_first_response_prefix_max10",
            "display_order": "sample_only_lexicographic_comments_then_likes_then_reposts_available_counts",
            "missing_values": "null_not_zero", "platform_hot_list_verified": False,
            "cross_platform_comparable": False, "narrative_status": "unreviewed_text_candidate",
        }
    return ordered


def _decorate(record, query, rank, request, window, views=None):
    record = dict(record)
    record.update(source_identity=record["post_id"], query=query, provider_returned_rank=rank,
                  response_sha256=request.get("sha256") or request.get("response_sha256"),
                  raw_sha256=request.get("sha256") or request.get("response_sha256"),
                  raw_response_file=request.get("private_snapshot") or request.get("private_response_file"),
                  engagement=engagement(record, views), heat_observed_at=record["captured_at"],
                  record_kind="topic_social_text_candidate" if window.get("collection_mode") == "topic" else "etf_seed_social_text_candidate", etf_query_association=None if window.get("collection_mode") == "topic" else window["symbol"],
                  ETF_exposure_verified=False, metric_eligible=False, narrative_accepted=False,
                  media_processing_status="excluded_by_user_request", model_calls=0)
    published = record.get("published_at")
    record["in_requested_lookback"] = (
        parse_aware(window["start"]) <= parse_aware(published) <= parse_aware(window["end"])
        if published else None)
    return record


def _source(query, status, records=None, requests=None, sort_requested=None, **extra):
    records = records or []
    verified = status in {"ok", "verified_empty", "partial_parse_failure", "partial_detail_failure"}
    return {"query": query, "status": status, "records": rank_within_sample(records),
            "returned_records": len(records) if verified or records else None,
            "requests": requests or [], "sort_requested": sort_requested,
            "provider_sort_verified": False, "provider_sort_verification_basis": "response_has_no_verified_sort_echo",
            "window_coverage": "bounded_sample_not_complete_daily_source_panel",
            "metric_eligible": False, **extra}


def _queries(spec):
    if spec.get("collection_mode") == "topic":
        return [(q, "topic") for q in spec["industry_keywords"]]
    return [(spec["symbol"].split(".")[0], "ETF")] + [(q, "industry") for q in spec["industry_keywords"]]


def _window(spec, stamp):
    return {"symbol": spec["symbol"], "start": spec.get("publication_window_start", (parse_aware(stamp) - timedelta(days=spec["lookback_days"])).isoformat()),
            "end": spec.get("publication_window_end", stamp), "lookback_days": spec["lookback_days"],
            "coverage": "search_envelope_not_exhaustive_history", "collection_mode": spec.get("collection_mode", "etf")}


def _unwrap_snow(payload):
    if isinstance(payload, dict):
        for container in (payload, payload.get("data")):
            if isinstance(container, dict) and isinstance(container.get("list"), list):
                return container["list"]
    raise ValueError("Unrecognized post-list schema; not verified empty")


def _collect_snow(root, spec, private, window):
    cookie, _ = load_settings(root / "config/social.local.json")
    fp = sha256(cookie.encode()).hexdigest()
    state_path = root / ".private-social/etf-onboarding-social-v14/source-stops.json"
    old_state = root / ".private-social/daily-collection/source-stops.json"
    queries = _queries(spec)
    blocked = prior_stop(state_path, "xueqiu", fp) or prior_stop(old_state, "xueqiu", fp)
    if not cookie or blocked:
        status = "missing_login_config" if not cookie else "blocked_previous_refusal"
        return [_source(q, status, sort_requested="reply") for q, _ in queries]
    client = XueqiuClient(cookie, private / "responses", max_requests=len(queries) + 8,
                           interval=.3, timeout=12, referer="https://xueqiu.com/S/" + spec["symbol"][-2:] + spec["symbol"][:6])
    sources = []
    stopped = None
    detail_count = 0
    symbol = spec["symbol"][-2:] + spec["symbol"][:6]
    for query, scope in queries:
        if stopped:
            sources.append(_source(query, "skipped_after_same_platform_failure", sort_requested="reply", stopped_because=stopped))
            continue
        before = len(client.requests)
        params = {"symbol": symbol if scope == "ETF" else "", "sort": "reply", "page": 1,
                  "count": spec["max_per_query"], "source": "all", "q": "" if scope == "ETF" else query,
                  "type": 11, "comment": 0, "hl": 0}
        endpoint = "https://api.xueqiu.com/query/v1/symbol/search/status.json" if scope == "ETF" else "https://xueqiu.com/statuses/search.json"
        payload, request = client.fetch(endpoint, params)
        if request.get("provider_error_code") == "22612":
            request["status"] = "rate_limited"
        records = []
        status = request["status"]
        rejected = 0
        if payload is None:
            stopped = status
            save_stop(state_path, "xueqiu", fp, status)
        else:
            try:
                rows = _unwrap_snow(payload)[:spec["max_per_query"]]
                status = "ok" if rows else "verified_empty"
            except ValueError:
                rows = []
                status = stopped = "invalid_page_schema"
            for rank, post in enumerate(rows, 1):
                try:
                    row = normalize_post(post, request["captured_at"], request["url"], request["request_id"], "etf_seed_search_page")
                    row["raw_json_pointer"] = ("/data/list/" if isinstance(payload.get("data"), dict) and isinstance(payload["data"].get("list"), list) else "/list/") + str(rank - 1)
                    body_request = request
                    if (not row["body_complete"] or row.get("title")) and detail_count < 8 and not stopped:
                        detail_count += 1
                        obj, detail = client.detail(row["post_id"])
                        if obj is None:
                            row["detail_status"] = detail["status"]
                            status = "partial_detail_failure"
                            stopped = detail["status"]
                            save_stop(state_path, "xueqiu", fp, stopped)
                        else:
                            pointer = "/data" if isinstance(obj, dict) and isinstance(obj.get("data"), dict) else ""
                            obj = obj.get("data", obj) if isinstance(obj, dict) else obj
                            fuller = normalize_post(obj, detail["captured_at"], detail["url"], detail["request_id"], "post_detail", row["post_id"])
                            fuller["raw_json_pointer"] = pointer
                            # Keep the full prior list observation; no text-version replacement is hidden.
                            fuller["prior_list_observation"] = _decorate(row, query, rank, request, window)
                            row, body_request = fuller, detail
                    records.append(_decorate(row, query, rank, body_request, window))
                except (ValueError, TypeError, AttributeError):
                    rejected += 1
            if rejected and status == "ok":
                status = "partial_parse_failure"
        counts = [r["engagement"]["comments"] for r in sorted(records, key=lambda r: r["provider_returned_rank"])]
        returned_order = all(a >= b for a, b in zip(counts, counts[1:])) if counts and all(v is not None for v in counts) else None
        sources.append(_source(query, status, records, client.requests[before:], "reply", query_scope=scope,
                               returned_comment_count_nonincreasing=returned_order,
                               provider_reply_sort_semantics="third_party_source_reference_not_provider_guarantee",
                               details_attempted_total=detail_count, rejected_records=rejected))
    return sources


async def _collect_x(root, spec, private, window):
    from backend.adapters.x_twscrape import settings, extract, objects
    from backend.adapters.x_twscrape_runtime import Guard, StopAcquisition, one_timeline_response, empty_timeline_payload
    queries = _queries(spec)
    try:
        s = settings(root / "config/x.session.local.json")
    except ValueError:
        return [_source(q, "invalid_local_configuration", sort_requested="Top") for q, _ in queries]
    state = root / ".private-social/twscrape-session/last_stop.json"
    previous = json.loads(state.read_text(encoding="utf8")) if state.exists() else {}
    fp = sha256(json.dumps(s["cookies"], sort_keys=True).encode()).hexdigest()
    preflight = None
    if set(s["cookies"]) != {"auth_token", "ct0"}:
        preflight = "missing_login_config"
    elif previous.get("session_fingerprint") == fp and previous.get("requires_refresh"):
        preflight = "same_session_previous_stop_requires_browser_refresh"
    elif s["local_http_proxy"] != "http://127.0.0.1:7890":
        preflight = "approved_existing_proxy_not_configured"
    elif version("twscrape") != "0.20.1":
        preflight = "SDK_version_mismatch"
    elif os.environ.get("TWS_PROXY"):
        preflight = "implicit_proxy_disabled"
    if preflight:
        return [_source(q, preflight, sort_requested="Top") for q, _ in queries]
    import twscrape.account as account
    import twscrape.xclid as xclid
    import twscrape.queue_client as queue
    from twscrape import API
    from twscrape.logger import logger
    logger.remove()
    guard = Guard(private / "responses", len(queries), s["local_http_proxy"])
    originals = account._make_http_client, xclid._make_http_client, queue.XClIdGenStore.get
    async def safe_signer(*args, **kwargs):
        try:
            return await originals[2](*args, **kwargs)
        except Exception:
            guard.stop("web_bootstrap_parse_or_session_failure_no_retry")
    account._make_http_client = xclid._make_http_client = guard.factory
    queue.XClIdGenStore.get = safe_signer
    queue.XClIdGenStore.items.clear()
    sources = []
    api = API(str(private / "single_account.sqlite"), raise_when_no_account=True, wait_timeout=0)
    async def work():
        await api.pool.add_account_cookies("owner", "; ".join(k + "=" + v for k, v in s["cookies"].items()))
        start_day = parse_aware(window["start"]).astimezone(timezone.utc).date().isoformat()
        end_day = (parse_aware(window["end"]).astimezone(timezone.utc).date() + timedelta(days=1)).isoformat()
        for index, (query, scope) in enumerate(queries):
            before = len(guard.requests)
            guard.operation = "etf_seed_search_" + str(index)
            language = spec["query_languages"][index] if spec.get("collection_mode") == "topic" else "zh"
            # Topic terms use a token conjunction, not an exact long phrase.
            search = query if spec.get("collection_mode") == "topic" else '"' + query + '"'
            raw_query = search + " lang:" + language + " -is:retweet since:" + start_day + " until:" + end_day
            response = await one_timeline_response(api, "SearchTimeline", {
                "rawQuery": raw_query, "count": spec["max_per_query"], "product": "Top", "querySource": "typed_query"})
            if response is None:
                guard.stop("SDK_no_response_no_retry")
            request_rows = guard.requests[before:]
            matches = [(r, p) for r, p in guard.payloads if r["operation"] == guard.operation]
            if len(matches) != 1:
                guard.stop("one_response_invariant_failed")
            request, payload = matches[0]
            extracted, rejected = extract(payload, request["captured_at"])
            records = []
            views = {str(t.get("rest_id")): (t.get("views") or {}).get("count") for t, _, embedded in objects(payload, "Tweet") if not embedded}
            seen = set()
            for row in extracted:
                if row["embedded_reference"] or row["post_id"] in seen:
                    continue
                if len(records) >= spec["max_per_query"]:
                    break
                seen.add(row["post_id"])
                records.append(_decorate(row, query, len(records) + 1, request, window, views.get(row["post_id"])))
            status = "ok" if records else "verified_empty" if empty_timeline_payload(payload) else "no_primary_text_verified"
            sources.append(_source(query, status, records, request_rows, "Top", query_scope=scope,
                                   provider_query=raw_query, rejected_records=rejected,
                                   provider_sort_semantics="requested_Top_not_response_echo_or_global_hot_list"))
    failure = None
    try:
        await asyncio.wait_for(work(), timeout=100)
    except StopAcquisition as exc:
        failure = exc.reason
    except asyncio.TimeoutError:
        failure = "whole_probe_timeout_no_retry"
    except Exception as exc:
        failure = "SDK_error_no_retry"
    finally:
        account._make_http_client, xclid._make_http_client = originals[:2]
        queue.XClIdGenStore.get = originals[2]
        queue.XClIdGenStore.items.clear()
        await asyncio.gather(*(c.aclose() for c in guard.clients), return_exceptions=True)
    if failure:
        state.parent.mkdir(parents=True, exist_ok=True)
        write_json(state, {"session_fingerprint": fp, "stop": failure, "network_route": s["local_http_proxy"],
                           "requires_refresh": True, "recorded_at": now()})
        first_missing = len(sources)
        for index in range(first_missing, len(queries)):
            query, scope = queries[index]
            status = failure if index == first_missing else "skipped_after_same_platform_failure"
            sources.append(_source(query, status, requests=[r for r in guard.requests if r["operation"] == "etf_seed_search_" + str(index)],
                                   sort_requested="Top", query_scope=scope, stopped_because=failure))
    return sources


def collect_social(root, platform, spec, private_dir):
    """Sync worker contract. X uses asyncio.run here, never the web-server thread."""
    root, private = Path(root).resolve(), Path(private_dir).resolve()
    spec = validate_spec(spec)
    if platform not in PLATFORMS or not private.is_relative_to(root / ".private-social"):
        raise ValueError("Supported platform and private snapshot directory required")
    private.mkdir(parents=True, exist_ok=True)
    started = now()
    window = _window(spec, started)
    if platform in {"weibo", "xiaohongshu"}:
        sources = [_source(q, "needs_browser_or_date_verification", query_scope=scope)
                   for q, scope in _queries(spec)]
    elif platform == "xueqiu":
        sources = _collect_snow(root, spec, private, window)
    else:
        sources = asyncio.run(_collect_x(root, spec, private, window))
    for index, source in enumerate(sources):
        source["source_id"] = platform + (".topic.query_" if spec.get("collection_mode") == "topic" else ".etf_seed.query_") + str(index)
        source["source_type"] = "public_topic_discussion_not_verified_investor_panel" if spec.get("collection_mode") == "topic" else "investor_discussion_unverified_identity"
        for record in source["records"]:
            record["source_id"] = source["source_id"]
    records = [r for source in sources for r in source["records"]]
    return {"schema_version": VERSION, "platform": platform, "spec": spec,
            "started_at": started, "finished_at": now(), "requested_window": window,
            "sources": sources, "returned_text_observations": len(records),
            "unique_text_versions": len({(r["doc_id"], r["body_hash"]) for r in records}),
            "known_publication_observations": sum(bool(r.get("published_at")) for r in records),
            "body_complete_observations": sum(r.get("body_complete") is True for r in records),
            "engagement_observations": sum(any(v is not None for v in r["engagement"].values()) for r in records),
            "raw_storage": "private_decoded_response_entity_not_request_headers", **LIMITATIONS}


def main():
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--platform", required=True, choices=sorted(PLATFORMS))
    p.add_argument("--spec", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    root = Path(__file__).resolve().parents[2]
    output = a.output.resolve()
    if not output.is_relative_to(root / ".private-social") or output.exists():
        raise ValueError("New private output path required")
    result = collect_social(root, a.platform, json.loads(a.spec.read_text(encoding="utf-8-sig")), output.parent / (a.platform + "-raw"))
    write_json(output, result)
    print(json.dumps({"platform": result["platform"], "status": [s["status"] for s in result["sources"]],
                      "returned_text_observations": result["returned_text_observations"],
                      "model_calls": 0, "output": str(output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
