from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from backend.adapters.etf_profile import ETFProfile, normalize_overview, normalize_holdings


NOW = "2026-10-14T15:11:17+08:00"
OVERVIEW_URL = "https://fundf10.eastmoney.com/jbgk_512480.html"
HOLDINGS_URL = "https://fundf10.eastmoney.com/FundArchivesDatas.aspx?type=jjcc&code=512480&topline=100&year=2026&month="
OVERVIEW = """<table><tr><th>基金全称</th><td>国联安中证全指半导体产品与设备ETF</td><th>基金简称</th><td>半导体ETF国联安</td></tr><tr><th>基金代码</th><td>512480（主代码）<th>基金类型</th><td>指数型-股票</td></tr><tr><th>跟踪标的</th><td>中证全指半导体产品与设备指数</td><th>基金管理人</th><td>国联安基金</td></tr></table>""".encode()


def holding_raw(periods=("2026-06-30", "2026-03-31"), code="688981", weight="10.00%", symbol="512480"):
    content = "".join(f"""<h4><a href='http://fund.eastmoney.com/{symbol}.html'>基金</a>截止至：{period}</h4><table><tr><th>股票代码</th><th>股票名称</th><th>占净值 比例</th></tr><tr><td>{code}</td><td>中芯国际</td><td>{weight}</td></tr></table>""" for period in periods)
    return ("var apidata={content:" + json.dumps(content, ensure_ascii=False) + ",arryear:[2026],curyear:2026};").encode()


class Provider:
    def validate_symbols(self, symbols):
        if symbols != ["512480.SH"]:
            raise ValueError("Unlisted ETF")
        return symbols

    def universe(self):
        return {"rows": [{"symbol": "512480.SH", "name": "半导体ETF国联安"}]}


