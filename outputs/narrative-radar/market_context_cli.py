"""Manual offline market-context build from immutable captured sources."""
from contextlib import closing
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from backend.market.context import canonical, validate_bar, SYMBOLS

ROOT = Path(__file__).resolve().parent


def hashed_json(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected: raise ValueError('Source bytes changed')
    return json.loads(raw)


def wrapper_bars(path, symbol, source):
    wrapper = json.loads(path.read_text(encoding='utf8'))
    normalized = wrapper['normalized']
    raw = {str(r['日期']):r for r in wrapper['raw_rows']}
    digest = sha256(path.read_bytes()).hexdigest()
    result = []
    for row in normalized:
        for key, field in [('open','开盘'),('close','收盘'),('high','最高'),('low','最低')]:
            if Decimal(str(row[key])) != Decimal(str(raw[row['date']][field])):
                raise ValueError('Normalized market price differs from captured dataframe')
        result.append(validate_bar({**{k:row[k] for k in ('date','open','close','high','low')},
            'symbol':symbol,'captured_at':wrapper['captured_at'],'available_at':wrapper['captured_at'],
            'adjustment':'none_fqt0','source_id':source,'source_sha256':digest,
            'capture_layer':'akshare_dataframe_not_exchange_wire','volume_unit_verified':False}))
    return result


def build(root=ROOT):
    root = Path(root).resolve(); probe = root.parents[1]/'work/p0_data_probe'
    bars = []
    with (root/'data/probe/ETF日行情_852行.csv').open(encoding='utf-8-sig') as f:
        csv_rows = list(csv.DictReader(f))
    for symbol in SYMBOLS:
        code=symbol[:6]; log=json.loads((probe/('em_kline_'+code+'.log.json')).read_text(encoding='utf8'))
        raw=hashed_json(probe/('em_kline_'+code+'.raw'),log['sha256'])
        provider={s.split(',')[0]:s.split(',') for s in raw['data']['klines']}
        for row in csv_rows:
            if row['symbol'] != symbol: continue
            if row['response_sha256'] != log['sha256']: raise ValueError('CSV source hash differs')
            fields=provider[row['date']]
            for i,key in enumerate(('open','close','high','low'),1):
                if Decimal(row[key]) != Decimal(fields[i]): raise ValueError('CSV price differs from original entity')
            bars.append(validate_bar({**{k:row[k] for k in ('symbol','date','open','close','high','low')},
                'captured_at':row['retrieved_at'],'available_at':row['retrieved_at'],'adjustment':row['adjustment'],
                'source_id':'p0_eastmoney_raw_entity','source_sha256':log['sha256'],
                'capture_layer':'captured_provider_http_entity','volume_unit_verified':False}))
        recent=root/'data/acquisition/akshare-20261013-6e26978db8'/('market-em-'+code+'.json')
        manifest=json.loads((recent.parent/'manifest.json').read_text(encoding='utf8'))
        attempt=next(a for a in manifest['attempts'] if a['kind']=='market' and a['symbol']==symbol and a['status']=='ok')
        hashed_json(recent,attempt['sha256'])
        bars.extend(wrapper_bars(recent,symbol,'akshare-20261013-6e26978db8'))
    ledger=root/'.private-social/daily-collection/ledger.sqlite'
    with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro',uri=True)) as db:
        for run_id,source_id,raw in db.execute("SELECT run_id,source_id,payload FROM observations WHERE json_extract(payload,'$.platform')='market'"):
            if not re.fullmatch(r'collection-[a-f0-9]{12}',run_id): raise ValueError('Invalid run identity')
            row=json.loads(raw);source=json.loads(db.execute('SELECT payload FROM sources WHERE run_id=? AND source_id=?',(run_id,source_id)).fetchone()[0])
            seen=set(); origin=run_id
            while source.get('reused_from_run'):
                if origin in seen: raise ValueError('Market reuse cycle')
                seen.add(origin);origin=source['reused_from_run']
                if not re.fullmatch(r'collection-[a-f0-9]{12}',origin): raise ValueError('Invalid reused run')
                source=json.loads(db.execute('SELECT payload FROM sources WHERE run_id=? AND source_id=?',(origin,source_id)).fetchone()[0])
            symbol=row['market_fields']['symbol']
            path=root/'.private-social/daily-collection/runs'/origin/'market'/(symbol[:6]+'.json')
            recovered=wrapper_bars(path,symbol,origin)
            chosen=next(b for b in recovered if b['date']==row['trade_date'])
            if any(Decimal(chosen[k]) != Decimal(str(row['market_fields'][k])) for k in ('open','close','high','low')):
                raise ValueError('Ledger market price differs from captured dataframe')
            if chosen['captured_at'] != row['captured_at']: raise ValueError('Market reuse capture differs')
            bars.append(chosen)
    # Announcement text and first pages independently checked this stage.
    result_log=json.loads((probe/'cninfo_159995_split.log.json').read_text(encoding='utf8'))
    plan_log=json.loads((probe/'cninfo_159995_split_plan.log.json').read_text(encoding='utf8'))
    for name,log in [('cninfo_159995_split',result_log),('cninfo_159995_split_plan',plan_log)]:
        if sha256((probe/(name+'.raw')).read_bytes()).hexdigest()!=log['sha256']: raise ValueError('Corporate action original changed')
    action={'symbol':'159995.SZ','kind':'split','units_multiplier':'2','record_date':'2026-07-06',
        'effective_date':'2026-07-07','announcement_date':'2026-07-07','plan_announcement_date':'2026-06-29',
        'available_at':'2026-07-08T21:00:00+08:00','availability_basis':'next_day_21h_conservative_date_only_result_notice',
        'captured_at':result_log['requested_at'],'source_url':result_log['url'],'source_sha256':result_log['sha256'],
        'plan_url':plan_log['url'],'plan_sha256':plan_log['sha256'],'source_pages':[1,2,3],
        'title':'159995基金份额1拆2','full_corporate_action_history_verified':False}
    audit=json.loads((root/'research/ETF披露来源与权重精度复核.json').read_text(encoding='utf8'))
    proof=next(p for p in audit['source_documents'] if p['citekey']=='ChinaAMC159995Interim2026')
    if sha256((root.parents[1]/proof['original_path']).read_bytes()).hexdigest()!=proof['sha256']: raise ValueError('Holdings source changed')
    holdings_file=root/'data/probe/半导体ETF披露持仓_70行.csv'
    source_check=json.loads((root/'config/market_holdings_source_check_v01.json').read_text(encoding='utf8'))
    if (sha256(holdings_file.read_bytes()).hexdigest()!=source_check['csv_sha256']
            or proof['sha256']!=source_check['source_sha256']):
        raise ValueError('Holdings CSV differs from independently re-read PDF table')
    with holdings_file.open(encoding='utf-8-sig') as f:
        rows=list(csv.DictReader(f))
    for row in rows:
        weight=Decimal(row['weight_pct_nav']);fair=Decimal(row['fair_value_cny'])
        if not Decimal(0)<=weight<=Decimal(100) or fair<0: raise ValueError('Invalid reported holdings')
        row.update(positive_holding_rounded_zero=weight==0 and fair>0,weight_denominator='fund_NAV',
                   weight_precision='printed_two_decimal_percent',row_id='2026H1:'+row['stock_code'])
    if len(rows)!=70 or sum(Decimal(r['weight_pct_nav']) for r in rows)!=Decimal('99.78'):
        raise ValueError('Holdings table differs from reviewed source')
    report={'symbol':'159995.SZ','report_period_end':'2026-06-30','disclosure_sent_date':'2026-08-31',
            'available_at':'2026-09-01T21:00:00+08:00','availability_basis':'conservative_next_day_research_cutoff_not_official_intraday_time',
            'captured_at':proof['captured_at'],'source_sha256':proof['sha256'],'source_url':rows[0]['source_url'],
            'rows':rows,'rounded_weight_sum_pct':'99.78','current_daily_portfolio':False}
    # Identical reobservations stay one version; changed prices remain separate.
    unique={canonical(b):b for b in bars}
    payload={'schema_version':'market-context-v0.1','bars':sorted(unique.values(),key=canonical),'actions':[action],
             'holdings_reports':[report],'full_action_history_verified':False,
             'session_clock_reference':'https://investor.szse.cn/knowledge/stock/deal/t20191204_572383.html',
             'session_clock_status':'15h_normal_session_convention_not_complete_calendar'}
    identity='market-context-'+sha256(canonical(payload).encode()).hexdigest()[:12]
    payload['snapshot_id']=identity; raw=canonical(payload).encode();base=root/'data/market_context';folder=base/identity
    folder.mkdir(parents=True,exist_ok=True);path=folder/'context.json'
    if path.exists() and path.read_bytes()!=raw: raise ValueError('Immutable market snapshot differs')
    if not path.exists():path.write_bytes(raw)
    binding={'snapshot_id':identity,'sha256':sha256(raw).hexdigest()}
    temp=base/'latest.tmp';temp.write_text(canonical(binding),encoding='utf8');temp.replace(base/'latest.json')
    return {'snapshot_id':identity,'bar_observations':len(payload['bars']),'holdings':len(rows),'network_calls':0}


if __name__=='__main__':print(json.dumps(build(),ensure_ascii=False))
