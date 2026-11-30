"""Bounded public ETF discovery and quote adapter, separate from frozen research data.

Tencent field mapping reviewed against a-stock-data §1.1 at commit
29b07d2e37005b9fd568bca1262f6e572b5f9407 (Apache-2.0).
This is a host-owned implementation; upstream Markdown is never executed. Only the
Sina ETF node establishes allowed instruments. A numerical prefix alone is not an
ETF listing. Raw snapshots remain private, and acquisition time is not quote time.
"""
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import threading
import time as walltime
import urllib.error
import urllib.request
from uuid import uuid4
from urllib.parse import urlencode

CN = timezone(timedelta(hours=8))
MAX_SYMBOLS = 8
MAX_UNIVERSE_BYTES = 4_000_000
MAX_QUOTE_BYTES = 128_000
TOOLKIT_COMMIT = "29b07d2e37005b9fd568bca1262f6e572b5f9407"
UNIVERSE_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/jsonp.php/"
    "IO.XSRV2.CallbackList['da_yPT46_Ll7K6WD']/Market_Center.getHQNodeDataSimple"
    "?page=1&num=5000&sort=symbol&asc=0&node=etf_hq_fund"
    "&%5Bobject%20HTMLDivElement%5D=qvvne"
)
QUOTE_BASE = "https://qt.gtimg.cn/q="
QUOTE_PROVIDER = "tencent_public_quote"
UNIVERSE_PROVIDER = "sina_etf_category_node"
DAILY_EM = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
DAILY_TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
CSI300 = "000300.SH"


def aware(value):
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(parsed, datetime) or parsed.tzinfo is None:
        raise ValueError("An aware timestamp is required")
    return parsed.astimezone(CN)


def continuous_session(value):
    """Weekday continuous-session gate; not a verified exchange holiday calendar."""
    current = aware(value)
    tod = current.time().replace(tzinfo=None)
    return current.weekday() < 5 and (
        time(9, 30) <= tod < time(11, 30) or time(13) <= tod < time(15)
    )


def finite(value, *, positive=False, nullable=False):
    if value is None or value == "":
        if nullable:
            return None
        raise ValueError("Missing numerical quote field")
    try:
        number = float(value)
    except (ValueError, TypeError) as exc:
        raise ValueError("Invalid numerical quote field") from exc
    if not math.isfinite(number) or (positive and number <= 0):
        raise ValueError("Nonfinite or nonpositive quote field")
    return number


def normalize_universe(raw):
    """Strict JSONP data parsing without eval, scripts, prefix-based ETF guesses."""
    text = raw.decode("gb18030")
    match = re.fullmatch(
        r"\s*(?:/\*<script>location\.href='//sina\.com';</script>\*/\s*)?"
        r"IO\.XSRV2\.CallbackList\['da_yPT46_Ll7K6WD'\]\((\[.*\])\);?\s*",
        text, re.DOTALL,
    )
    if not match:
        raise ValueError("Unexpected ETF category JSONP shape")
    records = json.loads(match.group(1))
    if not records or len(records) > 5000:
        raise ValueError("Empty or excessive ETF category result")
    result, seen = [], set()
    for row in records:
        if not isinstance(row, dict):
            raise ValueError("ETF category row must be an object")
        prefixed, code, name = row.get("symbol"), row.get("code"), row.get("name")
        if not isinstance(prefixed, str) or not re.fullmatch(r"(?:sh|sz)\d{6}", prefixed):
            raise ValueError("Invalid ETF exchange or code")
        if prefixed[2:] != code or code in seen:
            raise ValueError("ETF identity mismatch or duplicate")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120 or any(ord(c) < 32 for c in name):
            raise ValueError("Invalid ETF name")
        exchange = prefixed[:2].upper()
        # Sanity check the listed ETF node, not a way to admit unknown codes.
        if not (exchange == "SH" and code.startswith("5") or exchange == "SZ" and code.startswith("1")):
            raise ValueError("Listed ETF exchange disagrees with ETF code family")
        seen.add(code)
        result.append({"symbol": f"{code}.{exchange}", "code": code,
                       "name": name.strip(), "exchange": exchange,
                       "listing_basis": "observed_sina_etf_category_node"})
    return sorted(result, key=lambda row: row["symbol"])


