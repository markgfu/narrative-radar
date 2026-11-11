"""Pinned AKShare acquisition. No automatic corpus promotion or return calculation."""
from dataclasses import asdict
from datetime import date, datetime, timezone, timedelta
from hashlib import sha256
import json
import math
import re

from backend.domain.schemas import MarketDaily, parse_aware

VERSION = "1.19.1"
SYMBOLS = ("159995.SZ", "510300.SH")
CN = timezone(timedelta(hours=8))


def now():
    return datetime.now(CN).isoformat(timespec="seconds")


def validate_window(symbol, start, end):
    if symbol not in SYMBOLS:
        raise ValueError("Only the frozen ETF observation pair is enabled")
    if date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError("Reversed date window")


def finite(value, nullable=False):
    if value is None or str(value).strip() in ("", "-", "nan", "NaT"):
        if nullable:
            return None
        raise ValueError("Missing required numerical observation")
    number = float(value)
    if not math.isfinite(number):
        if nullable and math.isnan(number):
            return None
        raise ValueError("Nonfinite numerical observation")
    return number


def normalize_market(rows, symbol, start, end, captured_at, provider):
    validate_window(symbol, start, end)
    parse_aware(captured_at)
    if provider not in ("em", "sina"):
        raise ValueError("Unknown provider")
    names = ({"date": "日期", "open": "开盘", "close": "收盘", "high": "最高",
              "low": "最低", "volume": "成交量", "amount": "成交额"} if provider == "em"
             else {key: key for key in ("date", "open", "close", "high", "low", "volume")})
    accepted, rejected, seen = [], [], set()
    for index, row in enumerate(rows):
        try:
            day = str(row[names["date"]])[:10]
            date.fromisoformat(day)
            if not start <= day <= end:
                continue
            if day in seen:
                raise ValueError("Duplicate daily observation")
            record = MarketDaily(
                symbol=symbol, date=day,
                open=finite(row[names["open"]]), close=finite(row[names["close"]]),
                high=finite(row[names["high"]]), low=finite(row[names["low"]]),
                volume_provider_raw=finite(row[names["volume"]]),
                amount_cny=finite(row.get(names["amount"]), True) if provider == "em" else None,
                retrieved_at=captured_at)
            item = asdict(record)
            item.update(source_id=f"akshare_{provider}_etf_daily", akshare_version=VERSION,
                        available_at=captured_at, availability_basis="first_capture_not_historical_availability",
                        volume_unit="provider_raw_unverified", returns_ready=False,
                        corporate_actions_applied=False)
            accepted.append(item)
            seen.add(day)
        except (ValueError, TypeError, KeyError) as exc:
            rejected.append({"row_index": index, "reason": str(exc)})
    return sorted(accepted, key=lambda item: item["date"]), rejected


def normalize_news(rows, keyword, captured_at):
    parse_aware(captured_at)
    result = []
    for row in rows:
        raw_time = row.get("发布时间")
        published_at = None
        try:
            # Only full provider timestamps qualify; no inferred year or midnight.
            if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", str(raw_time)):
                published_at = datetime.strptime(raw_time, "%Y-%m-%d %H:%M:%S").replace(tzinfo=CN).isoformat()
        except ValueError:
            pass
        serialized = json.dumps(row, sort_keys=True, ensure_ascii=False, allow_nan=False)
        result.append({"candidate_id": "aknews-" + sha256(serialized.encode()).hexdigest()[:20],
                       "keyword": keyword, "title": row.get("新闻标题"),
                       "search_excerpt": row.get("新闻内容"), "media_label": row.get("文章来源"),
                       "provider_link": row.get("新闻链接"),
                       "url_provenance": "reconstructed_by_akshare_not_observed_article_url",
                       "published_at": published_at, "provider_time_raw": raw_time,
                       "time_basis": "provider_full_second_assumed_Asia_Shanghai_not_page_verified" if published_at else "unknown",
                       "captured_at": captured_at, "available_at": captured_at,
                       "availability_basis": "first_capture",
                       "source_id": "akshare_em_keyword_search", "akshare_version": VERSION,
                       "body_complete": False, "quote_eligible": False,
                       "sampling": "keyword_default_rank_page1_size10_not_daily_panel",
                       "status": "candidate_requires_observed_url_and_body_fetch"})
    return result


def acquire(kind, provider, symbol, start, end, keyword):
    # Lazy dependency import keeps retrieval/Harness independent of pandas and AKShare.
    if kind == "market":
        validate_window(symbol, start, end)
    elif kind != "news" or provider != "em":
        raise ValueError("Unsupported acquisition kind/provider")
    import akshare as ak
    if ak.__version__ != VERSION:
        raise RuntimeError(f"AKShare version must be {VERSION}")
    started_at = now()
    if kind == "market" and provider == "em":
        function = "fund_etf_hist_em"
        frame = ak.fund_etf_hist_em(symbol=symbol[:6], period="daily",
                                   start_date=start.replace("-", ""), end_date=end.replace("-", ""), adjust="")
    elif kind == "market" and provider == "sina":
        function = "fund_etf_hist_sina"
        frame = ak.fund_etf_hist_sina(symbol=symbol[-2:].lower() + symbol[:6])
    elif kind == "news":
        function = "stock_news_em"
        frame = ak.stock_news_em(symbol=keyword)
    else:
        raise ValueError("Unknown provider")
    captured_at = now()
    # Preserve the SDK-returned frame, not a claim of original HTTP response capture.
    rows = json.loads(frame.to_json(orient="records", date_format="iso", force_ascii=False))
    if kind == "market":
        normalized, rejected = normalize_market(rows, symbol, start, end, captured_at, provider)
    else:
        normalized, rejected = normalize_news(rows, keyword, captured_at), []
    return {"function": function, "akshare_version": VERSION, "provider": provider,
            "started_at": started_at, "captured_at": captured_at,
            "raw_layer": "akshare_returned_dataframe_not_http_wire_snapshot",
            "provider_columns": list(frame.columns), "raw_rows": rows,
            "normalized": normalized, "rejected": rejected,
            "status": "partial" if rejected else "ok" if normalized else "empty"}
