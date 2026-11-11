"""Offline publication gates, exact citations and availability-time regressions."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend.collection import ai_labor_daily as daily
from backend.collection.ai_labor_probe import serialized
from backend.product.ai_labor_baseline import AILaborBaseline, FROZEN_DEFINITION, WATCH_ID
from backend.product import ai_labor_daily_review as module

ROOT = Path(__file__).resolve().parents[1]


class Tracking:
    changed = False

    def get_watch(self, identifier):
        return {**deepcopy(FROZEN_DEFINITION), "id": identifier, "revision": 3,
                **({"cause": "后来不同的叙事机制"} if self.changed else {})}


class DailyReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        from tests.metric_evidence_fixture import install
        install(self, self.root)
        contract = self.root / daily.CONTRACT_RELATIVE
        contract.parent.mkdir(parents=True, exist_ok=True)
        contract.write_bytes((ROOT / daily.CONTRACT_RELATIVE).read_bytes())
        self.at = "2026-10-18T10:00:00+08:00"
        self.tracking = Tracking()
        self.baseline = AILaborBaseline(self.root, self.tracking, clock=lambda: self.at)
        self.adapter = self.baseline.daily_review

    def capture(self, date="2026-10-15", *, kinds=("target", "adjacent", "NONE"), off_target=False,
                missing=None, bad_date=False, prefix_fail=False):
        bodies = {"target": "报道原文：AI替代部分文书工作，但作者明确反对将其解释成全部员工失业。😀条件是资料整理任务。",
                  "adjacent": "报道原文：人工智能协助员工提高生产率，企业同时创造新岗位。",
                  "NONE": "报道原文：本地天气晴朗，交通正常运行。"}
        records = []
        for i, kind in enumerate(kinds):
            code = date.replace("-", "") + str(i + 1).zfill(10)
            records.append({"code": code, "title": "测试材料" + str(i), "mediaName": "离线媒体标签",
                            "date": None if bad_date and i == 0 else date + " 14:30:15",
                            "url": "https://finance.eastmoney.com/a/" + code + ".html", "content": "搜索摘要非正文"})

        def transport(url, operation):
            if operation.startswith("search:"):
                if prefix_fail and operation == "search:daily-2:1":
                    return 500, b"failure"
                rows = records if operation == "search:daily-1:1" else []
                return ("narrativeCallback(" + json.dumps({"result": {"cmsArticleWebOld": rows}}, ensure_ascii=False) + ");").encode("utf8")
            index = int(url.split("/")[-1].split(".")[0][-10:]) - 1
            if missing == index:
                return 500, b"body missing"
            return ("<html><head><title>测试材料" + str(index) + "</title></head><body><h1>测试材料" + str(index) + "</h1>"
                    '<div class="time">' + date.replace("-", "年", 1).replace("-", "月", 1) + '日 14:30</div>'
                    '<div id="ContentBody"><p>' + bodies[kinds[index]] + '</p></div></body></html>').encode("utf8")
        return daily.collect(self.root, date, transport=transport, clock=lambda: date + "T21:05:00+08:00",
                             off_target=off_target, run_id="offline-" + date + ("-diagnostic" if off_target else ""))

    def review(self, run, doc, membership="target_discussion", *, stance="reject", full=True, quotes=True):
        body = doc["body_text"]
        text = body if quotes and body else ""
        return {"membership": membership, "author_stance": stance, "reason": "按保存文字复核，不推断外部事实。",
                "full_text_read": full, "condition": "仅限定任务" if membership == "target_discussion" else None,
                "horizon": None, "speaker": "报道作者", "body_hash": doc["body_hash"],
                "quotes": [{"text": text, "start": 0, "end": len(text), "body_hash": doc["body_hash"]}] if text else []}

    def finish(self, run, memberships=None):
        memberships = memberships or ["target_discussion", "adjacent_only", "NONE"][:len(run["documents"])]
        revision = 0
        for doc, membership in zip(run["documents"], memberships):
            view = self.adapter.save(WATCH_ID, run["run_id"], doc["id"], self.review(run, doc, membership), revision)
            revision = view["revision"]
        return view

    def test_no_auto_review_or_release_and_read_no_network(self):
        run = self.capture()
        with patch.object(daily, "collect", side_effect=AssertionError("network forbidden")):
            view = self.adapter.view(WATCH_ID, run["run_id"])
            doc = self.adapter.document(WATCH_ID, run["run_id"], run["documents"][0]["id"])
        self.assertEqual(view["revision"], 0)
        self.assertEqual(view["reviews"], {})
        self.assertIsNone(view["calculation"]["value"])
        self.assertEqual(len(view["documents"]), 3)
        self.assertIsNone(doc["review"])
        self.assertFalse(self.adapter._directory(run["run_id"]).exists())
        with self.assertRaisesRegex(ValueError, "尚不能发布"):
            self.adapter.release(WATCH_ID, run["run_id"], 0)

    def test_complete_labels_ratio_contains_rejection_explicit_release_immutable(self):
        run = self.capture()
        original = (Path(run["private_run_dir"]) / "result.json").read_bytes()
        staged = (Path(run["private_run_dir"]) / "review_staging.json").read_bytes()
        view = self.finish(run)
        self.assertTrue(view["can_release"], [g for g in view["gates"] if not g["passed"]])
        self.assertEqual((view["calculation"]["T"], view["calculation"]["N"]), (1, 2))
        self.assertEqual(view["calculation"]["value"], .5)
        self.assertEqual(view["calculation"]["stance_counts"], {"reject": 1})
        self.assertFalse(view["released"])
        released = self.adapter.release(WATCH_ID, run["run_id"], 3)
        point = released["point"]
        self.assertEqual(point["at"], self.at)
        self.assertEqual(point["target_date"], "2026-10-15")
        self.assertEqual(point["observed_at"], "2026-10-15T21:05:00+08:00")
        self.assertEqual(point["status"], "released_valid")
        self.assertIsNone(point["B"])
        self.assertIsNone(point["A_main"])
        self.assertFalse(point["is_supporter_share"])
        self.assertEqual(point["coverage"]["unique_documents"], 3)
        for doc in run["documents"]:
            reader = self.adapter.document(WATCH_ID, run["run_id"], doc["id"])
            for quote in reader["review"]["quotes"]:
                self.assertEqual(reader["document"]["body"][quote["start"]:quote["end"]], quote["text"])
        path = self.adapter._directory(run["run_id"]) / "release.json"
        before = path.read_bytes()
        self.assertEqual(self.adapter.release(WATCH_ID, run["run_id"], 3)["point"], point)
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "冻结"):
            self.adapter.save(WATCH_ID, run["run_id"], run["documents"][0]["id"], self.review(run, run["documents"][0]), 3)
        self.assertEqual(original, (Path(run["private_run_dir"]) / "result.json").read_bytes())
        self.assertEqual(staged, (Path(run["private_run_dir"]) / "review_staging.json").read_bytes())
        self.assertFalse(json.loads(original)["eligible_daily_point"])

    def test_unknown_missing_and_N_zero_are_NA_not_success_only_ratio(self):
        run = self.capture(missing=2)
        self.adapter.save(WATCH_ID, run["run_id"], run["documents"][0]["id"], self.review(run, run["documents"][0]), 0)
        view = self.adapter.save(WATCH_ID, run["run_id"], run["documents"][2]["id"],
                                 self.review(run, run["documents"][2], "unknown", full=False, quotes=False), 1)
        self.assertIsNone(view["calculation"]["value"])
        self.assertIsNone(view["calculation"]["N"])
        self.assertEqual(view["calculation"]["known_counts"]["T"], 1)
        self.assertTrue(view["missing_records"])
        self.assertTrue(view["failures"])
        self.assertEqual(len(view["candidate_rows"]), 3)
        with self.assertRaises(ValueError):
            self.adapter.release(WATCH_ID, run["run_id"], 2)
        other = self.capture("2026-10-16", kinds=("NONE",))
        view = self.finish(other, ["NONE"])
        self.assertEqual(view["calculation"]["N"], 0)
        self.assertIsNone(view["calculation"]["value"])
        self.assertFalse(view["can_release"])

    def test_zero_target_with_positive_denominator_is_valid_zero(self):
        run = self.capture(kinds=("adjacent",))
        self.finish(run, ["adjacent_only"])
        self.assertEqual(self.adapter.release(WATCH_ID, run["run_id"], 1)["point"]["value"], 0)

    def test_exact_unicode_quote_hash_offsets_reason_and_read_gate(self):
        run = self.capture(kinds=("target",))
        doc = run["documents"][0]
        for mutation in (lambda r: r["quotes"][0].update(start=1),
                         lambda r: r["quotes"][0].update(body_hash="0" * 64),
                         lambda r: r.update(reason=" "),
                         lambda r: r.update(body_hash="0" * 64),
                         lambda r: r.update(reviewed_at=self.at)):
            review = self.review(run, doc)
            mutation(review)
            with self.assertRaises(ValueError):
                self.adapter.save(WATCH_ID, run["run_id"], doc["id"], review, 0)
        review = self.review(run, doc, full=False, quotes=False)
        view = self.adapter.save(WATCH_ID, run["run_id"], doc["id"], review, 0)
        self.assertFalse(view["can_release"])
        review = self.review(run, doc)
        text = "条件是资料整理任务。"
        start = doc["body_text"].index(text)
        review["quotes"] = [{"text": text, "start": start, "end": start + len(text), "body_hash": doc["body_hash"]}]
        view = self.adapter.save(WATCH_ID, run["run_id"], doc["id"], review, 1)
        self.assertTrue(view["can_release"])

    def test_diagnostic_complete_reviews_never_publish(self):
        run = self.capture(off_target=True)
        view = self.finish(run)
        self.assertFalse(view["can_release"])
        self.assertIsNone(view["calculation"]["value"])
        self.assertTrue(any(g["key"] == "timing" and not g["passed"] for g in view["gates"]))
        with self.assertRaises(ValueError):
            self.adapter.release(WATCH_ID, run["run_id"], 3)

    def test_partial_prefix_or_missing_time_cannot_be_published(self):
        for date, change in (("2026-10-15", {"prefix_fail": True}), ("2026-10-16", {"bad_date": True})):
            run = self.capture(date, **change)
            view = self.finish(run)
            self.assertFalse(view["can_release"])
            self.assertIsNone(view["metric"]["value"])

    def test_definition_change_preserves_released_history_but_excludes_current_curve(self):
        run = self.capture()
        self.finish(run)
        point = self.adapter.release(WATCH_ID, run["run_id"], 3)["point"]
        self.tracking.changed = True
        view = self.adapter.view(WATCH_ID, run["run_id"])
        self.assertEqual(view["point"], point)
        self.assertFalse(view["current_scope_eligible"])
        summary = self.baseline._summary(run)
        series = self.adapter.series(WATCH_ID, [summary])
        self.assertEqual(series["point_count"], 0)
        self.assertFalse(series["review_errors"])
        self.assertTrue(series["series_gaps"])
        other = self.capture("2026-10-16")
        self.finish(other)
        with self.assertRaisesRegex(ValueError, "冻结命题"):
            self.adapter.release(WATCH_ID, other["run_id"], 3)

    def test_stale_revision_concurrent_edits_no_overwrite(self):
        run = self.capture(kinds=("target",))
        doc = run["documents"][0]
        results = []
        def save():
            try:
                results.append(self.adapter.save(WATCH_ID, run["run_id"], doc["id"], self.review(run, doc), 0)["revision"])
            except ValueError:
                results.append("conflict")
        threads = [threading.Thread(target=save) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertCountEqual(results, [1, "conflict"])
        self.assertEqual(len(list(self.adapter._directory(run["run_id"]).glob("[0-9]*.json"))), 1)

    def test_series_availability_axis_three_days_and_gap_no_baseline_splice(self):
        runs = []
        for date in ("2026-10-15", "2026-10-16", "2026-10-18"):
            run = self.capture(date)
            self.at = date + "T22:05:00+08:00"
            self.finish(run)
            self.adapter.release(WATCH_ID, run["run_id"], 3)
            runs.append(self.baseline._summary(run))
        self.at = "2026-10-19T10:00:00+08:00"
        series = self.adapter.series(WATCH_ID, runs)
        self.assertEqual(series["point_count"], 3)
        self.assertEqual([p["break_before"] for p in series["points"]], [True, False, True])
        self.assertEqual(series["points"][1]["at"], "2026-10-16T22:05:00+08:00")
        self.assertIn("target_dates_not_consecutive", series["points"][2]["break_reasons"])
        self.assertTrue(series["readiness"]["retrospective_baseline_excluded"])
        self.assertFalse(series["readiness"]["prediction_enabled"])

    def test_integrity_failures_are_explicit_not_empty_valid_points(self):
        run = self.capture()
        self.finish(run)
        self.adapter.release(WATCH_ID, run["run_id"], 3)
        path = self.adapter._directory(run["run_id"]) / "000001.json"
        value = json.loads(path.read_text(encoding="utf8"))
        value["review"]["membership"] = "NONE"
        path.write_text(json.dumps(value), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "指纹"):
            self.adapter.view(WATCH_ID, run["run_id"])
        series = self.adapter.series(WATCH_ID, [self.baseline._summary(run)])
        self.assertEqual(series["point_count"], 0)
        self.assertEqual(series["review_errors"][0]["status"], "review_integrity_check_failed")

    def test_path_wrong_topic_or_unbound_repaired_baseline_cannot_review(self):
        for run_id in ("../config", "ai-labor-expanded-20261015-01", "ai-labor-repair-20261015-01"):
            with self.assertRaises(ValueError):
                self.adapter.view(WATCH_ID, run_id)
        run = self.capture()
        with self.assertRaises(ValueError):
            self.adapter.view("topic-other", run["run_id"])
        with self.assertRaises(ValueError):
            self.adapter.document(WATCH_ID, run["run_id"], "../../config")
        view = self.adapter.view(WATCH_ID, run["run_id"])
        encoded = json.dumps(view, ensure_ascii=False)
        for private in ("private_run_dir", "private_response_file", '"raw_row":', ".private-social", "body_text"):
            self.assertNotIn(private, encoded)

    def test_clock_cannot_backdate_review_or_label_release(self):
        run = self.capture()
        self.at = "2026-10-15T20:00:00+08:00"
        with self.assertRaisesRegex(ValueError, "时钟"):
            self.adapter.save(WATCH_ID, run["run_id"], run["documents"][0]["id"], self.review(run, run["documents"][0]), 0)
        self.at = "2026-10-16T10:00:00+08:00"
        self.finish(run)
        self.at = "2026-10-15T22:00:00+08:00"
        with self.assertRaises(ValueError):
            self.adapter.release(WATCH_ID, run["run_id"], 3)

    def test_resealed_publication_inconsistent_fields_still_rejected(self):
        run = self.capture()
        self.finish(run)
        self.adapter.release(WATCH_ID, run["run_id"], 3)
        path = self.adapter._directory(run["run_id"]) / "release.json"
        original = json.loads(path.read_text(encoding="utf8"))
        for field, value in (("status", "fake"), ("eligible_daily_point", False), ("A_snapshot", .25),
                             ("contract_sha256", "0" * 64), ("observed_at", "2026-10-14T20:00:00+08:00"),
                             ("label_release_at", "2026-10-14T20:00:00+08:00"),
                             ("adjacent", 100), ("domain_out", 100), ("stance_counts", {"support": 999}),
                             ("target_document_ids", ["em:not-in-this-run"]), ("coverage", {"body_captured": 999}),
                             ("scope", "entire_market"), ("is_supporter_share", True),
                             ("is_realized_layoff_rate", True), ("A_main", .5), ("B", .5), ("R", .5),
                             ("ETF_correlation", .9), ("forecast_probability", .9),
                             ("measurement_definition_sha256", "0" * 64), ("point_id", "wrong-point"),
                             ("publisher_verified", True), ("independent_human_gold", True),
                             ("body_complete", True), ("images_ignored", False),
                             ("evidence_route", "/wrong/reader"), ("revision", 99),
                             ("undeclared_extra_field", "not-a-part-of-the-frozen-point")):
            changed = deepcopy(original)
            changed["point"][field] = value
            changed.pop("record_sha256")
            path.write_bytes(serialized(module._seal(changed)))
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.adapter.view(WATCH_ID, run["run_id"])
        path.write_bytes(serialized(original))
        self.assertTrue(self.adapter.view(WATCH_ID, run["run_id"])["released"])

    def test_daily_summary_includes_review_state_and_points_without_old_baseline(self):
        run = self.capture(kinds=("target",))
        self.finish(run, ["target_discussion"])
        self.adapter.release(WATCH_ID, run["run_id"], 1)
        state = self.baseline._daily()
        self.assertEqual(state["point_count"], 1)
        self.assertEqual(state["points"][0]["run_id"], run["run_id"])
        self.assertTrue(state["runs"][0]["review"]["released"])
        self.assertEqual(state["series_gaps"], [])
        self.assertEqual(state["history_errors"], [])

    def test_future_release_is_not_visible_after_clock_rollback(self):
        run = self.capture(kinds=("target",))
        self.at = "2026-10-16T10:00:00+08:00"
        self.finish(run, ["target_discussion"])
        self.at = "2026-10-18T10:00:00+08:00"
        self.adapter.release(WATCH_ID, run["run_id"], 1)
        path = self.adapter._directory(run["run_id"]) / "release.json"
        original = path.read_bytes()
        self.at = "2026-10-17T10:00:00+08:00"
        with self.assertRaisesRegex(ValueError, "当前时间"):
            self.adapter.view(WATCH_ID, run["run_id"])
        state = self.adapter.series(WATCH_ID, [self.baseline._summary(run)])
        self.assertEqual(state["point_count"], 0)
        self.assertTrue(state["review_errors"])
        self.assertEqual(path.read_bytes(), original)
        self.at = "2026-10-18T10:00:01+08:00"
        self.assertTrue(self.adapter.view(WATCH_ID, run["run_id"])["released"])

    def test_trusted_codex_review_roundtrip_mixed_chain_keeps_true_provenance(self):
        run = self.capture(kinds=("target", "adjacent"))
        doc = run["documents"][0]
        basis = sha256(b"separately retained Codex saved-text adjudication").hexdigest()
        view = self.adapter.save_codex_review(WATCH_ID, run["run_id"], doc["id"], self.review(run, doc), 0,
                                              review_basis_sha256=basis)
        self.assertEqual(view["reviews"][doc["id"]]["reviewer_kind"], "codex_saved_text_review")
        self.assertEqual(view["reviews"][doc["id"]]["review_basis_sha256"], basis)
        other = run["documents"][1]
        view = self.adapter.save(WATCH_ID, run["run_id"], other["id"], self.review(run, other, "adjacent_only"), 1)
        self.assertEqual(view["review_provenance"]["reviewer_kind_counts"],
                         {"codex_saved_text_review": 1, "local_user": 1})
        self.assertEqual(view["review_provenance"]["codex_review_basis_sha256"], [basis])
        self.assertFalse(view["review_provenance"]["independent_human_gold"])
        fresh = AILaborBaseline(self.root, self.tracking, clock=lambda: self.at).daily_review
        reader = fresh.document(WATCH_ID, run["run_id"], doc["id"])
        self.assertEqual(reader["review"], view["reviews"][doc["id"]])
        published = fresh.release(WATCH_ID, run["run_id"], 2)
        self.assertEqual(published["point"]["value"], .5)
        self.assertFalse(published["point"]["independent_human_gold"])
        self.assertEqual(fresh.view(WATCH_ID, run["run_id"])["point"], published["point"])
        record = json.loads((fresh._directory(run["run_id"]) / "000001.json").read_text(encoding="utf8"))
        self.assertEqual(record["reviewer_kind"], record["review"]["reviewer_kind"])
        self.assertEqual(record["review_basis_sha256"], record["review"]["review_basis_sha256"])

    def test_codex_diagnostic_stays_NA_and_invalid_basis_never_saves(self):
        run = self.capture(kinds=("target",), off_target=True)
        doc = run["documents"][0]
        for basis in (None, "", "0" * 63, "G" * 64, 12):
            with self.subTest(basis=basis), self.assertRaisesRegex(ValueError, "依据指纹"):
                self.adapter.save_codex_review(WATCH_ID, run["run_id"], doc["id"], self.review(run, doc), 0,
                                               review_basis_sha256=basis)
        self.assertFalse(self.adapter._directory(run["run_id"]).exists())
        view = self.adapter.save_codex_review(WATCH_ID, run["run_id"], doc["id"], self.review(run, doc), 0,
                                              review_basis_sha256="a" * 64)
        self.assertEqual((view["calculation"]["T"], view["calculation"]["N"]), (1, 1))
        self.assertIsNone(view["calculation"]["value"])
        self.assertFalse(view["can_release"])
        with self.assertRaisesRegex(ValueError, "21:00"):
            self.adapter.release(WATCH_ID, run["run_id"], 1)

    def test_resealed_reviewer_kind_or_basis_mismatch_is_rejected(self):
        run = self.capture(kinds=("target",))
        doc = run["documents"][0]
        self.adapter.save_codex_review(WATCH_ID, run["run_id"], doc["id"], self.review(run, doc), 0,
                                       review_basis_sha256="a" * 64)
        path = self.adapter._directory(run["run_id"]) / "000001.json"
        original = json.loads(path.read_text(encoding="utf8"))
        mutations = (
            lambda value: value.update(reviewer_kind="local_user"),
            lambda value: value["review"].update(reviewer_kind="local_user"),
            lambda value: value.update(reviewer_kind="unrecognized_reviewer"),
            lambda value: value.update(review_basis_sha256="b" * 64),
            lambda value: value["review"].update(review_basis_sha256="b" * 64),
            lambda value: value.pop("review_basis_sha256"),
            lambda value: value["review"].pop("review_basis_sha256"),
            lambda value: value.update(review_basis_sha256="invalid"),
            lambda value: value["review"].pop("reviewer_kind"),
        )
        for index, mutate in enumerate(mutations):
            value = deepcopy(original)
            value.pop("record_sha256")
            mutate(value)
            path.write_bytes(serialized(module._seal(value)))
            with self.subTest(mutation=index), self.assertRaises(ValueError):
                self.adapter.view(WATCH_ID, run["run_id"])
        path.write_bytes(serialized(original))
        self.assertEqual(self.adapter.view(WATCH_ID, run["run_id"])["revision"], 1)

    def test_public_save_api_cannot_select_or_inject_reviewer_provenance(self):
        run = self.capture(kinds=("target",))
        doc = run["documents"][0]
        for injected in ({"reviewer_kind": "codex_saved_text_review"}, {"review_basis_sha256": "a" * 64}):
            with self.subTest(injected=injected), self.assertRaisesRegex(ValueError, "不允许修改"):
                self.adapter.save(WATCH_ID, run["run_id"], doc["id"], {**self.review(run, doc), **injected}, 0)
        with self.assertRaises(TypeError):
            self.adapter.save(WATCH_ID, run["run_id"], doc["id"], self.review(run, doc), 0,
                              reviewer_kind="codex_saved_text_review")
        with self.assertRaises(TypeError):
            self.adapter.save(WATCH_ID, run["run_id"], doc["id"], self.review(run, doc), 0,
                              review_basis_sha256="a" * 64)
        self.assertEqual(self.adapter.view(WATCH_ID, run["run_id"])["revision"], 0)


if __name__ == "__main__":
    unittest.main()
