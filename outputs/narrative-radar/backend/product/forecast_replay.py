"""Reproduce exploratory ETF forecasts from reviewed, time-stamped input snapshots."""
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from backend.adapters.etf_live import CSI300
from backend.adapters.forecast_news import validate_source_config

CN = timezone(timedelta(hours=8))
SCHEMA = "etf-forecast-replay-v1"
MIN_TRAIN = 6
HORIZON = 5
STANDARD_SETTINGS = {"scope":"selected","layout":"score_only","offset":2,"penalty":1}
MAX_BYTES = 1_500_000
SYMBOL = re.compile(r"\d{6}\.(?:SH|SZ)")
IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,49}")
VERIFIED_FEATURES = {"verified", "verified_direction"}
EVIDENCE_CHANNELS = ("orders", "procurement", "capacity", "price")
SSE_2026_NOTICE = "https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml"


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def instant(value):
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("公开、复核和快照时点须是带时区的 ISO 时间") from None
    if parsed.tzinfo is None:
        raise ValueError("公开、复核和快照时点须带时区")
    return parsed.astimezone(CN)


def session_day(value):
    if not isinstance(value, str) or len(value) != 10 or date.fromisoformat(value).isoformat() != value:
        raise ValueError("交易日须写成 YYYY-MM-DD")
    return value


def moment(day, hour, minute=0):
    return datetime.combine(date.fromisoformat(day), time(hour, minute), CN)


def extend_2026_calendar(snapshot):
    # The documented 2026 calendar has no weekday closure after October 7.
    last = date.fromisoformat(snapshot["calendar"][-1])
    if date(2026,10,8) <= last < date(2026,12,31) and len(snapshot["calendar"])<800:
        while last < date(2026,12,31) and len(snapshot["calendar"])<800:
            last += timedelta(days=1)
            if last.weekday()<5:
                snapshot["calendar"].append(last.isoformat())
        snapshot["calendar_source"] = (snapshot["calendar_source"][:470] +
            "；后续 2026 年交易日按上交所休市通知 " + SSE_2026_NOTICE)


def label(value, maximum=200):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum or len(value) > maximum:
        raise ValueError("标题或来源说明为空或过长")
    return value


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("叙事、正文或证据编号不合法")
    return value


def source_url(value):
    if not isinstance(value, str) or len(value) > 1500 or "\\" in value or any(ord(c) < 32 for c in value):
        raise ValueError("来源网址不合法")
    parts = urlsplit(value)
    if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username is not None:
        raise ValueError("来源网址须为公开 HTTP 或 HTTPS 地址")
    return value


def price_result(snapshot, start_day, end_day, *, start_field):
    """Return the ETF-minus-benchmark price return and the four input prices."""
    empty = (None,None,None,None)
    left = snapshot["bars"].get(start_day, empty)
    right = snapshot["bars"].get(end_day, empty)
    values = [left[start_field],right[1],left[start_field+2],right[3]]
    if None in values:
        return None, values
    return 100*(values[1]/values[0]-values[3]/values[2]), values


