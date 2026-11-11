"""Read-only comparison of the reviewed November archive and discovery samples."""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256
from itertools import groupby
import json

from backend.collection.ai_labor_probe import CN


MANIFEST = "config/ai_labor_source_pools_20261111.json"
MANIFEST_SHA256 = "81adbf50a6568160a042cf3f064970f9eeb5efaf594cfb0f753a7ec1c9206853"


def _counts(target, total):
    return {"T": target, "N": total, "share": target / total if total else None}


def _sum_counts(rows):
    return _counts(sum(row["T"] for row in rows), sum(row["N"] for row in rows))


def _reference_days(articles):
    by_day = defaultdict(list)
    for row in articles:
        when = datetime.fromisoformat(row["published_at"]).astimezone(CN)
        by_day[when.date()].append((when, row))

    result = {}
    for day, records in by_day.items():
        seen = set()
        counts = Counter()
        observations = []
        for _, group in groupby(sorted(records, key=lambda item: (item[0], item[1]["url"])), key=lambda item: item[0]):
            previous = sum(counts.values())
            for _, row in group:
                digest = row["body_sha256"]
                if digest not in seen and row["membership"] in {"target", "adjacent"}:
                    counts[row["membership"]] += 1
                seen.add(digest)
            total = sum(counts.values())
            if total > previous:
                observations.append(counts["target"] / total)
        result[day] = (_counts(counts["target"], sum(counts.values())), observations)
    return result


def _period(days):
    last = days[-1]
    values = [value for day in days for value in day["observations"]]
    old = last["reference"]["share"]
    new = last["expanded"]["share"]
    return {
        "start": days[0]["date"].isoformat(),
        "end": last["date"].isoformat(),
        "days_covered": len(days),
        "reference_close": last["reference"],
        "expanded_close": last["expanded"],
        "reference_ohlc": (
            {"open": values[0], "high": max(values), "low": min(values), "close": values[-1]}
            if len(values) > 1 else None
        ),
        "reference_total": _sum_counts([day["reference"] for day in days]),
        "expanded_total": _sum_counts([day["expanded"] for day in days]),
        "delta_pp": (new - old) * 100 if old is not None and new is not None else None,
    }


def source_pool_view(baseline, id):
    watch = baseline._watch(id)
    try:
        manifest = json.loads((baseline.root / MANIFEST).read_bytes())
    except (OSError, ValueError):
        raise ValueError("扩源对照暂不可读，请核对已保存的版本。") from None
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("扩源对照版本校验失败，请核对已保存的复核记录。")

    reference, candidate = manifest["reference"], manifest["candidate"]
    original_by_day = _reference_days(reference["articles"])
    additions_by_day = defaultdict(Counter)
    for row in candidate["articles"]:
        additions_by_day[date.fromisoformat(row["published_on"])][row["membership"]] += 1

    start = date.fromisoformat(manifest["range"]["start"])
    end = date.fromisoformat(manifest["range"]["end"])
    days = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        original, observations = original_by_day.get(day, (_counts(0, 0), []))
        added = additions_by_day[day]
        expanded = _counts(original["T"] + added["target"], original["N"] + added["target"] + added["adjacent"])
        days.append({"date": day, "reference": original, "expanded": expanded, "observations": observations})

    return {
        "watch_id": watch["id"],
        "definition_scope": baseline._definition_scope(watch),
        "topic": manifest["topic"],
        "range": manifest["range"],
        "reference": {key: value for key, value in reference.items() if key != "articles"},
        "candidate": {**candidate, "sources": reference["sources"] + candidate["sources"]},
        "manifest_sha256": MANIFEST_SHA256,
        "whole_window": _period(days),
        "periods": {
            "day": [_period([day]) for day in days],
            "week": [_period(list(group)) for _, group in groupby(days, key=lambda row: row["date"].isocalendar()[:2])],
            "month": [_period(list(group)) for _, group in groupby(days, key=lambda row: row["date"].isoformat()[:7])],
        },
    }
