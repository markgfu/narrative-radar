"""Independent exploratory-query isolation and byte-verified source-cache QA.

Disposable sources originate in the real offline collector fixture. Product
source/composition/release gates are never patched. Reader injection is explicit
where needed to model alternate bounded query cohorts; default-reader cache
tests use the complete saved raw/source files and original reader validation.
"""
from copy import deepcopy
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

from backend.collection import ai_labor_history as collector
from backend.collection.ai_labor_probe import serialized
from backend.product import ai_labor_history as product
from backend.product.ai_labor_baseline import WATCH_ID
from backend.product.ai_labor_daily_review import _seal
from tests import test_ai_labor_history_product as fixtures


class HistorySubpanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.HistoryProductTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fixtures.HistoryProductTests.tearDownClass()

    def setUp(self):
        self.f = fixtures.HistoryProductTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def default_adapter(self):
        return product.AILaborHistory(self.f.root, self.f.base,
                                     clock=lambda: self.f.at)

    def source_directory(self):
        return self.f.root/product.BASE/'runs'/fixtures.RUN

    def first_raw(self):
        return self.source_directory()/self.f.result['requests'][0]['private_response_file']

    def change_bytes_preserving_stat(self, path):
        before = path.read_bytes()
        self.assertTrue(before)
        stat = path.stat()
        path.write_bytes(bytes([before[0] ^ 1])+before[1:])
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(path.stat().st_size, stat.st_size)
        self.assertEqual(path.stat().st_mtime_ns, stat.st_mtime_ns)
        self.assertNotEqual(sha256(before).digest(), sha256(path.read_bytes()).digest())
        return before

    def gap_cell(self, keyword, day=None):
        for cell in self.f.result['cells']:
            if cell['keyword'] == keyword and (day is None or cell['target_date'] == day):
                cell.update(complete=False, verified_search_sample=False,
                            selected_ids=[], selected_row_ids=[], status='gap',
                            reason='离线明确边界缺口', reasons=['离线明确边界缺口'])

    def test_all_stays_zero_when_two_query_panels_are_complete(self):
        self.gap_cell('岗位')
        for day in ('2026-10-08', '2026-10-09', '2026-10-10',
                    '2026-10-11', '2026-10-12'):
            self.gap_cell('人工智能', day)
        release = self.f.release()
        self.assertEqual(release['valid_retrospective_points'], 0)
        self.assertEqual(release['group_points'], {
            'all':0, 'history-1':2, 'history-2':7, 'history-3':7, 'history-4':0})
        view = self.f.adapter.view(WATCH_ID, group='history-2')
        groups = {g['id']:g for g in view['sampling_groups']}
        self.assertEqual(set(groups), {'all', 'history-1', 'history-2',
                                      'history-3', 'history-4'})
        self.assertEqual(groups['history-4']['valid_points'], 0)
        self.assertEqual(groups['history-4']['gaps'], 7)
        self.assertEqual(view['series']['point_count'], 7)
        ai = self.f.adapter.view(WATCH_ID, group='history-1')
        self.assertEqual(ai['coverage']['sample_documents'], 10)
        self.assertEqual(ai['coverage']['reviewed_documents'], 10)
        self.assertEqual(ai['coverage']['reviewed_documents_all_groups'], 35)
        merged = self.f.adapter.view(WATCH_ID, group='all')
        self.assertEqual(merged['series']['point_count'], 0)
        self.assertEqual(len(merged['series']['gaps']), 7)
        self.assertFalse(merged['eligible_daily_point'])
        self.assertTrue(view['dataset']['analysis_exploratory'])

    def test_cross_query_same_document_is_not_pooled_into_more_votes(self):
        self.f.release()
        views = [self.f.adapter.view(WATCH_ID, group=group)
                 for group in ('all', 'history-1', 'history-2', 'history-3', 'history-4')]
        evidence = [v['series']['points'][0]['evidence_ids'] for v in views]
        self.assertTrue(all(ids == evidence[0] for ids in evidence))
        self.assertEqual(len(evidence[0]), 5)
        for view in views:
            p = view['series']['points'][0]
            self.assertEqual(p['counts']['domain_N'], 5)
            self.assertEqual(p['counts']['target_T'], 5)
            self.assertEqual(p['counts']['stance_counts']['support'], 5)
        event_ids = [{e['id'] for e in v['publication_events']} for v in views]
        self.assertTrue(all(ids == event_ids[0] for ids in event_ids))
        self.assertEqual(len(event_ids[0]), 35)  # repeated views, same publications

    def test_group_dataset_and_measurement_hashes_are_distinct(self):
        self.f.release()
        views = [self.f.adapter.view(WATCH_ID, group=g)
                 for g in ('all', 'history-1', 'history-2', 'history-3', 'history-4')]
        self.assertEqual(len({v['dataset']['id'] for v in views}), 5)
        self.assertEqual(len({v['dataset']['measurement_definition_sha256']
                              for v in views}), 5)
        for view in views:
            for point in view['series']['points']:
                self.assertEqual(point['dataset_id'], view['dataset']['id'])
                self.assertEqual(point['sampling_group_id'], view['sampling_group_id'])
                self.assertEqual(point['measurement_definition_sha256'],
                                 view['dataset']['measurement_definition_sha256'])

    def test_document_access_rejects_article_only_selected_by_another_group(self):
        # Explicit trusted-reader source fixture: add one AI-only ID and replace
        # exactly one original AI rank slot. Every cell still has five unique
        # IDs. This tests group access, not transport/raw reconstruction.
        original = self.f.result['documents'][0]
        clone = deepcopy(original)
        clone['id'] = original['id'][:-6]+'876543'
        clone['final_url'] = original['final_url'].replace(
            original['id'].removeprefix('em:'), clone['id'].removeprefix('em:'))
        clone['title'] = '离线合成AI查询独占材料'
        self.f.result['documents'].append(clone)
        day = clone['published_at'][:10]
        cell = next(c for c in self.f.result['cells']
                    if c['keyword'] == '人工智能' and c['target_date'] == day)
        cell['selected_ids'][0] = clone['id']
        self.assertTrue(self.f.adapter._source_ok(clone, day, self.f.result))
        allowed = self.f.adapter.document(WATCH_ID, fixtures.RUN, clone['id'],
                                           group='history-1')
        self.assertTrue(allowed['dataset_id'].endswith('-history-1'))
        for group in ('history-2', 'history-3', 'history-4'):
            with self.subTest(group=group), self.assertRaises(ValueError):
                self.f.adapter.document(WATCH_ID, fixtures.RUN, clone['id'], group=group)
        with self.assertRaises(ValueError):
            self.f.adapter.document(WATCH_ID, fixtures.RUN, clone['id'], group='foreign')

    def test_query_N0_remains_gap_without_successful_only_new_denominator(self):
        day = self.f.affected_day()
        for doc in [d for d in self.f.result['documents'] if d['published_at'][:10] == day]:
            self.f.save(doc, membership='NONE', stance='none')
        self.f.release()
        for group in ('all', 'history-1', 'history-2', 'history-3', 'history-4'):
            with self.subTest(group=group):
                view = self.f.adapter.view(WATCH_ID, group=group)
                self.assertNotIn(day, [p['period_date'] for p in view['series']['points']])
                row = next(r for r in view['days'] if r['period_date'] == day)
                self.assertEqual(row['counts']['domain_N'], 0)
                self.assertEqual(row['counts']['sample_documents'], 5)
                self.assertTrue(row['coverage']['membership_complete'])

    def test_query_gap_breaks_its_line_without_breaking_other_queries(self):
        self.gap_cell('人工智能', '2026-10-10')
        self.f.release()
        ai = self.f.adapter.view(WATCH_ID, group='history-1')
        jobs = self.f.adapter.view(WATCH_ID, group='history-2')
        self.assertEqual(ai['series']['point_count'], 6)
        self.assertEqual(jobs['series']['point_count'], 7)
        after = next(p for p in ai['series']['points'] if p['period_date'] == '2026-10-11')
        self.assertTrue(after['break_before'])
        jobs_after = next(p for p in jobs['series']['points'] if p['period_date'] == '2026-10-11')
        self.assertFalse(jobs_after['break_before'])

    def test_resealed_group_series_tamper_is_reconstructed_and_rejected(self):
        self.f.release()
        path = self.f.directory()/'releases/000001.json'
        original = path.read_bytes()
        for mutate in (
                lambda r:r['group_series']['history-2']['points'][0]['ratios'].update(discussion_share=.123),
                lambda r:r['group_series']['history-3']['points'][0].update(dataset_id='history-other'),
                lambda r:r['group_series'].pop('history-4'),
        ):
            with self.subTest(mutation=mutate):
                record = json.loads(original)
                mutate(record)
                path.write_bytes(serialized(_seal({k:v for k,v in record.items()
                                                  if k != 'record_sha256'})))
                before = self.f.snapshot()
                with self.assertRaises(ValueError):
                    self.f.adapter.view(WATCH_ID, group='history-2')
                self.assertEqual(before, self.f.snapshot())
        path.write_bytes(original)

    def test_extra_analysis_freeze_clock_cannot_be_ignored_or_backfilled(self):
        analysis = self.f.capture()['contract']['analysis']
        before_analysis = (datetime.fromisoformat(analysis['frozen_at']) -
                           timedelta(microseconds=1)).isoformat()
        self.f.at = before_analysis
        with self.assertRaises(ValueError):
            self.f.adapter.view(WATCH_ID, group='history-2')
        self.f.at = fixtures.RELEASED
        self.f.release()
        path = self.f.directory()/'releases/000001.json'
        record = json.loads(path.read_text(encoding='utf8'))
        record['reconstructed_at'] = before_analysis
        for point in record['points']:
            point['feature_available_at'] = before_analysis
        for group in record['group_series'].values():
            for point in group['points']:
                point['feature_available_at'] = before_analysis
        path.write_bytes(serialized(_seal({k:v for k,v in record.items()
                                          if k != 'record_sha256'})))
        with self.assertRaises(ValueError):
            self.f.adapter.view(WATCH_ID, group='history-2')

    def test_default_cache_reuses_parser_only_after_all_source_bytes_are_read(self):
        adapter = self.default_adapter()
        with patch.object(collector, 'read_saved', wraps=collector.read_saved) as parser:
            adapter.view(WATCH_ID)
            self.assertEqual(parser.call_count, 1)
            directory = self.source_directory()
            files = {p.resolve() for p in directory.rglob('*') if p.is_file()}
            reads = []
            original_read = Path.read_bytes
            def counted(path):
                reads.append(path.resolve())
                return original_read(path)
            before = self.f.snapshot()
            with patch.object(Path, 'read_bytes', counted):
                adapter.view(WATCH_ID, group='history-2')
            self.assertEqual(parser.call_count, 1)
            self.assertTrue(files.issubset(set(reads)))
            self.assertTrue(all(reads.count(p) >= 2 for p in files))
            self.assertEqual(before, self.f.snapshot())

    def test_cached_raw_same_size_restored_mtime_is_still_rejected(self):
        adapter = self.default_adapter()
        with patch.object(collector, 'read_saved', wraps=collector.read_saved) as parser:
            adapter.view(WATCH_ID)
            self.change_bytes_preserving_stat(self.first_raw())
            with self.assertRaises(ValueError):
                adapter.view(WATCH_ID)
            self.assertEqual(parser.call_count, 2)

    def test_cached_source_snapshot_same_size_restored_mtime_is_rejected(self):
        adapter = self.default_adapter()
        adapter.view(WATCH_ID)
        path = next(p for p in (self.source_directory()/'source').iterdir() if p.is_file())
        self.change_bytes_preserving_stat(path)
        with self.assertRaises(ValueError):
            adapter.document(WATCH_ID, fixtures.RUN, self.f.last_doc()['id'])

    def test_cache_miss_checks_bytes_again_after_expensive_reader(self):
        adapter = self.default_adapter()
        original_reader = collector.read_saved
        def changed_during_read(root, run):
            value = original_reader(root, run)
            self.change_bytes_preserving_stat(self.first_raw())
            return value
        with patch.object(collector, 'read_saved', side_effect=changed_during_read):
            with self.assertRaisesRegex(ValueError, '校验期间'):
                adapter.view(WATCH_ID)
        self.assertEqual(adapter._verified_sources, {})

    def test_cache_hit_checks_bytes_again_after_copying_cached_value(self):
        adapter = self.default_adapter()
        adapter.view(WATCH_ID)
        cached_value = adapter._verified_sources[fixtures.RUN][1]
        original_copy = product.deepcopy
        changed = []
        def changed_during_copy(value):
            result = original_copy(value)
            if value is cached_value and not changed:
                changed.append(True)
                self.change_bytes_preserving_stat(self.first_raw())
            return result
        with patch.object(product, 'deepcopy', side_effect=changed_during_copy):
            with self.assertRaisesRegex(ValueError, '校验期间'):
                adapter.view(WATCH_ID, group='history-2')
        self.assertEqual(changed, [True])

    def test_explicit_injected_reader_is_never_silently_cached(self):
        calls = []
        def reader(root, run):
            calls.append(run)
            return deepcopy(self.f.result)
        self.f.adapter.reader = reader
        self.f.adapter.view(WATCH_ID, group='history-1')
        self.f.adapter.view(WATCH_ID, group='history-2')
        self.f.adapter.document(WATCH_ID, fixtures.RUN, self.f.last_doc()['id'])
        self.assertEqual(calls, [fixtures.RUN]*3)
        self.assertEqual(self.f.adapter._verified_sources, {})

    def test_view_document_and_cache_fill_are_readonly_and_scope_counts_match(self):
        self.f.release()
        adapter = self.default_adapter()
        before = self.f.snapshot()
        with patch.object(socket, 'create_connection',
                          side_effect=AssertionError('No network in local reader')):
            for group in ('all', 'history-1', 'history-2', 'history-3', 'history-4'):
                view = adapter.view(WATCH_ID, group=group)
                self.assertEqual(view['coverage']['reviewed_documents'],
                                 len([d for d in view['documents'] if d['has_review']]))
                self.assertEqual(view['coverage']['reviewed_documents_all_groups'], 35)
                adapter.document(WATCH_ID, fixtures.RUN, self.f.last_doc()['id'], group=group)
        self.assertEqual(before, self.f.snapshot())

    def test_unknown_group_never_falls_back_to_successful_query(self):
        for group in ('history-5', 'jobs', '', None):
            with self.subTest(group=group), self.assertRaises(ValueError):
                self.f.adapter.view(WATCH_ID, group=group)


if __name__ == '__main__':
    unittest.main()