def validate(snapshot):
    if not isinstance(snapshot, dict) or snapshot.get("schema") != SCHEMA:
        raise ValueError("请选择符合 etf-forecast-replay-v1 的复核快照")
    if len(pack(snapshot).encode()) > MAX_BYTES:
        raise ValueError("复核快照超出本地导入大小上限")
    label(snapshot["title"])
    if "asset_name" in snapshot:
        label(snapshot["asset_name"],120)
    if "detail_only" in snapshot and snapshot["detail_only"] is not True:
        raise ValueError("实验明细标记无效")
    if "rolling_calendar" in snapshot and snapshot["rolling_calendar"] is not True:
        raise ValueError("滚动实验的日历标记无效")
    if "replay_defaults" in snapshot:
        options = snapshot["replay_defaults"]
        if not isinstance(options,dict) or set(options)!={"scope","layout","offset","penalty"}:
            raise ValueError("请提供完整的回放设置")
        check_replay_settings(**options)
    if "standard_replay" in snapshot and (
        snapshot["standard_replay"] is not True
        or snapshot.get("replay_defaults") != STANDARD_SETTINGS
        or snapshot["benchmark"] != CSI300 or snapshot.get("benchmark_type") != "index"
    ):
        raise ValueError("通用实验须使用沪深 300 价格指数及固定的五日评分设置")
    label(snapshot["collection"], 1200)
    as_of = instant(snapshot["as_of"])
    policy = snapshot["timing"]
    if policy not in ("public_history", "recorded_review"):
        raise ValueError("请选择历史公开或实际复核时点")
    asset, benchmark = snapshot["asset"], snapshot["benchmark"]
    if any(not isinstance(x,str) or not SYMBOL.fullmatch(x) for x in (asset,benchmark)) or asset==benchmark:
        raise ValueError("请提供有效的沪深 ETF 代码，并为相对收益选用不同的基准")
    if snapshot.get("benchmark_type","etf") not in ("etf","index"):
        raise ValueError("相对收益的基准须标明是 ETF 或指数")
    if snapshot["price_basis"] not in ("unadjusted_price", "adjusted_price"):
        raise ValueError("请注明不复权或统一复权价格")
    calendar, days = snapshot["calendar"], snapshot["days"]
    if not isinstance(calendar, list) or not 9 <= len(calendar) <= 800:
        raise ValueError("请提供有出处的交易日历")
    label(snapshot["calendar_source"], 600)
    if any(session_day(d) != d for d in calendar) or sorted(set(calendar)) != calendar:
        raise ValueError("交易日历须递增且无重复")
    if not isinstance(days, list) or not 1 <= len(days) <= 730:
        raise ValueError("请提供要回放的正文归组日期")
    if any(session_day(d) != d for d in days) or sorted(set(days)) != days:
        raise ValueError("归组日须递增且无重复")
    if days[0] not in calendar or days[-1] not in calendar:
        raise ValueError("归组日期不在交易日历内")
    first, last = calendar.index(days[0]), calendar.index(days[-1])
    if first < 1 or last + HORIZON + 1 >= len(calendar) or calendar[first:last+1] != days:
        raise ValueError("请保留连续归组日、前一交易日及最后标签的完整窗口")
    if moment(days[-1], 0) > as_of:
        raise ValueError("归组日不得晚于快照日期")
    bars = snapshot["bars"]
    if not isinstance(bars, dict) or any(d not in calendar for d in bars):
        raise ValueError("行情日期须来自所附交易日历")
    label(snapshot["price_source"], 600)
    for bar in bars.values():
        if not isinstance(bar, list) or len(bar) != 4 or any(
            v is not None and (type(v) not in (float, int) or not math.isfinite(v) or v <= 0)
            for v in bar
        ):
            raise ValueError("每组行情须按目标 ETF、基准的顺序提供开盘和收盘，缺值用 null")
    for day, bar in bars.items():
        if any(v is not None for v in bar) and moment(day, 9, 30) > as_of:
            raise ValueError("行情不能早于开盘入账")
        if any(v is not None for v in bar[1::2]) and moment(day, 15) > as_of:
            raise ValueError("未收盘的行情不能当作收盘价")
    topics = snapshot["topics"]
    if not isinstance(topics, list) or not 1 <= len(topics) <= 8:
        raise ValueError("一个快照可包含 1 至 8 条叙事")
    calendar_days = set(days)
    topic_ids = set()
    evidence = snapshot.get("events", {})
    if not isinstance(evidence, dict) or len(evidence) > 1000:
        raise ValueError("经营证据列表不合法")
    for key, event in evidence.items():
        identifier(key)
        label(event["title"], 400)
        source_url(event["url"])
        instant(event["visible_by"])
        if "direction" in event:
            direction = event["direction"]
            if (not isinstance(direction, dict) or set(direction) != {"channel","sign","reason"}
                    or direction["channel"] not in EVIDENCE_CHANNELS or type(direction["sign"]) is not int
                    or direction["sign"] not in (-1,1)):
                raise ValueError("经营证据须注明方向及其依据")
            label(direction["reason"], 500)
    for topic in topics:
        topic_id = identifier(topic["id"])
        if topic_id in topic_ids:
            raise ValueError("叙事编号重复")
        topic_ids.add(topic_id)
        label(topic["title"])
        label(topic["definition"], 1800)
        label(topic["review_rule"], 2400)
        label(topic["sampling_rule"], 2400)
        if "source_config" in topic:
            validate_source_config(topic["source_config"])
        if "term_groups" in topic:
            groups = topic["term_groups"]
            if not isinstance(groups,list) or not 1 <= len(groups) <= 4:
                raise ValueError("主题召回词组不合法")
            for group in groups:
                if not isinstance(group,list) or not 1 <= len(group) <= 12:
                    raise ValueError("主题召回词组不合法")
                for term in group:
                    label(term,120)
        plans = topic.get("search_queries", [])
        if not isinstance(plans, list) or len(plans) > 60:
            raise ValueError("检索式列表不合法")
        for query in plans:
            label(query, 350)
        receipts = topic.get("coverage", {})
        if not isinstance(receipts, dict) or any(d not in calendar_days for d in receipts):
            raise ValueError("采集回执须对应样本内日期")
        for receipt in receipts.values():
            if not isinstance(receipt, dict) or receipt["status"] not in ("complete", "partial", "failed"):
                raise ValueError("请注明采集完成、部分完成或失败")
            label(receipt["receipt"], 500)
            if instant(receipt["recorded_at"]) > as_of:
                raise ValueError("采集回执晚于快照")
            queries = receipt.get("queries", [])
            if not isinstance(queries,list) or len(queries) > 60:
                raise ValueError("实际检索回执过多")
            query_ids = set()
            for query in queries:
                key = identifier(query["query_id"])
                label(query["query"], 400)
                label(query["result_boundary"], 400)
                count = query["returned_count"]
                if key in query_ids or type(count) is not int or not 0 <= count <= 10000:
                    raise ValueError("检索回执编号重复或返回数不合法")
                query_ids.add(key)
        features = topic.get("features", {})
        if not isinstance(features, dict) or len(features) > 8:
            raise ValueError("自定义特征过多")
        if snapshot.get("standard_replay") and (features or evidence):
            raise ValueError("通用实验只使用行情和相关报道占比")
        for key, model in features.items():
            identifier(key)
            if key in ("zero", "market", "tn"):
                raise ValueError("自定义模型不能占用基准名称")
            label(model["title"])
            if model["kind"] == "quote_changes":
                columns = model["series"]
                if not isinstance(columns, list) or not 1 <= len(columns) <= 4:
                    raise ValueError("请为价格模型提供一至四列独立报价")
                first_freeze = min(as_of, moment(calendar[first+1],21))
                for series in columns:
                    label(series["label"], 120)
                    lookback, quotes = series["lookback"], series["quotes"]
                    if (type(lookback) is not int or not 1 <= lookback <= 30
                            or not isinstance(quotes, list) or not lookback < len(quotes) <= 800):
                        raise ValueError("价格比较间隔或报价数量不合法")
                    stamps = []
                    for quote in quotes:
                        stamp = instant(quote["visible_by"])
                        if stamp > as_of or session_day(quote["day"]) > stamp.date().isoformat():
                            raise ValueError("报价时间须对应已公布的观察值")
                        price = quote["price"]
                        if type(price) not in (int,float) or not math.isfinite(price) or price <= 0:
                            raise ValueError("报价须是大于零的有限数值")
                        source_url(quote["url"])
                        stamps.append(stamp)
                    days_ordered = [quote["day"] for quote in quotes]
                    if sorted(set(stamps)) != stamps or sorted(set(days_ordered)) != days_ordered:
                        raise ValueError("同列报价须按观察日和公开时间递增且无重复")
                    if sum(stamp < first_freeze for stamp in stamps) <= lookback:
                        raise ValueError("第一个归组日冻结前缺少可比较的报价")
                continue
            if model["pool"] not in ("base", "all") or model["kind"] not in (VERIFIED_FEATURES | {"tags"}):
                raise ValueError("未知特征口径")
            if model["kind"] == "tags":
                if not isinstance(model["columns"], list) or not 1 <= len(model["columns"]) <= 4:
                    raise ValueError("自定义模型最多四列")
                for column in model["columns"]:
                    if not isinstance(column, dict) or not 1 <= len(column) <= 8:
                        raise ValueError("正文标记与权重不合法")
                    for tag, weight in column.items():
                        label(tag, 40)
                        if type(weight) is not int or weight not in (-1, 1):
                            raise ValueError("标签权重须是 1 或 -1")
        docs = topic["documents"]
        if not isinstance(docs, list) or len(docs) > 5000:
            raise ValueError("叙事正文台账过大")
        ids = set()
        for doc in docs:
            key = identifier(doc["id"])
            if key in ids or doc["day"] not in calendar_days:
                raise ValueError("正文编号重复或归组日不在范围内")
            ids.add(key)
            label(doc["title"], 450)
            label(doc["publisher"], 150)
            label(doc["reason"], 1200)
            source_url(doc["url"])
            if doc["status"] not in ("included", "excluded", "pending", "duplicate"):
                raise ValueError("请注明正文纳入、排除、待证或重复")
            if doc["pool"] not in ("base", "extra") or type(doc["target"]) is not bool:
                raise ValueError("正文语料池或 T 标签不合法")
            stamp = doc.get("visible_by")
            if stamp is not None and instant(stamp) > as_of:
                raise ValueError("正文最晚可见时点晚于快照")
            if doc.get("reviewed_at") is not None and instant(doc["reviewed_at"]) > as_of:
                raise ValueError("复核时点晚于快照")
            if doc["status"] == "included" and (stamp is None or
                    policy == "recorded_review" and doc.get("reviewed_at") is None):
                raise ValueError("纳入正文缺可见时点或实际复核时点")
            if doc["status"] == "included" and policy == "recorded_review" and instant(doc["reviewed_at"]) < instant(stamp):
                raise ValueError("实际复核不能早于正文可见时点")
            tags, matched = doc.get("tags", []), doc.get("events", [])
            if not isinstance(tags, list) or len(tags) > 20 or not isinstance(matched, list) or len(matched) > 20:
                raise ValueError("正文标签或经营事件不合法")
            for tag in tags:
                label(tag, 40)
            if len(set(tags)) != len(tags) or any(not isinstance(k, str) or k not in evidence for k in matched) or len(set(matched)) != len(matched):
                raise ValueError("正文标签重复或关联了不存在的经营证据")
            if (any(model["kind"] == "verified_direction" for model in features.values())
                    and any("direction" not in evidence[k] for k in matched)):
                raise ValueError("方向模型所用的经营证据缺少方向编码")
            if doc.get("original_key") is not None:
                label(doc["original_key"], 300)
            if doc.get("published_at") is not None and instant(doc["published_at"]).date().isoformat() != doc["day"]:
                raise ValueError("正文归组日须与北京时间首发日一致")
    return snapshot


