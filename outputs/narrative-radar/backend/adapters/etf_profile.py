"""Explicit, bounded ETF background snapshots, separate from the narrative corpus.

Routes were inspected in AKShare 1.19.1 fund_overview_em and
fund_portfolio_hold_em. We do not execute the upstream SDK (its archive route has
no timeout), nor infer an ETF's sector from its short name. Provider disclosure
period, acquisition time and official evidence remain distinct.
"""
from datetime import datetime, timedelta, timezone, date
from hashlib import sha256
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
import threading
import time
import urllib.request
import urllib.error
from uuid import uuid4

from backend.adapters.etf_live import ETFLive

CN = timezone(timedelta(hours=8))
MAX_BYTES = 2_000_000
VERSION = "etf-profile-v14.1"
TOOLKIT_COMMIT = "29b07d2e37005b9fd568bca1262f6e572b5f9407"


class _Tables(HTMLParser):
    """Tolerates the provider's unclosed TD cells; never executes markup."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.table, self.row, self.cell = [], None, None, None
        self.headings, self.heading, self.all_text = [], None, []

    def _close_cell(self):
        if self.cell is not None and self.row is not None:
            self.row.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
        self.cell = None

    def _close_row(self):
        self._close_cell()
        if self.row and self.table is not None:
            self.table.append(self.row)
        self.row = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.table = []
        elif tag == "tr" and self.table is not None:
            self._close_row()
            self.row = []
        elif tag in ("th", "td") and self.row is not None:
            self._close_cell()
            self.cell = []
        elif tag == "h4":
            self.heading = []
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("th", "td"):
            self._close_cell()
        elif tag == "tr":
            self._close_row()
        elif tag == "table":
            self._close_row()
            if self.table is not None:
                self.tables.append(self.table)
            self.table = None
        elif tag == "h4" and self.heading is not None:
            self.headings.append("".join(self.heading))
            self.heading = None

    def handle_data(self, data):
        self.all_text.append(data)
        if self.cell is not None:
            self.cell.append(data)
        if self.heading is not None:
            self.heading.append(data)


def normalize_overview(raw, symbol, source_url, acquired_at, digest):
    if source_url != f"https://fundf10.eastmoney.com/jbgk_{symbol[:6]}.html":
        raise ValueError("Fund overview source identity mismatch")
    if datetime.fromisoformat(acquired_at).tzinfo is None:
        raise ValueError("Fund overview acquisition time must be aware")
    parser = _Tables()
    parser.feed(raw.decode("utf-8"))
    fields = {}
    for table in parser.tables:
        for row in table:
            if len(row) == 4:
                for key, value in zip(row[::2], row[1::2]):
                    if key in fields and fields[key] != value:
                        raise ValueError("Conflicting overview fields")
                    fields[key] = value
    if not re.fullmatch(re.escape(symbol[:6]) + r"(?:（主代码）|\(主代码\))?", fields.get("基金代码", "")):
        raise ValueError("Fund overview identity mismatch")
    if not fields.get("基金全称") or not fields.get("基金简称"):
        raise ValueError("Fund overview names missing")
    return {"fields": fields, "source_url": source_url, "source_sha256": digest,
            "acquired_at": acquired_at, "source_kind": "third_party_fund_archive",
            "provider": "eastmoney_fund_overview", "published_at": None,
            "body_complete": False, "status": "ok"}


def normalize_holdings(raw, symbol, source_url, acquired_at, digest):
    route = re.fullmatch(r"https://fundf10\.eastmoney\.com/FundArchivesDatas\.aspx\?type=jjcc&code=" + re.escape(symbol[:6]) + r"&topline=100&year=(\d{4})&month=", source_url)
    if not route or datetime.fromisoformat(acquired_at).tzinfo is None:
        raise ValueError("Fund holdings source identity or time mismatch")
    text = raw.decode("utf-8")
    match = re.search(r"\bcontent\s*:\s*(\"(?:[^\"\\]|\\.)*\")\s*,\s*arryear\s*:", text, re.DOTALL)
    if not match:
        raise ValueError("Unexpected fund archive JS data shape")
    content = json.loads(match.group(1))
    if not re.search(r"href=['\"]https?://fund\.eastmoney\.com/" + re.escape(symbol[:6]) + r"\.html['\"]", content):
        raise ValueError("Fund holdings body identity mismatch")
    parser = _Tables()
    parser.feed(content)
    if len(parser.tables) != len(parser.headings) or len(parser.tables) > 8:
        raise ValueError("Fund holdings sections and dates mismatch")
    rows, periods, rejected = [], [], []
    for heading, table in zip(parser.headings, parser.tables):
        found = re.search(r"截止至[：:]\s*(\d{4}-\d{2}-\d{2})", heading)
        if not found:
            rejected.append({"reason": "holdings_report_period_unknown"})
            continue
        period = found.group(1)
        date.fromisoformat(period)
        if period[:4] != route.group(1) or date.fromisoformat(period) > datetime.fromisoformat(acquired_at).date():
            rejected.append({"reason": "holdings_report_period_inconsistent_or_future"})
            continue
        if not table or "股票代码" not in table[0]:
            rejected.append({"period": period, "reason": "unsupported_holdings_table"})
            continue
        headers = [re.sub(r"\s+", "", x) for x in table[0]]
        code_col, name_col, weight_col = (headers.index(x) for x in ("股票代码", "股票名称", "占净值比例"))
        seen = set()
        for row in table[1:]:
            try:
                code, name, weight = row[code_col], row[name_col], row[weight_col]
                if not re.fullmatch(r"\d{6}", code) or not name or code in seen:
                    raise ValueError("Invalid or duplicate holding identity")
                if not re.fullmatch(r"\d+(?:\.\d+)?%", weight):
                    raise ValueError("Unknown NAV weight")
                value = float(weight[:-1])
                if not math.isfinite(value) or not 0 <= value <= 100:
                    raise ValueError("Invalid NAV weight")
                seen.add(code)
                rows.append({"name": name, "code": code, "weight_pct_nav": value,
                             "weight_precision": "provider_printed_percent_not_exact",
                             "period": period, "source_url": source_url, "source_sha256": digest,
                             "published_at": None, "available_at": acquired_at,
                             "source_kind": "third_party_reported_fund_holdings",
                             "current_daily_portfolio": False,
                             "index_constituent_verified": False})
            except (ValueError, IndexError) as exc:
                rejected.append({"period": period, "reason": str(exc)})
        periods.append(period)
    if len(rows) > 1000:
        raise ValueError("Excessive holdings rows")
    latest = max(periods) if periods else None
    return {"rows": [row for row in rows if row["period"] == latest],
            "all_returned_periods": sorted(set(periods)), "latest_returned_period": latest,
            "latest_ever_disclosure_verified": False, "rejected": rejected,
            "source_url": source_url, "source_sha256": digest, "acquired_at": acquired_at,
            "source_kind": "third_party_fund_archive", "provider": "eastmoney_fund_holdings",
            "status": "partial" if rejected else "ok" if rows else "empty_unknown"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class ETFProfile:
    def __init__(self, root, provider=None, clock=None, transport=None):
        self.root = Path(root).resolve()
        self.private = self.root / ".private-social" / "etf-onboarding-profile-v14"
        self.provider = provider or ETFLive(self.root)
        self.clock = clock or (lambda: datetime.now(CN))
        self.transport = transport
        self.lock = threading.RLock()

    def _now(self):
        value = self.clock()
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if value.tzinfo is None:
            raise ValueError("Profile acquisition requires aware time")
        return value.astimezone(CN).isoformat()

    def _fetch(self, url):
        if not re.fullmatch(r"https://fundf10\.eastmoney\.com/(?:jbgk_\d{6}\.html|FundArchivesDatas\.aspx\?type=jjcc&code=\d{6}&topline=100&year=\d{4}&month=)", url):
            raise ValueError("Profile source URL is not an allowed route")
        if self.transport:
            raw = self.transport(url, MAX_BYTES)
            if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
                raise ValueError("Invalid profile transport body")
            return raw
        started = time.monotonic()
        opener = urllib.request.build_opener(_NoRedirect())
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                                      "Accept": "text/html, application/javascript"})
        with opener.open(request, timeout=12) as response:
            chunks, total = [], 0
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES or time.monotonic() - started > 18:
                    raise ValueError("Profile response exceeded time or size bound")
                chunks.append(chunk)
            return b"".join(chunks)

    def _write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
        temp.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False), encoding="utf-8")
        temp.replace(path)

    def _raw(self, raw):
        digest = sha256(raw).hexdigest()
        path = self.private / "raw" / (digest + ".bin")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Profile original changed")
        if not path.exists():
            path.write_bytes(raw)
        return digest

    def _official(self, symbol):
        if symbol != "159995.SZ":
            return [], None
        work = self.root.parent.parent / "work"
        definitions = [
            ("chinaamc_159995_summary", "华夏国证半导体芯片ETF基金产品资料概要更新", "2026-05-29", "bfdc1c0f9a75c0a28b331cd69e4528404f01157deb9d1351255ab41a46346fb2", [1, 2]),
            ("chinaamc_159995_half", "华夏国证半导体芯片ETF2026年中期报告", "2026-08-31", "a935d5793c8bed00aeec0b563decd8aacdc852ed224e0b64f298ad20573551b1", [1, 4, 44, 45, 46]),
            ("cnindex_980017", "国证半导体芯片指数编制方案", None, "86cb3c80f9bc8674e262b8388d467c5c2fc70b9cbcb0e5e9b631177cab2658a8", [1, 2]),
        ]
        docs = []
        for label, title, published, digest, pages in definitions:
            raw_path, log_path = work / "p0_data_probe" / (label + ".raw"), work / "p0_data_probe" / (label + ".log.json")
            if not raw_path.exists() or not log_path.exists():
                continue
            log = json.loads(log_path.read_text(encoding="utf-8"))
            host = "www.cnindex.com.cn" if label == "cnindex_980017" else "www.chinaamc.com"
            if sha256(raw_path.read_bytes()).hexdigest() != digest or log.get("sha256") != digest or not log.get("ok"):
                raise ValueError("Existing official PDF original changed")
            if not log.get("url", "").startswith("https://" + host + "/") or log.get("final_url") != log.get("url"):
                raise ValueError("Existing official document host provenance changed")
            docs.append({"title": title, "url": log["url"], "published_at": published,
                         "publication_precision": "date_only" if published else "unknown",
                         "source_sha256": digest, "acquired_at": log["requested_at"],
                         "acquisition_basis": "legacy_original_receipt_request_start_not_post_response",
                         "source_kind": "official_index_methodology" if label == "cnindex_980017" else "official_fund_disclosure",
                         "body": None, "body_complete": False,
                         "body_status": "pdf_available_prior_scoped_page_review_no_runtime_fulltext_extraction",
                         "source_pages": pages, "verified": True})
        index_doc = next((x for x in docs if x["source_kind"] == "official_index_methodology"), None)
        return docs, index_doc

    def _assemble(self, symbol, label, overview, holdings, errors, acquired_at, requests, include_official=True):
        fields = overview.get("fields", {}) if overview else {}
        docs, index_doc = self._official(symbol) if include_official else ([], None)
        common = {"source_url": overview.get("source_url") if overview else None,
                  "source_kind": "third_party_fund_archive", "verified": False,
                  "verification_basis": "observed_provider_field_not_official_current_confirmation"}
        index = {**common, "name": fields.get("跟踪标的"), "code": None}
        manager = {**common, "name": fields.get("基金管理人")}
        if index_doc and index["name"] == "国证半导体芯片指数":
            index.update(code="980017", verified=True, source_url=index_doc["url"],
                         source_sha256=index_doc["source_sha256"], source_kind="official_index_methodology",
                         verification_basis="existing_official_pdf_hash_and_prior_page1_identity_review")
        rows = holdings.get("rows", []) if holdings else []
        discrepancy = None
        # Existing official table is a dated disclosure, never an upgrade of the
        # provider table into current exposure. Only compare the same period.
        latest_path = self.root / "data" / "market_context" / "latest.json"
        if include_official and symbol == "159995.SZ" and latest_path.exists():
            pointer = json.loads(latest_path.read_text(encoding="utf-8"))
            snapshot_id = pointer.get("snapshot_id", "")
            if not re.fullmatch(r"market-context-[0-9a-f]{12}", snapshot_id):
                raise ValueError("Invalid existing market context identity")
            context_raw = (latest_path.parent / snapshot_id / "context.json").read_bytes()
            if sha256(context_raw).hexdigest() != pointer.get("sha256"):
                raise ValueError("Existing market context hash mismatch")
            context = json.loads(context_raw)
            known = next((x for x in context.get("holdings_reports", []) if x.get("symbol") == symbol and x.get("report_period_end") == (holdings or {}).get("latest_returned_period") and x.get("source_sha256") == "a935d5793c8bed00aeec0b563decd8aacdc852ed224e0b64f298ad20573551b1"), None)
            if known:
                official_codes = {row["stock_code"] for row in known["rows"]}
                provider_codes = {row["code"] for row in rows}
                discrepancy = {"period": known["report_period_end"], "official_rows": len(official_codes),
                               "third_party_rows": len(provider_codes),
                               "only_third_party_codes": sorted(provider_codes - official_codes),
                               "only_official_codes": sorted(official_codes - provider_codes),
                               "status": "identity_sets_match_only" if provider_codes == official_codes else "disclosure_discrepancy_requires_review",
                               "official_source_url": known["source_url"],
                               "official_source_sha256": known["source_sha256"],
                               "exposure_eligible": False}
        seeds = []
        def seed(term, kind, url, evidence):
            if isinstance(term, str) and term not in ("--", "---", "无") and 1 <= len(term) <= 80 and term not in {x["term"] for x in seeds}:
                seeds.append({"term": term, "type": kind, "source_url": url, "evidence": evidence})
        # Specific code/name stays distinct from index/constituent context expansion.
        seed(index["name"], "tracking_index", index.get("source_url"), "explicit 跟踪标的 provider field; official index identity separately verified where available")
        identity_url = common["source_url"] or self.provider.universe().get("source_url")
        seed(symbol[:6], "etf_code", identity_url, "cached listed ETF identity" + (" and observed overview code" if overview else "; overview unavailable"))
        seed(fields.get("基金简称") or label, "etf_name", identity_url, "provider short-name field; no sector inferred" if overview else "cached ETF catalogue name; no sector inferred")
        seed(fields.get("基金全称"), "fund_full_name", common["source_url"], "provider full-name field")
        for row in sorted(rows, key=lambda x: (-x["weight_pct_nav"], x["code"]))[:3]:
            seed(row["name"], "disclosed_holding", row["source_url"], "fund NAV weight disclosure at " + row["period"] + "; not current index exposure")
        if index_doc:
            seed("半导体芯片", "official_index_scope", index_doc["url"], "prior reviewed index methodology page1 Chinese name and page2 business scope; discovery expansion only")
        return {"schema_version": VERSION, "symbol": symbol, "label": fields.get("基金简称") or label,
                "full_name": fields.get("基金全称"), "index": index, "manager": manager,
                "holdings": rows, "holdings_period": holdings.get("latest_returned_period") if holdings else None,
                "query_seeds": seeds, "official_documents": docs, "acquired_at": acquired_at,
                "status": "ok" if overview and rows and not errors else "partial" if overview or rows or docs else "unavailable",
                "source_receipts": [{k: part.get(k) for k in ("provider", "source_url", "source_sha256", "acquired_at", "status")} for part in (overview, holdings) if part],
                "errors": errors, "source_requests": requests, "models_called": 0,
                "coverage": {"basic_fields": bool(overview), "holdings_rows": len(rows),
                             "holdings_period": holdings.get("latest_returned_period") if holdings else None,
                             "all_returned_holdings_periods": holdings.get("all_returned_periods", []) if holdings else [],
                             "current_daily_holdings_verified": False, "latest_ever_disclosure_verified": False,
                             "holdings_official_comparison": discrepancy,
                             "index_constituents_verified": False, "official_document_count": len(docs),
                             "official_document_fulltext_extracted": False, "news_or_social_collected": False},
                "route_reference": "AKShare1.19.1 fund_overview_em / fund_portfolio_hold_em; host-owned bounded parser",
                "toolkit_reference": "https://github.com/simonlin1212/a-stock-data/tree/" + TOOLKIT_COMMIT,
                "sampling": "explicit_onboarding_snapshot_not_fixed_daily_narrative_panel"}

    def snapshot(self, symbol, refresh=False, *, include_official=True):
        with self.lock:
            if type(include_official) is not bool:
                raise ValueError("Official source selection must be a boolean")
            symbol = self.provider.validate_symbols([symbol])[0]
            label = next(x["name"] for x in self.provider.universe()["rows"] if x["symbol"] == symbol)
            path = self.private / (symbol + ".snapshot.json")
            if path.exists() and not refresh:
                old = json.loads(path.read_text(encoding="utf-8"))
                if old.get("symbol") != symbol or old.get("schema_version") != VERSION or set(old.get("parts", {})) != {"overview", "holdings"}:
                    raise ValueError("Profile cache identity changed")
                parts = old["parts"]
                for kind, part in parts.items():
                    if part is None:
                        continue
                    raw = (self.private / "raw" / (part["source_sha256"] + ".bin")).read_bytes()
                    if sha256(raw).hexdigest() != part["source_sha256"]:
                        raise ValueError("Profile original hash mismatch")
                    normalized = (normalize_overview if kind == "overview" else normalize_holdings)(raw, symbol, part["source_url"], part["acquired_at"], part["source_sha256"])
                    if normalized != part:
                        raise ValueError("Profile normalized fields changed")
                result = self._assemble(symbol, label, parts["overview"], parts["holdings"], old["errors"], old["acquired_at"], 0, include_official)
                return {**result, "cached": True, "private_snapshot_path": str(path)}
            if not refresh:
                result = self._assemble(symbol, label, None, None, [{"reason": "profile_not_collected"}], self._now(), 0, include_official)
                return {**result, "cached": False, "private_snapshot_path": None}
            now = self._now()
            year = now[:4]
            urls = {"overview": f"https://fundf10.eastmoney.com/jbgk_{symbol[:6]}.html",
                    "holdings": f"https://fundf10.eastmoney.com/FundArchivesDatas.aspx?type=jjcc&code={symbol[:6]}&topline=100&year={year}&month="}
            parts, errors, attempts = {}, [], 0
            for kind, url in urls.items():
                digest = None
                try:
                    attempts += 1
                    raw = self._fetch(url)
                    acquired_at, digest = self._now(), self._raw(raw)
                    parts[kind] = (normalize_overview if kind == "overview" else normalize_holdings)(raw, symbol, url, acquired_at, digest)
                except Exception as exc:
                    parts[kind] = None
                    # Error class only: transport exception strings may contain unwanted URLs.
                    errors.append({"source": kind, "reason": type(exc).__name__, "source_url": url,
                                   "source_sha256": digest,
                                   "http_status": exc.code if isinstance(exc, urllib.error.HTTPError) else None})
                    if isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403, 429):
                        for remaining in urls:
                            parts.setdefault(remaining, None)
                        break
            completed = self._now()
            self._write(path, {"schema_version": VERSION, "symbol": symbol, "parts": parts,
                               "errors": errors, "acquired_at": completed})
            result = self._assemble(symbol, label, parts["overview"], parts["holdings"], errors, completed, attempts, include_official)
            return {**result, "cached": False, "private_snapshot_path": str(path)}
