from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from backend.product.sector_news_collect import SectorNewsCollector
from backend.product.sector_news_brief import SectorNewsBrief
from backend.product.sector_news_web_import import SectorNewsWebImport, parse_publication, web_publication_valid
from tests.test_sector_news_collect import Plans, record, result


def digest(text):
    return sha256(text.encode('utf8')).hexdigest()


def page(number=1, display='2026-10-19'):
    body = '公司发布芯片设备进展，测试仍需完成；公告未承诺具体量产时间。'
    raw = '网页标题\n发布时间：' + display + '\n正文\n' + body + '\n页脚'
    start = raw.index(display)
    return {'id': 'page-' + str(number), 'url': 'https://www.source.example/article-' + str(number),
        'title': '芯片设备研发进展', 'publisher_reported': '来源页面标注',
        'captured_at': '2026-10-19T16:30:00+08:00', 'raw_page_text': raw, 'raw_page_sha256': digest(raw),
        'body': body, 'body_span': {'start': raw.index(body), 'end': raw.index(body) + len(body)},
        'publication': {'kind': 'published', 'display': display, 'start': start, 'end': start + len(display), 'timezone': 'Asia/Shanghai'},
        'search_ids': ['search-1'], 'review_reason': 'Codex阅读页面发布字段与正文，区分发布时间和文中事件日期。'}


def manifest(pages=None):
    raw = '实际搜索工具回执：芯片设备进展 https://www.source.example/article-1'
    return {'schema_version': 'sector-web-import-v1', 'sector_id': 'semiconductor', 'day': '2026-10-19',
        'created_at': '2026-10-19T16:40:00+08:00', 'review_reason': '逐页核对当日资讯，不视为全网覆盖。',
        'carry_forward_run_ids': [], 'searches': [{'id': 'search-1', 'query': '半导体 2026年10月19日',
            'searched_at': '2026-10-19T16:20:00+08:00', 'raw_receipt_text': raw, 'raw_receipt_sha256': digest(raw)}],
        'pages': pages if pages is not None else [page()], 'failures': []}


class SectorNewsWebImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.plans = Plans()
        self.calls = []
        def execute(task, context):
            self.calls.append(task)
            doc = record(task, published='2026-10-19T09:00:00+08:00')
            return result(task, rows=[doc])
        self.collector = SectorNewsCollector(self.root, self.plans, executor=execute)
        self.service = SectorNewsWebImport(self.root, self.collector)
        self.briefs = SectorNewsBrief(self.root, self.collector)

    def tearDown(self):
        self.temp.cleanup()

    def import_(self, value=None):
        return self.service.import_manifest(value if value is not None else manifest())

    def test_import_preserves_native_search_page_sha_and_day_without_midnight(self):
        value = self.import_()
        self.assertEqual(value['run']['collection_kind'], 'codex_web_search_reviewed_import')
        self.assertEqual(value['coverage']['dated_count'], 1)
        self.assertEqual(value['coverage']['program_network_requests'], 0)
        self.assertEqual(self.calls, [])
        doc = self.collector.document(value['run']['run_id'], value['documents'][0]['document_id'])
        self.assertEqual(doc['published_date'], '2026-10-19')
        self.assertIsNone(doc['published_at'])
        self.assertIsNone(doc['page_search_minute_matches'])
        self.assertEqual(doc['publication_precision'], 'day')
        self.assertTrue(web_publication_valid(doc))
        self.assertEqual(doc['raw_sha256'], doc['publication_evidence']['raw_page_sha256'])
        self.assertNotIn('raw_page_text', doc)
        self.assertFalse(doc['body_complete'])
        target = self.collector.private / value['run']['run_id'] / 'web-import/manifest.json'
        original = json.loads(target.read_text(encoding='utf8'))
        self.assertEqual(original, manifest())
        self.assertEqual(doc['body'], page()['body'])

    def test_publication_formats_and_whitespace_preserve_precision(self):
        for display, precision in (('2026/10/19\n10:34', 'minute'), ('2026年10月19日', 'day'), ('2026-10-19 08:13:00', 'second')):
            with self.subTest(display=display):
                stamp, date, found = parse_publication(display)
                self.assertEqual(found, precision)
                self.assertEqual(date, '2026-10-19')
                self.assertEqual(stamp is None, precision == 'day')
        for display in ('10月19日', '2026-02-30', '2026-10-19 24:01', '编辑于2026-10-19'):
            with self.subTest(display=display), self.assertRaises(ValueError):
                parse_publication(display)

    def test_publish_reviewed_day_and_minute_can_mix_with_exact_short_quotes(self):
        view = self.import_(manifest([page(1), page(2, '2026/10/19\n10:34')]))
        items = [{'document_id': doc['document_id'], 'summary': '设备研发仍有测试和量产条件，不能把进展当作完成量产。',
            'short_quote': {'start': 0, 'end': 15}} for doc in view['documents']]
        brief = self.briefs.publish_reviewed(view['run']['run_id'], '2026-10-19', items,
            '半导体设备进展', '今日原文涉及设备研发及尚待完成的测试环节。', '逐篇阅读保存正文，保留条件，不推断ETF涨跌。')
        self.assertEqual(brief['coverage']['included_article_count'], 2)
        for item in [item for section in brief['sections'] for item in section['items']]:
            self.assertEqual(item['source_kind'], 'reviewed_web_source_text')
            self.assertIsNone(item['page_search_minute_matches'])
            self.assertEqual(item['publication_contract'], 'sector-web-publication-review-v1')
        self.assertEqual(self.briefs.get(brief['brief_id']), brief)

    def test_idempotent_same_manifest_reuses_run_and_never_starts_adapter(self):
        first = self.import_()
        self.assertEqual(self.import_()['run']['run_id'], first['run']['run_id'])
        self.assertEqual(len(self.collector.recent()), 1)
        self.assertEqual(self.calls, [])

    def test_candidates_failed_pages_and_unknown_dates_are_retained_not_publishable(self):
        a, b = page(1), page(2)
        a.update(body='', body_span=None)
        b['publication'] = None
        data = manifest([a, b])
        data['failures'] = [{'url': 'https://source.example/denied', 'code': 'access_denied', 'search_ids': ['search-1']}]
        view = self.import_(data)
        self.assertEqual(len(view['documents']), 2)
        self.assertEqual(view['run']['status'], 'partial')
        self.assertEqual(view['coverage']['captured_text_count'], 1)
        self.assertIn('access_denied', [gap['code'] for gap in view['gaps']])
        self.assertEqual(self.briefs.build(view['run']['run_id'], '2026-10-19')['status'], 'insufficient_checked_text')

    def test_invalid_raw_body_date_span_or_edited_date_rejected_before_commit(self):
        tests = []
        a = manifest(); a['pages'][0]['body'] += '不是页面原文'; tests.append(a)
        a = manifest(); a['pages'][0]['raw_page_sha256'] = 'a' * 64; tests.append(a)
        a = manifest(); a['pages'][0]['publication']['start'] += 1; tests.append(a)
        a = manifest(); a['pages'][0]['publication']['kind'] = 'edited'; tests.append(a)
        a = manifest(); a['searches'][0]['raw_receipt_sha256'] = 'b' * 64; tests.append(a)
        a = manifest(); a['pages'][0]['url'] = 'http://127.0.0.1/private'; tests.append(a)
        a = manifest(); a['pages'][0]['search_ids'] = ['search-missing']; tests.append(a)
        for value in tests:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.import_(value)
        self.assertEqual(self.collector.recent(), [])

    def test_page_receipt_corruption_is_caught_again_on_document_and_view_reads(self):
        value = self.import_()
        path = self.collector.private / value['run']['run_id'] / 'web-import/manifest.json'
        path.write_text('{}', encoding='utf8')
        with self.assertRaises(ValueError):
            self.collector.document(value['run']['run_id'], value['documents'][0]['document_id'])
        with self.assertRaises(ValueError):
            self.collector.view(value['run']['run_id'])

    def test_legacy_run_is_copied_readonly_and_mixed_source_brief_retains_old_gate(self):
        old = self.collector.start(self.plans.plan['plan_id'])
        for _ in range(200):
            previous = self.collector.view(old['run_id'])
            if previous['run']['status'] in {'completed', 'partial', 'failed'}:
                break
            time.sleep(.01)
        with closing(sqlite3.connect(self.collector.path)) as db:
            before = db.execute('SELECT * FROM sector_documents WHERE run_id=? ORDER BY document_id', (old['run_id'],)).fetchall()
        data = manifest()
        data['carry_forward_run_ids'] = [old['run_id']]
        value = self.import_(data)
        self.assertEqual(len(value['documents']), 5)
        inherited = [doc for doc in value['documents'] if doc.get('inherited_from')]
        self.assertEqual(len(inherited), 4)
        self.assertTrue(all(doc['page_search_minute_matches'] is True for doc in inherited))
        self.assertTrue(all(doc['source_kind'] == 'authority_news_reprint_text' for doc in inherited))
        with closing(sqlite3.connect(self.collector.path)) as db:
            self.assertEqual(db.execute('SELECT * FROM sector_documents WHERE run_id=? ORDER BY document_id', (old['run_id'],)).fetchall(), before)
        self.assertEqual(self.collector.view(old['run_id']), previous)
        self.assertEqual(self.import_(data)['run']['run_id'], value['run']['run_id'])
        self.assertEqual(len(self.calls), 4)

    def test_limits_duplicates_and_external_search_does_not_widen_legacy_start(self):
        for mutate in (lambda m: m.update(pages=[page(i) for i in range(41)]),
                lambda m: m['pages'].append(deepcopy(m['pages'][0])),
                lambda m: m['pages'][0].update(page_search_minute_matches=True)):
            data = manifest(); mutate(data)
            with self.assertRaises(ValueError):
                self.import_(data)
        value = self.import_()
        with self.assertRaises(ValueError):
            self.collector.start(value['run']['plan_id'])
        self.assertEqual(self.calls, [])

    def test_previous_day_inherited_legacy_window_is_rebased_only_in_new_import(self):
        def previous_day(task, context):
            return result(task, rows=[record(task, published='2026-10-18T09:00:00+08:00')])
        self.collector.executor = previous_day
        old = self.collector.start(self.plans.plan['plan_id'])
        for _ in range(200):
            before = self.collector.view(old['run_id'])
            if before['run']['status'] in {'completed', 'partial', 'failed'}:
                break
            time.sleep(.01)
        self.assertEqual(before['coverage']['in_window_count'], 4)
        data = manifest()
        data['carry_forward_run_ids'] = [old['run_id']]
        value = self.import_(data)
        self.assertEqual(value['coverage']['in_window_count'], 1)
        self.assertEqual(value['coverage']['outside_window_count'], 4)
        self.assertEqual(value['coverage']['unknown_time_count'], 0)
        inherited = [doc for doc in value['documents'] if doc.get('inherited_from')]
        self.assertTrue(all(doc['window_status'] == 'outside_window' for doc in inherited))
        self.assertTrue(all(doc['inherited_original_window_status'] == 'in_window' for doc in inherited))
        self.assertEqual(self.collector.view(old['run_id']), before)

    def test_explicit_editorial_category_is_frozen_only_for_new_web_documents(self):
        a = page()
        a['reviewed_category'] = 'policy'
        value = self.import_(manifest([a]))
        doc = value['documents'][0]
        brief = self.briefs.publish_reviewed(value['run']['run_id'], '2026-10-19', [{
            'document_id': doc['document_id'], 'summary': '政策文本涉及技术研发，仍需区分行业适用范围。',
            'short_quote': {'start': 0, 'end': 10}}], '政策文本', '梳理当日发布的政策信息。', '根编辑阅读政策适用范围后明确归类。')
        self.assertEqual(brief['sections'][0]['id'], 'policy')
        item = brief['sections'][0]['items'][0]
        self.assertEqual(item['classification_basis'], 'editorial_reviewed_category')
        self.assertEqual(item['matched_terms'], [])
        self.assertEqual(item['reviewed_category'], 'policy')
        self.assertEqual(self.briefs.get(brief['brief_id']), brief)
        bad = page(); bad['reviewed_category'] = 'predictions'
        with self.assertRaises(ValueError):
            self.import_(manifest([bad]))

    def test_run_reference_checks_only_saved_run_receipt_not_current_manifests(self):
        view = self.import_(); run_id = view['run']['run_id']
        target = self.collector.private / run_id / 'web-import/manifest.json'
        target.write_text('{}', encoding='utf8')
        with (patch.object(self.collector, '_recover', side_effect=AssertionError('No runtime recovery')),
                patch.object(self.collector, 'view', side_effect=AssertionError('No source view')),
                patch.object(self.collector, 'document', side_effect=AssertionError('No source document'))):
            reference = self.collector.run_reference(run_id)
        self.assertEqual(reference['run_id'], run_id)
        self.assertEqual(reference['profile'], view['run']['profile'])
        self.assertEqual(reference['reference_kind'], 'saved_run_receipt')
        self.assertFalse(reference['source_evidence_revalidated'])
        self.assertNotIn('documents', reference)
        self.assertEqual(self.calls, [])
        with self.assertRaises(ValueError): self.collector.view(run_id)

    def test_run_reference_rejects_run_payload_corruption(self):
        value = self.import_(); run_id = value['run']['run_id']
        with self.collector.db() as db:
            db.execute('UPDATE sector_runs SET payload=? WHERE run_id=?', ('{}', run_id))
        with self.assertRaises(ValueError): self.collector.run_reference(run_id)


if __name__ == '__main__':
    unittest.main()
