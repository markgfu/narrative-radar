from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
import unittest

from backend.product.etf_alignment import build_alignment, COUNT_BASIS


SYMBOL = '159995.SZ'
BENCHMARK = '510300.SH'


def market_point(day, selected, benchmark, raw=None):
    return {'date': day, 'split_normalized': {SYMBOL: selected, BENCHMARK: benchmark},
        'prices': {SYMBOL: selected if raw is None else raw, BENCHMARK: benchmark},
        'bar_available_at': {SYMBOL: day + 'T18:00:00+08:00', BENCHMARK: day + 'T18:01:00+08:00'},
        'price_provenance': {SYMBOL: {'source_sha256': 'selected-hash'},
                             BENCHMARK: {'source_sha256': 'benchmark-hash'}}}


def sample_market():
    return {'snapshot_id': 'market-context-test', 'as_of': '2026-10-14T01:28:17+08:00',
        'points': [market_point('2026-10-12', 200, 80), market_point('2026-10-13', 210, 84)]}


def quote(stamp='2026-10-14T14:08:30+08:00', last=.947, previous_close=.971):
    return {'quote_at': stamp, 'last': last, 'previous_close': previous_close,
        'acquired_at': '2026-10-14T14:08:36+08:00', 'source_sha256': 'quote-hash',
        'observation_id': 'saved-observation', 'provider': 'Tencent',
        'eligibility': 'eligible_when_observed'}


def history(rows=None, symbol=SYMBOL):
    return {'symbol': symbol, 'rows': rows if rows is not None else [quote()], 'interpolated': False}


def source(doc_id='doc-1', published='2026-10-13T23:58:25+08:00', available='2026-10-14T01:28:17+08:00'):
    return {'doc_id': doc_id, 'title': '来源标题', 'url': 'https://example.org/source',
        'published_at': published, 'available_at': available, 'relation': 'same_claim'}


def dossier():
    return {'narrative_id': 'narrative-test', 'record': {'version': 2,
        'definition': {'title': '叙事定义', 'cause': '原因', 'effect': '结果', 'condition': '条件', 'horizon': '未知'},
        'evidence': [{'version': 2, 'relation': 'same_claim', 'candidate': {'doc_id': 'doc-1',
            'body_hash': 'original-body', 'edge': {'evidence': [{'quote': '完整的已核原句。', 'start': 4, 'end': 13}]}}},
            {'version': 1, 'relation': 'same_claim', 'candidate': {'doc_id': 'doc-1', 'edge': {'evidence': [{'quote': '旧版本原句'}]}}},
            {'version': 2, 'relation': 'related_context', 'candidate': {'doc_id': 'doc-1', 'edge': {'evidence': [{'quote': '仅为相关背景'}]}}}]}}


def events():
    definition = dossier()['record']['definition']
    return [{'seq': 1, 'kind': 'register', 'recorded_at': '2026-10-14T01:51:00+08:00', 'version': 1, 'definition': definition},
        {'seq': 2, 'kind': 'source_observation_review', 'recorded_at': '2026-10-14T03:12:00+08:00', 'version': 1, 'definition': definition}]


