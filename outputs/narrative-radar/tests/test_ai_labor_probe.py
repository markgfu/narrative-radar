"""Offline scope/receipt regressions for the frozen AI-labor retrieval pilot.

These fixtures check collection mechanics and suppression gates, not semantic
accuracy, source completeness, population coverage or an ETF prediction.
"""
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "artifacts/research-20261015-ai-work-review-v01/collection_panel_v01.json"
NOW = "2026-10-15T21:22:33+08:00"


def search_bytes(rows):
    return ("narrativeCallback(" + json.dumps(
        {"result": {"cmsArticleWebOld": rows}}, ensure_ascii=False
    ) + ");").encode("utf-8")


def search_row(number=1, *, publisher="中国证券报", date="2026-10-15 14:30:15", **changes):
    code = "20261015" + str(number).zfill(10)
    value = {
        "code": code,
        "mediaName": publisher,
        "title": "人工智能与就业的不同影响",
        "date": date,
        "content": "搜索摘要不能代替全文。",
        "url": "https://finance.eastmoney.com/a/" + code + ".html",
    }
    value.update(changes)
    return value


def article_bytes(number=1, *, page_time="2026年10月15日 14:30", publisher="中国证券报", body=None):
    if body is None:
        body = "本文讨论人工智能辅助员工，也讨论岗位替代。记录号" + str(number) + "。"
    return (
        '<html><head><title>人工智能与就业的不同影响</title></head><body>'
        '<div class="time">' + page_time + '</div>'
        '<div class="source">来源：' + publisher + '</div>'
        '<div class="item">' + page_time + '</div>'
        '<div class="item">来源：' + publisher + '</div>'
        '<div id="ContentBody"><p>' + body + '</p></div></body></html>'
    ).encode("utf-8")


def search_params(url):
    return json.loads(parse_qs(urlsplit(url).query)["param"][0])


class FixtureTransport:
    """Only deterministic bytes. Any unrecognised operation fails the test."""

    def __init__(self, pages=None, bodies=None):
        self.pages = pages or {}
        self.bodies = bodies or {}
        self.calls = []

    def __call__(self, url, operation):
        self.calls.append((url, operation))
        if operation.startswith("search:"):
            response = self.pages.get(operation, search_bytes([]))
        elif operation.startswith("body:"):
            response = self.bodies.get(operation, article_bytes(operation.rsplit(":", 1)[-1]))
        else:
            raise AssertionError("Unexpected transport operation: " + operation)
        if isinstance(response, BaseException):
            raise response
        return response


