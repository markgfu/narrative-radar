from copy import deepcopy
from contextlib import closing
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.product.sector_news_brief import SectorNewsBrief, MAX_QUOTE, _quote


CN = timezone(timedelta(hours=8))
RUN = "sector-run-" + "a" * 32
PLAN = "sector-plan-" + "b" * 32
DAY = "2026-10-19"


def document(number=1, **changes):
    body = "半导体公司表示，晶圆设备订单增长12.5%，但订单并不等于已经确认的收入；上述预测以客户按计划投产为条件。" * 2
    value = {"document_id": "sector-doc-" + f"{number:032x}", "article_id": "article-" + str(number),
        "title": "晶圆设备公司披露订单进展", "url": "https://finance.eastmoney.com/a/202610190000001.html",
        "body": body, "body_hash": sha256(body.encode()).hexdigest(), "publisher_reported": "上海证券报·中国证券网",
        "body_status": "captured_text_completeness_unverified", "body_complete": False,
        "published_at": "2026-10-19T09:00:00+08:00", "published_at_reported": "2026-10-19T09:00:11+08:00",
        "page_search_minute_matches": True, "publication_basis": "search_plus_page_minute_agreement",
        "publication_precision": "second_provider_plus_page_minute_agreement", "page_publication_display": "2026年10月19日 09:00",
        "edited_at": None, "captured_at": "2026-10-19T10:00:00+08:00", "gaps": ["fulltext_completeness_unverified"]}
    value.update(changes)
    if "body" in changes and "body_hash" not in changes:
        value["body_hash"] = sha256(value["body"].encode()).hexdigest()
    return value


class Collector:
    def __init__(self, docs=None):
        self.docs = docs if docs is not None else [document()]
        self.run = {"run_id": RUN, "plan_id": PLAN, "plan_hash": "c" * 64,
            "profile": {"sector_id": "semiconductor", "etf_tickers": ["159995.SZ"]},
            "window": {"start": "2026-10-12T10:00:00+08:00", "cutoff": "2026-10-19T10:30:00+08:00"},
            "status": "partial", "finished_at": "2026-10-19T10:15:00+08:00"}
        self.reads = []

    def view(self, run_id):
        self.reads.append(("view", run_id))
        return {"run": deepcopy(self.run), "documents": [{key: val for key, val in row.items() if key != "body"} for row in self.docs],
            "coverage": {"coverage_complete": False, "candidate_count": len(self.docs)}, "gaps": [{"code": "bounded_search_not_research_denominator"}]}

    def document(self, run_id, document_id):
        self.reads.append(("document", run_id, document_id))
        return deepcopy(next(row for row in self.docs if row["document_id"] == document_id))


class SectorNewsBriefTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.collector = Collector()
        self.clock = lambda: datetime(2026, 10, 19, 10, 30, tzinfo=CN)
        self.service = SectorNewsBrief(self.root, self.collector, clock=self.clock)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, **kwargs):
        return self.service.build(RUN, DAY, **kwargs)

    def test_build_exact_original_with_numbers_negation_and_source_clock(self):
        value = self.build()
        item = value["sections"][0]["items"][0]
        self.assertEqual(value["status"], "ready")
        self.assertEqual(value["coverage"]["included_article_count"], 1)
        self.assertEqual(item["summary"], self.collector.docs[0]["body"])
        quote = item["quotes"][0]
        self.assertEqual(quote["quote"], self.collector.docs[0]["body"][quote["start"]:quote["end"]])
        self.assertIn("12.5%", quote["quote"])
        self.assertIn("并不等于", quote["quote"])
        self.assertIn("以客户按计划投产为条件", quote["quote"])
        self.assertFalse(item["body_complete"])
        self.assertEqual(item["published_at"], "2026-10-19T09:00:00+08:00")
        self.assertEqual(value["model_calls"], 0)
        self.assertFalse(value["research_denominator_eligible"])
        self.assertFalse(value["metric_eligible"])
        self.assertFalse(value["investment_advice"])
        self.assertEqual(item["classification_basis"], "literal_keyword_routing_not_semantic_review")

    def test_provider_only_capture_time_edit_time_and_old_text_never_become_today(self):
        self.collector.docs = [
            document(1, body="", published_at=None, page_search_minute_matches=False, search_excerpt="检索摘要说今天发布12%增长"),
            document(2, published_at=None, edited_at="2026-10-19T09:50:00+08:00", page_search_minute_matches=False),
            document(3, published_at="2026-10-18T23:59:00+08:00"),
            document(4, published_at="2026-10-19T09:00:00", page_search_minute_matches=True)]
        value = self.build()
        self.assertEqual(value["status"], "insufficient_checked_text")
        self.assertEqual(value["sections"], [])
        self.assertEqual(value["coverage"]["excluded_count"], 4)
        self.assertNotIn("检索摘要说", json.dumps(value, ensure_ascii=False))

    def test_day_is_shanghai_not_raw_utc_calendar(self):
        self.collector.docs = [document(published_at="2026-10-18T23:30:00+00:00")]
        value = self.build()
        self.assertEqual(value["coverage"]["included_article_count"], 1)
        self.assertEqual(value["sections"][0]["items"][0]["published_day"], DAY)

    def test_frozen_explicit_selection_excludes_broad_marketing_without_rewriting_it(self):
        self.collector.docs = [document(1), document(2, title="某消费品营销软文提半导体", url="https://finance.eastmoney.com/a/202610190000002.html")]
        selected = [self.collector.docs[0]["document_id"]]
        value = self.build(document_ids=selected, selection_reason="保留产业信息，排除仅泛提半导体的营销稿。")
        self.assertEqual(value["selection"]["document_ids"], selected)
        self.assertIn("排除", value["selection"]["reason"])
        self.assertEqual(value["coverage"]["included_article_count"], 1)
        self.assertEqual(value["excluded"][0]["reasons"], ["not_selected_for_editorial_brief"])
        self.assertEqual(self.collector.docs[1]["title"], "某消费品营销软文提半导体")
        other = self.build(document_ids=[])
        self.assertNotEqual(other["brief_id"], value["brief_id"])
        self.assertEqual(other["coverage"]["included_article_count"], 0)

    def test_unknown_duplicate_or_bad_selected_ids_are_rejected(self):
        doc_id = self.collector.docs[0]["document_id"]
        for ids in ([doc_id, doc_id], ["sector-doc-" + "f" * 32], ["../../file"], "all", [[]]):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                self.build(document_ids=ids)

    def test_same_evidence_is_idempotent_and_read_does_not_build(self):
        self.assertIsNone(self.service.latest())
        self.assertIsNone(self.service.for_run(RUN))
        self.assertEqual(self.collector.reads, [])
        first = self.build()
        self.assertEqual(first, self.build())
        self.assertEqual(first, self.service.latest())
        self.assertEqual(first, self.service.get(first["brief_id"]))
        self.assertEqual(first, self.service.for_run(RUN))
        with closing(sqlite3.connect(self.service.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sector_news_briefs").fetchone()[0], 1)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE sector_news_briefs SET day='2026-10-18'")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM sector_news_briefs")

    def test_changed_body_hash_is_rejected_before_any_new_brief(self):
        self.collector.docs[0]["body"] += "后改文字"
        with self.assertRaisesRegex(ValueError, "哈希"):
            self.build()
        with closing(sqlite3.connect(self.service.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sector_news_briefs").fetchone()[0], 0)

    def test_saved_brief_checks_current_source_snapshot(self):
        first = self.build()
        self.collector.docs[0]["published_at"] = "2026-10-18T09:00:00+08:00"
        with self.assertRaisesRegex(ValueError, "采集证据"):
            self.service.get(first["brief_id"])

    def test_recomputed_output_hash_cannot_hide_fabricated_or_misaligned_quote(self):
        value = self.build()
        value["sections"][0]["items"][0]["summary"] = "虚构芯片已经涨价30%"
        with self.assertRaisesRegex(ValueError, "引文"):
            self.service._validate(value, self.collector.docs)

    def test_output_schema_rejects_source_upgrade_freeform_summary_and_arbitrary_group(self):
        for field, replacement in (("source", "已经核实的原始媒体"), ("fact_independently_verified", True),
                ("body_complete", True), ("classification_basis", "model_certified")):
            value = self.build()
            value["sections"][0]["items"][0][field] = replacement
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.service._validate(value, self.collector.docs)
        value = self.build()
        value["overview"] = "芯片价格已经上涨，ETF明天会上涨。"
        with self.assertRaisesRegex(ValueError, "概览"):
            self.service._validate(value, self.collector.docs)
        value = self.build()
        value["sections"][0]["id"] = "investment_advice"
        with self.assertRaisesRegex(ValueError, "固定目录"):
            self.service._validate(value, self.collector.docs)
        value = self.build()
        value["sections"][0]["items"][0]["quotes"][0]["start"] = True
        with self.assertRaisesRegex(ValueError, "引文"):
            self.service._validate(value, self.collector.docs)

    def test_one_article_multiple_saved_versions_are_not_counted_twice(self):
        old = document(1, body="旧保存正文。", captured_at="2026-10-19T09:10:00+08:00")
        new = document(2, body="新保存正文。", article_id=old["article_id"], captured_at="2026-10-19T09:20:00+08:00")
        self.collector.docs = [old, new]
        value = self.build()
        self.assertEqual(value["coverage"]["included_article_count"], 1)
        self.assertEqual(value["sections"][0]["items"][0]["summary"], "新保存正文。")
        self.assertEqual(value["excluded"][0]["reasons"], ["same_article_other_saved_version"])

    def test_unbound_sector_or_running_run_cannot_generate(self):
        self.collector.run["profile"] = {"sector_id": "low_altitude", "etf_tickers": []}
        with self.assertRaisesRegex(ValueError, "半导体"):
            self.build()
        self.collector.run["profile"] = {"sector_id": "semiconductor", "etf_tickers": ["159995.SZ"]}
        self.collector.run["status"] = "running"
        with self.assertRaisesRegex(ValueError, "采集结束"):
            self.build()

    def test_safe_source_url_required_for_included_entry(self):
        for url in ("javascript:alert(1)", "http://127.0.0.1/private", "https://host.example/a?auth=SECRET"):
            self.collector.docs = [document(url=url)]
            value = self.build()
            self.assertEqual(value["coverage"]["included_article_count"], 0)
            self.assertIn("missing_safe_source_url", value["excluded"][0]["reasons"])

    def test_whole_unicode_paragraph_is_preserved_and_oversized_is_not_sliced(self):
        body = "小标题\n\n  😀" + "条件和数字12.5%，并不承诺盈利。" * 50 + "  \n下一段"
        quote = _quote(body)
        self.assertEqual(quote["quote"], body[quote["start"]:quote["end"]])
        self.assertEqual(quote["quote"], body.splitlines()[2].strip())
        self.collector.docs = [document(body="同" * (MAX_QUOTE + 1))]
        value = self.build()
        self.assertEqual(value["coverage"]["included_article_count"], 0)
        self.assertIn("whole_paragraph_exceeds_display_limit", value["excluded"][0]["reasons"])

    def test_dates_require_full_day_and_read_never_creates_for_another_day(self):
        for day in ("10-19", "2026-02-30", "2026-10-19T00:00:00", None):
            if day is None:
                continue
            with self.subTest(day=day), self.assertRaises(ValueError):
                self.service.build(RUN, day)
        self.build()
        self.assertIsNone(self.service.latest(day="2026-10-18"))

    def test_selection_reason_is_frozen_and_bound_to_its_result(self):
        first = self.build(selection_reason="原文已核对，保留。")
        second = self.build(selection_reason="第二次编辑选择说明。")
        self.assertNotEqual(first["brief_id"], second["brief_id"])
        self.assertEqual(self.service.for_run(RUN), second)
        self.assertEqual(self.service.get(first["brief_id"])["selection"]["reason"], "原文已核对，保留。")
        with self.assertRaises(ValueError):
            self.build(selection_reason="x" * 2001)

    def test_inline_anchor_newlines_keep_the_final_sector_clause_and_source_offsets(self):
        body = "上证报中国证券网讯 10月19日，创业板指、科创综指盘中跌超2%。截至10时16分，沪指跌0.51%，深证成指跌1.10%，创业板指跌2.09%，科创综指跌2.74%。算力硬件、\n半导体\n芯片、\n房地产服务\n等板块跌幅居前。\n（文章来源：上海证券报·中国证券网）"
        quote = _quote(body)
        self.assertTrue(quote["quote"].endswith("等板块跌幅居前。"))
        self.assertIn("半导体\n芯片", quote["quote"])
        self.assertEqual(quote["quote"], body[quote["start"]:quote["end"]])
        self.assertNotIn("文章来源", quote["quote"])

    def test_long_sentence_is_never_cut_and_short_complete_source_can_be_used(self):
        with self.assertRaises(ValueError):
            _quote("数字12.5%" + "条件" * MAX_QUOTE + "不适用。")
        quote = _quote("短句。\n" + "长" * (MAX_QUOTE + 1))
        self.assertEqual(quote["quote"], "短句。")

    def test_explicit_excerpt_spans_are_frozen_and_cannot_bypass_date_hash_or_boundary(self):
        body = "第一句是宏观背景。\n更值得关注的是，6家公司均来自\n半导体\n产业链，但业绩预告并非已实现业绩。\n（文章来源：证券报）"
        doc = document(body=body)
        self.collector.docs = [doc]
        start = body.index("更值得关注")
        end = body.index("（文章来源") - 1
        spans = {doc["document_id"]: {"start": start, "end": end}}
        result = self.build(document_ids=[doc["document_id"]], excerpt_spans=spans)
        self.assertEqual(result["selection"]["excerpt_spans"], spans)
        self.assertEqual(result["sections"][0]["items"][0]["summary"], body[start:end])
        self.assertEqual(result, self.service.get(result["brief_id"]))
        for invalid in ({doc["document_id"]: {"start": start + 1, "end": end}},
                        {doc["document_id"]: {"start": start, "end": end - 1}},
                        {doc["document_id"]: {"start": True, "end": end}}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.build(excerpt_spans=invalid)
        self.collector.docs[0]["published_at"] = None
        self.assertEqual(self.build(excerpt_spans=spans)["coverage"]["included_article_count"], 0)

    @unittest.skipUnless((Path(__file__).resolve().parents[1] / '.private-social/sector-news/v57/saved-documents.json').is_file(), 'Needs locally saved real v57 documents; no network')
    def test_five_real_saved_articles_have_complete_exact_source_sentence_excerpts(self):
        saved = Path(__file__).resolve().parents[1] / '.private-social/sector-news/v57/saved-documents.json'
        docs = json.loads(saved.read_text(encoding='utf8'))
        self.assertEqual(len(docs), 5)
        for doc in docs:
            with self.subTest(title=doc['title']):
                quote = _quote(doc['body'])
                self.assertEqual(quote['quote'], doc['body'][quote['start']:quote['end']])
                self.assertTrue(quote['quote'].endswith(('。', '！', '？', '!', '?')))
                self.assertFalse(quote['quote'].endswith(('、', '，')))
                self.assertEqual(sha256(doc['body'].encode()).hexdigest(), doc['body_hash'])
                if doc['document_id'] == 'sector-doc-7fa7acfcff5a7bafc979281bbf1b2803':
                    self.assertTrue(quote['quote'].endswith('等板块跌幅居前。'))

    def publish(self, items=None, **kwargs):
        doc = self.collector.docs[0]
        args = {"run_id": RUN, "day": DAY,
            "items": items if items is not None else [{"document_id": doc["document_id"],
                "summary": "公司披露订单变化，并提示预测依赖客户投产计划，不能直接视为已实现收入。",
                "short_quote": {"start": 0, "end": 20}}],
            "headline": "半导体企业订单与生产进展", "overview": "今日材料涉及企业订单进展；报道中的预测条件仍需留意。",
            "review_reason": "Codex逐篇阅读已保存原文，保留原文的条件和预测口径，不推断ETF涨跌。"}
        args.update(kwargs)
        return self.service.publish_reviewed(**args)

    def test_reviewed_summary_keeps_short_quote_and_explicit_uncertified_editor_identity(self):
        result = self.publish()
        item = result["sections"][0]["items"][0]
        self.assertEqual(result["generation_mode"], "reviewed_source_summary")
        self.assertEqual(item["summary_kind"], "reviewed_source_summary")
        self.assertNotEqual(item["summary"], item["quotes"][0]["quote"])
        self.assertLessEqual(len(item["quotes"][0]["quote"]), 25)
        for value in (result, item):
            self.assertEqual(value["reviewer"], "codex_editor")
            self.assertFalse(value["semantic_support_automatically_certified"])
        self.assertEqual(item["title"], self.collector.docs[0]["title"])
        self.assertEqual(item["source_url"], self.collector.docs[0]["url"])
        self.assertEqual(item["published_at"], self.collector.docs[0]["published_at"])
        self.assertEqual(result, self.service.get(result["brief_id"]))
        self.assertEqual(result, self.service.for_run(RUN))

    def test_publishing_reviewed_preserves_original_deterministic_receipt(self):
        old = self.build()
        reviewed = self.publish()
        self.assertNotEqual(old["brief_id"], reviewed["brief_id"])
        self.assertEqual(self.service.get(old["brief_id"]), old)
        self.assertEqual(self.publish(), reviewed)
        changed = self.publish(overview="修改后的编辑概览，仍保留原文条件。")
        self.assertNotEqual(changed["evidence_hash"], reviewed["evidence_hash"])
        self.assertEqual(self.service.get(reviewed["brief_id"]), reviewed)

    def test_reviewed_input_cannot_supply_its_own_title_date_or_source(self):
        doc_id = self.collector.docs[0]["document_id"]
        item = {"document_id": doc_id, "summary": "编辑综述。", "short_quote": {"start": 0, "end": 10}}
        for key in ("title", "published_at", "source", "body_hash", "reviewer"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.publish(items=[{**item, key: "注入值"}])

    def test_reviewed_cannot_promote_missing_or_provider_only_date_old_text_or_changed_body(self):
        for changes in ({"published_at": None}, {"page_search_minute_matches": False},
                {"published_at": "2026-10-18T10:00:00+08:00"}, {"body": "", "body_hash": sha256(b"").hexdigest()},
                {"body_hash": "a" * 64}):
            self.collector.docs = [document(**changes)]
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.publish()

    def test_reviewed_caps_duplicates_invalid_spans_and_required_reason(self):
        doc_id = self.collector.docs[0]["document_id"]
        item = {"document_id": doc_id, "summary": "编辑综述。", "short_quote": {"start": 0, "end": 10}}
        invalid = [[], [item, item], [{**item, "summary": "x" * 401}],
            [{**item, "short_quote": {"start": 0, "end": 26}}],
            [{**item, "short_quote": {"start": True, "end": 10}}],
            [{**item, "short_quote": {"start": 9999, "end": 10000}}]]
        for items in invalid:
            with self.subTest(items=items), self.assertRaises(ValueError):
                self.publish(items=items)
        for changes in ({"review_reason": ""}, {"overview": "x" * 501}, {"headline": "x" * 501}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.publish(**changes)

    def test_reviewed_schema_rejects_changed_edit_false_certification_and_frozen_span(self):
        value = self.publish()
        for field, replacement in (("summary", "并非冻结编辑综述"), ("reviewer", "human_gold"),
                ("semantic_support_automatically_certified", True)):
            changed = deepcopy(value)
            changed["sections"][0]["items"][0][field] = replacement
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.service._validate(changed, self.collector.docs)
        changed = deepcopy(value)
        changed["overview"] = "没有冻结的概览。"
        with self.assertRaises(ValueError):
            self.service._validate(changed, self.collector.docs)
        changed = deepcopy(value)
        changed["sections"][0]["items"][0]["quotes"][0]["start"] = 1
        with self.assertRaises(ValueError):
            self.service._validate(changed, self.collector.docs)

    def inherited_receipt_fixture(self):
        self.collector.docs = [document(index, url=f'https://finance.eastmoney.com/a/20261019{index:07d}.html')
            for index in range(1, 13)]
        items = [{'document_id': doc['document_id'], 'summary': '公司提示订单依赖客户投产条件，不能视为已实现收入。',
            'short_quote': {'start': 0, 'end': 20}} for doc in self.collector.docs]
        prior = self.publish(items=items)
        reference = {'brief_id': prior['brief_id'], 'brief_hash': prior['hash'], 'original_reviewer': prior['reviewer']}
        refs = {item['document_id']: deepcopy(reference) for item in items}
        current = self.service.publish_machine(RUN, DAY, items, '当日企业进展', '公司说明订单进展及相关条件。',
            {item['document_id']: 'event-' + str(index) for index, item in enumerate(items)}, refs)
        return prior, current

    def test_inherited_prior_receipt_is_memoized_once_per_get_never_across_reads(self):
        prior, current = self.inherited_receipt_fixture()
        statements = []; original_connect = sqlite3.connect
        def traced_connect(*args, **kwargs):
            db = original_connect(*args, **kwargs)
            db.set_trace_callback(statements.append)
            return db
        with patch('backend.product.sector_news_brief.sqlite3.connect', side_effect=traced_connect):
            self.assertEqual(self.service.get(current['brief_id']), current)
            reads = [sql for sql in statements if sql.startswith('SELECT payload,payload_hash FROM sector_news_briefs')]
            self.assertEqual(len(reads), 1)
            self.assertIn(prior['brief_id'], reads[0])
            self.assertEqual(self.service.get(current['brief_id']), current)
            reads = [sql for sql in statements if sql.startswith('SELECT payload,payload_hash FROM sector_news_briefs')]
            self.assertEqual(len(reads), 2)
        # A later read must recheck bytes; the request-local memo must not hide
        # a changed prior receipt even though this service instance is reused.
        with closing(sqlite3.connect(self.service.path)) as db:
            db.execute('DROP TRIGGER sector_news_briefs_no_update')
            db.execute('UPDATE sector_news_briefs SET payload=? WHERE brief_id=?', ('{}', prior['brief_id']))
            db.commit()
        with self.assertRaises(ValueError): self.service.get(current['brief_id'])

    def test_inherited_memo_still_checks_each_reference_summary_and_quote(self):
        _, current = self.inherited_receipt_fixture()
        last = list(current['editorial_input']['inherited_summaries'])[-1]
        for target, field, replacement in (('reference', 'brief_hash', '0' * 64),
                ('reference', 'original_reviewer', 'wrong_reviewer'), ('item', 'summary', '这段不是原稿摘要'),
                ('quote', 'quote', '这段不是原始短引'), ('quote', 'start', 1)):
            value = deepcopy(current)
            item = next(item for section in value['sections'] for item in section['items'] if item['quotes'][0]['document_id'] == last)
            selected = value['editorial_input']['inherited_summaries'][last] if target == 'reference' else item if target == 'item' else item['quotes'][0]
            selected[field] = replacement
            with self.subTest(target=target, field=field):
                with self.assertRaises(ValueError): self.service._validate_inherited_summaries(value)

    def test_latest_reference_is_receipt_only_and_full_get_still_checks_current_sources(self):
        value = self.publish(); self.collector.reads.clear()
        with (patch.object(self.collector, 'view', side_effect=AssertionError('No source view')),
                patch.object(self.collector, 'document', side_effect=AssertionError('No source document'))):
            reference = self.service.latest_reference('semiconductor', DAY)
        self.assertEqual(reference['brief_id'], value['brief_id'])
        self.assertEqual(reference['run_id'], RUN)
        self.assertEqual(reference['etf_tickers'], ['159995.SZ'])
        self.assertTrue(reference['receipt_hash_verified'])
        self.assertFalse(reference['source_evidence_revalidated'])
        self.assertEqual(self.collector.reads, [])
        for field in ('sections', 'headline', 'overview', 'body', 'editorial_input', 'news_profile'):
            self.assertNotIn(field, reference)
        self.collector.docs[0]['body'] += '后续被改写的文字'
        self.assertEqual(self.service.latest_reference('semiconductor', DAY), reference)
        with self.assertRaises(ValueError): self.service.get(value['brief_id'])

    def test_latest_reference_skips_unpublished_receipt_without_rebuilding_sources(self):
        published = self.publish()
        self.collector.docs[0]['published_at'] = '2026-10-18T09:00:00+08:00'
        draft = self.build()
        self.assertEqual(draft['status'], 'insufficient_checked_text')
        self.collector.reads.clear()
        self.assertEqual(self.service.latest_reference('semiconductor', DAY)['brief_id'], published['brief_id'])
        self.assertEqual(self.collector.reads, [])
        self.assertIsNone(self.service.latest_reference('etf-510300-sh', DAY))
        self.assertIsNone(self.service.latest_reference('semiconductor', '2026-10-18'))

    def test_latest_reference_rejects_bad_row_hash_and_recomputed_wrong_metadata(self):
        value = self.publish()
        with closing(sqlite3.connect(self.service.path)) as db:
            db.execute('DROP TRIGGER sector_news_briefs_no_update'); db.commit()
        changes = [('title', '错误ETF标题'), ('etf_tickers', ['510300.SH']), ('run_id', 'not-a-run'),
            ('sector_id', 'etf-510300-sh'), ('day', '2026-10-18'), ('evidence_hash', '0' * 64)]
        for field, replacement in changes:
            changed = deepcopy(value); changed[field] = replacement
            changed['hash'] = sha256(json.dumps({k: v for k, v in changed.items() if k != 'hash'}, ensure_ascii=False,
                sort_keys=True, separators=(',', ':')).encode('utf8')).hexdigest()
            raw = json.dumps(changed, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            with closing(sqlite3.connect(self.service.path)) as db:
                db.execute('UPDATE sector_news_briefs SET payload=?,payload_hash=? WHERE brief_id=?',
                    (raw, sha256(raw.encode('utf8')).hexdigest(), value['brief_id'])); db.commit()
            with self.subTest(field=field):
                with self.assertRaises(ValueError): self.service.latest_reference('semiconductor', DAY)
        with closing(sqlite3.connect(self.service.path)) as db:
            db.execute('UPDATE sector_news_briefs SET payload=? WHERE brief_id=?', ('{}', value['brief_id'])); db.commit()
        with self.assertRaises(ValueError): self.service.latest_reference('semiconductor', DAY)


if __name__ == "__main__":
    unittest.main()