def normalize_quotes(raw, symbols, universe, acquired_at, freshness_seconds=120):
    acquired = aware(acquired_at)
    known = {row["symbol"]: row for row in universe}
    wanted = {symbol[-2:].lower() + symbol[:6]: symbol for symbol in symbols}
    seen, rows, rejected = set(), [], []
    digest = sha256(raw).hexdigest()
    text = raw.decode("gb18030")
    for line in text.strip().split(";"):
        line = line.strip()
        if not line:
            continue
        match = re.fullmatch(r'v_((?:sh|sz)\d{6})="([^"\r\n]*)"', line)
        if not match or match.group(1) not in wanted:
            rejected.append({"symbol": None, "reason": "unexpected_response_identity_or_shape"})
            continue
        key, payload = match.groups()
        symbol = wanted[key]
        if symbol in seen:
            # Never leave the first copy valid after conflicting duplicate data.
            rows = [row for row in rows if row["symbol"] != symbol]
            rejected.append({"symbol": symbol, "reason": "duplicate_quote_identity"})
            continue
        seen.add(symbol)
        values = payload.split("~")
        try:
            if len(values) < 62 or values[2] != symbol[:6]:
                raise ValueError("Quote identity or field count mismatch")
            if values[61] != "ETF":
                raise ValueError("Quote security type is not ETF")
            if values[1].strip() != known[symbol]["name"]:
                raise ValueError("Quote name differs from cached listed ETF name")
            last, previous = finite(values[3], positive=True), finite(values[4], positive=True)
            opening, high, low = [finite(values[i], positive=True, nullable=True) for i in (5, 33, 34)]
            if high is not None and low is not None and (high < low or not low - .001 <= last <= high + .001):
                raise ValueError("Quote price outside its observed daily range")
            reported = finite(values[32])
            computed = (last / previous - 1) * 100
            if abs(reported - computed) > .06:
                raise ValueError("Reported day change disagrees with last and previous close")
            volume = finite(values[6], nullable=True)
            amount_wan = finite(values[37], nullable=True)
            if volume is not None and volume < 0 or amount_wan is not None and amount_wan < 0:
                raise ValueError("Negative volume or turnover")
            quote_at = None
            if re.fullmatch(r"\d{14}", values[30]):
                try:
                    quote_at = datetime.strptime(values[30], "%Y%m%d%H%M%S").replace(tzinfo=CN)
                except ValueError:
                    pass
            age = (acquired - quote_at).total_seconds() if quote_at else None
            fresh = age is not None and -5 <= age <= freshness_seconds and quote_at.date() == acquired.date()
            eligible = bool(fresh and continuous_session(acquired) and continuous_session(quote_at)
                            and (amount_wan or 0) > 0 and (volume or 0) > 0)
            if quote_at is None:
                observation_status = "unknown_quote_time"
            elif age < -5:
                observation_status = "future_quote_time"
            elif not fresh:
                observation_status = "stale_quote"
            elif not continuous_session(acquired):
                observation_status = "outside_continuous_session"
            elif not eligible:
                observation_status = "no_current_trade_evidence"
            else:
                observation_status = "fresh_intraday_quote"
            rows.append({"symbol": symbol, "code": symbol[:6], "exchange": symbol[-2:],
                         "name": known[symbol]["name"], "last": last, "previous_close": previous,
                         "change_pct": reported, "change_pct_computed": computed,
                         "open": opening, "high": high, "low": low,
                         "quote_at": quote_at.isoformat(timespec="seconds") if quote_at else None,
                         "quote_time_raw": values[30],
                         "quote_time_basis": "provider_full_second_Assumed_Asia_Shanghai" if quote_at else "unknown",
                         "acquired_at": acquired.isoformat(timespec="seconds"), "age_seconds": age,
                         "volume_provider_raw": volume, "volume_unit": "provider_raw_unverified",
                         "volume_shares": None, "turnover_cny": amount_wan * 10000 if amount_wan is not None else None,
                         "turnover_provider_raw": amount_wan, "turnover_provider_unit": "CNY_10000",
                         "turnover_precision": "provider_rounded_wan_not_exact_yuan",
                         "provider": QUOTE_PROVIDER, "source_sha256": digest,
                         "source_url": "https://qt.gtimg.cn/q=" + key,
                         "observation_status": observation_status, "alert_eligible": eligible,
                         "freshness_seconds": freshness_seconds,
                         "session_basis": "weekday_continuous_hours_plus_same_day_provider_trade_not_holiday_calendar",
                         "corporate_actions_applied": False, "total_return_ready": False})
        except (ValueError, KeyError) as exc:
            rejected.append({"symbol": symbol, "reason": str(exc)})
    rejected_symbols = {row["symbol"] for row in rejected if row["symbol"]}
    rows = [row for row in rows if row["symbol"] not in rejected_symbols]
    found = {row["symbol"] for row in rows}
    for symbol in symbols:
        if symbol not in found and symbol not in rejected_symbols:
            rejected.append({"symbol": symbol, "reason": "missing_quote_response"})
    return sorted(rows, key=lambda row: symbols.index(row["symbol"])), rejected


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Provider redirect stopped")


