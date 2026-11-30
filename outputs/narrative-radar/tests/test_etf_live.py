import json
from pathlib import Path
import tempfile
import unittest

from backend.adapters.etf_live import (
    DAILY_TENCENT, ETFLive, MAX_SYMBOLS, UNIVERSE_URL, aware, continuous_session,
    normalize_quotes, normalize_universe,
)


def universe_bytes(extra=None):
    rows = [{"symbol": "sz159995", "code": "159995", "name": "芯片ETF华夏"},
            {"symbol": "sh510300", "code": "510300", "name": "沪深300ETF华泰柏瑞"}]
    if extra:
        rows.extend(extra)
    return ("/*<script>location.href='//sina.com';</script>*/\n"
            "IO.XSRV2.CallbackList['da_yPT46_Ll7K6WD'](" + json.dumps(rows) + ");").encode("gb18030")


def quote_bytes(symbol="159995.SZ", **changes):
    values = [""] * 88
    name = "芯片ETF华夏" if symbol == "159995.SZ" else "沪深300ETF华泰柏瑞"
    fields = {1: name, 2: symbol[:6], 3: "1.02", 4: "1.00", 5: "1.01", 6: "1000",
              30: "20261014140000", 31: ".02", 32: "2.00", 33: "1.03", 34: ".99", 37: "12", 61: "ETF"}
    for key, value in fields.items():
        values[key] = value
    for key, value in changes.items():
        values[int(key.removeprefix("f"))] = value
    key = symbol[-2:].lower() + symbol[:6]
    return ('v_' + key + '="' + "~".join(values) + '";\n').encode("gb18030")


class ETFLiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.calls = []
        self.quote = quote_bytes() + quote_bytes("510300.SH")
        self.at = "2026-10-14T14:00:03+08:00"

        def transport(url, **kwargs):
            self.calls.append((url, kwargs))
            return universe_bytes() if url == UNIVERSE_URL else self.quote

        self.live = ETFLive(self.root, clock=lambda: self.at, transport=transport)

    def tearDown(self):
        self.temp.cleanup()

    def loaded(self):
        self.live.refresh_universe()
        self.calls.clear()
        return self.live

    def test_discovery_refresh_explicit_and_search_cached_only(self):
        self.assertEqual(self.live.universe()["rows"], [])
        self.assertEqual(self.calls, [])
        self.live.refresh_universe()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.live.search("芯片")["rows"][0]["symbol"], "159995.SZ")
        self.assertEqual(self.live.search("510300")["rows"][0]["symbol"], "510300.SH")
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.live.universe()["listing_complete_certified"])

    def test_batch_two_quotes_true_quote_time_hash_and_raw_units(self):
        live = self.loaded()
        result = live.quotes(["159995", "510300.SH"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["coverage"]["alert_eligible"], 2)
        row = result["rows"][0]
        self.assertEqual(row["quote_at"], "2026-10-14T14:00:00+08:00")
        self.assertNotEqual(row["quote_at"], row["acquired_at"])
        self.assertEqual(row["age_seconds"], 3)
        self.assertEqual(row["turnover_cny"], 120000)
        self.assertEqual(row["turnover_precision"], "provider_rounded_wan_not_exact_yuan")
        self.assertIsNone(row["volume_shares"])
        self.assertEqual(row["volume_unit"], "provider_raw_unverified")
        self.assertTrue((live.private / "raw" / (result["source_sha256"] + ".bin")).is_file())
        self.assertNotIn("raw_path", row)

    def test_daily_fallback_uses_only_raw_rows_after_close(self):
        live = self.loaded()
        prices = {"code":0,"data":{"sz159995":{
            "day":[["2026-10-13","1.01","1.05","1.06","1.00"],
                   ["2026-10-14","1.07","1.10","1.12","1.06"]],
            "qfqday":[["2026-10-13",".51",".52",".53",".50"]],
        }}}

        def transport(url, **kwargs):
            if url.startswith(DAILY_TENCENT):
                self.assertIn("%2Cnone",url)
                return json.dumps(prices).encode()
            raise OSError("primary unavailable")

        live.transport = transport
        quotes,reports = live.daily("159995.SZ",["2026-10-13","2026-10-14"])
        self.assertEqual(list(quotes),["2026-10-13"])
        self.assertEqual(quotes["2026-10-13"]["close"],1.05)
        self.assertEqual(quotes["2026-10-13"]["basis"],"unadjusted_price")
        self.assertEqual([r["status"] for r in reports],["request_failed","partial"])

    def test_csi300_daily_bypasses_etf_directory_but_requires_index_identity(self):
        live = self.live
        live.transport = lambda url,**kw: json.dumps({"code":0,"data":{"sh000300":{"day":[
            ["2026-10-13","4000","4001","4002","3999"]
        ]}}}).encode()
        quotes,_ = live.daily("000300.SH",["2026-10-13"],index=True)
        self.assertEqual(quotes["2026-10-13"]["close"],4001)
        with self.assertRaises(ValueError):
            live.daily("510300.SH",["2026-10-13"],index=True)

    def test_unknown_stock_arbitrary_url_exchange_duplicates_and_bound_fail_before_network(self):
        live = self.loaded()
        for symbols in (["600519.SH"], ["https://localhost/"], ["159995.SH"],
                        ["159995", "159995.SZ"], ["159995.SZ"] * (MAX_SYMBOLS + 1), [], [None]):
            with self.subTest(symbols=symbols), self.assertRaises(ValueError):
                live.quotes(symbols)
        self.assertEqual(self.calls, [])

    def test_raw_and_cached_row_tampering_fail_closed(self):
        live = self.loaded()
        cache = live.private / "universe.json"
        original = cache.read_bytes()
        payload = json.loads(original)
        payload["rows"][0]["name"] = "虚构的ETF"
        cache.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaises(ValueError):
            live.validate_symbols(["159995.SZ"])
        cache.write_bytes(original)
        source = live.private / "raw" / (payload["source_sha256"] + ".bin")
        source.write_bytes(source.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            live.universe()
        self.assertEqual(self.calls, [])

    def test_unsafe_jsonp_mismatch_and_duplicate_universe_rejected(self):
        for raw in (b"eval([])", universe_bytes([{"symbol": "sh159001", "code": "159001", "name": "badETF"}]),
                    universe_bytes([{"symbol": "sz159995", "code": "159995", "name": "duplicateETF"}]),
                    universe_bytes().replace(b"159995\"", b"159994\"", 1)):
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError):
                normalize_universe(raw)

    def normalize(self, raw=None, at=None):
        return normalize_quotes(raw or quote_bytes(), ["159995.SZ"], normalize_universe(universe_bytes()), at or self.at)

    def test_unknown_timestamp_never_replaced_with_acquisition(self):
        for invalid in ("", "14:00:00", "20261414140000"):
            rows, rejected = self.normalize(quote_bytes(f30=invalid))
            self.assertEqual(rejected, [])
            self.assertIsNone(rows[0]["quote_at"])
            self.assertFalse(rows[0]["alert_eligible"])
            self.assertEqual(rows[0]["observation_status"], "unknown_quote_time")

    def test_stale_previous_day_future_off_hours_and_weekend_never_alert(self):
        cases = [("20261014135000", self.at, "stale_quote"),
                 ("20261013140000", self.at, "stale_quote"),
                 ("20261014140100", self.at, "future_quote_time"),
                 ("20261014120000", "2026-10-14T12:00:03+08:00", "outside_continuous_session"),
                 ("20261014151000", "2026-10-14T15:10:03+08:00", "outside_continuous_session"),
                 ("20261017140000", "2026-10-17T14:00:03+08:00", "outside_continuous_session")]
        for stamp, acquisition, expected in cases:
            with self.subTest(stamp=stamp, acquisition=acquisition):
                rows, rejected = self.normalize(quote_bytes(f30=stamp), acquisition)
                self.assertFalse(rows[0]["alert_eligible"])
                self.assertEqual(rows[0]["observation_status"], expected)
                self.assertEqual(rejected, [])

    def test_zero_turnover_does_not_prove_current_trade(self):
        rows, rejected = self.normalize(quote_bytes(f37="0", f6="0"))
        self.assertFalse(rows[0]["alert_eligible"])
        self.assertEqual(rows[0]["observation_status"], "no_current_trade_evidence")
        self.assertEqual(rejected, [])

    def test_identity_name_security_type_bad_prices_and_change_mismatch_rejected(self):
        for fields in ({"f2": "159996"}, {"f1": "otherETF"}, {"f61": "stock"},
                       {"f3": "0"}, {"f4": "nan"}, {"f3": "100"}, {"f32": "20"}, {"f6": "-1"}):
            with self.subTest(fields=fields):
                rows, rejected = self.normalize(quote_bytes(**fields))
                self.assertEqual(rows, [])
                self.assertEqual(len(rejected), 1)

    def test_duplicate_response_removes_first_copy_and_missing_symbol_is_explicit(self):
        rows, rejected = self.normalize(quote_bytes() * 2)
        self.assertEqual(rows, [])
        self.assertEqual(rejected[0]["reason"], "duplicate_quote_identity")
        live = self.loaded()
        self.quote = quote_bytes()
        result = live.quotes(["159995.SZ", "510300.SH"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["rejected"], [{"symbol": "510300.SH", "reason": "missing_quote_response"}])

    def test_network_failure_has_no_retry_secret_error_or_fake_empty_market(self):
        live = self.loaded()
        def fail(url, **kwargs):
            self.calls.append(url)
            raise OSError("secret proxy_cookie must not leak")
        live.transport = fail
        result = live.quotes(["159995.SZ"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["rows"], [])
        self.assertEqual(result["retries"], 0)
        self.assertNotIn("proxy_cookie", json.dumps(result))

    def test_excessive_response_and_missing_timezone_rejected(self):
        live = self.loaded()
        live.transport = lambda url, **kwargs: b" " * 128001
        result = live.quotes(["159995.SZ"])
        self.assertEqual(result["status"], "unavailable")
        with self.assertRaises(ValueError):
            aware("2026-10-14T14:00:00")
        self.assertFalse(continuous_session("2026-10-14T11:30:00+08:00"))
        self.assertTrue(continuous_session("2026-10-14T13:00:00+08:00"))


if __name__ == "__main__":
    unittest.main()
