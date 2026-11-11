from hashlib import sha256
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta
import subprocess

import backend.product.etf_onboarding as module
from backend.product.etf_onboarding import ETFOnboarding, query_plan
from backend.product.collection_registry import CollectionRegistry, MAX_COLLECTION_BYTES, MAX_WORKER_SPEC_BYTES
import etf_onboarding_worker as worker


WHEN = "2026-10-14T15:19:10+08:00"


class Monitor:
    def __init__(self):
        self.rows = [{"symbol": "159995.SZ", "name": "芯片ETF华夏"}, {"symbol": "510300.SH", "name": "沪深300ETF"}]
    def state(self):
        return {"watchlist": self.rows}


def profile(symbol="159995.SZ"):
    return {"symbol": symbol, "label": "测试ETF", "status": "ok", "index": {"name": "国证半导体芯片指数", "verified": False},
            "manager": {"name": "测试管理人"}, "holdings": [], "coverage": {"basic_fields": True},
            "query_seeds": [{"term": "半导体芯片", "type": "official_index_scope", "source_url": "https://www.cnindex.com.cn/docs/gz_980017.pdf", "evidence": "已观察文字"},
                            {"term": symbol[:6], "type": "etf_code"}], "model_calls": 0}


def record(body="因为需求增长，带动芯片订单上升。", published=WHEN, platform="xueqiu", comments=None, likes=None, url="https://xueqiu.com/123/456"):
    return {"doc_id": "source:456", "body": body, "body_hash": sha256(body.encode()).hexdigest(), "title": "来源帖子",
            "platform": platform, "published_at": published, "captured_at": WHEN, "available_at": WHEN,
            "body_complete": True, "quote_eligible": True, "url": url,
            "engagement": {"comments": comments, "likes": likes, "reposts": None, "views": None}}


def social(rows=None, status="ok"):
    return {"sources": [{"query": "159995", "status": status, "returned_records": len(rows or []) if status == "ok" else None,
                         "records": rows or [], "requests": [{"headers": {"Cookie": "do-not-expose"}, "private_snapshot": "secret", "login_configured": True}]}], "model_calls": 0}


def authority(rows=None):
    return {"sources": [{"slot": "authority.news", "status": "ok", "query": "半导体", "returned": len(rows or [])}], "records": rows or [], "model_calls": 0}


class ETFOnboardingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.monitor = Monitor()
        self.service = ETFOnboarding(self.root, self.monitor, enabled=False)
    def tearDown(self):
        key = str(self.service.path)
        thread = module._RUNNERS.get(key)
        if thread:
            thread.join(timeout=3)
        self.temp.cleanup()
    def imported(self, groups=None):
        self.service.import_probe("159995.SZ", profile(), groups or {"authority": authority(), "xueqiu": social([record()]), "x": social([], "verified_empty")})
        return self.service.view("159995.SZ")

    def test_new_job_one_shot_reuse_and_explicit_refresh(self):
        first = self.service.start("159995.SZ")
        second = self.service.start("159995.SZ")
        self.assertEqual(first["job"]["id"], second["job"]["id"])
        self.assertTrue(second["reused"])
        self.assertEqual(second["job"]["state"], "queued")
        self.assertIsNone(self.service.view("159995.SZ")["coverage"]["documents"])
        with self.service.db() as db:
            db.execute("UPDATE jobs SET state='completed' WHERE id=?", (first["job"]["id"],))
        self.assertEqual(self.service.start("159995.SZ")["job"]["id"], first["job"]["id"])
        self.assertNotEqual(self.service.start("159995.SZ", refresh=True)["job"]["id"], first["job"]["id"])

    def test_current_watchlist_required_no_stock_or_path_injection(self):
        for symbol in ("600519.SH", "512480.SH", "../../config/social.local.json", "159995", None):
            with self.assertRaises(ValueError):
                self.service.start(symbol)
        with self.assertRaises(ValueError):
            self.service.start("159995.SZ", refresh="true")
        self.assertEqual(self.service.listing()["items"], [])

    def test_source_filter_saved_search_and_reading_exact_body(self):
        result = self.imported()
        self.assertEqual(result["job"]["acquisition_mode"], "development_probe_import")
        self.assertEqual(result["coverage"]["text_documents"], 1)
        doc = result["documents"][0]
        self.assertNotIn("body", doc)
        detail = self.service.document("159995.SZ", doc["doc_id"])["document"]
        self.assertEqual(detail["body"], record()["body"])
        self.assertEqual(self.service.view("159995.SZ", filter="xueqiu", query="订单")["matched_documents"], 1)
        self.assertEqual(self.service.view("159995.SZ", filter="news")["documents"], [])
        with self.assertRaises(ValueError):
            self.service.document("510300.SH", doc["doc_id"])

    def test_fragments_exact_unicode_offsets_pending_only(self):
        body = "事实背景。\n  由于需求扩大，带动订单增长。另一事实。"
        view = self.imported({"xueqiu": social([record(body=body)])})
        fragment = view["fragments"][0]
        self.assertEqual(body[fragment["start"]:fragment["end"]], fragment["quote"])
        self.assertEqual(fragment["status"], "pending_review")
        self.assertFalse(fragment["narrative_accepted"])
        self.assertFalse(fragment["metric_eligible"])
        self.assertEqual(view["coverage"]["narratives_created"], 0)

    def test_failure_and_unknown_dates_are_not_zero_or_capture_date(self):
        result = self.imported({"xueqiu": social([], "blocked_previous_refusal")})
        self.assertIsNone(result["coverage"]["documents"])
        self.assertTrue(any("blocked_previous_refusal" in gap for gap in result["gaps"]))
        with self.service.db() as db:
            db.execute("DELETE FROM groups")
            db.execute("DELETE FROM jobs")
        result = self.imported({"xueqiu": social([record(published="2026-10-12")])})
        self.assertIsNone(result["documents"][0]["published_at"])
        self.assertEqual(result["documents"][0]["captured_at"], WHEN)
        self.assertEqual(result["coverage"]["unknown_dates"], 1)
        self.assertEqual(result["documents"][0]["published_time_raw"], "2026-10-12")

    def test_heat_platform_only_unknown_stays_null_dedup_unique_text(self):
        rows = [record(comments=None, likes=None), record(comments=4, likes=1), record(comments=4, likes=8)]
        result = self.imported({"xueqiu": social(rows), "x": social([record(comments=200, platform="x", url="https://x.com/test/status/123")])})
        self.assertEqual(result["coverage"]["text_documents"], 4)
        self.assertEqual(result["coverage"]["unique_texts"], 1)
        snow = [row for row in result["documents"] if row["platform"] == "xueqiu"]
        self.assertEqual(snow[0]["engagement"]["likes"], 8)
        self.assertEqual(snow[0]["sample_engagement_rank"], 1)
        self.assertIsNone(snow[-1]["engagement"]["comments"])
        self.assertIsNone(snow[-1]["sample_engagement_rank"])
        self.assertFalse(result["coverage"]["cross_platform_heat_comparable"])

    def test_secrets_and_raw_paths_never_in_public_result(self):
        result = self.imported({"xueqiu": social([record(url="https://xueqiu.com/123/456?auth_token=secret")])})
        public = json.dumps(result)
        self.assertNotIn("do-not-expose", public)
        self.assertNotIn("headers", public)
        self.assertNotIn("private_snapshot", public)
        self.assertNotIn("auth_token", public)
        self.assertIsNone(result["documents"][0]["url"])

    def test_bad_hash_rejected_before_import_and_saved_snapshot_revalidated(self):
        bad = record()
        bad["body_hash"] = "0" * 64
        with self.assertRaises(ValueError):
            self.imported({"xueqiu": social([bad])})
        result = self.imported()
        path = self.service.private / "runs" / result["job"]["id"] / "xueqiu.captured.json"
        path.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.service.view("159995.SZ")

    def test_original_raw_sha_reverified_after_import(self):
        raw_base = self.root / ".private-social" / "original"
        raw_base.mkdir(parents=True)
        raw = raw_base / "001.raw"
        raw.write_bytes(b"original captured response")
        group = social([record()])
        group["_private_raw_base"] = str(raw_base)
        group["sources"][0]["requests"] = [{"private_response_file": "001.raw", "response_sha256": sha256(raw.read_bytes()).hexdigest()}]
        self.imported({"xueqiu": group})
        raw.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.service.view("159995.SZ")

    def test_restart_owner_absent_is_interrupted_not_retried(self):
        result = self.service.start("159995.SZ")
        with self.service.db() as db:
            db.execute("UPDATE jobs SET state='running',owner=? WHERE id=?", (json.dumps({"pid": 99999999, "born": "absent"}), result["job"]["id"]))
        restarted = ETFOnboarding(self.root, self.monitor, enabled=False)
        again = restarted.start("159995.SZ")
        self.assertEqual(again["job"]["id"], result["job"]["id"])
        self.assertEqual(again["job"]["state"], "interrupted")
        self.assertTrue(again["job"]["needs_explicit_refresh"])

    def test_fake_executor_timeout_partial_persisted_no_model(self):
        seen = []
        def execute(group, spec, private):
            seen.append(group)
            if group == "profile":
                return profile(spec["symbol"])
            if group == "authority":
                raise TimeoutError("private error must stay hidden")
            return social([record(platform=group)])
        self.service = ETFOnboarding(self.root, self.monitor, executor=execute)
        self.service.start("159995.SZ")
        thread = module._RUNNERS.get(str(self.service.path))
        if thread:
            thread.join(timeout=3)
        result = self.service.view("159995.SZ")
        self.assertEqual(seen, ["profile", "authority", "xueqiu", "x"])
        self.assertEqual(result["job"]["state"], "completed")
        self.assertTrue(any("worker_timeout" in gap for gap in result["gaps"]))
        self.assertEqual(result["coverage"]["text_documents"], 2)
        self.assertNotIn("private error", json.dumps(result))

    def test_two_etfs_share_single_stage_executor(self):
        active, maximum = 0, 0
        guard, gate, entered = threading.Lock(), threading.Event(), threading.Event()
        def execute(group, spec, private):
            nonlocal active, maximum
            with guard:
                active += 1
                maximum = max(active, maximum)
            if group == "profile" and spec["symbol"] == "159995.SZ":
                entered.set()
                gate.wait(timeout=3)
            with guard:
                active -= 1
            return profile(spec["symbol"]) if group == "profile" else social([], "verified_empty")
        self.service = ETFOnboarding(self.root, self.monitor, executor=execute)
        self.service.start("159995.SZ")
        self.assertTrue(entered.wait(timeout=3))
        self.service.start("510300.SH")
        gate.set()
        thread = module._RUNNERS.get(str(self.service.path))
        if thread:
            thread.join(timeout=3)
        self.assertEqual(maximum, 1)
        self.assertEqual([item["state"] for item in self.service.listing()["items"]], ["completed", "completed"])

    def test_literal_index_queries_no_ai_or_exposure_inference(self):
        plan = query_plan(profile())
        self.assertEqual(plan["social_keywords"], ["半导体", "芯片"])
        self.assertNotIn("AI", plan["authority_keywords"])
        self.assertIn("not_verified_ETF_exposure", plan["basis"])

    def test_registry_snapshot_frozen_disabled_groups_never_execute(self):
        class Registry:
            revision = 7
            sources = [{"id": "profile", "adapter": "profile", "enabled": True, "settings": {}},
                       {"id": "only-media", "adapter": "authority_news", "enabled": True, "settings": {"media_name": "中国证券报"}},
                       {"id": "social-x", "adapter": "social", "enabled": False, "settings": {"platform": "x"}}]
            def snapshot(self):
                return {"revision": self.revision, "sources": self.sources}
        registry, seen = Registry(), []
        def execute(group, spec, private):
            seen.append((group, spec["collection_list"]["revision"]))
            if group == "profile":
                return profile(spec["symbol"])
            self.assertEqual(spec["profile"]["_collection_selection"], {"media_names": ["中国证券报"], "research_reports": False, "official_documents": False})
            return authority()
        self.service = ETFOnboarding(self.root, self.monitor, executor=execute, enabled=False, registry=registry)
        self.service.start("159995.SZ")
        registry.revision = 8
        registry.sources[-1]["enabled"] = True
        self.service.enabled = True
        self.service._kick()
        thread = module._RUNNERS.get(str(self.service.path))
        if thread:
            thread.join(timeout=3)
        result = self.service.view("159995.SZ")
        self.assertEqual(seen, [("profile", 7), ("authority", 7)])
        self.assertEqual(result["job"]["collection_revision"], 7)
        self.assertFalse(result["collection_list"]["sources"][-1]["enabled"])
        self.assertEqual(next(s for s in result["sources"] if s["group"] == "x")["status"], "not_selected")

    def test_default_subprocess_timeout_only_kills_owned_process(self):
        interpreter = self.root / ".venv-data" / "Scripts" / "python.exe"
        interpreter.parent.mkdir(parents=True)
        interpreter.write_text("not executed", encoding="utf-8")
        fake = unittest.mock.Mock()
        fake.pid = 98765
        fake.wait.side_effect = [subprocess.TimeoutExpired("owned worker", 75), 0]
        fake.poll.return_value = None
        with patch.object(module.subprocess, "Popen", return_value=fake), patch.object(module.subprocess, "run") as kill:
            with self.assertRaises(TimeoutError):
                self.service._execute("profile", {}, self.root / ".private-social" / "test-worker")
            if module.os.name == "nt":
                self.assertEqual(kill.call_args.args[0], ["taskkill", "/PID", "98765", "/T", "/F"])
            self.assertEqual(fake.wait.call_args_list[0].kwargs["timeout"], 75)

    def test_saved_rss_read_exact_body_no_refresh_and_not_market_source(self):
        from backend.subscriptions.store import SubscriptionStore
        store = SubscriptionStore(self.root / ".private-subscriptions" / "subscriptions.sqlite", clock=lambda: WHEN)
        source = store.add("测试个人博客", "blog", "https://example.com/feed.xml")
        raw = b"""<rss version="2.0"><channel><title>Example</title><item><guid>one</guid><title>Chip</title><link>https://example.com/one</link><pubDate>Tue, 13 Oct 2026 07:00:00 GMT</pubDate><description>PLACEHOLDER</description></item></channel></rss>""".replace(b"PLACEHOLDER", "由于芯片订单增加，带动设备采购。".encode())
        store.ingest(source["source_id"], raw, "test_private_fixture")
        spec = {"symbol": "159995.SZ", "profile": profile(), "query_plan": query_plan(profile()),
                "publication_window_start": (datetime.fromisoformat(WHEN) - timedelta(days=30)).isoformat(), "publication_window_end": WHEN,
                "collection_list": {"revision": 4, "sources": [{"id": "personal-rss", "adapter": "subscription_rss", "enabled": True, "settings": {"source_id": source["source_id"]}}]}}
        with patch.object(SubscriptionStore, "refresh", side_effect=AssertionError("RSS refresh forbidden")):
            result = worker.saved_rss(self.root, spec)
        self.assertEqual(len(result["records"]), 1)
        self.assertEqual(result["records"][0]["subscription_source_id"], source["source_id"])
        self.assertEqual(result["sources"][0]["subscription_source_id"], source["source_id"])
        self.assertEqual(result["sources"][0]["status"], "saved_subscription_snapshot_not_refreshed")
        view = self.imported({"subscription_rss": result})
        self.assertEqual(view["coverage"]["personal_subscription_documents"], 1)
        self.assertFalse(view["documents"][0]["body_complete"])
        self.assertTrue(any("个人兴趣" in gap for gap in view["gaps"]))

    def test_frozen_tags_match_actual_publisher_platform_not_display_names(self):
        class Registry:
            def __init__(self):
                self.rows = [{"id": "csb", "label": "中国证券报", "adapter": "authority_news", "enabled": True, "settings": {"media_name": "中国证券报"}, "tags": {"topics": ["政策"], "verification": "provider_label_only"}},
                             {"id": "stcn", "label": "证券时报", "adapter": "authority_news", "enabled": True, "settings": {"media_name": "证券时报"}, "tags": {"topics": ["行业"], "verification": "provider_label_only"}},
                             {"id": "snow", "label": "雪球讨论", "adapter": "social", "enabled": True, "settings": {"platform": "xueqiu"}, "tags": {"topics": ["社区"]}}]
            def snapshot(self):
                return {"revision": 6, "sources": self.rows}
        registry = Registry()
        self.service.registry = registry
        news = record(platform="news", url="https://finance.eastmoney.com/a/202610141234567890.html")
        news.update(source_name="中国证券报", title="中国证券报：文章标题也不能用于来源匹配", publisher_reported="证券时报", publisher_verified=False, query="半导体")
        self.imported({"authority": {"sources": [{"slot": "authority.news.半导体", "status": "ok", "query": "半导体", "returned": 1}], "records": [news]}, "xueqiu": social([record()])})
        registry.rows[1]["label"] = "后来修改的名称"
        registry.rows[1]["tags"]["topics"] = ["后来标签"]
        view = self.service.view("159995.SZ")
        projected = view["documents"][0]
        self.assertEqual(projected["collection_source_id"], "stcn")
        self.assertEqual(projected["collection_source_label"], "证券时报")
        self.assertEqual(projected["collection_source_tags"]["topics"], ["行业"])
        self.assertEqual(projected["collection_revision"], 6)
        self.assertFalse(projected["publisher_verified"])
        self.assertIn("not_verified_original", projected["collection_sources"][0]["match_basis"])
        news_source = next(s for s in view["sources"] if s["group"] == "authority" and "news." in s["source_id"])
        self.assertEqual(news_source["collection_source_id"], "stcn")
        snow = next(d for d in view["documents"] if d["platform"] == "xueqiu")
        self.assertEqual(snow["collection_source_id"], "snow")
        detail = self.service.document("159995.SZ", projected["doc_id"])["document"]
        self.assertEqual(detail["collection_sources"], projected["collection_sources"])

    def test_rss_same_display_name_only_exact_subscription_id_maps_tags(self):
        sid = "subscription-" + "a" * 16
        wrong = "subscription-" + "b" * 16
        class Registry:
            def snapshot(self):
                return {"revision": 9, "sources": [
                    {"id": "rss-a", "label": "同名博客", "adapter": "subscription_rss", "enabled": True, "settings": {"source_id": sid}, "tags": {"topics": ["ETF"]}},
                    {"id": "rss-b", "label": "同名博客", "adapter": "subscription_rss", "enabled": True, "settings": {"source_id": wrong}, "tags": {"topics": ["宏观"]}}]}
        self.service.registry = Registry()
        exact, unknown = record(platform="subscription_rss"), record(platform="subscription_rss")
        exact.update(subscription_source_id=sid, source_name="同名博客")
        unknown.update(source_name="同名博客")
        view = self.imported({"subscription_rss": {"sources": [{"slot": "rss-a", "subscription_source_id": sid, "status": "saved_subscription_snapshot_not_refreshed", "returned": 2}], "records": [exact, unknown]}})
        self.assertEqual(view["documents"][0]["collection_source_id"], "rss-a")
        self.assertEqual(view["documents"][0]["collection_source_tags"]["topics"], ["ETF"])
        self.assertEqual(view["documents"][1]["collection_sources"], [])
        source = next(s for s in view["sources"] if s["group"] == "subscription_rss")
        self.assertEqual(source["collection_source_id"], "rss-a")
        self.assertNotIn("rss-b", json.dumps(source["collection_sources"]))

    def test_report_and_official_taxonomy_does_not_promote_fulltext_or_publisher(self):
        class Registry:
            def snapshot(self):
                return {"revision": 3, "sources": [
                    {"id": "reports", "label": "研报目录", "adapter": "research_report", "enabled": True, "settings": {}, "tags": {"verification": "metadata_only"}},
                    {"id": "official", "label": "官方文件链接", "adapter": "official_documents", "enabled": True, "settings": {}, "tags": {"verification": "metadata_only"}}]}
        self.service.registry = Registry()
        report = record(body="", platform="research_report", url="https://data.eastmoney.com/report/example.html")
        report.update(body_complete=False, quote_eligible=False, publisher_verified=False, source_kind="securities_research_report_index_metadata")
        official = record(body="", platform="official_document", url="https://www.chinaamc.com/example.pdf")
        official.update(body_complete=False, quote_eligible=False, publisher_verified=True, publisher_verification_scope="recognized_official_host_only_document_and_authorship_unread", source_kind="official_document_candidate")
        view = self.imported({"authority": {"sources": [{"slot": "authority.industry_reports", "status": "metadata_only", "returned": 1}, {"slot": "authority.official_documents", "status": "metadata_only", "returned": 1}], "records": [report, official]}})
        self.assertEqual([d["collection_source_id"] for d in view["documents"]], ["reports", "official"])
        self.assertTrue(all(not d["body_complete"] and not d["quote_eligible"] for d in view["documents"]))
        self.assertFalse(view["documents"][0]["publisher_verified"])
        self.assertIn("not_verified_report_fulltext", view["documents"][0]["collection_sources"][0]["match_basis"])
        self.assertIn("not_fetched_fulltext", view["documents"][1]["collection_sources"][0]["match_basis"])
        relevant = [s for s in view["sources"] if s["group"] == "authority"]
        self.assertEqual([s["collection_source_id"] for s in relevant], ["reports", "official"])
        self.assertEqual([len(s["configured_collection_sources"]) for s in relevant], [1, 1])

    def test_worker_passes_frozen_official_choice_to_cached_profile(self):
        cache = self.root / ".private-social" / "profile"
        cache.mkdir(parents=True)
        (cache / "159995.SZ.snapshot.json").write_text("existing cached snapshot", encoding="utf-8")
        adapter = unittest.mock.Mock()
        adapter.private = cache
        adapter.snapshot.return_value = profile()
        spec = {"symbol": "159995.SZ", "refresh": False, "history_days": 30,
                "publication_window_start": (datetime.fromisoformat(WHEN) - timedelta(days=30)).isoformat(), "publication_window_end": WHEN,
                "collection_list": {"revision": 2, "sources": [{"id": "profile", "adapter": "profile", "enabled": True, "settings": {}}, {"id": "official", "adapter": "official_documents", "enabled": False, "settings": {}}]}}
        with patch.object(worker, "ETFProfile", return_value=adapter):
            worker.run(self.root, "profile", spec, self.root / ".private-social" / "worker")
        adapter.snapshot.assert_called_once_with("159995.SZ", refresh=False, include_official=False)

    def test_publication_window_boundaries_timezone_unknown_and_no_raw_rewrite(self):
        start = (datetime.fromisoformat(WHEN) - timedelta(days=30)).isoformat()
        end = datetime.fromisoformat(WHEN)
        times = [start, WHEN,
                 (datetime.fromisoformat(start) - timedelta(microseconds=1)).isoformat(),
                 (end + timedelta(microseconds=1)).isoformat(), None, "2026-09-08"]
        rows = [record(platform="news", published=value) for value in times]
        rows[2]["in_requested_lookback"] = True
        with patch.object(module, "now", return_value=WHEN):
            self.imported({"authority": authority(rows)})
        first = self.service.view("159995.SZ")
        path = self.service.private / "runs" / first["job"]["id"] / "authority.captured.json"
        original = path.read_bytes()
        docs = self.service.view("159995.SZ")["documents"]
        self.assertEqual([d["publication_window_status"] for d in docs], ["within_window", "within_window", "outside_window", "outside_window", "publication_time_unknown", "publication_time_unknown"])
        self.assertEqual([d["in_requested_lookback"] for d in docs], [True, True, False, False, None, None])
        self.assertTrue(docs[2]["source_in_requested_lookback"])
        self.assertEqual(docs[2]["published_at"], times[2])
        self.assertEqual(docs[5]["published_time_raw"], "2026-09-08")
        self.assertIsNone(docs[5]["published_at"])
        self.assertEqual(docs[5]["captured_at"], WHEN)
        self.assertEqual(first["coverage"]["within_window_documents"], 2)
        self.assertEqual(first["coverage"]["outside_window_documents"], 2)
        self.assertEqual(first["coverage"]["unknown_dates"], 2)
        self.assertEqual(path.read_bytes(), original)
        # An equivalent UTC clock belongs on the same inclusive boundary.
        utc = datetime.fromisoformat(start).astimezone(module.timezone.utc).isoformat()
        with self.service.db() as db:
            db.execute("DELETE FROM groups")
            db.execute("DELETE FROM jobs")
        with patch.object(module, "now", return_value=WHEN):
            view = self.imported({"authority": authority([record(platform="news", published=utc)])})
        self.assertEqual(view["documents"][0]["publication_window_status"], "within_window")

    def test_search_excerpt_is_not_captured_body_or_fragment(self):
        candidate = record(body="", platform="news")
        candidate.update(search_excerpt="因为芯片需求上升，带动设备投资，这是搜索摘要。", body_complete=False, quote_eligible=False)
        view = self.imported({"authority": authority([candidate])})
        doc = view["documents"][0]
        self.assertFalse(doc["has_body_text"])
        self.assertEqual(doc["body_characters"], 0)
        self.assertEqual(doc["snippet_source"], "search_excerpt")
        self.assertEqual(doc["snippet"], candidate["search_excerpt"])
        self.assertEqual(view["coverage"]["text_documents"], 0)
        self.assertEqual(view["coverage"]["unique_texts"], 0)
        self.assertEqual(view["fragments"], [])
        detail = self.service.document("159995.SZ", doc["doc_id"])["document"]
        self.assertEqual(detail["body"], "")
        self.assertFalse(detail["has_body_text"])
        self.assertEqual(detail["body_characters"], 0)

    def test_legal_long_chinese_64_source_registry_can_queue_with_frozen_snapshot(self):
        registry = CollectionRegistry(self.root, subscription_validator=lambda source_id: True)
        snapshot = registry.snapshot()
        topics = [str(index) + "题" * 29 for index in range(8)]
        for source in list(snapshot["sources"]):
            snapshot = registry.update(source["id"], {"label": "资料" * 60, "tags": {"topics": topics}}, snapshot["revision"])
        for index in range(53):
            source = {"id": "collection-rss-" + str(index), "label": "播客" * 60,
                      "adapter": "subscription_rss", "enabled": True,
                      "settings": {"source_id": "subscription-" + format(index, "016x")},
                      "tags": {"type": "podcast", "content": "RSS", "topics": topics}}
            snapshot = registry.add(source, snapshot["revision"])
        self.assertEqual(len(snapshot["sources"]), 64)
        size = len(module.pack(snapshot).encode())
        self.assertGreater(size, 75_000)
        self.assertLessEqual(size, MAX_COLLECTION_BYTES)
        self.service.registry = registry
        with patch.object(self.service, "executor", side_effect=AssertionError("No source collection")):
            job = self.service.start("159995.SZ")
        view = self.service.view("159995.SZ")
        self.assertEqual(job["job"]["state"], "queued")
        self.assertEqual(view["collection_list"], snapshot)

    def test_oversize_collection_rejected_before_job_insertion(self):
        class Registry:
            def snapshot(self):
                return {"revision": 1, "sources": [], "unexpected_padding": "x" * MAX_COLLECTION_BYTES}
        self.service.registry = Registry()
        with self.assertRaises(ValueError):
            self.service.start("159995.SZ")
        self.assertEqual(self.service.listing()["items"], [])

    def test_oversize_worker_spec_rejected_before_child_launch(self):
        interpreter = self.root / ".venv-data/Scripts/python.exe"
        interpreter.parent.mkdir(parents=True)
        interpreter.write_text("not executed", encoding="utf8")
        with patch.object(module.subprocess, "Popen") as start:
            with self.assertRaises(ValueError):
                self.service._execute("profile", {"padding": "x" * MAX_WORKER_SPEC_BYTES}, self.root / ".private-social/large-worker")
            start.assert_not_called()

    def test_worker_cli_accepts_spec_above_old_limit_and_rejects_300kb_limit(self):
        folder = self.root / ".private-social/worker-cli"
        folder.mkdir(parents=True)
        spec, output = folder / "spec.json", folder / "result.json"
        argv = ["worker", "--group", "profile", "--spec", str(spec), "--output", str(output)]
        spec.write_text(module.pack({"profile": {"metadata_padding": "中" * 60_000}}), encoding="utf8")
        self.assertGreater(spec.stat().st_size, 150_000)
        with patch.object(worker, "__file__", str(self.root / "etf_onboarding_worker.py")), patch("sys.argv", argv), patch.object(worker, "run", return_value={"model_calls": 0}) as run:
            worker.main()
            run.assert_called_once()
        output.unlink()
        spec.write_text(module.pack({"profile": {"metadata_padding": "x" * MAX_WORKER_SPEC_BYTES}}), encoding="utf8")
        with patch.object(worker, "__file__", str(self.root / "etf_onboarding_worker.py")), patch("sys.argv", argv), patch.object(worker, "run") as run:
            with self.assertRaises(ValueError):
                worker.main()
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
