"""Local, evidence-labelled news routing for validated watched ETFs.

Reading a profile never collects data or calls a model.  ``start`` is the one
explicit, bounded preparation step; it only uses the existing ETFProfile
adapter.  A classification is a literal search-routing rule, not an economic
exposure estimate or an official industry classification.
"""
from contextlib import closing, contextmanager, nullcontext
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
from uuid import uuid4

from backend.adapters.etf_profile import ETFProfile
from backend.adapters.etf_news_holdings import ETFNewsHoldings
from backend.collection.store import process_identity

CN = timezone(timedelta(hours=8))
SCHEMA = 'etf-news-profile-v1'
TAXONOMY = 'etf-news-literal-routing-v1'
_GUARD = threading.RLock()
_RUNNERS = {}
# Deliberately transparent lexical routing, not a learned sector classifier.
# Tracking-index fields take priority over fund/catalogue display names.
INDUSTRIES = (
    ('semiconductor', '半导体', ('半导体', '芯片', '集成电路'), ('设备', '材料', '晶圆制造', '先进封装')),
    ('medicine', '医药医疗', ('医药', '医疗', '生物医药', '创新药'), ('研发', '临床试验', '医保')),
    ('banking', '银行', ('银行',), ('信贷', '净息差', '资产质量')),
    ('securities', '证券', ('证券公司', '证券行业', '证券ETF', '券商'), ('资本市场', '投行业务')),
    ('defense', '军工', ('军工', '国防'), ('航空装备', '订单')),
    ('solar', '光伏', ('光伏', '太阳能'), ('组件', '硅料', '装机')),
    ('new_energy', '新能源', ('新能源', '电池', '储能'), ('电池材料', '装机')),
    ('software', '软件', ('软件',), ('企业服务', '国产软件')),
    ('consumer', '消费', ('消费', '食品饮料', '白酒'), ('零售', '需求')),
    ('real_estate', '房地产', ('房地产', '地产'), ('销售', '融资')),
    ('metals', '有色金属', ('有色金属', '稀土'), ('供给', '需求')),
)
BROAD = ('沪深300', '中证500', '中证1000', '中证2000', '上证50', '上证180', '中证A50',
         '中证A100', '中证A500', '中证全指指数', '科创50', '科创100', '创业板指数', '深证100', '深证成指',
         '上证综指', '上证综合', '纳斯达克100', '纳斯达克', '纳指', '标普500', '恒生指数')
THEMES = ('人工智能', '机器人', '低空经济', '低空', '红利', '黄金', '数字经济', '云计算', '算力', '港股通')


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _hash(value):
    return sha256(pack(value).encode('utf8')).hexdigest()


def sector_for_symbol(symbol):
    if not isinstance(symbol, str) or not re.fullmatch(r'(?:5\d{5}\.SH|1\d{5}\.SZ)', symbol):
        raise ValueError('请选择自选中的ETF完整代码')
    return 'semiconductor' if symbol == '159995.SZ' else 'etf-' + symbol.lower().replace('.', '-')


def frozen_news_profile(profile):
    """Strict minimum immutable scope; its hash is NOT the rich object's hash."""
    if not isinstance(profile, dict):
        raise ValueError('新闻范围配置应为对象')
    tickers = profile.get('etf_tickers')
    if not isinstance(tickers, list) or len(tickers) != 1 or sector_for_symbol(tickers[0]) != profile.get('sector_id'):
        raise ValueError('新闻范围与ETF身份不一致')
    label, terms = profile.get('label'), profile.get('theme_terms')
    if not isinstance(label, str) or not 1 <= len(label) <= 120 or not isinstance(terms, list) or not 1 <= len(terms) <= 20:
        raise ValueError('新闻范围标签或主题不合法')
    if any(not isinstance(x, str) or not 1 <= len(x) <= 60 for x in terms) or len(set(terms)) != len(terms):
        raise ValueError('新闻范围主题不合法')
    basis = {'classification': deepcopy(profile.get('classification') or {}),
             'holdings_basis': deepcopy(profile.get('holdings_basis') or {})}
    # This guard applies before freezing; no dynamic preparation/owner/PID state.
    if len(pack(basis).encode('utf8')) > 50_000:
        raise ValueError('新闻范围来源依据超过上限')
    result = {'schema_version': SCHEMA, 'sector_id': profile['sector_id'], 'label': label,
              'etf_tickers': list(tickers), 'theme_terms': list(terms), 'basis': basis}
    result['profile_hash'] = _hash(result)
    return result


