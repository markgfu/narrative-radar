"""Offline two-pool acquisition mechanics, not semantics or news coverage."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.collection import ai_labor_expanded as module
from tests.test_ai_labor_probe import (
    FixtureTransport, NOW, article_bytes, search_bytes, search_params, search_row,
)

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "config/ai_labor_panel_v02.json"


class AILaborExpandedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.contract = self.root / "contract.json"
        self.contract.write_bytes(FROZEN.read_bytes())

    def tearDown(self):
        self.tmp.cleanup()

    def collect(self, transport, run_id=None):
        return module.collect(self.root, transport=transport, clock=lambda: NOW,
                              contract_path=self.contract, run_id=run_id)

    def test_contract_tamper_rejected_before_requests(self):
        changed = json.loads(self.contract.read_text(encoding="utf8"))
        changed["pools"][0]["queries"][0]["keyword"] = "AI 替代工作"
        self.contract.write_text(json.dumps(changed, ensure_ascii=False), encoding="utf8")
        transport = FixtureTransport()
        with self.assertRaises(ValueError):
            self.collect(transport)
        self.assertEqual(transport.calls, [])

    def test_preview_exact_pools_queries_and_budgets_without_requests(self):
        plan = module.preview(self.root, self.contract)
        self.assertEqual(plan["network_requests"], 0)
        self.assertEqual(plan["request_bounds"], {"search": 14, "body": 140, "total": 154})
        slots = plan["search_plan"]
        self.assertEqual(len(slots), 14)
        self.assertEqual([s["keyword"] for s in slots[:8]], [q for q in module.REFERENCE_QUERIES for _ in (1, 2)])
        self.assertEqual([s["keyword"] for s in slots[8:]], list(module.DISCOVERY_QUERIES))
        for slot in slots:
            data = search_params(slot["url"])
            self.assertEqual(data["keyword"], slot["keyword"])
            param = data["param"]["cmsArticleWebOld"]
            self.assertEqual((param["sort"], param["pageSize"], param["pageIndex"]), ("time", 10, slot["page"]))

    def test_complete_140_rows_all_publishers_and_bodies_within_154_requests(self):
        pages, number = {}, 0
        for slot in module.preview(self.root, self.contract)["search_plan"]:
            rows = []
            for _ in range(10):
                number += 1
                rows.append(search_row(number, publisher="未验证媒体" + str(number)))
            pages[f"search:{slot['query_id']}:{slot['page']}"] = search_bytes(rows)
        transport = FixtureTransport(pages)
        # Other tests exercise atomic receipts. This case isolates the full
        # request budget without rewriting its large mock result 300 times.
        with patch.object(module.AILaborExpanded, "_persist", return_value=None):
            result = self.collect(transport)
        self.assertEqual(len(transport.calls), 154)
        self.assertEqual(len(result["search_rows"]), 140)
        self.assertEqual(len(result["documents"]), 140)
        self.assertEqual(sum(bool(d["body_text"]) for d in result["documents"]), 140)
        self.assertTrue(result["coverage"]["pools"]["reference"]["prefix_search_complete"])
        self.assertTrue(result["coverage"]["pools"]["targeted_discovery"]["prefix_search_complete"])
        self.assertFalse(result["coverage"]["denominator_known"])
        self.assertTrue(all(v is None for v in result["metrics"].values()))

    def test_overlap_preserves_both_memberships_and_all_rows_with_one_body(self):
        row = search_row(1, publisher="人民财讯")
        pages = {"search:ref-1:1": search_bytes([row]), "search:target-1:1": search_bytes([row])}
        transport = FixtureTransport(pages)
        result = self.collect(transport)
        self.assertEqual(len(result["search_rows"]), 2)
        self.assertEqual(len(result["documents"]), 1)
        doc = result["documents"][0]
        self.assertEqual(doc["pool_memberships"], ["reference", "targeted_discovery"])
        self.assertEqual(len(doc["query_memberships"]), 2)
        self.assertEqual(sum(op.startswith("body:") for _, op in transport.calls), 1)
        self.assertEqual(doc["publisher_reported"], "人民财讯")
        self.assertFalse(doc["publisher_verified"])

    def test_unknown_publishers_are_not_filtered_or_inferred(self):
        rows = [search_row(1, publisher=None), search_row(2, publisher=["中国证券报"]),
                search_row(3, publisher="证券时报网"), None, "malformed", {"code": "bad"}]
        transport = FixtureTransport({"search:ref-1:1": search_bytes(rows)})
        result = self.collect(transport)
        self.assertEqual([r["raw_row"] for r in result["search_rows"]], rows)
        self.assertEqual(len(result["documents"]), 6)
        self.assertEqual(sum(op.startswith("body:") for _, op in transport.calls), 3)
        self.assertTrue(all(d["domain_eligible"] is None for d in result["documents"]))

    def test_targeted_only_never_becomes_reference_member(self):
        result = self.collect(FixtureTransport({"search:target-3:1": search_bytes([search_row()])}))
        self.assertEqual(result["documents"][0]["pool_memberships"], ["targeted_discovery"])
        self.assertEqual(result["coverage"]["pools"]["reference"]["unique_provider_identities"], 0)
        self.assertEqual(result["coverage"]["pools"]["targeted_discovery"]["metric_status"], "purposive_discovery_no_attention_denominator")

    def test_missing_or_unsafe_url_is_retained_and_not_requested(self):
        rows = [search_row(1, url="https://127.0.0.1/private"), search_row(2, url=None),
                search_row(3, url="https://finance.eastmoney.com/a/202610150000000003.html?secret=1")]
        transport = FixtureTransport({"search:ref-1:1": search_bytes(rows)})
        result = self.collect(transport)
        self.assertEqual(len(result["search_rows"]), 3)
        self.assertFalse(any(op.startswith("body:") for _, op in transport.calls))
        self.assertEqual(len(result["coverage"]["pools"]["reference"]["missing_captured_body_documents"]), 3)

    def test_provider_refusal_shared_hold_prevents_later_run_and_cross_host(self):
        rows = [search_row(1), search_row(2)]
        rows[1]["url"] = rows[1]["url"].replace("finance.", "stock.")
        first_body = "body:em:" + rows[0]["code"]
        transport = FixtureTransport({"search:ref-1:1": search_bytes(rows)}, {first_body: (403, b"refused")})
        result = self.collect(transport, "refused")
        self.assertEqual([op for _, op in transport.calls if op.startswith("body:")], [first_body])
        self.assertEqual(result["documents"][1]["body_fetch_status"], "not_attempted_provider_stopped")
        self.assertTrue((self.root / ".private-social/ai-labor-probe/refusal_hold.json").exists())
        second = FixtureTransport()
        blocked = self.collect(second, "new-panel-id-cannot-bypass")
        self.assertEqual(second.calls, [])
        self.assertEqual(blocked["status"], "blocked_persistent_refusal_hold")

    def test_existing_v1_hold_blocks_before_any_request(self):
        path = self.root / ".private-social/ai-labor-probe/refusal_hold.json"
        path.parent.mkdir(parents=True)
        path.write_text('{"active":true}', encoding="utf8")
        transport = FixtureTransport()
        result = self.collect(transport)
        self.assertEqual(transport.calls, [])
        self.assertTrue(all(s["status"] == "not_attempted_persistent_refusal_hold" for s in result["search_pages"]))

    def test_empty_stops_only_same_query_and_bad_schema_is_unknown_not_empty(self):
        empty = self.collect(FixtureTransport())
        self.assertEqual(len(empty["requests"]), 10)
        self.assertTrue(empty["coverage"]["pools"]["reference"]["prefix_search_complete"])
        self.assertIsNone(empty["coverage"]["eligible_denominator"])
        bad_transport = FixtureTransport({"search:ref-1:1": b"{}"})
        bad = self.collect(bad_transport)
        self.assertEqual(len(bad_transport.calls), 1)
        self.assertEqual(bad["search_pages"][0]["status"], "invalid_search_schema_not_empty")
        self.assertFalse(bad["coverage"]["pools"]["reference"]["prefix_search_complete"])

    def test_oversize_retains_every_row_order_and_time_uncertainty(self):
        rows = [search_row(n, date="2026-10-16 10:30:00") for n in range(1, 12)]
        result = self.collect(FixtureTransport({"search:ref-1:1": search_bytes(rows)}))
        self.assertEqual(len(result["search_rows"]), 11)
        self.assertEqual(result["search_pages"][0]["status"], "oversized_response_invalid_all_rows_retained")
        self.assertTrue(all(d["provider_publication_time_conflict"] for d in result["documents"]))
        self.assertTrue(all(d["publication_precision"] == "unknown" for d in result["documents"]))
        self.assertFalse(result["coverage"]["pools"]["reference"]["prefix_search_complete"])

    def test_non_descending_dates_suppress_order_verification(self):
        rows = [search_row(1, date="2026-10-15 14:29:00"), search_row(2, date="2026-10-15 14:30:00")]
        result = self.collect(FixtureTransport({"search:ref-1:1": search_bytes(rows)}))
        self.assertEqual(result["search_pages"][0]["date_order_status"], "violates_descending_time")
        self.assertFalse(result["coverage"]["pools"]["reference"]["provider_date_order_verified"])

    def test_public_export_does_not_contain_raw_rows_or_fulltext(self):
        text = "私有原文独特标识_不得放入公开摘要_987654"
        row = search_row()
        result = self.collect(FixtureTransport({"search:ref-1:1": search_bytes([row])},
                              {"body:em:" + row["code"]: article_bytes(body=text)}))
        summary = json.dumps(module.public_summary(result), ensure_ascii=False)
        self.assertNotIn(text, summary)
        self.assertNotIn('"raw_row"', summary)
        self.assertNotIn('"body_text"', summary)
        path = Path(result["public_summary_path"]).with_name("all_candidate_metadata.jsonl")
        exported = path.read_text(encoding="utf8")
        self.assertNotIn(text, exported)
        self.assertNotIn('"raw_row"', exported)

    def test_receipt_integrity_source_copy_and_same_run_immutable(self):
        transport = FixtureTransport({"search:ref-1:1": search_bytes([search_row()])})
        result = self.collect(transport, "immutable")
        module.read_saved(self.root, "immutable")
        calls = len(transport.calls)
        directory = Path(result["private_run_dir"])
        before = {str(p.relative_to(directory)): sha256(p.read_bytes()).hexdigest() for p in directory.rglob("*") if p.is_file()}
        with self.assertRaises(FileExistsError):
            self.collect(transport, "immutable")
        self.assertEqual(calls, len(transport.calls))
        after = {str(p.relative_to(directory)): sha256(p.read_bytes()).hexdigest() for p in directory.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        (directory / "ai_labor_probe_helpers.py").write_text("tampered", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "source hash mismatch"):
            module.read_saved(self.root, "immutable")

    def test_interruption_preserves_raw_failure_and_all_planned_slots(self):
        with self.assertRaises(KeyboardInterrupt):
            self.collect(FixtureTransport({"search:ref-1:1": KeyboardInterrupt()}), "interrupted")
        directory = self.root / ".private-social/ai-labor-expanded/runs/interrupted"
        result = module.read_saved(self.root, "interrupted")
        self.assertEqual(result["status"], "interrupted_partial_preserved")
        self.assertEqual(result["requests"][0]["status"], "interrupted")
        self.assertEqual(len(result["search_pages"]), 14)
        self.assertFalse(result["coverage"]["denominator_known"])
        self.assertEqual((directory / "raw/001.raw").read_bytes(), b"")


if __name__ == "__main__":
    unittest.main()
