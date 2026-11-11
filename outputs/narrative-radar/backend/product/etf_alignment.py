"""Read-only, explicitly timed comparison of observed prices and dossier evidence.

The caller supplies already verified snapshots. This module neither retrieves
sources nor estimates narrative metrics, correlations, forecasts or effects.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re


BJC = timezone(timedelta(hours=8))
BENCHMARK = '510300.SH'
COUNT_BASIS = 'retrospective_current_dossier_publication_day_count_not_asof_attention'


def _pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _at(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            return None
        return stamp.astimezone(BJC)
    except (ValueError, OverflowError):
        return None


def _positive(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() and number > 0 else None
    except (InvalidOperation, ValueError):
        return None


def _finite_float(value):
    try:
        number = float(value)
        return number if number == number and abs(number) != float('inf') else None
    except (ValueError, OverflowError, TypeError):
        return None


def _event_id(kind, identity):
    return 'aligned-' + sha256(_pack([kind, identity]).encode('utf8')).hexdigest()[:24]


def _publication_conflicts(sources):
    days = defaultdict(set)
    for source in sources:
        stamp = _at(source.get('published_at'))
        if source.get('doc_id') and stamp:
            days[source['doc_id']].add(stamp.date().isoformat())
    return {doc_id for doc_id, values in days.items() if len(values) > 1}


def _source_quotes(dossier):
    quotes = defaultdict(list)
    if not isinstance(dossier, dict):
        return quotes
    record = dossier.get('record', {})
    for entry in record.get('evidence', []):
        if entry.get('version') != record.get('version') or entry.get('relation') == 'related_context':
            continue
        candidate = entry.get('candidate', {})
        for evidence in candidate.get('edge', {}).get('evidence', []):
            quote = evidence.get('quote')
            if not isinstance(quote, str) or not quote:
                continue
            item = {'quote': quote, 'start': evidence.get('start'), 'end': evidence.get('end'),
                    'body_hash': candidate.get('body_hash'), 'relation': entry.get('relation'),
                    'definition_version': entry.get('version')}
            if item not in quotes[candidate.get('doc_id')]:
                quotes[candidate.get('doc_id')].append(item)
    return quotes


def _source_events(sources, dossier, conflicts):
    result = {}
    quotes = _source_quotes(dossier)
    version = dossier.get('record', {}).get('version') if isinstance(dossier, dict) else None
    for source in sources:
        doc_id = source.get('doc_id')
        for field, kind, label, basis in (
            ('published_at', 'source_publication', '原文发表', 'source_original_publication'),
            ('available_at', 'source_availability', '本项目可得', 'project_actual_availability'),
        ):
            raw_stamp = source.get(field)
            stamp = _at(raw_stamp)
            conflict = kind == 'source_publication' and doc_id in conflicts
            identity = {'doc_id': doc_id, 'raw_at': raw_stamp, 'url': source.get('url')}
            key = _event_id(kind, identity)
            result[key] = {'id': key, 'at': stamp.isoformat() if stamp and not conflict else None,
                'kind': kind, 'label': label, 'detail': source.get('title') or '原文标题未知',
                'url': source.get('url'), 'doc_id': doc_id, 'time_basis': basis,
                'original_at': raw_stamp, 'version': version, 'relation': source.get('relation'),
                'time_status': 'conflicting_publication_dates' if conflict else 'known' if stamp else 'timestamp_unknown',
                'quote': quotes[doc_id][0]['quote'] if quotes[doc_id] else None,
                'citations': quotes[doc_id],
                'semantic_change_inferred': False, 'market_effect_estimated': False}
    return list(result.values())


def _archive_events(events):
    labels = {'register': '叙事建档', 'source_observation_review': '来源观察复核',
              'revise': '定义版本变化', 'attach': '关联原文', 'branch': '分支建档',
              'tracking_check': '跟踪检查记录'}
    result = {}
    unique = {}
    for event in events:
        kind = event.get('kind') or 'archive_event'
        key = _event_id(kind, {k: event.get(k) for k in
                              ('id', 'seq', 'recorded_at', 'kind', 'version', 'definition')})
        unique[key] = event
    ordered = sorted(unique.items(), key=lambda item: (
        _at(item[1].get('recorded_at')) is None,
        _at(item[1].get('recorded_at')).isoformat() if _at(item[1].get('recorded_at')) else '',
        item[1].get('seq') if isinstance(item[1].get('seq'), int) else 0, item[0]))
    previous_definition = None
    previous_version = None
    for key, event in ordered:
        kind = event.get('kind') or 'archive_event'
        stamp = _at(event.get('recorded_at'))
        definition = event.get('definition')
        fields = []
        if stamp is None:
            change_status = 'timestamp_unknown_no_ordered_comparison'
            compare_version = None
        elif not isinstance(definition, dict):
            change_status = 'saved_definition_unavailable'
            compare_version = None
        elif previous_definition is None:
            change_status = 'no_previous_saved_definition'
            compare_version = None
        else:
            fields = [{'field': field, 'before': previous_definition.get(field), 'after': definition.get(field)}
                      for field in ('cause', 'effect', 'condition', 'horizon', 'title')
                      if previous_definition.get(field) != definition.get(field)]
            change_status = 'saved_definition_fields_changed' if fields else 'unchanged_saved_definition'
            compare_version = previous_version
        definition_change = {'status': change_status, 'fields': fields,
                             'previous_version': compare_version,
                             'basis': 'literal_saved_definition_fields_not_market_narrative_strength'}
        if stamp is not None and isinstance(definition, dict):
            previous_definition = definition
            previous_version = event.get('version')
        detail = {
            'register': '记录首次建档；不等于叙事在市场上的产生时点。',
            'source_observation_review': '记录本项目对来源的观察复核；不等于市场叙事改变。',
            'revise': '记录实际保存的定义版本变化；未推断文本之间的语义差异或市场影响。',
            'attach': '记录将原文关联到档案；不等于新增市场传播。',
            'branch': '记录实际保存的分支建档；不等于市场上出现新叙事。',
            'tracking_check': '记录一次跟踪检查；具体结论以保存记录为准。',
        }.get(kind, '实际保存的档案记录；不推断叙事的语义变化或市场影响。')
        result[key] = {'id': key, 'at': stamp.isoformat() if stamp else None, 'kind': kind,
            'label': labels.get(kind, kind), 'detail': detail, 'time_basis': 'project_archive_recorded_at',
            'original_at': event.get('recorded_at'), 'time_status': 'known' if stamp else 'timestamp_unknown',
            'version': event.get('version'), 'definition': definition,
            'definition_title': definition.get('title') if isinstance(definition, dict) else None,
            'cause': definition.get('cause') if isinstance(definition, dict) else None,
            'result': definition.get('effect') if isinstance(definition, dict) else None,
            'effect': definition.get('effect') if isinstance(definition, dict) else None,
            'definition_change': definition_change,
            'semantic_change_inferred': False, 'market_effect_estimated': False}
    return list(result.values())


def _daily_points(symbol, market):
    if not isinstance(market, dict):
        return [], {'invalid_rows': 0, 'status': 'market_context_unavailable'}
    selected = {}
    invalid = 0
    for point in market.get('points', []):
        try:
            day = date.fromisoformat(point['date']).isoformat()
        except (KeyError, ValueError, TypeError):
            invalid += 1
            continue
        corrected = point.get('split_normalized', {})
        price = _positive(corrected.get(symbol))
        benchmark = _positive(corrected.get(BENCHMARK))
        if price is None or (symbol != BENCHMARK and benchmark is None):
            invalid += 1
            continue
        if day in selected and (selected[day][0], selected[day][1]) != (price, benchmark):
            raise ValueError('同一天存在冲突的日频价格，无法确定同轴观测')
        selected[day] = (price, benchmark, point)
    days = sorted(selected)[-30:]
    if not days:
        return [], {'invalid_rows': invalid, 'status': 'selected_symbol_has_no_verified_daily_prices'}
    base, benchmark_base, _ = selected[days[0]]
    rows = []
    for day in days:
        price, benchmark, point = selected[day]
        value = _finite_float(price / base * 100)
        benchmark_value = _finite_float(benchmark / benchmark_base * 100) if symbol != BENCHMARK else None
        if value is None or (symbol != BENCHMARK and benchmark_value is None):
            invalid += 1
            continue
        provenance = {'snapshot_id': market.get('snapshot_id'), 'source_as_of': market.get('as_of'),
            'symbol': symbol, 'price': point.get('prices', {}).get(symbol),
            'split_normalized_input': float(price), 'source': point.get('price_provenance', {}).get(symbol),
            'bar_available_at': point.get('bar_available_at', {}).get(symbol),
            'daily_at_convention': '15:00_Beijing_display_clock_not_verified_exact_settlement',
            'adjustment': 'already_verified_split_unit_correction_rebased_to_first_displayed_observation',
            'total_return': False}
        if symbol != BENCHMARK:
            provenance['benchmark'] = {'symbol': BENCHMARK, 'price': point.get('prices', {}).get(BENCHMARK),
                'source': point.get('price_provenance', {}).get(BENCHMARK),
                'bar_available_at': point.get('bar_available_at', {}).get(BENCHMARK)}
        row = {'at': day + 'T15:00:00+08:00', 'date': day, 'value': value, 'provenance': provenance}
        if symbol != BENCHMARK:
            row['benchmark_value'] = benchmark_value
        rows.append(row)
    return rows, {'invalid_rows': invalid, 'status': 'observed_prices', 'observed_window': len(rows)}


def _intraday_points(symbol, intraday):
    if not isinstance(intraday, dict):
        return [], {'invalid_rows': 0, 'status': 'intraday_observations_unavailable'}
    if intraday.get('symbol') != symbol:
        raise ValueError('分时行情与所选ETF不一致')
    selected = {}
    invalid = 0
    for quote in intraday.get('rows', []):
        stamp = _at(quote.get('quote_at'))
        price, previous_close = _positive(quote.get('last')), _positive(quote.get('previous_close'))
        if stamp is None or price is None or previous_close is None:
            invalid += 1
            continue
        if quote.get('symbol') not in (None, symbol):
            raise ValueError('分时观测行与所选ETF不一致')
        value = _finite_float((price / previous_close - 1) * 100)
        if value is None:
            invalid += 1
            continue
        key = stamp.isoformat()
        if key in selected and (selected[key]['last'], selected[key]['previous_close']) != (price, previous_close):
            raise ValueError('同一时点存在冲突报价，无法确定同轴观测')
        selected[key] = {'at': key, 'date': stamp.date().isoformat(), 'value': value,
            'last': price, 'previous_close': previous_close,
            'provenance': {k: quote.get(k) for k in
                           ('quote_at', 'acquired_at', 'last', 'previous_close', 'source_sha256', 'observation_id', 'provider', 'eligibility')}}
    rows = [{k: v for k, v in selected[key].items() if k not in ('last', 'previous_close')}
            for key in sorted(selected)]
    return rows, {'invalid_rows': invalid, 'status': 'observed_quotes' if rows else 'no_valid_intraday_prices',
                  'observed_window': len(rows)}


def _metrics(sources, dossier, conflicts):
    specs = [
        ('A_doc', '叙事出现占比 A_doc', '份额', '需要固定日频信源面板、可用分母和可靠叙事编码；当前未形成连续关注度序列。'),
        ('S', '经济变量方向 S', '按方法定义', '需求、盈利、成本等目标变量的方向与驱动须分别编码并验证；不把一般金融语气、原文提及或ETF涨跌当作该方向指标。'),
        ('G_doc', '因果边出现占比 G_doc', '份额', '需要合格日频分母和可靠因果叙事编码；当前档案中的解释原句不是连续因果叙事份额。'),
    ]
    metrics = [{'id': identity, 'name': name, 'unit': unit, 'ready': False, 'value': None,
                'points': [], 'status': 'not_computed', 'reason': reason,
                'method_page': 'methodology', 'modes': ['daily'], 'missing_value_policy': 'unknown_not_zero'}
               for identity, name, unit, reason in specs]
    days = defaultdict(set)
    unlocated = set(conflicts)
    if dossier is not None:
        unlocated.update(source['doc_id'] for source in sources
                         if source.get('doc_id') and _at(source.get('published_at')) is None)
        for source in sources:
            doc_id = source.get('doc_id')
            stamp = _at(source.get('published_at'))
            if not doc_id:
                continue
            if doc_id in unlocated or stamp is None:
                unlocated.add(doc_id)
                continue
            days[stamp.date().isoformat()].add(doc_id)
    count_points = [{'at': day + 'T23:59:59+08:00', 'date': day, 'value': len(ids),
                     'source_ids': sorted(ids), 'basis': COUNT_BASIS}
                    for day, ids in sorted(days.items())]
    excluded = unlocated
    metrics.append({'id': 'observed_documents', 'name': '当前档案关联原文数（日回看）', 'unit': '篇',
        'ready': dossier is not None, 'value': None, 'points': count_points,
        'status': 'retrospective_dossier_count' if dossier is not None else 'narrative_not_selected',
        'reason': '按当前叙事定义已关联文档的原文发表日去重回看；不是当日已可得数、关注度、传播强度或预测输入。同一文档任一版本日期未知或相互冲突时排除计数；缺失日不补0，未采到不等于没有讨论。',
        'basis': COUNT_BASIS, 'method_page': 'methodology', 'modes': ['daily'],
        'missing_value_policy': 'unknown_not_zero', 'excluded_document_ids': sorted(excluded),
        'conflicting_publication_document_ids': sorted(conflicts), 'eligible_for_forecast': False})
    return metrics


def _extent(points, events, metric_points=()):
    stamps = [_at(row.get('at')) for row in list(points) + list(events) + list(metric_points)]
    known = [stamp for stamp in stamps if stamp is not None]
    return {'start': min(known).isoformat() if known else None,
            'end': max(known).isoformat() if known else None}


def build_alignment(symbol, market, intraday, sources, events, dossier=None):
    """Project existing observations onto shared clocks without filling gaps.

    Daily prices and intraday quotes have different bases and remain separate
    modes. Source dates and project-record dates retain their distinct meanings.
    Count bins describe the current dossier retrospectively, never as-of features.
    """
    if not isinstance(symbol, str) or not re.fullmatch(r'\d{6}\.(SZ|SH)', symbol):
        raise ValueError('需要明确所选ETF代码')
    sources = [source for source in (sources or []) if isinstance(source, dict)]
    events = [event for event in (events or []) if isinstance(event, dict)]
    conflicts = _publication_conflicts(sources)
    all_events = _source_events(sources, dossier, conflicts) + _archive_events(events)
    all_events.sort(key=lambda row: (row['at'] is None, row['at'] or '', row['id']))
    unknown_events = [row for row in all_events if row['at'] is None]
    daily, daily_coverage = _daily_points(symbol, market)
    quotes, intraday_coverage = _intraday_points(symbol, intraday)
    metrics = _metrics(sources, dossier, conflicts)
    counts = metrics[-1]['points']
    return {'schema_version': 'etf-narrative-alignment-v1.0', 'selected_symbol': symbol, 'mode': 'daily',
        'benchmark_symbol': None if symbol == BENCHMARK else BENCHMARK,
        'modes': {
            'daily': {'price_label': '已核拆分单位校正的场内收盘价（展示首点=100，不含分红）',
                'points': daily, 'events': all_events, 'unknown_events': unknown_events,
                'extent': _extent(daily, all_events, counts),
                'basis': 'observed_common_daily_split_unit_price_rebased_first_displayed_100_not_total_return',
                'metric_ids': [m['id'] for m in metrics], 'coverage': daily_coverage,
                'clock_convention': '日频价格使用北京时间15:00展示工作时钟，不保证精确交易结算时点；原文和建档保留实际秒级时间。',
                'gaps': '仅显示已采共同观测日；事件可延伸到价格末点之后，未观察价格保持空白。',
                'count_convention': '计数箱标在原文日期23:59:59，仅用于当前定义的日回看，不是当日已可得指标。'},
            'intraday': {'price_label': '实际报价相对提供方昨收的涨跌（%）',
                'points': quotes, 'events': all_events, 'unknown_events': unknown_events,
                'extent': _extent(quotes, all_events), 'basis': 'observed_quote_last_vs_supplier_previous_close_percent',
                'metric_ids': [], 'coverage': intraday_coverage,
                'clock_convention': '使用已保存报价的真实quote_at，未制造分钟K线或基准行情。',
                'gaps': '本页取得的离散有效报价，观测间隔和停采期均有缺口；不能解释为完整分时曲线。'}},
        'metrics': metrics,
        'correlation': {'status': 'insufficient_aligned_series', 'value': None, 'paired_observations': 0,
            'reason': '没有连续、合格且同频的叙事指标与ETF变动配对样本；回看原文数和档案事件不能代替相关系数输入。'},
        'causal_effect': None, 'forecast_probability': None, 'interpolated': False,
        'model_calls': 0, 'read_only': True}
