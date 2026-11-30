"""User-confirmed, versioned news search configuration. No network/model calls.

Sources constrain discovery/fetch hosts; being on this list is not evidence of
truth or article eligibility. ETF terms are search routing, not exposures.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import ipaddress
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from urllib.parse import urlsplit
from uuid import uuid4

from backend.product.etf_news_profiles import frozen_news_profile

CN = timezone(timedelta(hours=8))
SCHEMA = 'sector-news-settings-v1'
KINDS = {'official', 'media', 'industry', 'company', 'research', 'other'}
CATEGORIES = ('sector', 'policy', 'industry', 'company')


class NewsSetupError(ValueError):
    def __init__(self, message, code='news_setup_required'):
        super().__init__(message)
        self.code = code
ENGLISH = {
    'semiconductor': ('semiconductor chips', 'semiconductor export controls policy', 'semiconductor equipment orders'),
    'medicine': ('pharmaceutical healthcare', 'pharmaceutical healthcare regulation', 'drug clinical trials medical technology'),
    'banking': ('China banking', 'China banking regulation monetary policy', 'bank lending net interest margin asset quality'),
    'securities': ('China securities brokerage', 'China capital market regulation', 'brokerage investment banking securities industry'),
    'defense': ('defense aerospace', 'defense aerospace policy', 'aerospace equipment orders'),
    'solar': ('solar photovoltaic', 'solar energy policy', 'solar modules polysilicon installations'),
    'new_energy': ('battery energy storage', 'renewable energy battery policy', 'battery materials energy storage installations'),
    'software': ('software industry', 'software technology policy', 'enterprise software services'),
    'consumer': ('China consumer spending', 'China consumption policy', 'consumer retail food beverage demand'),
    'real_estate': ('China real estate', 'China property housing policy', 'property sales financing developers'),
    'metals': ('nonferrous metals rare earth', 'critical minerals policy', 'metals supply demand mining'),
    'broad_market': ('China stock market', 'China monetary fiscal capital market policy', 'China listed companies earnings economy'),
}
THEME_ENGLISH = {'人工智能': 'artificial intelligence', '机器人': 'robotics', '低空经济': 'low altitude economy aviation',
    '低空': 'low altitude aviation', '红利': 'dividend stocks', '黄金': 'gold', '数字经济': 'digital economy',
    '云计算': 'cloud computing', '算力': 'AI computing infrastructure', '港股通': 'Hong Kong Stock Connect'}
DEFAULT_SOURCES = (
    ('gov', '中国政府网', 'gov.cn', 'zh', 'official'),
    ('miit', '工业和信息化部', 'miit.gov.cn', 'zh', 'official'),
    ('mofcom', '商务部', 'mofcom.gov.cn', 'zh', 'official'),
    ('pbc', '中国人民银行', 'pbc.gov.cn', 'zh', 'official'),
    ('csrc', '中国证监会', 'csrc.gov.cn', 'zh', 'official'),
    ('xinhua', '新华网', 'news.cn', 'mixed', 'media'),
    ('cnstock', '上海证券报', 'cnstock.com', 'zh', 'media'),
    ('stcn', '证券时报', 'stcn.com', 'zh', 'media'),
    ('cs', '中国证券报', 'cs.com.cn', 'zh', 'media'),
    ('cninfo', '巨潮资讯', 'cninfo.com.cn', 'zh', 'company'),
    ('sse', '上海证券交易所', 'sse.com.cn', 'mixed', 'official'),
    ('szse', '深圳证券交易所', 'szse.cn', 'mixed', 'official'),
    ('reuters', 'Reuters', 'reuters.com', 'en', 'media'),
    ('ft', 'Financial Times', 'ft.com', 'en', 'media'),
    ('bis', 'Bank for International Settlements', 'bis.org', 'en', 'research'),
    ('imf', 'International Monetary Fund', 'imf.org', 'en', 'research'),
    ('commerce', 'U.S. Department of Commerce', 'commerce.gov', 'en', 'official'),
    ('federal-register', 'Federal Register', 'federalregister.gov', 'en', 'official'),
    ('ec', 'European Commission', 'ec.europa.eu', 'en', 'official'),
    ('sec', 'U.S. Securities and Exchange Commission', 'sec.gov', 'en', 'official'),
    ('semi', 'SEMI', 'semi.org', 'en', 'industry'),
)


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return sha256(pack(value).encode('utf8')).hexdigest()


def text(value, label, maximum):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum or any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs'} for c in value):
        raise ValueError(label + '为空、过长或含控制字符')
    return value.strip()


def domain(value):
    value = text(value, '信源域名', 253).lower()
    # Bare ASCII DNS only. No schemes, credentials, paths, ports or search syntax.
    if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}', value):
        raise ValueError('信源请填写公开网站的裸域名，例如 gov.cn，不要填写网址路径、IP或检索运算符')
    if value.split('.')[-1] in {'local', 'localhost', 'internal', 'invalid', 'test', 'example', 'home', 'lan', 'onion'}:
        raise ValueError('信源域名必须是公开网站')
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return value
    raise ValueError('信源不能使用IP地址')


def source_rows(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise ValueError('信源清单需要1至200项')
    result, ids, domains = [], set(), set()
    for row in rows:
        if not isinstance(row, dict) or not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', str(row.get('id', ''))):
            raise ValueError('信源ID不合法')
        name, host = text(row.get('label'), '信源名称', 120), domain(row.get('domain'))
        if row['id'] in ids or host in domains or row.get('language') not in {'zh', 'en', 'mixed'} or row.get('kind') not in KINDS or type(row.get('enabled')) is not bool:
            raise ValueError('信源ID或域名重复，或语言、类型、启用状态不合法')
        ids.add(row['id']); domains.add(host)
        result.append({'id': row['id'], 'label': name, 'domain': host, 'language': row['language'], 'kind': row['kind'], 'enabled': row['enabled']})
    if not any(row['enabled'] for row in result):
        raise ValueError('请至少启用一个信源')
    return result


def query_rows(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 30:
        raise ValueError('检索词最多30条；请合并或禁用后删除多余条目，不能静默截断')
    result, ids, terms = [], set(), set()
    for row in rows:
        if not isinstance(row, dict) or not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', str(row.get('id', ''))):
            raise ValueError('检索词ID不合法')
        term = text(row.get('text'), '检索词', 80)
        if re.search(r'(?i)(?:https?://|(?:site|lang|before|after|inurl|intitle|filetype)\s*:)', term):
            raise ValueError('检索词只填写主题文字，日期、语言和信源限定由系统统一添加')
        key = (term.casefold(), row.get('language'))
        if row['id'] in ids or key in terms or row.get('language') not in {'zh', 'en'} or row.get('category') not in CATEGORIES or type(row.get('enabled')) is not bool:
            raise ValueError('检索词ID或内容重复，或语言、分类、启用状态不合法')
        ids.add(row['id']); terms.add(key)
        result.append({'id': row['id'], 'text': term, 'language': row['language'], 'category': row['category'],
            'enabled': row['enabled'], 'origin': row.get('origin') if row.get('origin') in {'generated', 'holding', 'user'} else 'user'})
    if {row['language'] for row in result if row['enabled']} != {'zh', 'en'}:
        raise ValueError('请至少保留一条启用的中文和英文检索词')
    return result


def default_queries(profile):
    classification = profile.get('classification') or {}
    english = ENGLISH.get(classification.get('id'))
    if classification.get('id') == 'broad_market':
        index_text = ' '.join(profile.get('theme_terms', []))
        if any(term in index_text for term in ('纳斯达克', '纳指')):
            english = ('Nasdaq stock market', 'US monetary capital market policy', 'Nasdaq listed companies earnings')
        elif '标普500' in index_text:
            english = ('S&P 500 stock market', 'US monetary fiscal capital market policy', 'S&P 500 listed companies earnings')
        elif '恒生' in index_text:
            english = ('Hang Seng Hong Kong stock market', 'Hong Kong monetary capital market policy', 'Hong Kong listed companies earnings')
    if english is None:
        theme = next((THEME_ENGLISH[t] for t in profile.get('theme_terms', []) if t in THEME_ENGLISH), None)
        english = (theme, theme + ' policy', theme + ' industry supply chain') if theme else (
            profile['etf_tickers'][0][:6] + ' ETF', profile['etf_tickers'][0][:6] + ' ETF market policy', profile['etf_tickers'][0][:6] + ' ETF index companies')
    # Choose a complete shorter identity when a long saved index name would
    # not leave space for the required date/language/site constraints.
    base = next((term for term in profile['theme_terms'] if len(term) <= 32), profile['etf_tickers'][0][:6] + ' ETF')
    chinese = (base, base + ' 政策 监管', base + ' 产业链 供给 需求')
    if classification.get('id') == 'semiconductor':
        chinese = (base, base + ' 政策 监管', '半导体设备 订单')
    rows = []
    for index, category in enumerate(CATEGORIES[:3]):
        for language, terms in [('zh', chinese), ('en', english)]:
            rows.append({'id': 'default-' + category + '-' + language, 'text': terms[index], 'language': language,
                'category': category, 'enabled': True, 'origin': 'generated'})
    if classification.get('id') == 'semiconductor':
        # Separate search concepts increase recall without requiring every
        # supply-chain segment to appear in the same article/query.
        pairs = (
            ('foundry', '晶圆代工 产能', 'wafer foundry capacity'),
            ('packaging', '先进封装 Chiplet', 'advanced packaging chiplet'),
            ('hbm', 'HBM 高带宽存储', 'HBM high bandwidth memory'),
            ('materials', '半导体材料 光刻胶', 'semiconductor materials photoresist'),
        )
        for identity, chinese_term, english_term in pairs:
            for language, term in (('zh', chinese_term), ('en', english_term)):
                rows.append({'id': 'default-industry-' + identity + '-' + language, 'text': term, 'language': language,
                    'category': 'industry', 'enabled': True, 'origin': 'generated'})
    # Exact disclosed names only. We never invent English company aliases.
    for index, seed in enumerate(profile.get('query_seeds', [])):
        evidence = seed.get('holding_evidence') or {}
        name = evidence.get('company_name')
        if seed.get('source_kind') in {'verified_holding', 'reported_holding'} and isinstance(name, str) and len(name) <= 80:
            language = 'en' if re.search(r'[A-Za-z]', name) and not re.search(r'[\u3400-\u9fff]', name) else 'zh'
            rows.append({'id': 'holding-' + str(index), 'text': name, 'language': language, 'category': 'company', 'enabled': True, 'origin': 'holding'})
    return query_rows(rows)


def compile_queries(queries, profile, sources, target_day):
    queries, sources = query_rows(queries), source_rows(sources)
    date = datetime.fromisoformat(target_day).date()
    after, before = (date - timedelta(days=1)).isoformat(), (date + timedelta(days=1)).isoformat()
    enabled = [q for q in queries if q['enabled']]
    # Stable category/language rounds avoid putting all English after ten firms.
    ordered = []
    groups = [[q for q in enabled if q['category'] == category and q['language'] == language]
        for category in CATEGORIES for language in ('zh', 'en')]
    for index in range(max(map(len, groups), default=0)):
        for group in groups:
            if index < len(group): ordered.append(group[index])
    holdings = {s.get('holding_evidence', {}).get('company_name'): s for s in profile.get('query_seeds', []) if s.get('source_kind') in {'verified_holding', 'reported_holding'}}
    enabled_sources = [row for row in sources if row['enabled']]
    kinds = {'sector': ('media', 'official', 'industry', 'research', 'company', 'other'),
        'policy': ('official', 'media', 'research', 'industry', 'company', 'other'),
        'industry': ('industry', 'media', 'research', 'company', 'official', 'other'),
        'company': ('company', 'media', 'official', 'industry', 'research', 'other')}
    seeds, cursors = [], {}
    for row in ordered:
        tail = f' after:{after} before:{before} lang:{row["language"]}'
        matches = [source for source in enabled_sources if source['language'] in {row['language'], 'mixed'}]
        matches.sort(key=lambda source: (kinds[row['category']].index(source['kind']), source['language'] != row['language']))
        if not matches:
            raise ValueError('请为' + ('英文' if row['language'] == 'en' else '中文') + '检索启用相应语言或混合语言的信源')
        key = (row['language'], row['category']); offset = cursors.get(key, 0) % len(matches)
        candidates = matches[offset:] + matches[:offset]
        chosen = next((source for source in candidates if len(row['text'] + tail + ' site:' + source['domain']) <= 128), None)
        if chosen is None:
            raise ValueError('检索词加上日期、语言和信源后超过128字，请缩短：' + row['text'])
        cursors[key] = matches.index(chosen) + 1
        query = row['text'] + tail + ' site:' + chosen['domain']
        original = holdings.get(row['text']) if row['category'] == 'company' else None
        seed = {'id': 'query-' + digest(row)[:20], 'query': query, 'source_kind': original['source_kind'] if original else row['category'] if row['category'] != 'company' else 'sector',
            'reason': '用户确认的' + row['language'] + '检索词；来源域名另由宿主过滤；不代表事实或经济暴露已核验',
            'language': row['language'], 'category': row['category'], 'settings_query_id': row['id'], 'target_domains': [chosen['domain']]}
        if original: seed['holding_evidence'] = deepcopy(original['holding_evidence'])
        seeds.append(seed)
    return seeds


def allowed_url(scope, url):
    settings = scope.get('collection_settings')
    if settings is None:
        return True  # Immutable legacy jobs keep their original contract.
    try:
        host = (urlsplit(url).hostname or '').lower()
    except (TypeError, ValueError):
        return False
    return any(host == row['domain'] or host.endswith('.' + row['domain']) for row in settings['source_list']['sources'] if row['enabled'])


def validate_frozen_settings(scope):
    settings = scope.get('collection_settings')
    if settings is None:
        return
    if not isinstance(settings, dict) or settings.get('schema_version') != SCHEMA:
        raise ValueError('日报采集设置缺少冻结版本')
    source_list = settings.get('source_list')
    if not isinstance(source_list, dict) or type(source_list.get('revision')) is not int or source_list['revision'] < 1 or type(settings.get('revision')) is not int or settings['revision'] < 1:
        raise ValueError('日报设置或信源清单版本不合法')
    source_rows(source_list.get('sources')); query_rows(settings.get('queries'))
    if 'channels' in settings:
        from backend.product.sector_news_channels import SectorNewsChannels
        channels = SectorNewsChannels.validate(settings['channels'])
        if channels['queries'] != settings['queries']:
            raise ValueError('补充采集检索词与已确认日报设置不一致')
    without_hash = {k: v for k, v in settings.items() if k != 'hash'}
    if settings.get('hash') != digest(without_hash) or settings.get('profile_hash') != (scope.get('news_profile') or {}).get('profile_hash'):
        raise ValueError('日报设置与ETF档案或冻结哈希不一致')
    profile = {**scope['news_profile'], 'query_seeds': settings.get('holding_query_basis', [])}
    if compile_queries(settings['queries'], profile, source_list['sources'], scope['day']) != scope['query_seeds']:
        raise ValueError('日报实际检索词与用户确认范围不一致')


class SectorNewsSettings:
    def __init__(self, root, profiles, sector_plan=None, registry=None, path=None, channels=None):
        self.root, self.profiles = Path(root).resolve(), profiles
        self.channels = channels
        self.path = Path(path) if path else self.root / '.private-social/sector-news/settings.sqlite'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS source_list_versions(id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL, hash TEXT NOT NULL, PRIMARY KEY(id,revision));
              CREATE TABLE IF NOT EXISTS news_setting_versions(sector_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL, hash TEXT NOT NULL, PRIMARY KEY(sector_id,revision));''')
            for table in ('source_list_versions', 'news_setting_versions'):
                for operation in ('UPDATE', 'DELETE'):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable news configuration'); END")
            if not db.execute('SELECT 1 FROM source_list_versions LIMIT 1').fetchone():
                rows = [{'id': i, 'label': label, 'domain': host, 'language': language, 'kind': kind, 'enabled': True} for i, label, host, language, kind in DEFAULT_SOURCES]
                existing = []
                if sector_plan is not None:
                    existing.extend(sector_plan.catalogue().get('sources', []))
                if registry is not None:
                    supplied = registry.snapshot().get('sources', []) if callable(getattr(registry, 'snapshot', None)) else registry
                    if not isinstance(supplied, list): raise ValueError('已有采集清单需要提供本地来源列表')
                    existing.extend(supplied)
                omitted = 0
                for row in (existing or []):
                    fields = row.get('original_fields') or {}
                    candidate = fields.get('入口URL') or row.get('url') or row.get('domain') or row.get('source_location')
                    try:
                        host = domain(urlsplit(candidate).hostname if '://' in str(candidate) else candidate)
                        label = text(row.get('label'), '信源名称', 120)
                    except (ValueError, TypeError):
                        continue
                    if host not in {x['domain'] for x in rows}:
                        if len(rows) < 150:
                            rows.append({'id': 'registry-' + digest(host)[:16], 'label': label, 'domain': host, 'language': 'mixed', 'kind': 'other', 'enabled': False})
                        else:
                            omitted += 1
                self._insert(db, 'source_list_versions', 'reusable-default', 1, {'id': 'reusable-default', 'name': '通用中英财经信源', 'revision': 1, 'sources': source_rows(rows), 'origin': 'public_template_and_existing_saved_registry', 'omitted_registry_candidates': omitted})

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15); db.row_factory = sqlite3.Row
        try:
            db.execute('BEGIN IMMEDIATE'); yield db; db.commit()
        except Exception:
            db.rollback(); raise
        finally:
            db.close()

    @staticmethod
    def _insert(db, table, identity, revision, value):
        db.execute('INSERT INTO ' + table + ' VALUES(?,?,?,?)', (identity, revision, pack(value), digest(value)))

    @staticmethod
    def _read(row):
        if row is None: return None
        value = json.loads(row['payload'])
        if digest(value) != row['hash']: raise ValueError('日报采集设置历史校验失败')
        return value

    def _lists(self, db):
        return [self._read(row) for row in db.execute('SELECT s.* FROM source_list_versions s WHERE revision=(SELECT MAX(revision) FROM source_list_versions WHERE id=s.id) ORDER BY s.rowid')]

    def saved_source_scope(self, sector_id, profile_hash):
        """Resolve the last confirmed source list and terms for offline reuse."""
        with self.db() as db:
            saved = self._read(db.execute(
                'SELECT * FROM news_setting_versions WHERE sector_id=? ORDER BY revision DESC LIMIT 1',
                (sector_id,)).fetchone())
            if not saved or saved['profile_hash'] != profile_hash:
                return {}
            source_list = self._read(db.execute(
                'SELECT * FROM source_list_versions WHERE id=? ORDER BY revision DESC LIMIT 1',
                (saved['source_list_id'],)).fetchone())
        if not source_list or source_list['revision'] != saved['source_list_revision']:
            return {}
        return {'revision': saved['revision'], 'source_list': source_list,
                'terms': [row['text'] for row in saved['queries'] if row['enabled']]}

    def view(self, sector_id):
        profile = self.profiles.get(sector_id); frozen = frozen_news_profile(profile)
        with self.db() as db:
            saved = self._read(db.execute('SELECT * FROM news_setting_versions WHERE sector_id=? ORDER BY revision DESC LIMIT 1', (sector_id,)).fetchone())
            lists = self._lists(db)
        source_list = next((row for row in lists if row['id'] == (saved or {}).get('source_list_id')), lists[0])
        defaults = default_queries(profile)
        queries = deepcopy(saved['queries']) if saved else deepcopy(defaults)
        changed = bool(saved and (saved['profile_hash'] != frozen['profile_hash'] or saved['source_list_revision'] != source_list['revision']))
        channel_plan = self.channels.plan() if self.channels is not None else None
        method_ids = list((saved or {}).get('channels', {}).get('method_ids',
            [row['id'] for row in (channel_plan or {}).get('methods', []) if row.get('default_selected')]))
        channels = self.channels.freeze(method_ids, queries) if self.channels is not None else None
        if saved and channels is not None and saved.get('channels') != channels:
            changed = True
        gaps = list(profile.get('gaps', []))
        if source_list.get('omitted_registry_candidates'):
            gaps.append('另有' + str(source_list['omitted_registry_candidates']) + '项原清单候选未加入当前模板；原清单完整保留，可按需新增。')
        if not saved: gaps.append('请先确认可复用信源清单和本ETF中英检索词，再生成日报。')
        if changed: gaps.append('ETF档案或共用信源清单已更新；原有自定义检索词保留，请重新确认。')
        if channels is not None and saved and 'channels' not in saved:
            gaps.append('日报已加入既有多路采集，请确认要采用的采集方式；旧日报保留。')
        enabled = [q for q in queries if q['enabled']]
        enabled_sources = [s for s in source_list['sources'] if s['enabled']]
        try:
            plan = compile_queries(queries, profile, source_list['sources'], datetime.now(CN).date().isoformat())
        except ValueError as exc:
            plan = []; gaps.append(str(exc))
        guided = {host for seed in plan for host in seed['target_domains']}
        hash_basis = {'profile_hash': frozen['profile_hash'], 'revision': (saved or {}).get('revision', 0),
            'source_list': source_list, 'queries': queries}
        if channels is not None: hash_basis['channels'] = channels
        settings_hash = digest(hash_basis)
        value = {'schema_version': SCHEMA, 'sector_id': sector_id, 'profile_hash': frozen['profile_hash'], 'profile_label': profile['label'], 'settings_hash': settings_hash,
            'revision': saved['revision'] if saved else 0, 'configured': bool(saved and not changed), 'needs_confirmation': not saved or changed,
            'source_list_id': source_list['id'], 'source_list_revision': source_list['revision'], 'saved_source_list_revision': (saved or {}).get('source_list_revision'),
            'source_lists': lists, 'queries': queries, 'defaults': defaults, 'gaps': gaps,
            'preview': {'enabled_query_count': len(enabled), 'by_language': {lang: sum(q['language'] == lang for q in enabled) for lang in ('zh', 'en')},
                'by_category': {cat: sum(q['category'] == cat for q in enabled) for cat in CATEGORIES}, 'source_count': len(enabled_sources),
                'domains': [s['domain'] for s in enabled_sources], 'search_budget': 12, 'query_budget': 30, 'unqueried_possible': len(enabled) > 12,
                'search_plan': plan, 'source_domains_without_search_guidance': [s['domain'] for s in enabled_sources if s['domain'] not in guided],
                'source_guidance_is_not_visit_or_coverage_proof': True,
                'source_policy': 'selected_domain_and_subdomain_filter_on_search_and_fetch', 'source_truth_verified': False},
            'source_requests': 0, 'model_calls': 0}
        if channels is not None:
            value.update(collection_channels=channel_plan, method_ids=method_ids, frozen_channels=channels)
        return value

    def save_source_list(self, payload):
        if not isinstance(payload, dict): raise ValueError('请填写信源清单')
        identity = payload.get('id') or 'source-list-' + uuid4().hex
        if not isinstance(identity, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', identity): raise ValueError('信源清单ID不合法')
        name, rows = text(payload.get('name'), '清单名称', 120), source_rows(payload.get('sources'))
        expected = payload.get('expected_revision')
        if type(expected) is not int or expected < 0: raise ValueError('请提供信源清单的当前版本')
        with self.db() as db:
            prior = self._read(db.execute('SELECT * FROM source_list_versions WHERE id=? ORDER BY revision DESC LIMIT 1', (identity,)).fetchone())
            revision = (prior or {}).get('revision', 0)
            if revision != expected: raise ValueError('信源清单已被修改，请重新读取后保存')
            value = {'id': identity, 'name': name, 'revision': revision + 1, 'sources': rows, 'origin': 'user_confirmed', 'saved_at': datetime.now(CN).isoformat()}
            self._insert(db, 'source_list_versions', identity, revision + 1, value)
        return value

    def save(self, payload):
        if not isinstance(payload, dict): raise ValueError('请填写日报采集设置')
        sector_id = payload.get('sector_id'); profile = self.profiles.get(sector_id); frozen = frozen_news_profile(profile)
        if payload.get('profile_hash') != frozen['profile_hash']: raise ValueError('ETF档案已变更，请重新读取并确认检索词')
        rows = query_rows(payload.get('queries')); expected = payload.get('expected_revision')
        channels = self.channels.freeze(payload.get('method_ids', []), rows) if self.channels is not None else None
        if type(expected) is not int or expected < 0: raise ValueError('请提供日报采集设置的当前版本')
        if not isinstance(payload.get('source_list_id'), str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', payload['source_list_id']):
            raise ValueError('请选择已有信源清单')
        if type(payload.get('source_list_revision')) is not int or payload['source_list_revision'] < 1:
            raise ValueError('请提供信源清单的当前版本')
        with self.db() as db:
            prior = self._read(db.execute('SELECT * FROM news_setting_versions WHERE sector_id=? ORDER BY revision DESC LIMIT 1', (sector_id,)).fetchone())
            revision = (prior or {}).get('revision', 0)
            if revision != expected: raise ValueError('日报采集设置已被修改，请重新读取后保存')
            source_list = self._read(db.execute('SELECT * FROM source_list_versions WHERE id=? ORDER BY revision DESC LIMIT 1', (payload.get('source_list_id'),)).fetchone())
            if source_list is None or source_list['revision'] != payload.get('source_list_revision'): raise ValueError('信源清单已变更或不存在，请重新选择并确认')
            compile_queries(rows, profile, source_list['sources'], datetime.now(CN).date().isoformat())
            value = {'sector_id': sector_id, 'revision': revision + 1, 'profile_hash': frozen['profile_hash'], 'source_list_id': source_list['id'],
                'source_list_revision': source_list['revision'], 'queries': rows, 'saved_at': datetime.now(CN).isoformat()}
            if channels is not None: value['channels'] = channels
            self._insert(db, 'news_setting_versions', sector_id, revision + 1, value)
        return self.view(sector_id)

    def apply(self, scope, expected_hash=None):
        view = self.view(scope['sector_id'])
        if not view['configured']:
            raise NewsSetupError('请先在“日报采集设置”确认信源清单和本ETF中英检索词，再生成日报。',
                'news_setup_changed' if view['revision'] else 'news_setup_required')
        if expected_hash != view['settings_hash']:
            raise NewsSetupError('日报采集设置已变更，请重新预览信源和检索词后生成。', 'news_setup_changed')
        if (scope.get('news_profile') or {}).get('profile_hash') != view['profile_hash']:
            raise NewsSetupError('ETF范围已更新，请重新确认日报采集设置', 'news_setup_changed')
        profile = self.profiles.get(scope['sector_id'])
        if frozen_news_profile(profile)['profile_hash'] != view['profile_hash']:
            raise NewsSetupError('ETF档案刚刚更新，请重新预览后生成日报。', 'news_setup_changed')
        source_list = deepcopy(next(row for row in view['source_lists'] if row['id'] == view['source_list_id']))
        basis = deepcopy([s for s in profile.get('query_seeds', []) if s.get('source_kind') in {'verified_holding', 'reported_holding'}])
        settings = {'schema_version': SCHEMA, 'sector_id': scope['sector_id'], 'revision': view['revision'], 'profile_hash': view['profile_hash'],
            'source_list': source_list, 'queries': deepcopy(view['queries']), 'holding_query_basis': basis}
        if 'frozen_channels' in view: settings['channels'] = deepcopy(view['frozen_channels'])
        settings['hash'] = digest(settings)
        value = {**deepcopy(scope), 'collection_settings': settings, 'query_seeds': compile_queries(view['queries'], profile, source_list['sources'], scope['day']),
            'carry_forward_run_ids': [], 'existing_brief': None,
            'carry_forward_policy': 'new_confirmed_setup_rebuilds_daily_without_implicitly_inheriting_old_sources'}
        validate_frozen_settings(value)
        return value