class ETFAlignmentTests(unittest.TestCase):
    def view(self, **changes):
        args = {'symbol': SYMBOL, 'market': sample_market(), 'intraday': history(),
                'sources': [source()], 'events': events(), 'dossier': dossier()}
        args.update(changes)
        return build_alignment(**args)

    def test_empty_inputs_are_unknown_and_never_zero_filled(self):
        view = self.view(market=None, intraday=None, sources=[], events=[], dossier=None)
        for mode in view['modes'].values():
            self.assertEqual(mode['points'], [])
            self.assertEqual(mode['extent'], {'start': None, 'end': None})
        self.assertTrue(all(m['value'] is None and m['points'] == [] for m in view['metrics']))
        self.assertTrue(all(not m['ready'] for m in view['metrics']))
        self.assertEqual(view['correlation']['paired_observations'], 0)
        self.assertIsNone(view['correlation']['value'])

    def test_daily_prices_rebased_split_corrected_not_adjusted_again(self):
        market = sample_market()
        market['points'] = [market_point('2026-07-06', 200, 80, raw=2),
                            market_point('2026-07-07', 200, 80, raw=1)]
        market['actions'] = [{'symbol': SYMBOL, 'units_multiplier': 2}]
        points = self.view(market=market)['modes']['daily']['points']
        self.assertEqual([p['value'] for p in points], [100, 100])
        self.assertEqual([p['benchmark_value'] for p in points], [100, 100])
        self.assertEqual(points[1]['provenance']['price'], 1)
        self.assertFalse(points[1]['provenance']['total_return'])
        self.assertIn('15:00', points[1]['at'])

    def test_last_thirty_observed_common_days_define_base_not_full_history(self):
        market = sample_market()
        market['points'] = [market_point((date(2026, 8, 1) + timedelta(days=i)).isoformat(), 100+i, 200+i)
                            for i in range(40)]
        daily = self.view(market=market)['modes']['daily']
        self.assertEqual(len(daily['points']), 30)
        self.assertEqual(daily['points'][0]['date'], '2026-08-11')
        self.assertEqual(daily['points'][0]['value'], 100)
        self.assertEqual(daily['points'][0]['benchmark_value'], 100)
        self.assertAlmostEqual(daily['points'][-1]['value'], 139/110*100)

    def test_selected_benchmark_has_no_duplicate_benchmark_curve(self):
        view = self.view(symbol=BENCHMARK, intraday=history(symbol=BENCHMARK))
        self.assertIsNone(view['benchmark_symbol'])
        self.assertEqual([p['value'] for p in view['modes']['daily']['points']], [100, 105])
        self.assertTrue(all('benchmark_value' not in p for p in view['modes']['daily']['points']))

    def test_unobserved_etf_has_no_fallback_daily_curve(self):
        view = self.view(symbol='512480.SH', intraday=history(symbol='512480.SH'))
        self.assertEqual(view['modes']['daily']['points'], [])
        self.assertEqual(view['modes']['daily']['coverage']['status'], 'selected_symbol_has_no_verified_daily_prices')
        self.assertEqual(len(view['modes']['intraday']['points']), 1)

    def test_intraday_uses_real_quote_time_percent_and_preserves_gaps(self):
        quotes = [quote(), quote('2026-10-14T14:12:45+08:00', .949)]
        view = self.view(intraday=history(quotes))
        points = view['modes']['intraday']['points']
        self.assertEqual(len(points), 2)
        self.assertAlmostEqual(points[0]['value'], (.947/.971-1)*100)
        self.assertEqual(points[1]['at'], '2026-10-14T14:12:45+08:00')
        self.assertEqual(points[0]['provenance']['source_sha256'], 'quote-hash')
        self.assertTrue(all('benchmark_value' not in p for p in points))
        self.assertFalse(view['interpolated'])
        self.assertEqual(view['modes']['intraday']['metric_ids'], [])

    def test_wrong_intraday_symbol_cannot_be_relabelled(self):
        with self.assertRaises(ValueError):
            self.view(intraday=history(symbol=BENCHMARK))
        q = quote(); q['symbol'] = BENCHMARK
        with self.assertRaises(ValueError):
            self.view(intraday=history([q]))
        with self.assertRaises(ValueError):
            self.view(symbol='invalid')

    def test_missing_preclose_invalid_prices_and_naive_times_do_not_become_zero(self):
        quotes = [quote(previous_close=None), quote(last=0), quote(last=True),
                  quote(last='NaN'), quote(stamp='2026-10-14T14:08:30')]
        intraday = self.view(intraday=history(quotes))['modes']['intraday']
        self.assertEqual(intraday['points'], [])
        self.assertEqual(intraday['coverage']['invalid_rows'], 5)

    def test_same_timestamp_conflict_is_rejected_but_same_quote_is_deduplicated(self):
        self.assertEqual(len(self.view(intraday=history([quote(), quote()]))['modes']['intraday']['points']), 1)
        with self.assertRaises(ValueError):
            self.view(intraday=history([quote(), quote(last=.955)]))
        market = sample_market(); market['points'].append(market_point('2026-10-13', 220, 84))
        with self.assertRaises(ValueError):
            self.view(market=market)

    def test_source_and_archive_times_extend_past_last_price_without_future_price(self):
        view = self.view()
        daily = view['modes']['daily']
        self.assertEqual(daily['points'][-1]['at'], '2026-10-13T15:00:00+08:00')
        self.assertEqual(daily['extent']['end'], '2026-10-14T03:12:00+08:00')
        self.assertEqual(view['modes']['intraday']['extent']['start'], '2026-10-13T23:58:25+08:00')
        by_kind = {event['kind']: event for event in daily['events']}
        self.assertEqual(by_kind['source_publication']['at'], '2026-10-13T23:58:25+08:00')
        self.assertEqual(by_kind['source_availability']['at'], '2026-10-14T01:28:17+08:00')
        self.assertIn('建档', by_kind['register']['label'])
        self.assertIn('不等于市场叙事改变', by_kind['source_observation_review']['detail'])
        self.assertFalse(by_kind['source_observation_review']['semantic_change_inferred'])

    def test_unknown_event_dates_remain_metadata_and_never_use_now(self):
        view = self.view(sources=[source(published=None, available='invalid')],
                         events=[{'kind': 'register', 'recorded_at': None, 'version': 1}], market=None, intraday=None)
        daily = view['modes']['daily']
        self.assertEqual(len(daily['unknown_events']), 3)
        self.assertTrue(all(e['at'] is None for e in daily['events']))
        self.assertEqual(daily['extent'], {'start': None, 'end': None})

    def test_quotes_and_versions_come_only_from_matching_current_evidence(self):
        view = self.view()
        original = next(e for e in view['modes']['daily']['events'] if e['kind'] == 'source_publication')
        self.assertEqual(original['quote'], '完整的已核原句。')
        self.assertEqual(len(original['citations']), 1)
        self.assertEqual(original['citations'][0]['body_hash'], 'original-body')
        self.assertEqual(original['citations'][0]['definition_version'], 2)
        self.assertEqual(original['version'], 2)
        self.assertEqual(original['relation'], 'same_claim')

    def test_real_revision_label_is_not_synthetic_semantic_difference(self):
        view = self.view(events=events()+[{'kind': 'revise', 'recorded_at': '2026-10-14T10:00:00+08:00',
                                          'version': 2, 'definition': dossier()['record']['definition']}])
        event = next(e for e in view['modes']['daily']['events'] if e['kind'] == 'revise')
        self.assertEqual(event['label'], '定义版本变化')
        self.assertEqual(event['version'], 2)
        self.assertEqual(event['cause'], '原因')
        self.assertEqual(event['result'], '结果')
        self.assertFalse(event['semantic_change_inferred'])

    def test_initial_definition_and_repeat_review_have_ordered_literal_change_status(self):
        view = self.view(events=list(reversed(events())))
        archive = {e['kind']: e for e in view['modes']['daily']['events'] if 'definition_change' in e}
        initial = archive['register']['definition_change']
        repeat = archive['source_observation_review']['definition_change']
        self.assertEqual(initial['status'], 'no_previous_saved_definition')
        self.assertIsNone(initial['previous_version'])
        self.assertEqual(initial['fields'], [])
        self.assertEqual(repeat['status'], 'unchanged_saved_definition')
        self.assertEqual(repeat['previous_version'], 1)
        self.assertEqual(repeat['fields'], [])

    def test_saved_cause_and_effect_changes_display_exact_before_after_fields(self):
        definition = deepcopy(dossier()['record']['definition'])
        definition.update(cause='已保存新原因', effect='已保存新结果')
        revision = {'seq': 3, 'kind': 'revise', 'recorded_at': '2026-10-14T10:00:00+08:00',
                    'version': 2, 'definition': definition}
        view = self.view(events=[revision] + list(reversed(events())))
        changed = next(e for e in view['modes']['daily']['events'] if e['kind'] == 'revise')
        self.assertEqual(changed['definition_change']['status'], 'saved_definition_fields_changed')
        self.assertEqual(changed['definition_change']['previous_version'], 1)
        self.assertEqual(changed['definition_change']['fields'], [
            {'field': 'cause', 'before': '原因', 'after': '已保存新原因'},
            {'field': 'effect', 'before': '结果', 'after': '已保存新结果'}])
        self.assertEqual(changed['effect'], '已保存新结果')
        self.assertEqual(changed['result'], '已保存新结果')
        self.assertFalse(changed['semantic_change_inferred'])
        self.assertFalse(changed['market_effect_estimated'])

    def test_unknown_time_or_missing_definition_cannot_supply_ordered_comparison(self):
        changed_definition = deepcopy(dossier()['record']['definition'])
        changed_definition['cause'] = '不得继承的未知时点原因'
        unknown = {'kind': 'revise', 'recorded_at': None, 'version': 99, 'definition': changed_definition}
        missing = {'kind': 'tracking_check', 'recorded_at': '2026-10-14T02:30:00+08:00', 'version': 9, 'definition': None}
        view = self.view(events=[unknown, missing] + list(reversed(events())))
        archive = {e['kind']: e for e in view['modes']['daily']['events'] if 'definition_change' in e}
        self.assertEqual(archive['revise']['definition_change']['status'], 'timestamp_unknown_no_ordered_comparison')
        self.assertEqual(archive['revise']['definition_change']['fields'], [])
        self.assertIsNone(archive['revise']['definition_change']['previous_version'])
        self.assertEqual(archive['tracking_check']['definition_change']['status'], 'saved_definition_unavailable')
        self.assertIsNone(archive['tracking_check']['cause'])
        self.assertEqual(archive['source_observation_review']['definition_change']['status'], 'unchanged_saved_definition')
        self.assertEqual(archive['source_observation_review']['definition_change']['previous_version'], 1)

    def test_events_have_stable_ids_independent_of_source_or_event_sort_order(self):
        inputs = [source('doc-1'), source('doc-2')]
        first = self.view(sources=inputs)['modes']['daily']['events']
        second = self.view(sources=list(reversed(inputs)), events=list(reversed(events())))['modes']['daily']['events']
        self.assertEqual([e['id'] for e in first], [e['id'] for e in second])

    def test_literature_metrics_are_null_no_development_labels_promoted(self):
        view = self.view()
        by_id = {m['id']: m for m in view['metrics']}
        for name in ('A_doc', 'S', 'G_doc'):
            self.assertFalse(by_id[name]['ready'])
            self.assertIsNone(by_id[name]['value'])
            self.assertEqual(by_id[name]['points'], [])
            self.assertEqual(by_id[name]['missing_value_policy'], 'unknown_not_zero')
        self.assertIsNone(view['causal_effect'])
        self.assertIsNone(view['forecast_probability'])

    def test_dossier_count_unique_by_publication_day_and_end_of_day_not_15_clock(self):
        inputs = [source(), source(), source('doc-2'), source('missing', published=None)]
        view = self.view(sources=inputs)
        metric = view['metrics'][-1]
        self.assertTrue(metric['ready'])
        self.assertEqual(metric['basis'], COUNT_BASIS)
        self.assertEqual(metric['points'], [{'at': '2026-10-13T23:59:59+08:00', 'date': '2026-10-13',
            'value': 2, 'source_ids': ['doc-1', 'doc-2'], 'basis': COUNT_BASIS}])
        self.assertFalse(metric['eligible_for_forecast'])
        self.assertEqual(metric['excluded_document_ids'], ['missing'])
        self.assertIsNone(metric['value'])

    def test_count_dates_conflicting_for_same_doc_are_unknown_excluded(self):
        inputs = [source(), source(published='2026-10-12T10:00:00+08:00')]
        view = self.view(sources=inputs)
        metric = view['metrics'][-1]
        self.assertEqual(metric['points'], [])
        self.assertEqual(metric['conflicting_publication_document_ids'], ['doc-1'])
        publications = [e for e in view['modes']['daily']['events'] if e['kind'] == 'source_publication']
        self.assertTrue(all(e['at'] is None and e['time_status'] == 'conflicting_publication_dates' for e in publications))

    def test_known_and_unknown_publication_versions_of_one_doc_exclude_count(self):
        view = self.view(sources=[source(), source(published=None)])
        metric = view['metrics'][-1]
        self.assertEqual(metric['points'], [])
        self.assertEqual(metric['excluded_document_ids'], ['doc-1'])
        publications = [e for e in view['modes']['daily']['events'] if e['kind'] == 'source_publication']
        self.assertEqual(len(publications), 2)
        self.assertEqual({e['time_status'] for e in publications}, {'known', 'timestamp_unknown'})
        self.assertEqual(sum(e['at'] is not None for e in publications), 1)

    def test_count_bin_extends_daily_extent_but_does_not_become_intraday_metric(self):
        view = self.view(sources=[source(available=None)], events=[], intraday=None)
        self.assertEqual(view['modes']['daily']['extent']['end'], '2026-10-13T23:59:59+08:00')
        self.assertEqual(view['modes']['intraday']['extent']['end'], '2026-10-13T23:58:25+08:00')
        self.assertEqual(view['modes']['intraday']['metric_ids'], [])

    def test_inputs_unchanged_and_output_json_serializable(self):
        args = (SYMBOL, sample_market(), history(), [source()], events(), dossier())
        original = deepcopy(args)
        result = build_alignment(*args)
        self.assertEqual(args, original)
        json.dumps(result, ensure_ascii=False)
        self.assertEqual(result['model_calls'], 0)
        self.assertTrue(result['read_only'])

    def test_actual_local_snapshot_projectable_without_network_or_writes(self):
        from backend.market.context import MarketContext
        from narrative_cli import load_store
        from radar_server import bootstrap
        root = Path(__file__).resolve().parents[1]
        paths = bootstrap(root)
        catalogue = load_store(paths[0], paths[1], paths[2])
        summary = catalogue.summary()
        record = summary['records'][0]
        dossier_view = catalogue.frozen(record['narrative_id'])
        market = MarketContext(root).view(summary['scope']['as_of'], dossier_view)
        inputs = []
        for entry in record['evidence']:
            if entry['version'] != record['version'] or entry['relation'] == 'related_context':
                continue
            candidate = entry['candidate']
            inputs.append({k: candidate.get(k) for k in ('doc_id', 'title', 'url', 'published_at', 'available_at')})
        before = catalogue.summary()['revision']
        result = build_alignment(SYMBOL, market, history([]), inputs, dossier_view['timeline'], dossier_view)
        self.assertEqual(len(result['modes']['daily']['points']), 30)
        saved_events = [e for e in result['modes']['daily']['events'] if e['time_basis'] == 'project_archive_recorded_at']
        self.assertEqual([(e['kind'], e['original_at'], e['version']) for e in saved_events],
                         [(e['kind'], e['recorded_at'], e['version']) for e in dossier_view['timeline']])
        self.assertEqual(sum(e['kind'] == 'source_publication' for e in result['modes']['daily']['events']), len(inputs))
        self.assertEqual(sum(e['kind'] == 'source_availability' for e in result['modes']['daily']['events']), len(inputs))
        self.assertEqual(result['metrics'][-1]['points'][0]['value'], 1)
        self.assertEqual(catalogue.summary()['revision'], before)
        self.assertEqual(result['correlation']['status'], 'insufficient_aligned_series')


if __name__ == '__main__':
    unittest.main()