def metrics(pairs):
    if not pairs:
        return None
    errors = [p-y for p,y in pairs]
    return {"rmse": math.sqrt(math.fsum(e*e for e in errors)/len(errors)),
            "mae": math.fsum(abs(e) for e in errors)/len(errors),
            "direction_hits": sum((p > 0)-(p < 0) == (y > 0)-(y < 0) for p,y in pairs)}


def ridge(x, y, target, penalty):
    """Small positive-definite ridge system, using only training moments."""
    size = len(target)
    center = [math.fsum(col)/len(y) for col in zip(*x)]
    scale = [math.sqrt(math.fsum((v-m)**2 for v in col)/len(y)) for col,m in zip(zip(*x),center)]

    def standardize(row):
        return [(v-m)/s if s >= 1e-12 else 0.0 for v,m,s in zip(row,center,scale)]

    z = [standardize(row) for row in x]
    y_mean = math.fsum(y)/len(y)
    system = [[math.fsum(row[i]*row[j] for row in z) + (penalty if i == j else 0.0)
               for j in range(size)] + [math.fsum(row[i]*(v-y_mean) for row,v in zip(z,y))]
              for i in range(size)]
    for i in range(size):
        pivot = system[i][i]
        for j in range(i+1,size):
            factor = system[j][i]/pivot
            for k in range(i+1,size+1):
                system[j][k] -= factor*system[i][k]
    slopes = [0.0]*size
    for i in reversed(range(size)):
        slopes[i] = (system[i][-1] - math.fsum(system[i][j]*slopes[j] for j in range(i+1,size)))/system[i][i]
    return y_mean + math.fsum(x*b for x,b in zip(standardize(target),slopes))


