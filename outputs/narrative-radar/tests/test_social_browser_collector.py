from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend.adapters.social_browser_collector import (
    BODY_SCOPE, DOM_SCRIPT, VERSION, _append_event, browser_stop, collect,
    BrowserHalt, detail_gate, failure_proof, metadata_view, navigation_gate, normalize_snapshot, observed_post_url, page_status,
    parse_native_count, private_path, runtime_status, search_url,
    review_search_gate, review_session, snapshot_arguments, validate_queries, wait_login,
    _navigate_observe,
)


STAMP = "2026-10-19T20:00:00+08:00"
XHS = "6aa10e7f000000002b00089f"


def snapshot(platform="xiaohongshu"):
    urls = {"xiaohongshu": "https://www.xiaohongshu.com/explore/" + XHS + "?xsec_token=PRIVATE_ACCESS_MARKER",
            "xueqiu": "https://xueqiu.com/12345/67890?utm_source=example",
            "weibo": "https://weibo.com/12345/ABC123?from=search"}
    roots = {"xueqiu": ".article--full", "weibo": "article", "xiaohongshu": "#noteContainer"}
    fields = {"xueqiu": ".article__bd__detail", "weibo": "[class*='detail_wbtext']", "xiaohongshu": "#detail-desc"}
    return {"source_url": urls[platform], "root_count": 1, "root_selector": roots[platform],
            "body_fields": [{"selector": fields[platform], "visible": True, "text": "半导体\n😀 正文  "}],
            "title": "人造工程案例", "author": "平台显示名", "publication_raw": "10-19 上海", "edited_raw": None,
            "engagement_raw": {"likes": "120", "comments": "10", "reposts": None}, "blockers": [],
            "unexpanded_control_visible": False, "dom_text": "纯可见正文；没有隐藏应用状态"}


