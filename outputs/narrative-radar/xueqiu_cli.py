"""Manual bounded Xueqiu probe; credentials stay local, frozen evidence is untouched."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from uuid import uuid4

from backend.adapters.akshare_source import now
from backend.adapters.xueqiu_source import XueqiuClient, load_settings, normalize_post, page_post, valid_id, VERSION

ROOT = Path(__file__).resolve().parent
SEEDS = [("4955645651", "411634093"), ("6475642479", "411634587")]


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def unwrap(data, field):
    if isinstance(data, dict):
        for wrapper in (data, data.get("data")):
            if isinstance(wrapper, dict) and isinstance(wrapper.get(field), list):
                return wrapper[field]
    raise ValueError("Unrecognized page payload; not a verified empty list")


def run_probe(cookie, configured_authors, max_requests):
    snapshot_id = "xueqiu-" + now()[:10].replace("-", "") + "-" + uuid4().hex[:10]
    folder = ROOT / "data" / "acquisition" / snapshot_id
    folder.mkdir(parents=True, exist_ok=False)
    client = XueqiuClient(cookie, ROOT / ".private-social" / snapshot_id, max_requests=max_requests)
    records, rejected, versions = {}, [], {}
    report = {"snapshot_id": snapshot_id, "adapter_version": VERSION, "started_at": now(),
              "login_configured": bool(cookie), "symbol": "SZ159995", "requests": client.requests,
              "page_coverage": [], "author_selection": "configured_ids_or_first2_symbol_authors_or_prior_known_example_authors",
              "sampling": "exploratory_one_page_not_fixed_daily_panel", "continuous_collection": False,
              "A_S_G_enabled": False, "frozen_corpus_modified": False}

    def save():
        report["records"] = len(records)
        report["complete_text_records"] = sum(x["body_complete"] for x in records.values())
        report["quote_eligible_records"] = sum(x["quote_eligible"] for x in records.values())
        report["unknown_publication_records"] = sum(x["published_at"] is None for x in records.values())
        report["rejected"] = rejected
        write_json(folder / "manifest.json", report)
        (folder / "posts.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False, allow_nan=False) + "\n" for x in records.values()), encoding="utf-8")
        (folder / "post_versions.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False, allow_nan=False) + "\n" for x in versions.values()), encoding="utf-8")

    def capture(post, request, origin, association, detail_allowed=True):
        try:
            base = normalize_post(post, request["captured_at"], request["url"], request["request_id"], origin)
            versions[(base["post_id"], base["request_id"])] = dict(base)
            # Always request full detail for titles, absent full-text flags, or truncation.
            if detail_allowed and (not base["body_complete"] or base["title"]):
                detail, detail_request = client.detail(base["post_id"])
                if isinstance(detail, dict):
                    if isinstance(detail.get("data"), dict):
                        detail = detail["data"]
                    try:
                        replacement = normalize_post(detail, detail_request["captured_at"], detail_request["url"], detail_request["request_id"], "post_detail", base["post_id"])
                        versions[(replacement["post_id"], replacement["request_id"])] = dict(replacement)
                        # Keep the original list version even if the article changed between calls.
                        base["detail_attempt"] = {"status": detail_request["status"], "request_id": detail_request["request_id"],
                                                  "body_hash": replacement["body_hash"], "body_complete": replacement["body_complete"]}
                        if replacement["body_complete"]:
                            replacement["list_version"] = {"body_hash": base["body_hash"], "request_id": base["request_id"]}
                            base = replacement
                    except ValueError as exc:
                        base["detail_attempt"] = {"status": "invalid_post", "reason": str(exc)}
                else:
                    base["detail_attempt"] = {"status": detail_request["status"], "request_id": detail_request["request_id"]}
            base["retrieval_associations"] = [association]
            base["explicit_159995_mention"] = "159995" in (base["body"] + (base["title"] or ""))
            base["prior_example_post"] = base["post_id"] in {item[1] for item in SEEDS}
            existing = records.get(base["post_id"])
            if existing:
                links = existing["retrieval_associations"] + base["retrieval_associations"]
                if base["body_complete"] or not existing["body_complete"]:
                    base["retrieval_associations"] = links
                    records[base["post_id"]] = base
                else:
                    existing["retrieval_associations"] = links
            else:
                records[base["post_id"]] = base
        except (ValueError, TypeError) as exc:
            rejected.append({"request_id": request["request_id"], "reason": str(exc)})
        save()

    data, request = client.symbol_page()
    authors = list(configured_authors)
    if data is not None:
        try:
            posts = unwrap(data, "list")[:20]
            report["page_coverage"].append({"kind": "symbol_discussion", "status": "verified_empty" if not posts else "ok", "page": 1,
                                            "sort": "time", "request_id": request["request_id"], "returned_items": len(posts)})
            for post in posts:
                capture(post, request, "symbol_discussion_page", "symbol_page_SZ159995")
                if not configured_authors and isinstance(post, dict):
                    user = post.get("user") or {}
                    value = post.get("user_id") or (user.get("id") if isinstance(user, dict) else None)
                    if value:
                        try:
                            value = valid_id(value)
                        except ValueError:
                            continue
                        if value not in authors and len(authors) < 2:
                            authors.append(value)
        except ValueError as exc:
            report["page_coverage"].append({"kind": "symbol_discussion", "status": "invalid_page_schema", "reason": str(exc)})
    else:
        report["page_coverage"].append({"kind": "symbol_discussion", "status": request["status"], "page": 1, "request_id": request["request_id"], "returned_items": None})
    if not authors:
        authors = [item[0] for item in SEEDS]
    report["selected_author_hashes"] = [sha256(("xueqiu:" + x).encode()).hexdigest() for x in authors[:2]]
    save()
    for author in authors[:2]:
        data, request = client.author_page(author)
        if data is not None:
            try:
                posts = unwrap(data, "statuses")[:5]
                report["page_coverage"].append({"kind": "author_timeline", "status": "verified_empty" if not posts else "ok", "page": 1,
                                                "request_id": request["request_id"], "returned_items": len(posts)})
                for post in posts:
                    capture(post, request, "author_timeline_page", "author_pool_exploratory")
            except ValueError as exc:
                report["page_coverage"].append({"kind": "author_timeline", "status": "invalid_page_schema", "reason": str(exc)})
        else:
            report["page_coverage"].append({"kind": "author_timeline", "status": request["status"], "page": 1,
                                            "request_id": request["request_id"], "returned_items": None})
        save()
        # Public known posts are a separate entry, not a substitute for a blocked timeline.
        seed = next((item for item in SEEDS if item[0] == author), None)
        if data is None and seed and request["status"] not in ("access_denied", "rate_limited"):
            url = f"https://www.xueqiu.com/{seed[0]}/{seed[1]}"
            text, request = client.fetch(url, kind="page")
            if text is not None:
                try:
                    capture(page_post(text, seed[1]), request, "public_post_page", "known_159995_example_refresh", detail_allowed=False)
                except ValueError as exc:
                    rejected.append({"request_id": request["request_id"], "reason": str(exc)})
            save()
    report["finished_at"] = now()
    report["request_status_counts"] = dict(Counter(item["status"] for item in client.requests))
    report["missing_config"] = ["xueqiu.cookie_or_XUEQIU_COOKIE"] if not cookie else []
    save()
    print(json.dumps({key: report[key] for key in ("snapshot_id", "login_configured", "records", "complete_text_records", "quote_eligible_records", "request_status_counts", "missing_config")}, ensure_ascii=False))
    print(str(folder))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "probe"))
    parser.add_argument("--config", default=str(ROOT / "config" / "social.local.json"))
    parser.add_argument("--max-requests", type=int, choices=range(5, 41), default=35)
    args = parser.parse_args()
    try:
        cookie, authors = load_settings(args.config)
    except (ValueError, TypeError):
        print("Local social configuration is invalid; contents withheld. Check JSON and single-line cookie.")
        return 2
    if args.command == "status":
        from backend.adapters.social_session_health import xueqiu_session_health
        print(json.dumps(xueqiu_session_health(ROOT, args.config), ensure_ascii=False))
    else:
        run_probe(cookie, authors, args.max_requests)
    return 0


if __name__ == "__main__":
    sys.exit(main())
