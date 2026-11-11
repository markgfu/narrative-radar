"""Local, descriptive ETF analysis; no fetching or narrative-effect estimation.

All price statistics use the same saved closing-price window and correction
basis. Calendar gaps are not invented sessions, cash distributions are not total
returns, and holdings disclosure time is separate from project acquisition.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import statistics

from backend.adapters.etf_live import normalize_quotes, normalize_universe, UNIVERSE_URL, UNIVERSE_PROVIDER
from backend.adapters.etf_profile import normalize_overview, normalize_holdings, VERSION as PROFILE_VERSION
from backend.market.context import MarketContext

CN = timezone(timedelta(hours=8))
VERSION = 'etf-analytics-v44.1'
METRIC_KEYS = ('window_return_pct', 'current_drawdown_pct', 'max_drawdown_pct',
               'sample_volatility_pct', 'annualized_volatility_pct')


def _at(value):
    try:
        value = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
        return value.astimezone(CN) if isinstance(value, datetime) and value.tzinfo and value.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _number(value, *, positive=False):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        finite_float = float(number)
        return number if number.is_finite() and math.isfinite(finite_float) and (finite_float > 0 if positive else finite_float >= 0) else None
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _day(value):
    try:
        return date.fromisoformat(value).isoformat() if isinstance(value, str) else None
    except ValueError:
        return None


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def _read_json(path, limit=12_000_000):
    if path.stat().st_size > limit:
        raise ValueError('Saved ETF snapshot exceeds the read bound')
    return json.loads(path.read_text(encoding='utf8'))


def _price_analysis(payload, symbol, cutoff):
    basis = {'label': '已核拆分单位校正的场内收盘价', 'adjustment': 'verified_split_units_only',
             'market_object': 'exchange_traded_price_not_NAV', 'currency': 'CNY',
             'total_return': False, 'cash_distributions_complete': False,
             'full_action_history_verified': payload.get('full_action_history_verified') is True}
    result = {'status': 'insufficient_data', 'window': {'start': None, 'end': None, 'bars': 0, 'returns': 0,
              'calendar_status': 'observed_sessions_not_independently_complete'},
              'metrics': {key: None for key in METRIC_KEYS}, 'curve': [], 'price_basis': basis,
              'actions_applied': [], 'source_snapshot_id': payload.get('snapshot_id'),
              'rejected_rows': [], 'revised_dates': 0, 'limitations': [
                  '所有收益和回撤仅针对下列已保存收盘样本窗口，不代表近一月、近一年或成立以来表现。',
                  '没有独立核清完整交易日历；样本波动是相邻已保存观测收益的样本标准差，不称日波动且不年化。',
                  '仅校正已核拆分的份额单位，不含现金分红再投资；这是场内价格变化，不是基金净值或总回报。']}
    if not basis['full_action_history_verified']:
        result['limitations'].append('完整拆分与分红历史尚未核清，价格统计为暂定描述。')
    selected = {}
    for bar in payload.get('bars', []):
        if not isinstance(bar, dict) or bar.get('symbol') != symbol:
            continue
        day, captured, available = _day(bar.get('date')), _at(bar.get('captured_at')), _at(bar.get('available_at'))
        if (captured and captured > cutoff) or (available and available > cutoff):
            continue
        reason = None
        values = {key: _number(bar.get(key), positive=True) for key in ('open', 'high', 'low', 'close')}
        if not day or not captured or not available or available < captured:
            reason = 'unknown_or_inconsistent_price_clock'
        elif captured < _at(day + 'T15:00:00+08:00'):
            reason = 'unfinished_session_not_closing_bar'
        elif bar.get('adjustment') not in {'none', 'none_fqt0'}:
            reason = 'unverified_or_already_adjusted_price_basis'
        elif not all(values.values()) or not values['low'] <= min(values['open'], values['close']) <= max(values['open'], values['close']) <= values['high']:
            reason = 'invalid_ohlc'
        elif not _hash(bar.get('source_sha256')) or not bar.get('source_id'):
            reason = 'missing_price_provenance'
        if reason:
            result['rejected_rows'].append({'date': day, 'reason': reason})
            continue
        old = selected.get(day)
        if old and available == old[0] and tuple(values.values()) != tuple(old[1].values()):
            result['status'] = 'blocked'
            result['limitations'].append('同一可得时点出现冲突收盘价格，暂停计算。')
            return result
        if old and tuple(values.values()) != tuple(old[1].values()):
            result['revised_dates'] += 1
        if old is None or available > old[0]:
            selected[day] = (available, values, bar)
    actions = []
    for action in payload.get('actions', []):
        if not isinstance(action, dict) or action.get('symbol') != symbol:
            continue
        captured, available, effective = _at(action.get('captured_at')), _at(action.get('available_at')), _day(action.get('effective_date'))
        if (captured and captured > cutoff) or (available and available > cutoff):
            continue
        if effective and effective > cutoff.date().isoformat():
            continue
        if (not captured or not available or not effective or action.get('kind') != 'split'
                or _number(action.get('units_multiplier'), positive=True) is None
                or not _hash(action.get('source_sha256')) or not action.get('source_url')):
            result['status'] = 'blocked'
            result['limitations'].append('已存公司行动缺少可核拆分单位或来源，暂停价格统计。')
            return result
        identity = (effective, action['source_sha256'])
        duplicate = next((a for a in actions if (a['effective_date'], a['source_sha256']) == identity), None)
        if duplicate:
            if Decimal(str(duplicate['units_multiplier'])) != Decimal(str(action['units_multiplier'])):
                result['status'] = 'blocked'
                result['limitations'].append('同一来源的拆分单位记录相互冲突，暂停计算。')
                return result
            continue
        if any(a['effective_date'] == effective for a in actions):
            result['status'] = 'blocked'
            result['limitations'].append('同一生效日有不同拆分记录，需复核后再计算。')
            return result
        actions.append({key: action.get(key) for key in ('symbol', 'kind', 'effective_date', 'units_multiplier',
                        'source_url', 'source_sha256', 'source_pages', 'title', 'available_at', 'captured_at')})
    result['actions_applied'] = sorted(actions, key=lambda item: item['effective_date'])
    if result['rejected_rows']:
        result['limitations'].append('存在不合格价格行；为避免把缺失片段当完整窗口，暂停指标，保留缺失原因。')
        result['status'] = 'blocked'
        return result
    peak, first, previous = None, None, None
    returns, drawdowns, curve = [], [], []
    for day, (_, values, original) in sorted(selected.items()):
        factor = Decimal(1)
        for action in actions:
            if action['effective_date'] <= day:
                factor *= Decimal(str(action['units_multiplier']))
        adjusted = values['close'] * factor
        if not math.isfinite(float(adjusted)) or adjusted <= 0:
            result['status'] = 'blocked'
            result['limitations'].append('拆分校正结果超出可用数值范围，暂停计算。')
            return result
        if previous is not None:
            change = adjusted / previous - 1
            if not math.isfinite(float(change)) or not math.isfinite(float(adjusted / first * 100)):
                result['status'] = 'blocked'
                result['limitations'].append('观测收益超出可用数值范围，暂停计算。')
                return result
            if abs(change) > Decimal('.4') and not basis['full_action_history_verified']:
                result['status'] = 'blocked'
                result['limitations'].append('相邻观测出现超过40%的未解释价格跳变；这是待复核门槛，不是统计或交易指标。')
                return result
            returns.append(float(change))
        first = adjusted if first is None else first
        peak = adjusted if peak is None else max(peak, adjusted)
        drawdown = float((adjusted / peak - 1) * 100)
        drawdowns.append(drawdown)
        curve.append({'date': day, 'close': float(values['close']), 'split_adjusted_close': float(adjusted),
                      'normalized': float(adjusted / first * 100), 'drawdown_pct': drawdown,
                      'provenance': {key: original.get(key) for key in ('source_id', 'source_sha256', 'captured_at', 'available_at', 'capture_layer')}})
        previous = adjusted
    result['curve'] = curve
    result['window'].update(start=curve[0]['date'] if curve else None, end=curve[-1]['date'] if curve else None,
                            bars=len(curve), returns=len(returns))
    if len(curve) < 2:
        return result
    result['metrics'].update(window_return_pct=(curve[-1]['normalized'] - 100),
        current_drawdown_pct=drawdowns[-1], max_drawdown_pct=min(drawdowns),
        sample_volatility_pct=statistics.stdev(returns) * 100 if len(returns) >= 2 else None)
    result['status'] = 'ok' if basis['full_action_history_verified'] else 'provisional'
    result['drawdown_convention'] = 'nonpositive_percentage_zero_at_running_sample_peak'
    return result


def _holdings(payload, profile, symbol, cutoff):
    empty = {'status': 'unavailable', 'report_period_end': None, 'published_at': None, 'available_at': None,
             'available_at_semantics': 'project_available_at_after_actual_capture',
             'acquired_at': None, 'source_url': None, 'source_sha256': None, 'source_kind': None,
             'clocks': {'publication_precision': 'unknown', 'published_date': None,
                        'public_availability_basis': None, 'historical_public_available_at_assumed': None,
                        'project_acquired_at': None, 'project_available_at': None,
                        'historical_reconstruction_only': False},
             'rows': [], 'top10_weight_pct': None, 'reported_weight_sum_pct': None,
             'current_daily_portfolio': False, 'latest_ever_disclosure_verified': False,
             'provider_comparison': None, 'limitations': ['持仓是报告期末快照，不代表当前实时持仓；名称命中不构成叙事业务暴露。']}
    official = [report for report in payload.get('holdings_reports', []) if isinstance(report, dict)
                and report.get('symbol') == symbol and _day(report.get('report_period_end'))
                and _at(report.get('captured_at')) and _at(report['captured_at']) <= cutoff
                and _at(report.get('available_at')) and _at(report['available_at']) <= cutoff
                and _hash(report.get('source_sha256')) and report.get('source_url')]
    report = max(official, key=lambda row: (row['report_period_end'], row['available_at'])) if official else None
    rows, seen, failures = [], set(), []
    provider_rows = profile.get('holdings', [])
    raw_rows = report.get('rows', []) if report else provider_rows
    for row in raw_rows:
        code, name = row.get('stock_code', row.get('code')), row.get('stock_name', row.get('name'))
        weight = _number(row.get('weight_pct_nav'))
        if not isinstance(code, str) or not re.fullmatch(r'\d{6}', code) or not isinstance(name, str) or not name or code in seen or weight is None or weight > 100:
            failures.append('invalid_or_duplicate_holding')
            continue
        seen.add(code)
        rows.append({'code': code, 'name': name, 'weight_pct_nav': float(weight),
                     'pdf_page': row.get('pdf_page'), 'weight_precision': row.get('weight_precision'),
                     'weight_denominator': 'fund_NAV', 'source_url': row.get('source_url') or (report or {}).get('source_url'),
                     'published_at': row.get('published_at'), 'report_period_end': (report or {}).get('report_period_end') or row.get('period')})
    if failures or sum(row['weight_pct_nav'] for row in rows) > 101:
        return {**empty, 'status': 'blocked', 'limitations': empty['limitations'] + ['持仓存在重复、无效权重或合计异常，暂不显示权重。']}
    if not rows:
        for error in profile.get('errors', []):
            if isinstance(error, dict) and error.get('source') == 'holdings':
                code = error.get('http_status')
                empty['limitations'].append('第三方持仓读取失败' + ('（HTTP ' + str(code) + '）' if isinstance(code, int) else '') + '，未用旧期或推测数据填补。')
                empty['acquisition_error'] = {key: error.get(key) for key in ('source', 'reason', 'http_status', 'source_url')}
        return empty
    rows.sort(key=lambda row: (-row['weight_pct_nav'], row['code']))
    first = raw_rows[0]
    source = report or first
    if report:
        # Legacy market snapshots used available_at for a retrospective public
        # availability assumption. It must never become project availability
        # before the actual capture. Preserve that legacy clock separately.
        project_available = max(_at(report['captured_at']), _at(report['available_at'])).isoformat()
        published_date = _day(report.get('disclosure_sent_date'))
        result = {**empty, 'status': 'official_disclosure', 'report_period_end': report['report_period_end'],
                  'published_at': report.get('disclosure_sent_date'), 'available_at': project_available,
                  'acquired_at': report.get('captured_at'), 'source_kind': 'official_fund_disclosure',
                  'source_url': report['source_url'], 'source_sha256': report['source_sha256'],
                  'clocks': {'publication_precision': 'date_only' if published_date else 'unknown',
                             'published_date': published_date,
                             'public_availability_basis': report.get('availability_basis') or 'legacy_report_available_at_historical_assumption_not_verified_intraday',
                             'historical_public_available_at_assumed': report.get('available_at'),
                             'project_acquired_at': report.get('captured_at'),
                             'project_available_at': project_available,
                             'historical_reconstruction_only': True}}
        result['limitations'].append('历史公开可用时点是回顾性保守假定；正式项目时点以实际取得后的可用时间为准。')
        if profile.get('holdings_period') == report['report_period_end'] and provider_rows:
            actual = {row['stock_code'] for row in raw_rows}
            vendor = {row['code'] for row in provider_rows}
            result['provider_comparison'] = {'report_period_end': report['report_period_end'], 'official_rows': len(raw_rows),
                'third_party_rows': len(provider_rows), 'only_third_party_codes': sorted(vendor - actual),
                'only_official_codes': sorted(actual - vendor),
                'status': 'identity_sets_match_only' if actual == vendor else 'disclosure_discrepancy_requires_review'}
            if actual != vendor:
                result['limitations'].append('同一期第三方持仓与已核官方表存在代码差异；本页优先官方披露，未合并两表。')
    else:
        acquired = _at(source.get('available_at')) or _at(profile.get('acquired_at'))
        completed = _at(profile.get('acquired_at'))
        project_available = max(stamp for stamp in (acquired, completed) if stamp is not None).isoformat() if acquired or completed else None
        result = {**empty, 'status': 'third_party_disclosure', 'report_period_end': profile.get('holdings_period'),
                  'published_at': None, 'available_at': project_available, 'acquired_at': profile.get('acquired_at'),
                  'source_kind': 'third_party_reported_fund_holdings', 'source_url': source.get('source_url'),
                  'source_sha256': source.get('source_sha256'),
                  'clocks': {'publication_precision': 'unknown', 'published_date': None,
                             'public_availability_basis': 'third_party_capture_only_publication_unknown',
                             'historical_public_available_at_assumed': None,
                             'project_acquired_at': acquired.isoformat() if acquired else None,
                             'project_available_at': project_available,
                             'historical_reconstruction_only': False}}
        result['limitations'].append('第三方转述持仓，尚未由基金公司原始披露复核；披露发布时间未知，不能用于历史时点暴露。')
    result.update(rows=rows, top10_weight_pct=sum(row['weight_pct_nav'] for row in rows[:10]),
                  reported_weight_sum_pct=sum(row['weight_pct_nav'] for row in rows),
                  rows_count=len(rows), weight_unit='percent_of_fund_NAV')
    return result


class ETFAnalytics:
    """A view never creates a file, fetches a source, or changes saved settings."""
    def __init__(self, root, *, profile=None, monitor=None, market=None, clock=None):
        self.root = Path(root).resolve()
        self.profile, self.monitor, self.market = profile, monitor, market or MarketContext(root)
        self.clock = clock or (lambda: datetime.now(CN))

    def _profile(self, symbol):
        if self.profile is not None:
            value = self.profile.snapshot(symbol, refresh=False)
            if value.get('symbol') != symbol or value.get('source_requests') != 0:
                raise ValueError('ETF profile was not a same-symbol local read')
            return value
        path = self.root / '.private-social/etf-onboarding-profile-v14' / (symbol + '.snapshot.json')
        if not path.exists():
            return {}
        value = _read_json(path)
        if value.get('symbol') != symbol or value.get('schema_version') != PROFILE_VERSION or set(value.get('parts', {})) != {'overview', 'holdings'}:
            raise ValueError('Profile cache identity changed')
        parts = value['parts']
        for name, part in parts.items():
            if part is None:
                continue
            digest = part.get('source_sha256')
            if not _hash(digest):
                raise ValueError('Invalid profile hash')
            raw_path = path.parent / 'raw' / (digest + '.bin')
            if raw_path.stat().st_size > 2_000_000:
                raise ValueError('Profile original exceeds read bound')
            raw = raw_path.read_bytes()
            parser = normalize_overview if name == 'overview' else normalize_holdings
            if sha256(raw).hexdigest() != digest or parser(raw, symbol, part['source_url'], part['acquired_at'], digest) != part:
                raise ValueError('Profile original or normalized fields changed')
        overview, holdings = parts['overview'] or {}, parts['holdings'] or {}
        fields = overview.get('fields', {})
        return {'symbol': symbol, 'label': fields.get('基金简称'), 'full_name': fields.get('基金全称'),
                'index': {'name': fields.get('跟踪标的')}, 'manager': {'name': fields.get('基金管理人')},
                'basic_fields': fields, 'holdings': holdings.get('rows', []),
                'holdings_period': holdings.get('latest_returned_period'),
                'acquired_at': value.get('acquired_at'), 'source_url': overview.get('source_url'),
                'source_sha256': overview.get('source_sha256'), 'errors': value.get('errors', [])}

    def _liquidity(self, symbol, cutoff):
        result = {'status': 'unavailable', 'saved_quote': None, 'limitations': [
            '成交额为供应商当日累计观测，不是每日完整成交面板；未核成交量单位不换算成份数。',
            '缺少买卖价差和盘口深度，不能仅据成交额断言交易流动性。']}
        base = self.root / '.private-social/etf-live'
        path = base / 'quote-latest.json'
        if not path.exists():
            return result
        value = _read_json(path)
        digest, acquired = value.get('source_sha256'), _at(value.get('acquired_at'))
        if not _hash(digest) or acquired is None or acquired > cutoff:
            return result
        raw_path = base / 'raw' / (digest + '.bin')
        if raw_path.stat().st_size > 128_000:
            raise ValueError('Quote original exceeds read bound')
        raw = raw_path.read_bytes()
        universe = _read_json(base / 'universe.json')
        universe_digest = universe.get('source_sha256')
        if not _hash(universe_digest) or universe.get('provider') != UNIVERSE_PROVIDER or universe.get('source_url') != UNIVERSE_URL:
            raise ValueError('Quote universe provenance changed')
        universe_path = base / 'raw' / (universe_digest + '.bin')
        if universe_path.stat().st_size > 4_000_000:
            raise ValueError('ETF universe original exceeds read bound')
        universe_raw = universe_path.read_bytes()
        if sha256(universe_raw).hexdigest() != universe_digest or normalize_universe(universe_raw) != universe.get('rows'):
            raise ValueError('Quote universe original changed')
        if sha256(raw).hexdigest() != digest:
            raise ValueError('Quote original changed')
        requested = value.get('requested_symbols', [])
        if not isinstance(requested, list) or not 1 <= len(requested) <= 8 or symbol not in requested:
            return result
        rows, _ = normalize_quotes(raw, requested, universe['rows'], value['acquired_at'])
        row = next((row for row in rows if row['symbol'] == symbol), None)
        if row is None or not _at(row.get('quote_at')) or _at(row['quote_at']) > cutoff:
            return result
        safe = {key: row.get(key) for key in ('quote_at', 'acquired_at', 'turnover_cny', 'turnover_precision',
            'turnover_provider_unit', 'volume_provider_raw', 'volume_unit', 'volume_shares',
            'source_url', 'source_sha256', 'last', 'previous_close', 'change_pct_computed', 'provider')}
        result.update(status='saved_observation', saved_quote=safe)
        return result

    def view(self, symbol):
        if not isinstance(symbol, str) or not re.fullmatch(r'(?:5\d{5}\.SH|1\d{5}\.SZ)', symbol):
            raise ValueError('请选择已加入自选的 ETF 完整代码')
        cutoff = _at(self.clock())
        if cutoff is None:
            raise ValueError('ETF analysis clock must be timezone aware')
        gaps = []
        try:
            payload = self.market.read() or {}
        except (OSError, ValueError, KeyError, TypeError):
            payload = {}
            gaps.append({'scope': 'price_and_official_holdings', 'reason': 'saved_market_snapshot_integrity_failed',
                         'message': '已保存市场快照校验失败，本页未使用其中价格或持仓。'})
        try:
            profile = self._profile(symbol)
        except (OSError, ValueError, KeyError, TypeError):
            profile = {}
            gaps.append({'scope': 'basic_and_provider_holdings', 'reason': 'saved_profile_integrity_failed_or_unavailable',
                         'message': '基本资料或第三方持仓缓存不可用，未以未核内容填补。'})
        profile_at = _at(profile.get('acquired_at'))
        if profile and (profile_at is None or profile_at > cutoff):
            profile = {}
            gaps.append({'scope': 'basic_and_provider_holdings', 'reason': 'profile_not_yet_acquired', 'message': '资料采集时间未知或晚于当前读取时点。'})
        try:
            performance = _price_analysis(payload, symbol, cutoff)
            json.dumps(performance, allow_nan=False)
        except (ArithmeticError, ValueError, TypeError, OverflowError):
            performance = _price_analysis({}, symbol, cutoff)
            performance['status'] = 'blocked'
            performance['limitations'].append('价格统计出现无效数值或字段，未输出不可用结果。')
        holdings = _holdings(payload, profile, symbol, cutoff)
        try:
            liquidity = self._liquidity(symbol, cutoff)
        except (OSError, ValueError, KeyError, TypeError):
            liquidity = {'status': 'unavailable', 'saved_quote': None,
                         'limitations': ['没有通过原文校验且单位明确的已保存成交额，本页未补算。']}
        if performance['status'] in {'insufficient_data', 'blocked'}:
            gaps.append({'scope': 'performance', 'reason': performance['status'], 'message': '尚无足够合格收盘样本计算完整收益与回撤。'})
        if holdings['status'] in {'unavailable', 'blocked'}:
            gaps.append({'scope': 'holdings', 'reason': holdings['status'], 'message': '尚无可展示的已核或明确标注为第三方的持仓披露。'})
        if liquidity['status'] == 'unavailable':
            gaps.append({'scope': 'liquidity', 'reason': 'saved_unit_verified_quote_unavailable', 'message': '尚无通过校验的成交额观测。'})
        basic = {key: profile.get(key) for key in ('label', 'full_name', 'index', 'manager', 'acquired_at', 'source_url', 'source_sha256')}
        basic['fields'] = profile.get('basic_fields', {})
        basic['source_kind'] = 'third_party_fund_archive'
        basic['official_current_verified'] = False
        status = 'unavailable' if performance['status'] in {'insufficient_data', 'blocked'} and holdings['status'] in {'unavailable', 'blocked'} and not basic['full_name'] else 'partial'
        return {'schema_version': VERSION, 'symbol': symbol, 'as_of': cutoff.isoformat(), 'status': status,
                'basic': basic, 'performance': performance, 'holdings': holdings, 'liquidity': liquidity,
                'gaps': gaps, 'source_requests': 0, 'model_calls': 0,
                'research_scope': 'descriptive_saved_sample_not_narrative_correlation_or_causal_estimate'}