class SnapshotTests(unittest.TestCase):
    def test_exact_visible_body_and_proof_are_stable_without_dates_claim(self):
        packet = snapshot()
        record = normalize_snapshot("xiaohongshu", "半导体", packet, STAMP)
        self.assertEqual(record["body"], packet["body_fields"][0]["text"])
        self.assertEqual(record["body_hash"], sha256(record["body"].encode("utf8")).hexdigest())
        self.assertEqual(record["body_utf16_length"], len(record["body"].encode("utf-16-le")) // 2)
        self.assertEqual(record["body_scope"], BODY_SCOPE)
        self.assertEqual(record["publication_raw"], "10-19 上海")
        self.assertIsNone(record["published_at"])
        self.assertFalse(record["body_complete"])
        self.assertFalse(record["quote_eligible"])
        self.assertFalse(record["daily_eligible"])
        self.assertFalse(record["metric_eligible"])
        self.assertEqual(record["engagement"], {"likes": 120, "comments": 10, "reposts": None})
        self.assertNotIn("PRIVATE_ACCESS_MARKER", json.dumps(record))
        self.assertEqual(record["source_url"], "https://www.xiaohongshu.com/explore/" + XHS)

    def test_edited_label_never_becomes_first_publication(self):
        packet = snapshot()
        packet["publication_raw"] = "编辑于 2025-09-25 广东"
        row = normalize_snapshot("xiaohongshu", "半导体", packet, STAMP)
        self.assertIsNone(row["publication_raw"])
        self.assertEqual(row["edited_raw"], packet["publication_raw"])
        self.assertIsNone(row["published_at"])
        packet["edited_raw"] = "编辑于 2025-09-24 广东"
        with self.assertRaises(ValueError):
            normalize_snapshot("xiaohongshu", "半导体", packet, STAMP)

    def test_unknown_and_approximate_native_counts_are_not_zero(self):
        for value in (None, "赞", "1.2万", "100+", "", "10回复", "1,2", "1e3", "-1"):
            self.assertIsNone(parse_native_count(value), value)
        self.assertEqual(parse_native_count("0"), 0)
        self.assertEqual(parse_native_count("1,000"), 1000)
        for value in (True, 20, {}, "9" * 81):
            with self.assertRaises(ValueError):
                parse_native_count(value)

    def test_duplicates_of_same_dom_text_resolve_but_another_author_text_fails(self):
        packet = snapshot()
        packet["body_fields"].append({**packet["body_fields"][0], "selector": ".note-content .desc"})
        self.assertEqual(normalize_snapshot("xiaohongshu", "半导体", packet, STAMP)["dom_proof"]["own_body_unique_fields"], 1)
        packet["body_fields"].append({"selector": ".quoted-text", "visible": True, "text": "另一位作者的引用"})
        with self.assertRaises(ValueError):
            normalize_snapshot("xiaohongshu", "半导体", packet, STAMP)

    def test_hidden_or_unexpanded_content_is_not_complete(self):
        packet = snapshot()
        packet["body_fields"][0]["visible"] = False
        with self.assertRaises(ValueError):
            normalize_snapshot("xiaohongshu", "半导体", packet, STAMP)
        packet["body_fields"][0]["visible"] = True
        packet["unexpanded_control_visible"] = True
        record = normalize_snapshot("xiaohongshu", "半导体", packet, STAMP)
        self.assertIn("unexpanded", record["body_completeness_basis"])
        self.assertFalse(record["body_complete"])

    def test_missing_or_multiple_trusted_detail_root_never_reads_document_body(self):
        for changed in ({"root_count": 0}, {"root_count": 2}, {"root_selector": "document"}, {"root_count": True}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                normalize_snapshot("xiaohongshu", "半导体", {**snapshot(), **changed}, STAMP)
        self.assertNotIn("root=roots[0]||document", DOM_SCRIPT)

    def test_blocker_text_in_a_post_does_not_stop_an_unblocked_page(self):
        packet = snapshot()
        packet["body_fields"][0]["text"] = "新闻讨论请求频繁、验证码以及登录失败的原因"
        self.assertEqual(page_status(packet), "normal")
        packet["blockers"] = [{"kind": "needs_login", "visible": False}]
        self.assertEqual(page_status(packet), "normal")
        packet["blockers"].append({"kind": "needs_login", "visible": True})
        self.assertEqual(page_status(packet), "needs_login")
        with self.assertRaises(ValueError):
            normalize_snapshot("xiaohongshu", "半导体", packet, STAMP)

    def test_platform_identity_paths_are_literal_and_query_free(self):
        for platform, pid in (("xueqiu", "67890"), ("weibo", "ABC123"), ("xiaohongshu", XHS)):
            canonical, actual = observed_post_url(platform, snapshot(platform)["source_url"])
            self.assertEqual(actual, pid)
            self.assertNotIn("?", canonical)
        for url in ("https://xiaohongshu.com/explore/" + XHS,
                    "https://www.xiaohongshu.com.evil.test/explore/" + XHS,
                    "http://www.xiaohongshu.com/explore/" + XHS,
                    "https://secret@www.xiaohongshu.com/explore/" + XHS,
                    "https://www.xiaohongshu.com:8443/explore/" + XHS,
                    "https://www.xiaohongshu.com/explore/not-an-id"):
            with self.assertRaises(ValueError):
                observed_post_url("xiaohongshu", url)

    def test_actually_observed_snow_www_alias_keeps_host_and_identity(self):
        for host in ("xueqiu.com", "www.xueqiu.com"):
            canonical, pid = observed_post_url("xueqiu", "https://" + host + "/12345/67890?utm_source=example")
            self.assertEqual(canonical, "https://" + host + "/12345/67890")
            self.assertEqual(pid, "67890")
            for mode, path in (("home", "/"), ("home_confirmed", "/"), ("search", "/k?q=半导体")):
                navigation_gate("xueqiu", "https://" + host + path, mode, SimpleNamespace(status=200))
        with self.assertRaises(ValueError):
            observed_post_url("xueqiu", "https://www.xueqiu.com.evil.test/12345/67890")

    def test_query_and_observation_boundaries(self):
        for queries in ([], ["a", "b", "c"], ["a", "a"], ["https://evil.test"], ["半导体\n"], ["site:x.com 半导体"]):
            with self.assertRaises(ValueError):
                validate_queries(queries)
        self.assertIn("%E5%8D%8A", search_url("xiaohongshu", "半导体"))
        with self.assertRaises(ValueError):
            normalize_snapshot("xiaohongshu", "半导体", snapshot(), "2026-10-19T20:00:00")

    def test_dom_script_has_no_hidden_state_api_or_cookie_reader(self):
        for forbidden in ("fetch(", "XMLHttpRequest", "document.cookie", "localStorage", "sessionStorage", "__INITIAL_STATE__", "__NEXT_DATA__", "window."):
            self.assertNotIn(forbidden, DOM_SCRIPT)
        self.assertIn("innerText", DOM_SCRIPT)
        for platform in ("xueqiu", "weibo", "xiaohongshu"):
            self.assertEqual(snapshot_arguments(platform, "detail")["mode"], "detail")


class LocalStateTests(unittest.TestCase):
    def test_private_output_and_missing_dependency_are_network_free(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaises(ValueError):
                private_path(root, root / "public.json")
            with patch("backend.adapters.social_browser_collector.importlib.util.find_spec", return_value=None):
                status = runtime_status(root, "weibo")
                self.assertEqual(status["status"], "playwright_dependency_missing")
                self.assertFalse(status["browser_started"])
                result = collect(root, "weibo", ["半导体"])
                self.assertEqual(result["status"], "playwright_dependency_missing")
                self.assertEqual(result["records"], [])
                self.assertFalse(result["cookies_read"])
            output = list((root / ".private-social/browser-collection/weibo").glob("*/result.json"))
            self.assertEqual(len(output), 1)

    def test_existing_browser_stop_never_launches_or_erases_api_stops(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            api = root / ".private-social/daily-collection/source-stops.json"
            api.parent.mkdir(parents=True)
            api.write_text('{"xueqiu":{"status":"redirect_not_followed"}}', encoding="utf8")
            original = api.read_bytes()
            _append_event(root, "xueqiu", {"event": "stop", "id": "old", "status": "needs_login", "observed_at": STAMP})
            result = collect(root, "xueqiu", ["半导体"])
            self.assertEqual(result["status"], "blocked_previous_browser_stop")
            self.assertEqual(api.read_bytes(), original)
            self.assertEqual(browser_stop(root, "xueqiu")["id"], "old")
            _append_event(root, "xueqiu", {"event": "human_login_confirmation", "acknowledged_stop_id": "wrong"})
            self.assertIsNotNone(browser_stop(root, "xueqiu"))
            _append_event(root, "xueqiu", {"event": "human_login_confirmation", "acknowledged_stop_id": "old"})
            self.assertIsNone(browser_stop(root, "xueqiu"))
            self.assertEqual(api.read_bytes(), original)

    def test_challenge_stop_cannot_be_cleared_by_login_confirmation(self):
        with tempfile.TemporaryDirectory() as temp:
            _append_event(temp, "weibo", {"event": "stop", "id": "old", "status": "human_verification_required", "observed_at": STAMP})
            _append_event(temp, "weibo", {"event": "human_login_confirmation", "acknowledged_stop_id": "old"})
            self.assertEqual(browser_stop(temp, "weibo")["status"], "human_verification_required")

    def test_cli_metadata_contains_neither_body_author_nor_query_access_value(self):
        result = {"schema_version": VERSION, "platform": "xiaohongshu", "status": "partial",
                  "records": [normalize_snapshot("xiaohongshu", "半导体", snapshot(), STAMP)], "candidates": [],
                  "failures": [{"code": "fixture_gap"}], "queries": ["半导体"]}
        exported = json.dumps(metadata_view(result), ensure_ascii=False)
        for private in ("平台显示名", "PRIVATE_ACCESS_MARKER", "正文", "半导体"):
            self.assertNotIn(private, exported)


class FakeControls:
    def count(self):
        return 0


class FakePage:
    def __init__(self, blocker=None):
        self.gotos = []
        self.blocker = blocker
        self.url = "about:blank"
        self.mouse = SimpleNamespace(wheel=lambda *args: None)
    def set_default_timeout(self, timeout):
        pass
    def goto(self, url, **kwargs):
        self.gotos.append(url)
        self.url = url
        return SimpleNamespace(status=200)
    def wait_for_timeout(self, milliseconds):
        pass
    def get_by_text(self, *args, **kwargs):
        return FakeControls()
    def locator(self, selector):
        return SimpleNamespace(count=lambda: 1, get_by_text=lambda *args, **kwargs: FakeControls())
    def evaluate(self, script, arguments):
        if arguments["mode"] == "search":
            return {"source_url": self.url, "blockers": [], "links": [{"href": snapshot()["source_url"], "text": "标题"},
                                                {"href": snapshot()["source_url"], "text": "重复实际链接"},
                                                {"href": "https://evil.example/post", "text": "站外"}], "dom_text": "只可见列表文字"}
        result = snapshot()
        if self.blocker:
            result["blockers"] = [{"kind": self.blocker, "visible": True}]
        return result


class FakeContext:
    def __init__(self, page):
        self.pages = [page]
        self.closed = False
    def close(self):
        self.closed = True


class FakeRuntime:
    def __init__(self, context):
        self.context = context
        self.calls = []
        self.chromium = self
    def launch_persistent_context(self, profile, **options):
        self.calls.append((profile, options))
        return self.context
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False


class DriverTests(unittest.TestCase):
    def test_stop_rechecked_under_profile_lock_and_saved_before_close(self):
        with tempfile.TemporaryDirectory() as temp:
            context = FakeContext(FakePage())
            runtime = FakeRuntime(context)
            module = SimpleNamespace(sync_playwright=lambda: runtime)
            health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
            with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch("backend.adapters.social_browser_collector.browser_stop", side_effect=[None, {"status": "rate_limited"}]), patch.dict(sys.modules, {"playwright.sync_api": module}):
                result = collect(temp, "xiaohongshu", ["半导体"])
            self.assertEqual(result["status"], "blocked_previous_browser_stop")
            self.assertEqual(runtime.calls, [])
        with tempfile.TemporaryDirectory() as temp:
            context = FakeContext(FakePage("needs_login"))
            closed = []
            def close_after_stop():
                closed.append(browser_stop(temp, "xiaohongshu")["status"])
            context.close = close_after_stop
            runtime = FakeRuntime(context)
            module = SimpleNamespace(sync_playwright=lambda: runtime)
            health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
            with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                result = collect(temp, "xiaohongshu", ["半导体"])
            self.assertEqual(closed, ["needs_login"])
            self.assertTrue(result["browser_stop_recorded"])

    def test_login_navigation_failure_keeps_safe_origin_and_private_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            page = FakePage()
            def redirected(url, **kwargs):
                page.url = "https://unexpected.example/login?private=PRIVATE_ACCESS_MARKER"
                return SimpleNamespace(status=200)
            page.goto = redirected
            page.evaluate = lambda *args: self.fail("Wrong host must precede DOM inspection")
            runtime = FakeRuntime(FakeContext(page))
            module = SimpleNamespace(sync_playwright=lambda: runtime)
            health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
            with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                result = wait_login(temp, "xueqiu", timeout_seconds=20, confirm=lambda *args: self.fail("Wrong host must never prompt"))
            self.assertEqual(result["status"], "unexpected_navigation_destination")
            self.assertEqual(result["http_status"], 200)
            self.assertTrue(result["network_checked"])
            self.assertEqual(result["final_host"], "unexpected.example")
            self.assertNotIn("PRIVATE_ACCESS_MARKER", json.dumps(result))
            receipts = list((Path(temp) / ".private-social/browser-collection/xueqiu/login-receipts").glob("*.json"))
            self.assertEqual(len(receipts), 1)
            self.assertEqual(json.loads(receipts[0].read_text(encoding="utf8")), result)

    def test_wait_login_http_refusal_never_prompts_or_clears_old_stop(self):
        for status, expected in ((401, "needs_login"), (403, "access_denied"), (429, "rate_limited")):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as temp:
                _append_event(temp, "xiaohongshu", {"event": "stop", "id": "login", "status": "needs_login", "observed_at": STAMP})
                page = FakePage()
                def refused(url, **kwargs):
                    page.url = url
                    return SimpleNamespace(status=status)
                page.goto = refused
                page.evaluate = lambda *args: self.fail("HTTP refusal must precede DOM evaluation")
                runtime = FakeRuntime(FakeContext(page))
                module = SimpleNamespace(sync_playwright=lambda: runtime)
                health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
                with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                    result = wait_login(temp, "xiaohongshu", timeout_seconds=20, confirm=lambda *args: self.fail("Refusal must never prompt"))
                self.assertEqual(result["status"], expected)
                self.assertEqual(browser_stop(temp, "xiaohongshu")["status"], expected)
                journal = (Path(temp) / ".private-social/browser-collection/xiaohongshu/stop-events.jsonl").read_text(encoding="utf8")
                self.assertNotIn("human_login_confirmation", journal)

    def test_wait_login_blocker_and_passport_cannot_be_confirmed_as_ready(self):
        with self.assertRaises(BrowserHalt) as caught:
            navigation_gate("weibo", "https://passport.weibo.com/sso/signin", "home_confirmed")
        self.assertEqual(caught.exception.status, "needs_login")
        with self.assertRaises(BrowserHalt):
            navigation_gate("weibo", "https://evil.example/login", "home")
        for expected in ("human_verification_required", "rate_limited"):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as temp:
                page = FakePage()
                original = page.evaluate
                def blocked(script, arguments):
                    value = original(script, arguments)
                    value["blockers"] = [{"visible": True, "kind": expected}]
                    return value
                page.evaluate = blocked
                runtime = FakeRuntime(FakeContext(page))
                module = SimpleNamespace(sync_playwright=lambda: runtime)
                health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
                with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                    result = wait_login(temp, "weibo", timeout_seconds=20, confirm=lambda *args: self.fail("Challenge must never prompt"))
                self.assertEqual(result["status"], expected)
                self.assertEqual(browser_stop(temp, "weibo")["status"], expected)

    def test_http_refusals_stop_before_reading_or_expanding_and_persist(self):
        for status, expected in ((401, "needs_login"), (403, "access_denied"), (429, "rate_limited")):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as temp:
                page = FakePage()
                def refused(url, **kwargs):
                    page.gotos.append(url)
                    page.url = url
                    return SimpleNamespace(status=status)
                page.goto = refused
                page.evaluate = lambda *args: self.fail("refusal must precede DOM inspection")
                context = FakeContext(page)
                runtime = FakeRuntime(context)
                module = SimpleNamespace(sync_playwright=lambda: runtime)
                health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
                with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                    result = collect(temp, "xiaohongshu", ["半导体", "芯片"])
                self.assertEqual(result["status"], expected)
                self.assertEqual(len(page.gotos), 1)
                self.assertEqual(browser_stop(temp, "xiaohongshu")["status"], expected)

    def test_final_search_destination_and_detail_id_before_ui_actions(self):
        for url in ("https://evil.example/search", "http://s.weibo.com/weibo", "https://s.weibo.com:8443/weibo"):
            with self.subTest(url=url), self.assertRaises(BrowserHalt):
                navigation_gate("weibo", url, "search", SimpleNamespace(status=200))
        with self.assertRaises(BrowserHalt) as caught:
            navigation_gate("weibo", "https://passport.weibo.com/sso/signin", "search")
        self.assertEqual(caught.exception.status, "needs_login")
        with self.assertRaises(BrowserHalt):
            navigation_gate("weibo", "https://weibo.com/12345/OTHER", "detail", expected_id="ABC123")
        navigation_gate("weibo", "https://weibo.com/12345/ABC123", "detail", expected_id="ABC123")
        with self.assertRaises(BrowserHalt):
            detail_gate("xiaohongshu", {**snapshot(), "root_count": 0})

    def test_bounded_driver_uses_observed_links_and_only_private_proofs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            context = FakeContext(FakePage())
            runtime = FakeRuntime(context)
            module = SimpleNamespace(sync_playwright=lambda: runtime)
            health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
            with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                result = collect(root, "xiaohongshu", ["半导体", "芯片"], max_details=1)
            self.assertEqual(result["status"], "complete_bounded")
            self.assertEqual(len(result["records"]), 2)
            self.assertEqual(len(result["candidates"]), 2)
            self.assertEqual(len(context.pages[0].gotos), 4)
            self.assertIn("PRIVATE_ACCESS_MARKER", context.pages[0].gotos[1])
            self.assertNotIn("PRIVATE_ACCESS_MARKER", json.dumps(result))
            self.assertTrue(context.closed)
            self.assertFalse(runtime.calls[0][1]["headless"])
            self.assertEqual(runtime.calls[0][1]["channel"], "msedge")
            proof_files = list((root / ".private-social").rglob("detail-*.json"))
            self.assertEqual(len(proof_files), 2)


class SessionReviewTests(unittest.TestCase):
    def seed(self, root, status="human_verification_required", query="半导体ETF"):
        _append_event(root, "xiaohongshu", {"event": "stop", "id": "old", "status": status, "observed_at": STAMP, "query": query})

    def environment(self, page):
        runtime = FakeRuntime(FakeContext(page))
        return runtime, SimpleNamespace(sync_playwright=lambda: runtime)

    def test_human_review_navigates_only_home_and_acknowledges_exact_stopped_search(self):
        with tempfile.TemporaryDirectory() as temp:
            self.seed(temp)
            page = FakePage()
            runtime, module = self.environment(page)
            health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
            def confirmed(timeout):
                page.url = "https://www.xiaohongshu.com/search_result?keyword=%E5%8D%8A%E5%AF%BC%E4%BD%93ETF&source=web_search_result_notes"
                return True
            with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                result = review_session(temp, "xiaohongshu", "半导体ETF", timeout_seconds=20, confirm=confirmed)
            self.assertEqual(result["status"], "human_session_review_restored_exact_search")
            self.assertTrue(result["restored"])
            self.assertEqual(result["automated_searches"], 0)
            self.assertEqual(page.gotos, ["https://www.xiaohongshu.com/"])
            self.assertIsNone(browser_stop(temp, "xiaohongshu"))
            self.assertEqual(len(result["proofs"]), 2)
            proof_path = (Path(temp) / ".private-social/browser-collection/xiaohongshu/session-reviews" /
                          result["receipt_id"] / result["proofs"][-1]["capture_file"])
            proof = json.loads(proof_path.read_text(encoding="utf8"))
            self.assertEqual(proof["observed_search_query"], "半导体ETF")
            self.assertIn("DOM_observed_url", proof["observed_search_query_basis"])
            self.assertFalse(result["collection_started"])
            journal = (Path(temp) / ".private-social/browser-collection/xiaohongshu/stop-events.jsonl").read_text(encoding="utf8")
            self.assertIn('"acknowledged_stop_id":"old"', journal)
            self.assertIn('"event":"stop"', journal)
            self.assertNotIn("PRIVATE_ACCESS_MARKER", journal)

    def test_review_refusals_and_wrong_original_query_launch_nothing(self):
        for status in ("access_denied", "rate_limited"):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as temp:
                self.seed(temp, status=status)
                runtime, module = self.environment(FakePage())
                with patch.dict(sys.modules, {"playwright.sync_api": module}):
                    result = review_session(temp, "xiaohongshu", "半导体ETF", confirm=lambda *_: True)
                self.assertEqual(result["status"], "session_review_not_allowed_for_this_stop")
                self.assertEqual(runtime.calls, [])
                self.assertEqual(browser_stop(temp, "xiaohongshu")["status"], status)
        with tempfile.TemporaryDirectory() as temp:
            self.seed(temp)
            result = review_session(temp, "xiaohongshu", "其他查询", confirm=lambda *_: True)
            self.assertEqual(result["status"], "session_review_original_query_unverified")
            self.assertFalse(result["network_attempted"])

    def test_actual_search_query_and_verified_post_links_are_required(self):
        page = FakePage()
        page.url = "https://www.xiaohongshu.com/search_result?keyword=半导体ETF"
        snap = page.evaluate(None, {"mode": "search"})
        for url in ("https://www.xiaohongshu.com/", "https://www.xiaohongshu.com/search_result?keyword=其他",
                    "https://www.xiaohongshu.com/search_result?keyword=半导体ETF&keyword=半导体ETF",
                    "https://www.xiaohongshu.com/search_result?query=半导体ETF"):
            with self.subTest(url=url), self.assertRaises(BrowserHalt):
                review_search_gate("xiaohongshu", "半导体ETF", url, snap)
        correct = "https://www.xiaohongshu.com/search_result?keyword=半导体ETF"
        with self.assertRaises(BrowserHalt):
            review_search_gate("xiaohongshu", "半导体ETF", correct,
                               {**snap, "links": [{"href": "https://www.xiaohongshu.com/login", "text": "登录"}]})
        self.assertEqual(review_search_gate("xiaohongshu", "半导体ETF", correct, snap), 1)
        with self.assertRaises(BrowserHalt):
            review_search_gate("xiaohongshu", "半导体ETF", correct,
                               {**snap, "source_url": "https://www.xiaohongshu.com/search_result?keyword=其他"})
        with self.assertRaises(BrowserHalt):
            review_search_gate("xiaohongshu", "半导体ETF", correct, {**snap, "source_url": None})

    def test_old_stop_without_query_requires_original_failed_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            run_id = "social-browser-0123456789abcdef"
            _append_event(temp, "xiaohongshu", {"event": "stop", "id": "old", "status": "human_verification_required", "observed_at": STAMP, "run_id": run_id})
            directory = Path(temp) / ".private-social/browser-collection/xiaohongshu" / run_id
            directory.mkdir()
            receipt = {"schema_version": VERSION, "platform": "xiaohongshu", "run_id": run_id, "queries": ["半导体ETF"],
                       "failures": [{"query": "半导体ETF", "code": "human_verification_required", "stage": "search"}]}
            (directory / "result.json").write_text(json.dumps(receipt), encoding="utf8")
            page = FakePage()
            runtime, module = self.environment(page)
            health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
            def confirmed(timeout):
                page.url = "https://www.xiaohongshu.com/search_result?keyword=半导体ETF"
                return True
            with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                result = review_session(temp, "xiaohongshu", "半导体ETF", confirm=confirmed)
            self.assertTrue(result["restored"])

    def test_new_http_refusal_during_human_review_is_sticky_and_not_acknowledged(self):
        with tempfile.TemporaryDirectory() as temp:
            self.seed(temp)
            page = FakePage()
            page.main_frame = object()
            callbacks = []
            page.on = lambda event, callback: callbacks.append(callback)
            runtime, module = self.environment(page)
            health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
            def confirmed(timeout):
                page.url = "https://www.xiaohongshu.com/search_result?keyword=半导体ETF"
                callbacks[0](SimpleNamespace(status=429, request=SimpleNamespace(is_navigation_request=lambda: True), frame=page.main_frame))
                return True
            with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                result = review_session(temp, "xiaohongshu", "半导体ETF", confirm=confirmed)
            self.assertFalse(result["restored"])
            self.assertEqual(result["status"], "rate_limited")
            self.assertEqual(browser_stop(temp, "xiaohongshu")["status"], "rate_limited")

    def test_private_failure_proof_preserves_visible_blocker_display_without_link_tokens(self):
        with tempfile.TemporaryDirectory() as temp:
            value = snapshot()
            value.update(blockers=[{"kind": "needs_login", "visible": True, "selector": ".login-modal", "display_raw": "验证码登录 获取短信验证码"}],
                         links=[{"href": value["source_url"], "text": "搜索结果标题"}])
            result = failure_proof(temp, "xiaohongshu", "半导体ETF", "search", "needs_login", value, STAMP)
            raw = (Path(temp) / result["capture_file"]).read_text(encoding="utf8")
            self.assertEqual(sha256(raw.encode("utf8")).hexdigest(), result["capture_sha256"])
            self.assertIn("验证码登录 获取短信验证码", raw)
            self.assertIn("纯可见正文", raw)
            self.assertNotIn("PRIVATE_ACCESS_MARKER", raw)

    def test_visible_detail_login_stops_all_remaining_source_operations(self):
        with tempfile.TemporaryDirectory() as temp:
            context = FakeContext(FakePage("needs_login"))
            runtime = FakeRuntime(context)
            module = SimpleNamespace(sync_playwright=lambda: runtime)
            health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
            with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                result = collect(temp, "xiaohongshu", ["半导体", "芯片"])
            self.assertEqual(result["status"], "needs_login")
            self.assertEqual(len(context.pages[0].gotos), 2)
            self.assertEqual(result["records"], [])
            self.assertEqual(browser_stop(temp, "xiaohongshu")["status"], "needs_login")

    def test_wait_login_is_separate_human_confirmation_not_collection(self):
        with tempfile.TemporaryDirectory() as temp:
            context = FakeContext(FakePage())
            runtime = FakeRuntime(context)
            module = SimpleNamespace(sync_playwright=lambda: runtime)
            health = {"status": "local_configuration_only_not_login_check", "profile_present": False}
            _append_event(temp, "xiaohongshu", {"event": "stop", "id": "login", "status": "needs_login", "observed_at": STAMP})
            seen = []
            with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                result = wait_login(temp, "xiaohongshu", timeout_seconds=20, confirm=lambda value: seen.append(value) or True)
            self.assertEqual(seen, [20])
            self.assertEqual(result["status"], "human_confirmed_profile_ready_not_independent_login_verification")
            self.assertFalse(result["collection_started"])
            self.assertFalse(result["login_identity_verified"])
            self.assertIsNone(browser_stop(temp, "xiaohongshu"))
            self.assertEqual(len(context.pages[0].gotos), 1)
            self.assertTrue(context.closed)


class HumanConfirmedSearchReviewTests(unittest.TestCase):
    def seed(self, root, status="human_verification_required", query="半导体ETF"):
        _append_event(root, "xiaohongshu", {"event": "stop", "id": "old", "status": status, "observed_at": STAMP, "query": query})

    def execute(self, root, page, query="半导体ETF"):
        runtime = FakeRuntime(FakeContext(page))
        module = SimpleNamespace(sync_playwright=lambda: runtime)
        health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
        with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
            result = review_session(root, "xiaohongshu", query, human_confirmed_search=True,
                                    confirm=lambda *_: self.fail("Trusted explicit human statement never prompts again"))
        return result, runtime

    def test_explicit_human_statement_causes_one_search_no_home_prompt_or_detail(self):
        with tempfile.TemporaryDirectory() as temp:
            self.seed(temp)
            untouched = Path(temp) / ".private-social/old-timeout.json"
            untouched.write_bytes(b'{"restored":false,"status":"session_review_not_confirmed_before_deadline"}')
            before = untouched.read_bytes()
            page = FakePage()
            original = page.goto
            def goto_once(url, **kwargs):
                self.assertEqual(browser_stop(temp, "xiaohongshu")["id"], "old")
                return original(url, **kwargs)
            page.goto = goto_once
            page.locator = lambda *_: self.fail("Session review never opens detail or expands text")
            result, runtime = self.execute(temp, page)
            self.assertTrue(result["restored"])
            self.assertEqual(result["automated_searches"], 1)
            self.assertEqual(result["human_confirmation_basis"], "explicit_user_statement_same_query_results")
            self.assertEqual(page.gotos, [search_url("xiaohongshu", "半导体ETF")])
            self.assertIsNone(browser_stop(temp, "xiaohongshu"))
            self.assertEqual(untouched.read_bytes(), before)
            self.assertFalse(result["collection_started"])
            self.assertFalse(result["login_identity_verified"])

    def test_one_search_http_refusal_never_recovers_or_retries(self):
        for code, expected in ((401, "needs_login"), (403, "access_denied"), (429, "rate_limited")):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as temp:
                self.seed(temp)
                page = FakePage()
                def refused(url, **kwargs):
                    page.gotos.append(url)
                    page.url = url
                    return SimpleNamespace(status=code)
                page.goto = refused
                result, runtime = self.execute(temp, page)
                self.assertEqual(result["status"], expected)
                self.assertFalse(result["restored"])
                self.assertEqual(result["automated_searches"], 1)
                self.assertEqual(len(page.gotos), 1)
                self.assertEqual(browser_stop(temp, "xiaohongshu")["status"], expected)
                self.assertEqual(len(result["proofs"]), 1)

    def test_one_search_visible_challenge_or_login_stops_with_original_dom_proof(self):
        for expected in ("human_verification_required", "needs_login"):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as temp:
                self.seed(temp)
                page = FakePage()
                original = page.evaluate
                def blocked(script, arguments):
                    value = original(script, arguments)
                    value["blockers"] = [{"kind": expected, "visible": True, "selector": ".login-modal", "display_raw": "待本人正常处理"}]
                    return value
                page.evaluate = blocked
                result, runtime = self.execute(temp, page)
                self.assertEqual(result["status"], expected)
                self.assertFalse(result["restored"])
                self.assertEqual(len(page.gotos), 1)
                self.assertEqual(browser_stop(temp, "xiaohongshu")["status"], expected)
                proof_path = (Path(temp) / ".private-social/browser-collection/xiaohongshu/session-reviews" /
                              result["receipt_id"] / result["proofs"][0]["capture_file"])
                self.assertIn("待本人正常处理", proof_path.read_text(encoding="utf8"))

    def test_preflight_guards_and_wrong_snapshot_search_never_acknowledge(self):
        for status, query in (("rate_limited", "半导体ETF"), ("access_denied", "半导体ETF"), ("human_verification_required", "其他词")):
            with self.subTest(status=status, query=query), tempfile.TemporaryDirectory() as temp:
                self.seed(temp, status=status)
                page = FakePage()
                result, runtime = self.execute(temp, page, query)
                self.assertFalse(result["restored"])
                self.assertEqual(result["automated_searches"], 0)
                self.assertEqual(page.gotos, [])
                self.assertEqual(runtime.calls, [])
                self.assertIsNotNone(browser_stop(temp, "xiaohongshu"))
        with tempfile.TemporaryDirectory() as temp:
            self.seed(temp)
            page = FakePage()
            original = page.evaluate
            def wrong_snapshot(script, arguments):
                value = original(script, arguments)
                value["source_url"] = "https://www.xiaohongshu.com/search_result?keyword=其他词"
                return value
            page.evaluate = wrong_snapshot
            result, runtime = self.execute(temp, page)
            self.assertEqual(result["status"], "review_search_query_mismatch")
            self.assertFalse(result["restored"])
            self.assertEqual(len(page.gotos), 1)
            self.assertIsNotNone(browser_stop(temp, "xiaohongshu"))


class TimeoutPage(FakePage):
    def __init__(self, status=None):
        super().__init__()
        self.main_frame = object()
        self.callbacks = []
        self.response_status = status
        self.reads = 0
    def on(self, event, callback):
        self.callbacks.append(callback)
    def remove_listener(self, event, callback):
        self.callbacks.remove(callback)
    def goto(self, url, **kwargs):
        self.gotos.append(url)
        self.url = url
        if self.response_status is not None:
            response = SimpleNamespace(status=self.response_status, frame=self.main_frame,
                                       request=SimpleNamespace(is_navigation_request=lambda: True))
            for callback in list(self.callbacks):
                callback(response)
        raise TimeoutError("Synthetic DOMContentLoaded wait; no real browser or traffic")
    def evaluate(self, script, arguments):
        self.reads += 1
        return super().evaluate(script, arguments)


class NavigationTimeoutTests(unittest.TestCase):
    def observe(self, page, directory=None, mode="search"):
        return _navigate_observe(page, "xiaohongshu", search_url("xiaohongshu", "半导体ETF")
            if mode == "search" else snapshot()["source_url"], mode=mode, query="半导体ETF",
            expected_id=XHS if mode != "search" else None, proof_directory=directory)

    def test_same_navigation_timeout_can_observe_exact_query_without_fabricating_http(self):
        with tempfile.TemporaryDirectory() as temp:
            page = TimeoutPage()
            value, receipt = self.observe(page, temp)
            self.assertEqual(len(page.gotos), 1)
            self.assertEqual(page.reads, 1)
            self.assertEqual(receipt["observed_search_query"], "半导体ETF")
            self.assertTrue(receipt["timed_out"])
            self.assertTrue(receipt["continued_from_same_navigation"])
            self.assertFalse(receipt["response_seen"])
            self.assertIsNone(receipt["http_status"])
            self.assertIsNotNone(receipt["timeout_at"])
            self.assertIsNotNone(receipt["dom_observed_at"])
            self.assertEqual(page.callbacks, [])
            proof = json.loads((Path(temp) / receipt["timeout_proof"]["capture_file"]).read_text(encoding="utf8"))
            self.assertEqual(proof["observed_search_query"], "半导体ETF")
            self.assertEqual(len(proof["post_links"]), 2)
            self.assertNotIn("PRIVATE_ACCESS_MARKER", json.dumps(proof))

    def test_observed_200_is_distinct_from_navigation_wait_completion(self):
        page = TimeoutPage(200)
        _, receipt = self.observe(page)
        self.assertTrue(receipt["response_seen"])
        self.assertEqual(receipt["http_status"], 200)
        self.assertTrue(receipt["timed_out"])
        self.assertEqual(len(page.gotos), 1)

    def test_timeout_http_refusal_wins_before_any_dom_read(self):
        for code, status in ((401, "needs_login"), (403, "access_denied"), (429, "rate_limited")):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as temp:
                page = TimeoutPage(code)
                with self.assertRaises(BrowserHalt) as caught:
                    self.observe(page, temp)
                self.assertEqual(caught.exception.status, status)
                self.assertEqual(caught.exception.http_status, code)
                self.assertEqual(caught.exception.navigation["http_status"], code)
                self.assertEqual(page.reads, 0)
                self.assertEqual(len(page.gotos), 1)
                self.assertEqual(page.callbacks, [])

    def test_timeout_wrong_query_empty_results_and_visible_challenge_never_continue(self):
        for case, expected in (("wrong_query", "review_search_query_mismatch"),
                               ("no_links", "review_has_no_verified_post_links"),
                               ("challenge", "human_verification_required")):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temp:
                page = TimeoutPage()
                original = page.evaluate
                def changed(script, arguments):
                    value = original(script, arguments)
                    if case == "wrong_query":
                        value["source_url"] = "https://www.xiaohongshu.com/search_result?keyword=其他词"
                    elif case == "no_links":
                        value["links"] = []
                    else:
                        value["blockers"] = [{"kind": "human_verification_required", "visible": True}]
                    return value
                page.evaluate = changed
                with self.assertRaises(BrowserHalt) as caught:
                    self.observe(page, temp)
                self.assertEqual(caught.exception.status, expected)
                self.assertFalse(caught.exception.navigation["continued_from_same_navigation"])
                self.assertEqual(len(page.gotos), 1)
                self.assertIn("timeout_proof", caught.exception.navigation)

    def test_timeout_dom_failure_still_has_unknown_http_and_safe_private_diagnostic(self):
        with tempfile.TemporaryDirectory() as temp:
            page = TimeoutPage()
            def broken(*args):
                raise RuntimeError("Synthetic DOM evaluation failure")
            page.evaluate = broken
            with self.assertRaises(BrowserHalt) as caught:
                self.observe(page, temp)
            receipt = caught.exception.navigation
            self.assertEqual(caught.exception.status, "navigation_dom_observation_failed")
            self.assertEqual(receipt["dom_error_type"], "RuntimeError")
            self.assertIsNone(receipt["http_status"])
            self.assertIsNone(receipt["dom_observed_at"])
            self.assertTrue((Path(temp) / receipt["timeout_proof"]["capture_file"]).is_file())
            self.assertEqual(len(page.gotos), 1)

    def test_timeout_detail_requires_expected_id_in_both_observed_urls(self):
        page = TimeoutPage()
        original = page.evaluate
        def wrong_id(script, arguments):
            value = original(script, arguments)
            value["source_url"] = "https://www.xiaohongshu.com/explore/" + "0" * 24
            return value
        page.evaluate = wrong_id
        with self.assertRaises(BrowserHalt) as caught:
            self.observe(page, mode="gate")
        self.assertEqual(caught.exception.status, "unexpected_navigation_destination")
        self.assertEqual(len(page.gotos), 1)

    def test_bounded_collect_uses_timeout_dom_without_any_second_search(self):
        with tempfile.TemporaryDirectory() as temp:
            page = TimeoutPage(200)
            runtime = FakeRuntime(FakeContext(page))
            module = SimpleNamespace(sync_playwright=lambda: runtime)
            health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
            with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                result = collect(temp, "xiaohongshu", ["半导体ETF"], max_details=1)
            self.assertEqual(result["status"], "complete_bounded")
            self.assertEqual(len(result["records"]), 1)
            self.assertEqual(len(page.gotos), 2)
            self.assertEqual(sum("keyword=" in url for url in page.gotos), 1)
            self.assertEqual(len(result["navigations"]), 2)
            self.assertTrue(all(row["timed_out"] for row in result["navigations"]))
            self.assertTrue(runtime.context.closed)

    def test_timeout_review_preserves_old_receipts_and_http_refusals_still_persist(self):
        for code in (None, 429):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as temp:
                _append_event(temp, "xiaohongshu", {"event": "stop", "id": "original", "status": "human_verification_required", "query": "半导体ETF", "observed_at": STAMP})
                page = TimeoutPage(code)
                runtime = FakeRuntime(FakeContext(page))
                module = SimpleNamespace(sync_playwright=lambda: runtime)
                health = {"status": "local_configuration_only_not_login_check", "profile_present": True}
                with patch("backend.adapters.social_browser_collector.runtime_status", return_value=health), patch.dict(sys.modules, {"playwright.sync_api": module}):
                    result = review_session(temp, "xiaohongshu", "半导体ETF", human_confirmed_search=True)
                self.assertEqual(result["restored"], code is None)
                self.assertEqual(result["network_checked"], code is not None)
                self.assertEqual(result["http_status"], code)
                self.assertEqual(len(page.gotos), 1)
                if code:
                    self.assertEqual(browser_stop(temp, "xiaohongshu")["status"], "rate_limited")
                    self.assertEqual(page.reads, 0)


class XhsVisibleFieldTests(unittest.TestCase):
    def test_dates_keep_all_evidence_and_bookmarks_are_never_reposts(self):
        packet = snapshot()
        packet.update(date_evidence=[{"field": "date", "selector": ".note-content .date", "text": "编辑于 2025-09-25 广东", "visible": True}],
                      publication_raw="编辑于 2025-09-25 广东", engagement_root_selector=".interactions", engagement_root_count=1)
        packet["engagement_raw"].update(bookmarks="51")
        row = normalize_snapshot("xiaohongshu", "半导体ETF", packet, STAMP)
        self.assertEqual(row["date_evidence"], packet["date_evidence"])
        self.assertIsNone(row["publication_raw"])
        self.assertEqual(row["edited_raw"], "编辑于 2025-09-25 广东")
        self.assertIsNone(row["published_at"])
        self.assertEqual(row["engagement"]["bookmarks"], 51)
        self.assertIsNone(row["engagement"]["reposts"])
        self.assertEqual(row["engagement_root"], {"selector": ".interactions", "count": 1})
        packet["engagement_root_count"] = 0
        with self.assertRaises(ValueError):
            normalize_snapshot("xiaohongshu", "半导体ETF", packet, STAMP)

    @unittest.skipUnless(shutil.which("node"), "Offline JavaScript runtime unavailable")
    def test_dom_own_toolbar_excludes_comment_likes_and_conflicting_dates_stay_raw(self):
        harness = r"""
const input=JSON.parse(process.argv[1]);
const node=(text,map={})=>({innerText:text,getClientRects:()=>[{}],matches:()=>false,querySelectorAll:s=>map[s]||[]});
global.getComputedStyle=()=>({visibility:'visible',display:'block'});
global.location={href:'https://www.xiaohongshu.com/explore/6aa10e7f000000002b00089f'};
const comment=node('900');
const toolbar=node('',{'.like-wrapper .count':[node('12')],'.chat-wrapper .count':[node('3')],'.collect-wrapper .count':[node('7')]});
const root=node('',{'#detail-desc':[node('ETF原文')],'.interaction-container > .interactions.engage-bar':input.toolbar?[toolbar]:[],'.like-wrapper .count':[comment],'.note-content .date':[node('10-18 上海'),node('编辑于 10-19 上海')]});
global.document={body:node('ETF原文和评论'),querySelectorAll:s=>s==='#noteContainer'?[root]:[]};
const result=eval('('+input.script+')')(input.args);
process.stdout.write(JSON.stringify(result));
"""
        for toolbar in (True, False):
            arguments = {"script": DOM_SCRIPT, "args": snapshot_arguments("xiaohongshu", "detail"), "toolbar": toolbar}
            result = subprocess.run([shutil.which("node"), "-e", harness, json.dumps(arguments)],
                                    capture_output=True, text=True, encoding="utf8", check=True)
            value = json.loads(result.stdout)
            self.assertEqual(value["engagement_raw"]["likes"], "12" if toolbar else None)
            self.assertEqual(value["engagement_raw"]["bookmarks"], "7" if toolbar else None)
            self.assertIsNone(value["engagement_raw"]["reposts"])
            self.assertIsNone(value["publication_raw"])
            self.assertEqual(len(value["date_evidence"]), 2)


if __name__ == "__main__":
    unittest.main()
