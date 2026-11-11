"""Bounded read-only AKShare probe; every invocation writes a new acquisition snapshot."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

from backend.adapters.akshare_source import SYMBOLS, VERSION, acquire, now, validate_window

ROOT = Path(__file__).resolve().parent


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def safe_error(exc):
    value = str(exc)
    value = re.sub(r"https?://[^\s'\")]+", "[endpoint omitted]", value)
    value = re.sub(r"(?i)(token|cookie|password|authorization|api_key)\s*[=:]\s*[^\s,;]+", r"\1=[redacted]", value)
    return {"type": type(exc).__name__, "message": value[:800]}


def bounded_attempt(folder, kind, provider, symbol, start, end, keyword, timeout):
    key = f"{kind}-{provider}-{symbol[:6] if kind == 'market' else 'semi'}"
    path = folder / f"{key}.json"
    started = now()
    command = [sys.executable, str(Path(__file__).resolve()), "_worker", "--kind", kind,
               "--provider", provider, "--symbol", symbol, "--start", start, "--end", end,
               "--keyword", keyword, "--output", str(path)]
    # subprocess.run kills and reaps its child on timeout. There are no child services.
    try:
        completed = subprocess.run(command, capture_output=True, timeout=timeout, cwd=ROOT)
        if completed.returncode != 0 or not path.exists():
            write_json(path, {"status": "error", "error": {"type": "WorkerFailed", "message": "Worker failed; child output withheld"}})
    except subprocess.TimeoutExpired:
        write_json(path, {"status": "timeout", "error": {"type": "DeadlineExceeded", "message": f"Whole provider call exceeded {timeout}s"}})
    result = json.loads(path.read_text(encoding="utf-8"))
    digest = sha256(path.read_bytes()).hexdigest()
    normalized_path = folder / f"{key}.jsonl"
    normalized_path.write_text("".join(json.dumps(x, ensure_ascii=False, allow_nan=False) + "\n" for x in result.get("normalized", [])), encoding="utf-8")
    return {"kind": kind, "provider": provider, "symbol": symbol if kind == "market" else None,
            "keyword": keyword if kind == "news" else None, "start": start if kind == "market" else None,
            "end": end if kind == "market" else None, "attempted_at": started, "finished_at": now(),
            "snapshot": path.name, "sha256": digest, "status": result["status"],
            "raw_count": len(result.get("raw_rows", [])), "accepted_count": len(result.get("normalized", [])),
            "rejected_count": len(result.get("rejected", [])), "error": result.get("error")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("probe", "_worker"))
    parser.add_argument("--start", default="2026-09-01")
    parser.add_argument("--end", default="2026-10-12")
    parser.add_argument("--keyword", default="半导体")
    parser.add_argument("--timeout", type=int, choices=range(5, 61), default=30)
    parser.add_argument("--kind", choices=("market", "news"), default="market")
    parser.add_argument("--provider", choices=("em", "sina"), default="em")
    parser.add_argument("--symbol", choices=SYMBOLS, default=SYMBOLS[0])
    parser.add_argument("--output")
    args = parser.parse_args()
    for symbol in SYMBOLS:
        validate_window(symbol, args.start, args.end)
    if args.command == "_worker":
        try:
            result = acquire(args.kind, args.provider, args.symbol, args.start, args.end, args.keyword)
        except Exception as exc:
            result = {"status": "error", "error": safe_error(exc), "finished_at": now()}
        write_json(Path(args.output), result)
        return
    folder = ROOT / "data" / "acquisition" / ("akshare-" + now()[:10].replace("-", "") + "-" + uuid4().hex[:10])
    folder.mkdir(parents=True, exist_ok=False)
    manifest = {"snapshot_id": folder.name, "akshare_version": VERSION, "created_at": now(),
                "scope": "new_acquisition_not_frozen_evidence", "A_S_G_enabled": False,
                "returns_ready": False, "continuous_collection": False, "attempts": []}
    for symbol in SYMBOLS:
        item = bounded_attempt(folder, "market", "em", symbol, args.start, args.end, args.keyword, args.timeout)
        manifest["attempts"].append(item)
        write_json(folder / "manifest.json", manifest)
        print(json.dumps(item, ensure_ascii=False), flush=True)
        if item["status"] in ("error", "timeout", "empty"):
            item = bounded_attempt(folder, "market", "sina", symbol, args.start, args.end, args.keyword, args.timeout)
            manifest["attempts"].append(item)
            write_json(folder / "manifest.json", manifest)
            print(json.dumps(item, ensure_ascii=False), flush=True)
    item = bounded_attempt(folder, "news", "em", SYMBOLS[0], args.start, args.end, args.keyword, args.timeout)
    manifest["attempts"].append(item)
    manifest["finished_at"] = now()
    write_json(folder / "manifest.json", manifest)
    print(json.dumps(item, ensure_ascii=False), flush=True)
    print(str(folder), flush=True)


if __name__ == "__main__":
    main()
