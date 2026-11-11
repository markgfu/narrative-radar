"""Isolated semantic-review and personal-evidence bridge contracts.

All SQLite stores and originals are temporary fixtures; no model or network.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import unittest
from unittest.mock import patch

from tests import test_narrative_notes as note_fixtures
from tests import test_narrative_tracking as tracking_fixtures
from backend.product.narrative_notes import NarrativeNotes, digest, pack
from backend.product.narrative_tracking import NarrativeTracking


class CandidateReviewTests(unittest.TestCase):
    setUp = note_fixtures.NarrativeNotesTests.setUp
    tearDown = note_fixtures.NarrativeNotesTests.tearDown
    create = note_fixtures.NarrativeNotesTests.create
    answer = note_fixtures.NarrativeNotesTests.answer
    extracted = note_fixtures.NarrativeNotesTests.extracted

    def real_tracking(self, registered=False):
        self.product = tracking_fixtures.Product([tracking_fixtures.doc()])
        self.tracker = NarrativeTracking(self.tmp.name, self.product, tracking_fixtures.Onboarding(),
                                         tracking_fixtures.Monitor(), tracking_fixtures.Research(),
                                         clock=lambda: note_fixtures.WHEN)
        self.notes.tracking = self.tracker
        if registered:
            original = next(iter(self.product.catalog.documents.values()))
            self.record = {"narrative_id": "narrative-existing", "version": 1,
                           "first_registered_at": tracking_fixtures.WHEN,
                           "definition": {"title": "AI与就业", "cause": "AI采用", "effect": "岗位变化", "condition": "部分任务"},
                           "evidence": [{"version": 1, "relation": "same_claim", "candidate": {
                               "doc_id": original["doc_id"], "edge": {"evidence": [{
                                   "quote": original["body"], "start": 0, "end": len(original["body"])}]}}}]}
            self.product.catalog.records = [self.record]
        return self.tracker

    def reviewed(self, status="accepted", changes=None):
        note, extraction = self.extracted()
        candidate = {**deepcopy(extraction["candidates"][0]), **(changes or {})}
        review = self.notes.review(note["id"], extraction["id"], 0, candidate, status,
                                   "补充原句中的限制与未来期限，个人复核。", 0)["review"]
        return note, extraction, review

    def confirm_review(self, note, extraction, review, **changes):
        return self.notes.confirm(note["id"], extraction["id"], 0, [], "个人观察，独立证据待核",
                                  review_id=review["id"], **changes)

    def test_revision_changes_all_semantic_fields_preserves_model_original_and_exact_quote(self):
        self.real_tracking()
        changes = {"title": "有限任务替代", "proposition": "AI在部分任务中可能替代工作，但净影响未知",
                   "cause": "特定AI任务采用", "effect": "部分任务重组", "condition": "仅限部分任务",
                   "horizon": "未来几年", "stance": "questioned", "attribution": "用户构想",
                   "term_groups": [["AI"], ["任务", "工作"]]}
        note, extraction, review = self.reviewed(changes=changes)
        original = deepcopy(extraction)
        confirmed = self.confirm_review(note, extraction, review)
        self.assertEqual(confirmed["watch"]["cause"], changes["cause"])
        self.assertEqual(confirmed["confirmation"]["review_id"], review["id"])
        self.assertEqual(confirmed["confirmation"]["candidate"]["condition"], changes["condition"])
        detail = self.notes.get(note["id"])
        self.assertEqual(detail["extractions"], [original])
        self.assertEqual(detail["candidate_reviews"], [review])
        seed = self.tracker.view(confirmed["watch"]["id"])["personal_seed"]
        self.assertEqual(seed["candidate"], review["candidate"])
        self.assertEqual(seed["model_candidate"], extraction["candidates"][0])
        self.assertEqual(seed["candidate_review"], review)
        self.assertFalse(seed["body_complete"])
        self.assertFalse(seed["market_denominator_eligible"])

    def test_pending_returned_and_superseded_acceptance_cannot_be_confirmed(self):
        self.real_tracking()
        note, extraction, first = self.reviewed(status="pending")
        for status in ("pending", "returned", "accepted", "pending"):
            if status != "pending" or first["revision"] != 1:
                first = self.notes.review(note["id"], extraction["id"], 0, first["candidate"], status,
                                          "另一次核对，仍保留全部原记录", first["revision"])["review"]
            if status == "accepted":
                accepted = first
            else:
                with self.assertRaises(ValueError): self.confirm_review(note, extraction, first)
        # Superseding an accepted review invalidates its use as current input.
        with self.assertRaises(ValueError): self.confirm_review(note, extraction, accepted)
        with self.assertRaises(ValueError): self.notes.confirm(note["id"], extraction["id"], 0, [], "")
        self.assertEqual(len(self.notes.get(note["id"])["candidate_reviews"]), 4)
        self.assertIsNone(self.notes.get(note["id"])["confirmation"])

    def test_revision_guard_rejects_bool_stale_negative_and_concurrent_append(self):
        note, extraction = self.extracted()
        candidate = extraction["candidates"][0]
        for revision in (True, -1, 1, 0.0, None):
            with self.subTest(revision=revision), self.assertRaises(ValueError):
                self.notes.review(note["id"], extraction["id"], 0, candidate, "pending", "需要核对条件", revision)
        def append(_):
            try:
                return self.notes.review(note["id"], extraction["id"], 0, candidate, "pending", "并发版本核对", 0)
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=3) as workers:
            results = list(workers.map(append, range(3)))
        self.assertEqual(len([r for r in results if r]), 1)
        self.assertEqual(len(self.notes.get(note["id"])["candidate_reviews"]), 1)

    def test_quote_and_unicode_span_cannot_change_even_to_other_valid_original_subspan(self):
        note = self.create("pasted_excerpt", text="😀AI可能重组工作，但就业净影响未知。")
        extraction = self.notes.add_extraction(note["id"], self.answer(note))["extraction"]
        model = extraction["candidates"][0]
        for change in ({"quote": note["text"][1:], "start": 1}, {"quote": "虚构原话"}, {"start": True}, {"end": len(note["text"])-1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.notes.review(note["id"], extraction["id"], 0, {**model, **change}, "accepted", "位置不得改动", 0)
        self.assertEqual(self.notes.get(note["id"])["candidate_reviews"], [])

    def test_revision_does_not_certify_speaker_or_podcast_transcript(self):
        for kind in ("idea", "pasted_excerpt"):
            note, extraction = self.extracted(self.create(kind))
            c = {**extraction["candidates"][0], "attribution": "AI专家某某"}
            with self.assertRaises(ValueError): self.notes.review(note["id"], extraction["id"], 0, c, "accepted", "不得编造说话人", 0)
        self.source.update(selection=note_fixtures.PODCAST, feed_kind="podcast")
        note, extraction = self.extracted(self.create("podcast_note", selection=note_fixtures.PODCAST, playback_seconds=10))
        c = {**extraction["candidates"][0], "attribution": "播客主持人原话"}
        with self.assertRaises(ValueError): self.notes.review(note["id"], extraction["id"], 0, c, "accepted", "不是音频转录", 0)

    def test_review_identity_and_structure_reject_cross_note_and_invalid_fields(self):
        note, extraction = self.extracted()
        other = self.create()
        with self.assertRaises(ValueError): self.notes.review(other["id"], extraction["id"], 0, extraction["candidates"][0], "accepted", "错配来源", 0)
        for changes in ({"stance": "optimistic"}, {"term_groups": []}, {"new_quote": "x"}, {"title": ""}):
            with self.assertRaises(ValueError): self.notes.review(note["id"], extraction["id"], 0, {**extraction["candidates"][0], **changes}, "accepted", "字段核对", 0)
        for status in ("confirmed", [], None):
            with self.assertRaises(ValueError): self.notes.review(note["id"], extraction["id"], 0, extraction["candidates"][0], status, "状态核对", 0)

    def test_review_is_append_only_and_list_summary_does_not_copy_candidate(self):
        note, extraction, review = self.reviewed()
        listed = self.notes.list()["items"][0]["candidate_review_summary"]
        self.assertEqual(listed[0]["id"], review["id"])
        self.assertNotIn("candidate", listed[0])
        with closing(sqlite3.connect(self.notes.path)) as db:
            for operation in ("UPDATE candidate_reviews SET payload='{}'", "DELETE FROM candidate_reviews"):
                with self.assertRaises(sqlite3.DatabaseError): db.execute(operation)

    def test_confirmation_freezes_review_and_later_review_is_rejected(self):
        self.real_tracking()
        note, extraction, review = self.reviewed()
        first = self.confirm_review(note, extraction, review)
        self.assertEqual(self.confirm_review(note, extraction, review), first)
        with self.assertRaises(ValueError): self.notes.review(note["id"], extraction["id"], 0, review["candidate"], "returned", "不能重写确认", 1)
        with self.assertRaises(ValueError): self.notes.confirm(note["id"], extraction["id"], 0, [], "个人观察，独立证据待核")
        self.assertEqual(self.tracker.list()["items"][0]["id"], first["watch"]["id"])

    def test_cross_database_failure_replays_same_review_without_orphan_watch(self):
        self.real_tracking()
        note, extraction, review = self.reviewed(changes={"condition": "需进一步投入"})
        original_insert = self.notes._insert
        def fail_confirmation(db, table, payload):
            if table == "confirmations": raise sqlite3.OperationalError("isolated notes commit failure")
            return original_insert(db, table, payload)
        with patch.object(self.notes, "_insert", side_effect=fail_confirmation), self.assertRaises(sqlite3.OperationalError):
            self.confirm_review(note, extraction, review)
        self.assertIsNone(self.notes.get(note["id"])["confirmation"])
        with self.assertRaises(ValueError):
            self.notes.review(note["id"], extraction["id"], 0, review["candidate"], "pending", "不重写已提交关联", 1)
        another = self.notes.add_extraction(note["id"], self.answer(note))["extraction"]
        with self.assertRaises(ValueError): self.notes.confirm(note["id"], another["id"], 0, [], "不能以新提取绕过已提交关联")
        restored = self.confirm_review(note, extraction, review)
        self.assertEqual(len(self.tracker.list()["items"]), 1)
        self.assertEqual(restored["confirmation"]["review_id"], review["id"])

    def test_confirmed_revision_binding_is_independently_validated_by_tracking(self):
        self.real_tracking()
        note, extraction, review = self.reviewed(changes={"condition": "部分任务"})
        candidate = review["candidate"]
        values = {k: candidate[k] for k in ("title", "proposition", "cause", "effect", "term_groups")}
        values.update(symbols=[], reason="隔离测试")
        for change in ({"candidate_index": True}, {"status": "pending"}, {"note_hash": "0"*64},
                       {"original_candidate_hash": "0"*64}, {"candidate": extraction["candidates"][0]},
                       {"human_gold": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.tracker.create_from_note(values, note, extraction, candidate, "test-confirm", candidate_review={**review, **change})
        self.assertEqual(self.tracker.list()["items"], [])

    def test_registered_attachment_is_personal_only_and_retains_both_review_and_definition(self):
        self.real_tracking(registered=True)
        before = deepcopy(self.product.catalog.summary())
        formal_view = self.tracker.view("narrative-existing")
        target = formal_view["watch"]
        note, extraction, review = self.reviewed(changes={"condition": "工作类型不同", "stance": "reported"})
        result = self.confirm_review(note, extraction, review, watch_id=target["id"], expected_revision=1,
                                     expected_definition_hash=target["definition_hash"], relationship_tag="counterargument",
                                     relationship_reason="个人判断可能反驳主命题，作者原文只作转述")
        self.assertEqual(result["watch"], target)
        self.assertEqual(self.product.catalog.summary(), before)
        current = self.tracker.view(target["id"])
        self.assertEqual(current["spread"], formal_view["spread"])
        self.assertEqual(current["observational_series"]["publication_day_points"], formal_view["observational_series"]["publication_day_points"])
        self.assertEqual(current["earliest_reviewed"], formal_view["earliest_reviewed"])
        self.assertEqual(current["explanation_graph"], formal_view["explanation_graph"])
        self.assertEqual(current["formal_metrics"], {"A": None, "S": None, "G": None})
        seed = current["personal_seeds"][0]
        self.assertEqual(seed["personal_relationship_tag"], "counterargument")
        self.assertEqual(seed["candidate"]["stance"], "reported")
        self.assertEqual(seed["relation"], "user_annotated_personal_relationship")
        self.assertEqual(seed["target_definition_hash"], target["definition_hash"])
        self.assertEqual(seed["origin_definition_revision"], 1)
        self.assertFalse(seed["body_complete"])
        document = self.tracker.document(target["id"], seed["id"], current["scan"]["id"])["document"]
        self.assertEqual(document["body"], note["text"])
        self.assertEqual(document["candidate_review"], review)
        self.assertEqual(self.confirm_review(note, extraction, review, watch_id=target["id"], expected_revision=1,
                                            expected_definition_hash=target["definition_hash"], relationship_tag="counterargument",
                                            relationship_reason="个人判断可能反驳主命题，作者原文只作转述"), result)

    def test_registered_requires_version_hash_and_wrong_target_does_not_write(self):
        self.real_tracking(registered=True)
        note, extraction, review = self.reviewed()
        for args in ({"expected_revision": 1}, {"expected_revision": True, "expected_definition_hash": "0"*64},
                     {"expected_revision": 2, "expected_definition_hash": "0"*64},
                     {"expected_revision": 1, "expected_definition_hash": "0"*64}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.confirm_review(note, extraction, review, watch_id="narrative-existing", **args)
        self.assertIsNone(self.notes.get(note["id"])["confirmation"])
        with self.tracker.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_attachments").fetchone()[0], 0)

    def test_topic_relationship_labels_remain_personal_and_do_not_change_stance_or_counts(self):
        self.real_tracking()
        target = self.tracker.create("AI就业", "AI改变工作", [["AI"]], "采用AI", "岗位改变", [], "观察假说")["watch"]
        for tag in ("support", "counterargument", "conditional", "related", "undetermined"):
            note, extraction, review = self.reviewed(changes={"stance": "reported"})
            self.confirm_review(note, extraction, review, watch_id=target["id"], expected_revision=1,
                                relationship_tag=tag, relationship_reason="个人选择的材料关系，不表示作者立场")
        current = self.tracker.view(target["id"])
        self.assertEqual({e["personal_relationship_tag"] for e in current["personal_seeds"]}, {"support", "counterargument", "conditional", "related", "undetermined"})
        self.assertTrue(all(e["candidate"]["stance"] == "reported" for e in current["personal_seeds"]))
        self.assertEqual(current["spread"]["source_documents"], 0)
        self.assertEqual(current["observational_series"]["publication_day_points"], [])
        self.assertIsNone(current["earliest_reviewed"])
        self.assertEqual(self.tracker.get_watch(target["id"]), target)

    def test_previous_registered_definition_keeps_attachment_as_old_without_promoting_metrics(self):
        self.real_tracking(registered=True)
        target = self.tracker.get_watch("narrative-existing")
        note, extraction, review = self.reviewed()
        self.confirm_review(note, extraction, review, watch_id=target["id"], expected_revision=1,
                            expected_definition_hash=target["definition_hash"], relationship_tag="support", relationship_reason="个人关系")
        self.record["definition"]["condition"] = "另一条件"
        current = self.tracker.view(target["id"])
        self.assertEqual(current["personal_seeds"][0]["relation"], "origin_for_previous_definition")
        self.assertEqual(current["personal_seeds"][0]["target_definition_hash"], target["definition_hash"])
        self.assertEqual(current["spread"]["source_documents"], 1)
        self.assertIsNone(current["association"]["correlation"])

    def test_review_clock_cannot_predate_model_record(self):
        note, extraction = self.extracted()
        self.notes.clock = lambda: "2026-10-13T00:00:00+08:00"
        with self.assertRaises(ValueError): self.notes.review(note["id"], extraction["id"], 0, extraction["candidates"][0], "accepted", "必须保留时间顺序", 0)
        self.assertEqual(self.notes.get(note["id"])["candidate_reviews"], [])

    def test_review_history_is_per_candidate_and_keeps_append_chain(self):
        note = self.create()
        answer = self.answer(note)
        answer["candidates"].append({**deepcopy(answer["candidates"][0]), "title": "另一原因解释", "cause": "AI辅助工具"})
        extraction = self.notes.add_extraction(note["id"], answer)["extraction"]
        reviews = []
        for index in (0, 1):
            reviews.append(self.notes.review(note["id"], extraction["id"], index, extraction["candidates"][index],
                                              "pending", "分别复核两个候选", 0)["review"])
        updated = self.notes.review(note["id"], extraction["id"], 1, {**reviews[1]["candidate"], "horizon": "未来几年"},
                                    "accepted", "补上期限后确认", 1)["review"]
        self.assertEqual(updated["previous_review_id"], reviews[1]["id"])
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(self.notes.get(note["id"])["candidate_reviews"], [updated, reviews[1], reviews[0]])
        listing = self.notes.list()["items"][0]
        self.assertEqual(listing["candidate_review_count"], 3)
        self.assertEqual(len(listing["candidate_review_summary"]), 2)
        with self.assertRaises(ValueError):
            self.notes.confirm(note["id"], extraction["id"], 0, [], "错绑候选复核", review_id=updated["id"])

    def test_independent_frozen_projection_rejects_rehashed_binding_changes(self):
        self.real_tracking()
        note, extraction, review = self.reviewed(changes={"condition": "部分任务"})
        self.confirm_review(note, extraction, review)
        with self.tracker.db() as db:
            row = db.execute("SELECT payload,payload_hash,recorded_at FROM note_links").fetchone()
        original = json.loads(row[0])
        for field in ("origin", "index", "quote", "model", "review"):
            altered = deepcopy(original)
            if field == "origin": altered["origin_key"] = "0"*64
            if field == "index": altered["candidate_index"] = True
            if field == "quote": altered["candidate"]["quote"] = "伪造句子"
            if field == "model": altered["extraction"]["candidates"][0]["condition"] = "改写原模型"
            if field == "review": altered["candidate_review"]["status"] = "returned"
            raw = pack(altered)
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.tracker._project_note_seed((raw, digest(raw), row[2]))

    def test_registered_concurrent_definition_change_rolls_back_attachment(self):
        self.real_tracking(registered=True)
        target = self.tracker.get_watch("narrative-existing")
        note, extraction, review = self.reviewed()
        newer = {**target, "revision": 2, "definition_hash": "a"*64}
        with patch.object(self.tracker, "_registered", side_effect=[target, newer]), self.assertRaises(ValueError):
            self.confirm_review(note, extraction, review, watch_id=target["id"], expected_revision=1,
                                expected_definition_hash=target["definition_hash"], relationship_tag="related", relationship_reason="先核对目标版本")
        with self.tracker.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_attachments").fetchone()[0], 0)
        self.assertIsNone(self.notes.get(note["id"])["confirmation"])

    def test_committed_registered_receipt_can_recover_but_cannot_be_retargeted_or_retagged(self):
        self.real_tracking(registered=True)
        target = self.tracker.get_watch("narrative-existing")
        note, extraction, review = self.reviewed()
        args = dict(watch_id=target["id"], expected_revision=1, expected_definition_hash=target["definition_hash"],
                    relationship_tag="undetermined", relationship_reason="缺少条件，暂不判断")
        original_insert = self.notes._insert
        def fail_confirmation(db, table, payload):
            if table == "confirmations": raise sqlite3.OperationalError("isolated failure")
            return original_insert(db, table, payload)
        with patch.object(self.notes, "_insert", side_effect=fail_confirmation), self.assertRaises(sqlite3.OperationalError):
            self.confirm_review(note, extraction, review, **args)
        receipt = self.tracker.note_origin(note["id"])
        self.assertEqual(receipt["watch_id"], target["id"])
        self.assertEqual(receipt["review_id"], review["id"])
        for changed in ({"relationship_tag": "support"}, {"relationship_reason": "改成支持"}, {"expected_revision": True}):
            with self.assertRaises(ValueError): self.confirm_review(note, extraction, review, **{**args, **changed})
        restored = self.confirm_review(note, extraction, review, **args)
        self.assertEqual(restored["confirmation"]["watch_id"], target["id"])
        with self.tracker.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_attachments").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM watches").fetchone()[0], 0)

    def test_all_review_and_attachment_steps_are_local_with_research_gates_retained(self):
        with patch("subprocess.Popen") as model, patch("urllib.request.urlopen") as network:
            self.real_tracking(registered=True)
            target = self.tracker.get_watch("narrative-existing")
            note, extraction, review = self.reviewed()
            self.confirm_review(note, extraction, review, watch_id=target["id"], expected_revision=1,
                                expected_definition_hash=target["definition_hash"], relationship_tag="conditional", relationship_reason="附条件的个人材料关系")
            value = self.tracker.view(target["id"])
            self.assertIsNone(value["formal_metrics"]["A"])
            self.assertFalse(value["personal_seed"]["metric_eligible"])
            self.assertEqual(value["personal_seed"]["personal_relationship_tag"], "conditional")
            model.assert_not_called()
            network.assert_not_called()

    def test_material_without_extraction_can_join_registered_dossier_with_no_fabricated_ai_fields(self):
        self.real_tracking(registered=True)
        formal = self.tracker.view("narrative-existing")
        target = formal["watch"]
        note = self.create("pasted_excerpt", text="某企业发布招聘计划，尚未解释是否与AI采用有关。")
        args = dict(note_id=note["id"], watch_id=target["id"], expected_revision=1, relationship_tag="related",
                    relationship_reason="保留岗位变化背景，尚无因果解释", expected_definition_hash=target["definition_hash"])
        with patch("subprocess.Popen") as model, patch("urllib.request.urlopen") as network:
            first = self.notes.attach_material(**args)
            repeat = self.notes.attach_material(**args)
            self.assertEqual(first, repeat)
            model.assert_not_called(); network.assert_not_called()
        confirmation = first["confirmation"]
        self.assertEqual(confirmation["action"], "attach_material")
        self.assertTrue(all(k not in confirmation for k in ("extraction_id", "candidate_index", "review_id", "candidate")))
        self.assertEqual(self.notes.get(note["id"])["extractions"], [])
        self.assertEqual(self.notes.get(note["id"])["candidate_reviews"], [])
        current = self.tracker.view(target["id"])
        seed = current["personal_seeds"][0]
        self.assertEqual(seed["evidence_kind"], "personal_material")
        self.assertIsNone(seed["candidate"])
        self.assertEqual(seed["explanations"], [])
        self.assertEqual(current["spread"], formal["spread"])
        self.assertEqual(current["explanation_graph"], formal["explanation_graph"])
        self.assertEqual(current["earliest_reviewed"], formal["earliest_reviewed"])
        self.assertEqual(self.tracker.document(target["id"], seed["id"], current["scan"]["id"])["document"]["body"], note["text"])
        self.assertTrue(any(e["kind"] == "personal_material_attachment" for e in current["graph"]["edges"]))

    def test_no_causal_model_candidate_can_attach_material_to_topic_without_ai_graph(self):
        self.real_tracking()
        target = self.tracker.create("AI就业", "AI改变工作", [["AI"]], "AI采用", "岗位变化", [], "个人观察")["watch"]
        note = self.create("pasted_excerpt", text="岗位招聘本月增加，但原因没有说明。")
        self.notes.add_extraction(note["id"], {"note_id": note["id"], "note_hash": note["note_hash"], "candidates": [], "limitations": ["未表达因果解释"]})
        self.notes.attach_material(note["id"], target["id"], 1, "undetermined", "背景信息仍可能有助于后续核对")
        view = self.tracker.view(target["id"])
        self.assertEqual(view["personal_seed"]["semantic_status"], "personal_material_not_model_explanation")
        self.assertEqual(len(view["explanation_graph"]["edges"]), 1)  # User hypothesis only.
        self.assertEqual(view["spread"]["source_documents"], 0)
        scanned = self.tracker.scan(target["id"], 1)
        latest = self.tracker.view(target["id"])
        self.assertEqual(len([e for e in latest["evidence"] if e.get("evidence_kind") == "personal_material"]), 1)
        self.assertIsNotNone(scanned)

    def test_material_and_model_confirmation_actions_cannot_rebind_same_note(self):
        self.real_tracking()
        target = self.tracker.create("AI就业", "AI改变工作", [["AI"]], "AI采用", "岗位变化", [], "个人观察")["watch"]
        note, extraction, review = self.reviewed()
        self.notes.attach_material(note["id"], target["id"], 1, "undetermined", "先保存个人背景材料")
        with self.assertRaises(ValueError): self.confirm_review(note, extraction, review)
        other_note, other_extraction, other_review = self.reviewed()
        self.confirm_review(other_note, other_extraction, other_review)
        with self.assertRaises(ValueError): self.notes.attach_material(other_note["id"], target["id"], 1, "related", "不能重绑既有动作")
        with self.assertRaises(ValueError): self.notes.attach_material(note["id"], target["id"], 1, "support", "不能改写已有关系")
        self.assertEqual(len(self.tracker.list()["items"]), 2)

    def test_material_cross_database_receipt_failure_recovers_and_prevents_model_bypass(self):
        self.real_tracking()
        target = self.tracker.create("AI就业", "AI改变工作", [["AI"]], "AI采用", "岗位变化", [], "个人观察")["watch"]
        note, extraction = self.extracted()
        args = (note["id"], target["id"], 1, "undetermined", "材料先留待定")
        original_insert = self.notes._insert
        def fail_confirmation(db, table, payload):
            if table == "confirmations": raise sqlite3.OperationalError("isolated failure")
            return original_insert(db, table, payload)
        with patch.object(self.notes, "_insert", side_effect=fail_confirmation), self.assertRaises(sqlite3.OperationalError):
            self.notes.attach_material(*args)
        with self.assertRaises(ValueError): self.notes.confirm(note["id"], extraction["id"], 0, [], "不能另建模型档案")
        restored = self.notes.attach_material(*args)
        self.assertEqual(restored["confirmation"]["action"], "attach_material")
        with self.tracker.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_attachments").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM watches").fetchone()[0], 1)

    def test_material_target_version_hash_and_relationship_validation_do_not_partially_write(self):
        self.real_tracking(registered=True)
        target = self.tracker.get_watch("narrative-existing")
        note = self.create()
        base = dict(note_id=note["id"], watch_id=target["id"], expected_revision=1, relationship_tag="related",
                    relationship_reason="核对目标定义", expected_definition_hash=target["definition_hash"])
        for change in ({"expected_revision": True}, {"expected_revision": 2}, {"expected_definition_hash": "0"*64},
                       {"expected_definition_hash": None}, {"relationship_tag": []}, {"relationship_reason": ""}, {"watch_id": "missing"}):
            with self.subTest(change=change), self.assertRaises(ValueError): self.notes.attach_material(**{**base, **change})
        self.assertIsNone(self.notes.get(note["id"])["confirmation"])
        with self.tracker.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_attachments").fetchone()[0], 0)

    def test_material_exact_saved_source_binding_and_rehashed_projection_are_verified(self):
        self.real_tracking(registered=True)
        target = self.tracker.get_watch("narrative-existing")
        body = note_fixtures.BODY
        note = self.create("saved_excerpt", text=body[4:], selection=note_fixtures.SELECT, source_start=4, source_end=len(body))
        self.notes.attach_material(note["id"], target["id"], 1, "related", "原文背景", target["definition_hash"])
        with self.tracker.db() as db:
            row = db.execute("SELECT payload,payload_hash,recorded_at FROM note_attachments").fetchone()
        original = json.loads(row[0])
        projected = self.tracker._project_note_seed(row)
        self.assertEqual(projected["source_start"], 4)
        self.assertEqual(projected["source"]["body_hash"], digest(body))
        for field in ("note_hash", "source_end", "extraction", "origin", "eligibility"):
            altered = deepcopy(original)
            if field == "note_hash": altered["note"]["note_hash"] = "0"*64
            if field == "source_end": altered["note"]["source_end"] += 1
            if field == "extraction": altered["extraction_id"] = "extract-"+"0"*24
            if field == "origin": altered["origin_key"] = "0"*64
            if field == "eligibility": altered["market_denominator_eligible"] = True
            raw = pack(altered)
            with self.subTest(field=field), self.assertRaises(ValueError): self.tracker._project_note_seed((raw, digest(raw), row[2]))

    def test_new_candidate_receipt_recovers_original_revision_after_watch_is_updated(self):
        self.real_tracking()
        note, extraction, review = self.reviewed(changes={"condition": "原复核条件"})
        original_insert = self.notes._insert
        def fail_confirmation(db, table, payload):
            if table == "confirmations": raise sqlite3.OperationalError("isolated receipt failure")
            return original_insert(db, table, payload)
        with patch.object(self.notes, "_insert", side_effect=fail_confirmation), self.assertRaises(sqlite3.OperationalError):
            self.confirm_review(note, extraction, review)
        origin = self.tracker.note_origin(note["id"])
        self.tracker.update(origin["watch_id"], {"title": "用户之后修改的v2"}, 1)
        recovered = self.confirm_review(note, extraction, review)
        self.assertEqual(recovered["watch"]["revision"], 2)
        self.assertEqual(recovered["confirmation"]["bound_revision"], 1)
        self.assertEqual(self.tracker.view(origin["watch_id"])["personal_seed"]["origin_definition_revision"], 1)

    def test_committed_model_and_material_attachment_recover_original_target_after_version_upgrade(self):
        self.real_tracking(registered=True)
        personal = self.tracker.create("AI就业", "AI改变工作", [["AI"]], "AI采用", "岗位变化", [], "个人观察")["watch"]
        for registered in (False, True):
            for material_only in (False, True):
                with self.subTest(registered=registered, material_only=material_only):
                    target = self.tracker.get_watch("narrative-existing" if registered else personal["id"])
                    note, extraction, review = self.reviewed()
                    target_args = dict(watch_id=target["id"], expected_revision=target["revision"],
                                       relationship_tag="related", relationship_reason="保存到原来的定义版本")
                    if registered: target_args["expected_definition_hash"] = target["definition_hash"]
                    def action():
                        if material_only: return self.notes.attach_material(note_id=note["id"], **target_args)
                        return self.confirm_review(note, extraction, review, **target_args)
                    original_insert = self.notes._insert
                    def fail_confirmation(db, table, payload):
                        if table == "confirmations": raise sqlite3.OperationalError("isolated receipt failure")
                        return original_insert(db, table, payload)
                    with patch.object(self.notes, "_insert", side_effect=fail_confirmation), self.assertRaises(sqlite3.OperationalError): action()
                    if registered:
                        self.record["version"] += 1
                        self.record["definition"]["condition"] += "（新的条件）"
                    else:
                        self.tracker.update(target["id"], {"title": "新版本"+str(target["revision"]+1)}, target["revision"])
                    recovered = action()
                    self.assertEqual(recovered["watch"]["revision"], target["revision"]+1)
                    self.assertEqual(recovered["confirmation"]["bound_revision"], target["revision"])
                    if registered: self.assertEqual(recovered["confirmation"]["target_definition_hash"], target["definition_hash"])

    def test_uncommitted_old_version_requests_still_fail_after_definition_upgrade(self):
        self.real_tracking(registered=True)
        target = self.tracker.get_watch("narrative-existing")
        self.record["version"] = 2
        self.record["definition"]["condition"] = "新条件"
        note, extraction, review = self.reviewed()
        old = dict(watch_id=target["id"], expected_revision=1, expected_definition_hash=target["definition_hash"],
                   relationship_tag="related", relationship_reason="未提交的旧请求必须拒绝")
        with self.assertRaises(ValueError): self.confirm_review(note, extraction, review, **old)
        with self.assertRaises(ValueError): self.notes.attach_material(note_id=note["id"], **old)
        self.assertIsNone(self.notes.get(note["id"])["confirmation"])
        with self.tracker.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM note_attachments").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
