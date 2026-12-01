"""One explicit isolated daily supplement worker; no scheduling or model calls."""
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from types import SimpleNamespace

from backend.adapters.opencli_sources import collect_platform, normalize_symbol, query_text
from backend.product.sector_news_channels import SectorNewsChannels, pack, VERSION, MAX_RESULT_BYTES, OPENCLI_METHODS


def query_selection(queries, maximum, *, chinese_only=False, length=60, social=False):
    active = [row for row in queries if row.get("enabled", True) is not False]
    compatible = [row for row in active if len(row["text"]) <= length and (not chinese_only or row["language"] == "zh")
                  and not (social and re.search(r"[:/\\\"'<>]", row["text"]))]
    result = []
    if not chinese_only:
        for language in ("zh", "en"):
            first = next((row for row in compatible if row["language"] == language), None)
            if first and first not in result and len(result) < maximum:
                result.append(first)
    for row in compatible:
        if row not in result and len(result) < maximum:
            result.append(row)
    return result, [row["id"] for row in active if row not in result]


def verify_saved_subscription_records(root, result):
    """Host and worker both recover exact item/version fields from saved XML."""
    from backend.subscriptions.browse import SubscriptionBrowser
    from backend.subscriptions.store import SubscriptionStore
    path = Path(root) / ".private-subscriptions/subscriptions.sqlite"
    rows = result.get("records", [])
    if not rows:
        return True
    if not path.is_file():
        raise ValueError("Saved subscription database unavailable")
    store = SimpleNamespace(path=path, view_source=SubscriptionStore.view_source)
    browser = SubscriptionBrowser(store)
    with closing(browser._db()) as db:
        db.execute("BEGIN")
        cache = {}
        for row in rows:
            source = browser._source(db, row.get("subscription_source_id"))
            if source.get("active") is not True or source.get("use_brief") is not True:
                raise ValueError("Subscription summary permission changed")
            identity = row.get("id", "")
            if not isinstance(identity, str) or ":" not in identity:
                raise ValueError("Saved subscription identity missing")
            item_id, version_id = identity.rsplit(":", 1)
            item = db.execute("SELECT * FROM items WHERE id=? AND source_id=?", (item_id, source["source_id"])).fetchone()
            version = db.execute("SELECT * FROM versions WHERE item_id=? AND version_id=?", (item_id, version_id)).fetchone()
            if not item or not version:
                raise ValueError("Saved subscription identity changed")
            payload = browser._version(version)
            _, proof = browser._original(db, source, item, version, payload, cache)
            if (not proof or any(row.get(key) != payload.get(key) for key in ("body", "body_hash", "title", "url", "published_at"))
                    or row.get("edited_at") != payload.get("updated_at")
                    or row.get("captured_at") != version["captured_at"] or row.get("available_at") != version["captured_at"]):
                raise ValueError("Saved subscription original fields cannot be recovered")
    return True


def saved_subscriptions(root, spec):
    """Exact saved RSS/Atom recovery, retaining personal-purpose permission.

    The previous saved_rss reader supplies the same XML recovery; this adapter
    also checks active/use_brief immediately before access and proves each body
    again, so an earlier plan cannot undo a later privacy-purpose change.
    """
    from backend.subscriptions.browse import SubscriptionBrowser
    from backend.subscriptions.store import SubscriptionStore
    from etf_onboarding_worker import saved_rss
    path = root / ".private-subscriptions/subscriptions.sqlite"
    allowed = spec["frozen"]["subscription_sources"]
    if not path.is_file():
        return {"sources": [{"slot": row["source_id"], "status": "saved_subscription_database_unavailable", "returned": None} for row in allowed], "records": [], "model_calls": 0, "exact_originals_verified": True}
    store = SimpleNamespace(path=path, clock=lambda: spec["publication_window_end"], view_source=SubscriptionStore.view_source)
    browser = SubscriptionBrowser(store)
    entries, skipped = [], []
    with closing(browser._db()) as db:
        db.execute("BEGIN")
        for row in allowed:
            try:
                source = browser._source(db, row["source_id"])
            except ValueError:
                skipped.append({"slot": row["source_id"], "status": "saved_subscription_source_unavailable", "returned": None})
                continue
            if source.get("active") is not True or source.get("use_brief") is not True:
                skipped.append({"slot": row["source_id"], "status": "subscription_permission_changed", "returned": None})
                continue
            entries.append({"id": "daily-" + row["source_id"], "enabled": True, "adapter": "subscription_rss", "settings": {"source_id": row["source_id"]}})
    if not entries:
        return {"sources": skipped or [{"status": "no_eligible_subscriptions", "returned": None}], "records": [], "model_calls": 0, "exact_originals_verified": True}
    active = [row for row in spec["frozen"]["queries"] if row.get("enabled", True) is not False]
    envelope = {"symbol": spec["symbol"], "collection_list": {"sources": entries},
                "publication_window_start": spec["publication_window_start"], "publication_window_end": spec["publication_window_end"],
                "query_plan": {"social_keywords": [], "authority_keywords": [row["text"] for row in active]}}
    result = saved_rss(root, envelope)
    # Prove exact saved XML again at the host-created item/version identity; a
    # worker boolean or a matching response SHA alone is not body provenance.
    verified = []
    with closing(browser._db()) as db:
        db.execute("BEGIN")
        cache = {}
        for row in result["records"]:
            sid = row["subscription_source_id"]
            source = browser._source(db, sid)
            if source.get("active") is not True or source.get("use_brief") is not True:
                skipped.append({"slot": sid, "status": "subscription_permission_changed", "returned": None})
                continue
            item_id, version_id = row["id"].rsplit(":", 1)
            item = db.execute("SELECT * FROM items WHERE id=? AND source_id=?", (item_id, sid)).fetchone()
            version = db.execute("SELECT * FROM versions WHERE item_id=? AND version_id=?", (item_id, version_id)).fetchone()
            if not item or not version:
                raise ValueError("Saved subscription identity changed")
            payload = browser._version(version)
            _, proof = browser._original(db, source, item, version, payload, cache)
            if not proof or row["body"] != payload["body"] or row["body_hash"] != payload["body_hash"] or row.get("published_at") != payload.get("published_at"):
                raise ValueError("Saved subscription body could not be recovered")
            row["exact_saved_original_verified"] = True
            verified.append(row)
    result.update(records=verified, sources=result["sources"] + skipped, exact_originals_verified=True)
    return result


