"""Offline task/gateway contracts. Synthetic visible text is never platform proof."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import inspect
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from backend.adapters.social_browser_collector import normalize_snapshot
from backend.product.agent_actions import AgentActions, parse_workspace_action
from backend.product.social_collection_jobs import SocialCollectionJobs, validate_result, validate_scope, _ACTIVE


ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / ".private-social/daily-development-20261014-v01"
POST = "6aa10e7f000000002b00089f"
AT = "2026-10-19T20:00:00+08:00"


def result_for(scope, *, status="complete_bounded"):
    query = scope["query"]
    record = normalize_snapshot("xiaohongshu", query, {
        "source_url": "https://www.xiaohongshu.com/explore/" + POST + "?xsec_token=PRIVATE_SYNTHETIC_TOKEN",
        "root_count": 1, "root_selector": "#noteContainer",
        "body_fields": [{"selector": "#detail-desc", "visible": True, "text": "合成测试正文😀\n半导体ETF的条件讨论。"}],
        "title": "工程夹具，不是真实帖子", "author": "测试作者", "publication_raw": "6小时前 上海", "edited_raw": None,
        "date_evidence": [{"field": "date", "selector": ".bottom-container .date", "text": "6小时前 上海", "visible": True}],
        "engagement_raw": {"likes": "7", "bookmarks": "2", "comments": "9", "reposts": None},
        "blockers": [], "unexpanded_control_visible": False,
    }, AT)
    return {"platform": "xiaohongshu", "run_id": "social-browser-" + "a" * 16,
            "queries": [query], "status": status, "model_calls": 0, "cookies_read": False,
            "daily_eligible": False, "records": [record], "candidates": [{"post_id": POST}], "failures": []}


def await_terminal(service, job_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        job = service.get(job_id)
        if job["status"] not in {"queued", "running"}:
            return job
        time.sleep(.01)
    raise AssertionError("Synthetic worker did not terminate")


class SocialJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.calls = []
        def execute(scope, directory, callback):
            self.calls.append((scope, directory))
            return result_for(scope), True
        self.service = SocialCollectionJobs(self.path, executor=execute)

    def tearDown(self):
        self.tmp.cleanup()

    def start(self, query="半导体ETF", request_id="social-test-request-01"):
        return self.service.start(query, request_id)["job"]

    def test_exact_literal_scope_and_safe_document_hash_readback(self):
        first = self.start()
        job = await_terminal(self.service, first["job_id"])
        self.assertEqual(job["status"], "completed")
        self.assertEqual(len(self.calls), 1)
        row = self.service.document(job["job_id"], POST)["record"]
        self.assertEqual(row["body"], "合成测试正文😀\n半导体ETF的条件讨论。")
        self.assertEqual(sha256(row["body"].encode()).hexdigest(), row["body_hash"])
        self.assertEqual(row["engagement"], {"likes": 7, "bookmarks": 2, "comments": 9, "reposts": None})
        self.assertEqual(row["publication_raw"], "6小时前 上海")
        self.assertIsNone(row["published_at"])
        self.assertFalse(row["daily_eligible"])
        self.assertEqual(row["heat_status"], "not_configured")
        self.assertNotIn("PRIVATE_SYNTHETIC_TOKEN", json.dumps(row))
        self.assertNotIn("body", job["records"][0])
        self.assertNotIn(str(self.path), json.dumps(job))

    def test_request_replay_and_changed_scope_never_recollect(self):
        first = self.start()
        await_terminal(self.service, first["job_id"])
        self.assertEqual(self.start()["job_id"], first["job_id"])
        self.assertEqual(len(self.calls), 1)
        with self.assertRaises(ValueError):
            self.start("医药ETF")
        self.assertEqual(len(self.calls), 1)

    def test_single_flight_returns_existing_job_without_new_browser(self):
        gate = threading.Event()
        def hold(scope, directory, callback):
            gate.wait(3)
            return result_for(scope), True
        self.service.executor = hold
        try:
            first = self.start()
            second = self.service.start("医药ETF", "social-test-request-02")
            self.assertEqual(second["status"], "blocked")
            self.assertEqual(second["job"]["job_id"], first["job_id"])
        finally:
            gate.set()
        await_terminal(self.service, first["job_id"])

    def test_disabled_demo_uses_no_owner_executor_or_profile(self):
        service = SocialCollectionJobs(self.path, path=self.path / "disabled.sqlite", executor=Mock(), enabled=False)
        result = service.start("半导体ETF", "social-disabled-request")
        self.assertEqual(result["status"], "needs_configuration")
        service.executor.assert_not_called()
        with service.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)

    def test_result_or_receipt_tamper_is_rejected(self):
        first = self.start()
        await_terminal(self.service, first["job_id"])
        result_path = self.service.private / first["job_id"] / "result.json"
        saved = json.loads(result_path.read_text(encoding="utf8"))
        saved["records"][0]["body"] = "改写原文"
        result_path.write_text(json.dumps(saved), encoding="utf8")
        with self.assertRaises(ValueError):
            self.service.document(first["job_id"], POST)
        with self.service.db() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE events SET payload='{}'")

    def test_other_post_or_arbitrary_job_path_is_rejected(self):
        first = self.start()
        await_terminal(self.service, first["job_id"])
        with self.assertRaises(ValueError):
            self.service.document(first["job_id"], "f" * 24)
        with self.assertRaises(ValueError):
            self.service.get("../../result.json")
        with self.assertRaises(ValueError):
            self.service.document(first["job_id"], POST + "?token=private")

    def test_interrupted_job_is_not_restarted_or_assumed_reaped(self):
        with patch("backend.product.social_collection_jobs.threading.Thread"):
            first = self.start()
        _ACTIVE.discard(self.service.key(first["job_id"]))
        job = self.service.get(first["job_id"])
        self.assertEqual(job["status"], "interrupted")
        self.assertFalse(job["runtime_process_reaped"])
        other = self.service.start("医药ETF", "social-next-request-02")
        self.assertEqual(other["status"], "blocked")
        self.assertEqual(self.calls, [])

    def test_previous_stop_and_needs_login_are_distinct_preserved_failures(self):
        for code, expected in (("blocked_previous_browser_stop", "blocked"), ("needs_login", "needs_login")):
            with self.subTest(code=code):
                def stop(scope, directory, callback):
                    result = result_for(scope, status=code)
                    result.update(records=[], candidates=[], failures=[{"code": code}])
                    return result, True
                self.service.executor = stop
                job = self.start(request_id="social-case-" + code)
                final = await_terminal(self.service, job["job_id"])
                self.assertEqual(final["status"], expected)
                self.assertEqual(final["failure_codes"], [code])
                self.assertTrue(final["result_available"])
                self.assertEqual(final["record_count"], 0)

    def test_failed_runtime_unknown_children_prevents_next_start(self):
        def fail(scope, directory, callback):
            callback({"runtime_process_reaped": False})
            raise TimeoutError("SYNTHETIC_PRIVATE_PATH")
        self.service.executor = fail
        first = self.start()
        final = await_terminal(self.service, first["job_id"])
        self.assertEqual(final["status"], "interrupted")
        self.assertFalse(final["runtime_process_reaped"])
        self.assertNotIn("SYNTHETIC_PRIVATE_PATH", json.dumps(final))
        self.assertEqual(self.service.start("医药ETF", "social-next-request-02")["status"], "blocked")

    def test_scope_and_raw_result_reject_mutated_counters_or_admission(self):
        scope = validate_scope("半导体ETF")
        for query in ("", "https://example.org", "site:x.com 半导体", "a\nb"):
            with self.assertRaises(ValueError):
                validate_scope(query)
        for maximum in (0, 4, True):
            with self.assertRaises(ValueError):
                validate_scope("半导体ETF", maximum)
        for change in ({"body": "正文改变"}, {"daily_eligible": True}, {"engagement": {"likes": True}}, {"published_at": AT}):
            result = result_for(scope)
            result["records"][0].update(change)
            with self.assertRaises(ValueError):
                validate_result(result, scope)


class SocialActionTests(unittest.TestCase):
    def test_commands_questions_negation_and_literal_queries(self):
        for text in ("/xhs 半导体ETF", "采集小红书半导体ETF讨论", "帮我收集小红书半导体ETF相关笔记", "从小红书搜索半导体ETF讨论", "在小红书搜半导体ETF", "采集几篇关于半导体ETF的小红书讨论"):
            self.assertEqual(parse_workspace_action(text), {"action": "xiaohongshu_collect", "args": {"query": "半导体ETF"}}, text)
        for text in ("怎么采集小红书半导体ETF讨论", "采集小红书半导体ETF讨论收费吗", "小红书支持哪些采集功能？", "/record 小红书半导体ETF"):
            self.assertIsNone(parse_workspace_action(text), text)
        for text in ("不要采集小红书半导体ETF讨论", "/xhs", "采集小红书半导体ETF热门帖子"):
            self.assertEqual(parse_workspace_action(text)["action"], "clarify")
        self.assertEqual(parse_workspace_action("/xhs 半导体ETF相关")["args"]["query"], "半导体ETF相关")

    def test_action_dispatch_is_idempotent_without_model_or_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            sources, knowledge, social = Mock(), Mock(), Mock()
            social.start.return_value = {"job": {"job_id": "social-job-" + "a" * 24, "status": "queued", "message": "任务已提交"}}
            agent = AgentActions(Path(tmp) / "agent.sqlite", sources, knowledge, social=social)
            args = {"request_id": "social-action-request-01", "message": "/xhs 半导体ETF", "context": {}}
            first = agent.act(**args)
            self.assertEqual(first, agent.act(**args))
            social.start.assert_called_once_with("半导体ETF", "social-action-request-01", max_details=3)
            sources.execute.assert_not_called()
            knowledge.execute.assert_not_called()
            with self.assertRaises(ValueError):
                agent.act(**{**args, "message": "/xhs 医药ETF"})


class SocialWorkerBoundaryTests(unittest.TestCase):
    def test_worker_pins_visible_ui_and_original_profile_without_model_arguments(self):
        from backend.product import social_collection_worker as worker
        from backend.adapters.social_browser_collector import collect
        # This checks the actual independently maintained adapter interface,
        # while the synthetic call below makes no browser/platform request.
        self.assertIn("navigation_mode", inspect.signature(collect).parameters)
        private = ROOT / ".private-social/social-collection/runs"
        private.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="worker-offline-", dir=private) as temp:
            directory = Path(temp)
            spec, output = directory / "spec.json", directory / "result.json"
            scope = validate_scope("半导体ETF")
            spec.write_text(json.dumps(scope, ensure_ascii=False), encoding="utf8")
            with patch.object(worker, "collect", return_value=result_for(scope)) as mocked, patch("builtins.print"):
                self.assertEqual(worker.main(["--spec", str(spec), "--output", str(output)]), 0)
            mocked.assert_called_once_with(ROOT, "xiaohongshu", ["半导体ETF"], max_details=3,
                                           channel="msedge", output=output, navigation_mode="visible_ui")
            spec.write_text(json.dumps({**scope, "proxy": "https://example.org"}), encoding="utf8")
            with patch.object(worker, "collect") as mocked, self.assertRaises(ValueError):
                worker.main(["--spec", str(spec), "--output", str(output)])
            mocked.assert_not_called()


@unittest.skipUnless(all((SAVED / name).is_file() for name in ("documents.jsonl", "scope.json", "knowledge.sqlite")), "Existing saved development corpus required")
class SocialGatewayTests(unittest.TestCase):
    def setUp(self):
        from radar_server import create_radar
        self.tmp = tempfile.TemporaryDirectory()
        self.private = Path(self.tmp.name)
        paths = (self.private / "catalog.sqlite", SAVED / "documents.jsonl", SAVED / "scope.json", SAVED / "knowledge.sqlite")
        self.calls = []
        def execute(scope, directory, callback):
            self.calls.append(scope)
            return result_for(scope), True
        self.server = create_radar(ROOT, paths=paths, subscription_path=self.private / "subscriptions.sqlite", social_executor=execute, social_enabled=True)
        self.base = "http://127.0.0.1:" + str(self.server.server_port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def post(self, route, value, *, csrf=True, origin=None):
        headers = {"Content-Type": "application/json", "Origin": origin or self.base}
        if csrf:
            headers["X-Narrative-CSRF"] = self.server.review_token
        try:
            with urlopen(Request(self.base + route, data=json.dumps(value).encode(), headers=headers), timeout=8) as response:
                return response.status, json.loads(response.read())
        except HTTPError as error:
            return error.code, json.loads(error.read())

    def test_agent_start_job_and_body_are_guarded_and_exact(self):
        fields = {"request_id": "social-gateway-request-01", "message": "/xhs 半导体ETF", "context": {}}
        for options in ({"csrf": False}, {"origin": "https://example.org"}):
            self.assertEqual(self.post("/api/agent/act", fields, **options)[0], 403)
        status, response = self.post("/api/agent/act", fields)
        self.assertEqual(status, 200)
        self.assertEqual(response["action"], "xiaohongshu_collect")
        job_id = response["job"]["job_id"]
        await_terminal(self.server.social_collection_jobs, job_id)
        self.assertEqual(self.post("/api/agent/act", fields)[1], response)
        self.assertEqual(len(self.calls), 1)
        for route, value in (("/api/social/collection/job", {"job_id": job_id}), ("/api/social/collection/document", {"job_id": job_id, "post_id": POST})):
            self.assertEqual(self.post(route, value, csrf=False)[0], 403)
            self.assertEqual(self.post(route, {**value, "profile": "owner"})[0], 400)
            self.assertEqual(self.post(route, value)[0], 200)
        document = self.post("/api/social/collection/document", {"job_id": job_id, "post_id": POST})[1]["record"]
        self.assertEqual(document["engagement"]["bookmarks"], 2)
        self.assertIsNone(document["engagement"]["reposts"])
        self.assertEqual(self.post("/api/social/collection/document", {"job_id": job_id, "post_id": "f" * 24})[0], 400)


if __name__ == "__main__":
    unittest.main()
