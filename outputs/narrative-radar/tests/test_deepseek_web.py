"""Official web adapter contracts; all API responses are local fixtures."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from backend.adapters.deepseek_web import (BASE_URL, ENDPOINTS, DeepSeekWebClient,
    configuration_status, load_config, pack, safe_public_url, MAX_RESPONSE_BYTES, MAX_CONTENT_CHARS)

SECRET = "sk-unit-test-secret-never-send"
CONFIG = {"DEEPSEEK_API_KEY": SECRET, "DEEPSEEK_BASE_URL": BASE_URL}


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode("utf8")


def row(url="https://news.example.org/article-1"):
    return {"title": "半导体政策观察", "url": url, "snippet": "搜索摘要，尚未核对原文。",
        "summary": "搜索接口给出的长摘要，不是已经获取的完整正文。", "content": "",
        "date": "2026-10-18T23:20:00Z", "site_name": "来源媒体", "authority": 3}


class DeepSeekWebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.calls = []
        self.search_response = encoded({"results": [row()]})
        self.fetch_response = encoded({"title": "来源原题", "content": "# 来源原题\n\n2026年10月19日 09:30\n\n保存的原文𠮷。"})

        def transport(endpoint, payload, headers):
            self.calls.append((endpoint, deepcopy(payload), deepcopy(headers)))
            return self.search_response if endpoint == ENDPOINTS["search"] else self.fetch_response
        self.transport = transport
        self.client = self.new_client()

    def new_client(self, **kwargs):
        return DeepSeekWebClient(CONFIG, self.root, transport=self.transport,
            clock=lambda: "2026-10-19T16:00:00+08:00", **kwargs)

    def test_construction_and_safe_configuration_status_never_request_or_expose_credentials(self):
        self.assertEqual(self.calls, [])
        public = self.client.status()
        self.assertTrue(public["configuration"]["configured"])
        self.assertEqual(public["limits"], {"search": 12, "fetch": 18})
        self.assertNotIn(SECRET, pack(public))
        self.assertNotIn("api_key", pack(public).replace("api_key_configured", ""))
        self.assertEqual(configuration_status({})["missing_keys"], ["DEEPSEEK_API_KEY"])
        self.assertFalse(configuration_status({**CONFIG, "DEEPSEEK_BASE_URL": "https://untrusted.example"})["configured"])

    def test_existing_env_reader_is_readonly_and_selects_only_official_configuration_fields(self):
        path = self.root / "env.fixture"
        raw = '# local fixture\nDEEPSEEK_API_KEY="' + SECRET + '"\nDEEPSEEK_BASE_URL=https://api.deepseek.com\nOTHER_SECRET=must-not-load\n'
        path.write_text(raw, "utf8")
        self.assertEqual(load_config(path), CONFIG)
        self.assertEqual(path.read_text("utf8"), raw)
        self.assertEqual(load_config(self.root / "absent"), {})

    def test_official_search_schema_fixed_endpoint_need_content_false_and_provider_date_unverified(self):
        result = self.client.search("半导体 政策", count=5)
        self.assertEqual(result["status"], "ok")
        endpoint, payload, headers = self.calls[0]
        self.assertEqual(endpoint, "https://api.deepseek.com/v1/tools/search")
        self.assertEqual(payload, {"query": "半导体 政策", "count": 5, "need_content": False})
        self.assertEqual(headers["Authorization"], "Bearer " + SECRET)
        item = result["results"][0]
        self.assertEqual(item["provider_date"], "2026-10-18T23:20:00Z")
        self.assertFalse(item["provider_date_verified"])
        self.assertEqual(item["source_kind"], "search_candidate_not_original_text")
        self.assertNotIn("body", item)
        self.assertEqual(result["raw_response_text"].encode(), self.search_response)
        self.assertEqual(result["raw_response_sha256"], sha256(self.search_response).hexdigest())
        self.assertNotIn(SECRET, pack(result))
        self.assertEqual(self.client.status()["used"], {"search": 1, "fetch": 0})

    def test_fetch_only_discovered_result_and_preserves_exact_markdown_json_hashes_and_capture_clock(self):
        found = self.client.search("半导体")["results"][0]
        response = self.client.fetch(found["id"])
        result = response["result"]
        self.assertEqual(self.calls[-1][0], "https://api.deepseek.com/v1/tools/fetch")
        self.assertEqual(self.calls[-1][1], {"url": found["url"]})
        self.assertEqual(result["title"], "来源原题")
        expected = json.loads(self.fetch_response)["content"]
        self.assertEqual(result["content"], expected)
        self.assertEqual(result["content_sha256"], sha256(expected.encode()).hexdigest())
        self.assertEqual(result["captured_at"], "2026-10-19T16:00:00+08:00")
        self.assertFalse(result["publication_date_verified"])
        self.assertFalse(result["body_complete"])
        self.assertEqual((self.root / result["private_content_file"]).read_text("utf8"), expected)
        self.assertEqual((self.root / response["receipt"]["private_response_file"]).read_bytes(), self.fetch_response)
        self.assertEqual(result["raw_response_text"].encode(), self.fetch_response)
        self.assertEqual(self.client.status()["used"], {"search": 1, "fetch": 1})

    def test_unseen_private_credentialed_and_token_urls_never_reach_provider(self):
        for value in ("https://news.example.org/not-discovered", "deepseek-result-" + "a" * 32,
                "http://127.0.0.1/", "http://localhost/", "http://169.254.169.254/", "http://10.0.0.1/",
                "http://2130706433/", "http://127.1/", "http://[::1]/", "https://user:pw@news.example.org/",
                "https://news.example.org/a?auth_token=x", "https://news.example.org/a?%74oken=x"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.client.fetch(value)
        self.assertEqual(self.calls, [])

    def test_safe_url_strictness_preserves_observed_http_without_guessing_https(self):
        self.assertEqual(safe_public_url("http://news.example.org/article?id=123"), "http://news.example.org/article?id=123")
        for value in ("https://www.example.org:444/a", "https://www.example.org/a#part", "file:///x",
                "https://news.local/x", "https://news.example.org./a", "https://news.example.org\\@127.0.0.1/a",
                "https://news.example.org/a?api_key=x", "https://news.example.org/a?session_id=x",
                "https://news.example.org/a?authToken=x", "https://news.example.org/a?accessToken=x",
                "https://news.example.org/a?sessionId=x", "https://news.example.org/a?apiKey=x"):
            with self.subTest(value=value):
                self.assertIsNone(safe_public_url(value))

    def test_unsafe_provider_results_remain_in_raw_receipt_but_never_become_fetchable(self):
        self.search_response = encoded({"results": [row("http://127.0.0.1/"), row("https://news.example.org/a?token=x"), row()]})
        found = self.client.search("半导体")
        self.assertEqual(len(found["results"]), 1)
        self.assertEqual(found["receipt"]["rejected_result_count"], 2)
        self.assertIn("127.0.0.1", found["raw_response_text"])
        self.assertEqual(self.client.status()["discovered_url_count"], 1)

    def test_same_search_fetch_and_reconstructed_task_replay_without_another_api_call(self):
        first = self.client.search("半导体")
        url = first["results"][0]["url"]
        fetched = self.client.fetch(url)
        self.assertTrue(self.client.search("半导体")["cache_reused"])
        self.assertTrue(self.client.fetch(first["results"][0]["id"])["cache_reused"])
        rebuilt = self.new_client()
        self.assertEqual(rebuilt.fetch(url)["result"], fetched["result"])
        self.assertEqual(rebuilt.status()["used"], {"search": 1, "fetch": 1})
        self.assertEqual(len(self.calls), 2)

    def test_returned_objects_cannot_mutate_discovered_url_allowlist_or_saved_receipts(self):
        found = self.client.search("半导体")
        found["results"][0]["url"] = "https://unseen.example.org/x"
        found["receipt"]["status"] = "forged"
        with self.assertRaises(ValueError):
            self.client.fetch("https://unseen.example.org/x")
        self.assertEqual(self.client.search("半导体")["receipt"]["status"], "ok")

    def test_independent_search_fetch_budgets_persist_and_local_refusals_are_not_http_failures(self):
        root = self.root / "small"
        client = DeepSeekWebClient(CONFIG, root, self.transport, max_searches=1, max_fetches=1)
        found = client.search("a")["results"][0]
        denied = client.search("b")
        self.assertEqual(denied["status"], "search_budget_exhausted")
        self.assertFalse(denied["receipt"]["network_requested"])
        self.assertEqual(client.fetch(found["id"])["status"], "ok")
        rebuilt = DeepSeekWebClient(CONFIG, root, self.transport, max_searches=1, max_fetches=1)
        self.assertTrue(rebuilt.search("b")["cache_reused"])
        self.assertEqual(len(self.calls), 2)
        with self.assertRaises(ValueError):
            DeepSeekWebClient(CONFIG, root, self.transport, max_searches=2, max_fetches=1)

    def test_401_402_429_stop_later_queries_and_replay_refusal_without_retry_or_exception_leak(self):
        for code, expected in ((401, "auth_required"), (402, "insufficient_balance"), (429, "rate_limited")):
            with self.subTest(code=code):
                calls = []
                def fail(endpoint, payload, headers):
                    calls.append(endpoint)
                    return code, encoded({"error": {"message": "provider refused"}})
                client = DeepSeekWebClient(CONFIG, self.root / str(code), fail)
                first = client.search("a")
                self.assertEqual(first["status"], expected)
                self.assertEqual(client.search("b")["status"], "skipped_after_provider_failure")
                self.assertTrue(client.search("a")["cache_reused"])
                self.assertEqual(len(calls), 1)

    def test_fetch_redirect_access_denial_timeout_and_invalid_content_never_trigger_retry(self):
        for response, expected in (((302, b"move"), "redirect_not_followed"),
                ((403, b"refused"), "access_denied"), ((404, b"unavailable"), "page_unavailable"),
                ((504, b"timeout"), "http_error_no_retry"),
                (encoded({"title": "page", "content": ""}), "empty_page_content"),
                (encoded({"title": "page", "content": "x" * (MAX_CONTENT_CHARS + 1)}), "invalid_fetch_schema")):
            with self.subTest(expected=expected):
                folder = self.root / str(len(list(self.root.iterdir())))
                calls = []
                def transport(endpoint, payload, headers):
                    calls.append(endpoint)
                    return self.search_response if endpoint == ENDPOINTS["search"] else response
                client = DeepSeekWebClient(CONFIG, folder, transport)
                found = client.search("a")["results"][0]
                value = client.fetch(found["id"])
                self.assertEqual(value["status"], expected)
                self.assertTrue(client.fetch(found["id"])["cache_reused"])
                self.assertEqual(len(calls), 2)

    def test_provider_exception_message_and_sensitive_echo_are_never_saved_or_returned(self):
        def error(endpoint, payload, headers):
            raise RuntimeError("Authorization: Bearer " + SECRET)
        client = DeepSeekWebClient(CONFIG, self.root / "exception", error)
        self.assertEqual(client.search("a")["status"], "transport_error_no_retry")
        self.assertNotIn(SECRET, pack(client.search("a")))
        for path in (self.root / "exception").rglob("*"):
            if path.is_file():
                self.assertNotIn(SECRET.encode(), path.read_bytes())
        client = DeepSeekWebClient(CONFIG, self.root / "echo", lambda *args: encoded({"secret": SECRET}))
        self.assertEqual(client.search("a")["status"], "response_discarded_sensitive_value")
        for path in (self.root / "echo").rglob("*"):
            if path.is_file():
                self.assertNotIn(SECRET.encode(), path.read_bytes())

    def test_corrupt_raw_json_markdown_or_state_refuses_without_automatic_paid_recollection(self):
        found = self.client.search("a")
        fetched = self.client.fetch(found["results"][0]["id"])
        target = self.root / fetched["result"]["private_content_file"]
        target.write_text("changed", "utf8")
        with self.assertRaisesRegex(ValueError, "未自动"):
            self.client.fetch(found["results"][0]["id"])
        self.assertEqual(len(self.calls), 2)
        target = self.root / found["receipt"]["private_response_file"]
        target.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "未自动"):
            self.client.search("a")
        self.assertEqual(len(self.calls), 2)
        state = json.loads(self.client.path.read_text("utf8"))
        state["state"]["used"]["search"] = 0
        self.client.path.write_text(json.dumps(state), "utf8")
        with self.assertRaises(ValueError):
            self.new_client()

    def test_durable_reservation_recovers_interrupted_request_without_duplicate_network_submission(self):
        def interrupt(*args):
            raise KeyboardInterrupt()
        client = DeepSeekWebClient(CONFIG, self.root / "interrupted", interrupt)
        with self.assertRaises(KeyboardInterrupt):
            client.search("a")
        rebuilt = DeepSeekWebClient(CONFIG, self.root / "interrupted", self.transport)
        result = rebuilt.search("a")
        self.assertEqual(result["status"], "interrupted_no_automatic_retry")
        self.assertTrue(result["cache_reused"])
        self.assertEqual(rebuilt.status()["used"]["search"], 1)
        self.assertEqual(self.calls, [])

    def test_missing_or_foreign_configuration_never_transmits_key(self):
        for i, config in enumerate(({}, {**CONFIG, "DEEPSEEK_BASE_URL": "https://untrusted.example"}, {**CONFIG, "DEEPSEEK_API_KEY": "bad\nvalue"})):
            client = DeepSeekWebClient(config, self.root / ("config" + str(i)), self.transport)
            self.assertEqual(client.search("a")["status"], "configuration_missing")
        self.assertEqual(self.calls, [])

    def test_invalid_query_counts_and_secret_in_query_are_rejected_before_any_network(self):
        for query, count in (("", 5), (" " * 5, 5), ("x" * 129, 5), ("a\nb", 5), ("a", True), ("a", 0), ("a", 51), (SECRET, 5)):
            with self.subTest(query=query[:5], count=count), self.assertRaises(ValueError):
                self.client.search(query, count)
        self.assertEqual(self.calls, [])
        for kwargs in ({"max_searches": 13}, {"max_fetches": 19}, {"max_searches": True}):
            with self.assertRaises(ValueError):
                self.new_client(**kwargs)

    def test_invalid_oversized_search_schema_and_response_are_retained_as_failures_not_empty_success(self):
        for index, (response, expected) in enumerate(((b"not JSON", "invalid_search_schema"),
                (encoded({"results": [row()] * 6}), "invalid_search_schema"),
                (b"x" * (MAX_RESPONSE_BYTES + 1), "response_size_exceeded"))):
            with self.subTest(expected=expected):
                client = DeepSeekWebClient(CONFIG, self.root / (str(index) + expected), lambda *args: response)
                result = client.search("a")
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["results"], [])
                self.assertTrue(client.search("a")["cache_reused"])


if __name__ == "__main__":
    unittest.main()
