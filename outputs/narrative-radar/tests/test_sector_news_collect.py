from copy import deepcopy
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend.product.sector_news_collect import (
    SectorNewsCollector, SOURCES, PUBLISHER_LABELS, _ACTIVE, _GUARD, digest, pack,
)


def plan():
    value = {"schema_version": "sector-news-plan-v2", "plan_id": "sector-plan-" + uuid4().hex,
        "import_id": "import-test", "profile": {"sector_id": "semiconductor", "label": "半导体",
            "profile_version": 2, "etf_tickers": ["159995.SZ"], "research_denominator_eligible": False},
        "profile_version": 2, "window": {"timezone": "Asia/Shanghai", "start": "2026-10-12T10:00:00+08:00",
            "cutoff": "2026-10-19T10:00:00+08:00", "lookback_days": 7},
        "created_at": "2026-10-19T10:00:00+08:00",
        "limits": {"manual_only": True, "max_tasks": 4, "pages_per_query": 2, "page_size": 10,
            "max_body_requests": 8, "max_body_requests_per_task": 2, "research_denominator_eligible": False},
        "tasks": [{"id": f"task-{i:02d}", "task_id": f"task-{i:02d}", "source_id": key,
            "source_label": label, "adapter": "authority_news", "publisher": label, "query": "半导体",
            "accepted_publisher_labels": list(PUBLISHER_LABELS[key]),
            "state": "pending", "route_status": "approved", "imported_source_ids": []}
            for i, (key, label) in enumerate(SOURCES.items(), 1)]}
    value["hash"] = digest(pack(value))
    return value


class Plans:
    def __init__(self, value=None):
        self.plan = value or plan()

    def get_plan(self, plan_id):
        return deepcopy(self.plan)


def record(task, number=None, body="保存正文😀，芯片订单变化。", published="2026-10-18T09:00:00+08:00"):
    number = number or task["id"][-2:]
    return {"id": "authority-news-20261018" + str(number).zfill(10), "platform": "news",
        "source_identity": "20261018" + str(number).zfill(10), "publisher_reported": task["publisher"],
        "source_name": task["publisher"], "title": "半导体订单观察", "body": body,
        "body_hash": sha256(body.encode()).hexdigest(), "body_complete": True, "quote_eligible": True,
        "url": "https://finance.eastmoney.com/a/20261018" + str(number).zfill(10) + ".html",
        "published_at": published, "published_at_reported": "2026-10-18T09:00:00+08:00",
        "captured_at": "2026-10-19T10:01:00+08:00", "available_at": "2026-10-19T10:01:00+08:00",
        "source_kind": "authority_news_reprint_text", "publisher_verified": False,
        "publisher_verification_scope": "aggregator_reported_label_not_original_publisher_verification",
        "publication_basis": "search_full_second_plus_page_minute_agreement_AsiaShanghai",
        "page_search_minute_matches": True, "body_fetch_status": "captured_text_completeness_unverified",
        "raw_sha256": "a" * 64, "search_raw_sha256": "b" * 64, "provider_rank": 1}


def result(task, rows=None, statuses=None):
    return {"records": rows if rows is not None else [record(task)],
        "requests": [{"status": s, "network_requested": True, "url": "https://search-api-web.eastmoney.com/search/jsonp"}
                     for s in (statuses or ["ok"])],
        "sources": [{"slot": "authority.news.半导体", "status": "ok", "provider_rows": 8,
                     "filtered_nonselected_publisher_count": 7}],
        "private_result_path": "C:/private/never-return-this", "cookie": "SECRET-never-public"}


class SectorNewsCollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.plans = Plans()
        self.calls = []

        def execute(task, context):
            self.calls.append(task)
            return result(task)

        self.execute = execute
        self.client = SectorNewsCollector(self.root, self.plans, executor=self.execute)

    def tearDown(self):
        with _GUARD:
            threads = [thread for (path, _), thread in _ACTIVE.items() if str(self.root) in path]
        for thread in threads:
            thread.join(timeout=5)
        self.tmp.cleanup()

    def finished(self, client=None):
        client = client or self.client
        first = client.start(self.plans.plan["plan_id"])
        for _ in range(200):
            value = client.view(first["run_id"])
            if value["run"]["status"] in {"completed", "partial", "failed", "interrupted"}:
                return value
            time.sleep(.01)
        self.fail("bounded fixture did not finish")

    def test_construction_never_starts_collection_or_mutates_formal_stores(self):
        self.assertEqual(self.calls, [])
        self.assertEqual(self.client.recent(), [])
        self.assertTrue(self.client.path.is_file())
        self.assertFalse((self.root / ".private-social/narrative-tracking").exists())

    def test_four_tasks_safe_summary_exact_body_and_immutable_flags(self):
        value = self.finished()
        self.assertEqual(value["run"]["status"], "completed")
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(value["coverage"]["candidate_count"], 4)
        self.assertEqual(value["coverage"]["captured_text_count"], 4)
        self.assertEqual(value["coverage"]["in_window_count"], 4)
        self.assertFalse(value["coverage"]["coverage_complete"])
        self.assertEqual(value["model_calls"], 0)
        raw = json.dumps(value, ensure_ascii=False)
        for secret in ("SECRET", "never-return-this", "private_result_path", "process_identity"):
            self.assertNotIn(secret, raw)
        doc = value["documents"][0]
        self.assertNotIn("body", doc)
        full = self.client.document(value["run"]["run_id"], doc["document_id"])
        self.assertIn("😀", full["body"])
        self.assertEqual(digest(full["body"]), full["body_hash"])
        for key in ("research_denominator_eligible", "metric_eligible", "body_complete", "quote_eligible", "etf_exposure_verified", "narrative_accepted"):
            self.assertFalse(full[key])
        self.assertIsNone(full["original_publisher"])

    def test_same_frozen_plan_is_idempotent_after_completion(self):
        value = self.finished()
        replay = self.client.start(self.plans.plan["plan_id"])
        self.assertEqual(replay["run_id"], value["run"]["run_id"])
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(len(self.client.recent()), 1)

    def test_running_replay_and_other_plan_do_not_submit_more_requests(self):
        begun, release = threading.Event(), threading.Event()

        def execute(task, context):
            begun.set()
            release.wait(3)
            return result(task)

        client = SectorNewsCollector(self.root, self.plans, executor=execute)
        first = client.start(self.plans.plan["plan_id"])
        self.assertTrue(begun.wait(1))
        self.assertEqual(client.start(self.plans.plan["plan_id"])["run_id"], first["run_id"])
        original = self.plans.plan
        self.plans.plan = plan()
        with self.assertRaisesRegex(ValueError, "仍在运行"):
            client.start(self.plans.plan["plan_id"])
        self.plans.plan = original
        release.set()
        with _GUARD:
            worker = _ACTIVE.get((str(client.path), first["run_id"]))
        if worker:
            worker.join(3)

    def test_hash_and_identity_and_task_contract_gate_before_executor(self):
        value = deepcopy(self.plans.plan)
        self.plans.plan["tasks"][0]["query"] = "new"
        with self.assertRaisesRegex(ValueError, "哈希"):
            self.client.start(value["plan_id"])
        self.plans.plan = value
        with self.assertRaises(ValueError):
            self.client.start("sector-plan-" + "a" * 32)
        self.assertEqual(self.calls, [])

    def test_unapproved_adapter_publisher_and_budget_are_rejected(self):
        original = deepcopy(self.plans.plan)
        mutations = [lambda p: p["tasks"][0].update(adapter="arbitrary_url"),
            lambda p: p["tasks"][0].update(publisher="其他媒体"),
            lambda p: p["tasks"][0].update(route_status="candidate"),
            lambda p: p["tasks"][0].update(query="x\ny"),
            lambda p: p["limits"].update(max_body_requests=32),
            lambda p: p["limits"].update(pages_per_query=9)]
        for mutate in mutations:
            self.plans.plan = deepcopy(original)
            mutate(self.plans.plan)
            self.plans.plan["hash"] = digest(pack({k: v for k, v in self.plans.plan.items() if k != "hash"}))
            with self.assertRaises(ValueError):
                self.client.start(self.plans.plan["plan_id"])
        self.assertEqual(self.calls, [])

    def test_publisher_aliases_are_frozen_exactly_and_v1_keeps_canonical_only(self):
        original = deepcopy(self.plans.plan)
        self.plans.plan["tasks"][1]["accepted_publisher_labels"].append("中国证券网")
        self.plans.plan["hash"] = digest(pack({k: v for k, v in self.plans.plan.items() if k != "hash"}))
        with self.assertRaisesRegex(ValueError, "标签映射"):
            self.client.start(self.plans.plan["plan_id"])
        self.plans.plan = original
        self.plans.plan["schema_version"] = "sector-news-plan-v1"
        self.plans.plan["profile_version"] = 1
        self.plans.plan["profile"]["profile_version"] = 1
        for task in self.plans.plan["tasks"]:
            task.pop("accepted_publisher_labels")
        self.plans.plan["hash"] = digest(pack({k: v for k, v in self.plans.plan.items() if k != "hash"}))
        value = self.finished()
        self.assertEqual(value["run"]["status"], "completed")
        self.assertEqual(value["tasks"][1]["accepted_publisher_labels"], ["上海证券报"])

    def test_failure_records_never_expose_exception_or_become_empty_success(self):
        def fail(task, context):
            raise RuntimeError("Cookie=SECRET; C:/private/token.json")

        client = SectorNewsCollector(self.root, self.plans, executor=fail)
        value = self.finished(client)
        self.assertEqual(value["run"]["status"], "failed")
        self.assertEqual({t["status"] for t in value["tasks"]}, {"failed"})
        self.assertEqual({t["candidate_count"] for t in value["tasks"]}, {None})
        self.assertNotIn("SECRET", json.dumps(value))
        count = len(list(client.private.rglob("failure.json")))
        self.assertEqual(count, 4)
        self.assertEqual(client.start(self.plans.plan["plan_id"])["status"], "failed")
        self.assertEqual(len(list(client.private.rglob("failure.json"))), count)

    def test_unknown_time_and_missing_body_are_retained_with_clocks_and_gaps(self):
        def execute(task, context):
            row = record(task, body="", published=None)
            row.update(page_search_minute_matches=None, publication_basis="conflicting_or_unknown_page_time")
            return result(task, [row])

        value = self.finished(SectorNewsCollector(self.root, self.plans, executor=execute))
        self.assertEqual(value["coverage"]["candidate_count"], 4)
        self.assertEqual(value["coverage"]["captured_text_count"], 0)
        self.assertEqual(value["coverage"]["unknown_time_count"], 4)
        doc = value["documents"][0]
        self.assertIsNone(doc["published_at"])
        self.assertEqual(doc["published_at_reported"], "2026-10-18T09:00:00+08:00")
        self.assertEqual(doc["available_at"], "2026-10-19T10:01:00+08:00")
        self.assertIn("missing_body", doc["gaps"])

    def test_search_only_provider_clock_not_promoted_into_checked_window(self):
        def execute(task, context):
            row = record(task, body="")
            row.update(page_search_minute_matches=None,
                       publication_basis="search_provider_reported_full_second_AsiaShanghai_not_page_verified")
            return result(task, [row])

        value = self.finished(SectorNewsCollector(self.root, self.plans, executor=execute))
        self.assertEqual(value["coverage"]["dated_count"], 0)
        self.assertEqual(value["coverage"]["in_window_count"], 0)
        self.assertEqual(value["coverage"]["unknown_time_count"], 4)
        for doc in value["documents"]:
            self.assertIsNone(doc["published_at"])
            self.assertEqual(doc["published_at_reported"], "2026-10-18T09:00:00+08:00")
            self.assertIn("publication_time_unverified_or_missing", doc["gaps"])

    def test_completed_task_documents_are_visible_before_later_task_finishes(self):
        later_begun, release = threading.Event(), threading.Event()

        def execute(task, context):
            if task["id"] == "task-02":
                later_begun.set()
                release.wait(3)
            return result(task)

        client = SectorNewsCollector(self.root, self.plans, executor=execute)
        first = client.start(self.plans.plan["plan_id"])
        self.assertTrue(later_begun.wait(1))
        value = client.view(first["run_id"])
        self.assertEqual(value["run"]["status"], "running")
        self.assertEqual(len(value["documents"]), 1)
        full = client.document(first["run_id"], value["documents"][0]["document_id"])
        self.assertEqual(full["body"], "保存正文😀，芯片订单变化。")
        release.set()
        with _GUARD:
            worker = _ACTIVE.get((str(client.path), first["run_id"]))
        if worker:
            worker.join(3)

    def test_outside_window_retained_not_silently_dropped_or_backdated(self):
        def execute(task, context):
            return result(task, [record(task, published="2025-10-18T09:00:00+08:00")])

        value = self.finished(SectorNewsCollector(self.root, self.plans, executor=execute))
        self.assertEqual(value["coverage"]["outside_window_count"], 4)
        self.assertEqual(value["coverage"]["in_window_count"], 0)
        self.assertEqual(value["documents"][0]["published_at"], "2025-10-18T09:00:00+08:00")

    def test_same_article_body_merges_hits_but_changed_body_keeps_version(self):
        def execute(task, context):
            return result(task, [record(task, number=1, body="同一稿件" if task["id"] != "task-04" else "修订稿件")])

        value = self.finished(SectorNewsCollector(self.root, self.plans, executor=execute))
        self.assertEqual(value["coverage"]["candidate_count"], 2)
        self.assertEqual(value["coverage"]["candidate_hit_count"], 4)
        self.assertEqual(len({d["article_id"] for d in value["documents"]}), 1)
        self.assertEqual(sorted(len(d["hits"]) for d in value["documents"]), [1, 3])

    def test_invalid_result_hash_or_unselected_media_fails_closed(self):
        for kind in ("hash", "publisher", "oversized"):
            self.plans = Plans()

            def execute(task, context):
                row = record(task)
                if kind == "hash":
                    row["body_hash"] = "0" * 64
                elif kind == "publisher":
                    row["publisher_reported"] = "unknown"
                else:
                    return result(task, [row] * 21)
                return result(task, [row])

            client = SectorNewsCollector(self.root, self.plans, executor=execute)
            value = self.finished(client)
            self.assertEqual(value["run"]["status"], "failed")
            self.assertEqual(value["documents"], [])
            self.assertEqual(value["tasks"][0]["failure_codes"], ["invalid_executor_result"])

    def test_source_failure_carries_candidates_and_does_not_certify_coverage(self):
        def execute(task, context):
            return result(task, statuses=["ok", "access_denied"])

        value = self.finished(SectorNewsCollector(self.root, self.plans, executor=execute))
        self.assertEqual(value["run"]["status"], "partial")
        self.assertEqual(value["coverage"]["candidate_count"], 4)
        self.assertFalse(value["coverage"]["coverage_complete"])
        self.assertIn("access_denied", value["tasks"][0]["failure_codes"])

    def test_document_cross_run_and_invalid_ids_and_body_corruption_rejected(self):
        value = self.finished()
        doc = value["documents"][0]
        for run_id, doc_id in (("../secret", doc["document_id"]),
            (value["run"]["run_id"], "../secret"), ("sector-run-" + "a" * 32, doc["document_id"])):
            with self.assertRaises(ValueError):
                self.client.document(run_id, doc_id)
        with closing(sqlite3.connect(self.client.path)) as db:
            db.execute("DROP TRIGGER sector_documents_no_update")
            db.execute("UPDATE sector_documents SET body='changed' WHERE document_id=?", (doc["document_id"],))
            db.commit()
        with self.assertRaisesRegex(ValueError, "正文哈希"):
            self.client.document(value["run"]["run_id"], doc["document_id"])

    def test_raw_task_result_and_body_immutable_at_sql_layer(self):
        value = self.finished()
        files = list(self.client.private.rglob("result.json"))
        self.assertEqual(len(files), 4)
        original = json.loads(files[0].read_text(encoding="utf8"))
        self.assertEqual(len(original["records"]), 1)
        with closing(sqlite3.connect(self.client.path)) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE sector_documents SET body='tampered'")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM sector_documents")

    def test_restart_running_receipt_becomes_interrupted_never_retried(self):
        value = self.finished()
        run_id = value["run"]["run_id"]
        with closing(sqlite3.connect(self.client.path)) as db:
            row = db.execute("SELECT payload FROM sector_runs WHERE run_id=?", (run_id,)).fetchone()
            payload = json.loads(row[0])
            payload.update(status="running", process_identity={"pid": 99999999, "born": "gone"})
            raw = pack(payload)
            db.execute("UPDATE sector_runs SET payload=?,payload_hash=? WHERE run_id=?", (raw, digest(raw), run_id))
            db.commit()
        client = SectorNewsCollector(self.root, self.plans, executor=self.execute)
        recovered = client.view(run_id)
        self.assertEqual(recovered["run"]["status"], "interrupted")
        self.assertTrue(recovered["run"]["manual_review_required"])
        self.assertEqual(client.start(self.plans.plan["plan_id"])["run_id"], run_id)
        self.assertEqual(len(self.calls), 4)

    def test_unknown_foreign_process_remains_nonterminal_and_blocks_new_run(self):
        value = self.finished()
        run_id = value["run"]["run_id"]
        with closing(sqlite3.connect(self.client.path)) as db:
            row = db.execute("SELECT payload FROM sector_runs WHERE run_id=?", (run_id,)).fetchone()
            payload = json.loads(row[0])
            payload.update(status="running", process_identity={"pid": 111111, "born": "unknown-birth"})
            raw = pack(payload)
            db.execute("UPDATE sector_runs SET payload=?,payload_hash=? WHERE run_id=?", (raw, digest(raw), run_id))
            db.commit()
        with patch("backend.product.sector_news_collect.process_identity", lambda pid=None: {"pid": pid or 222222, "state": "unknown"}):
            client = SectorNewsCollector(self.root, self.plans, executor=self.execute)
            recovered = client.view(run_id)
            self.assertEqual(recovered["run"]["status"], "running")
            self.assertEqual(recovered["run"]["failure_code"], "process_identity_uncertain")
            self.assertTrue(recovered["run"]["manual_review_required"])
            original = self.plans.plan
            self.plans.plan = plan()
            with self.assertRaisesRegex(ValueError, "仍在运行"):
                client.start(self.plans.plan["plan_id"])
            self.plans.plan = original
        self.assertEqual(len(self.calls), 4)

    def test_real_plan_service_contract_accepts_preview_without_network(self):
        from backend.product.sector_news_plan import SectorNewsPlan
        from tests.test_sector_news_plan import workbook
        source = self.root / "source.xlsx"
        source.write_bytes(workbook())
        plans = SectorNewsPlan(self.root, source_workbook=source)
        plans.import_sources()
        frozen = plans.preview("semiconductor")
        self.plans = plans
        client = SectorNewsCollector(self.root, plans, executor=self.execute)
        first = client.start(frozen["plan_id"])
        for _ in range(200):
            value = client.view(first["run_id"])
            if value["run"]["status"] in {"completed", "partial", "failed", "interrupted"}:
                break
            time.sleep(.01)
        self.assertEqual(value["run"]["status"], "completed")
        self.assertEqual(value["run"]["plan_hash"], frozen["hash"])
        self.assertEqual(value["coverage"]["candidate_count"], 4)

    def test_unknown_or_nan_provider_results_fail_without_leak(self):
        def execute(task, context):
            item = result(task)
            item["bad"] = float("nan")
            return item

        value = self.finished(SectorNewsCollector(self.root, self.plans, executor=execute))
        self.assertEqual(value["run"]["status"], "failed")
        self.assertEqual(value["documents"], [])

    def test_recent_limit_is_strict_integer(self):
        for limit in (True, 0, 21, "10"):
            with self.assertRaises(ValueError):
                self.client.recent(limit)

    def test_default_adapter_global_eight_body_request_cap_and_private_raw(self):
        from backend.adapters.etf_authoritative import ETFAuthoritative
        original = ETFAuthoritative.__init__
        calls = []

        def transport(url, operation):
            calls.append((url, operation))
            if operation == "news_search":
                rows = []
                # Every search result includes all four labels. The selected
                # task label controls candidate routing, not arbitrary URLs.
                for i in range(8):
                    code = "20261018" + str(i + 1).zfill(10)
                    label = list(SOURCES.values())[i % 4]
                    rows.append({"code": code, "mediaName": label, "title": "半导体新闻",
                        "date": "2026-10-18 09:00:00", "content": "候选摘要",
                        "url": "https://finance.eastmoney.com/a/" + code + ".html"})
                return ("narrativeCallback(" + json.dumps({"result": {"cmsArticleWebOld": rows}}, ensure_ascii=False) + ");").encode()
            return b"test html"

        def init(client, root):
            original(client, root, transport=transport)

        def parse(raw, search_time, reported):
            return {"body": "保存文字", "body_hash": digest("保存文字"), "published_at": search_time,
                "body_complete": False, "quote_eligible": False, "page_search_minute_matches": True,
                "publication_basis": "fixture_page_minute"}

        with patch.object(ETFAuthoritative, "__init__", init), patch("backend.adapters.etf_authoritative.parse_news_body", parse):
            client = SectorNewsCollector(self.root, self.plans)
            value = self.finished(client)
        self.assertEqual(sum(op == "authority_news_body" for _, op in calls), 8)
        self.assertEqual(sum(op == "news_search" for _, op in calls), 4)
        self.assertEqual(value["coverage"]["captured_text_count"], 8)
        self.assertEqual(value["coverage"]["candidate_count"], 8)
        self.assertGreater(len(list(client.private.rglob("*.raw"))), 8)

    def test_default_denial_stops_same_host_remaining_searches_without_retry(self):
        from backend.adapters.etf_authoritative import ETFAuthoritative
        original = ETFAuthoritative.__init__
        calls = []

        def init(client, root):
            def transport(url, operation):
                calls.append((url, operation))
                return 403, b"denied"
            original(client, root, transport=transport)

        with patch.object(ETFAuthoritative, "__init__", init):
            client = SectorNewsCollector(self.root, self.plans)
            value = self.finished(client)
        self.assertEqual(len(calls), 1)
        self.assertEqual(value["run"]["status"], "failed")
        self.assertIn("access_denied", value["tasks"][0]["failure_codes"])
        self.assertIn("skipped_after_host_failure", value["tasks"][1]["failure_codes"])

    def test_default_adapter_identity_filter_retains_legacy_exclusion(self):
        from backend.adapters.etf_authoritative import ETFAuthoritative
        calls = []

        def transport(url, operation):
            calls.append(operation)
            rows = [{"code": "202610180000000001", "mediaName": "上海证券报·中国证券网", "title": "半导体",
                "date": "2026-10-18 09:00:00", "url": "https://finance.eastmoney.com/a/202610180000000001.html"}]
            return ("narrativeCallback(" + json.dumps({"result": {"cmsArticleWebOld": rows}}, ensure_ascii=False) + ");").encode()

        client = ETFAuthoritative(self.root, transport=transport)
        value = client.collect(["半导体"], {"_collection_selection": {"media_names": ["上海证券报"],
            "research_reports": False, "official_documents": False}})
        self.assertEqual(client.publisher_filter_label("上海证券报·中国证券网"), "上海证券报·中国证券网")
        self.assertEqual(value["records"], [])
        self.assertEqual(calls, ["news_search"])
        self.assertEqual(value["sources"][0]["filtered_nonselected_publisher_count"], 1)
        self.assertEqual(value["sources"][0]["status"], "no_selected_publishers_in_bounded_results")

    def test_v2_sector_alias_capture_keeps_provider_and_parser_labels(self):
        from backend.adapters.etf_authoritative import ETFAuthoritative
        original = ETFAuthoritative.__init__
        calls, parsed_labels = [], []

        def init(client, root):
            def transport(url, operation):
                calls.append(operation)
                if operation == "authority_news_body":
                    return b"html"
                rows = [{"code": "202610180000000001", "mediaName": "上海证券报·中国证券网", "title": "半导体",
                    "date": "2026-10-18 09:00:00", "url": "https://finance.eastmoney.com/a/202610180000000001.html"}]
                return ("narrativeCallback(" + json.dumps({"result": {"cmsArticleWebOld": rows}}, ensure_ascii=False) + ");").encode()
            original(client, root, transport=transport)

        def parse(raw, search_time, reported):
            parsed_labels.append(reported)
            return {"body": "新闻保存正文", "body_hash": digest("新闻保存正文"),
                "published_at": search_time, "page_search_minute_matches": True,
                "page_publisher_reported": reported, "reported_publisher_consistent": True}

        with patch.object(ETFAuthoritative, "__init__", init), patch("backend.adapters.etf_authoritative.parse_news_body", parse):
            client = SectorNewsCollector(self.root, self.plans)
            value = self.finished(client)
        self.assertEqual(value["run"]["status"], "completed")
        self.assertEqual(value["coverage"]["candidate_count"], 1)
        self.assertEqual(value["run"]["body_requests"], 1)
        self.assertEqual(parsed_labels, ["上海证券报·中国证券网"])
        self.assertEqual(value["tasks"][1]["accepted_publisher_labels"], ["上海证券报", "上海证券报·中国证券网"])
        doc = value["documents"][0]
        self.assertEqual(doc["publisher_reported"], "上海证券报·中国证券网")
        self.assertEqual(doc["page_publisher_reported"], "上海证券报·中国证券网")
        self.assertEqual(doc["hits"][0]["publisher"], "上海证券报")
        self.assertEqual(doc["hits"][0]["publisher_reported"], "上海证券报·中国证券网")
        self.assertFalse(doc["publisher_verified"])
        self.assertIsNone(doc["original_publisher"])
        self.assertEqual(value["tasks"][0]["search_status"], "no_selected_publishers_in_bounded_results")
        self.assertIn("no_selected_publishers_in_bounded_results", value["tasks"][0]["observation_codes"])
        self.assertEqual(sum(op == "authority_news_body" for op in calls), 1)

    def test_twenty_selected_candidates_keep_all_and_local_budget_receipt_is_bounded(self):
        from backend.adapters.etf_authoritative import ETFAuthoritative
        from urllib.parse import parse_qs, urlsplit
        original = ETFAuthoritative.__init__
        calls, task_number = [], [0]

        def init(client, root):
            task_number[0] += 1
            label = list(SOURCES.values())[task_number[0] - 1]

            def transport(url, operation):
                calls.append((url, operation))
                if operation != "news_search":
                    return b"fixture html"
                params = json.loads(parse_qs(urlsplit(url).query)["param"][0])
                page = params["param"]["cmsArticleWebOld"]["pageIndex"]
                rows = []
                for index in range(10):
                    code = "20261018" + str(task_number[0] * 100 + page * 10 + index).zfill(10)
                    rows.append({"code": code, "mediaName": label, "title": "半导体",
                        "date": "2026-10-18 09:00:00", "url": "https://finance.eastmoney.com/a/" + code + ".html"})
                return ("narrativeCallback(" + json.dumps({"result": {"cmsArticleWebOld": rows}}, ensure_ascii=False) + ");").encode()

            original(client, root, transport=transport)

        def parse(raw, search_time, reported):
            return {"body": "实际保存文字", "body_hash": digest("实际保存文字"),
                    "published_at": search_time, "page_search_minute_matches": True}

        with patch.object(ETFAuthoritative, "__init__", init), patch("backend.adapters.etf_authoritative.parse_news_body", parse):
            client = SectorNewsCollector(self.root, self.plans)
            value = self.finished(client)
        self.assertEqual(sum(op == "news_search" for _, op in calls), 8)
        self.assertEqual(sum(op == "authority_news_body" for _, op in calls), 8)
        self.assertEqual(value["coverage"]["candidate_count"], 80)
        self.assertEqual(value["coverage"]["captured_text_count"], 8)
        self.assertEqual(value["coverage"]["dated_count"], 8)
        self.assertEqual({task["candidate_count"] for task in value["tasks"]}, {20})
        self.assertEqual({task["request_count"] for task in value["tasks"]}, {4})
        self.assertEqual({task["status"] for task in value["tasks"]}, {"partial"})
        results = [json.loads(path.read_text(encoding="utf8")) for path in client.private.glob("*/task-*/result.json")]
        self.assertEqual(len(results), 4)
        self.assertEqual({len(item["requests"]) for item in results}, {5})

    def v3_plan(self):
        from backend.product.sector_news_plan import SectorNewsPlan
        from tests.test_sector_news_plan import workbook
        source = self.root / "source.xlsx"
        source.write_bytes(workbook())
        service = SectorNewsPlan(self.root, source_workbook=source)
        service.import_sources()
        frozen = service.preview("semiconductor")
        self.plans = Plans(frozen)
        return frozen

    def run_v3_transport(self, *, redirect=True, final_status=200):
        from backend.adapters.etf_authoritative import ETFAuthoritative
        from urllib.parse import urlsplit
        frozen = self.v3_plan()
        original = ETFAuthoritative.__init__
        calls, parsed_labels, task_number = [], [], [0]

        def init(client, root, **kwargs):
            task = frozen["tasks"][task_number[0]]
            task_number[0] += 1
            def transport(url, operation):
                calls.append((url, operation))
                if operation == "news_search":
                    rows = []
                    for index in range(3):
                        code = "20261018" + str(task_number[0] * 100 + index).zfill(10)
                        rows.append({"code": code, "mediaName": task["accepted_publisher_labels"][-1],
                            "title": "半导体新闻", "date": "2026-10-18 09:00:00", "content": "候选摘要",
                            "url": "https://" + ("stock" if redirect else "finance") + ".eastmoney.com/a/" + code + ".html"})
                    return ("narrativeCallback(" + json.dumps({"result": {"cmsArticleWebOld": rows}}, ensure_ascii=False) + ");").encode()
                path = urlsplit(url).path
                if urlsplit(url).hostname == "stock.eastmoney.com":
                    return 302, b"channel move", {"Location": "http://finance.eastmoney.com" + path}
                if final_status != 200:
                    return final_status, b"refused", {"Location": "https://stock.eastmoney.com" + path}
                return b"saved html"
            original(client, root, transport=transport, **kwargs)

        def parse(raw, search_time, reported):
            parsed_labels.append(reported)
            return {"body": "保存的正文：" + reported, "body_hash": digest("保存的正文：" + reported),
                "published_at": search_time, "page_search_minute_matches": True,
                "page_publisher_reported": reported, "reported_publisher_consistent": True}

        with patch.object(ETFAuthoritative, "__init__", init), patch("backend.adapters.etf_authoritative.parse_news_body", parse):
            client = SectorNewsCollector(self.root, self.plans)
            view = self.finished(client)
        return frozen, client, view, calls, parsed_labels

    def test_v3_two_redirected_articles_per_task_meter_all_hops_preserve_labels_and_final_urls(self):
        frozen, client, view, calls, labels = self.run_v3_transport()
        self.assertEqual(sum(op == "authority_news_body" for _, op in calls), 16)
        self.assertEqual(sum(op == "news_search" for _, op in calls), 4)
        self.assertEqual(view["run"]["body_requests"], 16)
        self.assertEqual(view["coverage"]["max_body_requests"], 16)
        self.assertEqual(view["run"]["limits"], frozen["limits"])
        self.assertEqual(view["coverage"]["candidate_count"], 12)
        self.assertEqual(view["coverage"]["captured_text_count"], 8)
        self.assertEqual(view["coverage"]["dated_count"], 8)
        self.assertEqual(set(labels), {t["accepted_publisher_labels"][-1] for t in frozen["tasks"]})
        self.assertTrue(all(t["failure_codes"] == ["body_budget_exhausted"] for t in view["tasks"]))
        for doc in view["documents"]:
            if doc["body_char_count"]:
                self.assertIn("stock.eastmoney.com", doc["url"])
                self.assertIn("finance.eastmoney.com", doc["resolved_url"])
                self.assertEqual(len(doc["body_request_sequences"]), 2)
                self.assertEqual(doc["publisher_reported"], doc["page_publisher_reported"])
        results = [json.loads(p.read_text("utf8")) for p in client.private.glob("*/task-*/result.json")]
        self.assertEqual({len(r["requests"]) for r in results}, {6})
        self.assertEqual(sum(r["status"] == "redirect_not_followed" for result in results for r in result["requests"]), 8)

    def test_v3_direct_articles_stop_at_two_candidates_even_with_unused_http_budget(self):
        _, _, view, calls, _ = self.run_v3_transport(redirect=False)
        self.assertEqual(sum(op == "authority_news_body" for _, op in calls), 8)
        self.assertEqual(view["run"]["body_requests"], 8)
        self.assertEqual(view["coverage"]["captured_text_count"], 8)
        self.assertEqual({tuple(t["failure_codes"]) for t in view["tasks"]}, {("article_candidate_budget_exhausted",)})

    def test_v3_second_hop_redirect_denial_and_rate_limit_are_terminal_no_retry(self):
        for code in (302, 403, 429):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as directory:
                self.root = Path(directory)
                _, _, view, calls, _ = self.run_v3_transport(final_status=code)
                self.assertEqual(sum(op == "authority_news_body" for _, op in calls), 2)
                self.assertEqual(view["coverage"]["captured_text_count"], 0)
                expected = {302: "redirect_not_followed", 403: "access_denied", 429: "rate_limited"}[code]
                self.assertIn(expected, view["tasks"][0]["failure_codes"])
                self.assertTrue(all("skipped_after_host_failure" in t["failure_codes"] for t in view["tasks"][1:]))

    def test_recomputed_v3_hash_cannot_expand_policy_query_or_budget(self):
        original = self.v3_plan()
        client = SectorNewsCollector(self.root, self.plans, executor=self.execute)
        for mutate in (lambda p: p["limits"].update(max_body_requests=17),
                       lambda p: p["limits"].update(max_article_candidates_per_task=3),
                       lambda p: p["limits"].update(article_redirect_policy="all_redirects"),
                       lambda p: p["tasks"][1].update(query="半导体")):
            self.plans.plan = deepcopy(original)
            mutate(self.plans.plan)
            self.plans.plan["hash"] = digest(pack({k: v for k, v in self.plans.plan.items() if k != "hash"}))
            with self.assertRaises(ValueError):
                client.start(self.plans.plan["plan_id"])
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
