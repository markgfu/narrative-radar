"""Independent retrospective product gates, using only disposable offline data.

The seed is made by the real frozen collector with its in-memory transport and
verified by its saved reader. A reader injection then isolates product gates;
neither _source_ok nor composition/release code is mocked. Default-reader raw
integrity is also checked. No project data, source requests or models are used.
"""
from copy import deepcopy
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import shutil
import socket
import tempfile
import unittest
from unittest.mock import patch

from backend.collection import ai_labor_history as collector
from backend.collection.ai_labor_probe import serialized
from backend.product import ai_labor_history as product
from backend.product.ai_labor_baseline import FROZEN_DEFINITION, WATCH_ID
from backend.product.ai_labor_daily_review import _seal
from tests.test_ai_labor_history import Fixture, NOW


ROOT = Path(__file__).resolve().parents[1]
RUN = 'offline-history-product'
REVIEWED = '2026-10-16T12:05:00+08:00'
RELEASED = '2026-10-16T12:10:00+08:00'


class Tracking:
    def _alignment(self, symbol, documents, events):
        points = []
        for offset in range(9):
            day = (date(2026, 10, 7) + timedelta(days=offset)).isoformat()
            points.append({'date': day, 'open': 1, 'high': 1.1,
                           'low': .9, 'close': 1.01})
        return {'symbol': symbol, 'modes': {
            'daily': {'points': points, 'events': [], 'unknown_events': []},
            'intraday': {'points': [], 'events': []}}}


class Baseline:
    def __init__(self):
        self.watch = {**deepcopy(FROZEN_DEFINITION),
                      'symbols': ['159995.SZ', '510300.SH']}
        self.tracking = Tracking()

    def _watch(self, identifier):
        if identifier != WATCH_ID:
            raise ValueError('Unknown watch')
        return deepcopy(self.watch)


def review_for(doc, stance='support', conditional=False):
    text = doc['body_text']
    return {'body_hash': doc['body_hash'], 'author_stance': stance,
            'conditional': conditional,
            'condition_text': '结构化工作' if conditional else None,
            'reason': '离线合成文字逐字复核；仅用于检验保存、分母与时间门槛。',
            'full_text_read': True, 'speaker': '合成作者，非真实媒体判断',
            'stance_target': {'subclaim': 'task_substitution',
                             'proposition': 'AI承担部分资料整理任务'},
            'quotes': [{'text': text, 'start': 0, 'end': len(text),
                        'body_hash': doc['body_hash']}]}


class HistoryProductTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed_temp = tempfile.TemporaryDirectory()
        cls.seed = Path(cls.seed_temp.name)
        for name in ('ai_labor_history_v01.json',
                     'ai_labor_history_measurement_v01.json',
                     'ai_labor_history_subpanels_v01.json'):
            p = cls.seed / 'config' / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes((ROOT / 'config' / name).read_bytes())
        cls.seed_result = collector.collect(
            cls.seed, run_id=RUN, transport=Fixture(), clock=lambda: NOW)
        # This verifies actual saved raw responses, copied source, body parser,
        # all 28 query/day cells, rank selection and minute-clock provenance.
        assert collector.read_saved(cls.seed, RUN) == cls.seed_result
        assert len(cls.seed_result['cells']) == 28
        assert all(c['complete'] and len(c['selected_ids']) == 5
                   for c in cls.seed_result['cells'])
        assert len(cls.seed_result['documents']) == 35
        adapter = product.AILaborHistory(
            cls.seed, Baseline(), clock=lambda: REVIEWED,
            reader=lambda root, run: deepcopy(cls.seed_result))
        for revision, doc in enumerate(cls.seed_result['documents']):
            adapter.save_codex_review(WATCH_ID, RUN, doc['id'], revision,
                                      review_for(doc), 'target_discussion', 'a'*64)

    @classmethod
    def tearDownClass(cls):
        cls.seed_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'fixture'
        shutil.copytree(self.seed, self.root)
        from tests.metric_evidence_fixture import install
        install(self, self.root)
        self.result = deepcopy(self.seed_result)
        self.base = Baseline()
        self.at = RELEASED
        self.adapter = product.AILaborHistory(
            self.root, self.base, clock=lambda: self.at,
            reader=lambda root, run: deepcopy(self.result))

    def capture(self):
        return self.adapter._capture(WATCH_ID, RUN)

    def directory(self):
        return self.adapter._directory(self.capture())

    def release(self):
        revision = self.adapter._layer(self.capture())[1]
        return self.adapter.release(WATCH_ID, RUN, revision)

    def last_doc(self):
        return self.result['documents'][-1]

    def affected_day(self):
        return self.last_doc()['published_at'][:10]

    def save(self, doc, membership='target_discussion', stance='support',
             conditional=False):
        revision = self.adapter._layer(self.capture())[1]
        return self.adapter.save_codex_review(
            WATCH_ID, RUN, doc['id'], revision,
            review_for(doc, stance, conditional), membership, 'b'*64)

    def snapshot(self):
        return {str(p.relative_to(self.root)): sha256(p.read_bytes()).hexdigest()
                for p in self.root.rglob('*') if p.is_file()}

    def day_is_blocked(self, day):
        try:
            self.release()
            view = self.adapter.view(WATCH_ID)
        except ValueError:
            return
        self.assertNotIn(day, [p['period_date'] for p in view['series']['points']])
        self.assertIn(day, [g['period_date'] for g in view['series']['gaps']])

    def test_complete_4_by_5_raw_seed_and_history_daily_isolation(self):
        self.assertEqual(len(self.result['cells']), 28)
        for day in {c['target_date'] for c in self.result['cells']}:
            cells = [c for c in self.result['cells'] if c['target_date'] == day]
            self.assertEqual({c['keyword'] for c in cells}, set(product.KEYWORDS))
            self.assertEqual([len(c['selected_ids']) for c in cells], [5]*4)
        released = self.release()
        view = self.adapter.view(WATCH_ID)
        self.assertEqual(released['valid_retrospective_points'], 7)
        self.assertFalse(released['eligible_daily_point'])
        self.assertEqual(view['series_mode'], 'retrospective')
        self.assertEqual(view['series']['point_count'], 7)
        self.assertTrue(view['no_forecast'])
        for point in view['series']['points']:
            self.assertFalse(point['eligible_daily_point'])
            self.assertTrue(point['eligible_retrospective_point'])
            self.assertEqual(point['counts']['sample_documents'], 5)
            self.assertEqual(point['counts']['domain_N'], 5)
            self.assertEqual(point['ratios']['discussion_share'], 1)
            self.assertFalse(point['coverage']['historical_population_complete'])
        self.assertFalse((self.root/'.private-social/ai-labor-daily').exists())

    def test_actual_availability_is_later_than_plot_date_and_kept_distinct(self):
        self.release()
        view = self.adapter.view(WATCH_ID, '510300.SH')
        for point in view['series']['points']:
            self.assertEqual(point['chart_at'],
                             point['period_date']+'T23:59:59+08:00')
            self.assertEqual(point['feature_available_at'], RELEASED)
            self.assertEqual(point['chart_time_basis'], 'publication_day_retrospective')
            self.assertLess(point['chart_at'], point['feature_available_at'])
        d = self.adapter.document(WATCH_ID, RUN, self.last_doc()['id'])['document']
        self.assertEqual(d['available_at'], NOW)
        self.assertLess(d['published_at'], d['available_at'])
        self.assertFalse(d['text_version_as_of_publication_verified'])
        self.assertIsNone(d['edited_at'])
        self.assertEqual(set(view['etf_alignment']['modes']), {'daily'})
        dates = [p['date'] for p in view['etf_alignment']['modes']['daily']['points']]
        self.assertEqual((dates[0], dates[-1]), ('2026-10-08', '2026-10-14'))

    def test_body_hash_missing_body_identity_and_date_failures_block_day(self):
        original = deepcopy(self.result)
        mutations = [
            lambda d: d.update(body_text=d['body_text']+'篡改'),
            lambda d: d.update(body_text='', body_hash=sha256(b'').hexdigest()),
            lambda d: d.update(published_at='2026-10-01T23:55:00+08:00'),
            lambda d: d.update(published_at=None, publication_precision='unknown'),
            lambda d: d.update(publication_time_conflict=True),
            lambda d: d.update(identity_status='unresolved'),
            lambda d: d.update(redirected_article_code_changed=True),
            lambda d: d.update(final_url='https://evil.example/a/123456789012345.html'),
            lambda d: d.update(captured_at='2026-10-10T00:00:00+08:00'),
            lambda d: d.update(available_at='2099-01-01T00:00:00+08:00'),
        ]
        day = self.affected_day()
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                self.result = deepcopy(original)
                mutation(self.last_doc())
                self.day_is_blocked(day)

    def test_missing_supplier_clock_and_wrong_minute_do_not_trust_match_flag(self):
        original = deepcopy(self.result)
        for times in ([], ['2026-10-08T00:00:00+08:00'], ['not-a-time']):
            with self.subTest(times=times):
                self.result = deepcopy(original)
                doc = self.last_doc()
                doc['provider_publication_times'] = times
                doc['search_page_minute_matches'] = True
                self.day_is_blocked(self.affected_day())

    def test_unreviewed_candidate_blocks_day_instead_of_success_only_ratio(self):
        (self.directory()/'000035.json').unlink()
        self.release()
        view = self.adapter.view(WATCH_ID)
        self.assertEqual(view['series']['point_count'], 6)
        row = next(d for d in view['days'] if d['period_date'] == self.affected_day())
        self.assertFalse(row['coverage']['membership_complete'])
        self.assertIsNone(row['counts']['domain_N'])
        self.assertIsNone(row['counts']['target_T'])

    def test_unknown_condition_and_unknown_membership_do_not_become_zero(self):
        self.save(self.last_doc(), conditional=None)
        self.day_is_blocked(self.affected_day())
        with self.assertRaises(ValueError):
            self.save(self.last_doc(), membership='unknown')

    def test_T0_positive_N_discussion_zero_but_stance_and_condition_NA(self):
        day = self.affected_day()
        for doc in [d for d in self.result['documents'] if d['published_at'][:10] == day]:
            self.save(doc, membership='adjacent_only', stance='none')
        self.release()
        point = next(p for p in self.adapter.view(WATCH_ID)['series']['points']
                     if p['period_date'] == day)
        self.assertEqual((point['counts']['domain_N'], point['counts']['target_T']), (5, 0))
        self.assertEqual(point['ratios']['discussion_share'], 0)
        self.assertTrue(all(point['ratios'][key] is None for key in product.RATIO_KEYS))

    def test_N0_is_gap_and_not_zero_attention(self):
        day = self.affected_day()
        for doc in [d for d in self.result['documents'] if d['published_at'][:10] == day]:
            self.save(doc, membership='NONE', stance='none')
        self.day_is_blocked(day)

    def test_conditional_orthogonal_stance_composition_and_query_dedup(self):
        day = self.affected_day()
        docs = [d for d in self.result['documents'] if d['published_at'][:10] == day]
        for index, stance in enumerate(product.STANCES):
            self.save(docs[index], stance=stance, conditional=index == 0)
        self.release()
        point = next(p for p in self.adapter.view(WATCH_ID)['series']['points']
                     if p['period_date'] == day)
        for stance in product.STANCES:
            self.assertEqual(point['ratios'][stance+'_share'], .2)
        self.assertEqual(point['ratios']['conditional_share'], .2)
        self.assertEqual(point['counts']['sample_documents'], 5)  # not 20 votes

    def test_cell_missing_quota_duplicate_or_keyword_identity_blocks_day(self):
        original = deepcopy(self.result)
        day = self.affected_day()
        for mutation in (
                lambda c: c.update(complete=False),
                lambda c: c.update(query_id='history-4'),
                lambda c: c.update(selected_ids=c['selected_ids']+[c['selected_ids'][0]]),
                lambda c: c.update(selected_ids=c['selected_ids']+['em:202610089999999999']),
        ):
            with self.subTest(mutation=mutation):
                self.result = deepcopy(original)
                cell = next(c for c in self.result['cells']
                            if c['target_date'] == day and c['keyword'] == product.KEYWORDS[0])
                mutation(cell)
                self.day_is_blocked(day)

    def test_resealed_value_tamper_is_recomputed_and_rejected_readonly(self):
        self.release()
        path = self.directory()/'releases/000001.json'
        record = json.loads(path.read_text(encoding='utf8'))
        record['points'][0]['ratios']['discussion_share'] = .99
        path.write_bytes(serialized(_seal({k:v for k,v in record.items()
                                          if k != 'record_sha256'})))
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.adapter.view(WATCH_ID)
        self.assertEqual(before, self.snapshot())

    def test_resealed_reconstructed_time_cannot_be_backdated_even_with_matching_points(self):
        self.release()
        path = self.directory()/'releases/000001.json'
        record = json.loads(path.read_text(encoding='utf8'))
        record['reconstructed_at'] = '2026-10-14T23:59:59+08:00'
        for point in record['points']:
            point['feature_available_at'] = record['reconstructed_at']
        path.write_bytes(serialized(_seal({k:v for k,v in record.items()
                                          if k != 'record_sha256'})))
        with self.assertRaises(ValueError):
            self.adapter.view(WATCH_ID)

    def test_resealed_release_header_cannot_claim_another_run_or_version(self):
        self.release()
        path = self.directory()/'releases/000001.json'
        original = path.read_bytes()
        for change in ({'run_id':'different-history'}, {'version':999},
                       {'schema_version':'ai-labor-daily-release-v1'}):
            with self.subTest(change=change):
                record = json.loads(original)
                record.update(change)
                path.write_bytes(serialized(_seal({k:v for k,v in record.items()
                                                  if k != 'record_sha256'})))
                with self.assertRaises(ValueError):
                    self.adapter.view(WATCH_ID)
        path.write_bytes(original)

    def test_new_label_revision_does_not_masquerade_as_old_release(self):
        self.release()
        old = self.directory()/'releases/000001.json'
        original = old.read_bytes()
        self.at = '2026-10-16T12:15:00+08:00'
        self.save(self.last_doc(), stance='reject')
        waiting = self.adapter.view(WATCH_ID)
        self.assertEqual(waiting['status'], 'awaiting_review_or_release')
        self.assertEqual(waiting['series']['points'], [])
        self.assertIsNone(waiting['released_version'])
        self.assertEqual(old.read_bytes(), original)
        released = self.release()
        self.assertEqual(released['released_version'], 2)
        self.assertEqual(old.read_bytes(), original)
        self.assertEqual(self.adapter.view(WATCH_ID)['released_version'], 2)

    def test_source_snapshot_revision_does_not_reuse_old_review_chain(self):
        self.release()
        old = self.directory()/'releases/000001.json'
        original = old.read_bytes()
        source = self.root/product.BASE/'runs'/RUN/'result.json'
        source.write_bytes(source.read_bytes()+b'\n')
        view = self.adapter.view(WATCH_ID)
        self.assertEqual(view['review_revision'], 0)
        self.assertEqual(view['series']['points'], [])
        self.assertEqual(old.read_bytes(), original)

    def test_definition_or_measurement_change_never_silently_relabels_history(self):
        self.release()
        original = self.snapshot()
        self.base.watch['effect'] = '整体社会就业必然下降'
        with self.assertRaises(ValueError):
            self.adapter.view(WATCH_ID)
        self.assertEqual(original, self.snapshot())
        self.base.watch = {**deepcopy(FROZEN_DEFINITION),
                           'symbols':['159995.SZ', '510300.SH']}
        config = self.root/'config/ai_labor_history_measurement_v01.json'
        value = json.loads(config.read_text(encoding='utf8'))
        value['quota_per_query_day'] = 6
        config.write_bytes(serialized(value))
        with self.assertRaises(ValueError):
            self.adapter.view(WATCH_ID)

    def test_non_retrospective_wrong_identity_range_and_future_capture_reject(self):
        original = deepcopy(self.result)
        for changes in ({'eligible_daily_point':True}, {'retrospective':False},
                        {'run_id':'different'}, {'publication_start':'2026-10-01'},
                        {'publication_end':'2026-10-13'},
                        {'completed_at':'2099-01-01T00:00:00+08:00'}):
            with self.subTest(changes=changes):
                self.result = deepcopy(original)
                self.result.update(changes)
                with self.assertRaises(ValueError):
                    self.adapter.view(WATCH_ID)

    def test_view_and_document_create_no_files_and_make_no_network_calls(self):
        self.release()
        before = self.snapshot()
        with patch.object(socket, 'create_connection',
                          side_effect=AssertionError('reader may not access network')):
            self.adapter.view(WATCH_ID)
            self.adapter.document(WATCH_ID, RUN, self.last_doc()['id'])
        self.assertEqual(before, self.snapshot())

    def test_default_saved_reader_verifies_raw_hash_before_product_view(self):
        adapter = product.AILaborHistory(self.root, self.base, clock=lambda:self.at)
        self.assertEqual(adapter.view(WATCH_ID)['review_revision'], 35)
        directory = self.root/product.BASE/'runs'/RUN
        raw = directory/self.result['requests'][0]['private_response_file']
        raw.write_bytes(raw.read_bytes()+b'changed')
        with self.assertRaises(ValueError):
            adapter.view(WATCH_ID)

    def test_unrelated_symbol_unknown_watch_and_out_of_sample_document_reject(self):
        for symbol in ('000300.SH', '159995', 'http://example.org'):
            with self.subTest(symbol=symbol), self.assertRaises(ValueError):
                self.adapter.view(WATCH_ID, symbol)
        with self.assertRaises(ValueError):
            self.adapter.view('unknown-watch')
        with self.assertRaises(ValueError):
            self.adapter.document(WATCH_ID, RUN, 'em:202610149999999999')


if __name__ == '__main__':
    unittest.main()
