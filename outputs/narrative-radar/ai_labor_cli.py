"""Manual frozen AI-labor news pilot. Preview never requests external data."""
import argparse
import json
from pathlib import Path

from backend.collection.ai_labor_probe import collect, preview, public_summary, read_saved


def main():
    parser = argparse.ArgumentParser(description="固定AI就业中立检索试采；手动运行、保留全候选和失败、不连接正式数据库。")
    parser.add_argument("command", choices=("preview", "run", "report"))
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent))
    parser.add_argument("--contract-path", default=None)
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args()
    if args.command == "preview":
        result = preview(args.root, args.contract_path)
    elif args.command == "run":
        result = public_summary(collect(args.root, run_id=args.run_id, contract_path=args.contract_path))
    else:
        if not args.run_id:
            parser.error("report requires --run-id")
        result = public_summary(read_saved(args.root, args.run_id))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