def sample_rows(topic, snapshot, freezes):
    groups = defaultdict(list)
    evidence = snapshot.get("events", {})
    as_of = instant(snapshot["as_of"])
    recorded = snapshot["timing"] == "recorded_review"
    features = topic.get("features", {})
    for doc in topic["documents"]:
        groups[doc["day"]].append(doc)
    rows = {}
    seen_events = {key: set() for key, model in features.items() if model["kind"] in VERIFIED_FEATURES}
    seen_originals = set()
    for day, freeze in freezes.items():
        cutoff = min(freeze, as_of)
        group = groups[day]
        usable, late, duplicates = [], 0, 0
        receipt = topic.get("coverage", {}).get(day)
        coverage_ok = not recorded or (receipt is not None and receipt["status"] == "complete"
                                       and instant(receipt["recorded_at"]) < cutoff)
        if coverage_ok:
            for doc in sorted(group, key=lambda d: (d["pool"] != "base",
                              instant(d["visible_by"]) if d.get("visible_by") else as_of, d["id"])):
                if doc["status"] != "included":
                    continue
                if instant(doc["visible_by"]) >= cutoff or recorded and instant(doc["reviewed_at"]) >= cutoff:
                    late += 1
                    continue
                identities = [("url", doc["url"])]
                if doc.get("original_key"):
                    identities.append(("original", doc["original_key"]))
                if seen_originals.intersection(identities):
                    duplicates += 1
                    continue
                seen_originals.update(identities)
                usable.append(doc)
        base = [d for d in usable if d["pool"] == "base"]
        total = len(base)
        target = sum(d["target"] for d in base)
        values, hits, quote_inputs = {}, {}, {}
        if total:
            values["tn"] = [target/total]
        for key, model in features.items():
            if not total:
                continue
            if model["kind"] == "quote_changes":
                inputs = []
                for series in model["series"]:
                    visible = [q for q in series["quotes"] if instant(q["visible_by"]) < cutoff]
                    if len(visible) <= series["lookback"]:
                        break
                    latest, prior = visible[-1], visible[-1-series["lookback"]]
                    inputs.append({"label":series["label"],"latest":latest,"prior":prior,
                                   "change":100*(latest["price"]/prior["price"]-1)})
                if len(inputs) == len(model["series"]):
                    quote_inputs[key] = inputs
                    values[key] = [item["change"] for item in inputs]
                continue
            pool = base if model["pool"] == "base" else usable
            if model["kind"] == "tags":
                values[key] = [sum(weights.get(tag,0) for doc in pool for tag in doc.get("tags", []))/len(pool)
                               for weights in model["columns"]]
            else:
                seen = seen_events[key]
                hits[key] = []
                for doc in pool:
                    new = [k for k in doc.get("events", []) if k not in seen and instant(evidence[k]["visible_by"]) < cutoff]
                    if new:
                        seen.update(new)
                        hits[key].append({"id": doc["id"], "events": new})
                if model["kind"] == "verified_direction":
                    signed_counts = dict.fromkeys(EVIDENCE_CHANNELS, 0)
                    for hit in hits[key]:
                        article = dict.fromkeys(EVIDENCE_CHANNELS, 0)
                        for event_id in hit["events"]:
                            direction = evidence[event_id]["direction"]
                            article[direction["channel"]] += direction["sign"]
                        for channel, net in article.items():
                            signed_counts[channel] += (net > 0) - (net < 0)
                    values[key] = [count/len(pool) for count in signed_counts.values()]
                else:
                    values[key] = [len(hits[key])/len(pool)]
        rows[day] = {"n": total, "t": target, "extra": len(usable)-total, "late": late,
                     "pending": sum(d["status"]=="pending" for d in group), "duplicates": duplicates,
                     "coverage": receipt["status"] if receipt else "unrecorded", "coverage_ok": bool(coverage_ok),
                     "reviewed": len(group), "values": values, "event_matches": hits,
                     "included": [d["id"] for d in usable]}
        if quote_inputs:
            rows[day]["quote_inputs"] = quote_inputs
    return rows


