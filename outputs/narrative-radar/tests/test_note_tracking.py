from copy import deepcopy
from hashlib import sha256
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.product.narrative_tracking import NarrativeTracking
from tests.test_narrative_tracking import Product, Monitor, Onboarding, Research, Registry, doc, WHEN


def origin(kind="user_idea"):
    body = "💡AI辅助研发可以降低重复任务的人力投入，但不一定导致净裁员。"
    quote = body[1:]
    kinds = {"user_idea": "idea", "user_pasted_unverified": "pasted_excerpt",
             "saved_text_exact": "saved_excerpt", "user_hearing_paraphrase": "podcast_note"}
    note = {"id": "note-" + "a" * 24, "kind": kinds[kind], "text": body, "comment": "先观察条件",
            "created_at": "2026-10-14T16:00:00+08:00", "note_hash": sha256(body.encode()).hexdigest(),
            "source": None, "source_start": None, "source_end": None, "playback_seconds": None,
            "quote_kind": kind, "market_denominator_eligible": False}
    if kind in {"saved_text_exact", "user_hearing_paraphrase"}:
        source_body = "已存来源开头。" + body + "来源结尾。"
        note["source"] = {"title": "隔离保存来源", "url": "https://example.org/article", "source_name": "隔离测试信源",
                          "published_at": "2026-10-13T10:00:00+08:00", "captured_at": "2026-10-13T16:00:00+08:00",
                          "available_at": "2026-10-13T16:00:00+08:00", "body_hash": sha256(source_body.encode()).hexdigest(),
                          "body_kind": "podcast_show_notes" if kind == "user_hearing_paraphrase" else "saved_text",
                          "feed_kind": "podcast" if kind == "user_hearing_paraphrase" else "",
                          "selection": {"kind": "subscription", "id": "item-"+"a"*24, "version_id": "version-"+"b"*24}}
        if kind == "saved_text_exact":
            note.update(source_start=len("已存来源开头。"), source_end=len("已存来源开头。")+len(body))
        else:
            note["playback_seconds"] = 125.5
    candidate = {"title": "AI研发与人力需求", "proposition": "AI辅助研发可能降低重复任务的人力投入，净裁员未确定。",
                 "cause": "AI辅助研发", "effect": "重复任务的人力投入下降", "condition": "限于重复任务",
                 "horizon": "未来，期限未明", "stance": "conditional",
                 "attribution": {"user_idea": "用户构想", "user_hearing_paraphrase": "用户听后转述"}.get(kind, "未注明"),
                 "term_groups": [["AI", "人工智能"], ["研发", "人力"]], "quote": quote, "start": 1, "end": len(body)}
    extraction = {"id": "extract-" + "b" * 24, "note_id": note["id"], "note_hash": note["note_hash"],
                  "candidates": [candidate], "limitations": ["不是裁员事实"], "created_at": "2026-10-14T16:01:00+08:00",
                  "report_ref": None, "semantic_status": "model_candidate_pending_user_confirmation", "human_gold": False}
    values = {k: candidate[k] for k in ("title", "proposition", "cause", "effect", "term_groups")}
    values.update(symbols=["159995.SZ"], reason="观察研发工具与芯片需求，暴露待核")
    return values, note, extraction, candidate, "note-confirm-" + "c" * 24


class NoteTrackingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = NarrativeTracking(self.tmp.name, Product([doc(body="AI辅助研发可能降低人力投入，但净就业影响仍未确定。")]), Onboarding(), Monitor(), Research(), Registry(), clock=lambda: WHEN)

    def tearDown(self):
        self.tmp.cleanup()

    def confirm(self, args=None):
        return self.service.create_from_note(*(args or origin()))

    def test_confirmation_is_atomic_idempotent_and_retains_edited_watch(self):
        first = self.confirm(); watch = first["watch"]
        changed = self.service.update(watch["id"], {"title": "我的新标题"}, 1)["watch"]
        second = self.confirm()
        self.assertTrue(second["already_confirmed"])
        self.assertEqual(second["watch"], changed)
        self.assertEqual(first["origin_link"]["watch_id"], watch["id"])
        with self.service.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM watches").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_links").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM definitions").fetchone()[0], 2)

    def test_mismatched_note_hash_quote_or_candidate_fails_without_watch(self):
        mutations = [lambda a: a[1].update(note_hash="0" * 64), lambda a: a[3].update(start=True),
                     lambda a: a[3].update(quote="模型编造的句子"), lambda a: a[0].update(proposition="另一个命题"),
                     lambda a: a[2].update(note_id="note-" + "d" * 24)]
        for mutate in mutations:
            args = deepcopy(origin()); mutate(args)
            with self.assertRaises(ValueError):
                self.confirm(args)
        self.assertEqual(self.service.listing()["items"], [])

    def test_seed_immediately_readable_but_not_market_origin_or_attention(self):
        with patch("subprocess.Popen") as spawned, patch("urllib.request.urlopen") as network:
            watch = self.confirm()["watch"]
            view = self.service.view(watch["id"])
            self.assertIsNone(view["scan"])
            self.assertEqual(view["spread"]["source_documents"], 0)
            self.assertEqual(view["spread"]["publication_days"], [])
            self.assertIsNone(view["earliest_observed"]["publication"])
            self.assertIsNone(view["earliest_observed"]["availability"])
            self.assertIsNone(view["historical_origin"])
            self.assertEqual(view["observational_series"]["publication_day_points"], [])
            self.assertEqual(len(view["observational_series"]["personal_note_points"]), 1)
            self.assertFalse(view["observational_series"]["market_denominator_eligible"])
            e = view["personal_seed"]
            d = self.service.document(watch["id"], e["id"])["document"]
            self.assertEqual(d["body"][d["match_passages"][0]["start"]:d["match_passages"][0]["end"]], d["match_passages"][0]["quote"])
            self.assertTrue(all(c["value"] is None and not c["ready"] for c in view["metric_readiness"]["cards"]))
            spawned.assert_not_called(); network.assert_not_called()

    def test_seed_is_watch_owned_scanned_once_and_cannot_be_independent_review(self):
        watch = self.confirm()["watch"]
        other = self.service.create(**origin()[0])["watch"]
        self.service.scan(watch["id"], 1); view = self.service.view(watch["id"])
        seed = view["personal_seed"]
        self.assertEqual(sum(e["id"] == seed["id"] for e in view["evidence"]), 1)
        self.assertEqual(seed["relation"], "user_confirmed_candidate")
        with self.assertRaisesRegex(ValueError, "独立来源"):
            self.service.review(watch["id"], view["scan"]["id"], seed["id"], "same_claim", "用户自己再次确认")
        self.service.scan(other["id"], 1)
        self.assertFalse(any(e.get("note_id") for e in self.service.view(other["id"])["evidence"]))
        with self.assertRaises(ValueError):
            self.service.document(other["id"], seed["id"])

    def test_followup_projection_separates_personal_note_and_external_document_versions(self):
        watch = self.confirm()["watch"]
        # Two saved body versions have the same explicit provider document
        # identity. They remain one external source in the history projection.
        changed = doc(body="AI研发可能减少人力投入，但净裁员仍未证实。", identity="x:123@version-edited")
        self.service.product.rows["corpus:x:123@version-edited"] = changed
        self.service.scan(watch["id"], 1)
        with self.service.db() as db:
            before = [tuple(row) for row in db.execute("SELECT id,payload,payload_hash FROM scans ORDER BY rowid")]
        view = self.service.view(watch["id"])
        entry = view["followups"]["items"][-1]
        self.assertEqual(entry["source_documents"], 2)
        self.assertEqual(entry["external_source_documents"], 1)
        self.assertEqual(entry["personal_note_documents"], 1)
        self.assertEqual(view["spread"]["source_documents"], 1)
        self.assertFalse(entry["lifecycle_estimated"])
        self.assertIsNone(entry["changes"])
        with self.service.db() as db:
            after = [tuple(row) for row in db.execute("SELECT id,payload,payload_hash FROM scans ORDER BY rowid")]
        self.assertEqual(before, after)
        self.assertNotIn("external_source_documents", json.loads(after[0][1]))

    def test_mixed_followup_repeat_scan_reports_zero_change_without_rewriting_old_scan(self):
        watch = self.confirm()["watch"]
        self.service.scan(watch["id"], 1)
        with self.service.db() as db:
            first = tuple(db.execute("SELECT id,payload,payload_hash FROM scans ORDER BY rowid LIMIT 1").fetchone())
        self.service.scan(watch["id"], 1)
        with patch("subprocess.Popen") as model, patch("urllib.request.urlopen") as network:
            view = self.service.view(watch["id"])
        histories = view["followups"]["items"]
        self.assertEqual(len(histories), 2)
        for entry in histories:
            self.assertEqual((entry["external_source_documents"], entry["personal_note_documents"], entry["source_documents"]), (1, 1, 2))
        self.assertEqual(histories[-1]["changes"]["new_observed_documents"], 0)
        self.assertEqual(histories[-1]["changes"]["changed_saved_text_documents"], 0)
        self.assertEqual(histories[-1]["changes"]["absent_from_current_input"], 0)
        self.assertTrue(histories[-1]["changes"]["scope_unchanged"])
        self.assertFalse(histories[-1]["lifecycle_estimated"])
        self.assertIsNone(view["association"]["correlation"])
        with self.service.db() as db:
            unchanged = tuple(db.execute("SELECT id,payload,payload_hash FROM scans ORDER BY rowid LIMIT 1").fetchone())
        self.assertEqual(first, unchanged)
        model.assert_not_called(); network.assert_not_called()

    def test_source_publication_and_podcast_position_are_not_note_publication(self):
        args = deepcopy(origin("user_hearing_paraphrase"))
        args[1].update(kind="podcast_note", playback_seconds=125.5,
                       source={"title": "节目", "url": "https://example.org/podcast", "source_name": "我的订阅",
                               "published_at": "2026-09-01T12:00:00+08:00", "captured_at": "2026-10-13T16:00:00+08:00",
                               "available_at": "2026-10-13T16:00:00+08:00", "feed_kind": "podcast",
                               "body_kind": "podcast_show_notes", "selection": {"kind": "subscription", "id": "saved", "version_id": "saved-version"},
                               "body_hash": sha256("隔离测试节目介绍".encode()).hexdigest()})
        watch = self.confirm(args)["watch"]; view = self.service.view(watch["id"])
        self.assertIsNone(view["personal_seed"]["published_at"])
        self.assertEqual(view["personal_seed"]["source_published_at"], "2026-09-01T12:00:00+08:00")
        self.assertEqual(view["personal_seed"]["playback_seconds"], 125.5)
        self.assertEqual(view["timeline"]["publication_events"], [])
        self.assertEqual(view["timeline"]["availability_events"][0]["kind"], "personal_note_created")

    def test_personal_seed_link_is_immutable_and_tamper_is_rejected(self):
        watch = self.confirm()["watch"]
        with self.assertRaises(sqlite3.IntegrityError):
            with self.service.db() as db:
                db.execute("DELETE FROM note_links")
        with self.service.db() as db:
            db.execute("DROP TRIGGER note_links_no_update")
            db.execute("UPDATE note_links SET payload_hash=?", ("0" * 64,))
        with self.assertRaisesRegex(ValueError, "哈希变化"):
            self.service.view(watch["id"])

    def test_reviewed_source_series_deduplicates_versions_excludes_seed_and_missing_days(self):
        watch = self.confirm()["watch"]; self.service.scan(watch["id"], 1)
        view = self.service.view(watch["id"])
        source = next(e for e in view["evidence"] if not e.get("note_id"))
        self.service.review(watch["id"], view["scan"]["id"], source["id"], "counterargument", "原文说明净影响不确定")
        view = self.service.view(watch["id"])
        points = view["observational_series"]["publication_day_points"]
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0]["source_documents"], 1)
        self.assertEqual(points[0]["reviewed_explanation_documents"], 1)
        self.assertEqual(points[0]["counterargument_documents"], 1)
        self.assertNotEqual(points[0]["day"], "2026-10-14")
        self.assertEqual(view["etf_alignment"]["modes"]["daily"]["observation_points"], points)
        self.assertEqual(view["etf_alignment"]["modes"]["intraday"]["observation_points"], [])
        self.assertIsNone(view["formal_metrics"]["A"])
        self.assertIsNone(view["association"]["correlation"])

    def test_future_note_record_and_changed_confirmation_payload_are_rejected(self):
        future = deepcopy(origin()); future[1]["created_at"] = "2026-10-15T16:00:00+08:00"
        with self.assertRaisesRegex(ValueError, "未来"):
            self.confirm(future)
        self.confirm(); changed = deepcopy(origin()); changed[0]["reason"] = "修改确认理由"
        with self.assertRaisesRegex(ValueError, "确认内容变化"):
            self.confirm(changed)

    def test_attach_multiple_notes_preserves_definition_and_origin_versions(self):
        watch = self.confirm()["watch"]
        before = self.service.get_watch(watch["id"])
        for identity in ("d", "e"):
            args = deepcopy(origin()); args[1]["id"] = "note-" + identity * 24
            args[2].update(id="extract-" + identity * 24, note_id=args[1]["id"])
            result = self.service.attach_from_note(*args, watch["id"], 1)
            self.assertEqual(result["watch"], before)
        view = self.service.view(watch["id"])
        self.assertEqual(len(view["personal_seeds"]), 3)
        self.assertEqual(len(view["observational_series"]["personal_note_points"]), 3)
        self.assertEqual(view["spread"]["source_documents"], 0)
        self.assertEqual([s["relation"] for s in view["personal_seeds"]].count("user_suggested_related_candidate"), 2)
        with self.service.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM definitions").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_links").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_attachments").fetchone()[0], 2)
        self.service.update(watch["id"], {"proposition": "改变后的命题"}, 1)
        changed = self.service.view(watch["id"])
        self.assertTrue(all(s["relation"] == "origin_for_previous_definition" for s in changed["personal_seeds"]))
        self.assertTrue(all(s["origin_definition_revision"] == 1 for s in changed["personal_seeds"]))

    def test_attach_revision_guard_other_watch_idempotency_and_immutable_row(self):
        watch = self.service.create(**origin()[0])["watch"]
        args = deepcopy(origin())
        with self.assertRaisesRegex(ValueError, "准确的目标定义版本"):
            self.service.attach_from_note(*args, watch["id"], 0)
        with self.assertRaisesRegex(ValueError, "定义已变化"):
            self.service.attach_from_note(*args, watch["id"], 2)
        result = self.service.attach_from_note(*args, watch["id"], 1)
        repeat = self.service.attach_from_note(*args, watch["id"], 1)
        self.assertTrue(repeat["already_confirmed"])
        self.assertEqual(result["watch"]["revision"], 1)
        other = self.service.create(**origin()[0])["watch"]
        with self.assertRaisesRegex(ValueError, "目标或内容变化"):
            self.service.attach_from_note(*args, other["id"], 1)
        with self.assertRaises(ValueError):
            self.service.attach_from_note(*args, "narrative-" + "f" * 16, 1)
        with self.assertRaises(sqlite3.IntegrityError):
            with self.service.db() as db:
                db.execute("DELETE FROM note_attachments")
        view = self.service.view(watch["id"])
        self.service.scan(watch["id"], 1)
        scanned = self.service.view(watch["id"])
        self.assertEqual(len(scanned["personal_seeds"]), 1)
        self.assertEqual(scanned["personal_seed"]["id"], view["personal_seed"]["id"])
        self.assertEqual(sum(e.get("note_id") is not None for e in scanned["evidence"]), 1)

    def test_attach_has_64_note_bound_and_existing_repeat_still_resolves(self):
        watch = self.service.create(**origin()[0])["watch"]
        for index in range(64):
            args = deepcopy(origin()); args[1]["id"] = "note-" + format(index, "024x")
            args[2].update(id="extract-" + format(index, "024x"), note_id=args[1]["id"])
            self.service.attach_from_note(*args, watch["id"], 1)
        self.assertTrue(self.service.attach_from_note(*args, watch["id"], 1)["already_confirmed"])
        extra = deepcopy(origin()); extra[1]["id"] = "note-" + "f" * 24
        extra[2].update(id="extract-" + "f" * 24, note_id=extra[1]["id"])
        with self.assertRaisesRegex(ValueError, "最多关联64"):
            self.service.attach_from_note(*extra, watch["id"], 1)
        self.assertEqual(len(self.service.view(watch["id"])["personal_seeds"]), 64)


if __name__ == "__main__":
    unittest.main()
