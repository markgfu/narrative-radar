"""Explicit manual daily neutral-prefix collection; preview never requests data."""
import argparse
import json
from pathlib import Path

from backend.collection.ai_labor_daily import collect, preview, public_summary, read_saved


def main():
    parser = argparse.ArgumentParser(description="AI劳动叙事日级检索快照；手动运行，不自动生成指标。")
    parser.add_argument("command", choices=("preview", "run", "report"))
    parser.add_argument("--date", dest="target_date", help="北京时间目标日期YYYY-MM-DD")
    parser.add_argument("--off-target", action="store_true", help="显式诊断采集；独立槽且永不成为正式日级点")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent))
    parser.add_argument("--contract-path")
    parser.add_argument("--run-id")
    args = parser.parse_args()
    if args.command == "report":
        if not args.run_id:
            parser.error("report requires --run-id")
        result = public_summary(read_saved(args.root, args.run_id))
    else:
        if not args.target_date:
            parser.error("preview/run requires --date YYYY-MM-DD")
        if args.command == "preview":
            result = preview(args.root, args.target_date, off_target=args.off_target, contract_path=args.contract_path)
        else:
            result = public_summary(collect(args.root, args.target_date, off_target=args.off_target,
                                           run_id=args.run_id, contract_path=args.contract_path))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