def _authority(root, spec, private_dir):
    from backend.adapters.etf_authoritative import ETFAuthoritative, ARTICLE_REDIRECT_POLICY
    chosen = next(row for row in spec["frozen"]["methods"] if row["id"] == "authority")
    sources = [row for row in chosen["sources"] if row["enabled"]]
    queries, omitted = query_selection(spec["frozen"]["queries"], 3, chinese_only=True, length=40)
    if not queries:
        return {"sources": [{"status": "no_compatible_literal_queries", "returned": None}], "records": [], "model_calls": 0}
    if not sources:
        return {"sources": [{"status": "not_selected", "returned": None}], "records": [], "model_calls": 0}
    config = {"media_names": sorted({row["settings"]["media_name"] for row in sources if row["adapter"] == "authority_news"}),
              "research_reports": any(row["adapter"] == "research_report" for row in sources),
              "official_documents": any(row["adapter"] == "official_documents" for row in sources)}
    # Network observation time must be the real capture clock. The requested
    # publication day is a later filter, never a replacement capture timestamp.
    # This legacy provider searches its current index and cannot certify a full
    # historical day even when the caller requests a past publication window.
    adapter = ETFAuthoritative(root, article_redirect_policy=ARTICLE_REDIRECT_POLICY)
    adapter.private = private_dir / "authority-originals"
    result = adapter.collect([row["text"] for row in queries], {"symbol": spec["symbol"], "official_documents": spec.get("official_documents", []), "_collection_selection": config})
    result["channel_receipts"] = [{"source_id": "authority.literal_budget", "status": "bounded_query_selection_not_complete_coverage", "query_ids": [row["id"] for row in queries], "unqueried_query_ids": omitted},
                                  {"source_id": "authority.requested_daily_window", "status": "current_provider_index_postfiltered_not_complete_historical_day", "returned": None, "attempted": 0}]
    # This is a separately selected candidate route, never a retry/fallback for
    # ETFAuthoritative failure, and never promotes reconstructed URLs/abstracts.
    if config["media_names"]:
        from backend.adapters.akshare_source import acquire
        q = queries[0]
        try:
            candidate = acquire("news", "em", spec["symbol"], spec["day"], spec["day"], q["text"])
            (private_dir / "akshare-candidates.json").write_text(pack(candidate), encoding="utf8")
            count = 0
            for row in candidate.get("normalized", [])[:10]:
                if row.get("media_label") not in config["media_names"]:
                    continue
                # The reconstructed SDK link is kept only in the private raw
                # candidate receipt, not as a verified public article URL.
                result["records"].append({"id": row["candidate_id"], "platform": "news", "source_kind": "akshare_candidate_excerpt_not_article_body",
                                          "source_name": row.get("media_label") or "AKShare 新闻候选", "title": row.get("title") or "新闻候选",
                                          "body": "", "body_hash": sha256(b"").hexdigest(), "url": None,
                                          "body_complete": False, "search_excerpt": row.get("search_excerpt"),
                                          "published_at": None, "published_at_reported": row.get("published_at"),
                                          "publication_basis": row.get("time_basis"), "captured_at": row.get("captured_at"),
                                          "available_at": row.get("available_at"), "body_fetch_status": "candidate_requires_observed_url_and_body_fetch"})
                count += 1
            result["sources"].append({"slot": "akshare_news_candidates", "status": "sdk_candidates_not_original_bodies" if count else "no_selected_publisher_in_sdk_candidates", "returned": count, "attempted": 1, "query": q["text"]})
        except Exception:
            result["sources"].append({"slot": "akshare_news_candidates", "status": "akshare_candidate_acquisition_failed_no_retry", "returned": None, "attempted": 1, "query": q["text"]})
    return result