class ETFProfileTests(unittest.TestCase):
    def test_overview_real_identity_and_unclosed_html(self):
        result = normalize_overview(OVERVIEW, "512480.SH", OVERVIEW_URL, NOW, sha256(OVERVIEW).hexdigest())
        self.assertEqual(result["fields"]["跟踪标的"], "中证全指半导体产品与设备指数")
        self.assertEqual(result["source_kind"], "third_party_fund_archive")
        self.assertIsNone(result["published_at"])

    def test_wrong_fund_or_host_cannot_be_accepted(self):
        for raw, url in [(OVERVIEW.replace(b"512480", b"159995"), OVERVIEW_URL), (OVERVIEW, "https://other.example/jbgk_512480.html")]:
            with self.assertRaises(ValueError):
                normalize_overview(raw, "512480.SH", url, NOW, sha256(raw).hexdigest())
        with self.assertRaises(ValueError):
            normalize_holdings(holding_raw(symbol="159995"), "512480.SH", HOLDINGS_URL, NOW, "a" * 64)

    def test_dated_latest_returned_period_not_current_exposure(self):
        raw = holding_raw()
        result = normalize_holdings(raw, "512480.SH", HOLDINGS_URL, NOW, sha256(raw).hexdigest())
        self.assertEqual(result["latest_returned_period"], "2026-06-30")
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertFalse(row["current_daily_portfolio"])
        self.assertFalse(row["index_constituent_verified"])
        self.assertIsNone(row["published_at"])
        self.assertEqual(row["available_at"], NOW)

    def test_unknown_zero_weight_and_future_period(self):
        raw = holding_raw(weight="0.00%", periods=("2026-06-30",))
        self.assertEqual(normalize_holdings(raw, "512480.SH", HOLDINGS_URL, NOW, "a" * 64)["rows"][0]["weight_pct_nav"], 0.0)
        raw = holding_raw(weight="--", periods=("2026-06-30",))
        result = normalize_holdings(raw, "512480.SH", HOLDINGS_URL, NOW, "a" * 64)
        self.assertEqual(result["rows"], [])
        self.assertEqual(result["status"], "partial")
        raw = holding_raw(periods=("2026-12-31",))
        self.assertEqual(normalize_holdings(raw, "512480.SH", HOLDINGS_URL, NOW, "a" * 64)["rows"], [])

    def test_snapshot_two_calls_and_read_only_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            def transport(url, maxbytes):
                calls.append(url)
                return OVERVIEW if "jbgk" in url else holding_raw()
            profile = ETFProfile(temp, provider=Provider(), clock=lambda: NOW, transport=transport)
            result = profile.snapshot("512480.SH", refresh=True)
            self.assertEqual(len(calls), 2)
            self.assertEqual(result["source_requests"], 2)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["index"]["name"], "中证全指半导体产品与设备指数")
            self.assertIsNone(result["index"]["code"])
            self.assertFalse(result["index"]["verified"])
            self.assertEqual(result["official_documents"], [])
            cached = profile.snapshot("512480.SH")
            self.assertEqual(len(calls), 2)
            self.assertEqual(cached["source_requests"], 0)
            self.assertTrue(cached["cached"])

    def test_cache_raw_and_normalized_tampering_rejected(self):
        for raw_change in (True, False):
            with self.subTest(raw_change=raw_change), tempfile.TemporaryDirectory() as temp:
                profile = ETFProfile(temp, provider=Provider(), clock=lambda: NOW, transport=lambda url, bound: OVERVIEW if "jbgk" in url else holding_raw())
                result = profile.snapshot("512480.SH", refresh=True)
                if raw_change:
                    raw = profile.private / "raw" / (result["source_receipts"][0]["source_sha256"] + ".bin")
                    raw.write_bytes(b"changed")
                else:
                    path = Path(result["private_snapshot_path"])
                    body = json.loads(path.read_text(encoding="utf-8"))
                    body["parts"]["overview"]["fields"]["基金管理人"] = "invented"
                    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
                with self.assertRaises(ValueError):
                    profile.snapshot("512480.SH")

    def test_unlisted_no_network_and_uncached_read_no_network(self):
        with tempfile.TemporaryDirectory() as temp:
            def transport(url, bound):
                raise AssertionError("No network expected")
            profile = ETFProfile(temp, provider=Provider(), clock=lambda: NOW, transport=transport)
            with self.assertRaises(ValueError):
                profile.snapshot("600519.SH", refresh=True)
            result = profile.snapshot("512480.SH")
            self.assertEqual(result["status"], "unavailable")
            self.assertIsNone(result["holdings_period"])
            self.assertFalse(result["coverage"]["current_daily_holdings_verified"])

    def test_failure_keeps_unknown_and_denial_stops_without_rotation(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            def transport(url, bound):
                calls.append(url)
                raise urllib.error.HTTPError(url, 429, "Limit", {}, None)
            result = ETFProfile(temp, provider=Provider(), clock=lambda: NOW, transport=transport).snapshot("512480.SH", refresh=True)
            self.assertEqual(len(calls), 1)
            self.assertEqual(result["source_requests"], 1)
            self.assertEqual(result["status"], "unavailable")
            self.assertEqual(result["errors"][0]["http_status"], 429)
            self.assertIsNone(result["holdings_period"])

    def test_bounded_transport_and_no_arbitrary_route(self):
        with tempfile.TemporaryDirectory() as temp:
            profile = ETFProfile(temp, provider=Provider(), transport=lambda url, bound: b"x" * (bound + 1))
            with self.assertRaises(ValueError):
                profile._fetch(OVERVIEW_URL)
            with self.assertRaises(ValueError):
                profile._fetch("https://fundf10.eastmoney.com/../../secrets")

    def test_official_disabled_derives_third_party_cache_without_read_or_rewrite(self):
        class SemiProvider:
            def validate_symbols(self, symbols):
                return symbols
            def universe(self):
                return {"rows": [{"symbol": "159995.SZ", "name": "芯片ETF华夏"}]}
        overview = OVERVIEW.decode().replace("512480", "159995").replace("中证全指半导体产品与设备指数", "国证半导体芯片指数").encode()
        with tempfile.TemporaryDirectory() as temp:
            adapter = ETFProfile(temp, provider=SemiProvider(), clock=lambda: NOW, transport=lambda url, bound: overview if "jbgk" in url else holding_raw(symbol="159995"))
            official = {"title": "官方编制方案", "source_kind": "official_index_methodology", "url": "https://www.cnindex.com.cn/docs/gz_980017.pdf", "source_sha256": "1" * 64}
            with patch.object(adapter, "_official", return_value=([official], official)):
                original = adapter.snapshot("159995.SZ", refresh=True)
            self.assertTrue(original["index"]["verified"])
            self.assertEqual(original["index"]["code"], "980017")
            path = Path(original["private_snapshot_path"])
            previous = path.read_bytes()
            with patch.object(adapter, "_official", side_effect=AssertionError("Disabled official source must not be read")):
                filtered = adapter.snapshot("159995.SZ", include_official=False)
            self.assertEqual(path.read_bytes(), previous)
            self.assertEqual(filtered["source_requests"], 0)
            self.assertEqual(filtered["official_documents"], [])
            self.assertFalse(filtered["index"]["verified"])
            self.assertIsNone(filtered["index"]["code"])
            self.assertEqual(filtered["index"]["name"], "国证半导体芯片指数")
            self.assertEqual(filtered["index"]["source_kind"], "third_party_fund_archive")
            self.assertIsNone(filtered["coverage"]["holdings_official_comparison"])
            self.assertFalse(any(seed["type"] == "official_index_scope" for seed in filtered["query_seeds"]))


if __name__ == "__main__":
    unittest.main()
