from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from backend.product.news_publication import (english_publication_options, parse_english_publication_display,
    markdown_date_view, chinese_publication_options, parse_chinese_publication_display)
from backend.product.sector_news_online import publication_options
from backend.product.sector_news_web_import import MACHINE_VERSION, SectorNewsWebImport, normalize_page, web_publication_valid
from backend.product.sector_news_collect import SectorNewsCollector
from tests.test_sector_news_collect import Plans
from tests.test_sector_news_web_import import manifest


class EnglishPublicationTests(unittest.TestCase):
    def options(self, text, day="2026-10-19"):
        return english_publication_options(text, day)

    def page(self, content, option):
        return {"id": "page-en", "url": "https://source.example/report", "title": "Chip investment conditions",
            "publisher_reported": "Source page", "captured_at": "2026-10-19T16:00:00+08:00",
            "raw_page_text": content, "raw_page_sha256": sha256(content.encode()).hexdigest(),
            "body": content, "body_span": {"start": 0, "end": len(content)},
            "publication": deepcopy(option["publication"]), "search_ids": ["search-en"],
            "review_reason": "Exact publication field, timezone and source positions checked."}

    def test_iso_explicit_offset_converts_day_and_preserves_exact_source(self):
        content = "Article\nPublished: 2026-10-18T18:30:14-04:00\nInvestment remains conditional."
        row = self.options(content)[0]
        self.assertTrue(row["eligible"])
        self.assertEqual(row["published_at"], "2026-10-19T06:30:14+08:00")
        self.assertEqual(row["published_date"], "2026-10-19")
        self.assertEqual(row["publication_precision"], "second")
        self.assertEqual(row["publication"]["timezone"], "UTC-04:00")
        proof = row["publication"]
        self.assertEqual(content[proof["start"]:proof["end"]], "2026-10-18T18:30:14-04:00")
        self.assertFalse(self.options(content, "2026-10-18")[0]["eligible"])

    def test_month_names_and_adjacent_label_keep_unicode_positions(self):
        for label, display, expected in (
            ("Published on", "October 19, 2026 10:20 UTC", "2026-10-19T18:20:00+08:00"),
            ("First published", "19 October 2026 at 2:15 PM GMT+08:00", "2026-10-19T14:15:00+08:00"),
            ("Date published", "Oct. 19th, 2026 12:15 AM +0800", "2026-10-19T00:15:00+08:00"),
            ("Publication date", "2026-10-19T01:02Z", "2026-10-19T09:02:00+08:00"),
        ):
            with self.subTest(label=label):
                content = "中文前缀😀\n" + label + ": " + display + "\nArticle."
                row = self.options(content)[0]
                self.assertTrue(row["eligible"])
                self.assertEqual(row["published_at"], expected)
                proof = row["publication"]
                self.assertEqual(content[proof["start"]:proof["end"]], display)

    def test_unknown_timezone_and_calendar_only_are_pending(self):
        for display, precision in (("October 19, 2026", "day"), ("2026-10-19", "day"),
                                   ("October 19, 2026 10:20", "minute"),
                                   ("2026-10-19T10:20:30", "second")):
            with self.subTest(display=display):
                row = self.options("Published: " + display)[0]
                self.assertFalse(row["eligible"])
                self.assertIsNone(row["published_at"])
                self.assertEqual(row["published_date"], "2026-10-19")
                self.assertEqual(row["publication_precision"], precision)
                self.assertEqual(row["publication"]["timezone"], "unknown")

    def test_updated_event_calendar_and_prose_do_not_grant_publication(self):
        for content in (
            "Updated: 2026-10-19T10:20Z", "Edited: October 19, 2026 10:20 UTC",
            "Revised: October 19, 2026 10:20 UTC", "Effective date: 2026-10-19T10:20Z",
            "Event date: 2026-10-19T10:20Z", "October 19, 2026 10:20 UTC",
            "The event was published on October 19, 2026 10:20 UTC.",
            "Published: October 18, 2026\nEvent date: October 19, 2026 10:20 UTC",
        ):
            with self.subTest(content=content):
                self.assertFalse(any(row["eligible"] for row in self.options(content)))
        self.assertTrue(self.options("Published: 2026-10-19T01:00Z\nUpdated: 2026-10-19T02:00Z")[0]["eligible"])

    def test_conflicting_publication_instants_refuse_even_across_days(self):
        text = "First published: 2026-10-18T01:00Z\nPublished: 2026-10-19T01:00Z"
        rows = self.options(text)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["conflict"] and not row["eligible"] for row in rows))
        duplicate = "Published: 2026-10-19T01:00Z\nDate published: October 19, 2026 09:00 +0800"
        self.assertTrue(all(row["eligible"] for row in self.options(duplicate)))

    def test_bad_clock_offsets_and_ambiguous_zones_do_not_become_points(self):
        for value in ("2026-10-19T10:20-00:00", "2026-10-19T10:20+14:30", "2026-10-19T25:20Z",
                      "October 19, 2026 13:20 PM UTC", "2026-02-30T10:20Z", "2026-10-19T10:20 CST"):
            with self.subTest(value=value):
                self.assertFalse(any(row["eligible"] for row in self.options("Published: " + value)))
                with self.assertRaises(ValueError):
                    parse_english_publication_display(value)

    def test_online_options_and_import_recheck_offset_span_and_metadata(self):
        text = "Article\nPublished: October 18, 2026 8:20 PM -0400\nInvestments depend on orders."
        row = next(row for row in publication_options(text, "2026-10-19") if row["eligible"])
        page = self.page(text, row)
        doc = normalize_page(page, "2026-10-19", {"search-en"}, machine=True)
        self.assertEqual(doc["published_at"], "2026-10-19T08:20:00+08:00")
        self.assertTrue(web_publication_valid(doc))
        self.assertEqual(doc["publication_evidence"]["display"], "October 18, 2026 8:20 PM -0400")
        wrong = deepcopy(doc)
        wrong["publication_evidence"]["timezone"] = "UTC+00:00"
        self.assertFalse(web_publication_valid(wrong))
        wrong = deepcopy(doc)
        wrong["published_date"] = "2026-10-18"
        self.assertFalse(web_publication_valid(wrong))
        for field, value in (("timezone", "Asia/Shanghai"), ("start", row["publication"]["start"] + 1)):
            bad = deepcopy(page)
            bad["publication"][field] = value
            with self.assertRaises(ValueError):
                normalize_page(bad, "2026-10-19", {"search-en"}, machine=True)

    def test_import_cannot_promote_unknown_zone_bare_or_updated_date(self):
        for text, display in (
            ("Published: October 19, 2026 10:20", "October 19, 2026 10:20"),
            ("Updated: October 19, 2026 10:20 UTC", "October 19, 2026 10:20 UTC"),
            ("Event: 2026-10-19T10:20Z", "2026-10-19T10:20Z"),
        ):
            with self.subTest(text=text):
                start = text.index(display)
                option = {"publication": {"kind": "published", "display": display, "start": start,
                    "end": start + len(display), "timezone": "UTC+00:00"}}
                with self.assertRaises(ValueError):
                    normalize_page(self.page(text, option), "2026-10-19", {"search-en"}, machine=True)

    def test_immutable_machine_import_reloads_original_english_field(self):
        text = "Article\nFirst published: October 18, 2026 8:20 PM -0400\nChip investment depends on demand."
        row = self.options(text)[0]
        page = self.page(text, row)
        page["search_ids"] = ["search-1"]
        value = manifest([page])
        value["schema_version"] = MACHINE_VERSION
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            collector = SectorNewsCollector(root, Plans(), executor=lambda *_: self.fail("No source calls"))
            imported = SectorNewsWebImport(root, collector).import_manifest(value)
            doc = collector.document(imported["run"]["run_id"], imported["documents"][0]["document_id"])
            self.assertTrue(web_publication_valid(doc))
            self.assertEqual(doc["published_at"], "2026-10-19T08:20:00+08:00")
            self.assertEqual(doc["publication_evidence"]["display"], "October 18, 2026 8:20 PM -0400")
            self.assertEqual(doc["body"], text)


