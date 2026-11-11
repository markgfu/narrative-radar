import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from backend.adapters.akshare_source import normalize_market, normalize_news, validate_window
from data_cli import bounded_attempt, safe_error

CAPTURE = "2026-10-13T10:56:22+08:00"


class AcquisitionTests(unittest.TestCase):
    def em_row(self):
        return {"日期": "2026-10-12", "开盘": 1.0, "收盘": 1.02, "最高": 1.05,
                "最低": 0.99, "成交量": 1234, "成交额": None}

    def normalize(self, rows):
        return normalize_market(rows, "159995.SZ", "2026-09-01", "2026-10-12", CAPTURE, "em")

    def test_missing_amount_and_capture_are_preserved(self):
        items, errors = self.normalize([self.em_row()])
        self.assertEqual(errors, [])
        self.assertIsNone(items[0]["amount_cny"])
        self.assertEqual(items[0]["available_at"], CAPTURE)
        self.assertFalse(items[0]["returns_ready"])

    def test_sina_no_amount_is_not_zero(self):
        row = {"date": "2026-10-12T00:00:00.000", "open": 1, "close": 1, "high": 1, "low": 1, "volume": 5}
        items, errors = normalize_market([row], "510300.SH", "2026-09-01", "2026-10-12", CAPTURE, "sina")
        self.assertEqual(errors, [])
        self.assertIsNone(items[0]["amount_cny"])
        self.assertEqual(items[0]["date"], "2026-10-12")

    def test_invalid_prices_are_reported_not_silently_accepted(self):
        for value in (-1, float("nan"), float("inf"), None):
            with self.subTest(value=value):
                row = self.em_row()
                row["收盘"] = value
                items, errors = self.normalize([row])
                self.assertEqual(items, [])
                self.assertEqual(len(errors), 1)
        row = self.em_row()
        row["最高"] = 0.9
        self.assertEqual(len(self.normalize([row])[1]), 1)

    def test_missing_volume_is_not_zero(self):
        row = self.em_row()
        row["成交量"] = None
        items, errors = self.normalize([row])
        self.assertEqual(items, [])
        self.assertEqual(len(errors), 1)

    def test_window_and_duplicates(self):
        outside = self.em_row()
        outside["日期"] = "2026-10-13"
        items, errors = self.normalize([outside, self.em_row(), self.em_row()])
        self.assertEqual(len(items), 1)
        self.assertEqual(len(errors), 1)
        self.assertIn("Duplicate", errors[0]["reason"])

    def test_exchange_and_time_are_required(self):
        with self.assertRaises(ValueError):
            validate_window("159995", "2026-09-01", "2026-10-12")
        with self.assertRaises(ValueError):
            validate_window("159995.SZ", "2026-10-12", "2026-09-01")
        with self.assertRaises(ValueError):
            normalize_market([], "159995.SZ", "2026-09-01", "2026-10-12", "2026-10-13T10:56:22", "em")

    def test_summary_and_synthetic_link_never_qualify_as_quote(self):
        row = {"新闻标题": "半导体需求", "新闻内容": "摘要", "新闻链接": "http://finance.eastmoney.com/a/123.html",
               "发布时间": "2026-10-13 09:29:00"}
        item = normalize_news([row], "半导体", CAPTURE)[0]
        self.assertFalse(item["body_complete"])
        self.assertFalse(item["quote_eligible"])
        self.assertIn("reconstructed", item["url_provenance"])
        self.assertEqual(item["published_at"], "2026-10-13T09:29:00+08:00")
        self.assertEqual(item["available_at"], CAPTURE)

    def test_incomplete_publication_time_stays_unknown(self):
        for value in (None, "10-13 09:29", "2026-10-13", "2026-02-30 09:29:00"):
            with self.subTest(value=value):
                self.assertIsNone(normalize_news([{"发布时间": value}], "半导体", CAPTURE)[0]["published_at"])

    def test_timeout_keeps_failure_snapshot_and_empty_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch("data_cli.subprocess.run", side_effect=subprocess.TimeoutExpired("worker", 5)):
                record = bounded_attempt(Path(folder), "market", "em", "159995.SZ", "2026-09-01", "2026-10-12", "半导体", 5)
            self.assertEqual(record["status"], "timeout")
            self.assertEqual(record["accepted_count"], 0)
            self.assertTrue((Path(folder) / record["snapshot"]).exists())
            self.assertEqual(len(record["sha256"]), 64)

    def test_credentials_do_not_escape_error_message(self):
        result = safe_error(RuntimeError("Request https://alice:secret@example.com/x?token=abc failed cookie=secret"))
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn("alice", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
