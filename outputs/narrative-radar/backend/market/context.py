"""Retrospective exchange-price context, separately gated from return labels."""
from collections import defaultdict
from datetime import date, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

from backend.domain.schemas import parse_aware

CN = timezone(timedelta(hours=8))
SYMBOLS = ('159995.SZ', '510300.SH')


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def validate_bar(bar):
    if bar['symbol'] not in SYMBOLS:
        raise ValueError('Unconfigured ETF')
    date.fromisoformat(bar['date'])
    prices = {k: Decimal(str(bar[k])) for k in ('open','close','high','low')}
    if not all(v.is_finite() and v > 0 for v in prices.values()):
        raise ValueError('Positive finite raw prices required')
    if not prices['low'] <= min(prices['open'],prices['close']) <= max(prices['open'],prices['close']) <= prices['high']:
        raise ValueError('Invalid OHLC bounds')
    if bar['adjustment'] not in {'none_fqt0','none'}:
        raise ValueError('Raw prices required; do not apply splits twice')
    # This session-clock convention does NOT prove exchange-calendar completeness.
    if parse_aware(bar['captured_at']) < parse_aware(bar['date']+'T15:00:00+08:00'):
        raise ValueError('Unfinished daily session must not be treated as a closing bar')
    if parse_aware(bar['available_at']) < parse_aware(bar['captured_at']):
        raise ValueError('Market availability cannot precede capture')
    return {**bar, **{k:str(v) for k,v in prices.items()}}


def context(payload, as_of):
    cutoff = parse_aware(as_of)
    eligible = [validate_bar(b) for b in payload['bars'] if parse_aware(b['available_at']) <= cutoff]
    groups = defaultdict(list)
    for bar in eligible: groups[(bar['symbol'],bar['date'])].append(bar)
    selected = {}; revisions = 0
    for key, versions in groups.items():
        versions.sort(key=lambda b:parse_aware(b['available_at']))
        latest = versions[-1]
        tied = [b for b in versions if parse_aware(b['available_at']) == parse_aware(latest['available_at'])]
        if len({tuple(Decimal(b[k]) for k in ('open','close','high','low')) for b in tied}) > 1:
            raise ValueError('Conflicting prices at the same availability time')
        selected[key] = latest
        revisions += int(len({tuple(Decimal(b[k]) for k in ('open','close','high','low')) for b in versions}) > 1)
    dates = {symbol:{day for s,day in selected if s == symbol} for symbol in SYMBOLS}
    common = sorted(dates[SYMBOLS[0]] & dates[SYMBOLS[1]])
    actions = [a for a in payload['actions'] if parse_aware(a['available_at']) <= cutoff
               and parse_aware(a['captured_at']) <= cutoff]
    bases = {}; points = []
    for day in common:
        point = {'date':day,'prices':{},'raw_normalized':{},'split_normalized':{},'bar_available_at':{},'price_provenance':{}}
        for symbol in SYMBOLS:
            bar = selected[(symbol,day)]; close = Decimal(bar['close']); factor = Decimal(1)
            for action in actions:
                if action['symbol'] == symbol and action['effective_date'] <= day:
                    multiplier = Decimal(action['units_multiplier'])
                    if not multiplier.is_finite() or multiplier <= 0:
                        raise ValueError('Positive split multiplier required')
                    factor *= multiplier
            bases.setdefault(symbol,(close,close*factor))
            point['prices'][symbol] = float(close)
            point['raw_normalized'][symbol] = float(close / bases[symbol][0] * 100)
            point['split_normalized'][symbol] = float(close * factor / bases[symbol][1] * 100)
            point['bar_available_at'][symbol] = bar['available_at']
            point['price_provenance'][symbol] = {k:bar.get(k) for k in
                ('source_id','source_sha256','capture_layer','captured_at','available_at')}
        points.append(point)
    return {'snapshot_id':payload['snapshot_id'],'as_of':as_of,'points':points,'actions':actions,
            'market_object':'exchange_traded_price_not_fund_NAV_or_index_return',
            'price_revision_dates':revisions,
            'unmatched_dates':{symbol:sorted(days-set(common)) for symbol,days in dates.items()},
            'calendar_status':'observed_common_sessions_not_independently_complete',
            'analysis_scope':'retrospective_context_not_frozen_forecast',
            'total_return_ready':False,'five_trading_day_label_ready':False,
            'cash_distributions_complete':False,'benchmark_exposure_known':False,
            'description':'两只场内ETF的已采收盘价；拆分单位校正仅应用已核事件，不含分红、费用或再投资。'}


def align(points, stamp):
    if not stamp:
        return {'at':None,'baseline_date':None,'following_observed_close_dates':[], 'status':'timestamp_unknown'}
    at = parse_aware(stamp)
    before = [p['date'] for p in points if parse_aware(p['date']+'T15:00:00+08:00') < at]
    after = [p['date'] for p in points if parse_aware(p['date']+'T15:00:00+08:00') > at]
    return {'at':stamp,'baseline_date':before[-1] if before else None,
            'following_observed_close_dates':after,'status':'observed_followup' if after else 'no_following_bar_yet',
            'not_entry_or_five_day_label':True}


