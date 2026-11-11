import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.adapters.etf_social_seed import collect_social, engagement, rank_within_sample, validate_spec, main
from backend.adapters.x_twscrape_runtime import Guard, GuardedClient

SPEC = {"symbol": "159995.SZ", "industry_keywords": ["半导体", "芯片"], "max_per_query": 10}
try:
    import httpx
except ImportError:
    httpx = None


class ContractTests(unittest.TestCase):
    def test_query_and_budget_contract_rejects_arbitrary_endpoints(self):
        for value in ({**SPEC, "industry_keywords": ["https://example.com"]},
                      {**SPEC, "industry_keywords": ["半导体", "芯片", "存储"]},
                      {**SPEC, "industry_keywords": ["半导体\n"]},
                      {**SPEC, "max_per_query": 11}, {**SPEC, "max_per_query": True},
                      {**SPEC, "lookback_days": 91}, {**SPEC, "url": "https://example.com"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_spec(value)

    def test_explicit_window_and_history_alias(self):
        r = validate_spec({**SPEC, "history_days": 30, "publication_window_start": "2025-10-01T00:00:00+08:00", "publication_window_end": "2025-10-31T00:00:00+08:00"})
        self.assertEqual(r["lookback_days"], 30)
        for extra in ({"publication_window_start": "2025-10-01T00:00:00+08:00"},
                      {"publication_window_start": "2025-10-01", "publication_window_end": "2025-10-31"},
                      {"publication_window_start": "2099-10-01T00:00:00+08:00", "publication_window_end": "2099-10-31T00:00:00+08:00"}):
            with self.assertRaises(ValueError):
                validate_spec({**SPEC, **extra})

    def test_topic_queries_do_not_add_ETF_query_or_imply_ETF_exposure(self):
        from backend.adapters.etf_social_seed import _queries, _decorate, _window
        spec = validate_spec({**SPEC, "collection_mode": "topic", "industry_keywords": ["AI 裁员", "AI replace jobs"], "query_languages": ["zh", "en"]})
        self.assertEqual(_queries(spec), [("AI 裁员", "topic"), ("AI replace jobs", "topic")])
        r = _decorate({"post_id": "123", "captured_at": "2026-10-14T19:00:00+08:00"}, "AI 裁员", 1, {}, _window(spec, "2026-10-14T19:00:00+08:00"))
        self.assertIsNone(r["etf_query_association"])
        self.assertFalse(r["ETF_exposure_verified"])
        for extra in ({"query_languages": ["en"]}, {"query_languages": ["en", "fr"]}, {"collection_mode": "arbitrary"}):
            with self.assertRaises(ValueError):validate_spec({**spec, **extra})

    def test_missing_count_not_zero_or_sdk_fill(self):
        e = engagement({"likes": 0, "replies": None, "reposts": False}, "123")
        self.assertEqual(e, {"likes": 0, "comments": None, "reposts": None, "views": 123})
        self.assertIsNone(engagement({}, "1.2万")["views"])

    def test_sample_order_preserves_unknowns_no_composite(self):
        rows = [{"id": "unknown", "engagement": engagement({})},
                {"id": "likes", "engagement": engagement({"likes": 100})},
                {"id": "discussion", "engagement": engagement({"replies": 1, "likes": 2})},
                {"id": "zero", "engagement": engagement({"replies": 0})}]
        result = rank_within_sample(rows)
        self.assertEqual([r["id"] for r in result], ["discussion", "zero", "likes", "unknown"])
        self.assertIsNone(result[-1]["sample_engagement_rank"])
        self.assertFalse(result[0]["selection_basis"]["cross_platform_comparable"])
        self.assertNotIn("heat_score", result[0])

    def test_browser_platforms_report_gaps_with_no_network(self):
        with tempfile.TemporaryDirectory() as d, patch("backend.adapters.etf_social_seed.XueqiuClient") as client:
            for platform in ("weibo", "xiaohongshu"):
                result = collect_social(d, platform, SPEC, Path(d) / ".private-social/probe" / platform)
                self.assertEqual(result["returned_text_observations"], 0)
                self.assertTrue(all(s["returned_records"] is None for s in result["sources"]))
                self.assertTrue(all(s["status"] == "needs_browser_or_date_verification" for s in result["sources"]))
            client.assert_not_called()

    def test_raw_snapshot_must_stay_private(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                collect_social(d, "xueqiu", SPEC, Path(d) / "public")

    def test_cli_reads_user_bom_spec_without_network(self):
        with tempfile.TemporaryDirectory() as d:
            spec = Path(d) / "spec.json"
            spec.write_text(json.dumps(SPEC), encoding="utf-8-sig")
            output = Path(d) / ".private-social/probe/result.json"
            fake_file = Path(d) / "backend/adapters/etf_social_seed.py"
            with patch("backend.adapters.etf_social_seed.__file__", str(fake_file)), patch("sys.argv", ["seed", "--platform", "weibo", "--spec", str(spec), "--output", str(output)]), patch("builtins.print"):
                main()
            result = json.loads(output.read_text(encoding="utf8"))
            self.assertEqual(result["model_calls"], 0)
            self.assertEqual(result["sources"][0]["status"], "needs_browser_or_date_verification")


def snow_post(pid, truncated=True):
    return {"id": pid, "user_id": 20, "text": "<p>半导体设备需求与ETF讨论 " + str(pid) + "</p>",
            "truncated": truncated, "created_at": 1759305600000,
            "target": "/20/" + str(pid), "reply_count": pid % 5, "like_count": 0}


class SnowClient:
    instances = []
    deny = False
    def __init__(self, cookie, private_dir, **kw):
        self.requests = []
        self.private = Path(private_dir)
        self.private.mkdir(parents=True)
        self.detail_count = 0
        self.__class__.instances.append(self)

    def _request(self, url, obj, status="ok"):
        blob = json.dumps(obj, ensure_ascii=False).encode()
        filename = str(len(self.requests) + 1) + ".raw"
        (self.private / filename).write_bytes(blob)
        record = {"request_id": "r" + str(len(self.requests) + 1), "url": url,
                  "status": status, "captured_at": datetime.now(timezone.utc).isoformat(),
                  "sha256": sha256(blob).hexdigest(), "private_snapshot": filename}
        self.requests.append(record)
        return (obj if status == "ok" else None), record

    def fetch(self, endpoint, params):
        if self.deny:
            return self._request(endpoint, {}, "access_denied")
        return self._request(endpoint, {"list": [snow_post(100 + i) for i in range(14)]})

    def detail(self, pid):
        self.detail_count += 1
        return self._request("https://api.xueqiu.com/statuses/show.json", snow_post(int(pid), False))


class SnowTests(unittest.TestCase):
    def setUp(self):
        SnowClient.instances = []
        SnowClient.deny = False

    def test_three_query_cap_and_eight_details_preserve_list_version(self):
        with tempfile.TemporaryDirectory() as d, patch("backend.adapters.etf_social_seed.load_settings", return_value=("synthetic", [])), patch("backend.adapters.etf_social_seed.XueqiuClient", SnowClient):
            result = collect_social(d, "xueqiu", SPEC, Path(d) / ".private-social/probe")
            client = SnowClient.instances[0]
            self.assertEqual(len(result["sources"]), 3)
            self.assertTrue(all(len(s["records"]) == 10 for s in result["sources"]))
            self.assertEqual(client.detail_count, 8)
            self.assertEqual(len(client.requests), 11)
            record = next(r for r in result["sources"][0]["records"] if "prior_list_observation" in r)
            self.assertTrue(record["body_complete"])
            self.assertEqual(record["publication_raw"], 1759305600000)
            self.assertIsNone(record["engagement"]["views"])
            raw = client.private / record["raw_response_file"]
            self.assertEqual(sha256(raw.read_bytes()).hexdigest(), record["raw_sha256"])
            self.assertFalse(record["prior_list_observation"]["body_complete"])
            self.assertFalse(result["sources"][0]["provider_sort_verified"])

    def test_denial_stops_queries_and_persists_next_run(self):
        SnowClient.deny = True
        with tempfile.TemporaryDirectory() as d, patch("backend.adapters.etf_social_seed.load_settings", return_value=("synthetic", [])), patch("backend.adapters.etf_social_seed.XueqiuClient", SnowClient):
            first = collect_social(d, "xueqiu", SPEC, Path(d) / ".private-social/probe")
            self.assertEqual(len(SnowClient.instances[0].requests), 1)
            self.assertEqual([s["status"] for s in first["sources"]], ["access_denied", "skipped_after_same_platform_failure", "skipped_after_same_platform_failure"])
            second = collect_social(d, "xueqiu", SPEC, Path(d) / ".private-social/probe2")
            self.assertEqual(len(SnowClient.instances), 1)
            self.assertTrue(all(s["status"] == "blocked_previous_refusal" for s in second["sources"]))

    def test_missing_login_makes_no_requests(self):
        with tempfile.TemporaryDirectory() as d, patch("backend.adapters.etf_social_seed.load_settings", return_value=("", [])), patch("backend.adapters.etf_social_seed.XueqiuClient") as client:
            result = collect_social(d, "xueqiu", SPEC, Path(d) / ".private-social/probe")
            client.assert_not_called()
            self.assertTrue(all(s["returned_records"] is None for s in result["sources"]))


def x_payload(n=0):
    entries = []
    for i in range(n):
        t = {"__typename": "Tweet", "rest_id": str(100 + i),
             "legacy": {"full_text": "半导体芯片需求讨论 " + str(i), "created_at": "Wed Oct 01 08:00:00 +0000 2025", "favorite_count": 0, "reply_count": i},
             "views": {"count": "123"},
             "core": {"user_results": {"result": {"__typename": "User", "rest_id": "200", "core": {"screen_name": "writer"}}}}}
        entries.append({"entryId": "tweet-" + str(100 + i), "content": {"itemContent": {"tweet_results": {"result": t}}}})
    entries.append({"entryId": "cursor-bottom", "content": {"entryType": "TimelineTimelineCursor", "value": "another-page"}})
    return {"data": {"timeline": {"instructions": [{"entries": entries}]}}}


@unittest.skipUnless(httpx is not None and importlib.util.find_spec("twscrape") is not None, "Run isolated SDK cases in .venv-x")
class XTests(unittest.TestCase):
    def run_x(self, directory, handler, *, proxy="http://127.0.0.1:7890", previous=None):
        sent = []
        def wrapped(request):
            sent.append(request)
            return handler(request)
        class FakeGuard(Guard):
            def factory(self, **kw):
                client = GuardedClient(self, kw.get("headers") or {}, kw.get("cookies") or {}, httpx.MockTransport(wrapped))
                self.clients.append(client)
                return client
        class Signer:
            def calc(self, *args):
                return "synthetic"
        async def signer(*args, **kwargs):
            return Signer()
        settings = {"cookies": {"auth_token": "synthetic", "ct0": "synthetic"}, "local_http_proxy": proxy}
        if previous:
            path = Path(directory) / ".private-social/twscrape-session/last_stop.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(previous), encoding="utf8")
        import twscrape.queue_client as queue
        with patch("backend.adapters.x_twscrape.settings", return_value=settings), patch("backend.adapters.x_twscrape_runtime.Guard", FakeGuard), patch.object(queue.XClIdGenStore, "get", signer):
            result = collect_social(directory, "x", SPEC, Path(directory) / ".private-social/probe")
        return result, sent

    def test_one_actual_empty_response_per_query_no_sdk_paginator(self):
        with tempfile.TemporaryDirectory() as d:
            result, sent = self.run_x(d, lambda req: httpx.Response(200, json=x_payload()))
            self.assertEqual(len(sent), 3)
            self.assertTrue(all(s["status"] == "verified_empty" for s in result["sources"]))
            for request in sent:
                variables = json.loads(request.url.params["variables"])
                self.assertEqual(variables["product"], "Top")
                self.assertIn("since:", variables["rawQuery"])
                self.assertNotIn("cursor", variables)

    def test_provider_body_counts_and_raw_sha_preserved_max_ten(self):
        with tempfile.TemporaryDirectory() as d:
            result, sent = self.run_x(d, lambda req: httpx.Response(200, json=x_payload(15)))
            self.assertEqual(len(sent), 3)
            self.assertEqual(result["returned_text_observations"], 30)
            self.assertEqual(result["unique_text_versions"], 10)
            record = result["sources"][0]["records"][0]
            self.assertEqual(record["body"], "半导体芯片需求讨论 9")
            self.assertEqual(record["engagement"], {"likes": 0, "comments": 9, "reposts": None, "views": 123})
            self.assertEqual(record["publication_raw"], "Wed Oct 01 08:00:00 +0000 2025")
            self.assertFalse(record["quote_eligible"])
            raw = Path(d) / ".private-social/probe/responses" / record["raw_response_file"]
            self.assertEqual(sha256(raw.read_bytes()).hexdigest(), record["raw_sha256"])

    def test_refusal_makes_one_request_no_query_or_account_retry(self):
        with tempfile.TemporaryDirectory() as d:
            result, sent = self.run_x(d, lambda req: httpx.Response(403, json={"errors": [{"code": 326}]}))
            self.assertEqual(len(sent), 1)
            self.assertEqual([s["status"] for s in result["sources"]], ["access_denied", "skipped_after_same_platform_failure", "skipped_after_same_platform_failure"])
            stop = json.loads((Path(d) / ".private-social/twscrape-session/last_stop.json").read_text(encoding="utf8"))
            self.assertTrue(stop["requires_refresh"])

    def test_proxy_change_is_not_auto_authorized(self):
        with tempfile.TemporaryDirectory() as d:
            result, sent = self.run_x(d, lambda req: httpx.Response(200, json=x_payload()), proxy="http://127.0.0.1:8888")
            self.assertFalse(sent)
            self.assertTrue(all(s["status"] == "approved_existing_proxy_not_configured" for s in result["sources"]))


if __name__ == "__main__":
    unittest.main()
