"""Execute a due forecast against the same append-only receipts as the workbench."""
import argparse
import json
from math import isclose
from pathlib import Path
import os
import re
import subprocess

from backend.adapters.etf_live import ETFLive
from backend.product.forecast_operations import ForecastOperations, ForecastPriceSource, digest
from backend.product.forecast_replay import ForecastReplay, instant, moment

ROOT = Path(__file__).resolve().parent


def production_operations():
    store = ROOT / ".private-social" / "etf-monitor"
    replay = ForecastReplay(ROOT, store / "forecast-replay.sqlite")
    directory = store / "forecast-operations"
    prices = ForecastPriceSource(ROOT, directory, online=True, etfs=ETFLive(ROOT))
    return ForecastOperations(replay, directory / "receipts.sqlite", None, prices)


def run_due(service, experiment, topic, day, action):
    fields = {"id": experiment, "topic_id": topic, "day": day}
    current = service.inspect(**fields)
    if action not in ("freeze", "settle"):
        raise ValueError("请选择冻结或结算。")
    if current.get("freeze_missed"):
        receipt = service.record_missed_freeze(**fields)
        if receipt is not None:
            return {"status": "missed_freeze", "receipt": receipt}
        current = service.inspect(**fields)
    if action == "freeze":
        try:
            frozen = service.freeze(**fields, historical=False)
        except ValueError:
            # A calculation can start on time but reach the write after the cutoff.
            if service.inspect(**fields).get("freeze_missed"):
                receipt = service.record_missed_freeze(**fields)
                if receipt is not None:
                    return {"status": "missed_freeze", "receipt": receipt}
            raise
        if frozen["kind"] != "prospective":
            raise ValueError("该日期已保存历史回放，不能用作前瞻预测。")
        return {"status": "frozen", "saved_at": frozen["at"], "cutoff": frozen["freeze_at"],
                "training_days": len(frozen["training"]), "predictions": frozen["predictions"]}
    frozen = current["frozen"]
    if not frozen or frozen["kind"] != "prospective":
        raise ValueError("缺少该归组日的前瞻预测，无法结算。")
    if instant(current["now"]) < moment(current["exit"], 15):
        raise ValueError("五日观察窗口尚未到期。")
    if not current["settled"] and current["outcome_missing"]:
        service.prices(**fields)
    score = service.settle(**fields)
    prices = score["prices"]["values"]
    actual = 100 * (prices[1] / prices[0] - prices[3] / prices[2])
    if (score["kind"] != "prospective" or score["prediction_sha256"] != digest(frozen)
            or not isclose(score["actual"], actual, abs_tol=1e-10)
            or service.inspect(**fields)["settled"] != score):
        raise ValueError("结算回执与原预测或入场、收盘价不一致。")
    return {"status": "settled", "saved_at": score["at"], "actual": actual,
            "prices": prices, "errors": score["errors"]}


def retire_settlement(name, experiment, day):
    """Stop retries for this experiment only after its score or missed-freeze receipt exists."""
    suffix = f"{day.replace('-', '')}-settle-{experiment[:8]}"
    if not re.fullmatch(r"NarrativeRadar-[A-Za-z0-9_-]{1,40}-" + re.escape(suffix), name):
        raise ValueError("任务名与本期结算任务不匹配。")
    scheduler = Path(os.environ["SystemRoot"]) / "System32" / "schtasks.exe"
    subprocess.run([str(scheduler), "/Change", "/TN", name, "/Disable"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["freeze", "settle"])
    parser.add_argument("experiment")
    parser.add_argument("topic")
    parser.add_argument("day")
    parser.add_argument("--retire-task", help="已结算或已确认错过冻结后停用本期的重复结算任务")
    args = parser.parse_args()
    if args.retire_task and args.action != "settle":
        parser.error("只有结算任务可以停用自己的后续重试")
    result = run_due(production_operations(), args.experiment, args.topic, args.day, args.action)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if args.retire_task and result["status"] in {"settled", "missed_freeze"}:
        retire_settlement(args.retire_task, args.experiment, args.day)
