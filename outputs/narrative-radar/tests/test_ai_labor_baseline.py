"""Product boundary tests: immutable sample, exact citations, manual-only intake."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
import sys
from unittest.mock import patch

from backend.collection import ai_labor_daily as daily
from backend.product import ai_labor_baseline as module


ROOT = Path(__file__).resolve().parents[1]
WHEN = "2026-10-15T13:00:00+08:00"
IN_WINDOW = "2026-10-15T21:10:00+08:00"


class Tracking:
    def get_watch(self, identifier):
        return {**deepcopy(module.FROZEN_DEFINITION), "id": identifier, "title": "允许用户后来修改标题", "revision": 2}


class BaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parent = module.parent_saved(ROOT, "ai-labor-expanded-20261015-01")
        cls.repair = module.repair_saved(ROOT, "ai-labor-repair-20261015-01")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in module.PINNED:
            destination = self.root / module.ARTIFACTS / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / module.ARTIFACTS / name, destination)
        target = self.root / daily.CONTRACT_RELATIVE
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / daily.CONTRACT_RELATIVE, target)
        self.parent_patch = patch.object(module, "parent_saved", return_value=deepcopy(self.parent))
        self.repair_patch = patch.object(module, "repair_saved", return_value=deepcopy(self.repair))
        self.parent_reader = self.parent_patch.start()
        self.repair_reader = self.repair_patch.start()
        self.addCleanup(self.parent_patch.stop)
        self.addCleanup(self.repair_patch.stop)
        self.adapter = module.AILaborBaseline(self.root, Tracking(), clock=lambda: WHEN)

    def _view(self):
        return self.adapter.view(module.WATCH_ID)

    def _rewrite_review_with_test_pin(self, modify):
        path = self.root / module.ARTIFACTS / "reference_review_v03_final.json"
        value = json.loads(path.read_text(encoding="utf8"))
        modify(value)
        raw = json.dumps(value, ensure_ascii=False).encode()
        path.write_bytes(raw)
        pins = {**module.PINNED, path.name: sha256(raw).hexdigest()}
        return patch.object(module, "PINNED", pins)

    def _finish(self, job):
        for _ in range(200):
            value = self.adapter.job(module.WATCH_ID, job["id"])["job"]
            if value["status"] != "running":
                return value
            time.sleep(.01)
        self.fail("Manual job did not terminate")

    def test_exact_reference_ids_counts_and_no_network_on_view(self):
        with patch.object(daily, "collect", side_effect=AssertionError("network forbidden")):
            value = self._view()
        self.assertEqual(len(value["documents"]), 66)
        self.assertEqual((value["coverage"]["numerator"], value["coverage"]["denominator"]), (11, 24))
        self.assertEqual(value["coverage"]["original_body_captured"], 56)
        self.assertEqual(value["coverage"]["reported_publisher_labels"], 35)
        self.assertEqual(value["baseline"]["title_zh"], "AI会替代人类工作")
        self.assertFalse(value["baseline"]["is_supporter_share"])
        self.assertEqual(value["daily"]["point_count"], 0)
        self.assertEqual(value["daily"]["points"], [])
        self.assertFalse(value["daily"]["draw_continuous_line"])
        self.assertEqual(len(value["coverage"]["search_pages"]), 8)
        self.assertEqual(sum(x["candidate_rows"] for x in value["coverage"]["query_age_spans"].values()), 80)
        encoded = json.dumps(value, ensure_ascii=False)
        for private in ("private_run_dir", "private_response_file", "public_summary_path", "body_text", ".private-social"):
            self.assertNotIn(private, encoded)

    def test_every_reader_quote_matches_exact_body_and_repairs_keep_true_clock(self):
        view = self._view()
        spans = 0
        for doc in view["documents"]:
            result = self.adapter.document(module.WATCH_ID, doc["id"])["document"]
            for quote in result["quotes"]:
                self.assertEqual(result["body"][quote["start"]:quote["end"]], quote["text"])
                self.assertEqual(quote["body_hash"], sha256(result["body"].encode()).hexdigest())
                spans += 1
            self.assertIsNone(result["edited_at"])
            self.assertFalse(result["body_complete"])
            if result["repaired"]:
                self.assertTrue(result["available_at"].startswith("2026-10-15T12:36:"))
                self.assertTrue(result["review_released_at"].startswith("2026-10-15T12:42:"))
        self.assertEqual(spans, 140)

    def test_targeted_only_and_wrong_topic_and_path_ids_rejected(self):
        targeted = next(d["id"] for d in self.parent["documents"] if "reference" not in d["pool_memberships"])
        for identity in (targeted, "../../config/social.local.json", "em:unknown"):
            with self.assertRaises(ValueError):
                self.adapter.document(module.WATCH_ID, identity)
        with self.assertRaises(ValueError):
            self.adapter.view("topic-other")
        with self.assertRaises(ValueError):
            self.adapter.job("topic-other", "ai-labor-job-" + "a" * 24)
        with self.assertRaises(ValueError):
            self.adapter.job(module.WATCH_ID, "../../credentials")

    def test_missing_watch_rejected_even_if_id_matches(self):
        self.adapter.tracking.get_watch = lambda identifier: None
        with self.assertRaises(ValueError):
            self._view()

    def test_semantic_definition_change_keeps_history_but_blocks_daily_start(self):
        original = self.adapter.tracking.get_watch(module.WATCH_ID)
        self.adapter.tracking.get_watch = lambda _: {**original, "proposition": "AI主要创造新岗位", "revision": 3}
        view = self._view()
        self.assertFalse(view["definition_scope"]["current_matches"])
        self.assertEqual(view["definition_scope"]["bound_definition_revision"], 2)
        self.assertEqual(view["coverage"]["numerator"], 11)
        self.assertTrue(view["daily"]["collection_blocked_by_definition"])
        self.assertFalse(view["daily"]["preview"]["can_start"])
        self.assertEqual(self.adapter.document(module.WATCH_ID, view["documents"][0]["id"])["watch_id"], module.WATCH_ID)
        with self.assertRaisesRegex(ValueError, "定义已变化"):
            self.adapter.start(module.WATCH_ID, "2026-10-15")

    def test_etf_association_title_and_reason_changes_do_not_disable_fixed_claim(self):
        original = self.adapter.tracking.get_watch(module.WATCH_ID)
        self.adapter.tracking.get_watch = lambda _: {**original, "symbols": ["512480.SH"], "title": "新显示标题", "reason": "新的业务联系", "revision": 8}
        self.assertTrue(self._view()["definition_scope"]["current_matches"])

    def test_pinned_file_tampering_is_error_not_empty_success(self):
        path = self.root / module.ARTIFACTS / "baseline_point_v03.json"
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "校验失败"):
            self._view()

    def test_quote_offset_and_hash_mismatch_rejected(self):
        def modify(value):
            value["records"][0]["document_quotes"][0]["start"] += 1
        with self._rewrite_review_with_test_pin(modify):
            with self.assertRaisesRegex(ValueError, "引用位置"):
                self._view()
        self.repair_reader.return_value["documents"][0]["body_text"] += "篡改"
        with self.assertRaises(ValueError):
            self._view()

    def test_reference_membership_id_tampering_rejected(self):
        def modify(value):
            value["records"][0]["id"] = "em:targeted-only"
        with self._rewrite_review_with_test_pin(modify):
            with self.assertRaisesRegex(ValueError, "66个"):
                self._view()

    def test_repair_availability_cannot_be_backdated(self):
        self.repair_reader.return_value["documents"][0]["available_at"] = "2026-10-15T11:52:00+08:00"
        with self.assertRaisesRegex(ValueError, "不能回填"):
            self._view()

    def test_out_of_window_click_zero_requests_and_no_daily_claim(self):
        with patch.object(daily.NewsClientV03, "get", side_effect=AssertionError("no request allowed")):
            job = self.adapter.start(module.WATCH_ID, "2026-10-15")["job"]
            result = self._finish(job)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"]["status"], "timing_not_in_window")
        self.assertEqual(result["result"]["request_count"], 0)
        self.assertEqual(result["result"]["new_network_requests"], 0)
        self.assertFalse((self.root / daily.BASE / "days/2026-10-15.daily.json").exists())
        view = self._view()
        self.assertEqual(len(view["daily"]["runs"]), 1)
        self.assertEqual(view["daily"]["point_count"], 0)
        self.assertFalse(view["daily"]["runs"][0]["daily_slot_reserved"])
        encoded = json.dumps(result)
        self.assertNotIn("private_", encoded)

    def test_running_repeated_click_reuses_job_and_reopen_recovers_poll(self):
        started, release = threading.Event(), threading.Event()
        def collect(*args, **kwargs):
            started.set()
            release.wait(3)
            return daily.collect(*args, **kwargs)
        self.adapter.collector = collect
        first = self.adapter.start(module.WATCH_ID, "2026-10-15")["job"]
        self.assertTrue(started.wait(1))
        second = self.adapter.start(module.WATCH_ID, "2026-10-15")["job"]
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self._view()["daily"]["active_job"]["id"], first["id"])
        release.set()
        self.assertEqual(self._finish(first)["status"], "completed")

    def test_collector_failure_is_terminal_and_preserved_not_auto_retried(self):
        calls = []
        def fail(*args, **kwargs):
            calls.append(True)
            raise ValueError("raw ledger incomplete at private path should never be returned")
        self.adapter.collector = fail
        first = self.adapter.start(module.WATCH_ID, "2026-10-15")["job"]
        final = self._finish(first)
        self.assertEqual(final["status"], "failed")
        self.assertEqual(final["error"]["type"], "ValueError")
        self.assertNotIn("private path", json.dumps(final))
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.adapter.job(module.WATCH_ID, first["id"])["job"], final)

    def test_persist_failure_does_not_leave_phantom_running_job(self):
        with patch.object(self.adapter, "_persist_job", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.adapter.start(module.WATCH_ID, "2026-10-15")
        self.assertFalse(self.adapter.jobs)

    def test_missing_parser_dependency_fails_before_collector_job_or_day_claim(self):
        collector = patch.object(self.adapter, "collector")
        with collector as attempted, patch.dict(sys.modules, {"bs4": None}):
            with self.assertRaisesRegex(module.AILaborRuntimeError, "运行环境配置不完整"):
                self.adapter.start(module.WATCH_ID, "2026-10-15")
            attempted.assert_not_called()
        self.assertFalse(self.adapter.jobs)
        self.assertFalse(self.adapter.job_directory.exists())
        self.assertFalse((self.root / daily.BASE / "days").exists())
        self.assertFalse((self.root / daily.BASE / "timing_rejections").exists())

    def test_broken_css_parser_fails_preflight_before_any_collector(self):
        with patch("backend.collection.ai_labor_probe.parse_body", side_effect=ImportError("soupsieve missing")), \
                patch.object(self.adapter, "collector") as attempted:
            with self.assertRaises(module.AILaborRuntimeError):
                self.adapter.start(module.WATCH_ID, "2026-10-15")
            attempted.assert_not_called()
        self.assertFalse(self.adapter.jobs)
        self.assertFalse((self.root / daily.BASE).exists())

    def test_corrupt_daily_slot_is_explicit_history_error_not_empty_day(self):
        slots = self.root / daily.BASE / "days"
        slots.mkdir(parents=True)
        (slots / "2026-10-15.daily.json").write_text(json.dumps({"run_id": "wrong", "contract_sha256": daily.CONTRACT_SHA256,
                                                              "target_date": "2026-10-15", "attempt_class": "daily"}))
        value = self._view()
        self.assertEqual(len(value["daily"]["history_errors"]), 1)
        self.assertTrue(value["daily"]["preview"]["same_day_class_receipt_exists"])
        self.assertEqual(value["daily"]["point_count"], 0)
        final = self._finish(self.adapter.start(module.WATCH_ID, "2026-10-15")["job"])
        self.assertEqual(final["status"], "failed")
        self.assertTrue((slots / "2026-10-15.daily.json").exists())

    def test_finished_job_receipt_survives_new_adapter_without_recollect(self):
        first = self.adapter.start(module.WATCH_ID, "2026-10-15")["job"]
        final = self._finish(first)
        fresh = module.AILaborBaseline(self.root, Tracking(), clock=lambda: WHEN,
                                       collector=lambda *a, **k: self.fail("not a start"))
        self.assertEqual(fresh.job(module.WATCH_ID, first["id"])["job"], final)


if __name__ == "__main__":
    unittest.main()
