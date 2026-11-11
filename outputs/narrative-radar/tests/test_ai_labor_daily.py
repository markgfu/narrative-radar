"""Offline daily-slot, candidate-retention and timing/coverage regressions.

Only deterministic mocked bytes in temporary directories. These checks do not
establish semantic label accuracy, complete publisher coverage or valid signals.
"""
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

from backend.collection import ai_labor_daily as daily

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "config/ai_labor_daily_v03.json"
NOW = "2026-10-15T21:05:00+08:00"


def search_bytes(rows):
    return ("narrativeCallback(" + json.dumps({"result": {"cmsArticleWebOld": rows}}, ensure_ascii=False) + ");").encode("utf8")


def row(number=1, **changes):
    code = "20261015" + str(number).zfill(10)
    result = {"code": code, "title": "人工智能与岗位变化", "mediaName": "任意保留的媒体标签",
              "date": "2026-10-15 14:30:15", "content": "仅搜索摘要不能充当正文",
              "url": "https://biz.eastmoney.com/a/" + code + ".html"}
    result.update(changes)
    return result


def article(body="AI协助员工处理资料；正文仅供离线机械边界检查。", page_time="2026年10月15日 14:30"):
    return ("<html><head><title>人工智能与岗位变化</title></head><body><h1>人工智能与岗位变化</h1>"
            '<div class="time">' + page_time + '</div><div class="item">' + page_time + '</div>'
            '<div class="item">来源：任意保留的媒体标签</div><div id="ContentBody"><p>' + body + '</p></div></body></html>').encode("utf8")


class MockTransport:
    def __init__(self, pages=None, body_handler=None):
        self.pages, self.body_handler, self.calls = pages or {}, body_handler, []

    def __call__(self, url, operation):
        self.calls.append((url, operation))
        if operation.startswith("search:"):
            result = self.pages.get(operation, search_bytes([]))
        else:
            result = self.body_handler(url, operation) if self.body_handler else article()
        if isinstance(result, BaseException):
            raise result
        return result


class AILaborDailyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.contract = self.root / "frozen.json"
        self.contract.write_bytes(FROZEN.read_bytes())

    def tearDown(self):
        self.temp.cleanup()

    def collect(self, transport, *, at=NOW, target_date="2026-10-15", off_target=False, run_id="test-daily"):
        return daily.collect(self.root, target_date, transport=transport, clock=lambda: at,
                             contract_path=self.contract, off_target=off_target, run_id=run_id)

    def test_preview_zero_requests_zero_persistence_exact_plan(self):
        result = daily.preview(self.root, "2026-10-15", contract_path=self.contract, clock=lambda: NOW)
        self.assertEqual(result["network_requests"], 0)
        self.assertFalse((self.root / daily.BASE).exists())
        plan = result["search_plan"]
        self.assertEqual([(s["keyword"], s["page"]) for s in plan], [(q, p) for q in daily.KEYWORDS for p in (1, 2)])
        for entry in plan:
            params = json.loads(parse_qs(urlsplit(entry["url"]).query)["param"][0])
            self.assertEqual(params["keyword"], entry["keyword"])
            self.assertEqual(params["param"]["cmsArticleWebOld"]["sort"], "time")
            self.assertEqual(params["param"]["cmsArticleWebOld"]["pageSize"], 10)

    def test_contract_tamper_rejected_before_any_transport(self):
        data = json.loads(self.contract.read_text(encoding="utf8"))
        data["queries"][0]["keyword"] = "裁员"
        self.contract.write_text(json.dumps(data), encoding="utf8")
        transport = MockTransport()
        with self.assertRaises(ValueError):
            self.collect(transport)
        self.assertEqual(transport.calls, [])

    def test_early_and_late_zero_requests_do_not_reserve_day(self):
        for i, at in enumerate(("2026-10-15T20:59:59+08:00", "2026-10-15T21:30:01+08:00", "2026-10-16T21:01:00+08:00")):
            transport = MockTransport()
            result = self.collect(transport, at=at, run_id="rejected-" + str(i))
            self.assertEqual(result["status"], "timing_not_in_window")
            self.assertEqual(transport.calls, [])
        self.assertFalse((self.root / daily.BASE / "days").exists())
        accepted = self.collect(MockTransport(), at="2026-10-15T21:30:00+08:00")
        self.assertTrue(accepted["timing"]["daily_timing_eligible"])
        self.assertFalse(accepted["eligible_daily_point"])

    def test_daily_and_diagnostic_separate_slots_each_reused(self):
        diagnostic = self.collect(MockTransport(), at="2026-10-15T12:00:00+08:00", off_target=True, run_id="diagnostic")
        self.assertFalse(diagnostic["timing"]["daily_timing_eligible"])
        regular = self.collect(MockTransport(), run_id="regular")
        self.assertEqual(regular["run_id"], "regular")
        for off_target, expected in ((True, "diagnostic"), (False, "regular")):
            transport = MockTransport()
            reused = self.collect(transport, at="2026-10-16T01:00:00+08:00", off_target=off_target, run_id="ignored-id")
            self.assertEqual(reused["run_id"], expected)
            self.assertTrue(reused["same_day_receipt_reused"])
            self.assertEqual(transport.calls, [])

    def test_failed_day_is_reused_without_silent_retry(self):
        transport = MockTransport({"search:daily-1:1": TimeoutError()})
        result = self.collect(transport)
        before = (Path(result["private_run_dir"]) / "result.json").read_bytes()
        replacement = MockTransport()
        reused = self.collect(replacement, run_id="retry-must-not-run")
        self.assertTrue(reused["same_day_receipt_reused"])
        self.assertEqual(replacement.calls, [])
        self.assertEqual(before, (Path(result["private_run_dir"]) / "result.json").read_bytes())
        self.assertFalse(result["coverage"]["prefix_search_complete"])

    def test_existing_persistent_hold_retained_as_zero_request_attempt(self):
        hold = self.root / ".private-social/ai-labor-probe/refusal_hold.json"
        hold.parent.mkdir(parents=True)
        hold.write_text('{"active":true}', encoding="utf8")
        transport = MockTransport()
        result = self.collect(transport)
        self.assertEqual(transport.calls, [])
        self.assertEqual(result["status"], "blocked_persistent_refusal_hold")
        self.assertTrue(all(p["status"] == "not_attempted_shared_refusal_hold" for p in result["search_pages"]))
        self.assertTrue(self.collect(MockTransport())["same_day_receipt_reused"])

    def test_new_refusal_stops_search_and_all_article_hosts(self):
        transport = MockTransport({"search:daily-1:1": (403, b"access refused")})
        result = self.collect(transport)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(result["requests"][0]["http_status"], 403)
        self.assertTrue((self.root / ".private-social/ai-labor-probe/refusal_hold.json").exists())
        later = MockTransport()
        self.collect(later, at="2026-10-16T21:05:00+08:00", target_date="2026-10-16", run_id="next-day")
        self.assertEqual(later.calls, [])

    def test_all_duplicate_paths_preserved_one_body_and_any_publisher(self):
        pages = {"search:" + q + ":" + str(p): search_bytes([row()]) for q in ("daily-1", "daily-2", "daily-3", "daily-4") for p in (1, 2)}
        transport = MockTransport(pages)
        result = self.collect(transport)
        self.assertEqual(len(result["search_rows"]), 8)
        self.assertEqual(len(result["documents"]), 1)
        self.assertEqual(len(result["documents"][0]["row_ids"]), 8)
        self.assertEqual(sum(op.startswith("body:") for _, op in transport.calls), 1)
        self.assertEqual(result["documents"][0]["publisher_labels_reported"], ["任意保留的媒体标签"])
        self.assertFalse(result["documents"][0]["publisher_verified"])
        self.assertEqual(result["metrics"]["A_snapshot"], None)

    def test_unsupported_malformed_and_missing_labels_stay_unknown(self):
        items = [row(1, url="https://unknown.example/a/202610150000000001.html"), row(2, mediaName=None), "bad row"]
        transport = MockTransport({"search:daily-1:1": search_bytes(items)})
        result = self.collect(transport)
        self.assertEqual(len(result["search_rows"]), 3)
        self.assertEqual(len(result["documents"]), 3)
        self.assertIn("not_attempted_route_unsupported", [d["body_fetch_status"] for d in result["documents"]])
        self.assertIn("not_attempted_unresolved_identity", [d["body_fetch_status"] for d in result["documents"]])
        self.assertEqual(sum(op.startswith("body:") for _, op in transport.calls), 1)
        self.assertFalse(result["coverage"]["denominator_known"])

    def test_redirect_changed_code_retains_listing_and_destination_clocks(self):
        source = row()["code"]
        destination = row(2)["code"]
        def body_handler(url, operation):
            if source in url:
                return 302, b"ordinary redirect", {"Location": "https://stock.eastmoney.com/a/" + destination + ".html"}
            return article(page_time="2026年10月14日 09:15")
        result = self.collect(MockTransport({"search:daily-1:1": search_bytes([row()])}, body_handler))
        doc = result["documents"][0]
        self.assertEqual(doc["id"], "em:" + source)
        self.assertEqual(doc["destination_article_code"], destination)
        self.assertTrue(doc["redirected_article_code_changed"])
        self.assertEqual(doc["provider_publication_times"], ["2026-10-15T14:30:15+08:00"])
        self.assertEqual(doc["page_publication_minute"], "2026-10-14T09:15:00+08:00")
        self.assertFalse(doc["source_listing_minute_independently_verified"])
        self.assertEqual(len(doc["redirect_chain"]), 1)
        self.assertEqual(doc["edited_at"], None)

    def test_unsafe_redirect_not_followed_or_rewritten(self):
        def body_handler(url, operation):
            return 302, b"login", {"Location": "https://passport.example/login"}
        transport = MockTransport({"search:daily-1:1": search_bytes([row()])}, body_handler)
        result = self.collect(transport)
        self.assertEqual(sum(op.startswith("body:") for _, op in transport.calls), 1)
        self.assertEqual(result["documents"][0]["body_fetch_status"], "redirect_target_outside_fixed_routes_or_missing")

    def test_missing_date_or_ascending_page_closes_order_gate(self):
        pages = {"search:daily-1:1": search_bytes([row(1, date=None)]),
                 "search:daily-2:1": search_bytes([row(2, date="2026-10-15 10:00:00")]),
                 "search:daily-2:2": search_bytes([row(3, date="2026-10-15 11:00:00")])}
        result = self.collect(MockTransport(pages))
        statuses = [p.get("date_order_status") for p in result["search_pages"]]
        self.assertIn("unknown_missing_timestamps", statuses)
        self.assertIn("violates_descending_time", statuses)
        self.assertFalse(result["coverage"]["provider_date_order_verified"])
        span = result["coverage"]["query_age_spans"]["就业"]
        self.assertEqual(span["oldest_reported_publication"], "2026-10-15T10:00:00+08:00")
        self.assertEqual(span["newest_reported_publication"], "2026-10-15T11:00:00+08:00")

    def test_genuine_empty_stops_only_its_query_and_is_not_zero_narrative(self):
        transport = MockTransport()
        result = self.collect(transport)
        self.assertEqual(len(transport.calls), 4)
        self.assertTrue(result["coverage"]["prefix_search_complete"])
        self.assertTrue(result["coverage"]["provider_date_order_verified"])
        self.assertIsNone(result["coverage"]["N"])
        self.assertIsNone(result["metrics"]["A_snapshot"])
        self.assertTrue(all(p["status"] == "not_attempted_after_verified_empty_page" for p in result["search_pages"] if p["page"] == 2))

    def test_invalid_schema_not_empty_and_all_remaining_slots_retained(self):
        transport = MockTransport({"search:daily-1:1": b'{"result":{}}'})
        result = self.collect(transport)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(len(result["search_pages"]), 8)
        self.assertEqual(result["search_pages"][0]["status"], "invalid_search_schema_not_empty")
        self.assertFalse(result["coverage"]["prefix_search_complete"])

    def test_raw_text_contract_source_hashes_and_public_no_body(self):
        text = "独特保密测试正文不应出现在公共摘要中。"
        transport = MockTransport({"search:daily-1:1": search_bytes([row()])}, lambda url, op: article(body=text))
        result = self.collect(transport)
        saved = daily.read_saved(self.root, result["run_id"])
        self.assertEqual(saved["documents"][0]["body_text"], text)
        public = json.dumps(daily.public_summary(result), ensure_ascii=False)
        self.assertNotIn(text, public)
        self.assertNotIn('"raw_row"', public)
        self.assertIsNone(result["feature_available_at"])
        self.assertIsNone(result["label_release_at"])
        self.assertEqual(result["documents"][0]["edited_at"], None)
        raw_file = Path(result["private_run_dir"]) / result["requests"][0]["private_response_file"]
        raw_file.write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            daily.read_saved(self.root, result["run_id"])

    def test_interruption_preserves_raw_and_blocks_same_day_retry(self):
        transport = MockTransport({"search:daily-1:1": KeyboardInterrupt()})
        with self.assertRaises(KeyboardInterrupt):
            self.collect(transport)
        result = daily.read_saved(self.root, "test-daily")
        self.assertEqual(result["status"], "interrupted_partial_preserved")
        self.assertEqual(result["requests"][0]["status"], "interrupted")
        transport2 = MockTransport()
        self.assertTrue(self.collect(transport2)["same_day_receipt_reused"])
        self.assertEqual(transport2.calls, [])

    def test_hard_interruption_ledger_ahead_of_result_is_not_complete_or_retried(self):
        result = self.collect(MockTransport())
        path = Path(result["private_run_dir"]) / "requests.json"
        ledger = json.loads(path.read_text(encoding="utf8"))
        ledger.append({"sequence": 5, "operation": "search:daily-1:2", "status": "request_in_progress"})
        path.write_text(json.dumps(ledger), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "request ledger mismatch"):
            daily.read_saved(self.root, result["run_id"])
        transport = MockTransport()
        with self.assertRaisesRegex(ValueError, "partial capture retained without retry"):
            self.collect(transport, run_id="cannot-retry")
        self.assertEqual(transport.calls, [])

    def test_request_ledger_tamper_or_removal_is_integrity_failure(self):
        result = self.collect(MockTransport())
        path = Path(result["private_run_dir"]) / "requests.json"
        ledger = json.loads(path.read_text(encoding="utf8"))
        ledger[0]["status"] = "fabricated_ok"
        path.write_text(json.dumps(ledger), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "request ledger mismatch"):
            daily.read_saved(self.root, result["run_id"])
        path.unlink()
        with self.assertRaisesRegex(ValueError, "ledger unavailable"):
            daily.read_saved(self.root, result["run_id"])

    def test_oversized_page_retains_every_row_but_caps_bodies_at_80(self):
        transport = MockTransport({"search:daily-1:1": search_bytes([row(i) for i in range(1, 83)])})
        result = self.collect(transport)
        self.assertEqual(len(result["search_rows"]), 82)
        self.assertEqual(len(result["documents"]), 82)
        self.assertEqual(sum(op.startswith("body:") for _, op in transport.calls), 80)
        self.assertEqual(sum(d["body_fetch_status"] == "not_attempted_document_budget_exhausted" for d in result["documents"]), 2)
        self.assertFalse(result["coverage"]["prefix_search_complete"])


if __name__ == "__main__":
    unittest.main()