def _text(value, limit=160):
    return value.strip() if isinstance(value, str) and 0 < len(value.strip()) <= limit and not any(ord(c) < 32 for c in value) else None


def _stamp(value):
    try:
        result = datetime.fromisoformat(value) if isinstance(value, str) else value
        return result.astimezone(CN) if isinstance(result, datetime) and result.tzinfo is not None else None
    except ValueError:
        return None


def _day(value):
    try:
        return date.fromisoformat(value).isoformat() if isinstance(value, str) else None
    except ValueError:
        return None


def _source_url(value):
    # Source metadata only; no URL here is fetched by this service.
    from urllib.parse import urlsplit
    try:
        part = urlsplit(value) if isinstance(value, str) and len(value) <= 2048 else None
        return value if part and part.scheme == 'https' and part.hostname and not part.username and not part.password and part.port in (None, 443) else None
    except ValueError:
        return None


def classify(basic, catalogue_name):
    sources = []
    for field, value in [('tracking_index', (basic.get('index') or {}).get('name')),
                         ('fund_full_name', basic.get('full_name')), ('fund_name', basic.get('label')),
                         ('catalogue_name', catalogue_name)]:
        if _text(value):
            sources.append((field, value.strip()))
    result = {'taxonomy_version': TAXONOMY, 'kind': 'unknown', 'id': 'unknown', 'label': '主题待确认',
              'basis': 'literal_name_routing_not_official_sector_or_economic_exposure',
              'evidence': [], 'economic_exposure_verified': False, 'requires_confirmation': True}
    for field, value in sources:
        matches = [(key, label, terms, context) for key, label, terms, context in INDUSTRIES if any(t in value for t in terms)]
        # A composite index can span multiple industries; do not arbitrarily
        # promote the first match into a single verified sector.
        if len(matches) > 1:
            result.update(kind='theme', id='composite', label='复合主题', requires_confirmation=True)
            terms = list(dict.fromkeys(t for _, _, ts, _ in matches for t in ts if t in value))
            result['evidence'] = [{'field': field, 'value': value, 'matched_terms': terms}]
            return result, terms, []
        if matches:
            key, label, terms, context = matches[0]
            result.update(kind='industry', id=key, label=label, requires_confirmation=field == 'catalogue_name')
            result['evidence'] = [{'field': field, 'value': value, 'matched_terms': [t for t in terms if t in value]}]
            return result, list(terms), list(context)
        themed = [term for term in THEMES if term in value]
        broad = [term for term in BROAD if term in value]
        if themed:
            result.update(kind='theme', id='theme', label=themed[0], requires_confirmation=field == 'catalogue_name')
            result['evidence'] = [{'field': field, 'value': value, 'matched_terms': themed}]
            return result, list(dict.fromkeys(themed)), []
        if broad:
            result.update(kind='broad_market', id='broad_market', label='宽基', requires_confirmation=field == 'catalogue_name')
            result['evidence'] = [{'field': field, 'value': value, 'matched_terms': broad}]
            return result, [value], []
    return result, [], []