def check_replay_settings(*, scope, layout, offset, penalty):
    if (scope not in ("common", "selected") or layout not in ("score_only","both")
            or type(offset) is not int or not 0 <= offset < HORIZON or type(penalty) is not int or penalty not in (1,3)):
        raise ValueError("滚动窗口或岭回归参数不合法")


def replay_options(snapshot, settings):
    options = {**snapshot.get("replay_defaults",{}),**settings}
    if snapshot.get("standard_replay") and options != STANDARD_SETTINGS:
        raise ValueError("通用实验使用固定评分设置")
    return options


def standardize_snapshot(snapshot, name):
    topics = snapshot["topics"]
    topic_name = f" · {topics[0]['title']}" if len(topics)==1 else ""
    snapshot.update(
        standard_replay=True, replay_defaults=dict(STANDARD_SETTINGS),
        title=f"{name}（{snapshot['asset'][:6]}）· 通用五日预测{topic_name}"[:200],
        collection="统一比较零收益差、仅行情、行情加相关报道占比。报道按所选主题复核。")
    snapshot["events"] = {}
    for topic in topics:
        if topic.pop("features",None):
            topic["review_rule"] = ("沿用原实验逐篇复核的入池和命中判定。报道占比等于当天命中正文数除以合格正文数。"
                                    "逐篇复核依据见正文记录。")
        for doc in topic["documents"]:
            doc.pop("events",None)
            doc.pop("tags",None)
    return snapshot


