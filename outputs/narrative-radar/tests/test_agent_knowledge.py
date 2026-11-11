"""Host agent operations against isolated real notes/library services only."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.product.agent_knowledge import AgentKnowledge
from backend.product.knowledge_base import KnowledgeBase, digest
from backend.product.narrative_notes import NarrativeNotes


WHEN = "2026-10-15T22:00:00+08:00"
BODY = "人工智能可能替代部分任务，但就业净影响仍未知。" + "保留来源条件与发表时间。" * 30
SELECTION = {"kind": "evidence", "id": "corpus:fixture-1"}


class AgentKnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.calls = []

        def resolve(selection):
            self.calls.append(deepcopy(selection))
            if selection.get("id") not in {"corpus:fixture-1", "episode-1", "watch-1"}:
                raise ValueError("已保存来源不存在")
            return {"selection": deepcopy(selection), "body": BODY, "body_hash": digest(BODY),
                    "title": "人工智能与工作（隔离测试资料）", "source_name": "合成信源",
                    "feed_kind": "podcast" if selection["kind"] == "subscription" else "",
                    "body_kind": "saved_text", "published_at": "2026-10-14T08:00:00+08:00",
                    "published_date": "2026-10-14", "time_precision": "second",
                    "edited_at": "2026-10-14T09:00:00+08:00", "captured_at": WHEN,
                    "available_at": WHEN, "url": "https://example.org/fixture"}

        self.notes = NarrativeNotes(self.tmp.name, resolve, None, clock=lambda: WHEN)
        self.kb = KnowledgeBase(self.tmp.name, resolve, self.notes, clock=lambda: WHEN)
        self.agent = AgentKnowledge(self.kb, self.notes)
        self.network = patch("urllib.request.urlopen")
        self.model = patch("subprocess.Popen")
        self.network_mock = self.network.start()
        self.model_mock = self.model.start()

    def tearDown(self):
        self.network_mock.assert_not_called()
        self.model_mock.assert_not_called()
        self.network.stop()
        self.model.stop()
        self.tmp.cleanup()

    def save(self, selection=None, **extra):
        return self.agent.execute("knowledge_save", {"target": "current", **extra},
                                  {"reader_selection": selection or SELECTION})

    def note(self, text="这是我的人工智能与工作判断，还未验证。"):
        return self.notes.create(kind="idea", text=text, comment="我的备注", selection=None,
                                 source_start=None, source_end=None, playback_seconds=None)["note"]

    def test_save_resolves_exact_source_and_card_omits_full_body(self):
        result = self.save(tags=["AI", "就业"])
        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["already_saved"])
        card = result["item"]
        self.assertEqual(self.calls, [SELECTION])
        self.assertNotIn("body", card)
        self.assertNotIn("provenance", card)
        self.assertEqual(card["content_label"], "文章 / 社交正文")
        self.assertTrue(card["agent_can_reference"])
        original = self.kb.document(card["id"])["item"]
        self.assertEqual(original["body"], BODY)
        self.assertEqual(original["published_at"], "2026-10-14T08:00:00+08:00")
        self.assertEqual(original["edited_at"], "2026-10-14T09:00:00+08:00")
        self.assertTrue((self.kb.home / "wiki" / "index.md").is_file())
        self.assertTrue(self.kb.home.is_relative_to(Path(self.tmp.name)))

    def test_missing_target_does_not_guess_existing_note_or_source(self):
        self.note()
        for args, context in (({"target": "current"}, {}), ({"target": "last_note"}, {}),
                              ({"target": "last_note"}, {"last_note_id": "bad"})):
            with self.subTest(args=args, context=context):
                result = self.agent.execute("knowledge_save", args, context)
                self.assertEqual(result["status"], "needs_input")
        self.assertEqual(self.kb.state()["count"], 0)
        self.assertEqual(self.calls, [])

    def test_last_note_uses_exact_success_receipt_and_never_creates_a_note(self):
        first = self.note("人工智能判断甲，属于我自己的想法。")
        self.note("人工智能判断乙，不应误存最新列表第一条。")
        result = self.agent.execute("knowledge_save", {"target": "last_note", "use_agent": False},
                                    {"last_note_id": first["id"]})
        self.assertEqual(result["status"], "completed")
        stored = self.kb.document(result["item"]["id"])["item"]
        self.assertEqual(stored["body"], first["text"])
        self.assertEqual(stored["body_kind"], "user_idea")
        self.assertEqual(result["item"]["content_label"], "我的想法")
        self.assertFalse(result["item"]["agent_can_reference"])
        self.assertEqual(len(self.notes.list()["items"]), 2)
        self.assertEqual(self.calls, [])

    def test_arbitrary_text_url_and_unversioned_or_extra_selection_are_refused(self):
        selections = [
            {"kind": "subscription", "id": "episode-1"},
            {"kind": "subscription", "id": "episode-1", "version_id": None},
            {"kind": "evidence", "id": "corpus:fixture-1", "body": "伪原文"},
            {"kind": "url", "id": "https://example.org"},
            {"kind": "evidence", "id": " corpus:fixture-1"},
        ]
        for selection in selections:
            with self.subTest(selection=selection):
                self.assertEqual(self.save(selection)["status"], "needs_input")
        self.assertEqual(self.agent.execute("knowledge_save", {"target": "current", "text": "伪原文"}, {})["status"], "needs_input")
        self.assertEqual(self.kb.state()["count"], 0)
        self.assertEqual(self.calls, [])

    def test_duplicate_save_preserves_optout_archive_and_tags(self):
        first = self.save(tags=["原标签"], use_agent=False)
        archived = self.kb.update(first["item"]["id"], {"active": False}, first["state"]["revision"])
        again = self.save(tags=["新标签"], use_agent=True)
        self.assertTrue(again["already_saved"])
        self.assertFalse(again["item"]["active"])
        self.assertFalse(again["item"]["use_agent"])
        self.assertEqual(again["item"]["tags"], ["原标签"])
        self.assertEqual(again["state"]["revision"], archived["state"]["revision"])
        self.assertIn("仍已归档", again["message"])

    def test_current_knowledge_item_is_returned_without_repackaging(self):
        first = self.save(use_agent=False)
        calls = len(self.calls)
        again = self.agent.execute("knowledge_save", {"target": "current", "use_agent": True},
                                   {"knowledge_id": first["item"]["id"]})
        self.assertTrue(again["already_saved"])
        self.assertEqual(first["item"]["id"], again["item"]["id"])
        self.assertFalse(again["item"]["use_agent"])
        self.assertEqual(len(self.calls), calls)
        self.assertEqual(again["state"]["count"], 1)

    def test_search_is_bounded_readonly_and_clearly_labels_private_notes(self):
        for number in range(10):
            note = self.note("人工智能判断" + str(number) + "，属于个人随记。")
            self.kb.save({"kind": "note", "id": note["id"]}, [], False)
        before = self.kb.state()
        result = self.agent.execute("knowledge_search", {"query": "人工智能", "kind": "note"}, {})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["count"], 10)
        self.assertEqual(len(result["items"]), 8)
        for item in result["items"]:
            self.assertEqual(item["content_label"], "我的想法")
            self.assertFalse(item["use_agent"])
            self.assertFalse(item["agent_can_reference"])
            self.assertNotIn("body", item)
            self.assertNotIn("provenance", item)
            self.assertLessEqual(len(item["preview"]), 240)
        self.assertEqual(self.kb.state(), before)
        self.assertEqual(self.kb.snapshot()["items"], [])

    def test_podcast_description_and_hearing_note_do_not_become_transcripts(self):
        selection = {"kind": "subscription", "id": "episode-1", "version_id": "episode-version-1"}
        show = self.save(selection)
        self.assertEqual(show["item"]["content_label"], "播客节目介绍（非逐字稿）")
        note = self.notes.create(kind="podcast_note", text="我听后的人工智能工作观点转述。", comment="",
                                 selection=selection, source_start=None, source_end=None, playback_seconds=80.5)["note"]
        saved = self.agent.execute("knowledge_save", {"target": "last_note"}, {"last_note_id": note["id"]})
        self.assertEqual(saved["item"]["content_label"], "播客随记（我的转述）")
        self.assertEqual(saved["item"]["quote_kind"], "user_hearing_paraphrase")

    def test_update_requires_selected_exact_id_and_only_changes_one_item(self):
        first = self.save()
        second = self.agent.execute("knowledge_save", {"target": "last_note"}, {"last_note_id": self.note()["id"]})
        missing = self.agent.execute("knowledge_update", {"changes": {"use_agent": False}}, {})
        self.assertEqual(missing["status"], "needs_input")
        result = self.agent.execute("knowledge_update", {"changes": {"use_agent": False, "tags": ["就业"]}},
                                    {"knowledge_id": first["item"]["id"]})
        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["item"]["use_agent"])
        self.assertTrue(self.kb.document(second["item"]["id"])["item"]["use_agent"])
        self.assertEqual(result["state"]["revision"], second["state"]["revision"] + 1)
        unchanged = self.agent.execute("knowledge_update", {"changes": {"use_agent": False}},
                                       {"knowledge_id": first["item"]["id"]})
        self.assertTrue(unchanged["unchanged"])
        self.assertEqual(result["state"]["revision"], unchanged["state"]["revision"])

    def test_archived_enable_does_not_restore_and_explicit_restore_preserves_optout(self):
        first = self.save(use_agent=False)
        context = {"knowledge_id": first["item"]["id"]}
        archived = self.agent.execute("knowledge_update", {"changes": {"active": False}}, context)
        blocked = self.agent.execute("knowledge_update", {"changes": {"use_agent": True}}, context)
        self.assertEqual(blocked["status"], "needs_input")
        self.assertEqual(archived["state"]["revision"], blocked["state"]["revision"])
        self.assertFalse(blocked["item"]["active"])
        restored = self.agent.execute("knowledge_update", {"changes": {"active": True}}, context)
        self.assertTrue(restored["item"]["active"])
        self.assertFalse(restored["item"]["use_agent"])

    def test_revision_race_returns_conflict_and_does_not_retry_or_overwrite(self):
        first = self.save()
        real_update = self.kb.update
        calls = []

        def competing(identifier, changes, expected_revision):
            calls.append(deepcopy(changes))
            real_update(identifier, {"tags": ["另一窗口"]}, expected_revision)
            return real_update(identifier, changes, expected_revision)

        with patch.object(self.kb, "update", side_effect=competing):
            result = self.agent.execute("knowledge_update", {"changes": {"use_agent": False}},
                                        {"knowledge_id": first["item"]["id"]})
        self.assertEqual(result["status"], "conflict")
        self.assertEqual(len(calls), 1)
        final = self.kb.document(first["item"]["id"])["item"]
        self.assertTrue(final["use_agent"])
        self.assertEqual(final["tags"], ["另一窗口"])

    def test_pending_wiki_publication_reports_saved_item_as_partial(self):
        with patch.object(self.kb, "_publish", return_value="pending"):
            result = self.save()
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["state"]["count"], 1)
        self.assertEqual(self.kb.document(result["item"]["id"])["item"]["body"], BODY)
        self.assertIn("正文记录已保存", result["message"])

    def test_invalid_args_cannot_write_or_expand_update_scope(self):
        cases = [
            ("knowledge_save", {"target": "current", "use_agent": "true"}),
            ("knowledge_save", {"target": "all"}),
            ("knowledge_save", {"target": "current", "tags": ["a"] * 11}),
            ("knowledge_search", {"query": ""}),
            ("knowledge_search", {"query": "x" * 201}),
            ("knowledge_search", {"query": "AI", "kind": []}),
            ("knowledge_search", {"query": "AI", "limit": 500}),
            ("knowledge_update", {"changes": {"body": "overwrite"}}),
            ("knowledge_update", {"changes": {"active": 1}}),
            ("knowledge_update", {"id": "kb-" + "a" * 24, "changes": {"active": False}}),
        ]
        for action, args in cases:
            with self.subTest(action=action, args=args):
                self.assertEqual(self.agent.execute(action, args, {"reader_selection": SELECTION})["status"], "needs_input")
        self.assertEqual(self.kb.state()["count"], 0)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
