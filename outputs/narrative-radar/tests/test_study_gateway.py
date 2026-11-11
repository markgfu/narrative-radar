"""HTTP study flow using saved real 137-text data and mocked official runs.

Every writable catalogue, note, knowledge and job artifact lives in a temporary
directory. Real retrieval tools recover citations, without a provider request.
These are engineering checks, not independent Chinese semantic evaluation.
"""
from copy import deepcopy
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import shutil
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from backend.product.narrative_study import CASE_BODY_HASH, CASE_EXCERPT_HASH, CHECKS
from backend.product.bindings import read_binding
from backend.retrieval.tools import ResearchTools
from backend.text.corpus import load_corpus
from radar_server import create_radar


ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / ".private-social" / "daily-development-20261014-v01"


@unittest.skipUnless(all((SAVED / name).is_file() for name in ("documents.jsonl", "scope.json", "knowledge.sqlite")),
                     "Requires the existing saved real 137-document development snapshot")
class StudyGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.private = Path(self.tmp.name)
        self.paths = (self.private / "catalog.sqlite", SAVED / "documents.jsonl", SAVED / "scope.json", SAVED / "knowledge.sqlite")
        self.document_hash = sha256(self.paths[1].read_bytes()).hexdigest()
        self.index_hash = sha256(self.paths[3].read_bytes()).hexdigest()
        self.contexts = []
        self.start_server()

    def start_server(self):
        self.server = create_radar(ROOT, paths=self.paths, subscription_path=self.private / "feeds.sqlite")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def tearDown(self):
        self.stop_server()
        self.assertEqual(sha256(self.paths[1].read_bytes()).hexdigest(), self.document_hash)
        self.assertEqual(sha256(self.paths[3].read_bytes()).hexdigest(), self.index_hash)
        self.tmp.cleanup()

    def get(self, route):
        with urlopen(self.origin + route, timeout=6) as response:
            return json.loads(response.read())

    def post(self, route, fields, csrf=True):
        headers = {"Content-Type": "application/json", "Origin": self.origin}
        if csrf:
            headers["X-Narrative-CSRF"] = self.server.review_token
        try:
            with urlopen(Request(self.origin + route, data=json.dumps(fields, ensure_ascii=False).encode("utf8"), headers=headers), timeout=6) as response:
                return json.loads(response.read())
        except HTTPError as error:
            error.read(); error.close()
            raise

    def settled(self, study_id, kind):
        for _ in range(160):
            result = self.post("/api/study/job", {"id": study_id, "kind": kind})
            if result["status"] != "running":
                return result
            time.sleep(.02)
        self.fail("The mocked local task did not return a terminal receipt")

    @staticmethod
    def note_answer(note):
        return {"note_id": note["id"], "note_hash": note["note_hash"], "candidates": [{
            "title": "AI辅助研发与员工增长不同步", "proposition": "公司未来规模翻倍时，AI辅助研发和质量管控可能使员工数量不会同比翻倍。",
            "cause": "借助人工智能工具开展研发和质量管控", "effect": "员工增长不会同比翻倍",
            "condition": "公司规模或营收翻倍", "horizon": "未来几年", "stance": "reported",
            "attribution": "首席执行官Gary Dickerson", "term_groups": [["人工智能", "AI"], ["员工", "人员"]],
            "quote": note["text"], "start": 0, "end": len(note["text"])}],
            "limitations": ["只是CEO的未来预计，不证明已经裁员、净就业减少或AI导致营收翻倍。"]}

    def mock_note_run(self, note, **kwargs):
        out = self.private / ("mock-note-" + uuid4().hex[:12])
        out.mkdir()
        return out, {"mocked_provider_run": True}, self.note_answer(note)

    def mock_chat_run(self, context, corpus, scope, index, question, history, knowledge_snapshot=None):
        self.contexts.append(deepcopy(context))
        out = self.private / ("mock-chat-" + uuid4().hex[:12])
        out.mkdir()
        tools = ResearchTools(load_corpus(corpus), json.loads(Path(scope).read_text(encoding="utf8")), out.name, index,
                              chat_context=context, knowledge_snapshot=knowledge_snapshot)
        receipts = [{"tool": "get_chat_context", "result": tools.get_chat_context()}]
        found = tools.search_knowledge("人工智能 员工增长", limit=1)
        receipts.append({"tool": "search_knowledge", "result": found})
        hit = found["matches"][0]
        passage = tools.get_knowledge_passage(hit["item_id"], hit["body_hash"], hit["start"], hit["end"])
        receipts.append({"tool": "get_knowledge_passage", "result": passage})
        citation = {key: passage[key] for key in ("library", "item_id", "body_hash", "start", "end", "quote", "url")}
        answer = {"chat_context_id": context["chat_context_id"],
                  "answer_chinese": "原文保留了公司未来规模翻倍的条件，人员增长不同比例是CEO预计；它不能证明已经裁员。ETF价格背景不足以判断叙事影响。",
                  "citations": [citation], "limitations": ["个人摘录不能形成市场关注度分母；ETF暴露和连续叙事指标尚未核验。"]}
        (out / "tool_receipts.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in receipts), encoding="utf8")
        return out, {"mocked_provider_run": True}, answer

    def saved(self):
        created = self.post("/api/study/create", {})["study"]
        return self.post("/api/study/save", {"id": created["study"]["id"], "collect_knowledge": True, "use_agent": True, "tags": ["AI", "半导体"]})

    def observed(self):
        view = self.saved()
        id = view["study"]["id"]
        with patch("harness.run_note.run", side_effect=self.mock_note_run):
            self.post("/api/study/extract", {"id": id})
            self.assertEqual(self.settled(id, "extract")["status"], "succeeded")
        view = self.post("/api/study/view", {"id": id})
        view = self.post("/api/study/confirm", {"id": id, "extraction_id": view["extraction"]["id"], "candidate_index": 0,
                        "symbols": ["159995.SZ", "510300.SH"], "reason": "观察条件性AI用工解释，ETF联系仍待核。", "checks": {k: True for k in CHECKS}})
        view = self.post("/api/study/scan", {"id": id})
        return self.post("/api/study/observe", {"id": id, "symbol": "159995.SZ", "expected_revision": view["study"]["revision"],
                         "reason": "来源晚于已采末日收盘；尚无后续完整日价，不据此证明ETF影响。"})

    def question(self, view, **changes):
        summary = self.server.store.summary()
        return {"selection": {"kind": "knowledge", "id": view["knowledge"]["id"]}, "action": "research",
                "question": "这条原文能证明已裁员或芯片ETF会涨吗？", "study_id": view["study"]["id"],
                "expected_revision": summary["revision"], "expected_dataset_id": summary["scope"]["dataset_id"],
                "use_knowledge": True, "expected_knowledge_revision": self.get("/api/knowledge/state")["revision"], **changes}

    def test_saved_real_source_private_paths_and_context_preserve_conditions_and_horizon(self):
        view = self.observed()
        self.assertEqual(len(self.server.store.documents), 137)
        self.assertEqual(view["source"]["body_hash"], CASE_BODY_HASH)
        self.assertEqual(view["note"]["note_hash"], CASE_EXCERPT_HASH)
        self.assertEqual((view["note"]["source_start"], view["note"]["source_end"]), (1715, 1879))
        for path in (self.server.narrative_notes.path, self.server.narrative_tracking.path, self.server.knowledge_base.path, self.server.narrative_studies.path):
            self.assertTrue(path.is_relative_to(self.private))
        args = self.question(view)
        context = self.post("/api/chat/context", {key: args[key] for key in ("selection", "action", "study_id", "use_knowledge", "expected_knowledge_revision")})
        self.assertEqual(context["study"]["definition"]["condition"], "公司规模或营收翻倍")
        self.assertEqual(context["study"]["definition"]["horizon"], "未来几年")
        self.assertEqual(context["study"]["note_id"], view["note"]["id"])
        self.assertEqual(context["knowledge_item"]["id"], view["knowledge"]["id"])
        identity=context["study"]["source_identity"]
        self.assertEqual(identity["original_title"], "美股三大指数震荡整理 存储板块延续跌势")
        self.assertEqual(identity["url"], view["source"]["url"])
        self.assertEqual(identity["body_hash"], CASE_BODY_HASH)
        self.assertEqual(identity["excerpt_hash"], view["note"]["note_hash"])
        self.assertEqual((identity["source_start"], identity["source_end"]), (1715,1879))
        self.assertEqual(identity["original_article_completeness"], "not_verified")
        self.assertGreater(len(context["etf"]["raw_daily_ohlc"]), 0)
        self.assertFalse(context["study"]["causal_effect_estimated"])

    def test_complete_real_quote_answer_restores_after_new_server_instance(self):
        view = self.observed()
        with patch("harness.run_chat.run", side_effect=self.mock_chat_run) as run:
            launched = self.post("/api/chat/run", self.question(view))
            self.assertEqual(self.settled(view["study"]["id"], "ask")["status"], "succeeded")
            self.assertEqual(run.call_count, 1)
        completed = self.post("/api/study/view", {"id": view["study"]["id"]})
        self.assertTrue(all(s["status"] == "complete" for s in completed["steps"]))
        cite = completed["answer"]["answer"]["citations"][0]
        self.assertEqual(cite["item_id"], view["knowledge"]["id"])
        self.assertEqual(cite["body_hash"], view["note"]["note_hash"])
        self.assertEqual(cite["quote"], view["note"]["text"][cite["start"]:cite["end"]])
        self.assertTrue(completed["answer"]["validation"]["exact_quote_checks_passed"])
        self.assertFalse(completed["answer"]["validation"]["semantic_support_automatically_certified"])
        self.assertEqual(completed["answer"]["job_id"], launched["job_id"])
        self.stop_server(); self.start_server()
        restored = self.post("/api/study/view", {"id": view["study"]["id"]})
        self.assertEqual(restored["answer"], completed["answer"])
        self.assertEqual(restored["jobs"]["ask"]["status"], "succeeded")
        self.assertEqual(self.get("/api/study/list")["latest_id"], view["study"]["id"])

    def test_session_cannot_use_another_note_or_override_knowledge_opt_out(self):
        first = self.observed()
        other = self.saved()
        with patch("harness.run_chat.run") as model:
            with self.assertRaises(HTTPError):
                self.post("/api/chat/run", self.question(first, selection={"kind": "knowledge", "id": other["knowledge"]["id"]}))
            self.post("/api/knowledge/update", {"id": first["knowledge"]["id"], "changes": {"use_agent": False},
                                               "expected_revision": self.get("/api/knowledge/state")["revision"]})
            with self.assertRaises(HTTPError):
                self.post("/api/chat/run", self.question(first))
            self.post("/api/study/save", {"id": first["study"]["id"], "collect_knowledge": True, "use_agent": True})
            with self.assertRaises(HTTPError):
                self.post("/api/chat/run", self.question(first))
            model.assert_not_called()

    def test_csrf_unknown_fields_and_stale_scope_prevent_model_calls(self):
        view = self.observed()
        with patch("harness.run_chat.run") as chat, patch("harness.run_note.run") as extract:
            for route, args, csrf in (("/api/study/extract", {"id": view["study"]["id"]}, False),
                    ("/api/study/extract", {"id": view["study"]["id"], "cookie": "extra"}, True),
                    ("/api/chat/run", self.question(view, expected_knowledge_revision=-1), True),
                    ("/api/chat/run", self.question(view, expected_revision=9999), True),
                    ("/api/chat/run", self.question(view, study_id="study-" + "a" * 24), True),
                    ("/api/chat/run", self.question(view, use_knowledge=False), True),
                    ("/api/chat/run", {**self.question(view), "model_path": "arbitrary"}, True)):
                with self.subTest(route=route, args=args), self.assertRaises(HTTPError):
                    self.post(route, args, csrf)
            chat.assert_not_called(); extract.assert_not_called()

    def test_duplicate_running_extract_returns_same_receipt_and_cannot_launch_second_model(self):
        view = self.saved()
        entered, release = threading.Event(), threading.Event()
        def run(note, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Bounded fixture wait expired")
            return self.mock_note_run(note)
        with patch("harness.run_note.run", side_effect=run) as model:
            first = self.post("/api/study/extract", {"id": view["study"]["id"]})
            self.assertTrue(entered.wait(2))
            try:
                second = self.post("/api/study/extract", {"id": view["study"]["id"]})
                self.assertEqual(first["job_id"], second["job_id"])
                self.assertEqual(second["status"], "running")
                self.assertEqual(self.post("/api/study/view", {"id": view["study"]["id"]})["jobs"]["extract"]["status"], "running")
            finally:
                release.set()
            self.assertEqual(self.settled(view["study"]["id"], "extract")["status"], "succeeded")
            self.assertEqual(model.call_count, 1)

    def test_duplicate_running_ask_cannot_submit_another_model(self):
        view = self.observed()
        entered, release = threading.Event(), threading.Event()
        def run(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Bounded fixture wait expired")
            return self.mock_chat_run(*args, **kwargs)
        with patch("harness.run_chat.run", side_effect=run) as model:
            self.post("/api/chat/run", self.question(view))
            self.assertTrue(entered.wait(2))
            try:
                with self.assertRaises(HTTPError):
                    self.post("/api/chat/run", self.question(view))
                self.assertEqual(self.post("/api/study/view", {"id": view["study"]["id"]})["jobs"]["ask"]["status"], "running")
            finally:
                release.set()
            self.assertEqual(self.settled(view["study"]["id"], "ask")["status"], "succeeded")
            self.assertEqual(model.call_count, 1)

    def test_missing_tool_receipts_or_wrong_citation_cannot_complete_http_answer(self):
        view = self.observed()
        def run(*args, **kwargs):
            out, report, answer = self.mock_chat_run(*args, **kwargs)
            answer["citations"][0]["quote"] = "不存在的引文"
            return out, report, answer
        with patch("harness.run_chat.run", side_effect=run):
            self.post("/api/chat/run", self.question(view))
            self.assertEqual(self.settled(view["study"]["id"], "ask")["status"], "failed")
        reread = self.post("/api/study/view", {"id": view["study"]["id"]})
        self.assertIsNone(reread["answer"])
        self.assertNotEqual(next(s for s in reread["steps"] if s["key"] == "ask")["status"], "complete")


@unittest.skipUnless((ROOT / ".private-social" / "study-qa-20261014-v01" / "catalog.sqlite").is_file(),
                     "Requires the existing isolated development catalogue snapshot")
class RegisteredStudySnapshotTests(unittest.TestCase):
    def test_real_registered_dossier_opens_from_fully_temporary_copies(self):
        qa_db = ROOT / ".private-social" / "study-qa-20261014-v01" / "catalog.sqlite"
        _, corpus, scope, index = read_binding(ROOT, qa_db, (qa_db, SAVED / "documents.jsonl", SAVED / "scope.json", SAVED / "knowledge.sqlite"))
        original_hashes = {p: sha256(p.read_bytes()).hexdigest() for p in (qa_db, corpus, scope, index)}
        with tempfile.TemporaryDirectory() as temporary:
            private = Path(temporary)
            local_db = private / "catalog.sqlite"
            with closing(sqlite3.connect(qa_db.as_uri() + "?mode=ro", uri=True)) as source, closing(sqlite3.connect(local_db)) as target:
                source.backup(target)
            local_paths = []
            for original, name in ((corpus, "documents.jsonl"), (scope, "scope.json"), (index, "knowledge.sqlite")):
                destination = private / name
                shutil.copy2(original, destination)
                local_paths.append(destination)
            with patch("urllib.request.urlopen") as network, patch("subprocess.Popen") as spawned:
                server = create_radar(ROOT, paths=(local_db, *local_paths), subscription_path=private / "feeds.sqlite", seed_enabled=False)
                try:
                    before = deepcopy(server.store.summary())
                    watch_id = "narrative-a9d8c16382d74108"
                    server.store.clock = lambda: "2026-10-15T00:00:00+08:00"
                    view = server.narrative_studies.open_watch(watch_id)["study"]
                    first_dossier = server.store.frozen(watch_id)
                    server.store.clock = lambda: "2026-10-15T00:01:00+08:00"
                    reopened = server.narrative_studies.open_watch(watch_id)["study"]
                    second_dossier = server.store.frozen(watch_id)
                    self.assertEqual(before["revision"], 14)
                    self.assertEqual(view["study"]["id"], reopened["study"]["id"])
                    self.assertNotEqual(first_dossier["snapshot_id"], second_dossier["snapshot_id"])
                    self.assertEqual(view["tracking"]["scan"]["id"], reopened["tracking"]["scan"]["id"])
                    self.assertNotEqual(view["tracking"]["scan"]["recorded_at"], reopened["tracking"]["scan"]["recorded_at"])
                    self.assertEqual(view["tracking"]["watch"]["kind"], "registered")
                    self.assertEqual(view["tracking"]["watch"]["id"], watch_id)
                    self.assertTrue(view["tracking"]["evidence"])
                    for entry in view["tracking"]["evidence"]:
                        original = server.narrative_tracking.document(watch_id, entry["id"], view["tracking"]["scan"]["id"])["document"]
                        for passage in entry["match_passages"]:
                            self.assertEqual(original["body"][passage["start"]:passage["end"]], passage["quote"])
                    states = {s["key"]: s["status"] for s in view["steps"]}
                    self.assertEqual({k: states[k] for k in ("save", "extract", "review", "ask")},
                                     {k: "not_recorded" for k in ("save", "extract", "review", "ask")})
                    self.assertEqual(states["track"], "complete")
                    for key in ("source", "note", "extraction", "review", "confirmation", "knowledge", "observation", "answer"):
                        self.assertIsNone(view[key])
                    self.assertEqual(server.store.summary(), before)
                    self.assertEqual(server.narrative_notes.list()["count"], 0)
                    self.assertEqual(server.knowledge_base.state()["count"], 0)
                    entry = view["tracking"]["evidence"][0]
                    source_id = entry["doc_id"]
                    original = deepcopy(server.store.documents[source_id])
                    changed_body = original["body"] + "\n临时测试的新正文版本。"
                    server.store.documents[source_id] = {**original, "body": changed_body,
                                                         "body_hash": sha256(changed_body.encode("utf8")).hexdigest()}
                    with self.assertRaises(ValueError):
                        server.narrative_tracking.document(watch_id, entry["id"], view["tracking"]["scan"]["id"])
                    server.store.documents[source_id] = original
                    record = next(r for r in before["records"] if r["narrative_id"] == watch_id)
                    definition = {**record["definition"], "title": record["definition"]["title"] + "（临时版本测试）"}
                    plan = server.store.preview("revise", narrative_id=watch_id, definition=definition,
                                                reason="仅验证临时目录中的旧引用身份失效", reviewer="隔离回归测试",
                                                reviewer_kind="codex_demo_review")
                    receipt = server.store.confirm(plan["plan_id"], plan["confirmations"])
                    self.assertEqual(receipt["revision"], before["revision"] + 1)
                    server.store.clock = lambda: "2026-10-15T00:02:00+08:00"
                    with self.assertRaisesRegex(ValueError, "档案快照已变化"):
                        server.narrative_tracking.document(watch_id, entry["id"], view["tracking"]["scan"]["id"])
                    latest = server.narrative_tracking.view(watch_id)
                    self.assertEqual(latest["watch"]["revision"], record["version"] + 1)
                    self.assertNotEqual(latest["scan"]["id"], view["tracking"]["scan"]["id"])
                    network.assert_not_called()
                    spawned.assert_not_called()
                finally:
                    server.server_close()
        self.assertEqual({p: sha256(p.read_bytes()).hexdigest() for p in original_hashes}, original_hashes)


if __name__ == "__main__":
    unittest.main()