def run(root, method, spec, private_dir):
    root, private_dir = Path(root).resolve(), Path(private_dir).resolve()
    if method not in {"authority", "xueqiu", "x", "subscriptions", *OPENCLI_METHODS} or not private_dir.is_relative_to(root / ".private-social"):
        raise ValueError("Known isolated supplement method/private directory required")
    if not isinstance(spec, dict) or set(spec) != {"symbol", "day", "publication_window_start", "publication_window_end", "frozen", "official_documents"}:
        raise ValueError("Host-created bounded day specification required")
    frozen = SectorNewsChannels.validate(spec["frozen"])
    if method not in frozen["method_ids"] or not re.fullmatch(r"[0-9]{6}\.(SZ|SH)", str(spec["symbol"])):
        raise ValueError("Frozen method and ETF identity required")
    start, end = (datetime.fromisoformat(spec[key]) for key in ("publication_window_start", "publication_window_end"))
    if not start.tzinfo or not end.tzinfo or not 0 < (end - start).total_seconds() <= 86400 or start.date().isoformat() != spec["day"]:
        raise ValueError("Positive bounded daily window required")
    private_dir.mkdir(parents=True, exist_ok=True)
    if method == "subscriptions":
        return saved_subscriptions(root, spec)
    if method == "authority":
        return _authority(root, spec, private_dir)
    if method in OPENCLI_METHODS:
        compatible = []
        for row in frozen["queries"]:
            try:
                query_text(row["text"])
            except ValueError:
                continue
            compatible.append(row)
        queries, _ = query_selection(compatible, 2, chinese_only=(method != "twitter_opencli"))
        chosen = [row["id"] for row in queries]
        if not queries and method != "xueqiu_opencli":
            return {"sources": [{"status": "no_compatible_literal_queries", "returned": None}], "model_calls": 0}
        result = collect_platform(method, [row["text"] for row in queries], private_dir / "opencli-originals",
                                  symbol=normalize_symbol(spec["symbol"]) if method == "xueqiu_opencli" else None,
                                  target_day=spec["day"])
        result["channel_receipts"].append({"source_id": method + ".literal_budget",
            "status": "bounded_query_selection_not_platform_hot_list", "query_ids": chosen,
            "unqueried_query_ids": [row["id"] for row in frozen["queries"] if row.get("enabled", True) and row["id"] not in chosen]})
        return result
    from backend.adapters.etf_social_seed import collect_social
    selected = next(row for row in frozen["methods"] if row["id"] == method)
    if not any(row["enabled"] for row in selected["sources"]):
        return {"sources": [{"status": "not_selected", "returned_records": None}], "model_calls": 0}
    queries, omitted = query_selection(frozen["queries"], 2, social=True)
    if not queries:
        return {"sources": [{"status": "no_compatible_literal_queries", "returned_records": None}], "model_calls": 0}
    bounded = {"symbol": spec["symbol"], "industry_keywords": [row["text"] for row in queries], "query_languages": [row["language"] for row in queries],
               "collection_mode": "topic", "max_per_query": 10, "lookback_days": 1,
               "publication_window_start": spec["publication_window_start"], "publication_window_end": spec["publication_window_end"]}
    result = collect_social(root, method, bounded, private_dir / "social-originals")
    result["_private_raw_base"] = str(private_dir / "social-originals/responses")
    result["channel_receipts"] = [{"source_id": method + ".literal_budget", "status": "bounded_query_selection_not_platform_hot_list", "query_ids": [row["id"] for row in queries], "unqueried_query_ids": omitted}]
    return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--method", required=True, choices=("authority", "xueqiu", "x", "subscriptions", *OPENCLI_METHODS))
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    spec_path, output = args.spec.resolve(), args.output.resolve()
    if not spec_path.is_relative_to(root / ".private-social") or not output.is_relative_to(root / ".private-social") or output.exists() or spec_path.stat().st_size > 150_000:
        raise ValueError("Fresh private worker output and bounded spec required")
    result = run(root, args.method, json.loads(spec_path.read_text(encoding="utf8")), output.parent)
    raw = pack(result)
    if len(raw.encode()) > MAX_RESULT_BYTES:
        raise ValueError("Bounded private result required")
    output.write_text(raw, encoding="utf8")


if __name__ == "__main__":
    main()