def holdings_context(payload, documents, as_of):
    cutoff = parse_aware(as_of)
    reports = [r for r in payload['holdings_reports'] if parse_aware(r['available_at']) <= cutoff
               and parse_aware(r['captured_at']) <= cutoff]
    latest = max(reports,key=lambda r:parse_aware(r['available_at'])) if reports else None
    source_views = []
    for doc in documents:
        at = parse_aware(doc['published_at']) if doc.get('published_at') else None
        then = [r for r in reports if at and parse_aware(r['available_at']) <= at]
        report = max(then,key=lambda r:parse_aware(r['available_at'])) if then else None
        project_then = [r for r in then if parse_aware(r['captured_at']) <= at]
        matches = []
        if report:
            for row in report['rows']:
                if row['stock_name'] in doc['claim_text'] or re.search(r'(?<!\d)'+re.escape(row['stock_code'])+r'(?!\d)',doc['claim_text']):
                    matches.append({**row,'mapping_status':'literal_recall_pending_semantic_review'})
        source_views.append({'doc_id':doc['doc_id'],'published_at':doc.get('published_at'),
                             'historical_public_report_period_end':report['report_period_end'] if report else None,
                             'project_already_captured_report':bool(project_then),
                             'historical_public_availability_is_conservative_assumption':True,
                             'matched_entities':matches,'direct_exposure_weight':None,
                             'status':'unreviewed_entity_matches' if matches else 'no_verified_direct_mapping'})
    return {'latest_report':latest,'sources':source_views,'benchmark_report':None,
            'benchmark_relative_exposure':None,'weighted_narrative_exposure':None,
            'interpretation':'披露持仓是报告期快照，名称命中仅供核对；海外同行背景不自动获得基金权重。'}


class MarketContext:
    def __init__(self, root): self.root = Path(root)

    def read(self):
        base = self.root/'data/market_context'
        if not (base/'latest.json').exists(): return None
        binding = json.loads((base/'latest.json').read_text(encoding='utf8'))
        if not re.fullmatch(r'market-context-[a-f0-9]{12}',binding['snapshot_id']):
            raise ValueError('Invalid market snapshot identity')
        path = base/binding['snapshot_id']/'context.json'
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != binding['sha256']:
            raise ValueError('Market snapshot changed')
        payload = json.loads(raw)
        if payload.get('snapshot_id') != binding['snapshot_id']:
            raise ValueError('Market identity and binding differ')
        identity_payload = {k:v for k,v in payload.items() if k != 'snapshot_id'}
        if 'market-context-' + sha256(canonical(identity_payload).encode()).hexdigest()[:12] != binding['snapshot_id']:
            raise ValueError('Market snapshot payload identity differs')
        return payload

    def view(self, as_of, dossier=None):
        payload = self.read()
        if payload is None:
            return {'status':'market_snapshot_unavailable','points':[],'total_return_ready':False,
                    'five_trading_day_label_ready':False,'cash_distributions_complete':False}
        result = context(payload,as_of); result['status'] = 'ok'
        docs = []
        if dossier:
            for entry in dossier['record']['evidence']:
                if entry['version'] != dossier['record']['version'] or entry['relation'] == 'related_context': continue
                c = entry['candidate']
                docs.append({'doc_id':c['doc_id'],'published_at':c['published_at'],'claim_text':'\n'.join(q['quote'] for q in c['edge']['evidence'])})
            result['narrative'] = {'narrative_id':dossier['narrative_id'],'title':dossier['record']['definition']['title'],
                'source_times':[{'doc_id':e['candidate']['doc_id'],'published':align(result['points'],e['candidate']['published_at']),
                                 'available':align(result['points'],e['candidate']['available_at'])} for e in dossier['record']['evidence']
                                if e['version'] == dossier['record']['version'] and e['relation'] != 'related_context'],
                'causal_effect_estimated':False}
        result['holdings'] = holdings_context(payload,docs,as_of)
        return result


def agent_projection(view, dossier):
    """Bounded frozen facts for one selected dossier, without a 428-row prompt."""
    report = view['holdings']['latest_report']
    result = {k:view[k] for k in ('snapshot_id','as_of','market_object','analysis_scope',
                                 'total_return_ready','five_trading_day_label_ready',
                                 'cash_distributions_complete','benchmark_exposure_known')}
    latest_bar = view['points'][-1] if view['points'] else None
    latest_bar = None if latest_bar is None else {k:latest_bar[k] for k in
        ('date','prices','bar_available_at','price_provenance')}
    result.update(catalog_snapshot_id=dossier['snapshot_id'],narrative_id=dossier['narrative_id'],
                  observed_date_count=len(view['points']),
                  latest_observed_bar=latest_bar,
                  source_alignment=view['narrative']['source_times'],
                  actions=view['actions'],exposure_sources=view['holdings']['sources'],
                  directly_verified_exposure_weight=None)
    result = json.loads(canonical(result))
    # A recall hit is not an accepted mapping. Keep report weights out of LLM
    # recall lists until a dedicated mapping review exists.
    for source in result['exposure_sources']:
        source['matched_entities']=[{k:row[k] for k in ('stock_code','stock_name','mapping_status')}
                                    for row in source['matched_entities']]
    result['holdings_report']=None if not report else {k:report[k] for k in
        ('symbol','report_period_end','disclosure_sent_date','available_at','captured_at','source_url','source_sha256','current_daily_portfolio')}
    result['host_explanation']='最新价格字段是原始场内收盘价。网页校正曲线仅调整已核拆分的份额单位，不含分红，不是总回报。无后续行情时等待，不填未来收益；没有经核持仓或业务映射时不赋权，不估因果贡献。'
    result['market_context_id']=sha256(canonical(result).encode()).hexdigest()
    return result
