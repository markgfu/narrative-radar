from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch

from backend.adapters.opencli_sources import collect_platform
from backend.product.collection_registry import defaults
from tests.test_opencli_sources import AT as OPENCLI_AT, WX_URL, envelope, markdown_reply
from backend.product.sector_news_channels import SectorNewsChannels, ChannelWorkerNotIdle, digest, pack
from backend.product import sector_news_channels_worker as worker
from backend.subscriptions.store import SubscriptionStore

AT = "2026-10-19T16:00:00+08:00"
QUERIES = [
    {"id": "q-zh", "text": "半导体", "language": "zh", "category": "sector", "enabled": True, "origin": "generated"},
    {"id": "q-en", "text": "semiconductor", "language": "en", "category": "sector", "enabled": True, "origin": "user"},
    {"id": "q-disabled", "text": "HBM", "language": "en", "category": "industry", "enabled": False, "origin": "user"},
]
SCOPE = {"sector_id": "semiconductor", "day": "2026-10-19", "etf_tickers": ["159995.SZ"], "scope_as_of": AT}


def record(body="半导体企业提高研发投入。", published="2026-10-19T10:00:00+08:00", identity="p-1"):
    return {"doc_id": identity, "platform": "xueqiu", "title": "半导体讨论", "body": body,
            "body_hash": sha256(body.encode()).hexdigest(), "body_complete": True,
            "url": "https://xueqiu.com/123/456", "published_at": published,
            "edited_at": "2026-10-19T11:00:00+08:00", "captured_at": AT, "available_at": AT,
            "quote_eligible": True, "engagement": {"likes": 20, "comments": None, "reposts": 0, "views": None}}


def social(rows=None, status="ok"):
    return {"sources": [{"status": status, "query": "半导体", "returned_records": len(rows or []) if status in {"ok", "verified_empty"} else None,
                         "records": rows or [], "headers": {"Cookie": "do-not-expose"}, "requests": []}], "model_calls": 0}


class ChannelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.registry = {"revision": 3, "sources": defaults()}
        self.service = SectorNewsChannels(self.root, registry=self.registry, subscriptions=[])

    def tearDown(self):
        self.temp.cleanup()

    def freeze(self, methods):
        return self.service.freeze(methods, QUERIES)

    def test_plan_has_every_old_route_with_browser_limits_and_no_secrets(self):
        plan = self.service.plan()
        self.assertEqual([row["id"] for row in plan["methods"]], ["authority", "xueqiu", "x", "weibo", "xiaohongshu", "subscriptions",
                          "weixin_opencli", "weibo_opencli", "xiaohongshu_opencli", "xueqiu_opencli",
                          "twitter_opencli", "zhihu_opencli", "zsxq_opencli"])
        x = next(row for row in plan["methods"] if row["id"] == "x")
        self.assertEqual(x["method"], "twscrape")
        self.assertTrue(x["default_selected"])
        for row in plan["methods"][3:5]:
            self.assertFalse(row["automatic"])
            self.assertEqual(row["status"], "needs_browser_collection")
        self.assertNotIn("cookie", pack(plan).lower())
        self.assertNotIn(str(self.root), pack(plan))
        self.assertEqual(plan["plan_hash"], self.service.plan()["plan_hash"])

    def test_opencli_plan_is_local_and_preserves_legacy_frozen_hash(self):
        with patch("backend.product.sector_news_channels.opencli_local_status", return_value={"available": True}):
            plan = self.service.plan()
            rows = plan["methods"][6:]
            self.assertTrue(all(r["automatic"] and r["status"] == "available_not_tested" for r in rows))
            self.assertEqual([r["id"] for r in rows if r["default_selected"]], ["weixin_opencli"])
            legacy = {k: v for k, v in plan.items() if k != "plan_hash"}
            legacy["methods"] = legacy["methods"][:6]
            self.assertEqual(self.freeze(["xueqiu", "x"])["plan_hash"], digest(legacy))
        with patch("backend.product.sector_news_channels.opencli_local_status", return_value={"available": False}):
            self.assertTrue(all(r["status"] == "opencli_unavailable" and not r["default_selected"]
                                for r in self.service.plan()["methods"][6:]))

    def test_opencli_worker_daily_heat_exact_dates_and_raw_checks(self):
        day, stamp = "2026-11-30", OPENCLI_AT.isoformat()
        scope = {**SCOPE, "day": day, "scope_as_of": stamp}
        spec = self.freeze(["weixin_opencli", "xueqiu_opencli", "twitter_opencli", "xiaohongshu_opencli"])
        xueqiu_url = "https://xueqiu.com/123/456"
        xhs_url = "https://www.xiaohongshu.com/explore/123"
        calls = []
        def run_cli(command, *, timeout, cwd):
            site, verb, *args = command[1:]
            calls.append((site, verb, args))
            if site == "weixin":
                return markdown_reply(command) if verb == "download" else envelope([{"url": WX_URL}])
            if site == "xueqiu":
                return envelope([{"url": xueqiu_url, "text": "芯片正文", "created_at": "2026-11-30 10:00", "likes": 20},
                                 {"url": xueqiu_url + "7", "text": "未达门槛", "created_at": "2026-11-30 10:00", "likes": 19}])
            if site == "xiaohongshu":
                return envelope([{"url": xhs_url + "?xsec_token=fixture", "published_at": day}]) if verb == "search" else envelope(
                    [{"field": "content", "value": "芯片笔记"}, {"field": "likes", "value": 0}])
            return envelope(error={"code": "LOGIN_WALL"}, code=1)
        def collect(*args, **kwargs):
            return collect_platform(*args, **kwargs, runner=run_cli, clock=lambda: OPENCLI_AT)
        service = SectorNewsChannels(self.root, executor=lambda kind, frozen, private: worker.run(self.root, kind, frozen, private))
        job = self.root / ".private-social/job"
        with (patch.object(worker, "collect_platform", side_effect=collect),
              patch("backend.adapters.opencli_sources.resolve_opencli_command", return_value=["stub"])):
            result = service.collect(scope, spec, job)
        methods = {r["id"]: r for r in result["methods"]}
        self.assertEqual(methods["twitter_opencli"]["status"], "auth_required")
        self.assertIn("skipped_after_previous_refusal", [r["status"] for r in methods["twitter_opencli"]["source_receipts"]])
        self.assertEqual(methods["xueqiu_opencli"]["heat_counts"]["selected"], 1)
        self.assertEqual(result["heat_exclusions"][0]["reason"], "heat_counts_missing")
        self.assertEqual([r[2][0] for r in calls if r[:2] == ("xueqiu", "comments")], ["SZ159995"])
        materials = {r["method_id"]: r for r in result["materials"]}
        self.assertEqual(materials["weixin_opencli"]["publication_status"], "published_in_day")
        self.assertTrue(materials["weixin_opencli"]["original_response_hash_verified"])
        self.assertEqual(materials["xiaohongshu_opencli"]["url"], xhs_url)
        self.assertEqual(materials["xiaohongshu_opencli"]["publication_status"], "publication_pending")
        self.assertNotIn("heat_status", materials["xiaohongshu_opencli"])
        self.assertFalse(any(r["body_complete"] for r in materials.values()))
        self.assertEqual(service.public_result(result), result)

    def test_opencli_worker_rejects_non_ascii_etf_symbol(self):
        method = "xueqiu_opencli"
        private_dir = self.root / ".private-social/job"
        spec = {"day": SCOPE["day"], "publication_window_start": "2026-10-19T00:00:00+08:00",
                "publication_window_end": AT, "frozen": self.freeze([method]), "official_documents": []}
        with patch.object(worker, "collect_platform", return_value={"channel_receipts": []}) as collect:
            for symbol in ("１５９９９５.SZ", "١٥٩٩٩٥.SH", "1５9995.SZ"):
                with self.subTest(symbol=symbol):
                    with self.assertRaisesRegex(ValueError, "Frozen method and ETF identity required"):
                        worker.run(self.root, method, {**spec, "symbol": symbol}, private_dir)
            collect.assert_not_called()
        self.assertFalse(private_dir.exists())

    def test_frozen_complete_queries_and_registry_cannot_drift(self):
        frozen = self.freeze(["xueqiu", "x"])
        self.assertEqual(frozen["queries"], QUERIES)
        self.registry["revision"] = 4
        self.registry["sources"][0]["enabled"] = False
        self.assertEqual(SectorNewsChannels.validate(frozen), frozen)
        self.assertNotEqual(self.service.plan()["plan_hash"], frozen["plan_hash"])
        frozen["queries"][0]["text"] = "改变"
        with self.assertRaises(ValueError):
            SectorNewsChannels.validate(frozen)

    def test_subscription_permissions_and_urls_not_leaked_in_plan(self):
        self.service.subscriptions = [
            {"source_id": "subscription-" + "d" * 16, "name": "行业通讯", "kind": "newsletter", "active": True, "use_brief": True},
            {"source_id": "subscription-" + "a" * 16, "name": "公众号", "kind": "wechat", "active": True, "use_brief": True, "feed_url": "https://example.com/rss?token=private", "acquisition_mode": "werss_service"},
            {"source_id": "subscription-" + "b" * 16, "name": "禁止摘要", "kind": "blog", "active": True, "use_brief": False},
            {"source_id": "subscription-" + "c" * 16, "name": "暂停", "kind": "newsletter", "active": False, "use_brief": True},
        ]
        plan = self.service.plan()
        self.assertEqual(len(plan["subscription_sources"]), 2)
        self.assertEqual(plan["excluded_subscription_count"], 2)
        self.assertNotIn("private", pack(plan))
        self.assertNotIn("feed_url", pack(plan))
        self.assertEqual(self.freeze(["subscriptions"])["subscription_sources"], plan["subscription_sources"])

    def test_browser_no_executor_and_unknown_not_zero(self):
        calls = []
        service = SectorNewsChannels(self.root, self.registry, [], executor=lambda *args: calls.append(args))
        result = service.collect(SCOPE, self.freeze(["weibo", "xiaohongshu"]), self.root / ".private-social/test")
        self.assertEqual(calls, [])
        self.assertEqual(result["counts"]["uncollected_methods"], 2)
        self.assertTrue(all(row["returned"] is None for row in result["methods"]))

    def test_social_full_body_times_and_partial_failure_preserved(self):
        records = [record(), record(identity="p-old", published="2026-10-18T23:59:59+08:00"),
                   record(identity="p-unknown", published=None), record(identity="p-future", published="2026-10-20T11:00:00+08:00")]
        service = SectorNewsChannels(self.root, self.registry, [], executor=lambda identity, spec, path: social(records) if identity == "xueqiu" else social(status="rate_limited"))
        result = service.collect(SCOPE, self.freeze(["xueqiu", "x"]), self.root / ".private-social/test")
        self.assertEqual(result["counts"]["published_today"], 1)
        self.assertEqual(result["counts"]["pending_publication"], 0)
        self.assertEqual(result["counts"]["outside_day"], 0)
        self.assertEqual(len(result["heat_exclusions"]), 3)
        self.assertEqual(result["methods"][0]["heat_counts"]["publication_not_in_day"], 3)
        self.assertEqual(result["methods"][1]["returned"], None)
        self.assertFalse(result["research_denominator_eligible"])
        self.assertEqual(result["materials"][0]["body"], record()["body"])
        self.assertEqual(result["materials"][0]["edited_at"], record()["edited_at"])
        self.assertFalse(result["materials"][0]["exact_original_text_verified"])
        self.assertNotIn("do-not-expose", pack(result))
        self.assertNotIn("headers", pack(result))
        self.assertNotIn(str(self.root), pack(result))

    def test_midnight_and_cutoff_are_not_in_day(self):
        records = [record(identity="at-start", published="2026-10-19T00:00:00+08:00"), record(identity="at-end", published=AT)]
        self.service.executor = lambda *args: social(records)
        self.service._custom_executor = True
        result = self.service.collect(SCOPE, self.freeze(["xueqiu"]), self.root / ".private-social/test")
        self.assertEqual([row["publication_status"] for row in result["materials"]], ["published_in_day"])
        self.assertEqual([row["publication_status"] for row in result["heat_exclusions"]], ["outside_day"])

    def test_body_hash_failure_retains_failure_not_empty(self):
        bad = record()
        bad["body"] += "篡改"
        self.service.executor = lambda *args: social([bad])
        self.service._custom_executor = True
        result = self.service.collect(SCOPE, self.freeze(["xueqiu"]), self.root / ".private-social/test")
        self.assertEqual(result["methods"][0]["status"], "worker_or_provenance_failed")
        self.assertIsNone(result["methods"][0]["returned"])
        self.assertEqual(result["materials"], [])

    def test_full_body_display_limits_never_truncate_original(self):
        big = record(body="半导体" * 20001)
        self.service.executor = lambda *args: social([big])
        self.service._custom_executor = True
        result = self.service.collect(SCOPE, self.freeze(["xueqiu"]), self.root / ".private-social/test")
        self.assertEqual(result["materials"], [])
        self.assertEqual(result["omitted_materials"][0]["body_chars"], len(big["body"]))
        self.assertEqual(result["omitted_materials"][0]["reason"], "body_over_display_limit")

    def test_safe_public_readback_detects_modified_body_or_private_fields(self):
        self.service.executor = lambda *args: social([record()])
        self.service._custom_executor = True
        result = self.service.collect(SCOPE, self.freeze(["xueqiu"]), self.root / ".private-social/test")
        for altered in (deepcopy(result), deepcopy(result)):
            altered["materials"][0]["body"] += "changed"
            with self.assertRaises(ValueError):
                SectorNewsChannels.public_result(altered)
        result["methods"][0]["source_receipts"][0]["private_response_file"] = "secret"
        with self.assertRaises(ValueError):
            SectorNewsChannels.public_result(result)

    def test_compatible_social_queries_keep_chinese_english_without_truncation(self):
        rows = deepcopy(QUERIES)
        rows[0]["text"] = "芯片" * 35
        rows[1]["text"] = "company's chips"
        rows.append({"id": "extra-zh", "text": "半导体设备", "language": "zh", "category": "industry", "enabled": True, "origin": "user"})
        rows.append({"id": "extra-en", "text": "chip orders", "language": "en", "category": "industry", "enabled": True, "origin": "user"})
        frozen = self.service.freeze(["x"], rows)
        selected, omitted = worker.query_selection(frozen["queries"], 2, social=True)
        self.assertEqual([row["id"] for row in selected], ["extra-zh", "extra-en"])
        self.assertEqual(omitted, ["q-zh", "q-en"])
        self.assertEqual(frozen["queries"], rows)

    def _rss(self, use_brief=True):
        store = SubscriptionStore(self.root / ".private-subscriptions/subscriptions.sqlite", clock=lambda: "2026-10-19T12:00:00+08:00")
        source = store.add("测试公众号", "wechat", "https://example.com/rss", use_brief=use_brief)
        raw = b'''<rss version="2.0"><channel><title>Test</title><link>https://example.com</link><item><guid>n1</guid><title>\xe5\x8d\x8a\xe5\xaf\xbc\xe4\xbd\x93</title><link>https://example.com/a</link><pubDate>Mon, 19 Oct 2026 02:00:00 +0000</pubDate><description>\xe5\x8d\x8a\xe5\xaf\xbc\xe4\xbd\x93\xe4\xbc\x81\xe4\xb8\x9a\xe8\xae\xa2\xe5\x8d\x95\xe6\x8f\x90\xe9\xab\x98\xe3\x80\x82</description></item></channel></rss>'''
        store.ingest(source["source_id"], raw)
        self.service.subscriptions = store
        return store

    def test_saved_rss_exact_original_no_refresh_and_later_permission_revocation(self):
        store = self._rss()
        frozen = self.freeze(["subscriptions"])
        seen = []
        def execute(method, spec, directory):
            result = worker.run(self.root, method, spec, directory)
            seen.append(result)
            return result
        self.service.executor, self.service._custom_executor = execute, True
        original_database = store.path.read_bytes()
        with patch.object(SubscriptionStore, "refresh", side_effect=AssertionError("no network")):
            result = self.service.collect(SCOPE, frozen, self.root / ".private-social/rss")
        self.assertEqual(result["counts"]["published_today"], 1)
        self.assertEqual(result["materials"][0]["text_verification"], "exact_saved_feed_original_verified")
        self.assertTrue(result["materials"][0]["exact_original_text_verified"])
        self.assertEqual(result["fresh_feed_requests"], 0)
        self.assertEqual(result["audio_requests"], 0)
        self.assertEqual(result["materials"][0]["captured_at"], "2026-10-19T12:00:00+08:00")
        self.assertEqual(result["materials"][0]["available_at"], "2026-10-19T12:00:00+08:00")
        self.assertEqual(store.path.read_bytes(), original_database)
        source_id = frozen["subscription_sources"][0]["source_id"]
        store.pause(source_id, True)
        result = self.service.collect(SCOPE, frozen, self.root / ".private-social/rss2")
        self.assertEqual(result["materials"], [])
        self.assertIsNone(result["methods"][0]["returned"])
        self.assertIn("subscription_permission_changed", pack(result))

    def test_rss_flag_and_response_hash_cannot_substitute_body_proof(self):
        store = self._rss()
        frozen = self.freeze(["subscriptions"])
        def forged(method, spec, directory):
            result = worker.run(self.root, method, spec, directory)
            result["records"][0]["body"] = "伪造半导体原文"
            result["records"][0]["body_hash"] = sha256(result["records"][0]["body"].encode()).hexdigest()
            return result
        self.service.executor, self.service._custom_executor = forged, True
        result = self.service.collect(SCOPE, frozen, self.root / ".private-social/rss")
        self.assertEqual(result["materials"], [])
        self.assertEqual(result["methods"][0]["status"], "worker_or_provenance_failed")

    def test_missing_runtime_explicit_no_retry(self):
        result = self.service.collect(SCOPE, self.freeze(["x"]), self.root / ".private-social/no-runtime")
        self.assertEqual(result["methods"][0]["status"], "isolated_runtime_unavailable")
        self.assertIsNone(result["methods"][0]["returned"])
        self.assertTrue(result["source_tools_idle"])

    def test_unconfirmed_worker_termination_stops_all_later_sources(self):
        interpreter = self.root / ".venv-data/Scripts/python.exe"
        interpreter.parent.mkdir(parents=True)
        interpreter.write_bytes(b"fixture-only-never-run")
        from unittest.mock import Mock
        proc = Mock(pid=999991)
        proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("fixture", 1), RuntimeError("termination unconfirmed")]
        events = []
        with patch("backend.product.sector_news_channels.subprocess.Popen", return_value=proc) as popen, patch("backend.product.sector_news_channels.subprocess.run", side_effect=RuntimeError("kill refused")), patch("backend.collection.store.process_identity", return_value={"pid": 999991, "state": "live", "born": 1}):
            with self.assertRaises(ChannelWorkerNotIdle):
                self.service.collect(SCOPE, self.freeze(["xueqiu", "x"]), self.root / ".private-social/no-idle", callbacks=events.append)
        self.assertEqual(popen.call_count, 1)
        self.assertFalse(events[0]["reaped"])
        self.assertFalse(events[-1]["reaped"])

    def test_authority_real_capture_clock_and_distinct_akshare_receipt(self):
        frozen = self.freeze(["authority"])
        spec = {"symbol": "159995.SZ", "day": SCOPE["day"], "publication_window_start": "2026-10-19T00:00:00+08:00", "publication_window_end": AT,
                "frozen": frozen, "official_documents": []}
        directory = self.root / ".private-social/authority"
        directory.mkdir(parents=True)
        actual_capture = "2026-10-20T00:01:00+08:00"
        observed_clocks = []
        def captured(adapter, keywords, profile):
            observed_clocks.append(adapter.clock())
            return {"records": [], "sources": [{"slot": "authority.news", "status": "verified_empty", "returned": 0}], "model_calls": 0, "captured_at": adapter.clock()}
        candidate = {"normalized": [{"candidate_id": "ak-1", "media_label": "证券时报", "title": "芯片动态", "search_excerpt": "这是摘要", "published_at": "2026-10-19T10:00:00+08:00", "captured_at": AT, "available_at": AT, "time_basis": "provider_time"}]}
        with patch("backend.adapters.etf_authoritative.now", return_value=actual_capture), patch("backend.adapters.etf_authoritative.ETFAuthoritative.collect", autospec=True, side_effect=captured) as collect, patch("backend.adapters.akshare_source.acquire", return_value=candidate) as acquire:
            result = worker.run(self.root, "authority", spec, directory)
        self.assertEqual(collect.call_args[0][1], ["半导体"])
        self.assertEqual(observed_clocks, [actual_capture])
        self.assertEqual(result["captured_at"], actual_capture)
        self.assertNotEqual(result["captured_at"], spec["publication_window_end"])
        self.assertEqual(acquire.call_count, 1)
        self.assertEqual(result["records"][0]["body"], "")
        self.assertIsNone(result["records"][0]["published_at"])
        self.assertIsNone(result["records"][0]["url"])
        self.assertIn("sdk_candidates_not_original_bodies", pack(result))
        self.assertIn("current_provider_index_postfiltered_not_complete_historical_day", pack(result))

    def test_private_directory_and_day_identity_bounds(self):
        for directory, scope in ((self.root / "public", SCOPE), (self.root / ".private-social/p", {**SCOPE, "scope_as_of": "2026-10-18T12:00:00+08:00"})):
            with self.assertRaises(ValueError):
                self.service.collect(scope, self.freeze([]), directory)


if __name__ == "__main__":
    unittest.main()