class MarkdownChinesePublicationTests(unittest.TestCase):
    def page(self, text, display):
        start = text.index(display)
        return EnglishPublicationTests.page(self, text, {"publication": {"kind": "published", "display": display,
            "start": start, "end": start + len(display), "timezone": "Asia/Shanghai"}})

    def test_narrow_unescape_has_exact_unicode_raw_mapping_and_display(self):
        raw = "中文😀\\#标题\n发布时间 \\: 2026\\-10\\-19 10\\:49\\:24\n正文\\*和\\n保留。"
        view, spans = markdown_date_view(raw)
        self.assertIn("😀\\#标题", view)
        self.assertIn("正文\\*和\\n保留", view)
        self.assertIn("2026-10-19 10:49:24", view)
        row = chinese_publication_options(raw, "2026-10-19")[0]
        evidence = row["publication"]
        self.assertTrue(row["eligible"])
        self.assertEqual(raw[evidence["start"]:evidence["end"]], r"2026\-10\-19 10\:49\:24")
        self.assertEqual(evidence["display"], r"2026\-10\-19 10\:49\:24")
        self.assertEqual(row["published_at"], "2026-10-19T10:49:24+08:00")
        self.assertEqual(row["publication_precision"], "second")
        for position, (start, end) in enumerate(spans):
            self.assertEqual(markdown_date_view(raw[start:end])[0], view[position])

    def test_portal_and_heading_explicit_labels_but_no_general_prose_prefix(self):
        for text in (r"青岛政务网 发布日期 \: 2026\-10\-19 来源 \: 青岛日报",
                     r"内江市政府网 发布时间\:2026\-10\-19",
                     r"\#\#\# 发布时间：2026\-10\-19 10\:49\:24信息来源：工信微报",
                     r"### 发布时间：2026\-10\-19 10\:49\:24"):
            with self.subTest(text=text):
                row = chinese_publication_options(text, "2026-10-19")[0]
                self.assertTrue(row["eligible"])
                if row["publication_precision"] == "day":
                    self.assertIsNone(row["published_at"])
        for text in (r"公司计划发布日期 \: 2026\-10\-19", r"公司预计会议发布时间 \: 2026\-10\-19",
                     r"青岛政务网 编辑日期 \: 2026\-10\-19", r"青岛政务网 施行日期 \: 2026\-10\-19",
                     r"2026\-10\-19 08\:21", r"来源：证券报2026\-10\-19 08\:21"):
            with self.subTest(text=text):
                self.assertFalse(any(row["eligible"] for row in chinese_publication_options(text, "2026-10-19")))

    def test_escaped_import_rechecks_field_preserves_body_hash_and_no_midnight(self):
        display = r"2026\-10\-19"
        raw = "青岛政务网 发布日期 \\: " + display + " 来源 \\: 青岛日报\n产业链正文。"
        page = self.page(raw, display)
        doc = normalize_page(page, "2026-10-19", {"search-en"}, machine=True)
        self.assertEqual(doc["body"], raw)
        self.assertEqual(doc["body_hash"], sha256(raw.encode()).hexdigest())
        self.assertEqual(doc["publication_evidence"]["display"], display)
        self.assertTrue(web_publication_valid(doc))
        self.assertIsNone(doc["published_at"])
        self.assertEqual(doc["publication_precision"], "day")
        for prefix in ("编辑日期：", "施行日期：", "公司说", ""):
            source = prefix + display + "\n产业链正文。"
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                normalize_page(self.page(source, display), "2026-10-19", {"search-en"}, machine=True)
        # The old human review contract remains valid and stores the exact raw
        # date; it does not become a new automatic eligibility judgment.
        source = display + "\n人工逐篇审阅的正文。"
        self.assertEqual(normalize_page(self.page(source, display), "2026-10-19", {"search-en"}, machine=False)["published_date"], "2026-10-19")

    def test_old_unescaped_machine_header_manifest_remains_readable(self):
        display = "2026-10-19 08:21"
        raw = "来源：证券报\n" + display + "\n原先按机器契约导入的正文。"
        page = self.page(raw, display)
        page["search_ids"] = ["search-1"]
        value = manifest([page]); value["schema_version"] = MACHINE_VERSION
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            collector = SectorNewsCollector(root, Plans(), executor=lambda *_: self.fail("No sources"))
            imported = SectorNewsWebImport(root, collector).import_manifest(value)
            stored = collector.document(imported["run"]["run_id"], imported["documents"][0]["document_id"])
            self.assertEqual(stored["body"], raw)
            self.assertEqual(stored["published_at"], "2026-10-19T08:21:00+08:00")
            self.assertTrue(web_publication_valid(stored))
            self.assertFalse(any(row["eligible"] for row in publication_options(raw, "2026-10-19")))

    def test_conflicting_escaped_fields_and_invalid_calendars_still_refuse(self):
        content = r"发布时间：2026\-10\-19 08\:21" + "\n" + r"发布时间：2026\-10\-19 09\:22"
        self.assertFalse(any(row["eligible"] for row in publication_options(content, "2026-10-19")))
        for display in (r"2026\-02\-30", r"2026\-10\-19 25\:00", r"2026\x2d10\x2d19", r"2026\\-10\\-19"):
            with self.subTest(display=display), self.assertRaises(ValueError):
                parse_chinese_publication_display(display)


if __name__ == "__main__":
    unittest.main()
