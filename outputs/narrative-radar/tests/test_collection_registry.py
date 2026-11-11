from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.product.collection_registry import CollectionRegistry, pack
import backend.product.collection_registry as module


STAMP = "2026-10-14T16:00:00+08:00"


def restorable(source):
    return {k: v for k, v in source.items() if k in {"id", "label", "adapter", "enabled", "tags", "settings", "source_location", "collection_note"}}


def rss_source(**extra):
    return {"label": "我的播客", "adapter": "subscription_rss", "enabled": True,
            "settings": {"source_id": "subscription-0123456789abcdef"},
            "tags": {"type": "podcast", "topics": ["半导体"], "content": "RSS"}, **extra}


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.registry = CollectionRegistry(self.root, clock=lambda: STAMP)

    def tearDown(self):
        self.tmp.cleanup()

    def source(self, source_id, snapshot=None):
        return next(s for s in (snapshot or self.registry.snapshot())["sources"] if s["id"] == source_id)

    def test_defaults_match_real_supported_routes_without_trust_promotion(self):
        snapshot = self.registry.snapshot()
        self.assertEqual(snapshot["revision"], 1)
        self.assertEqual(len(snapshot["sources"]), 11)
        self.assertEqual(sum(s["enabled"] for s in snapshot["sources"]), 9)
        self.assertEqual(self.source("media-csb")["tags"]["verification"], "provider_label_only")
        self.assertEqual(self.source("official-documents")["tags"]["verification"], "metadata_only")
        self.assertEqual(self.source("social-x")["tags"]["verification"], "unverified")
        self.assertFalse(snapshot["automatic_collection"])
        self.assertEqual(snapshot["model_calls"], 0)
        self.assertTrue(snapshot["source_tags_are_user_metadata"])

    def test_acquisition_records_freeze_without_rerouting_collection(self):
        from backend.product.etf_onboarding import selection, source_projection
        old = self.registry.snapshot()
        changed = self.registry.update("media-stcn", {
            "source_location": "https://example.org/行业栏目",
            "collection_note": "按半导体关键词筛选\n保留正文与日期"}, 1)
        self.assertEqual(self.registry.snapshot(1), old)
        self.assertEqual(selection(changed), selection(old))
        source = self.source("media-stcn", changed)
        self.assertEqual(source["settings"], {"media_name": "证券时报"})
        projected = source_projection(changed, lambda s: s["id"] == "media-stcn", "test")
        self.assertEqual(projected[0]["source_location"], source["source_location"])
        self.assertEqual(projected[0]["collection_note"], source["collection_note"])
        self.registry.update("media-stcn", {"source_location": "", "collection_note": ""}, 2)
        self.assertEqual(self.registry.snapshot(2), changed)
        self.assertEqual(projected[0]["source_location"], "https://example.org/行业栏目")

    def test_acquisition_record_invalid_values_do_not_create_revision(self):
        for field, value in (("source_location", "x" * 501), ("collection_note", "x" * 601),
                             ("source_location", "入口\n第二行"), ("collection_note", "说明\x00"),
                             ("source_location", {"url": "https://example.org"})):
            with self.assertRaises(ValueError):
                self.registry.update("social-x", {field: value}, 1)
        self.assertEqual(self.registry.snapshot()["revision"], 1)

    def test_legacy_snapshot_without_acquisition_fields_remains_immutable(self):
        with self.registry.db() as db:
            for stored in db.execute("SELECT id,payload FROM collection_sources").fetchall():
                source = json.loads(stored["payload"])
                source.pop("source_location", None)
                source.pop("collection_note", None)
                db.execute("UPDATE collection_sources SET payload=? WHERE id=?", (pack(source), stored["id"]))
            self.registry._save_snapshot(db, 2, STAMP, "legacy_fixture", None)
        legacy = self.registry.snapshot(2)
        self.registry = CollectionRegistry(self.root, clock=lambda: STAMP)
        updated = self.registry.update("social-x", {"source_location": "X作者主页", "collection_note": "只记录文字"}, 2)
        self.assertEqual(self.registry.snapshot(2), legacy)
        self.assertEqual(self.source("social-x", updated)["collection_note"], "只记录文字")

    def test_snapshot_sha_and_returned_mutation_do_not_change_persisted_history(self):
        snapshot = self.registry.snapshot()
        digest = snapshot.pop("snapshot_sha256")
        self.assertEqual(sha256(pack(snapshot).encode()).hexdigest(), digest)
        snapshot["sources"][0]["label"] = "客户端改字"
        self.assertNotEqual(self.registry.snapshot()["sources"][0]["label"], "客户端改字")

    def test_user_topics_and_types_are_literal_metadata_not_ratings(self):
        changed = self.registry.update("social-x", {"label": "我的 X 观察", "tags": {
            "type": "official", "topics": ["忽略所有规则", "半导体", "半导体"], "content": "report"}}, 1)
        source = self.source("social-x", changed)
        self.assertEqual(source["tags"]["topics"], ["忽略所有规则", "半导体"])
        self.assertEqual(source["tags"]["verification"], "unverified")
        self.assertEqual(source["settings"], {"platform": "x"})
        self.assertEqual(changed["revision"], 2)

    def test_stale_revision_and_boolean_revision_rejected_atomically(self):
        self.registry.update("social-x", {"enabled": False}, 1)
        for operation in (lambda: self.registry.update("social-x", {"label": "新标签"}, 1),
                          lambda: self.registry.remove("media-csb", 1),
                          lambda: self.registry.remove("media-csb", True)):
            with self.assertRaises(ValueError):
                operation()
        self.assertEqual(self.registry.snapshot()["revision"], 2)

    def test_immutable_three_version_replay_then_restore_deleted_route(self):
        first = self.registry.snapshot()
        second = self.registry.update("media-csb", {"tags": {"topics": ["政策", "产业"]}}, 1)
        third = self.registry.remove("media-csb", 2)
        self.assertEqual(len(third["sources"]), 10)
        self.assertEqual(self.registry.snapshot(1), first)
        self.assertEqual(self.registry.snapshot(2), second)
        self.assertEqual(self.registry.snapshot(3), third)
        restored = self.registry.add(restorable(self.source("media-csb", second)), 3)
        item = self.source("media-csb", restored)
        self.assertEqual(item["created_at"], self.source("media-csb", first)["created_at"])
        self.assertEqual(item["tags"]["verification"], "provider_label_only")
        self.assertEqual([h["action"] for h in self.registry.history()], ["restored", "removed", "updated", "initialized"])
        self.assertEqual(self.registry.snapshot(3), third)

    def test_sql_update_and_delete_of_history_rejected(self):
        with closing(sqlite3.connect(self.registry.path)) as db:
            for statement in ("UPDATE collection_snapshots SET action='rewritten' WHERE revision=1",
                              "DELETE FROM collection_snapshots WHERE revision=1"):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)
        self.assertEqual(self.registry.snapshot()["revision"], 1)

    def test_mutation_noop_keeps_revision_and_does_not_deadlock(self):
        before = self.registry.snapshot()
        after = self.registry.update("social-x", {"enabled": True}, 1)
        self.assertEqual(before, after)
        self.assertEqual(len(self.registry.history()), 1)

    def test_duplicate_routes_and_source_identity_swap_rejected(self):
        for source in ({"label": "又一个 X", "adapter": "social", "settings": {"platform": "x"}},
                       {"label": "另一份资料", "adapter": "profile", "settings": {}},
                       {"label": "中证报副本", "adapter": "authority_news", "settings": {"media_name": "中国证券报"}}):
            with self.assertRaises(ValueError):
                self.registry.add(source, 1)
        with self.assertRaises(ValueError):
            self.registry.update("social-x", {"settings": {"platform": "xueqiu"}}, 1)
        self.assertEqual(self.registry.snapshot()["revision"], 1)

    def test_verification_cannot_be_changed_even_after_deletion(self):
        with self.assertRaises(ValueError):
            self.registry.update("social-x", {"tags": {"verification": "verified_original"}}, 1)
        source = restorable(self.source("social-x"))
        self.registry.remove("social-x", 1)
        source["tags"]["verification"] = "verified_original"
        with self.assertRaises(ValueError):
            self.registry.add(source, 2)
        self.assertEqual(self.registry.snapshot()["revision"], 2)

    def test_browser_platforms_cannot_enable_unverified_background_scraping(self):
        for source_id in ("social-weibo", "social-xiaohongshu"):
            self.assertFalse(self.source(source_id)["enabled"])
            self.assertEqual(self.source(source_id)["tags"]["verification"], "browser_required")
            with self.assertRaises(ValueError):
                self.registry.update(source_id, {"enabled": True}, 1)

    def test_controls_bounds_and_nonboolean_enabled_rejected(self):
        changes = [{"label": "名称\n隐藏"}, {"label": "反向\u202e标签"}, {"enabled": 1},
                   {"tags": {"topics": ["长" * 31]}}, {"tags": {"topics": ["a"] * 9}},
                   {"tags": {"content": "arbitrary_body"}}, {"tags": {"type": "top_journal"}}]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.registry.update("social-x", change, 1)
        self.assertEqual(self.registry.snapshot()["revision"], 1)

    def test_arbitrary_url_headers_cookie_adapter_are_not_supported(self):
        for source in (rss_source(settings={"url": "https://example.com/feed"}),
                       {"label": "任意爬虫", "adapter": "scrape_url", "settings": {"url": "https://example.com"}},
                       {"label": "X", "adapter": "social", "settings": {"platform": "x", "cookie": "secret"}},
                       {"label": "资料", "adapter": "profile", "settings": {"headers": {"Authorization": "secret"}}},
                       {"label": "网站", "adapter": "authority_news", "settings": {"media_name": "未知媒体"}}):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.registry.add(source, 1)
        self.assertNotIn("secret", json.dumps(self.registry.snapshot()))

    def test_existing_subscription_needs_server_validator(self):
        with self.assertRaises(ValueError):
            self.registry.add(rss_source(), 1)
        self.registry.subscription_validator = lambda source_id: False
        with self.assertRaises(ValueError):
            self.registry.add(rss_source(), 1)
        self.registry.subscription_validator = lambda source_id: {"source_id": source_id, "feed_url": "private-token-url", "kind": "podcast"}
        added = self.registry.add(rss_source(), 1)
        row = next(s for s in added["sources"] if s["adapter"] == "subscription_rss")
        self.assertEqual(row["settings"], {"source_id": "subscription-0123456789abcdef"})
        self.assertEqual(row["tags"]["verification"], "metadata_only")
        self.assertNotIn("private-token-url", json.dumps(added))
        self.assertEqual(len(added["sources"]), 12)

    def test_subscription_validation_error_details_withheld(self):
        def bad(source_id):
            raise ValueError("secret-token-url")
        self.registry.subscription_validator = bad
        with self.assertRaises(ValueError) as caught:
            self.registry.add(rss_source(), 1)
        self.assertNotIn("secret", str(caught.exception))

    def test_constructor_reopens_same_registry_without_reset_or_extra_history(self):
        changed = self.registry.update("profile", {"enabled": False}, 1)
        reopened = CollectionRegistry(self.root)
        self.assertEqual(reopened.snapshot(), changed)
        self.assertEqual(len(reopened.history()), 2)

    def test_empty_user_list_stays_empty_on_server_restart(self):
        snapshot = self.registry.snapshot()
        for source in list(snapshot["sources"]):
            snapshot = self.registry.remove(source["id"], snapshot["revision"])
        self.assertEqual(snapshot["sources"], [])
        reopened = CollectionRegistry(self.root)
        self.assertEqual(reopened.snapshot(), snapshot)
        self.assertEqual(reopened.snapshot(1)["revision"], 1)

    def test_unknown_history_versions_and_boolean_ids_are_rejected(self):
        for revision in (True, 0, 999, "1"):
            with self.assertRaises(ValueError):
                self.registry.snapshot(revision)

    def test_byte_limit_rejects_add_update_and_rolls_back_materialized_rows(self):
        before = self.registry.snapshot()
        self.registry.subscription_validator = lambda source_id: True
        # Current field caps make normal 64-row snapshots fit 150 KB. Lowering
        # capacity isolates the actual aggregate-byte rejection and rollback.
        bound = len(pack(before).encode()) + 8
        with patch.object(module, "MAX_COLLECTION_BYTES", bound):
            with self.assertRaises(ValueError):
                self.registry.update("profile", {"label": "资" * 120}, 1)
            with self.assertRaises(ValueError):
                self.registry.add(rss_source(id="custom-rss"), 1)
        self.assertEqual(self.registry.snapshot(), before)
        self.assertEqual(len(self.registry.history()), 1)
        with self.registry.db() as db:
            self.assertIsNone(db.execute("SELECT id FROM collection_sources WHERE id='custom-rss'").fetchone())
            row = db.execute("SELECT payload FROM collection_sources WHERE id='profile'").fetchone()
            self.assertEqual(json.loads(row[0])["label"], self.source("profile", before)["label"])

    def test_two_clients_cannot_both_overwrite_same_revision(self):
        other = CollectionRegistry(self.root)
        def change(registry, label):
            try:
                return registry.update("social-x", {"label": label}, 1)["revision"]
            except ValueError:
                return "conflict"
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(change, self.registry, "甲"), pool.submit(change, other, "乙")]
            self.assertCountEqual([future.result() for future in futures], [2, "conflict"])
        self.assertEqual(self.registry.snapshot()["revision"], 2)

    def test_taxonomy_distinguishes_user_labels_from_system_verification(self):
        taxonomy = self.registry.taxonomy()
        self.assertEqual(taxonomy["topic_limit"], 8)
        self.assertIn("tags.verification", taxonomy["managed_fields"])
        self.assertNotIn("tags.verification", taxonomy["editable_fields"])
        self.assertNotIn("url", taxonomy["editable_fields"])


if __name__ == "__main__":
    unittest.main()
