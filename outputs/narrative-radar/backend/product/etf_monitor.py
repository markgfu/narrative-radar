"""Page-driven ETF observations and engineering alerts, without background jobs.

Only ``poll`` may request quotes. Saved quotes are immutable; clock eligibility
is recalculated when read. Alert thresholds are user settings, not paper metrics.
"""
from contextlib import contextmanager, closing
from datetime import datetime, timedelta, timezone, time
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
import threading


BJC = timezone(timedelta(hours=8))
DEFAULT_WATCHLIST = [
    {'symbol': '159995.SZ', 'name': '半导体ETF', 'exchange': 'SZ'},
    {'symbol': '510300.SH', 'name': '沪深300ETF', 'exchange': 'SH'},
]
POLL_TTL_SECONDS = 55
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def aware(value):
    if isinstance(value, str):
        try: value = datetime.fromisoformat(value)
        except (TypeError, ValueError): return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(BJC)


def session(value):
    """A weekday window, not an assertion of a verified trading calendar."""
    if value.weekday() >= 5: return None
    local = value.time()
    if time(9, 30) <= local <= time(11, 30): return 'morning'
    if time(13) <= local <= time(15): return 'afternoon'
    return None


def positive(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


class ETFMonitor:
    def __init__(self, root, provider, clock=None):
        self.root = Path(root).resolve()
        self.path = self.root / '.private-social' / 'etf-monitor' / 'monitor.sqlite'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.provider = provider
        self.clock = clock or (lambda: datetime.now(BJC))
        with _LOCKS_GUARD:
            self.lock = _LOCKS.setdefault(str(self.path), threading.Lock())
        with self.lock, self.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK(id=1),
                    revision INTEGER, watchlist_version INTEGER, rules_version INTEGER,
                    watchlist TEXT, rules TEXT);
                CREATE TABLE IF NOT EXISTS polling(id INTEGER PRIMARY KEY CHECK(id=1),
                    last_attempt_at TEXT, last_success_at TEXT, watchlist_version INTEGER,
                    status TEXT, result TEXT);
                CREATE TABLE IF NOT EXISTS observations(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    observation_id TEXT UNIQUE, symbol TEXT, quote_at TEXT, acquired_at TEXT,
                    market_day TEXT, session TEXT, alert_eligible INTEGER, payload TEXT);
                CREATE INDEX IF NOT EXISTS observation_symbol_time ON observations(symbol,quote_at,seq);
                CREATE TABLE IF NOT EXISTS rule_state(symbol TEXT, market_day TEXT,
                    rule_version INTEGER, rule_type TEXT, active INTEGER, last_quote_at TEXT,
                    PRIMARY KEY(symbol,market_day,rule_version,rule_type));
                CREATE TABLE IF NOT EXISTS alerts(id TEXT PRIMARY KEY, created_at TEXT,
                    symbol TEXT, market_day TEXT, rule_version INTEGER, rule_type TEXT,
                    acknowledged_at TEXT, payload TEXT);
                CREATE TABLE IF NOT EXISTS setting_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at TEXT, kind TEXT, revision INTEGER, payload TEXT);
            ''')
            db.execute('INSERT OR IGNORE INTO settings VALUES(1,1,1,1,?,?)',
                (pack(DEFAULT_WATCHLIST), pack({'day_change_pct': 2.0, 'minute_change_pct': 0.5})))
            db.execute("INSERT OR IGNORE INTO polling VALUES(1,NULL,NULL,0,'not_polled','{}')")

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally: db.close()

    def now(self):
        value = aware(self.clock())
        if value is None: raise ValueError('监测时钟必须包含时区')
        return value

    @staticmethod
    def settings(db):
        row = db.execute('SELECT * FROM settings WHERE id=1').fetchone()
        return dict(row) | {'watchlist': json.loads(row['watchlist']), 'rules': json.loads(row['rules'])}

    @staticmethod
    def revision_guard(settings, expected):
        if not isinstance(expected, int) or isinstance(expected, bool) or expected != settings['revision']:
            raise ValueError('ETF 设置版本已变化，请刷新后重试')

    @staticmethod
    def saved_quote(payload):
        try:
            quote = json.loads(payload)
            digest = quote['identity_sha256']
            basis = {k: v for k, v in quote.items() if k not in {'identity_sha256', 'observation_id'}}
            if sha256(pack(basis).encode('utf8')).hexdigest() != digest or quote['observation_id'] != 'etf-observation-' + digest:
                raise ValueError('quote mismatch')
            return quote
        except (TypeError, KeyError, ValueError) as exc:
            raise ValueError('已保存行情的校验值不一致') from exc

    def set_watchlist(self, symbols, expected_revision):
        if not isinstance(symbols, list) or not 1 <= len(symbols) <= 8:
            raise ValueError('观察列表须包含 1 至 8 只 ETF')
        if len(set(s for s in symbols if isinstance(s, str))) != len(symbols) or any(
            not isinstance(s, str) or not re.fullmatch(r'\d{6}\.(SZ|SH)', s) for s in symbols):
            raise ValueError('ETF 代码须为不重复的六位代码及 .SZ/.SH')
        # Provider contract: universe reads its verified local cache only.
        rows = self.provider.universe().get('rows', [])
        known = {r.get('symbol'): r for r in rows if isinstance(r, dict)}
        selected = []
        for symbol in symbols:
            row = known.get(symbol)
            if not row or not isinstance(row.get('name'), str) or not row['name'].strip():
                raise ValueError('代码不在已核验的 ETF 目录中，请先读取目录')
            selected.append({'symbol': symbol, 'name': row['name'].strip()[:100], 'exchange': symbol[-2:]})
        with self.lock, self.db() as db:
            settings = self.settings(db); self.revision_guard(settings, expected_revision)
            if selected != settings['watchlist']:
                revision = settings['revision'] + 1
                db.execute('UPDATE settings SET revision=?,watchlist_version=watchlist_version+1,watchlist=? WHERE id=1',
                    (revision, pack(selected)))
                db.execute('INSERT INTO setting_events(recorded_at,kind,revision,payload) VALUES(?,?,?,?)',
                    (self.now().isoformat(), 'watchlist_changed', revision, pack(selected)))
        return self.state()

    def set_rules(self, rules, expected_revision):
        if not isinstance(rules, dict) or set(rules) != {'day_change_pct', 'minute_change_pct'}:
            raise ValueError('仅支持日内涨跌幅和实际短窗口变动两个阈值')
        bounds = {'day_change_pct': (0.1, 30), 'minute_change_pct': (0.1, 10)}
        if any(not positive(rules[k]) or not bounds[k][0] <= rules[k] <= bounds[k][1] for k in bounds):
            raise ValueError('ETF 提醒阈值超出允许范围')
        rules = {k: float(v) for k, v in rules.items()}
        with self.lock, self.db() as db:
            settings = self.settings(db); self.revision_guard(settings, expected_revision)
            if rules != settings['rules']:
                revision = settings['revision'] + 1
                db.execute('UPDATE settings SET revision=?,rules_version=rules_version+1,rules=? WHERE id=1',
                    (revision, pack(rules)))
                db.execute('INSERT INTO setting_events(recorded_at,kind,revision,payload) VALUES(?,?,?,?)',
                    (self.now().isoformat(), 'alert_rules_changed', revision, pack(rules)))
        return self.state()

    def acknowledge(self, alert_id):
        if not isinstance(alert_id, str) or not re.fullmatch(r'etf-alert-[0-9a-f]{32}', alert_id):
            raise ValueError('未知 ETF 提醒')
        with self.lock, self.db() as db:
            if not db.execute('SELECT id FROM alerts WHERE id=?', (alert_id,)).fetchone():
                raise ValueError('找不到该 ETF 提醒')
            db.execute('UPDATE alerts SET acknowledged_at=COALESCE(acknowledged_at,?) WHERE id=?',
                (self.now().isoformat(), alert_id))
        return self.state()

    @staticmethod
    def eligibility(quote, now):
        quote_at = aware(quote.get('quote_at')); acquired_at = aware(quote.get('acquired_at'))
        reasons = []
        if quote_at is None: reasons.append('unknown_quote_time')
        else:
            age = (now - quote_at).total_seconds()
            if age < -5: reasons.append('future_quote_time')
            if age > 180: reasons.append('stale_quote_time')
            if quote_at.date() != now.date(): reasons.append('different_market_day')
            if session(quote_at) is None: reasons.append('outside_continuous_session')
        if acquired_at is None: reasons.append('unknown_acquired_time')
        elif (now - acquired_at).total_seconds() < -5: reasons.append('future_acquired_time')
        elif (now - acquired_at).total_seconds() > 180: reasons.append('stale_acquired_time')
        if session(now) is None: reasons.append('currently_outside_continuous_session')
        if quote.get('provider_alert_eligible') is False: reasons.append('provider_ineligible')
        return not reasons, reasons

    def normalize(self, row, symbol, name, now):
        if not isinstance(row, dict) or row.get('symbol') != symbol:
            raise ValueError('行情代码与观察列表不符')
        if not positive(row.get('last')) or not positive(row.get('previous_close')):
            raise ValueError('行情价格缺失或不合法')
        pct = (float(row['last']) / float(row['previous_close']) - 1) * 100
        if not math.isfinite(pct): raise ValueError('行情涨跌幅不是有限值')
        reported = row.get('change_pct')
        if reported is not None and (not isinstance(reported, (float, int)) or isinstance(reported, bool)
                or not math.isfinite(reported) or abs(reported - pct) > 0.15):
            raise ValueError('供应商涨跌幅与价格不一致')
        source_hash = row.get('source_sha256')
        if not isinstance(source_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', source_hash):
            raise ValueError('行情缺少原始响应校验值')
        provider = row.get('provider')
        if not isinstance(provider, str) or not provider or len(provider) > 100:
            raise ValueError('行情供应商缺失')
        q = {'symbol': symbol, 'name': name, 'last': float(row['last']),
            'previous_close': float(row['previous_close']), 'change_pct': pct,
            'provider_change_pct': reported, 'quote_at': aware(row.get('quote_at')).isoformat() if aware(row.get('quote_at')) else None,
            'acquired_at': aware(row.get('acquired_at')).isoformat() if aware(row.get('acquired_at')) else None,
            'provider': provider, 'source_sha256': source_hash,
            'provider_alert_eligible': row.get('alert_eligible') if isinstance(row.get('alert_eligible'), bool) else None}
        for field in ('volume_shares', 'volume_provider_raw', 'turnover_cny'):
            value = row.get(field)
            q[field] = value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else None
        q['alert_eligible'], q['ineligible_reasons'] = self.eligibility(q, now)
        q['identity_sha256'] = sha256(pack(q).encode('utf8')).hexdigest()
        return q

    def apply_rules(self, db, quote, settings, now):
        if not quote['alert_eligible']: return
        stamp = aware(quote['quote_at']); day = stamp.date().isoformat()
        values = [('day_change_pct', quote['change_pct'], None)]
        # The closest actually observed quote at least 60 seconds earlier is used.
        # A 55-second polling TTL does not invent an exact 60-second return.
        earlier = db.execute('SELECT payload FROM observations WHERE symbol=? AND market_day=? '
            'AND session=? AND alert_eligible=1 ORDER BY seq DESC LIMIT 20',
            (quote['symbol'], day, session(stamp))).fetchall()
        for row in earlier:
            old = self.saved_quote(row['payload'])
            if not old['alert_eligible']: continue
            elapsed = (stamp - aware(old['quote_at'])).total_seconds()
            if 60 <= elapsed <= 180:
                values.append(('minute_change_pct', (quote['last'] / old['last'] - 1) * 100,
                    {'from_quote_at': old['quote_at'], 'elapsed_seconds': elapsed, 'from_observation_id': old['observation_id']}))
                break
        for rule, value, comparison in values:
            old_state = db.execute('SELECT * FROM rule_state WHERE symbol=? AND market_day=? AND rule_version=? AND rule_type=?',
                (quote['symbol'], day, settings['rules_version'], rule)).fetchone()
            # Out-of-order or duplicate supplier timestamps cannot manufacture crossings.
            if old_state and aware(old_state['last_quote_at']) >= stamp: continue
            above = abs(value) >= settings['rules'][rule]
            if above and (not old_state or not old_state['active']):
                payload = {'symbol': quote['symbol'], 'name': quote['name'], 'rule_type': rule,
                    'market_day': day, 'rule_version': settings['rules_version'], 'observed_at': now.isoformat(),
                    'quote_at': quote['quote_at'], 'value_pct': value, 'threshold_pct': settings['rules'][rule],
                    'first_observation': old_state is None, 'comparison': comparison,
                    'observation_id': quote['observation_id'], 'source_sha256': quote['source_sha256'],
                    'label': '首次观察越过阈值' if old_state is None else '观察到阈值越界',
                    'threshold_origin': 'user_engineering_rule_not_literature_metric',
                    'exact_crossing_time_known': False}
                identifier = 'etf-alert-' + sha256(pack(payload).encode('utf8')).hexdigest()[:32]
                payload['id'] = identifier
                db.execute('INSERT OR IGNORE INTO alerts VALUES(?,?,?,?,?,?,NULL,?)',
                    (identifier, now.isoformat(), quote['symbol'], day, settings['rules_version'], rule, pack(payload)))
            db.execute('INSERT OR REPLACE INTO rule_state VALUES(?,?,?,?,?,?)',
                (quote['symbol'], day, settings['rules_version'], rule, int(above), quote['quote_at']))

    def state(self):
        """No external calls and no database mutation."""
        now = self.now()
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            settings = self.settings(db); polling = dict(db.execute('SELECT * FROM polling WHERE id=1').fetchone())
            result = json.loads(polling.pop('result'))
            quotes = []
            for item in settings['watchlist']:
                row = db.execute('SELECT payload FROM observations WHERE symbol=? ORDER BY seq DESC LIMIT 1', (item['symbol'],)).fetchone()
                if not row: continue
                quote = self.saved_quote(row['payload']); eligible, reasons = self.eligibility(quote, now)
                if polling['watchlist_version'] != settings['watchlist_version']:
                    reasons.append('watchlist_changed_since_poll')
                elif item['symbol'] not in result.get('valid_symbols', []):
                    reasons.append('latest_poll_failed')
                quote['alert_eligible'] = eligible and not reasons
                quote['ineligible_reasons'] = reasons
                quote['fresh'] = not any(r in reasons for r in ('unknown_quote_time', 'future_quote_time', 'stale_quote_time',
                    'different_market_day', 'unknown_acquired_time', 'future_acquired_time', 'stale_acquired_time',
                    'latest_poll_failed', 'watchlist_changed_since_poll'))
                quotes.append(quote)
            alerts = []
            symbols = {r['symbol'] for r in settings['watchlist']}
            rows = db.execute('SELECT * FROM alerts ORDER BY created_at DESC,rowid DESC LIMIT 200').fetchall()
            for row in rows:
                if row['symbol'] not in symbols: continue
                alerts.append(json.loads(row['payload']) | {'status': 'acknowledged' if row['acknowledged_at'] else 'unread',
                    'acknowledged_at': row['acknowledged_at']})
        last_attempt = aware(polling['last_attempt_at'])
        remaining = max(0, POLL_TTL_SECONDS - (now - last_attempt).total_seconds()) if last_attempt and polling['watchlist_version'] == settings['watchlist_version'] else 0
        return {'watchlist': settings['watchlist'], 'revision': settings['revision'], 'watchlist_version': settings['watchlist_version'],
            'rules': settings['rules'] | {'version': settings['rules_version']}, 'quotes': quotes, 'alerts': alerts,
            'as_of': now.isoformat(), 'polling': polling | {'cached': True, 'next_poll_after_seconds': math.ceil(remaining), 'error': result.get('error')},
            'coverage': {k: result[k] for k in ('requested_symbols', 'valid_symbols', 'missing_symbols', 'invalid_symbols') if k in result},
            'methodology': {'threshold_origin': 'user_engineering_rule_not_literature_metric', 'background_scheduler': False,
                'exchange_holiday_calendar_verified': False, 'continuous_weekday_window_only': True,
                'quote_max_age_seconds': 180, 'minute_window_seconds': [60, 180], 'model_calls': 0,
                'narrative_causal_effect_estimated': False, 'prediction_validated': False}}

    def history(self, symbol, limit=180):
        """Today's actually observed eligible prices; no interpolated minute bars."""
        if not isinstance(symbol, str) or not re.fullmatch(r'\d{6}\.(SZ|SH)', symbol):
            raise ValueError('未知 ETF 代码')
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 180:
            raise ValueError('行情历史数量超出范围')
        now = self.now()
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            settings = self.settings(db)
            if symbol not in {x['symbol'] for x in settings['watchlist']} and not db.execute(
                'SELECT symbol FROM observations WHERE symbol=? LIMIT 1', (symbol,)).fetchone():
                raise ValueError('该 ETF 尚未被观察')
            saved = db.execute('SELECT payload FROM observations WHERE symbol=? AND market_day=? '
                'AND alert_eligible=1 ORDER BY seq DESC LIMIT 1000', (symbol, now.date().isoformat())).fetchall()
        by_time = {}
        for row in saved:
            q = self.saved_quote(row['payload']); stamp = aware(q['quote_at'])
            if not q['alert_eligible'] or not stamp or stamp > now: continue
            if q['quote_at'] not in by_time:
                by_time[q['quote_at']] = {k: q[k] for k in ('quote_at', 'acquired_at', 'last',
                    'previous_close', 'source_sha256', 'observation_id', 'provider')}
                by_time[q['quote_at']]['eligibility'] = 'eligible_when_observed'
        rows = sorted(by_time.values(), key=lambda q: q['quote_at'])[-limit:]
        return {'symbol': symbol, 'rows': rows, 'as_of': now.isoformat(),
            'market_day': now.date().isoformat(), 'interpolated': False,
            'description': '本页采到的有效报价，非完整分时序列', 'model_calls': 0}

    def poll(self):
        """One bounded provider request; concurrent tabs share cache and a lease."""
        if not self.lock.acquire(blocking=False):
            result = self.state(); result['polling']['in_progress'] = True
            return result
        try:
            now = self.now()
            with self.db() as db:
                settings = self.settings(db); old = db.execute('SELECT * FROM polling WHERE id=1').fetchone()
                last = aware(old['last_attempt_at'])
                if last and old['watchlist_version'] == settings['watchlist_version'] and (now - last).total_seconds() < POLL_TTL_SECONDS:
                    cached = True
                else:
                    cached = False
                    db.execute('UPDATE polling SET last_attempt_at=?,watchlist_version=?,status=? WHERE id=1',
                        (now.isoformat(), settings['watchlist_version'], 'in_progress'))
            if cached: return self.state()
            symbols = [r['symbol'] for r in settings['watchlist']]
            result = {'requested_symbols': symbols, 'valid_symbols': [], 'missing_symbols': [], 'invalid_symbols': []}
            quotes = []
            try:
                response = self.provider.quotes(symbols)
                if not isinstance(response, dict) or not isinstance(response.get('rows'), list): raise ValueError('无有效行情响应')
                now = self.now()
                rows = response['rows']
                if len(rows) > 8: raise ValueError('行情响应超出观察列表上限')
                for item in settings['watchlist']:
                    matched = [r for r in rows if isinstance(r, dict) and r.get('symbol') == item['symbol']]
                    if not matched:
                        result['missing_symbols'].append(item['symbol']); continue
                    if len(matched) != 1:
                        result['invalid_symbols'].append(item['symbol']); continue
                    try: quote = self.normalize(matched[0], item['symbol'], item['name'], now)
                    except ValueError:
                        result['invalid_symbols'].append(item['symbol']); continue
                    quote['observation_id'] = 'etf-observation-' + quote['identity_sha256']
                    quotes.append(quote); result['valid_symbols'].append(item['symbol'])
                status = 'ok' if len(quotes) == len(symbols) else 'partial' if quotes else 'failed'
                if status == 'failed': result['error'] = '本次未取得有效行情；上次数据保留并标为过期'
            except Exception as exc:
                status = 'failed'; quotes = []; result['valid_symbols'] = []; result['missing_symbols'] = symbols
                # Never echo network URLs, headers, credentials, or upstream tracebacks.
                result['error'] = '行情读取失败（' + type(exc).__name__[:60] + '）；上次数据保留并标为过期'
            with self.db() as db:
                current_settings = self.settings(db)
                superseded = current_settings['revision'] != settings['revision']
                for q in quotes:
                    stamp = aware(q['quote_at'])
                    db.execute('INSERT OR IGNORE INTO observations(observation_id,symbol,quote_at,acquired_at,market_day,session,alert_eligible,payload) VALUES(?,?,?,?,?,?,?,?)',
                        (q['observation_id'], q['symbol'], q['quote_at'], q['acquired_at'], stamp.date().isoformat() if stamp else None,
                         session(stamp) if stamp else None, int(q['alert_eligible']), pack(q)))
                    if not superseded: self.apply_rules(db, q, settings, now)
                if superseded:
                    status = 'settings_changed'; result['valid_symbols'] = []
                    result['error'] = '读取期间 ETF 设置已变化，请按当前设置重新读取'
                db.execute('UPDATE polling SET last_success_at=CASE WHEN ? THEN ? ELSE last_success_at END,status=?,result=? WHERE id=1',
                    (bool(quotes) and not superseded, now.isoformat(), status, pack(result)))
            result = self.state(); result['polling']['cached'] = False
            return result
        finally: self.lock.release()
