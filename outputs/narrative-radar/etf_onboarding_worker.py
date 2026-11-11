"""Single isolated, bounded data stage; invoked only by the local coordinator."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from backend.adapters.etf_profile import ETFProfile
from backend.product.etf_onboarding import GROUPS, pack, stamp, now, query_plan, selection
from backend.product.collection_registry import MAX_WORKER_SPEC_BYTES


def saved_rss(root, spec):
    """Read existing exact feed versions only; no Store construction or refresh."""
    from backend.subscriptions.browse import SubscriptionBrowser
    from backend.subscriptions.store import SubscriptionStore
    path = root / ".private-subscriptions" / "subscriptions.sqlite"
    entries = [s for s in spec["collection_list"]["sources"] if s.get("enabled") is True and s.get("adapter") == "subscription_rss"]
    if not path.is_file():
        return {"sources": [{"slot": s["id"], "status": "saved_subscription_database_unavailable", "returned": None} for s in entries], "records": [], "model_calls": 0}
    store = SimpleNamespace(path=path, clock=lambda: spec["publication_window_end"], view_source=SubscriptionStore.view_source)
    browser = SubscriptionBrowser(store)
    start, end = (datetime.fromisoformat(spec[k]) for k in ("publication_window_start", "publication_window_end"))
    words = list(dict.fromkeys([spec["symbol"][:6]] + spec["query_plan"]["social_keywords"] + spec["query_plan"]["authority_keywords"]))
    sources, records, receipts, cache = [], [], [], {}
    with closing(browser._db()) as db:
        db.execute("BEGIN")
        for entry in entries[:64]:
            sid = entry.get("settings", {}).get("source_id")
            source = browser._source(db, sid)
            if datetime.fromisoformat(source["registered_at"]) > end:
                raise ValueError("Subscription was not available at initialization time")
            kept, scanned, outside, unknown, unverified = 0, 0, 0, 0, 0
            for item in db.execute("SELECT * FROM items WHERE source_id=? ORDER BY first_seen DESC,id LIMIT 1000", (sid,)):
                available = [v for v in db.execute("SELECT rowid,* FROM versions WHERE item_id=?", (item["id"],)) if datetime.fromisoformat(v["captured_at"]) <= end]
                if not available:
                    continue
                latest = max(available, key=lambda v: (datetime.fromisoformat(v["captured_at"]), v["rowid"]))
                payload = browser._version(latest)
                scanned += 1
                if not any(word in payload["title"] + " " + payload["body"] for word in words):
                    continue
                published = stamp(payload.get("published_at"))
                if published and not start <= datetime.fromisoformat(published) <= end:
                    outside += 1
                    continue
                if not published:
                    unknown += 1
                _, proof = browser._original(db, source, item, latest, payload, cache)
                if not proof:
                    unverified += 1
                    continue
                if len(records) < 20:
                    records.append({"id": item["id"] + ":" + latest["version_id"], "platform": "subscription_rss",
                                    "source_kind": "personal_saved_subscription_text_not_audio_transcript",
                                    "subscription_source_id": sid,
                                    "source_name": source["name"], "title": payload["title"], "url": payload.get("url"),
                                    "body": payload["body"], "body_hash": payload["body_hash"], "body_complete": False,
                                    "quote_eligible": True, "published_at": payload.get("published_at"), "edited_at": payload.get("updated_at"),
                                    "captured_at": latest["captured_at"], "available_at": latest["captured_at"],
                                    "publication_basis": "saved_feed_original_date_not_audio_transcription",
                                    "query": "、".join(words), "raw_sha256": proof["feed_sha256"],
                                    "body_fetch_status": "saved_subscription_snapshot_not_refreshed",
                                    "in_requested_lookback": True if published else None})
                    receipts.append({"private_response_file": "raw/" + proof["capture_id"] + ".xml", "response_sha256": proof["feed_sha256"], "captured_at": proof["captured_at"]})
                    kept += 1
            sources.append({"slot": entry["id"], "subscription_source_id": sid, "status": "saved_subscription_snapshot_not_refreshed", "query": words[:3],
                            "returned": kept, "attempted": 0, "saved_versions_scanned": scanned,
                            "publication_outside_window": outside, "publication_unknown": unknown,
                            "unverified_saved_originals": unverified, "personal_interest_only": True,
                            "fresh_feed_requests": 0, "audio_requests": 0, "metric_eligible": False})
    return {"sources": sources, "records": records, "requests": receipts, "model_calls": 0,
            "_private_raw_base": str(path.parent), "new_collection_requests": 0,
            "requested_window": {"symbol": spec["symbol"], "start": spec["publication_window_start"], "end": spec["publication_window_end"]}}


def run(root, group, spec, private_dir):
    root, private_dir = Path(root).resolve(), Path(private_dir).resolve()
    if group not in GROUPS or not private_dir.is_relative_to(root / ".private-social"):
        raise ValueError("Known private one-shot stage required")
    if not isinstance(spec, dict) or set(spec) - {"symbol", "refresh", "history_days", "publication_window_start", "publication_window_end", "profile", "query_plan", "collection_list"}:
        raise ValueError("Bounded host-created ETF spec required")
    symbol = spec["symbol"]
    if type(spec.get("refresh")) is not bool or spec.get("history_days") != 30 or not stamp(spec.get("publication_window_start")) or not stamp(spec.get("publication_window_end")):
        raise ValueError("Aware 30-day initialization envelope required")
    if datetime.fromisoformat(spec["publication_window_end"]) - datetime.fromisoformat(spec["publication_window_start"]) != timedelta(days=30):
        raise ValueError("The publication envelope must be 30 days")
    profile_adapter = ETFProfile(root)
    profile_adapter.provider.validate_symbols([symbol])
    private_dir.mkdir(parents=True, exist_ok=True)
    if group == "profile":
        include_official = selection(spec["collection_list"])["authority_config"]["official_documents"]
        if spec["refresh"]:
            return profile_adapter.snapshot(symbol, refresh=True, include_official=include_official)
        # A valid partial snapshot remains a partial snapshot: 404 is not
        # permission for a silent retry. Only absence allows first acquisition.
        cache = profile_adapter.private / (symbol + ".snapshot.json")
        return profile_adapter.snapshot(symbol, refresh=not cache.exists(), include_official=include_official)
    profile, plan = spec.get("profile"), spec.get("query_plan")
    if not isinstance(profile, dict) or profile.get("symbol") != symbol or not isinstance(plan, dict):
        raise ValueError("Observed profile and bounded literal query plan required")
    authority = plan.get("authority_keywords", [])
    social = plan.get("social_keywords", [])
    if len(authority) > 3 or len(social) > 2:
        raise ValueError("Keyword budget exceeded")
    if plan != query_plan(profile):
        raise ValueError("Query plan must derive from the saved observed profile")
    if group == "subscription_rss":
        return saved_rss(root, spec)
    if group == "authority":
        from backend.adapters.etf_authoritative import ETFAuthoritative
        return ETFAuthoritative(root).collect(authority or [symbol[:6]], profile)
    from backend.adapters.etf_social_seed import collect_social
    bounded = {"symbol": symbol, "industry_keywords": social, "max_per_query": 10, "history_days": 30,
               "publication_window_start": spec["publication_window_start"], "publication_window_end": spec["publication_window_end"]}
    result = collect_social(root, group, bounded, private_dir / (group + "-raw"))
    result["_private_raw_base"] = str(private_dir / (group + "-raw") / "responses")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", required=True, choices=GROUPS)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    spec, output = args.spec.resolve(), args.output.resolve()
    if not spec.is_relative_to(root / ".private-social") or not output.is_relative_to(root / ".private-social") or output.exists() or spec.stat().st_size > MAX_WORKER_SPEC_BYTES:
        raise ValueError("Fresh private host-created worker paths required")
    result = run(root, args.group, json.loads(spec.read_text(encoding="utf-8")), output.parent)
    output.write_text(pack(result), encoding="utf-8")
    # Results, errors and credentials never travel over a shared stdout stream.


if __name__ == "__main__":
    main()
