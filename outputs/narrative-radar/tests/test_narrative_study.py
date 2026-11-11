"""Cross-store study receipts and recovery; fixtures are not model evaluations."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import backend.product.narrative_study as module
from backend.product.knowledge_base import KnowledgeBase, passage_snapshot, search_snapshot
from backend.product.narrative_notes import NarrativeNotes
from backend.product.narrative_study import CASE_ID, CHECKS, NarrativeStudy, digest, process_liveness
from backend.product.narrative_tracking import NarrativeTracking
from tests.test_narrative_tracking import Monitor, Onboarding, Product, Registry, Research, doc


WHEN = "2026-10-14T20:00:00+08:00"
EXCERPT = "美国最大\n半导体\n设备制造商\n应用材料\n日前预计，未来几年公司营收将实现翻倍，但员工数量不会出现同等幅度的增长，这主要是因为公司正越来越多地借助\n人工智能\n（AI）工具开展产品研发、质量管控等工作。“未来几年，公司规模翻倍的同时，员工数量不会同步翻倍。”\n应用材料\n首席执行官Gary Dickerson在接受媒体采访时表示。\n"
BODY = "已采开头😀。" + "甲" * (1715 - len("已采开头😀。")) + EXCERPT + "\n后文。"


class NarrativeStudyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # The fixture has the real public quote and exact offsets, but its
        # surrounding article is explicitly generated test text.
        self.patcher = patch.object(module, "CASE_BODY_HASH", digest(BODY))
        self.patcher.start()
        self.source = {**doc(BODY, "em:202610133894391137", platform="eastmoney"),
                       "selection": dict(module.CASE_SELECTION), "body_kind": "saved_text"}
        self.source["title"] = "已保存新闻测试夹具"
        self.resolver_calls = []
        def resolver(selection):
            self.resolver_calls.append(deepcopy(selection))
            if selection != module.CASE_SELECTION:
                raise ValueError("Fixture source identity mismatch")
            return deepcopy(self.source)
        self.resolver = resolver
        self.product = Product([self.source, doc("人工智能可能提高研发效率，员工增长速度有待观察。", "x:456")])
        self.research = Research()
        self.tracking = NarrativeTracking(self.tmp.name, self.product, Onboarding(), Monitor(), self.research, Registry(), clock=lambda: WHEN)
        self.notes = NarrativeNotes(self.tmp.name, resolver, self.tracking, clock=lambda: WHEN)
        self.knowledge = KnowledgeBase(self.tmp.name, resolver, self.notes, clock=lambda: WHEN)
        self.study = NarrativeStudy(self.tmp.name, resolver, self.notes, self.tracking, self.knowledge, clock=lambda: WHEN)

    def tearDown(self):
        self.patcher.stop()
        self.tmp.cleanup()

    def created(self):
        return self.study.create()["study"]

    def saved(self, collect=True, use_agent=True):
        view = self.created()
        return self.study.save(view["study"]["id"], collect, use_agent, ["AI", "员工增长"])

    def extracted(self, view=None, report="note-fixture-run"):
        view = view or self.saved()
        note = view["note"]
        candidate = {"title": "AI辅助研发与员工增长", "proposition": "未来规模翻倍时，借助AI开展研发和质量管控可能使员工数量不会同比翻倍。",
                     "cause": "人工智能工具用于研发和质量管控", "effect": "员工数量不同比翻倍",
                     "condition": "公司规模或营收翻倍", "horizon": "未来几年", "stance": "reported",
                     "attribution": "首席执行官Gary Dickerson", "term_groups": [["人工智能", "AI"], ["员工", "人员"]],
                     "quote": note["text"], "start": 0, "end": len(note["text"])}
        answer = {"note_id": note["id"], "note_hash": note["note_hash"], "candidates": [candidate],
                  "limitations": ["原文是预计，不证明已经裁员、净就业减少或AI导致公司营收翻倍。"]}
        extraction = self.notes.add_extraction(note["id"], answer, report)["extraction"]
        return self.study.view(view["study"]["id"]), extraction

    def confirmed(self, view=None):
        view, extraction = self.extracted(view)
        return self.study.confirm(view["study"]["id"], extraction["id"], 0, ["159995.SZ", "510300.SH"],
                                  "关注半导体设备商用AI后的条件性人员变化，ETF关联待核。", {k: True for k in CHECKS})

    def observed(self, collect=True, use_agent=True):
        view = self.confirmed(self.saved(collect, use_agent))
        view = self.study.scan(view["study"]["id"])
        return self.study.observe(view["study"]["id"], "159995.SZ", view["study"]["revision"],
                                  "新闻晚于已保存末日收盘；目前看不到之后的日收盘，不能判断影响。")

    def chat_fixture(self, view):
        study_id = view["study"]["id"]
        brief = self.study.chat_context(study_id)
        snapshot = self.knowledge.snapshot(selected_id=brief["knowledge_item_id"])
        manifest = {"enabled": True, "revision": snapshot["revision"], "snapshot_id": snapshot["snapshot_id"],
                    "as_of": snapshot["as_of"], "item_count": 1, "can_read": True}
        context = {"chat_context_id": "test-context", "context_key": "test-key", "selection": {"kind": "knowledge", "id": brief["knowledge_item_id"]},
                   "action": "research", "study": brief, "knowledge": manifest, "dataset_id": "fixture", "as_of": WHEN}
        hit = search_snapshot(snapshot, "人工智能 员工")["matches"][0]
        passage = passage_snapshot(snapshot, hit["item_id"], hit["body_hash"], hit["start"], hit["end"])
        passage.update(library="knowledge", citation={k: passage[k] for k in ("start", "end", "quote")}, knowledge_snapshot_id=snapshot["snapshot_id"])
        receipts = [{"tool": "get_chat_context", "result": context},
                    {"tool": "search_knowledge", "result": {**search_snapshot(snapshot, "人工智能 员工"), "knowledge_snapshot_id": snapshot["snapshot_id"]}},
                    {"tool": "get_knowledge_passage", "result": passage}]
        citation = {k: passage[k] for k in ("library", "item_id", "body_hash", "start", "end", "quote", "url")}
        answer = {"chat_context_id": context["chat_context_id"], "answer_chinese": "这是有条件的未来预计；当前资料无法证明已经裁员，也不能判断ETF影响。",
                  "citations": [citation], "limitations": ["个人片段不是市场关注度的分母。"]}
        return context, answer, receipts

    def step(self, view, key):
        return next(s for s in view["steps"] if s["key"] == key)["status"]

    def test_empty_and_open_source_do_not_save_notes_or_invoke_models(self):
        with patch("subprocess.Popen") as model, patch("urllib.request.urlopen") as network:
            self.assertEqual(self.study.listing()["items"], [])
            view = self.created()
            self.assertEqual(view["source"]["excerpt"], EXCERPT)
            self.assertEqual(view["source"]["source_start"], 1715)
            self.assertEqual(view["source"]["source_end"], 1879)
            self.assertEqual(self.notes.list()["count"], 0)
            self.assertEqual(self.knowledge.state()["count"], 0)
            self.assertEqual(self.step(view, "save"), "available")
            self.assertEqual(self.step(view, "extract"), "locked")
            self.assertFalse(view["market_denominator_eligible"])
            model.assert_not_called(); network.assert_not_called()

    def test_case_source_hash_and_offsets_fail_before_any_save(self):
        self.source["body"] = "改写的正文"
        self.source["body_hash"] = digest(self.source["body"])
        with self.assertRaises(ValueError):
            self.created()
        self.assertEqual(self.notes.list()["count"], 0)
        self.assertEqual(self.study.listing()["items"], [])

    def test_explicit_save_is_idempotent_and_knowledge_is_optional(self):
        view = self.saved(collect=False)
        id = view["study"]["id"]
        self.assertIsNone(view["knowledge"])
        self.assertEqual(self.notes.list()["count"], 1)
        replay = self.study.save(id)
        self.assertEqual(replay["study"]["revision"], view["study"]["revision"])
        collected = self.study.save(id, True, False, ["AI"])
        self.assertFalse(collected["knowledge"]["use_agent"])
        repeated = self.study.save(id, True, True, ["不能覆盖用户偏好"])
        self.assertFalse(repeated["knowledge"]["use_agent"])
        self.assertEqual(repeated["knowledge"]["tags"], ["AI"])
        self.assertEqual(self.notes.list()["count"], 1)
        self.assertEqual(self.knowledge.state()["count"], 1)

    def test_parallel_double_click_saves_only_one_note(self):
        id = self.created()["study"]["id"]
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: self.study.save(id), range(2)))
        self.assertEqual(results[0]["note"]["id"], results[1]["note"]["id"])
        self.assertEqual(self.notes.list()["count"], 1)

    def test_notes_write_failure_does_not_complete_save(self):
        id = self.created()["study"]["id"]
        with patch.object(self.notes, "create", side_effect=ValueError("test failure")):
            with self.assertRaises(ValueError):
                self.study.save(id)
        self.assertIsNone(self.study.view(id)["note"])
        self.assertEqual(self.step(self.study.view(id), "save"), "available")

    def test_fresh_start_does_not_delete_or_reuse_previous_case_material(self):
        first = self.saved()
        nextview = self.study.create(CASE_ID, restart_of=first["study"]["id"])["study"]
        self.assertIsNone(nextview["note"])
        self.assertEqual(nextview["study"]["restart_of"], first["study"]["id"])
        self.assertEqual(self.notes.get(first["note"]["id"])["note"], first["note"])
        nextview = self.study.save(nextview["study"]["id"])
        self.assertNotEqual(first["note"]["id"], nextview["note"]["id"])
        self.assertEqual(self.notes.list()["count"], 2)
        self.assertEqual(len(self.study.listing()["items"]), 2)

    def test_review_requires_all_explicit_checks_and_latest_candidate(self):
        view, extraction = self.extracted()
        id = view["study"]["id"]
        checks = {k: True for k in CHECKS}
        for wrong in ({}, {**checks, "limits": False}, {**checks, "quote": 1}, {**checks, "extra": True}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                self.study.confirm(id, extraction["id"], 0, ["159995.SZ"], "研究观察", wrong)
        self.assertIsNone(self.notes.get(view["note"]["id"])["confirmation"])
        self.assertEqual(self.tracking.list()["items"], [])
        self.extracted(view, report="newer-run")
        with self.assertRaises(ValueError):
            self.study.confirm(id, extraction["id"], 0, ["159995.SZ"], "研究观察", checks)

    def test_confirm_tracks_source_boundary_and_never_becomes_independent_gold(self):
        view = self.confirmed()
        self.assertEqual(self.step(view, "review"), "complete")
        self.assertEqual(self.step(view, "track"), "available")
        self.assertEqual(view["extraction"]["candidates"][0]["horizon"], "未来几年")
        self.assertEqual(view["extraction"]["candidates"][0]["condition"], "公司规模或营收翻倍")
        self.assertEqual(view["review"]["checks"], {k: True for k in CHECKS})
        self.assertFalse(view["confirmation"]["human_gold"])
        self.assertFalse(view["tracking"]["human_gold"])
        self.assertEqual(view["tracking"]["formal_metrics"], {"A": None, "S": None, "G": None})

    def test_scan_counts_real_saved_sources_and_does_not_fetch(self):
        view = self.confirmed()
        with patch("urllib.request.urlopen") as network, patch("subprocess.Popen") as model:
            view = self.study.scan(view["study"]["id"])
        self.assertEqual(self.step(view, "track"), "complete")
        self.assertTrue(view["tracking"]["scan"]["current_list_was_not_executed"])
        self.assertGreaterEqual(len(view["tracking"]["evidence"]), 2)
        self.assertEqual(len(view["tracking"]["personal_seeds"]), 1)
        self.assertIsNone(view["tracking"]["association"]["correlation"])
        model.assert_not_called(); network.assert_not_called()

    def test_observe_requires_real_price_and_explicit_note_and_current_revision(self):
        view = self.study.scan(self.confirmed()["study"]["id"])
        id, revision = view["study"]["id"], view["study"]["revision"]
        peeked = self.study.observe(id, "159995.SZ", revision, peek=True)
        self.assertIsNone(peeked["observation"])
        self.assertEqual(peeked["study"]["revision"], revision)
        with self.assertRaises(ValueError):
            self.study.observe(id, "159995.SZ", revision, "")
        with self.assertRaises(ValueError):
            self.study.observe(id, "159995.SZ", revision - 1, "时间不能直接证明影响")
        with patch.object(self.research, "view", return_value={"market_context": None, "intraday": None}):
            with self.assertRaises(ValueError):
                self.study.observe(id, "159995.SZ", revision, "时间不能直接证明影响")
        observed = self.study.observe(id, "159995.SZ", revision, "时间不能直接证明影响")
        self.assertEqual(self.step(observed, "observe"), "complete")
        self.assertEqual(observed["observation"]["daily_price_points"], 2)
        self.assertFalse(observed["observation"]["exposure_verified"])
        self.assertFalse(observed["observation"]["causal_effect_estimated"])

    def test_watch_definition_change_invalidates_scan_and_observation_completion(self):
        view = self.observed()
        watch = view["tracking"]["watch"]
        self.tracking.update(watch["id"], {"proposition": "改后的观察定义"}, watch["revision"])
        changed = self.study.view(view["study"]["id"])
        self.assertTrue(changed["tracking"]["definition_stale"])
        self.assertNotEqual(self.step(changed, "track"), "complete")
        self.assertNotEqual(self.step(changed, "observe"), "complete")
        with self.assertRaises(ValueError):
            self.study.chat_context(view["study"]["id"])

    def test_chat_requires_personal_knowledge_opt_in_and_respects_later_opt_out(self):
        for collect, enabled in ((False, True), (True, False)):
            with self.subTest(collect=collect, enabled=enabled):
                view = self.observed(collect, enabled)
                with self.assertRaises(ValueError):
                    self.study.chat_context(view["study"]["id"])
                with self.assertRaises(ValueError):
                    self.study.bind_job(view["study"]["id"], "ask", "chat-unavailable")
        view = self.observed()
        context = self.study.chat_context(view["study"]["id"])
        self.assertNotIn("body", json.dumps(context))
        item = view["knowledge"]
        self.knowledge.update(item["id"], {"use_agent": False}, self.knowledge.state()["revision"])
        with self.assertRaises(ValueError):
            self.study.chat_context(view["study"]["id"])
        self.study.save(view["study"]["id"], True, True)
        self.assertFalse(self.study.view(view["study"]["id"])["knowledge"]["use_agent"])

    def test_job_persistence_does_not_forge_success_from_status_claim(self):
        view = self.saved()
        id = view["study"]["id"]
        self.study.bind_job(id, "extract", "note-job", runtime_pid=123)
        with self.assertRaises(ValueError):
            self.study.finish_job(id, "extract", "note-job", "note-fixture-run", "succeeded")
        view, extraction = self.extracted(view, "note-fixture-run")
        self.study.finish_job(id, "extract", "note-job", "note-fixture-run", "succeeded")
        restored = NarrativeStudy(self.tmp.name, self.resolver, self.notes, self.tracking, self.knowledge, clock=lambda: WHEN)
        self.assertEqual(restored.view(id)["jobs"]["extract"]["status"], "succeeded")
        self.assertEqual(restored.view(id)["extraction"]["id"], extraction["id"])
        with self.assertRaises(ValueError):
            self.study.finish_job(id, "extract", "note-job", "note-fixture-run", "failed", "Interrupted")

    def test_running_job_survives_read_and_failed_job_can_be_explicitly_retried(self):
        view = self.saved()
        id = view["study"]["id"]
        self.study.bind_job(id, "extract", "note-running")
        with self.assertRaises(ValueError):
            self.study.bind_job(id, "extract", "different-job")
        restored = NarrativeStudy(self.tmp.name, self.resolver, self.notes, self.tracking, self.knowledge, clock=lambda: WHEN)
        self.assertEqual(restored.view(id)["jobs"]["extract"]["status"], "running")
        self.assertEqual(self.step(restored.view(id), "extract"), "available")
        self.study.finish_job(id, "extract", "note-running", None, "failed", "WorkerNotRunning")
        self.study.bind_job(id, "extract", "new-explicit-job")
        self.assertEqual(self.study.view(id)["jobs"]["extract"]["job_id"], "new-explicit-job")

    def test_exact_quote_validated_answer_completes_and_survives_refresh(self):
        view = self.observed()
        id = view["study"]["id"]
        context, answer, receipts = self.chat_fixture(view)
        self.study.bind_job(id, "ask", "chat-good")
        recorded = self.study.record_answer(id, "chat-good", answer, receipts, context, "能证明已裁员和ETF影响吗？")
        self.assertEqual(self.step(recorded, "ask"), "complete")
        self.assertTrue(recorded["answer"]["validation"]["exact_quote_checks_passed"])
        self.assertFalse(recorded["answer"]["validation"]["semantic_support_automatically_certified"])
        self.study.finish_job(id, "ask", "chat-good", "chat-good-run", "succeeded")
        restored = NarrativeStudy(self.tmp.name, self.resolver, self.notes, self.tracking, self.knowledge, clock=lambda: WHEN)
        self.assertEqual(restored.view(id)["answer"]["answer"]["citations"][0]["quote"], EXCERPT)
        self.assertEqual(restored.view(id)["jobs"]["ask"]["status"], "succeeded")

    def test_fake_receipt_wrong_quote_wrong_session_or_opt_out_cannot_complete_answer(self):
        view = self.observed()
        id = view["study"]["id"]
        context, answer, receipts = self.chat_fixture(view)
        self.study.bind_job(id, "ask", "chat-guarded")
        bad_answer = deepcopy(answer)
        bad_answer["citations"][0]["quote"] = "不存在的原句"
        bad_context = deepcopy(context)
        bad_context["study"]["study_id"] = "study-" + "a" * 24
        for supplied_answer, supplied_receipts, supplied_context in ((bad_answer, receipts, context), (answer, [], context), (answer, receipts, bad_context)):
            with self.assertRaises(ValueError):
                self.study.record_answer(id, "chat-guarded", supplied_answer, supplied_receipts, supplied_context, "研究问题")
        self.assertIsNone(self.study.view(id)["answer"])
        self.knowledge.update(view["knowledge"]["id"], {"use_agent": False}, self.knowledge.state()["revision"])
        with self.assertRaises(ValueError):
            self.study.record_answer(id, "chat-guarded", answer, receipts, context, "研究问题")
        self.assertIsNone(self.study.view(id)["answer"])

    def test_existing_watch_reader_never_fills_missing_workflow_history(self):
        watch = self.tracking.create("已有观察", "AI与员工增长", [["人工智能"], ["员工"]], "AI辅助", "员工增长", ["159995.SZ"], "个人观察")["watch"]
        self.tracking.scan(watch["id"], watch["revision"])
        first = self.study.open_watch(watch["id"])["study"]
        second = self.study.open_watch(watch["id"])["study"]
        self.assertEqual(first["study"]["id"], second["study"]["id"])
        self.assertIsNone(first["note"])
        self.assertEqual(self.step(first, "save"), "not_recorded")
        self.assertEqual(self.step(first, "extract"), "not_recorded")
        self.assertEqual(self.step(first, "review"), "not_recorded")
        self.assertEqual(self.step(first, "track"), "complete")
        self.assertNotEqual(self.step(first, "ask"), "complete")

    def test_registered_watch_opens_exact_dossier_without_forging_case_history(self):
        self.product.catalog.records = [{
            "narrative_id": "narrative-existing", "version": 1, "first_registered_at": WHEN,
            "definition": {"title": "已有条件解释", "cause": "AI辅助研发", "effect": "员工增长不同步"},
            "evidence": [{"version": 1, "relation": "same_claim", "candidate": {
                "doc_id": self.source["doc_id"], "edge": {"evidence": [{
                    "quote": EXCERPT, "start": module.CASE_START, "end": module.CASE_END}]}}}]}]
        case = self.observed()
        context, answer, receipts = self.chat_fixture(case)
        self.study.bind_job(case["study"]["id"], "ask", "case-answer")
        self.study.record_answer(case["study"]["id"], "case-answer", answer, receipts, context, "原文能说明什么？")
        self.study.finish_job(case["study"]["id"], "ask", "case-answer", "case-run", "succeeded")
        saved_case = self.study.view(case["study"]["id"])
        catalogue_before = deepcopy(self.product.catalog.summary())

        first = self.study.open_watch("narrative-existing")["study"]
        second = self.study.open_watch("narrative-existing")["study"]

        self.assertEqual(first["study"]["id"], second["study"]["id"])
        self.assertEqual(first["tracking"]["watch"]["kind"], "registered")
        self.assertEqual(first["tracking"]["scan"]["id"], second["tracking"]["scan"]["id"])
        self.assertEqual(first["tracking"]["evidence"][0]["match_passages"][0]["quote"], EXCERPT)
        for key in ("save", "extract", "review", "ask"):
            self.assertEqual(self.step(first, key), "not_recorded")
        self.assertEqual(self.step(first, "track"), "complete")
        for key in ("source", "note", "extraction", "review", "confirmation", "knowledge", "observation", "answer"):
            self.assertIsNone(first[key])
        self.assertEqual(self.product.catalog.summary(), catalogue_before)
        self.assertEqual(self.study.view(case["study"]["id"]), saved_case)
        self.assertEqual(self.notes.list()["count"], 1)
        self.assertEqual(self.knowledge.state()["count"], 1)

    def test_private_receipts_are_immutable_and_corruption_is_visible(self):
        view = self.saved()
        id = view["study"]["id"]
        with closing(sqlite3.connect(self.study.path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM events WHERE study_id=?", (id,))
            db.execute("DROP TRIGGER events_no_update")
            db.execute("UPDATE events SET payload='{}' WHERE study_id=?", (id,))
        with self.assertRaises(ValueError):
            self.study.view(id)

    def test_live_server_or_unknown_process_does_not_turn_running_into_failed(self):
        id = self.saved()["study"]["id"]
        self.study.bind_job(id, "extract", "live-job", runtime_pid=os.getpid())
        for checker in (None, lambda pid: {"status": "unknown", "pid": pid}, lambda pid: {"status": "alive", "pid": pid},
                        lambda pid: {"status": "dead", "pid": pid + 1, "proof": "wrong_pid", "checked_at": WHEN}):
            result = self.study.recover_dead_job(id, checker)
            self.assertEqual(result["recovered"], [])
            self.assertEqual(result["study"]["jobs"]["extract"]["status"], "running")
        self.assertEqual(process_liveness(os.getpid())["status"], "alive")
        self.assertEqual(process_liveness(None)["status"], "unknown")

    def test_verified_coordinator_exit_fails_durably_without_model_restart_or_child_claim(self):
        id = self.saved()["study"]["id"]
        self.study.bind_job(id, "extract", "exited-job", runtime_pid=98765)
        checker = lambda pid: {"pid": pid, "status": "dead", "proof": "fixture_positive_process_exit", "checked_at": WHEN}
        with patch("subprocess.Popen") as model:
            recovered = self.study.recover_dead_job(id, checker)
        self.assertEqual(len(recovered["recovered"]), 1)
        job = recovered["study"]["jobs"]["extract"]
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["error_type"], "RestartInterrupted")
        self.assertFalse(job["model_resubmitted"])
        self.assertIn("children_not_certified", job["recovery_scope"])
        self.assertEqual(self.study.recover_dead_job(id, checker)["recovered"], [])
        restored = NarrativeStudy(self.tmp.name, self.resolver, self.notes, self.tracking, self.knowledge, clock=lambda: WHEN)
        self.assertEqual(restored.view(id)["jobs"]["extract"], job)
        model.assert_not_called()

    def test_missing_server_pid_or_process_probe_error_keeps_running(self):
        id = self.saved()["study"]["id"]
        self.study.bind_job(id, "extract", "old-job-no-pid")
        result = self.study.recover_dead_job(id, lambda pid: {"pid": pid, "status": "dead", "proof": "not_enough", "checked_at": WHEN})
        self.assertEqual(result["recovered"], [])
        with patch("backend.product.narrative_study.process_liveness", side_effect=OSError("Cannot inspect process")):
            self.assertEqual(self.study.recover_dead_job(id)["recovered"], [])
        self.assertEqual(self.study.view(id)["jobs"]["extract"]["status"], "running")

    def test_real_os_confirmed_exited_owned_process_can_recover_job(self):
        # A no-op Python process is an owned OS fixture, not a Harness/model.
        # Waiting for its terminal exit is authoritative; no process is killed.
        process = subprocess.Popen([sys.executable, "-c", "pass"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertEqual(process.wait(timeout=5), 0)
        self.assertEqual(process_liveness(process.pid)["status"], "dead")
        id = self.saved()["study"]["id"]
        self.study.bind_job(id, "extract", "actually-exited-fixture", runtime_pid=process.pid)
        recovered = self.study.recover_dead_job(id)
        self.assertEqual(recovered["study"]["jobs"]["extract"]["status"], "failed")
        self.assertEqual(recovered["study"]["jobs"]["extract"]["coordinator_exit"]["status"], "dead")
        self.assertFalse(recovered["study"]["jobs"]["extract"]["model_resubmitted"])


if __name__ == "__main__":
    unittest.main()
