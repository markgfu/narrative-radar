"""Offline UI-search contracts; fake pages make no browser/platform requests."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, quote, urlsplit

from backend.adapters.social_browser_collector import (
    BrowserHalt, DOM_SCRIPT, HOMES, _navigate_observe, _search_query_values, failure_proof,
    navigation_gate, parse_native_count, review_search_gate, search_url,
    snapshot_arguments, xhs_search_visible_ui,
)


QUERY = "半导体ETF"
SEARCH = search_url("xiaohongshu", QUERY)
HOME = "https://www.xiaohongshu.com/explore"
POST = "https://www.xiaohongshu.com/explore/6ac2d946000000001802d7fa"
AI_SEARCH = "https://www.xiaohongshu.com/search_result_ai?keyword=" + quote(quote(QUERY, safe=""), safe="")


def packet(url=HOME, *, blocker=None, links=True, actual_url=None):
    row = {"source_url": url, "blockers": [], "dom_text": "离线可见工程样例",
           "links": [{"href": POST + "?xsec_token=PRIVATE_ACCESS_MARKER", "text": "原文标题"}] if links else []}
    if blocker:
        row["blockers"].append({"visible": True, "kind": blocker, "display_raw": "正常页面提示"})
    if actual_url is not None:
        row["_actual_url"] = actual_url
    return row


class FakeControl:
    def __init__(self, page):
        self.page = page

    def count(self):
        if self.page.input_nodes is not None:
            return sum(node["visible"] for node in self.page.input_nodes
                       if node["id"] in {"search-input", "search-input-in-feeds"})
        return self.page.input_count

    def is_visible(self):
        if self.page.input_nodes is not None:
            return self.count() == 1
        return self.page.input_visible

    def fill(self, value, **options):
        self.page.actions.append(("fill", value, options))

    def press(self, key, **options):
        self.page.actions.append(("press", key, options))
        self.page.submitted = True
        if self.page.submit_http is not None:
            self.page.emit(self.page.submit_http)


class FakePage:
    def __init__(self, initial=HOME, *, initial_snapshot=None, polls=None, submit_http=None):
        self.url = initial
        self.initial_snapshot = initial_snapshot or packet(initial)
        self.polls = list(polls or [packet(SEARCH)])
        self.last_poll = None
        self.submit_http = submit_http
        self.input_count, self.input_visible = 1, True
        self.input_nodes = None
        self.main_frame = object()
        self.callbacks, self.actions, self.gotos, self.waits = [], [], [], []
        self.submitted, self.read_count = False, 0

    def on(self, event, callback):
        self.callbacks.append((event, callback))

    def remove_listener(self, event, callback):
        self.callbacks.remove((event, callback))

    def emit(self, status, frame=None):
        response = SimpleNamespace(status=status, frame=self.main_frame if frame is None else frame,
                                   request=SimpleNamespace(is_navigation_request=lambda: True))
        for event, callback in list(self.callbacks):
            if event == "response":
                callback(response)
        return response

    def goto(self, url, **options):
        self.gotos.append((url, options))
        self.url = HOME
        self.initial_snapshot = packet(HOME)
        return self.emit(200)

    def locator(self, selector):
        if selector != "#search-input:visible, #search-input-in-feeds:visible":
            raise AssertionError("Only the two actually observed search controls are allowed")
        return FakeControl(self)

    def evaluate(self, script, arguments):
        self.read_count += 1
        if self.submitted:
            if self.polls:
                self.last_poll = self.polls.pop(0)
            value = deepcopy(self.last_poll)
        else:
            value = deepcopy(self.initial_snapshot)
        self.url = value.pop("_actual_url", value["source_url"])
        return value

    def wait_for_timeout(self, milliseconds):
        self.waits.append(milliseconds)


class XhsVisibleUiTests(unittest.TestCase):
    def assert_single_submit(self, page):
        self.assertEqual([(row[0], row[1]) for row in page.actions], [("fill", QUERY), ("press", "Enter")])
        self.assertEqual(page.callbacks, [])

    def test_existing_home_searches_once_and_spa_http_stays_unknown(self):
        page = FakePage()
        value, receipt = xhs_search_visible_ui(page, QUERY)
        self.assertEqual(value["source_url"], SEARCH)
        self.assertEqual(page.gotos, [])
        self.assert_single_submit(page)
        self.assertEqual(receipt["ui_action_count"], 2)
        self.assertEqual(receipt["fill_count"], 1)
        self.assertEqual(receipt["submit_count"], 1)
        self.assertEqual(receipt["navigation_count"], 0)
        self.assertEqual(receipt["dom_read_count"], 2)
        self.assertEqual(receipt["verified_post_links"], 1)
        self.assertFalse(receipt["response_seen"])
        self.assertIsNone(receipt["http_status"])
        self.assertFalse(receipt["cookies_read"])
        for key in ("started_at", "finished_at", "poll_started_at"):
            self.assertEqual(datetime.fromisoformat(receipt[key]).utcoffset(), timezone.utc.utcoffset(None))
        self.assertNotIn("PRIVATE_ACCESS_MARKER", json.dumps(receipt))

    def test_same_query_search_page_is_not_reloaded(self):
        page = FakePage(initial=SEARCH)
        _, receipt = xhs_search_visible_ui(page, QUERY)
        self.assertEqual(page.gotos, [])
        self.assert_single_submit(page)
        self.assertEqual(receipt["status"], "visible_ui_search_ready")

    def test_blank_different_query_and_detail_get_one_home_only(self):
        for initial in ("about:blank", search_url("xiaohongshu", "另一个词"), POST):
            with self.subTest(initial=initial):
                page = FakePage(initial=initial)
                _, receipt = xhs_search_visible_ui(page, QUERY)
                self.assertEqual([row[0] for row in page.gotos], [HOMES["xiaohongshu"]])
                self.assert_single_submit(page)
                self.assertEqual(receipt["navigation_count"], 1)
                self.assertEqual(receipt["http_status"], 200)
                self.assertTrue(receipt["response_seen"])

    def test_existing_non_search_login_and_challenge_stop_before_actions(self):
        for status in ("needs_login", "human_verification_required", "rate_limited", "access_denied"):
            with self.subTest(status=status):
                page = FakePage(initial_snapshot=packet(HOME, blocker=status))
                with self.assertRaises(BrowserHalt) as caught:
                    xhs_search_visible_ui(page, QUERY)
                self.assertEqual(caught.exception.status, status)
                self.assertEqual(page.gotos, [])
                self.assertEqual(page.actions, [])
                self.assertEqual(page.callbacks, [])

    def test_login_modal_on_home_after_enter_takes_priority_over_wrong_route(self):
        page = FakePage(polls=[packet(HOME, blocker="needs_login")])
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(BrowserHalt) as caught:
                xhs_search_visible_ui(page, QUERY, proof_directory=temp)
            self.assertEqual(caught.exception.status, "needs_login")
            receipt = caught.exception.navigation
            self.assertEqual(receipt["current"]["final_path"], "/explore")
            proof = json.loads((Path(temp) / receipt["failure_proof"]["capture_file"]).read_text(encoding="utf8"))
            self.assertEqual(proof["blockers"][0]["kind"], "needs_login")
            self.assertNotIn("PRIVATE_ACCESS_MARKER", json.dumps(proof))
            self.assert_single_submit(page)

    def test_main_navigation_http_refusal_stops_before_poll_dom(self):
        for code, status in ((401, "needs_login"), (403, "access_denied"), (429, "rate_limited")):
            with self.subTest(code=code):
                page = FakePage(submit_http=code)
                with self.assertRaises(BrowserHalt) as caught:
                    xhs_search_visible_ui(page, QUERY)
                self.assertEqual(caught.exception.status, status)
                self.assertEqual(caught.exception.http_status, code)
                self.assertEqual(caught.exception.navigation["http_status"], code)
                self.assertEqual(page.read_count, 1)
                self.assert_single_submit(page)

    def test_non_main_frame_response_does_not_fabricate_navigation_refusal(self):
        page = FakePage()
        original = page.evaluate
        def read(script, arguments):
            page.emit(403, frame=object())
            return original(script, arguments)
        page.evaluate = read
        _, receipt = xhs_search_visible_ui(page, QUERY)
        self.assertEqual(receipt["status"], "visible_ui_search_ready")
        self.assertIsNone(receipt["http_status"])

    def test_home_background_links_never_count_as_results_and_reads_stay_bounded(self):
        page = FakePage(polls=[packet(HOME)])
        with self.assertRaises(BrowserHalt) as caught:
            xhs_search_visible_ui(page, QUERY)
        self.assertEqual(caught.exception.status, "visible_search_results_not_ready")
        self.assertEqual(page.read_count, 6)
        self.assertEqual(sum(page.waits), 8000)
        self.assertIsNone(caught.exception.navigation["verified_post_links"])
        self.assertEqual(page.gotos, [])
        self.assert_single_submit(page)

    def test_empty_results_or_wrong_query_cannot_pass(self):
        for value in (packet(SEARCH, links=False), packet(search_url("xiaohongshu", "另一个词"))):
            with self.subTest(value=value):
                page = FakePage(polls=[value])
                with self.assertRaises(BrowserHalt) as caught:
                    xhs_search_visible_ui(page, QUERY)
                self.assertEqual(caught.exception.status, "visible_search_results_not_ready")
                self.assertEqual(page.read_count, 6)
                self.assert_single_submit(page)

    def test_both_snapshot_and_current_url_must_match_query(self):
        wrong = search_url("xiaohongshu", "另一个词")
        for source, current in ((SEARCH, wrong), (wrong, SEARCH)):
            with self.subTest(source=source, current=current):
                page = FakePage(polls=[packet(source, actual_url=current)])
                with self.assertRaises(BrowserHalt) as caught:
                    xhs_search_visible_ui(page, QUERY)
                self.assertEqual(caught.exception.status, "visible_search_results_not_ready")
                self.assertIsNone(caught.exception.navigation["verified_post_links"])

    def test_observed_ai_route_with_double_encoded_keyword_is_ready(self):
        url = AI_SEARCH + "&xsec_token=PRIVATE_ACCESS_MARKER"
        page = FakePage(polls=[packet(url)])
        _, receipt = xhs_search_visible_ui(page, QUERY)
        self.assertEqual(receipt["status"], "visible_ui_search_ready")
        self.assertEqual(receipt["current"]["final_path"], "/search_result_ai")
        self.assertEqual(receipt["observed"]["observed_search_query"], QUERY)
        self.assertNotIn("PRIVATE_ACCESS_MARKER", json.dumps(receipt))
        self.assert_single_submit(page)

    def test_missing_ambiguous_or_hidden_input_never_submits(self):
        for count, visible in ((0, True), (2, True), (1, False)):
            with self.subTest(count=count, visible=visible):
                page = FakePage()
                page.input_count, page.input_visible = count, visible
                with self.assertRaises(BrowserHalt) as caught:
                    xhs_search_visible_ui(page, QUERY)
                self.assertEqual(caught.exception.status, "visible_search_input_missing_or_ambiguous")
                self.assertEqual(page.actions, [])
                self.assertEqual(page.callbacks, [])

    def test_new_textarea_is_used_when_old_input_is_hidden(self):
        page = FakePage()
        page.input_nodes = [{"id": "search-input", "visible": False, "tag": "INPUT"},
                            {"id": "search-input-in-feeds", "visible": True, "tag": "TEXTAREA"}]
        _, receipt = xhs_search_visible_ui(page, QUERY)
        self.assertEqual(receipt["status"], "visible_ui_search_ready")
        self.assert_single_submit(page)

    def test_new_textarea_can_be_the_only_search_control(self):
        page = FakePage()
        page.input_nodes = [{"id": "search-input-in-feeds", "visible": True, "tag": "TEXTAREA"}]
        _, receipt = xhs_search_visible_ui(page, QUERY)
        self.assertEqual(receipt["status"], "visible_ui_search_ready")
        self.assert_single_submit(page)

    def test_two_visible_search_versions_are_ambiguous_and_never_filled(self):
        page = FakePage()
        page.input_nodes = [{"id": "search-input", "visible": True, "tag": "INPUT"},
                            {"id": "search-input-in-feeds", "visible": True, "tag": "TEXTAREA"}]
        with self.assertRaises(BrowserHalt) as caught:
            xhs_search_visible_ui(page, QUERY)
        self.assertEqual(caught.exception.status, "visible_search_input_missing_or_ambiguous")
        self.assertEqual(page.actions, [])
        self.assertEqual(page.callbacks, [])

    def test_monotonic_budget_can_stop_before_six_reads_without_retry(self):
        page = FakePage(polls=[packet(HOME)])
        with patch("time.monotonic", side_effect=[0, 0, 13, 14]):
            with self.assertRaises(BrowserHalt) as caught:
                xhs_search_visible_ui(page, QUERY)
        self.assertEqual(caught.exception.status, "visible_search_results_not_ready")
        self.assertEqual(page.read_count, 2)
        self.assertEqual(page.waits, [])
        self.assert_single_submit(page)

    def test_dom_error_is_preserved_as_failure_with_unknown_http(self):
        page = FakePage()
        def broken(*args):
            raise RuntimeError("Synthetic offline failure; no real browser")
        page.evaluate = broken
        with self.assertRaises(BrowserHalt) as caught:
            xhs_search_visible_ui(page, QUERY)
        receipt = caught.exception.navigation
        self.assertEqual(caught.exception.status, "visible_search_dom_observation_failed")
        self.assertIsNone(receipt["http_status"])
        self.assertEqual(receipt["steps"][0]["error_type"], "RuntimeError")
        self.assertIsNotNone(receipt["finished_at"])
        self.assertEqual(page.actions, [])
        self.assertEqual(page.callbacks, [])

    def test_locator_runtime_error_has_receipt_without_error_message_or_retry(self):
        page = FakePage()
        def broken(*args):
            raise RuntimeError("PRIVATE_ERROR_CONTENT")
        page.locator = broken
        with self.assertRaises(BrowserHalt) as caught:
            xhs_search_visible_ui(page, QUERY)
        receipt = caught.exception.navigation
        self.assertEqual(caught.exception.status, "visible_search_runtime_error")
        self.assertEqual(receipt["error_type"], "RuntimeError")
        self.assertNotIn("PRIVATE_ERROR_CONTENT", json.dumps(receipt))
        self.assertEqual(page.actions, [])
        self.assertEqual(page.callbacks, [])


class XhsAiQueryTests(unittest.TestCase):
    def test_actual_ai_ui_keyword_gets_exactly_one_additional_decode(self):
        self.assertEqual(parse_qs(urlsplit(AI_SEARCH).query)["keyword"], [quote(QUERY, safe="")])
        self.assertEqual(_search_query_values("xiaohongshu", AI_SEARCH), [QUERY])
        self.assertEqual(review_search_gate("xiaohongshu", QUERY, AI_SEARCH, packet(AI_SEARCH)), 1)

    def test_legacy_double_encoding_is_never_reinterpreted(self):
        legacy_double = AI_SEARCH.replace("/search_result_ai", "/search_result")
        self.assertEqual(_search_query_values("xiaohongshu", legacy_double), [quote(QUERY, safe="")])
        with self.assertRaises(BrowserHalt) as caught:
            review_search_gate("xiaohongshu", QUERY, legacy_double, packet(legacy_double))
        self.assertEqual(caught.exception.status, "review_search_query_mismatch")
        self.assertEqual(_search_query_values("xiaohongshu", SEARCH), [QUERY])

    def test_ai_plain_query_and_encoded_literal_percent_are_distinct_and_valid(self):
        plain = "https://www.xiaohongshu.com/search_result_ai?keyword=" + quote(QUERY, safe="")
        self.assertEqual(_search_query_values("xiaohongshu", plain), [QUERY])
        value = "AI 100%"
        encoded = "https://www.xiaohongshu.com/search_result_ai?keyword=" + quote(quote(value, safe=""), safe="")
        self.assertEqual(_search_query_values("xiaohongshu", encoded), [value])

    def test_duplicate_missing_wrong_and_triple_encoded_keywords_never_pass(self):
        urls = [AI_SEARCH + "&keyword=" + quote(QUERY, safe=""),
                AI_SEARCH + "&keyw%6Frd=" + quote(QUERY, safe=""),
                "https://www.xiaohongshu.com/search_result_ai?other=" + quote(QUERY, safe=""),
                "https://www.xiaohongshu.com/search_result_ai?keyword=",
                "https://www.xiaohongshu.com/search_result_ai?keyword=" + quote(quote("另一个词", safe=""), safe=""),
                "https://www.xiaohongshu.com/search_result_ai?keyword=" + quote(quote(quote(QUERY, safe=""), safe=""), safe="")]
        for url in urls:
            with self.subTest(url=url), self.assertRaises(BrowserHalt) as caught:
                review_search_gate("xiaohongshu", QUERY, url, packet(url))
            self.assertEqual(caught.exception.status, "review_search_query_mismatch")

    def test_malformed_utf8_percent_and_noncanonical_escapes_never_pass(self):
        raw_values = ["%FF", "%25FF", "%25E5%258D", "%25GG", "%25", "%2541", "%25e5%258d%258a"]
        for raw in raw_values:
            url = "https://www.xiaohongshu.com/search_result_ai?keyword=" + raw
            with self.subTest(raw=raw), self.assertRaises(BrowserHalt) as caught:
                review_search_gate("xiaohongshu", QUERY, url, packet(url))
            self.assertEqual(caught.exception.status, "review_search_query_mismatch")

    def test_both_urls_are_still_bound_to_effective_query_on_ai_route(self):
        wrong = "https://www.xiaohongshu.com/search_result_ai?keyword=" + quote(quote("另一个词", safe=""), safe="")
        for source, current in ((AI_SEARCH, wrong), (wrong, AI_SEARCH)):
            with self.subTest(source=source, current=current), self.assertRaises(BrowserHalt):
                review_search_gate("xiaohongshu", QUERY, current, packet(source))

    def test_verified_post_links_remain_required_even_when_ai_summary_is_visible(self):
        value = packet(AI_SEARCH, links=False)
        value["dom_text"] = "离线AI搜索摘要，不是帖子正文"
        with self.assertRaises(BrowserHalt) as caught:
            review_search_gate("xiaohongshu", QUERY, AI_SEARCH, value)
        self.assertEqual(caught.exception.status, "review_has_no_verified_post_links")

    def test_http_refusal_wins_over_even_valid_ai_search_and_malformed_query(self):
        for code, status in ((401, "needs_login"), (403, "access_denied"), (429, "rate_limited")):
            for url in (AI_SEARCH, "https://www.xiaohongshu.com/search_result_ai?keyword=%FF"):
                with self.subTest(code=code, url=url), self.assertRaises(BrowserHalt) as caught:
                    navigation_gate("xiaohongshu", url, "search", SimpleNamespace(status=code))
                self.assertEqual(caught.exception.status, status)
                self.assertEqual(caught.exception.http_status, code)

    def test_failure_proof_uses_effective_keyword_without_other_query_values(self):
        url = AI_SEARCH + "&private_parameter=PRIVATE_ACCESS_MARKER"
        with tempfile.TemporaryDirectory() as temp:
            result = failure_proof(temp, "xiaohongshu", QUERY, "offline_ai_fixture", "normal", packet(url))
            value = json.loads((Path(temp) / result["capture_file"]).read_text(encoding="utf8"))
        self.assertEqual(value["observed_search_query"], QUERY)
        self.assertEqual(value["final_path"], "/search_result_ai")
        self.assertNotIn("PRIVATE_ACCESS_MARKER", json.dumps(value))

    def test_navigation_observation_receipt_uses_same_query_decoder(self):
        page = FakePage(initial="about:blank")
        def goto(url, **options):
            page.gotos.append((url, options))
            page.url = AI_SEARCH
            page.initial_snapshot = packet(AI_SEARCH)
            return page.emit(200)
        page.goto = goto
        _, receipt = _navigate_observe(page, "xiaohongshu", AI_SEARCH, mode="search", query=QUERY)
        self.assertEqual(receipt["observed_search_query"], QUERY)
        self.assertEqual(receipt["http_status"], 200)
        self.assertEqual(len(page.gotos), 1)


class XhsOwnToolbarLocalDomTests(unittest.TestCase):
    """Real local Edge DOM fixtures; no platform URL, account or network required."""
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise unittest.SkipTest("Local Playwright runtime is unavailable")
        cls.runtime = sync_playwright().start()
        try:
            cls.browser = cls.runtime.chromium.launch(channel="msedge", headless=True)
        except Exception:
            cls.runtime.stop()
            raise
        cls.context = cls.browser.new_context()
        cls.page = cls.context.new_page()
        cls.attempted_requests = []
        def prevent_network(route):
            cls.attempted_requests.append(route.request.url)
            route.abort()
        cls.context.route("**/*", prevent_network)

    @classmethod
    def tearDownClass(cls):
        cls.context.close()
        cls.browser.close()
        cls.runtime.stop()

    def capture(self, *, comment_count=8, main_count=1, main_class="interactions engage-bar", hidden_main=False):
        comments = "".join('<div class="right"><div class="info"><div class="interactions">'
            '<span class="like-wrapper"><span class="count">5</span></span>'
            '<span class="chat-wrapper"><span class="count">99</span></span>'
            '</div></div></div>' for _ in range(comment_count))
        main = ('<div class="interaction-container"' + (' style="display:none"' if hidden_main else '') + '>'
            '<div class="' + main_class + '"><div class="engage-bar-container">'
            '<span>说点什么...</span><span class="like-wrapper"><span class="count">7</span></span>'
            '<span class="collect-wrapper"><span class="count">2</span></span>'
            '<span class="chat-wrapper"><span class="count">9</span></span>'
            '<span class="share-wrapper">分享</span><button>发送</button><button>取消</button>'
            '</div></div></div>') * main_count
        html = ('<!doctype html><meta charset="utf-8"><div id="noteContainer" class="note-container">'
            '<div class="note-content"><h1 id="detail-title">离线DOM工程案例</h1>'
            '<div id="detail-desc">这只是本地合成的正文，不是真实帖子。</div>'
            '<span class="date">8小时前 浙江</span></div>' + comments + main + '</div>')
        self.page.set_content(html, wait_until="domcontentloaded")
        value = self.page.evaluate(DOM_SCRIPT, snapshot_arguments("xiaohongshu", "detail"))
        self.assertEqual(self.attempted_requests, [])
        return value

    def test_eight_comment_interactions_do_not_obscure_unique_own_toolbar(self):
        value = self.capture()
        self.assertEqual(value["engagement_root_selector"], ".interaction-container > .interactions.engage-bar")
        self.assertEqual(value["engagement_root_count"], 1)
        self.assertEqual(value["engagement_raw"], {"likes": "7", "bookmarks": "2", "comments": "9", "reposts": None})
        self.assertEqual({key: parse_native_count(raw) for key, raw in value["engagement_raw"].items()},
                         {"likes": 7, "bookmarks": 2, "comments": 9, "reposts": None})

    def test_even_one_comment_without_main_toolbar_keeps_all_counts_unknown(self):
        for comment_count in (1, 8):
            with self.subTest(comment_count=comment_count):
                value = self.capture(comment_count=comment_count, main_count=0)
                self.assertEqual(value["engagement_root_count"], 0)
                self.assertTrue(all(count is None for count in value["engagement_raw"].values()))

    def test_parent_scoped_fallback_excludes_comments_without_engage_class(self):
        value = self.capture(main_class="interactions")
        self.assertEqual(value["engagement_root_selector"], ".interaction-container > .interactions")
        self.assertEqual(value["engagement_raw"]["likes"], "7")
        self.assertEqual(value["engagement_raw"]["bookmarks"], "2")
        self.assertEqual(value["engagement_raw"]["comments"], "9")

    def test_hidden_or_duplicate_own_bars_cannot_supply_counts(self):
        for options in ({"hidden_main": True}, {"main_count": 2}):
            with self.subTest(options=options):
                value = self.capture(**options)
                self.assertNotEqual(value["engagement_root_count"], 1)
                self.assertTrue(all(count is None for count in value["engagement_raw"].values()))


if __name__ == "__main__":
    unittest.main()
