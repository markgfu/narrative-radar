from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.product.knowledge_base import KnowledgeBase, digest, passage_snapshot, search_snapshot
from backend.product.narrative_notes import NarrativeNotes

WHEN = "2026-10-14T20:00:00+08:00"
BODY = "  开头😀。人工智能可能替代部分工作，但就业净影响仍未知。\r\n财报提出条件，不能理解为全面裁员。尾声。 "
SELECTION = {"kind": "evidence", "document_id": "corpus:em:123"}


class KnowledgeBaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.source = {"body": BODY, "body_hash": digest(BODY), "title": "AI与人类工作",
                       "url": "https://example.com/article/123", "source_name": "已保存信源",
                       "selection": SELECTION, "body_kind": "saved_text", "published_at": None,
                       "published_date": "2026-09-22", "time_precision": "day",
                       "edited_at": "2026-09-25T10:00:00+08:00", "captured_at": WHEN, "available_at": WHEN}
        self.calls = []
        def resolver(selection):
            self.calls.append(deepcopy(selection))
            return deepcopy(self.source)
        self.resolver = resolver
        self.notes = NarrativeNotes(self.tmp.name, resolver, None, clock=lambda: WHEN)
        self.kb = KnowledgeBase(self.tmp.name, resolver, self.notes, clock=lambda: WHEN)

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, **changes):
        return self.kb.save(**{"selection": SELECTION, "tags": ["AI", "就业"], "use_agent": True, **changes})

    def note(self, **changes):
        return self.notes.create(**{"kind": "idea", "text": "AI可能替代任务，净就业未知。", "comment": "我的个人判断仍待核。",
                                   "selection": None, "source_start": None, "source_end": None,
                                   "playback_seconds": None, **changes})["note"]

    def test_query_does_not_initialize_raw_wiki_or_call_network_model(self):
        with patch("subprocess.Popen") as model, patch("urllib.request.urlopen") as network:
            self.assertEqual(self.kb.listing()["items"], [])
            snapshot = self.kb.snapshot()
            self.assertEqual(search_snapshot(snapshot, "人工智能")["matches"], [])
            self.assertFalse((self.kb.home / "raw").exists())
            self.assertFalse((self.kb.home / "wiki").exists())
            self.assertFalse(self.kb.state()["initialized"])
            model.assert_not_called(); network.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_save_full_exact_unicode_body_provenance_and_separate_dates(self):
        result = self.save()
        item = result["item"]
        self.assertEqual(item["body"], BODY)
        self.assertEqual(item["body_hash"], digest(BODY))
        self.assertEqual(item["source_selection"], SELECTION)
        self.assertIsNone(item["published_at"])
        self.assertEqual(item["published_date"], "2026-09-22")
        self.assertEqual(item["time_precision"], "day")
        self.assertEqual(item["edited_at"], "2026-09-25T10:00:00+08:00")
        self.assertEqual(item["available_at"], WHEN)
        self.assertFalse(item["market_denominator_eligible"])
        self.assertEqual(item["knowledge_status"], "saved_source_reference_not_compiled_fact")
        self.assertEqual(self.kb.document(item["id"])["item"], item)
        self.assertTrue((self.kb.home / "wiki" / "index.md").is_file())
        self.assertNotIn("_raw_record_file", item)
        self.assertNotIn("body", self.kb.listing()["items"][0])

    def test_first_ingest_preserves_existing_wiki_files_and_logs_append_only(self):
        wiki = self.kb.home / "wiki"
        wiki.mkdir()
        (wiki / "index.md").write_text("# Knowledge Base Index\n\n我的既有研究。\n", encoding="utf8")
        (wiki / "log.md").write_text("# Wiki Log\n\n既有记录。\n", encoding="utf8")
        self.save()
        self.assertIn("我的既有研究。", (wiki / "index.md").read_text(encoding="utf8"))
        before = (wiki / "log.md").read_text(encoding="utf8")
        item = self.kb.listing()["items"][0]
        self.kb.update(item["id"], {"use_agent": False}, 1)
        self.assertTrue((wiki / "log.md").read_text(encoding="utf8").startswith(before))
        card = next((wiki / "saved-sources").glob("*.md")).read_text(encoding="utf8")
        self.assertIn("saved_source_reference_not_compiled_fact", card)
        self.assertIn("../../raw/saved-sources/", card)

    def test_same_identity_version_body_is_idempotent_without_metadata_overwrite(self):
        original = self.save()["item"]
        before = (self.kb.home / "wiki" / "log.md").read_bytes()
        again = self.save(tags=["新的标签"], use_agent=False)
        self.assertTrue(again["already_saved"])
        self.assertEqual(again["item"], original)
        self.assertEqual(again["state"]["revision"], 1)
        self.assertEqual((self.kb.home / "wiki" / "log.md").read_bytes(), before)

    def test_new_source_versions_keep_old_source_and_snapshot(self):
        old = self.save()["item"]
        snapshot = self.kb.snapshot()
        self.source.update(body="人工智能的新版本有不同的解释。", body_hash=digest("人工智能的新版本有不同的解释。"))
        new = self.save()["item"]
        self.assertNotEqual(old["id"], new["id"])
        self.assertNotEqual(old["version_id"], new["version_id"])
        self.assertEqual(self.kb.document(old["id"])["item"]["body"], BODY)
        quote = passage_snapshot(snapshot, old["id"], old["body_hash"], 0, len(BODY))
        self.assertEqual(quote["quote"], BODY)
        with self.assertRaises(ValueError):
            passage_snapshot(snapshot, new["id"], new["body_hash"], 0, 5)

    def test_settings_are_optimistic_versioned_and_snapshot_remains_frozen(self):
        item = self.save()["item"]
        before = self.kb.snapshot()
        changed = self.kb.update(item["id"], {"use_agent": False, "tags": ["就业", "就业"]}, 1)
        self.assertEqual(changed["state"]["revision"], 2)
        self.assertEqual(changed["item"]["tags"], ["就业"])
        self.assertEqual(self.kb.snapshot()["items"], [])
        self.assertEqual(before["items"][0]["use_agent"], True)
        self.assertEqual(len(search_snapshot(before, "工作")["matches"]), 1)
        with self.assertRaises(ValueError):
            self.kb.update(item["id"], {"active": False}, 1)
        with closing(sqlite3.connect(self.kb.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM settings").fetchone()[0], 2)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE settings SET payload='{}' WHERE revision=1")

    def test_archive_recover_and_explicit_context_never_bypass_agent_switch(self):
        item = self.save()["item"]
        self.kb.update(item["id"], {"active": False}, 1)
        self.assertEqual(self.kb.listing()["items"], [])
        self.assertEqual(len(self.kb.listing(kind="archived")["items"]), 1)
        self.assertEqual(self.kb.state()["agent_enabled_count"], 0)
        with self.assertRaises(ValueError):
            self.kb.snapshot(selected_id=item["id"])
        self.kb.update(item["id"], {"active": True}, 2)
        self.assertEqual(self.kb.snapshot(selected_id=item["id"])["items"][0]["id"], item["id"])
        self.assertEqual(self.kb.snapshot(enabled=False, selected_id=item["id"])["items"], [])

    def test_frozen_snapshot_identity_stable_across_read_times(self):
        self.save()
        first = self.kb.snapshot()
        self.kb.clock = lambda: "2026-10-14T20:02:00+08:00"
        second = self.kb.snapshot()
        self.assertNotEqual(first["as_of"], second["as_of"])
        self.assertEqual(first["snapshot_id"], second["snapshot_id"])
        item = second["items"][0]
        self.kb.update(item["id"], {"tags": ["新标签"]}, 1)
        self.assertNotEqual(first["snapshot_id"], self.kb.snapshot()["snapshot_id"])

    def test_chinese_bigrams_ai_aliases_and_sql_literals(self):
        item = self.save()["item"]
        snapshot = self.kb.snapshot()
        for query in ("工作替代", "人工智能与就业", "AI employment", "工作 OR 1=1 --"):
            with self.subTest(query=query):
                result = search_snapshot(snapshot, query)
                self.assertEqual(result["matches"][0]["item_id"], item["id"])
                passage = result["matches"][0]
                self.assertEqual(passage["quote"], BODY[passage["start"]:passage["end"]])
                self.assertLessEqual(len(passage["quote"]), 900)
        self.assertEqual(len(self.kb.listing(query="人工智能", tag="就业")["items"]), 1)
        self.assertEqual(search_snapshot(snapshot, "毫不相关的量子引力")["matches"], [])

    def test_long_sources_are_chunked_unicode_offsets_without_overlapping_duplicates(self):
        body = "😀" * 1000 + "人工智能可能替代工作。" + "尾" * 1300
        self.source.update(body=body, body_hash=digest(body))
        item = self.save()["item"]
        snapshot = self.kb.snapshot()
        results = search_snapshot(snapshot, "人工智能替代工作", limit=4)["matches"]
        self.assertEqual(len(results), 1)
        passage = results[0]
        self.assertEqual(passage["quote"], body[passage["start"]:passage["end"]])
        self.assertIn("人工智能可能替代工作", passage["quote"])
        quote = passage_snapshot(snapshot, item["id"], item["body_hash"], 999, 1014)
        self.assertEqual(quote["quote"], body[999:1014])
        for start, end in ((True, 10), (0, 1201), (-1, 4), (10000, 10001), (5, 5)):
            with self.subTest(start=start), self.assertRaises(ValueError):
                passage_snapshot(snapshot, item["id"], item["body_hash"], start, end)

    def test_podcast_description_is_not_a_spoken_transcript(self):
        self.source.update(selection={"kind": "subscription", "item_id": "item-123", "version_id": "v1"}, feed_kind="podcast", body_kind="feed_description")
        item = self.save(selection=self.source["selection"])["item"]
        self.assertEqual(item["kind"], "podcast")
        self.assertEqual(item["body_kind"], "description_not_transcript")
        self.assertEqual(item["quote_kind"], "podcast_description_not_spoken_quote")
        self.assertEqual(self.kb.listing(kind="podcast")["items"][0]["id"], item["id"])

    def test_immutable_notes_preserve_user_paraphrase_timestamp_and_comment_separately(self):
        self.source.update(selection={"kind": "subscription", "item_id": "item-123", "version_id": "v1"}, feed_kind="podcast")
        note = self.note(kind="podcast_note", text="听到主持人讨论AI影响岗位，具体结论待核。", selection=self.source["selection"], playback_seconds=70.25)
        calls_before = len(self.calls)
        item = self.save(selection={"kind": "note", "id": note["id"]})["item"]
        self.assertEqual(len(self.calls), calls_before)
        self.assertEqual(item["body"], note["text"])
        self.assertNotIn(note["comment"], item["body"])
        self.assertEqual(item["body_kind"], "user_hearing_paraphrase")
        self.assertEqual(item["quote_kind"], "user_hearing_paraphrase")
        self.assertEqual(item["provenance"]["playback_seconds"], 70.25)
        self.assertEqual(item["provenance"]["comment"], note["comment"])
        self.assertEqual(item["title"], "AI与人类工作 · 听后随记")

    def test_saved_note_retains_full_origin_offsets_but_body_is_only_the_clip(self):
        start, end = BODY.index("人工智能"), BODY.index("。尾声")
        note = self.note(kind="saved_excerpt", text=BODY[start:end], selection=SELECTION, source_start=start, source_end=end)
        item = self.save(selection={"kind": "note", "id": note["id"]})["item"]
        self.assertEqual(item["body"], BODY[start:end])
        self.assertEqual(item["provenance"]["source_start"], start)
        self.assertEqual(item["provenance"]["note_source"]["body_hash"], digest(BODY))
        self.assertEqual(item["source_selection"], {"kind": "note", "id": note["id"]})
        self.assertEqual(item["title"], "AI与人类工作 · 摘录")

    def test_empty_tag_all_filter_preview_and_global_tags(self):
        body = "人工智能" + "后续原文" * 60
        self.source.update(body=body, body_hash=digest(body))
        item = self.save()["item"]
        self.assertEqual(len(item["preview"]), 240)
        result = self.kb.listing(query="没有相关字词", tag="")
        self.assertEqual(result["count"], 0)
        self.assertEqual(result["tags"], ["AI", "就业"])
        self.assertEqual(self.kb.listing(tag="")["count"], 1)

    def test_tags_recall_in_library_and_snapshot_without_fabricating_a_source_quote(self):
        item = self.save(tags=["量子纠错"])["item"]
        self.assertNotIn("量子纠错", item["title"] + item["body"])
        self.assertEqual(self.kb.listing(query="量子纠错")["items"][0]["id"], item["id"])
        match = search_snapshot(self.kb.snapshot(), "量子纠错")["matches"][0]
        self.assertEqual(match["item_id"], item["id"])
        self.assertEqual(match["match_basis"], ["tags"])
        self.assertTrue(match["metadata_only_match"])
        self.assertEqual(match["quote"], BODY[match["start"]:match["end"]])
        self.assertNotIn("量子纠错", match["quote"])
        self.assertEqual(match["body_hash"], digest(BODY))

    def test_retagging_changes_current_recall_but_preserves_frozen_tag_scope(self):
        item = self.save(tags=["量子纠错"])["item"]
        frozen = self.kb.snapshot()
        self.kb.update(item["id"], {"tags": ["航天卫星"]}, 1)
        self.assertEqual(self.kb.listing(query="量子纠错")["items"], [])
        self.assertEqual(self.kb.listing(query="航天卫星")["items"][0]["id"], item["id"])
        current = self.kb.snapshot()
        self.assertEqual(search_snapshot(current, "量子纠错")["matches"], [])
        self.assertEqual(search_snapshot(current, "航天卫星")["matches"][0]["match_basis"], ["tags"])
        self.assertEqual(search_snapshot(frozen, "量子纠错")["matches"][0]["item_id"], item["id"])
        self.assertEqual(frozen["items"][0]["body_hash"], current["items"][0]["body_hash"])

    def test_failed_sqlite_ingest_does_not_publish_uncommitted_index_or_log(self):
        original = self.save()["item"]
        index = self.kb.home / "wiki" / "index.md"
        log = self.kb.home / "wiki" / "log.md"
        index_before, log_before = index.read_bytes(), log.read_bytes()
        self.source.update(body="新的人工智能来源，不应显示保存成功。", body_hash=digest("新的人工智能来源，不应显示保存成功。"))
        with patch("backend.product.knowledge_base._add_chunks", side_effect=sqlite3.IntegrityError("FTS insertion failed")), self.assertRaises(sqlite3.IntegrityError):
            self.save()
        self.assertEqual(index.read_bytes(), index_before)
        self.assertEqual(log.read_bytes(), log_before)
        self.assertEqual(self.kb.state()["count"], 1)
        self.assertEqual(self.kb.state()["revision"], 1)
        self.assertEqual(self.kb.listing()["items"][0]["id"], original["id"])
        # A retry creates a new immutable raw version and publishes only that
        # committed record, rather than promoting the orphan failed attempt.
        result = self.save()
        self.assertEqual(result["state"]["count"], 2)
        self.assertEqual(index.read_text(encoding="utf8").count("[Saved reference]"), 2)

    def test_post_commit_wiki_interruption_preserves_source_and_retry_repairs_once(self):
        with patch.object(self.kb, "_wiki_index", side_effect=OSError("interrupted publication")):
            result = self.save()
        self.assertEqual(result["wiki_sync_status"], "pending")
        self.assertEqual(result["state"]["count"], 1)
        self.assertEqual(self.kb.document(result["item"]["id"])["item"]["body"], BODY)
        repaired = self.save()
        self.assertTrue(repaired["already_saved"])
        self.assertEqual(repaired["wiki_sync_status"], "complete")
        self.assertEqual(repaired["item"]["id"], result["item"]["id"])
        again = self.save()
        self.assertEqual(again["state"]["revision"], 1)
        log = (self.kb.home / "wiki" / "log.md").read_text(encoding="utf8")
        self.assertEqual(log.count("- Operation: ingest:"), 1)
        self.assertEqual((self.kb.home / "wiki" / "index.md").read_text(encoding="utf8").count("[Saved reference]"), 1)

    def test_credentials_extras_are_not_stored_and_sensitive_source_links_are_omitted(self):
        self.source.update(cookie="not to save", headers={"Authorization": "private"}, url="https://example.com/article?auth_token=private")
        item = self.save()["item"]
        self.assertIsNone(item["url"])
        self.assertNotIn("cookie", str(item).lower())
        self.assertNotIn("authorization", str(item).lower())
        self.source["selection"] = {**SELECTION, "cookie": "private"}
        with self.assertRaises(ValueError):
            self.save()

    def test_future_source_and_naive_times_do_not_become_exante_knowledge(self):
        self.source["available_at"] = "2026-10-15T00:00:00+08:00"
        with self.assertRaises(ValueError):
            self.save()
        self.source.update(available_at=WHEN, published_at="2026-09-22T12:00:00", published_date="2026-02-30", time_precision="invented")
        item = self.save()["item"]
        self.assertIsNone(item["published_at"])
        self.assertIsNone(item["published_date"])
        self.assertIsNone(item["time_precision"])
        self.kb.clock = lambda: "2026-10-14T19:00:00+08:00"
        self.assertEqual(self.kb.snapshot()["items"], [])

    def test_raw_record_markdown_and_source_card_tampering_are_rejected(self):
        for location, extension in (("raw", "json"), ("raw", "md"), ("wiki", "md")):
            with self.subTest(location=location, extension=extension):
                result = self.save()
                path = next((self.kb.home / location / "saved-sources").glob("*." + extension))
                before = path.read_bytes()
                path.write_bytes(before + b"tamper")
                try:
                    with self.assertRaises(ValueError):
                        self.kb.document(result["item"]["id"])
                    with self.assertRaises(ValueError):
                        self.kb.snapshot()
                finally:
                    path.write_bytes(before)

    def test_snapshot_hash_scope_and_availability_checks_reject_tampering(self):
        self.save()
        for key, value in (("body", "伪造原文"), ("use_agent", False), ("active", False), ("available_at", "2026-10-15T00:00:00+08:00")):
            snapshot = self.kb.snapshot()
            snapshot["items"][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                search_snapshot(snapshot, "AI")
        snapshot = self.kb.snapshot()
        with self.assertRaises(ValueError):
            passage_snapshot(snapshot, snapshot["items"][0]["id"], "0" * 64, 0, 5)

    def test_limits_exact_shapes_and_invalid_switches(self):
        for changes in ({"use_agent": 1}, {"tags": ["x"] * 11}, {"tags": ["x" * 41]}, {"folder": "x" * 81}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.save(**changes)
        self.source.update(body="x" * 200001, body_hash=digest("x" * 200001))
        with self.assertRaises(ValueError):
            self.save()
        self.source.update(body=BODY, body_hash=digest(BODY))
        item = self.save()["item"]
        for changes in ({"body": "changed"}, {"use_agent": 1}, {"active": "yes"}, {}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.kb.update(item["id"], changes, 1)
        with patch("backend.product.knowledge_base.MAX_ITEMS", 1), self.assertRaises(ValueError):
            self.source.update(body="第二份材料", body_hash=digest("第二份材料"))
            self.save()
        with patch("backend.product.knowledge_base.MAX_TOTAL_BYTES", len(BODY.encode("utf8"))), self.assertRaises(ValueError):
            self.save()
        for limit in (True, 0, 13, "4"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                search_snapshot(self.kb.snapshot(), "AI", limit)

    def test_simultaneous_saves_are_idempotent_and_revision_has_no_duplicate(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.save(), range(2)))
        self.assertEqual({result["item"]["id"] for result in results}, {results[0]["item"]["id"]})
        self.assertEqual(sorted(result["already_saved"] for result in results), [False, True])
        self.assertEqual(self.kb.state()["revision"], 1)
        self.assertEqual(self.kb.state()["count"], 1)


if __name__ == "__main__":
    unittest.main()