@unittest.skipUnless(importlib.util.find_spec("bs4"), "Article parser requires project data environment")
class AILaborProbeTests(unittest.TestCase):
    def setUp(self):
        from backend.collection import ai_labor_probe
        self.module = ai_labor_probe
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.contract = self.root / "frozen.json"
        self.contract.write_bytes(FROZEN.read_bytes())

    def tearDown(self):
        self.tmp.cleanup()

    def collect(self, transport, run_id=None):
        return self.module.collect(
            self.root, transport=transport, clock=lambda: NOW,
            run_id=run_id, contract_path=self.contract,
        )

    def test_frozen_contract_tamper_rejected_before_transport(self):
        changed = json.loads(self.contract.read_text(encoding="utf-8"))
        changed["bounded_retrieval_panel"]["queries"][0]["keyword"] = "裁员"
        self.contract.write_text(json.dumps(changed, ensure_ascii=False), encoding="utf-8")
        transport = FixtureTransport()
        with self.assertRaises(ValueError):
            self.collect(transport)
        self.assertEqual(transport.calls, [])

    def test_exact_neutral_queries_pages_and_forty_body_requests(self):
        pages = {}
        expected = []
        number = 0
        for query, keyword in (("neutral-ai", "人工智能"), ("neutral-labor", "就业")):
            for page in (1, 2):
                rows = []
                for _ in range(10):
                    number += 1
                    rows.append(search_row(number))
                pages[f"search:{query}:{page}"] = search_bytes(rows)
                expected.append((keyword, page))
        transport = FixtureTransport(pages)
        result = self.collect(transport)
        searches = [(url, op) for url, op in transport.calls if op.startswith("search:")]
        bodies = [(url, op) for url, op in transport.calls if op.startswith("body:")]
        self.assertEqual(len(searches), 4)
        self.assertEqual(len(bodies), 40)
        self.assertEqual(len(transport.calls), 44)
        for (url, _), (keyword, page) in zip(searches, expected):
            params = search_params(url)
            self.assertEqual(params["keyword"], keyword)
            self.assertEqual(params["type"], ["cmsArticleWebOld"])
            actual = params["param"]["cmsArticleWebOld"]
            self.assertEqual(actual["searchScope"], "default")
            self.assertEqual(actual["sort"], "time")
            self.assertEqual(actual["pageIndex"], page)
            self.assertEqual(actual["pageSize"], 10)
            self.assertEqual(actual["preTag"], "")
            self.assertEqual(actual["postTag"], "")
        self.assertEqual(len(result["search_rows"]), 40)
        self.assertEqual(len(result["documents"]), 40)

    def test_all_query_overlap_receipts_kept_but_one_body_request(self):
        pages = {
            f"search:{query}:{page}": search_bytes([search_row(1)])
            for query in ("neutral-ai", "neutral-labor") for page in (1, 2)
        }
        transport = FixtureTransport(pages)
        result = self.collect(transport)
        self.assertEqual(len(result["search_rows"]), 4)
        self.assertEqual(len(result["documents"]), 1)
        self.assertEqual(sum(op.startswith("body:") for _, op in transport.calls), 1)

    def test_known_outside_publishers_kept_without_body_requests(self):
        rows = [search_row(1, publisher="非冻结来源"), search_row(2, publisher="营销转载")]
        transport = FixtureTransport({"search:neutral-ai:1": search_bytes(rows)})
        result = self.collect(transport)
        self.assertEqual(len(result["search_rows"]), 2)
        self.assertEqual(len(result["documents"]), 0)
        self.assertFalse(any(op.startswith("body:") for _, op in transport.calls))

    def test_same_input_manual_runs_make_new_requests_not_cache(self):
        transport = FixtureTransport({"search:neutral-ai:1": search_bytes([search_row()])})
        first = self.collect(transport)
        first_calls = len(transport.calls)
        second = self.collect(transport)
        self.assertEqual(len(transport.calls), first_calls * 2)
        self.assertNotEqual(first["run_id"], second["run_id"])

    def test_arbitrary_candidate_url_never_reaches_transport(self):
        code = search_row()["code"]
        urls = [
            "https://127.0.0.1/a/" + code + ".html",
            "https://finance.eastmoney.com.evil/a/" + code + ".html",
            "https://user:pass@finance.eastmoney.com/a/" + code + ".html",
            "https://finance.eastmoney.com/a/" + code + ".html?token=secret",
            "https://finance.eastmoney.com/a/" + code + ".html#fragment",
            "http://localhost/private",
        ]
        rows = [search_row(n + 1, url=url) for n, url in enumerate(urls)]
        transport = FixtureTransport({"search:neutral-ai:1": search_bytes(rows)})
        result = self.collect(transport)
        self.assertEqual(len(result["search_rows"]), len(rows))
        self.assertFalse(any(op.startswith("body:") for _, op in transport.calls))

    def test_all_rows_survive_malformed_missing_unknown_and_duplicates(self):
        missing_publisher = search_row(2)
        missing_publisher.pop("mediaName")
        rows = [
            search_row(1), search_row(1), missing_publisher,
            search_row(3, publisher=None), search_row(4, publisher=["中国证券报"]),
            search_row(5, publisher="非冻结来源"), None, "malformed", {"code": "bad"},
        ]
        transport = FixtureTransport({"search:neutral-ai:1": search_bytes(rows)})
        result = self.collect(transport)
        self.assertEqual([row["raw_row"] for row in result["search_rows"]], rows)
        self.assertEqual([row["provider_rank"] for row in result["search_rows"]], list(range(1, 10)))
        docs = {doc["id"]: doc for doc in result["documents"]}
        self.assertGreaterEqual(len(docs), 4)
        self.assertEqual(sum(op.startswith("body:") for _, op in transport.calls), 1)
        publisher_states = [doc["publisher_scope_status"] for doc in docs.values()]
        self.assertGreaterEqual(sum("unknown" in value for value in publisher_states), 3)

    def test_http_refusals_stop_and_save_raw_receipts_without_retry(self):
        for code in (401, 403, 429):
            with self.subTest(http_status=code):
                scenario_root = self.root / ("http-" + str(code))
                transport = FixtureTransport({"search:neutral-ai:1": (code, b"refused fixture")})
                result = self.module.collect(
                    scenario_root, transport=transport, clock=lambda: NOW, contract_path=self.contract,
                )
                self.assertEqual(len(transport.calls), 1)
                self.assertEqual(len(result["requests"]), 1)
                self.assertEqual(result["requests"][0]["http_status"], code)
                self.assertNotEqual(result["requests"][0]["status"], "ok")
                self.assertEqual(len(result["search_pages"]), 4)
                self.assertTrue(all(page["status"] != "ok" for page in result["search_pages"]))
                directory = scenario_root / ".private-social/ai-labor-probe/runs" / result["run_id"]
                self.assertEqual((directory / "raw/001.raw").read_bytes(), b"refused fixture")
                for filename in ("result.json", "requests.json", "receipt.json", "search_rows.json", "review_staging.json"):
                    self.assertTrue((directory / filename).is_file(), filename)
                saved = json.loads((directory / "result.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["requests"], result["requests"])

    def test_failed_body_preserves_candidate_and_stops_rest_without_substitution(self):
        rows = [search_row(1), search_row(2)]
        operation = "body:em:" + rows[0]["code"]
        transport = FixtureTransport(
            {"search:neutral-ai:1": search_bytes(rows)},
            {operation: (403, b"body access denied")},
        )
        result = self.collect(transport)
        body_ops = [op for _, op in transport.calls if op.startswith("body:")]
        self.assertEqual(body_ops, [operation])
        self.assertEqual(len(result["documents"]), 2)
        self.assertTrue(all(doc["body_fetch_status"] != "ok" for doc in result["documents"]))
        raw_files = list((self.root / ".private-social/ai-labor-probe/runs" / result["run_id"] / "raw").glob("*.raw"))
        self.assertIn(b"body access denied", [path.read_bytes() for path in raw_files])

    def test_timeout_receipt_preserves_failure_and_all_planned_slots(self):
        transport = FixtureTransport({"search:neutral-ai:1": TimeoutError("fixture timeout")})
        result = self.collect(transport)
        self.assertGreaterEqual(len(transport.calls), 1)
        self.assertLessEqual(len(transport.calls), 4)
        self.assertEqual(len(result["requests"]), len(transport.calls))
        self.assertNotEqual(result["requests"][0]["status"], "ok")
        self.assertEqual(result["requests"][0]["error_type"], "TimeoutError")
        self.assertEqual(len(result["search_pages"]), 4)
        self.assertFalse(result["coverage"]["prefix_search_complete"])
        self.assertFalse(result["coverage"]["denominator_known"])
        directory = self.root / ".private-social/ai-labor-probe/runs" / result["run_id"]
        self.assertTrue((directory / "receipt.json").is_file())
        self.assertEqual((directory / "raw/001.raw").read_bytes(), b"")

    def test_same_named_run_refuses_to_overwrite_saved_result(self):
        transport = FixtureTransport({"search:neutral-ai:1": search_bytes([search_row()])})
        result = self.collect(transport, run_id="fixture-immutable")
        directory = self.root / ".private-social/ai-labor-probe/runs" / result["run_id"]
        paths = list(directory.rglob("*"))
        saved = {str(path.relative_to(directory)): sha256(path.read_bytes()).hexdigest() for path in paths if path.is_file()}
        calls = len(transport.calls)
        with self.assertRaises((ValueError, FileExistsError)):
            self.collect(transport, run_id="fixture-immutable")
        self.assertEqual(len(transport.calls), calls)
        self.assertEqual(saved, {str(path.relative_to(directory)): sha256(path.read_bytes()).hexdigest() for path in paths if path.is_file()})

    def test_unsafe_run_id_fails_before_transport(self):
        transport = FixtureTransport()
        for run_id in ("../elsewhere", "a/b", "a\\b", ".hidden", "x" * 81):
            with self.subTest(run_id=run_id), self.assertRaises(ValueError):
                self.collect(transport, run_id=run_id)
        self.assertEqual(transport.calls, [])

    def test_oversize_page_retains_all_rows_and_never_silently_truncates(self):
        rows = [search_row(n) for n in range(1, 12)]
        transport = FixtureTransport({"search:neutral-ai:1": search_bytes(rows)})
        result = self.collect(transport)
        self.assertEqual(len(result["search_rows"]), 11)
        self.assertEqual([row["raw_row"] for row in result["search_rows"]], rows)
        self.assertNotEqual(result["search_pages"][0]["status"], "ok")

    def test_public_export_never_embeds_captured_fulltext_or_raw_rows(self):
        unique = "私有正文测试唯一标识_非搜索摘要_123456"
        row = search_row()
        transport = FixtureTransport(
            {"search:neutral-ai:1": search_bytes([row])},
            {"body:em:" + row["code"]: article_bytes(body=unique)},
        )
        result = self.collect(transport)
        summary = self.module.public_summary(result)
        rendered = json.dumps(summary, ensure_ascii=False)
        self.assertNotIn(unique, rendered)
        self.assertNotIn('"raw_row"', rendered)
        self.assertNotIn('"body_text"', rendered)

    def test_empty_schema_is_not_unknown_schema_or_known_zero_denominator(self):
        empty = self.collect(FixtureTransport())
        self.assertEqual(len(empty["requests"]), 2)
        self.assertEqual([page["status"] for page in empty["search_pages"]], [
            "verified_empty", "not_attempted_after_verified_empty_page",
            "verified_empty", "not_attempted_after_verified_empty_page",
        ])
        self.assertTrue(empty["coverage"]["prefix_search_complete"])
        self.assertFalse(empty["coverage"]["denominator_known"])
        self.assertIsNone(empty["coverage"]["eligible_denominator"])
        self.assertTrue(all(value is None for value in empty["metrics"].values()))
        for body in (b"{}", b"<html>login</html>", b'{"result":{"cmsArticleWebOld":{}}}'):
            transport = FixtureTransport({"search:neutral-ai:1": body})
            unknown = self.collect(transport)
            self.assertEqual(len(transport.calls), 1)
            self.assertEqual(unknown["search_pages"][0]["status"], "invalid_search_schema_not_empty")
            self.assertFalse(unknown["coverage"]["prefix_search_complete"])
            self.assertIsNone(unknown["coverage"]["eligible_denominator"])
            self.assertTrue(all(value is None for value in unknown["metrics"].values()))

    def test_descending_order_required_within_and_across_pages(self):
        cases = [
            {
                "search:neutral-ai:1": search_bytes([
                    search_row(1, date="2026-10-15 14:29:00"),
                    search_row(2, date="2026-10-15 14:30:00"),
                ])
            },
            {
                "search:neutral-ai:1": search_bytes([search_row(1, date="2026-10-15 14:29:00")]),
                "search:neutral-ai:2": search_bytes([search_row(2, date="2026-10-15 14:30:00")]),
            },
        ]
        for pages in cases:
            with self.subTest(operations=list(pages)):
                result = self.collect(FixtureTransport(pages))
                self.assertEqual(len(result["search_rows"]), 2)
                self.assertFalse(result["coverage"]["provider_date_order_verified"])
                self.assertIn("provider_sort_or_time_unknown", result["coverage"]["gate_reasons"])
                self.assertIsNone(result["metrics"]["A_probe_snapshot"])

    def test_search_seconds_do_not_become_independently_verified_page_seconds(self):
        parsed = self.module.parse_body(article_bytes(), ["2026-10-15T14:30:15+08:00"])
        self.assertEqual(parsed["page_publication_minute"], "2026-10-15T14:30:00+08:00")
        self.assertEqual(parsed["published_at"], "2026-10-15T14:30:00+08:00")
        self.assertEqual(parsed["publication_precision"], "minute")
        self.assertFalse(parsed["provider_second_precision_independently_verified"])
        self.assertFalse(parsed["publication_time_conflict"])
        self.assertFalse(parsed["body_complete"])
        self.assertFalse(parsed["quote_eligible"])
        self.assertIsNone(parsed["edited_at"])
        self.assertNotEqual(parsed["published_at"], NOW)

    def test_page_provider_conflict_or_edit_only_metadata_stays_unresolved(self):
        fixtures = [
            (article_bytes(page_time="2026年10月15日 14:31"), ["2026-10-15T14:30:15+08:00"]),
            (article_bytes(), ["2026-10-15T14:30:15+08:00", "2026-10-15T14:31:15+08:00"]),
            (article_bytes(page_time="编辑于2026年10月15日 14:30"), ["2026-10-15T14:30:15+08:00"]),
        ]
        for raw, search_times in fixtures:
            with self.subTest(raw=raw[:50], search_times=search_times):
                parsed = self.module.parse_body(raw, search_times)
                self.assertIsNone(parsed["published_at"])
                self.assertEqual(parsed["publication_precision"], "unknown")
                self.assertIsNone(parsed["edited_at"])
                self.assertFalse(parsed["provider_second_precision_independently_verified"])

    def test_missing_date_and_unknown_publisher_close_denominator_gate(self):
        rows = [search_row(1, date=None), search_row(2, publisher=None)]
        result = self.collect(FixtureTransport({"search:neutral-ai:1": search_bytes(rows)}))
        self.assertEqual(len(result["search_rows"]), 2)
        self.assertFalse(result["coverage"]["provider_date_order_verified"])
        self.assertFalse(result["coverage"]["denominator_known"])
        self.assertIsNone(result["coverage"]["eligible_denominator"])
        self.assertTrue(result["coverage"]["potential_unknown_frame_documents"])
        self.assertIn("unknown_potential_frame_members", result["coverage"]["gate_reasons"])
        self.assertTrue(all(value is None for value in result["metrics"].values()))

    def test_no_automatic_semantics_or_baseline_from_successful_body_capture(self):
        result = self.collect(FixtureTransport({"search:neutral-ai:1": search_bytes([search_row()])}))
        self.assertEqual(result["baseline_status"], "not_validated")
        self.assertFalse(result["coverage"]["denominator_known"])
        self.assertEqual(result["model_calls"], 0)
        self.assertEqual(result["production_writes"], 0)
        self.assertFalse(result["schedule_created"])
        self.assertEqual(result["time_unit"], "actual_manual_retrieval_snapshot_not_publication_day_flow")
        for doc in result["documents"]:
            self.assertIsNone(doc["domain_eligible"])
            self.assertIsNone(doc["target_membership"])
            self.assertIsNone(doc["author_stance"])
            self.assertFalse(doc["metric_eligible"])
            self.assertFalse(doc["publisher_verified"])
        self.assertTrue(all(value is None for value in result["metrics"].values()))

    def test_refusal_persists_across_new_run_ids_without_network(self):
        denied = FixtureTransport({"search:neutral-ai:1": (403, b"denied")})
        first = self.collect(denied)
        second_transport = FixtureTransport()
        second = self.collect(second_transport)
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertEqual(second_transport.calls, [])
        self.assertEqual(second["requests"], [])
        self.assertEqual(second["status"], "blocked_persistent_refusal_hold")
        self.assertFalse(second["coverage"]["denominator_known"])
        self.assertTrue(all(page["status"] == "not_attempted_persistent_refusal_hold" for page in second["search_pages"]))

    def test_interruption_keeps_partial_receipt_and_never_claims_empty(self):
        transport = FixtureTransport({"search:neutral-ai:1": KeyboardInterrupt()})
        with self.assertRaises(KeyboardInterrupt):
            self.collect(transport, run_id="interrupted-fixture")
        directory = self.root / ".private-social/ai-labor-probe/runs/interrupted-fixture"
        saved = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "interrupted_partial_preserved")
        self.assertEqual(saved["requests"][0]["status"], "interrupted")
        self.assertEqual(saved["requests"][0]["error_type"], "KeyboardInterrupt")
        self.assertTrue(all(page["status"] != "verified_empty" for page in saved["search_pages"]))
        self.assertFalse(saved["coverage"]["denominator_known"])

    def test_saved_integrity_read_detects_raw_mutation_without_recollection(self):
        transport = FixtureTransport({"search:neutral-ai:1": search_bytes([search_row()])})
        result = self.collect(transport)
        saved = self.module.read_saved(self.root, result["run_id"])
        self.assertEqual(saved["run_id"], result["run_id"])
        calls = len(transport.calls)
        directory = self.root / ".private-social/ai-labor-probe/runs" / result["run_id"]
        (directory / "raw/001.raw").write_bytes(b"corrupted")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            self.module.read_saved(self.root, result["run_id"])
        self.assertEqual(len(transport.calls), calls)

    def test_future_provider_and_page_minute_close_time_gate(self):
        future = "2026-10-16T14:30:15+08:00"
        raw = article_bytes(page_time="2026年10月16日 14:30")
        parsed = self.module.parse_body(raw, [future], captured_at=NOW)
        self.assertTrue(parsed["page_publication_chronology"]["future_minute_conflict"])
        self.assertTrue(parsed["publication_time_conflict"])
        self.assertIsNone(parsed["published_at"])
        self.assertEqual(parsed["publication_precision"], "unknown")
        row = search_row(date="2026-10-16 14:30:15")
        transport = FixtureTransport(
            {"search:neutral-ai:1": search_bytes([row])}, {"body:em:" + row["code"]: raw},
        )
        result = self.collect(transport)
        self.assertTrue(result["search_rows"][0]["provider_publication_chronology"]["future_minute_conflict"])
        self.assertTrue(result["documents"][0]["provider_publication_time_conflict"])
        self.assertIn(row["code"], result["coverage"]["unresolved_publication_time_documents"][0])
        self.assertFalse(result["coverage"]["denominator_known"])
        self.assertIsNone(result["metrics"]["A_probe_snapshot"])

    def test_provider_later_seconds_within_capture_minute_remain_precision_unknown(self):
        chronology = self.module.time_chronology("2026-10-15T21:22:59+08:00", NOW)
        self.assertEqual(chronology["status"], "provider_second_after_capture_same_minute_precision_unverified")
        self.assertFalse(chronology["future_minute_conflict"])
        parsed = self.module.parse_body(
            article_bytes(page_time="2026年10月15日 21:22"),
            ["2026-10-15T21:22:59+08:00"], captured_at=NOW,
        )
        self.assertEqual(parsed["published_at"], "2026-10-15T21:22:00+08:00")
        self.assertEqual(parsed["publication_precision"], "minute")
        self.assertFalse(parsed["provider_second_precision_independently_verified"])
        self.assertFalse(parsed["publication_time_conflict"])

    def test_body_refusal_stops_same_provider_even_for_other_approved_host(self):
        first, second = search_row(1), search_row(2)
        second["url"] = second["url"].replace("finance.eastmoney.com", "stock.eastmoney.com")
        operation = "body:em:" + first["code"]
        transport = FixtureTransport(
            {"search:neutral-ai:1": search_bytes([first, second])},
            {operation: (403, b"provider denied")},
        )
        result = self.collect(transport)
        self.assertEqual([op for _, op in transport.calls if op.startswith("body:")], [operation])
        self.assertEqual(len(result["documents"]), 2)
        self.assertFalse(result["coverage"]["denominator_known"])
        self.assertFalse(result["documents"][1]["body_text"])


if __name__ == "__main__":
    unittest.main()