class ETFLive:
    """Cached discovery/search; explicit discovery refresh and one request per quote batch."""
    def __init__(self, root, clock=None, transport=None):
        self.root = Path(root).resolve()
        self.private = self.root / ".private-social" / "etf-live"
        self.private.mkdir(parents=True, exist_ok=True)
        self.clock = clock or (lambda: datetime.now(CN))
        self.transport = transport
        self.lock = threading.RLock()

    def _now(self):
        return aware(self.clock()).isoformat(timespec="seconds")

    def _fetch(self, url, max_bytes):
        if self.transport:
            raw = self.transport(url, timeout=12, max_bytes=max_bytes)
            if not isinstance(raw, bytes) or len(raw) > max_bytes:
                raise ValueError("Transport returned invalid or excessive bytes")
            return raw
        # Public data use direct HTTPS. Never read account sessions, replace proxies,
        # disable certificate validation, follow redirects, or retry rejected calls.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                                       "Referer": "https://finance.sina.com.cn/"})
        with opener.open(request, timeout=12) as response:
            if response.status != 200:
                raise ValueError("Provider returned non-success status")
            chunks, total, started = [], 0, walltime.monotonic()
            while True:
                chunk = response.read(min(65536, max_bytes + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > max_bytes or walltime.monotonic() - started > 20:
                    raise ValueError("Provider response exceeded size or time bound")
            return b"".join(chunks)

    def _save_raw(self, raw):
        digest = sha256(raw).hexdigest()
        path = self.private / "raw" / (digest + ".bin")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Existing raw snapshot hash mismatch")
        if not path.exists():
            path.write_bytes(raw)
        return digest

    def _write_json(self, path, value):
        temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
        temporary.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False), encoding="utf-8")
        temporary.replace(path)

    def refresh_universe(self):
        with self.lock:
            raw = self._fetch(UNIVERSE_URL, MAX_UNIVERSE_BYTES)
            rows = normalize_universe(raw)
            acquired_at = self._now()
            digest = self._save_raw(raw)
            snapshot = {"provider": UNIVERSE_PROVIDER, "source_url": UNIVERSE_URL,
                        "source_sha256": digest, "acquired_at": acquired_at, "rows": rows,
                        "count": len(rows), "coverage": "observed_etf_node_single_result_not_regulator_registry",
                        "listing_complete_certified": False, "toolkit_commit": TOOLKIT_COMMIT}
            self._write_json(self.private / "universe.json", snapshot)
            return {**snapshot, "cached": False, "source_requests": 1}

    def universe(self):
        with self.lock:
            path = self.private / "universe.json"
            if not path.exists():
                return {"rows": [], "count": 0, "status": "universe_not_loaded",
                        "cached": True, "source_requests": 0}
            snapshot = json.loads(path.read_text(encoding="utf-8"))
            digest = snapshot.get("source_sha256", "")
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("Invalid ETF universe snapshot hash")
            raw = (self.private / "raw" / (digest + ".bin")).read_bytes()
            if sha256(raw).hexdigest() != digest or normalize_universe(raw) != snapshot.get("rows"):
                raise ValueError("ETF universe original or rows changed")
            aware(snapshot["acquired_at"])
            if snapshot.get("provider") != UNIVERSE_PROVIDER or snapshot.get("source_url") != UNIVERSE_URL:
                raise ValueError("ETF universe provenance mismatch")
            return {**snapshot, "cached": True, "source_requests": 0, "status": "ok"}

    def search(self, query="", limit=30):
        if not isinstance(query, str) or len(query) > 80 or not isinstance(limit, int) or not 1 <= limit <= 50:
            raise ValueError("Invalid ETF search")
        snapshot = self.universe()
        term = query.strip().casefold()
        matched = [row for row in snapshot["rows"] if not term or term in row["name"].casefold() or term in row["symbol"].casefold()]
        return {"rows": matched[:limit], "matched_count": len(matched), "truncated": len(matched) > limit,
                "count": snapshot.get("count", 0), "acquired_at": snapshot.get("acquired_at"),
                "provider": snapshot.get("provider"), "cached": True, "source_requests": 0}

    def validate_symbols(self, symbols):
        if not isinstance(symbols, (list, tuple)) or not 1 <= len(symbols) <= MAX_SYMBOLS:
            raise ValueError("Choose one to eight listed ETFs")
        known = {row["symbol"]: row for row in self.universe()["rows"]}
        by_code = {row["code"]: row["symbol"] for row in known.values()}
        result = []
        for raw in symbols:
            if not isinstance(raw, str) or not re.fullmatch(r"\d{6}(?:\.(?:SH|SZ))?", raw):
                raise ValueError("Invalid ETF symbol syntax")
            symbol = by_code.get(raw) if "." not in raw else raw
            if symbol not in known or symbol in result:
                raise ValueError("ETF must be unique and observed in the cached ETF list")
            result.append(symbol)
        return result

    def daily(self, symbol, dates, *, index=False):
        """Read completed unadjusted ETF or CSI 300 index bars with provenance."""
        dates = sorted(set(dates))
        if not dates or len(dates) > 800 or any(
                not isinstance(day,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",day) for day in dates):
            raise ValueError("请选择有交易日历的行情范围")
        start, end = dates[0], dates[-1]
        if index and symbol != CSI300:
            raise ValueError("当前日线来源只支持沪深 300 价格指数")
        if not index and symbol != self.validate_symbols([symbol])[0]:
            raise ValueError("请使用目录中的 ETF 代码和交易所")
        code, exchange = symbol.split(".")
        market = int(exchange == "SH")
        ticker = exchange.lower() + code
        sources = (
            ("东方财富", DAILY_EM + "?" + urlencode({
                "secid": f"{market}.{code}", "klt": 101, "fqt": 0, "lmt": 800,
                "beg": start.replace("-", ""), "end": end.replace("-", ""),
                "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53,f54,f55",
            })),
            ("腾讯", DAILY_TENCENT + "?" + urlencode({"param": f"{ticker},day,{start},{end},800,none"})),
        )
        if index:
            sources = sources[1:]
        quotes, reports = {}, []
        for provider, url in sources:
            if len(quotes) == len(dates):
                break
            report = {"source": f"{symbol} {provider}", "status": "request_failed"}
            reports.append(report)
            try:
                raw = self._fetch(url, 512_000)
                report["proof"] = self._save_raw(raw)
                stamp = self._now()
                payload = json.loads(raw)
                if provider == "东方财富":
                    data = payload["data"]
                    if payload["rc"] != 0 or data["code"] != code or data["market"] != market:
                        raise ValueError("ETF daily response identity")
                    rows = (line.split(",") for line in data["klines"])
                else:
                    if payload["code"] != 0:
                        raise ValueError("ETF daily response status")
                    # Use only the plain day series, even if adjusted data is present.
                    rows = payload["data"][ticker].get("day", [])
                bars = {}
                for day, opening, close, high, low, *_ in rows:
                    if day not in dates or stamp < day + "T15:00:00":
                        continue
                    o, c, h, l = (finite(x, positive=True) for x in (opening, close, high, low))
                    if day in bars or not l <= min(o, c) <= max(o, c) <= h:
                        raise ValueError("Invalid daily ETF OHLC")
                    name = "沪深 300 价格指数日线" if index else "ETF 日线 · 不复权"
                    bars[day] = {"open": o, "close": c, "basis": "unadjusted_price",
                                 "source": f"{provider} {name}", "source_at": stamp,
                                 "proof": report["proof"]}
                if any((row["open"], row["close"]) != (quotes[day]["open"], quotes[day]["close"])
                       for day, row in bars.items() if day in quotes):
                    report["status"] = "price_conflict"
                    continue
                quotes.update({day: row for day, row in bars.items() if day not in quotes})
                report["status"] = "ok" if len(quotes) == len(dates) else "partial" if bars else "empty"
            except (OSError, KeyError, ValueError, TypeError) as exc:
                report["error_type"] = type(exc).__name__
        return quotes, reports

    def quotes(self, symbols):
        with self.lock:
            selected = self.validate_symbols(symbols)
            universe = self.universe()["rows"]
            url = QUOTE_BASE + ",".join(symbol[-2:].lower() + symbol[:6] for symbol in selected)
            started_at = self._now()
            try:
                raw = self._fetch(url, MAX_QUOTE_BYTES)
                acquired_at = self._now()
                digest = self._save_raw(raw)
                rows, rejected = normalize_quotes(raw, selected, universe, acquired_at)
                result = {"rows": rows, "rejected": rejected, "requested_symbols": selected,
                          "started_at": started_at, "acquired_at": acquired_at,
                          "provider": QUOTE_PROVIDER, "source_sha256": digest, "source_url": url,
                          "status": "ok" if len(rows) == len(selected) and not rejected else "partial" if rows else "unavailable",
                          "coverage": {"requested": len(selected), "received": len(rows), "alert_eligible": sum(row["alert_eligible"] for row in rows)},
                          "source_requests": 1, "retries": 0, "calendar_verified": False}
            except (OSError, ValueError, urllib.error.URLError) as exc:
                result = {"rows": [], "rejected": [{"symbol": symbol, "reason": "provider_request_failed"} for symbol in selected],
                          "requested_symbols": selected, "started_at": started_at, "acquired_at": self._now(),
                          "provider": QUOTE_PROVIDER, "status": "unavailable", "error_kind": type(exc).__name__,
                          "coverage": {"requested": len(selected), "received": 0, "alert_eligible": 0},
                          "source_requests": 1, "retries": 0, "calendar_verified": False}
            self._write_json(self.private / "quote-latest.json", result)
            return result
