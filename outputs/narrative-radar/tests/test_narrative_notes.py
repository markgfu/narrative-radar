from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend.product.narrative_notes import ANSWER_SCHEMA, NarrativeNotes, digest

WHEN = "2026-10-14T20:00:00+08:00"
BODY = "开头😀。AI可能替代部分工作，但就业净影响仍未知。结束。"
SELECT = {"kind": "evidence", "document_id": "corpus:em:123"}
PODCAST = {"kind": "subscription", "item_id": "item-123", "version_id": "v1"}


class Tracking:
    def __init__(self):
        self.calls, self.watches = [], {}
        self.fail = False
    def create_from_note(self, values, note, extraction, candidate, key):
        if self.fail:
            raise ValueError("atomic tracking test failure")
        self.calls.append((values, note, extraction, candidate, key))
        if key not in self.watches:
            self.watches[key] = {"id": "topic-" + sha256(key.encode()).hexdigest()[:24], **values, "revision": 1}
        return {"watch": self.watches[key]}
    def get_watch(self, identifier):
        return next(w for w in self.watches.values() if w["id"] == identifier)
    def attach_from_note(self, values, note, extraction, candidate, key, watch_id, expected_revision):
        watch = self.get_watch(watch_id)
        if self.fail or watch["revision"] != expected_revision:
            raise ValueError("atomic attachment test failure or stale revision")
        self.calls.append((values, note, extraction, candidate, key, watch_id, expected_revision))
        return {"watch": deepcopy(watch)}


class NarrativeNotesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tracking = Tracking()
        self.source = {"body": BODY, "body_hash": digest(BODY), "title": "AI与工作",
                       "url": "https://example.com/article/123", "source_name": "已保存信源",
                       "published_at": None, "captured_at": WHEN, "body_kind": "saved_text",
                       "selection": SELECT}
        self.resolver_calls = []
        def resolver(selection):
            self.resolver_calls.append(deepcopy(selection))
            return deepcopy(self.source)
        self.notes = NarrativeNotes(self.tmp.name, resolver, self.tracking, clock=lambda: WHEN)
    def tearDown(self):
        self.tmp.cleanup()
    def create(self, kind="idea", **changes):
        fields = {"kind": kind, "text": "AI可能替代部分工作，但就业净影响仍未知。", "comment": "关注芯片板块，关联待核。",
                  "selection": None, "source_start": None, "source_end": None, "playback_seconds": None}
        fields.update(changes)
        return self.notes.create(**fields)["note"]
    def answer(self, note, **candidate_changes):
        candidate = {"title": "AI与部分岗位替代", "proposition": "AI可能替代部分工作，但就业净影响仍未知。",
                     "cause": "AI使用", "effect": "部分工作被替代", "condition": "", "horizon": "",
                     "stance": "conditional", "attribution": {"idea": "用户构想", "podcast_note": "用户听后转述"}.get(note["kind"], "未注明"),
                     "term_groups": [["AI", "人工智能"], ["工作", "就业"]],
                     "quote": note["text"], "start": 0, "end": len(note["text"])}
        candidate.update(candidate_changes)
        return {"note_id": note["id"], "note_hash": note["note_hash"], "candidates": [candidate], "limitations": ["个人构想或片段不能衡量市场叙事强弱。"]}
    def extracted(self, note=None):
        note = note or self.create()
        extraction = self.notes.add_extraction(note["id"], self.answer(note), "note-run-test")["extraction"]
        return note, extraction

    def test_create_and_read_are_local_and_do_not_seed_examples(self):
        with patch("subprocess.Popen") as model, patch("urllib.request.urlopen") as network:
            self.assertEqual(self.notes.list(), {"items": [], "count": 0})
            note = self.create()
            self.assertEqual(self.notes.get(note["id"])["note"], note)
            self.assertFalse(note["market_denominator_eligible"])
            self.assertIsNone(note["source"])
            self.assertEqual(note["quote_kind"], "user_idea")
            self.assertEqual(self.resolver_calls, [])
            model.assert_not_called(); network.assert_not_called()

    def test_hash_and_quote_offsets_preserve_unicode_and_whitespace(self):
        value = "  😀AI会替代工作。\n "
        note = self.create(text=value)
        self.assertEqual(note["text"], value)
        self.assertEqual(note["note_hash"], sha256(value.encode("utf8")).hexdigest())
        start, end = 2, len(value) - 2
        extraction = self.notes.add_extraction(note["id"], self.answer(note, quote=value[start:end], start=start, end=end))["extraction"]
        self.assertEqual(extraction["candidates"][0]["quote"], value[start:end])
        self.assertFalse(extraction["human_gold"])
        self.assertEqual(extraction["semantic_status"], "model_candidate_pending_user_confirmation")

    def test_saved_excerpt_requires_canonical_exact_source_span(self):
        start, end = BODY.index("AI"), BODY.index("结束")
        note = self.create("saved_excerpt", text=BODY[start:end], selection=SELECT, source_start=start, source_end=end)
        self.assertEqual(note["source"]["body_hash"], digest(BODY))
        self.assertEqual(note["source_start"], start)
        self.assertEqual(note["quote_kind"], "saved_text_exact")
        self.assertNotIn("body", note["source"])
        self.assertIsNone(note["source"]["published_at"])
        self.source["body"] = "后来改变的正文"
        self.source["body_hash"] = digest(self.source["body"])
        self.assertEqual(self.notes.get(note["id"])["note"]["text"], BODY[start:end])

    def test_original_calendar_day_is_preserved_without_midnight_timestamp(self):
        self.source.update(published_at=None, published_date="2026-09-22", time_precision="day",
                           available_at="2026-10-14T19:00:00+08:00", edited_at="2026-09-25T10:00:00+08:00")
        note = self.create("saved_excerpt", text=BODY, selection=SELECT, source_start=0, source_end=len(BODY))
        self.assertIsNone(note["source"]["published_at"])
        self.assertEqual(note["source"]["published_date"], "2026-09-22")
        self.assertEqual(note["source"]["time_precision"], "day")
        self.assertEqual(note["source"]["available_at"], "2026-10-14T19:00:00+08:00")
        self.assertEqual(note["source"]["edited_at"], "2026-09-25T10:00:00+08:00")
        self.assertEqual(self.notes.get(note["id"])["note"]["source"], note["source"])

    def test_invalid_calendar_dates_precision_and_naive_edit_times_stay_unknown(self):
        for day in ("2026-02-30", "2026-9-22", "2026-09-22T00:00:00", "tomorrow"):
            self.source.update(published_date=day, time_precision="inferred_exact", edited_at="2026-09-25T10:00:00")
            note = self.create("saved_excerpt", text=BODY, selection=SELECT, source_start=0, source_end=len(BODY))
            self.assertIsNone(note["source"]["published_date"])
            self.assertIsNone(note["source"]["time_precision"])
            self.assertIsNone(note["source"]["edited_at"])

    def test_source_future_availability_cannot_be_backdated_to_note_creation(self):
        for key in ("captured_at", "available_at"):
            self.source.update(captured_at=WHEN, available_at=None)
            self.source[key] = "2026-10-15T00:00:00+08:00"
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.create("saved_excerpt", text=BODY, selection=SELECT, source_start=0, source_end=len(BODY))
        self.assertEqual(self.notes.list()["count"], 0)

    def test_source_edit_date_is_distinct_and_conflict_is_flagged_not_rewritten(self):
        self.source.update(published_at="2026-09-22T12:00:00+08:00", edited_at="2026-10-15T10:00:00+08:00")
        note = self.create("saved_excerpt", text=BODY, selection=SELECT, source_start=0, source_end=len(BODY))
        self.assertEqual(note["source"]["published_at"], "2026-09-22T12:00:00+08:00")
        self.assertEqual(note["source"]["edited_at"], "2026-10-15T10:00:00+08:00")
        self.assertEqual(note["source"]["chronology_status"], "edit_after_capture")

    def test_saved_excerpt_rejects_shifted_fabricated_bool_and_utf16_offsets(self):
        start, end = BODY.index("AI"), len(BODY)
        for changes in ({"source_start": start+1}, {"source_end": end+1}, {"source_start": True},
                        {"source_end": 0}, {"text": "并不是信源正文"}, {"playback_seconds": 0}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.create("saved_excerpt", **{"text": BODY[start:end], "selection": SELECT, "source_start": start, "source_end": end, **changes})
        self.assertEqual(self.notes.list()["count"], 0)

    def test_source_hash_identity_and_secret_selection_fail_closed(self):
        for changes in ({"body_hash": "0"*64}, {"selection": None}, {"selection": {"kind": "evidence", "cookie": "private-test"}}):
            self.source.update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.create("saved_excerpt", text=BODY, selection=SELECT, source_start=0, source_end=len(BODY))
            self.source.update(body_hash=digest(BODY), selection=SELECT)

    def test_pasted_text_cannot_become_verified_saved_text(self):
        note = self.create("pasted_excerpt")
        self.assertEqual(note["quote_kind"], "user_pasted_unverified")
        self.assertIsNone(note["source"])
        with self.assertRaises(ValueError): self.create("pasted_excerpt", selection=SELECT)
        with self.assertRaises(ValueError): self.create("idea", source_start=0)

    def test_podcast_note_is_paraphrase_and_exact_subscription_version_position(self):
        self.source.update(selection=PODCAST, feed_kind="podcast", body_kind="feed_description")
        note = self.create("podcast_note", selection=PODCAST, playback_seconds=123.5)
        self.assertEqual(note["playback_seconds"], 123.5)
        self.assertEqual(note["quote_kind"], "user_hearing_paraphrase")
        self.assertEqual(note["source"]["selection"]["version_id"], "v1")
        with self.assertRaises(ValueError): self.notes.add_extraction(note["id"], self.answer(note, attribution="已核验播客转录"))

    def test_podcast_position_never_accepts_unknown_infinite_bool_or_newsletter(self):
        self.source.update(selection=PODCAST, feed_kind="podcast")
        for position in (None, -1, True, float("inf"), float("nan"), 604801):
            with self.subTest(position=str(position)), self.assertRaises(ValueError):
                self.create("podcast_note", selection=PODCAST, playback_seconds=position)
        self.source["feed_kind"] = "newsletter"
        with self.assertRaises(ValueError): self.create("podcast_note", selection=PODCAST, playback_seconds=0)

    def test_text_bounds_control_characters_and_clock_timezone(self):
        for changes in ({"text": " "}, {"text": "x"*6001}, {"text": "秘密\x00"}, {"comment": "x"*2001}, {"kind": []}):
            with self.subTest(changes=str(changes)[:40]), self.assertRaises(ValueError): self.create(**changes)
        self.notes.clock = lambda: "2026-10-14T20:00:00"
        with self.assertRaises(ValueError): self.create()
        self.assertEqual(self.notes.list()["count"], 0)

    def test_extra_unknown_model_fields_and_cross_note_hash_are_rejected(self):
        note = self.create()
        variants = []
        answer = self.answer(note); answer["metric_eligible"] = True; variants.append(answer)
        answer = self.answer(note); answer["note_hash"] = "0"*64; variants.append(answer)
        answer = self.answer(note); answer["note_id"] = "note-"+"0"*24; variants.append(answer)
        answer = self.answer(note); answer["candidates"][0]["human_gold"] = True; variants.append(answer)
        for answer in variants:
            with self.assertRaises(ValueError): self.notes.add_extraction(note["id"], answer)
        self.assertEqual(self.notes.get(note["id"])["extractions"], [])

    def test_quote_validation_rejects_fabrication_notation_and_other_note_comment(self):
        note = self.create(comment="AI必然导致大规模裁员。")
        for changes in ({"quote": "AI必然导致大规模裁员。"}, {"start": True}, {"end": len(note["text"])+1},
                        {"start": 2}, {"start": -1}, {"end": 0}, {"quote": "…"+note["text"]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError): self.notes.add_extraction(note["id"], self.answer(note, **changes))

    def test_attribution_cannot_manufacture_author_or_upgrade_personal_idea(self):
        note = self.create()
        with self.assertRaises(ValueError): self.notes.add_extraction(note["id"], self.answer(note, attribution="未注明"))
        pasted = self.create("pasted_excerpt", text="研究者张三认为，AI可能替代部分工作。")
        self.notes.add_extraction(pasted["id"], self.answer(pasted, attribution="张三"))
        with self.assertRaises(ValueError): self.notes.add_extraction(pasted["id"], self.answer(pasted, attribution="李四"))
        with self.assertRaises(ValueError): self.notes.add_extraction(pasted["id"], self.answer(pasted, attribution="用户听后转述"))

    def test_candidate_terms_stance_fields_and_count_are_bounded(self):
        note = self.create()
        for changes in ({"term_groups": []}, {"term_groups": [["AI", "ai"]]}, {"term_groups": [["https://example.com"]]},
                        {"term_groups": [["AI\n就业"]]}, {"stance": []}, {"stance": "optimistic"}, {"cause": ""}, {"effect": ""}, {"condition": "x"*501}):
            with self.subTest(changes=str(changes)[:80]), self.assertRaises(ValueError): self.notes.add_extraction(note["id"], self.answer(note, **changes))
        answer = self.answer(note); answer["candidates"] *= 4
        with self.assertRaises(ValueError): self.notes.add_extraction(note["id"], answer)
        answer = self.answer(note); answer["candidates"] *= 2
        with self.assertRaises(ValueError): self.notes.add_extraction(note["id"], answer)

    def test_no_candidate_is_valid_for_non_narrative_text(self):
        note = self.create("pasted_excerpt", text="芯片ETF今天成交额增加。")
        answer = {"note_id": note["id"], "note_hash": note["note_hash"], "candidates": [], "limitations": ["只有行情事实，没有解释链。"]}
        extraction = self.notes.add_extraction(note["id"], answer)["extraction"]
        self.assertEqual(extraction["candidates"], [])
        with self.assertRaises(ValueError): self.notes.confirm(note["id"], extraction["id"], 0, [], "")
        self.assertEqual(self.tracking.calls, [])

    def test_report_is_basename_only_not_private_absolute_path(self):
        note = self.create()
        for ref in ("../report.json", "C:/secret/report.json", "..", "a\\report.json", "secret?token=value"):
            with self.subTest(ref=ref), self.assertRaises(ValueError): self.notes.add_extraction(note["id"], self.answer(note), ref)

    def test_records_are_immutable_and_metadata_tampering_is_detected(self):
        note, extraction = self.extracted()
        confirmation = self.notes.confirm(note["id"], extraction["id"], 0, ["159995.SZ"], "观察假说")["confirmation"]
        with closing(sqlite3.connect(self.notes.path)) as db:
            for table in ("notes", "extractions", "confirmations"):
                with self.assertRaises(sqlite3.DatabaseError): db.execute(f"UPDATE {table} SET payload='{{}}'")
                with self.assertRaises(sqlite3.DatabaseError): db.execute(f"DELETE FROM {table}")
            db.execute("DROP TRIGGER notes_no_update")
            row = db.execute("SELECT payload FROM notes WHERE id=?", (note["id"],)).fetchone()
            altered = json.loads(row[0]); altered["text"] = "改变正文"
            db.execute("UPDATE notes SET payload=? WHERE id=?", (json.dumps(altered), note["id"]))
            db.commit()
        with self.assertRaises(ValueError): self.notes.get(note["id"])
        with self.assertRaises(ValueError): self.notes.list()

    def test_confirm_is_idempotent_and_never_promotes_to_gold_or_market_metric(self):
        note, extraction = self.extracted()
        first = self.notes.confirm(note["id"], extraction["id"], 0, ["159995.SZ"], "观察AI需求")
        second = self.notes.confirm(note["id"], extraction["id"], 0, ["159995.SZ"], "观察AI需求")
        self.assertEqual(first, second)
        self.assertEqual(len(self.tracking.calls), 1)
        self.assertEqual(first["confirmation"]["candidate_index"], 0)
        self.assertFalse(first["confirmation"]["human_gold"])
        self.assertFalse(first["confirmation"]["market_denominator_eligible"])
        self.assertEqual(self.notes.list()["items"][0]["confirmation"]["watch_id"], first["watch"]["id"])
        with self.assertRaises(ValueError): self.notes.confirm(note["id"], extraction["id"], 0, [], "观察AI需求")
        with self.assertRaises(ValueError): self.notes.confirm(note["id"], extraction["id"], 0, ["159995.SZ"], "修改理由")

    def test_concurrent_confirm_creates_only_one_watch(self):
        note, extraction = self.extracted()
        def confirm(_): return self.notes.confirm(note["id"], extraction["id"], 0, ["159995.SZ"], "并发验证")
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(confirm, range(4)))
        self.assertEqual(len({r["watch"]["id"] for r in results}), 1)
        self.assertEqual(len(self.tracking.calls), 1)

    def test_tracking_failure_writes_no_confirmation_and_retry_recovers(self):
        note, extraction = self.extracted()
        self.tracking.fail = True
        with self.assertRaises(ValueError): self.notes.confirm(note["id"], extraction["id"], 0, [], "")
        self.assertIsNone(self.notes.get(note["id"])["confirmation"])
        self.assertEqual(self.tracking.watches, {})
        self.tracking.fail = False
        self.assertIn("watch_id", self.notes.confirm(note["id"], extraction["id"], 0, [], "")["confirmation"])

    def test_cross_note_extraction_and_invalid_candidate_index_do_not_create_watch(self):
        note, extraction = self.extracted()
        other = self.create()
        with self.assertRaises(ValueError): self.notes.confirm(other["id"], extraction["id"], 0, [], "")
        for index in (True, -1, 1, 3):
            with self.subTest(index=index), self.assertRaises(ValueError): self.notes.confirm(note["id"], extraction["id"], index, [], "")
        self.assertEqual(self.tracking.calls, [])

    def test_saved_source_url_drops_secret_or_local_addresses_without_fetch(self):
        for url in ("https://example.com/article?token=secret", "http://127.0.0.1/private", "http://local.local/private"):
            self.source["url"] = url
            note = self.create("saved_excerpt", text=BODY, selection=SELECT, source_start=0, source_end=len(BODY))
            self.assertIsNone(note["source"]["url"])

    def test_note_and_extraction_bounds_do_not_partially_store_overflow(self):
        with patch("backend.product.narrative_notes.MAX_NOTES", 1):
            note = self.create()
            with self.assertRaises(ValueError): self.create()
        with patch("backend.product.narrative_notes.MAX_EXTRACTIONS_PER_NOTE", 1):
            self.notes.add_extraction(note["id"], self.answer(note))
            with self.assertRaises(ValueError): self.notes.add_extraction(note["id"], self.answer(note))
        self.assertEqual(self.notes.list()["count"], 1)
        self.assertEqual(len(self.notes.get(note["id"])["extractions"]), 1)

    def test_optional_database_path_isolated_and_schema_is_plain_json(self):
        path = Path(self.tmp.name)/"qa"/"notes.sqlite"
        isolated = NarrativeNotes(self.tmp.name, self.notes.resolver, self.tracking, path=path, clock=lambda: WHEN)
        self.assertEqual(isolated.path, path.resolve())
        self.assertEqual(isolated.list()["count"], 0)
        self.assertFalse(ANSWER_SCHEMA["additionalProperties"])
        self.assertEqual(ANSWER_SCHEMA["properties"]["candidates"]["maxItems"], 3)
        json.dumps(ANSWER_SCHEMA)

    def test_real_tracking_confirms_atomic_origin_and_rejects_unwatched_symbol(self):
        from backend.product.narrative_tracking import NarrativeTracking
        monitor = SimpleNamespace(state=lambda: {"watchlist": [{"symbol": "159995.SZ", "name": "芯片ETF"}]})
        tracking = NarrativeTracking(self.tmp.name, None, None, monitor, None, clock=lambda: WHEN)
        self.notes.tracking = tracking
        note, extraction = self.extracted()
        with self.assertRaises(ValueError): self.notes.confirm(note["id"], extraction["id"], 0, ["600000.SH"], "")
        self.assertIsNone(self.notes.get(note["id"])["confirmation"])
        with tracking.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM watches").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_links").fetchone()[0], 0)
        confirmed = self.notes.confirm(note["id"], extraction["id"], 0, ["159995.SZ"], "板块关联待核")
        with tracking.db() as db:
            link = json.loads(db.execute("SELECT payload FROM note_links").fetchone()[0])
            self.assertEqual(link["watch_id"], confirmed["watch"]["id"])
            self.assertEqual(link["note"]["note_hash"], note["note_hash"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM watches").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM definitions").fetchone()[0], 1)
        self.assertFalse(confirmed["watch"]["human_gold"])
        self.assertFalse(confirmed["watch"]["exposure_verified"])
        repeated = self.notes.confirm(note["id"], extraction["id"], 0, ["159995.SZ"], "板块关联待核")
        self.assertEqual(repeated["watch"]["id"], confirmed["watch"]["id"])

    def test_second_note_can_attach_existing_watch_without_mutating_definition(self):
        first_note, first_extraction = self.extracted()
        first = self.notes.confirm(first_note["id"], first_extraction["id"], 0, ["159995.SZ"], "观察主命题")
        original = deepcopy(first["watch"])
        second_note, second_extraction = self.extracted(self.create(text="AI使用也可能创造工作，净影响还不明确。"))
        args = (second_note["id"], second_extraction["id"], 0, ["159995.SZ"], "这是一条可能相反的相关材料")
        attached = self.notes.confirm(*args, watch_id=first["watch"]["id"], expected_revision=1)
        self.assertEqual(attached["watch"], original)
        self.assertEqual(len(self.tracking.watches), 1)
        self.assertEqual(attached["confirmation"]["action"], "attach")
        self.assertEqual(attached["confirmation"]["bound_revision"], 1)
        self.assertEqual(attached["confirmation"]["relationship"], "user_selected_related_material_hypothesis")
        self.assertFalse(attached["confirmation"]["human_gold"])
        self.assertEqual(attached["confirmation"]["reviewer_kind"], "identity_unverified_local_annotation")
        repeat = self.notes.confirm(*args, watch_id=first["watch"]["id"], expected_revision=1)
        without_target = self.notes.confirm(*args)
        self.assertEqual(repeat, attached)
        self.assertEqual(without_target, attached)
        self.assertEqual(len(self.tracking.calls), 2)

    def test_attachment_requires_paired_personal_watch_and_exact_revision(self):
        first_note, first_extraction = self.extracted()
        first = self.notes.confirm(first_note["id"], first_extraction["id"], 0, [], "")
        second_note, second_extraction = self.extracted()
        args = (second_note["id"], second_extraction["id"], 0, [], "")
        for extra in ({"watch_id": first["watch"]["id"]}, {"expected_revision": 1},
                      {"watch_id": first["watch"]["id"], "expected_revision": True},
                      {"watch_id": first["watch"]["id"], "expected_revision": 2},
                      {"watch_id": "narrative-a9d8c16382d74108", "expected_revision": 1}):
            with self.subTest(extra=extra), self.assertRaises(ValueError): self.notes.confirm(*args, **extra)
        self.assertIsNone(self.notes.get(second_note["id"])["confirmation"])
        self.assertEqual(len(self.tracking.watches), 1)
        self.assertEqual(len(self.tracking.calls), 1)

    def test_confirmed_note_cannot_be_retargeted_or_its_bound_revision_changed(self):
        first_note, first_extraction = self.extracted()
        first = self.notes.confirm(first_note["id"], first_extraction["id"], 0, [], "")
        second_note, second_extraction = self.extracted()
        second = self.notes.confirm(second_note["id"], second_extraction["id"], 0, [], "")
        third_note, third_extraction = self.extracted()
        args = (third_note["id"], third_extraction["id"], 0, [], "")
        self.notes.confirm(*args, watch_id=first["watch"]["id"], expected_revision=1)
        with self.assertRaises(ValueError): self.notes.confirm(*args, watch_id=second["watch"]["id"], expected_revision=1)
        with self.assertRaises(ValueError): self.notes.confirm(*args, watch_id=first["watch"]["id"], expected_revision=2)
        self.assertEqual(len(self.tracking.watches), 2)
        self.assertEqual(len(self.tracking.calls), 3)

    def test_concurrent_attachment_target_change_cannot_link_two_watches(self):
        targets = []
        for _ in range(2):
            note, extraction = self.extracted()
            targets.append(self.notes.confirm(note["id"], extraction["id"], 0, [], "")["watch"]["id"])
        note, extraction = self.extracted()
        def attach(target):
            try:
                return self.notes.confirm(note["id"], extraction["id"], 0, [], "", watch_id=target, expected_revision=1)
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(attach, targets))
        self.assertEqual(len([result for result in results if result]), 1)
        self.assertEqual(len(self.tracking.calls), 3)
        self.assertEqual(len(self.tracking.watches), 2)
        self.assertIn(self.notes.get(note["id"])["confirmation"]["watch_id"], targets)

    def test_real_tracking_attachment_preserves_definition_and_all_frozen_notes(self):
        from backend.product.narrative_tracking import NarrativeTracking
        monitor = SimpleNamespace(state=lambda: {"watchlist": [{"symbol": "159995.SZ", "name": "芯片ETF"}]})
        tracking = NarrativeTracking(self.tmp.name, None, None, monitor, None, clock=lambda: WHEN)
        self.notes.tracking = tracking
        first_note, first_extraction = self.extracted()
        first = self.notes.confirm(first_note["id"], first_extraction["id"], 0, ["159995.SZ"], "原始观察")
        second_note, second_extraction = self.extracted(self.create(text="AI使用也可能创造新工作，净影响未知。"))
        args = (second_note["id"], second_extraction["id"], 0, ["159995.SZ"], "另一条相关解释，并未判定与原命题相同")
        with self.assertRaises(ValueError): self.notes.confirm(*args, watch_id=first["watch"]["id"], expected_revision=2)
        self.assertIsNone(self.notes.get(second_note["id"])["confirmation"])
        attached = self.notes.confirm(*args, watch_id=first["watch"]["id"], expected_revision=1)
        self.assertEqual(attached["watch"], first["watch"])
        with tracking.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM watches").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM definitions").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_links").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_attachments").fetchone()[0], 1)
            seeds = tracking._note_seeds(db, first["watch"]["id"])
        self.assertEqual(len(seeds), 2)
        self.assertEqual({seed["body"] for seed in seeds}, {first_note["text"], second_note["text"]})
        second_seed = next(seed for seed in seeds if seed["note_id"] == second_note["id"])
        self.assertEqual(second_seed["relation"], "user_suggested_related_candidate")
        self.assertFalse(second_seed["metric_eligible"])
        self.assertEqual(self.notes.confirm(*args)["watch"]["id"], first["watch"]["id"])


if __name__ == "__main__":
    unittest.main()