class ETFNewsProfiles:
    def __init__(self, root, monitor, analytics, onboarding=None, path=None, *, profile=None, executor=None, clock=None, holdings=None):
        self.root, self.monitor, self.analytics, self.onboarding = Path(root).resolve(), monitor, analytics, onboarding
        self.path = Path(path).resolve() if path else self.root / '.private-social/etf-news-profiles/preparation.sqlite'
        self.profile = profile or getattr(analytics, 'profile', None) or ETFProfile(self.root, provider=getattr(monitor, 'provider', None))
        self.executor = executor
        self.clock = clock or (lambda: datetime.now(CN))
        self.holdings = holdings or ETFNewsHoldings(self.root, clock=self.clock)

    def _now(self):
        value = _stamp(self.clock())
        if value is None:
            raise ValueError('新闻配置时间必须包含时区')
        return value.isoformat()

    def _watchlist(self):
        rows = self.monitor.state().get('watchlist', [])
        return {row['symbol']: row for row in rows if isinstance(row, dict) and _text(row.get('name'))
                and isinstance(row.get('symbol'), str) and re.fullmatch(r'(?:5\d{5}\.SH|1\d{5}\.SZ)', row['symbol'])}

    def _require(self, value):
        if not isinstance(value, str):
            raise ValueError('请选择自选中的ETF完整代码')
        rows = self._watchlist()
        symbol = value if value in rows else next((s for s in rows if sector_for_symbol(s) == value), None)
        if symbol is None:
            raise ValueError('ETF不在当前自选列表中，请先添加ETF')
        return symbol, rows[symbol]

    def _read_job(self, symbol):
        if not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)) as db:
            row = db.execute('SELECT payload FROM preparations WHERE symbol=?', (symbol,)).fetchone()
        return json.loads(row[0]) if row else None

    @contextmanager
    def _db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=15)
        try:
            db.execute('CREATE TABLE IF NOT EXISTS preparations(symbol TEXT PRIMARY KEY,payload TEXT NOT NULL)')
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _onboarding_active(self, symbol):
        path = getattr(self.onboarding, 'path', None)
        if path is None or not Path(path).is_file():
            return None
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM jobs WHERE symbol=? AND state IN ('queued','running') ORDER BY rowid DESC LIMIT 1", (symbol,)).fetchone()
        return {'id': row['id'], 'state': 'waiting_onboarding', 'onboarding_state': row['state'], 'phase': row['phase'],
                'started_at': row['started_at'] if 'started_at' in row.keys() else None,
                'created_at': row['created_at'] if 'created_at' in row.keys() else None} if row else None

    def _local(self, symbol):
        try:
            # The product wrapper also scans narrative mentions and verifies
            # unrelated metric literature. News routing only needs the saved
            # basic/holdings facts: its underlying ETFAnalytics still validates
            # source identity, original hashes and acquisition availability.
            reader = getattr(self.analytics, 'analytics', self.analytics)
            value = reader.view(symbol)
            if not isinstance(value, dict) or value.get('symbol') != symbol or value.get('source_requests') != 0 or value.get('model_calls') != 0:
                raise ValueError('基金分析必须为同ETF本地只读结果')
            if (value.get('holdings') or {}).get('status') in {None, 'unavailable'}:
                try:
                    fallback = self.holdings.snapshot(symbol, refresh=False)
                    if (fallback.get('symbol') != symbol or fallback.get('source_requests') != 0 or fallback.get('model_calls') != 0):
                        raise ValueError('备用持仓必须为同ETF本地只读')
                    if fallback.get('status') == 'third_party_disclosure':
                        value = {**value, 'holdings': fallback}
                except (OSError, ValueError, KeyError, TypeError):
                    value = {**value, 'profile_error': 'saved_fallback_holdings_integrity_failed'}
            return value
        except (OSError, ValueError, KeyError, TypeError):
            return {'symbol': symbol, 'basic': {}, 'holdings': {}, 'source_requests': 0, 'model_calls': 0,
                    'profile_error': 'saved_profile_integrity_failed_or_unavailable'}

    def _holdings(self, value):
        source = value.get('holdings') or {}
        kind = source.get('status')
        period, acquired, available = _day(source.get('report_period_end')), _stamp(source.get('acquired_at')), _stamp(source.get('available_at'))
        url, digest = _source_url(source.get('source_url')), source.get('source_sha256')
        basis = {'status': 'unavailable', 'source_kind': None, 'report_period_end': period,
                 'published_at': None, 'acquired_at': acquired.isoformat() if acquired else None,
                 'available_at': available.isoformat() if available else None, 'source_url': url,
                 'source_sha256': digest if isinstance(digest, str) and re.fullmatch(r'[a-f0-9]{64}', digest) else None,
                 'current_daily_portfolio': False, 'economic_exposure_verified': False,
                 'usage': 'news_query_seed_only', 'rows_count': 0, 'selected_companies': []}
        now = _stamp(self._now())
        if (kind not in {'official_disclosure', 'third_party_disclosure'} or not period or not url or not basis['source_sha256']
                or not acquired or not available or acquired > now or available > now or date.fromisoformat(period) > now.date()):
            return basis
        rows, seen = [], set()
        for row in source.get('rows', []):
            if not isinstance(row, dict):
                return basis
            code, name, weight = row.get('code'), _text(row.get('name'), 80), row.get('weight_pct_nav')
            if (not isinstance(code, str) or not re.fullmatch(r'\d{6}', code) or not name or code in seen
                    or isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight) or not 0 <= weight <= 100):
                return basis
            seen.add(code)
            rows.append({'code': code, 'name': name, 'weight_pct_nav': weight})
        if not rows or sum(row['weight_pct_nav'] for row in rows) > 101:
            return basis
        rows.sort(key=lambda r: (-r['weight_pct_nav'], r['code']))
        official = kind == 'official_disclosure'
        basis.update(status=kind, source_kind='official_fund_disclosure' if official else 'third_party_reported_fund_holdings',
                     published_at=source.get('published_at') if official else None,
                     non_official=not official, rows_count=len(rows), selected_companies=rows[:10],
                     label='已披露官方持仓（非实时）' if official else '第三方转述持仓（公告时间未知，非实时）')
        return basis

    def ensure(self, symbol):
        return self.get(symbol)

    def get(self, symbol_or_sector_id):
        symbol, watched = self._require(symbol_or_sector_id)
        value = self._local(symbol)
        basic = value.get('basic') or {}
        classification, terms, context = classify(basic, watched['name'])
        index = _text((basic.get('index') or {}).get('name'), 120)
        label = _text(basic.get('label'), 120) or _text(watched['name'], 120) or symbol
        acquired = _stamp(basic.get('acquired_at'))
        selected_field = classification['evidence'][0]['field'] if classification['evidence'] else None
        catalogue_basis = selected_field == 'catalogue_name' or not acquired
        index_basis = (basic.get('index') or {}) if selected_field == 'tracking_index' else {}
        classification['source'] = {'source_kind': 'cached_listed_etf_identity' if catalogue_basis else basic.get('source_kind') or 'third_party_fund_archive',
            'source_url': None if catalogue_basis else _source_url(index_basis.get('source_url') or basic.get('source_url')),
            'source_sha256': None if catalogue_basis else index_basis.get('source_sha256') or basic.get('source_sha256'),
            'acquired_at': acquired.isoformat() if acquired else None,
            'official_current_verified': False}
        holdings = self._holdings(value)
        seeds = []
        def seed(key, query, kind, reason, **extra):
            if query and query not in {r['query'] for r in seeds}:
                seeds.append({'id': key, 'query': query, 'source_kind': kind, 'reason': reason, **extra})
        seed('query-etf-code', symbol[:6] + ' ETF', 'sector', '当前已验证自选ETF代码')
        seed('query-etf-name', label, 'sector', '当前自选或已保存基金名称，不代表已核经济暴露')
        seed('query-tracking-index', index, 'sector', '已保存基金档案的跟踪标的字段')
        if terms:
            seed('query-theme', ' '.join(terms[:3]), 'sector', '基于实际名称字段的字面主题路由')
            seed('query-policy', terms[0] + ' 政策 site:gov.cn', 'policy', '该主题相关公开政策检索')
            if context:
                seed('query-industry', terms[0] + ' ' + ' '.join(context[:3]), 'industry', '产业背景检索，不自动认定上下游关系')
        for company in holdings['selected_companies']:
            evidence = {k: holdings[k] for k in ('report_period_end', 'published_at', 'acquired_at', 'available_at', 'source_url', 'source_sha256', 'non_official')}
            evidence.update(company_name=company['name'], company_code=company['code'], report_period=holdings['report_period_end'],
                            current_daily_portfolio=False, economic_exposure_verified=False)
            seed('query-holding-' + company['code'], company['name'], 'verified_holding' if not holdings['non_official'] else 'reported_holding',
                 '已披露持仓公司，仅作新闻检索种子，不代表当前持仓或经济暴露', holding_evidence=evidence)
        job = self._read_job(symbol)
        active = self._onboarding_active(symbol)
        preparation = {k: job.get(k) for k in ('id', 'state', 'started_at', 'finished_at', 'error', 'source_requests')} if job else active
        onboarding_profile_busy = bool(active and (active['phase'] == 'profile' or active['onboarding_state'] == 'queued'))
        if onboarding_profile_busy:
            preparation = active
        if job and job['state'] == 'preparing' and self._owner_dead(job.get('owner')):
            preparation.update(state='interrupted', error='previous_owner_terminal_no_automatic_retry')
        has_basic = bool(acquired and (index or _text(basic.get('full_name'))))
        gaps = []
        if not has_basic:
            gaps.append('尚缺已保存的基金全称或跟踪指数资料；可先按自选代码和名称检索。')
        if holdings['status'] == 'unavailable':
            gaps.append('尚缺具备报告期、来源哈希和取得时间的披露持仓；未推测公司或权重。')
        if holdings.get('non_official'):
            gaps.append('持仓来自第三方基金档案，公告时间未知，仅用于检索公司新闻。')
        if classification['requires_confirmation']:
            gaps.append('主题仍待确认；字面分类不等于官方行业或经济暴露。')
        if value.get('profile_error'):
            gaps.append('部分本地资料未通过完整性校验，本次未采用。')
        status = ('preparing' if preparation and preparation['state'] == 'preparing' or onboarding_profile_busy or active and not has_basic
                  else 'needs_preparation' if not has_basic else 'needs_confirmation' if classification['requires_confirmation']
                  else 'partial' if holdings['status'] == 'unavailable' else 'ready')
        theme_terms = [term for term in dict.fromkeys(terms or ([index] if index else [label])) if len(term) <= 60] or [symbol[:6]]
        result = {'schema_version': SCHEMA, 'sector_id': sector_for_symbol(symbol), 'symbol': symbol, 'label': label,
            'etf_tickers': [symbol], 'theme_terms': theme_terms,
            'classification': classification, 'status': status, 'query_seeds': seeds, 'holdings_basis': holdings,
            'gaps': gaps, 'preparation': preparation, 'source_requests': 0, 'model_calls': 0,
            'profile_hash_scope': 'frozen_news_profile_only_not_rich_view', 'automatic_news_generation': False}
        result['profile_hash'] = frozen_news_profile(result)['profile_hash']
        return result

    def listing(self):
        return {'items': [self.get(symbol) for symbol in self._watchlist()], 'source_requests': 0, 'model_calls': 0}

    def start(self, symbol, refresh=False):
        symbol, _ = self._require(symbol)
        if type(refresh) is not bool:
            raise ValueError('资料重读开关必须为布尔值')
        current = self.get(symbol)
        active = self._onboarding_active(symbol)
        if not refresh and current['status'] not in {'needs_preparation', 'preparing'} and current['holdings_basis']['status'] != 'unavailable':
            return {'profile': current, 'preparation': current['preparation'], 'reused': True, 'model_calls': 0}
        with self._db() as db:
            old = db.execute('SELECT payload FROM preparations WHERE symbol=?', (symbol,)).fetchone()
            old = json.loads(old[0]) if old else None
            if old and (not refresh or old['state'] == 'preparing' and not self._owner_dead(old.get('owner'))):
                reused = True
                job = old
            else:
                job = {'id': 'etf-news-prepare-' + uuid4().hex, 'symbol': symbol, 'state': 'preparing',
                       'started_at': self._now(), 'finished_at': None, 'error': None, 'source_requests': None,
                       'owner': process_identity(), 'waiting_onboarding': bool(active),
                       'onboarding_started_at': (active.get('started_at') or active.get('created_at')) if active else None}
                db.execute('INSERT OR REPLACE INTO preparations VALUES(?,?)', (symbol, pack(job)))
                reused = False
        if not reused:
            key = (str(self.path), symbol)
            thread = threading.Thread(target=self._prepare, args=(symbol, job['id'], refresh), name='ETF-news-profile', daemon=True)
            with _GUARD:
                _RUNNERS[key] = thread
            if self.executor:
                self.executor(lambda: self._prepare(symbol, job['id'], refresh))
            else:
                thread.start()
        return {'profile': self.get(symbol), 'preparation': {k: v for k, v in job.items() if k not in {'owner', 'symbol'}},
                'reused': reused, 'model_calls': 0}

    @staticmethod
    def _owner_dead(owner):
        if not isinstance(owner, dict) or not owner.get('pid'):
            return False
        actual = process_identity(owner['pid'])
        return actual.get('state') in {'absent', 'terminal'} or actual.get('state') == 'live' and actual.get('born') != owner.get('born')

    def _prepare(self, symbol, job_id, refresh=False):
        changes = {}
        try:
            self._require(symbol)
            job = self._read_job(symbol)
            joined = bool((job or {}).get('waiting_onboarding'))
            deadline = time.monotonic() + 90
            while True:
                active = self._onboarding_active(symbol)
                if not active or active['phase'] != 'profile' and active['onboarding_state'] != 'queued':
                    break
                joined = True
                if time.monotonic() >= deadline:
                    raise TimeoutError('existing_profile_worker_not_idle_no_parallel_fetch')
                threading.Event().wait(.25)
                self._require(symbol)
            # Sharing an ETFProfile instance also shares its RLock with an
            # explicit analytics refresh. Recheck after acquiring it.
            with getattr(self.profile, 'lock', nullcontext()):
                cached = self.profile.snapshot(symbol, refresh=False)
                if cached.get('symbol') != symbol or cached.get('source_requests') != 0:
                    raise ValueError('资料缓存必须为同ETF本地只读')
                has_cache = bool(cached.get('private_snapshot_path'))
                joined_after = _stamp(job.get('onboarding_started_at')) or _stamp(job['started_at'])
                fresh_joined = bool(joined and _stamp(cached.get('acquired_at')) and
                                    _stamp(cached['acquired_at']) >= joined_after)
                if has_cache and (not refresh or fresh_joined):
                    value = cached
                else:
                    self._retain_profile_version(symbol)
                    try:
                        value = self.profile.snapshot(symbol, refresh=True)
                    finally:
                        self._retain_profile_version(symbol)
                if value.get('symbol') != symbol:
                    raise ValueError('基金资料身份不一致')
            requests = value.get('source_requests') or 0
            errors = value.get('errors') or []
            denied = any(isinstance(row, dict) and row.get('http_status') in (401, 403, 429) for row in errors)
            old_route_missing = any(isinstance(row, dict) and row.get('source') == 'holdings' and row.get('http_status') == 404 for row in errors)
            # Only a known old-route 404 enables the observed new contract.
            # A denied/rate-limited request never triggers a second route.
            if old_route_missing and not denied:
                saved = self.holdings.snapshot(symbol, refresh=False)
                if refresh or saved.get('attempt_state') == 'not_attempted':
                    saved = self.holdings.snapshot(symbol, refresh=True)
                requests += saved.get('source_requests') or 0
            changes = {'state': 'completed' if value.get('status') in {'ok', 'partial'} else 'failed',
                       'source_requests': requests, 'error': None if value.get('status') in {'ok', 'partial'} else 'profile_unavailable_no_automatic_retry'}
        except Exception as exc:
            changes = {'state': 'failed', 'error': type(exc).__name__, 'source_requests': None}
        finally:
            with self._db() as db:
                row = db.execute('SELECT payload FROM preparations WHERE symbol=?', (symbol,)).fetchone()
                if row:
                    job = json.loads(row[0])
                    if job['id'] == job_id:
                        job.update(changes, finished_at=self._now())
                        db.execute('UPDATE preparations SET payload=? WHERE symbol=?', (pack(job), symbol))
            with _GUARD:
                _RUNNERS.pop((str(self.path), symbol), None)

    def _retain_profile_version(self, symbol):
        path = Path(getattr(self.profile, 'private', self.root / '.private-social/etf-onboarding-profile-v14')) / (symbol + '.snapshot.json')
        if not path.is_file():
            return False
        if path.stat().st_size > 12_000_000:
            raise ValueError('Profile history snapshot exceeds bound')
        raw = path.read_bytes()
        if json.loads(raw).get('symbol') != symbol:
            raise ValueError('Profile history identity mismatch')
        digest = sha256(raw).hexdigest()
        folder = self.root / '.private-social/etf-news-profiles/profile-history' / symbol
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / (digest + '.json')
        try:
            with target.open('xb') as stream:
                stream.write(raw)
        except FileExistsError:
            if target.read_bytes() != raw:
                raise ValueError('Immutable news profile history changed')
        return True