def replay(snapshot, topic_id, *, scope="common", layout="score_only", offset=0, penalty=1):
    check_replay_settings(scope=scope,layout=layout,offset=offset,penalty=penalty)
    days, calendar = snapshot["days"], snapshot["calendar"]
    topics = {t["id"]:t for t in snapshot["topics"]}
    if topic_id not in topics:
        raise ValueError("请选择快照中的叙事")
    topic = topics[topic_id]
    selected = topics if scope == "common" else {topic_id:topic}
    i = calendar.index(days[0])
    as_of = instant(snapshot["as_of"])
    freezes = {d:moment(calendar[j+1],21) for j,d in enumerate(days,i)}
    groups = {key:sample_rows(t,snapshot,freezes) for key,t in selected.items()}
    rows = {}
    for j,d in enumerate(days,i):
        freeze = freezes[d]
        entry, exit_day = calendar[j+2], calendar[j+HORIZON+1]
        maturity = moment(exit_day,15)
        market,_ = price_result(snapshot,calendar[j-1],d,start_field=1)
        actual = price_result(snapshot,entry,exit_day,start_field=0)[0] if maturity<=as_of else None
        sample = groups[topic_id][d]
        missing = [key for key,group in groups.items() if not group[d]["n"]]
        data = {"market":[market], **sample["values"]}
        settlement = ("pending_maturity" if maturity > as_of else "outcome_missing" if actual is None else "settled")
        status = ("not_frozen" if freeze > as_of else "sample_missing" if missing else "market_missing" if market is None
                  else settlement)
        rows[d] = {"day":d,"freeze":freeze.isoformat(),"entry":entry,"exit":exit_day,
                   "window":calendar[j+2:j+HORIZON+2],"state":status,"settlement":settlement,"market":market,"actual":actual,
                   "missing_topics":missing,"sample":sample,"data":data}
    model_labels = {"zero":"零收益","market":"仅行情","tn":"行情 + 原 T/N",
                    **{key:model["title"] for key,model in topic.get("features", {}).items()}}
    models = list(model_labels)
    scoring = days[offset::HORIZON]
    training = scoring if layout == "both" else days
    folds = []
    errors = defaultdict(list)
    for d in scoring:
        row = rows[d]
        train = [t for t in training if t < d and rows[t]["state"] == "settled"
                 and rows[t]["exit"] <= row["freeze"][:10]]
        status = row["state"]
        prediction = None
        if status in ("settled", "pending_maturity", "outcome_missing"):
            if len(train) < MIN_TRAIN:
                if status == "settled":
                    status = "insufficient_training"
            else:
                prediction = {"zero":0.0}
                y = [rows[t]["actual"] for t in train]
                for model in models[1:]:
                    keys = ["market"] if model == "market" else ["market",model]
                    x = [[v for key in keys for v in rows[t]["data"][key]] for t in train]
                    target = [v for key in keys for v in row["data"][key]]
                    prediction[model] = ridge(x,y,target,penalty)
                if status == "settled":
                    status = "scored"
                    for model,predicted in prediction.items():
                        errors[model].append((predicted,row["actual"]))
        folds.append({"day":d,"state":status,"training":train,"predictions":prediction})
    return {"topic_id":topic_id,"topic_title":topic["title"],"scope":scope,"layout":layout,
            "offset":offset,"penalty":penalty,"model_labels":model_labels,"rows":list(rows.values()),"folds":folds,
            "metrics":{key:metrics(errors[key]) for key in models},
            "definition":topic["definition"],"sampling_rule":topic["sampling_rule"],"review_rule":topic["review_rule"],
            "search_queries":topic.get("search_queries",[]),"coverage":topic.get("coverage",{}),
            "documents":topic["documents"],"events":snapshot.get("events",{}),
            "price_source":snapshot["price_source"],"calendar_source":snapshot["calendar_source"]}


class ForecastReplay:
    def __init__(self, root, path, *, built_in=True):
        self.path = Path(path)
        self.source = Path(root)/"config/forecast_replay_20261113.json" if built_in else None
        self.index_source = self.source.with_name("forecast_replay_csi300.json") if self.source else None

    def _builtin(self):
        return self._read_builtin(self.source)

    def _read_builtin(self,path):
        if path is None or not path.is_file():
            return None
        with path.open("rb") as handle:
            raw = handle.read(MAX_BYTES+1)
        if len(raw) > MAX_BYTES:
            raise ValueError("历史回放底稿超出大小上限")
        return self._encode(json.loads(raw))

    def _standard_builtin(self,index):
        if index is None or index[2]["benchmark"] != CSI300 or index[2].get("benchmark_type") != "index":
            return None
        snapshot = json.loads(index[1])
        return self._encode(standardize_snapshot(snapshot,snapshot.get("asset_name") or "芯片 ETF"))

    def home_comparison(self):
        path = self.source.with_name("forecast_home_comparison.json") if self.source else None
        if not path or not path.is_file():
            return {}
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
            ids = config["experiment_ids"]
            if (all(isinstance(config[key],str) for key in ("day","topic_id","title")) and
                    isinstance(ids,list) and len(ids)==2 and
                    all(isinstance(id,str) and re.fullmatch(r"[0-9a-f]{64}",id) for id in ids)):
                return config
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return {}

    @staticmethod
    def _encode(snapshot):
        try:
            snapshot = validate(snapshot)
        except (KeyError, AttributeError, TypeError, OverflowError, RecursionError):
            raise ValueError("复核快照的字段不完整或类型不正确") from None
        payload = pack(snapshot)
        return sha256(payload.encode()).hexdigest(), payload, snapshot

    @staticmethod
    def _summary(id, snapshot):
        return {"id":id,"title":snapshot["title"],"as_of":snapshot["as_of"],"start":snapshot["days"][0],
                "end":snapshot["days"][-1],"asset":snapshot["asset"],"benchmark":snapshot["benchmark"],
                "benchmark_type":snapshot.get("benchmark_type","etf"),
                "timing":snapshot["timing"],"price_basis":snapshot["price_basis"],"collection":snapshot["collection"],
                **({"asset_name":snapshot["asset_name"]} if "asset_name" in snapshot else {}),
                **({"detail_only":True} if snapshot.get("detail_only") else {}),
                **({"rolling_calendar":True} if snapshot.get("rolling_calendar") else {}),
                **({"standard_replay":True} if snapshot.get("standard_replay") else {}),
                **({"replay_defaults":snapshot["replay_defaults"]} if "replay_defaults" in snapshot else {}),
                "topics":[{"id":t["id"],"title":t["title"],"document_count":len(t["documents"]),
                           **({k:t[k] for k in ("source_config","search_queries") if k in t})} for t in snapshot["topics"]]}

    def listing(self):
        index = self._read_builtin(self.index_source)
        standard = self._standard_builtin(index)
        builtins = [entry for entry in (self._builtin(),index,standard) if entry]
        items = [self._summary(id,snapshot) for id,_,snapshot in builtins]
        builtin_ids = {item["id"] for item in items}
        default_id = index[0] if index and index[2]["benchmark"]==CSI300 else None
        if self.path.is_file():
            with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                pins = self.home_comparison().get("experiment_ids",[])
                priority = "id IN (" + ",".join("?" for _ in pins) + ") DESC," if pins else ""
                for id, summary in db.execute(f"SELECT id,summary FROM snapshots ORDER BY {priority} rowid DESC LIMIT 100",pins):
                    if id not in builtin_ids:
                        items.append(json.loads(summary))
        return {"snapshots":items,**({"default_id":default_id} if default_id else {}),
                **({"standard_id":standard[0]} if standard else {})}

    def _load(self, id):
        if not isinstance(id,str) or not re.fullmatch(r"[0-9a-f]{64}",id):
            raise ValueError("请选择已保存的复核快照")
        builtin = self._builtin()
        if builtin and id == builtin[0]:
            return builtin[2]
        current = self._read_builtin(self.index_source)
        if current and id == current[0]:
            return current[2]
        standard = self._standard_builtin(current)
        if standard and id == standard[0]:
            return standard[2]
        if not self.path.is_file():
            raise ValueError("请选择已保存的复核快照")
        with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            row = db.execute("SELECT payload FROM snapshots WHERE id=?",(id,)).fetchone()
        if row is None or sha256(row[0].encode()).hexdigest() != id:
            raise ValueError("复核快照不存在或内容已变化")
        return json.loads(row[0])

    def export(self, id):
        return self._load(id)

    def draft(self, id, watch, scan_id, evidence):
        snapshot = self._load(id)
        snapshot["title"] = (watch["title"] + " · 复核底稿")[:200]
        snapshot["timing"] = "recorded_review"
        snapshot["collection"] = ("从叙事跟踪扫描 " + scan_id + " 提取候选，叙事定义版本 "
            + str(watch["revision"]) + "。沿用所选快照的行情及交易日历。"
            "请补各日实际检索回执、来源完整性和 T/N 复核时点。")
        topic = {"id":watch["id"],"title":watch["title"],"definition":watch["proposition"],
                 "sampling_rule":"当前跟踪召回词组："+ "、".join(" / ".join(g) for g in watch.get("term_groups",[]))
                     +"。待填写固定来源、检索式、候选范围与采集时间。",
                 "review_rule":"待填写入池 N、叙事命中 T、重复及证据规则。",
                 "coverage":{},"documents":[],"search_queries":[]}
        snapshot["topics"] = [topic]
        snapshot["events"] = {}
        cutoff = instant(snapshot["as_of"])
        omitted = 0
        for e in evidence:
            try:
                published = instant(e["published_at"])
                day = published.date().isoformat()
                available = max(published,instant(e["available_at"]))
                if day not in snapshot["days"] or e.get("chronology_status") == "publication_after_capture":
                    raise ValueError("归组不明确或不在行情范围")
                url = source_url(e["url"])
            except (KeyError,ValueError):
                omitted += 1
                continue
            if available > cutoff:
                available = None
            topic["documents"].append({"id":e["id"],"day":day,"title":e["title"][:450],
                "publisher":(e.get("source_name") or e.get("platform") or "待核来源")[:150],
                "url":url,"published_at":published.isoformat(),"visible_by":available.isoformat() if available else None,
                "original_key":e["body_hash"],"reviewed_at":None,"status":"pending","target":False,
                "pool":"base","reason":"待核正文、公开时点和 T/N。跟踪词命中仅供定位。"})
        return {"snapshot":snapshot,"candidates":len(topic["documents"]),"omitted":omitted}

    def start_topic(self,id,watch):
        snapshot = self.draft(id,watch,"主题定义",[])["snapshot"]
        topic = snapshot["topics"][0]
        groups = watch.get("term_groups",[])
        if groups:
            topic["term_groups"] = groups
            topic["search_queries"] = [" ".join(group[0] for group in groups)[:350]]
        topic["review_rule"] = "全文公开时点可核、去重，且实质讨论主题才计入样本。只有直接讨论这条主张的正文才计入相关报道。"
        name = snapshot.get("asset_name") or {"159995.SZ":"芯片 ETF","159852.SZ":"软件 ETF"}.get(snapshot["asset"],snapshot["asset"])
        return self.retarget(id,snapshot["asset"],topic["id"],name,snapshot=snapshot)

    def import_snapshot(self, snapshot):
        id,payload,value = self._encode(snapshot)
        summary = self._summary(id,value)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS snapshots(id TEXT PRIMARY KEY, summary TEXT NOT NULL, payload TEXT NOT NULL)")
            db.execute("""INSERT INTO snapshots VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET summary=excluded.summary
                          WHERE snapshots.payload=excluded.payload AND snapshots.summary<>excluded.summary""",
                       (id,pack(summary),payload))
        return summary

    def benchmark_template(self, id, asset, topic_id):
        """Reuse the benchmark leg and calendar in a blank ETF research template."""
        snapshot = self._load(id)
        if not isinstance(asset,str) or not SYMBOL.fullmatch(asset) or asset==snapshot["benchmark"]:
            raise ValueError("请填写与基准不同的沪深 ETF 代码，例如 159995.SZ")
        topic = next((t for t in snapshot["topics"] if t["id"]==topic_id),None)
        if topic is None:
            raise ValueError("请选择要用于新实验的新闻主题")
        snapshot["asset"] = asset
        snapshot.pop("asset_name",None)
        snapshot.pop("rolling_calendar",None)
        if not snapshot.get("standard_replay"):
            snapshot.pop("replay_defaults",None)
        snapshot["title"] = f"{asset} 相对 {snapshot['benchmark']} · {topic['title']}"[:200]
        snapshot["timing"] = "recorded_review"
        snapshot["collection"] = "请填写与新 ETF 有关的报道、来源和复核记录。本底稿仅保留所选主题的研究定义。"
        snapshot["price_source"] = ("基准行情沿用原资料：" + snapshot["price_source"])[:510] + "。请补充目标 ETF 同口径行情及出处。"
        snapshot["bars"] = {day:[None,None,*bar[2:]] for day,bar in snapshot["bars"].items()}
        topic["documents"] = []
        topic["coverage"] = {}
        topic["features"] = {key:feature for key,feature in topic.get("features",{}).items()
                             if feature["kind"] not in VERIFIED_FEATURES}
        snapshot["topics"] = [topic]
        snapshot["events"] = {}
        return validate(snapshot)

    def retarget(self,id,asset,topic_id,name,*,snapshot=None):
        if snapshot is None:
            snapshot = self._load(id)
        if not any(t["id"]==topic_id for t in snapshot["topics"]):
            raise ValueError("请选择要用于新实验的新闻主题")
        if not isinstance(asset,str) or not SYMBOL.fullmatch(asset) or asset==CSI300:
            raise ValueError("请选择沪深市场的一只 ETF")
        same_asset = asset==snapshot["asset"]
        same_benchmark = snapshot["benchmark"]==CSI300 and snapshot.get("benchmark_type")=="index"
        snapshot.update(asset=asset,benchmark=CSI300,benchmark_type="index")
        snapshot["bars"] = {day:(bar[:2] if same_asset else [None,None])+
                             (bar[2:] if same_benchmark else [None,None])
                             for day,bar in snapshot["bars"].items()}
        snapshot["asset_name"] = label(name,120)
        snapshot["price_source"] = ("沪深 300 价格指数（000300）采用公开指数点位，ETF 采用不复权行情。"
                                    "底稿中可沿用的行情及后续补价均保留原有来源，补价详见各日回执。")
        extend_2026_calendar(snapshot)
        snapshot["rolling_calendar"] = True
        return self.import_snapshot(standardize_snapshot(snapshot,name))

    def run(self, id, topic_id, **settings):
        identifier(topic_id)
        snapshot = self._load(id)
        options = replay_options(snapshot,settings)
        return {"snapshot":self._summary(id,snapshot),**replay(snapshot,topic_id,**options)}
