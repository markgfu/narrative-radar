"""Owner-requested local ETF views with a frozen, source-checked method registry."""
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
from pathlib import Path
import threading

from backend.adapters.etf_profile import ETFProfile
from backend.product.etf_analytics import ETFAnalytics, METRIC_KEYS

METHOD_SHA256 = 'df8b5df527fb6fd08a973a5c9e24062810ee8edf009f7cb6a7d36e5259281aa4'
DESCRIPTIVE = {'window_return_pct', 'current_drawdown_pct', 'max_drawdown_pct',
               'sample_volatility_pct', 'top10_weight_pct'}
CN = timezone(timedelta(hours=8))


def public_method(value):
    if isinstance(value, dict):
        return {key: public_method(item) for key, item in value.items()
                if key not in {'local_path', 'source_audit'}}
    if isinstance(value, list):
        return [public_method(item) for item in value]
    return value


def verified_method(root, *, expected_sha256=METHOD_SHA256):
    """Only source bytes and the reviewed registry, not client claims, enable use."""
    blocked = {'schema_version': 'etf-analytics-method-v1', 'sources': [], 'metrics': [],
               'narrative_linkage': {'association_gate': {'enabled': False, 'value': None}},
               'runtime_gate': {'status': 'blocked', 'enabled_metrics': [],
                                'reason': 'ETF指标的原文依据或已审阅登记未通过校验，暂不展示计算值。'}}
    try:
        path = Path(root) / 'research/etf_analytics_method_v1.json'
        if path.stat().st_size > 150_000:
            return blocked
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != expected_sha256:
            return blocked
        value = json.loads(raw)
        if value.get('schema_version') != 'etf-analytics-method-v1':
            return blocked
        sources = value.get('sources', [])
        if len(sources) != len({s['source_id'] for s in sources}):
            return blocked
        for source in sources:
            evidence = Path(source['local_path'])
            if not evidence.is_absolute():
                evidence = Path(root) / evidence
            if (not source.get('source_level', '').startswith('A_')
                    or source.get('review_status') != 'accepted_scoped_use_by_authorized_Codex'
                    or not source.get('locator', {}).get('pdf_pages')
                    or evidence.stat().st_size > 30_000_000
                    or sha256(evidence.read_bytes()).hexdigest() != source['sha256']):
                return blocked
        cards = {card['metric_id']: card for card in value['metrics']}
        if len(cards) != len(value['metrics']) or not DESCRIPTIVE <= cards.keys():
            return blocked
        for key in DESCRIPTIVE:
            card = cards[key]
            if (card.get('status') != 'allowed_descriptive_if_data_pass'
                    or card.get('method_class') != 'standard_definition'
                    or not card.get('formula') or not card.get('adaptation')
                    or not card.get('data_gates')
                    or not card.get('source_ids')
                    or not set(card['source_ids']) <= {s['source_id'] for s in sources}):
                return blocked
        # A method card is not evidence that any actual narrative pairing passed.
        for key in ('association_gate', 'forecast_gate', 'causal_gate'):
            if value['narrative_linkage'][key].get('enabled') is not False:
                return blocked
        value = public_method(value)
        value['runtime_gate'] = {'status': 'verified_scoped_definition',
            'registry_sha256': expected_sha256, 'enabled_metrics': sorted(DESCRIPTIVE),
            'reason': '已核原文定义与项目适配；具体数值仍须通过数据口径检查。',
            'independent_human_validation': False}
        return value
    except (OSError, ValueError, KeyError, TypeError):
        return blocked


class ETFAnalyticsService:
    def __init__(self, root, require_symbol, *, analytics=None, profile=None, mentions=None):
        self.root, self.require_symbol = Path(root), require_symbol
        self.analytics = analytics or ETFAnalytics(root)
        self.profile = profile or ETFProfile(root)
        self.mentions = mentions
        self.lock = threading.Lock()

    def view(self, symbol):
        self.require_symbol(symbol)
        result = deepcopy(self.analytics.view(symbol))
        if result.get('symbol') != symbol or result.get('source_requests') != 0:
            raise ValueError('ETF analysis must be a same-symbol local read')
        method = verified_method(self.root)
        allowed = set(method['runtime_gate']['enabled_metrics'])
        performance = result['performance']
        performance['method_gates'] = {key: {'enabled': key in allowed,
            'reason': method['runtime_gate']['reason']} for key in METRIC_KEYS}
        for key in METRIC_KEYS:
            if key not in allowed:
                performance['metrics'][key] = None
        if not set(METRIC_KEYS) - {'annualized_volatility_pct'} <= allowed:
            performance['curve'] = []
            performance['status'] = 'method_unavailable'
        if 'top10_weight_pct' not in allowed:
            result['holdings']['top10_weight_pct'] = None
        if method['runtime_gate']['status'] == 'blocked':
            result['gaps'].append({'scope': 'method', 'reason': 'literature_integrity_failed',
                                  'message': method['runtime_gate']['reason']})
        result['method'] = method
        if self.mentions is not None:
            try:
                mentions = self.mentions.view(symbol, result['holdings'])
                if (not isinstance(mentions, dict) or mentions.get('symbol') != symbol
                        or mentions.get('source_requests') != 0 or mentions.get('model_calls') != 0):
                    raise ValueError('Company mentions must be a same-symbol local read')
                result['narrative_mentions'] = mentions
            except (OSError, ValueError, KeyError, TypeError):
                # Company recall is independent of price definitions and data.
                # Never replace a failed scan with zero matches or expose paths.
                result['narrative_mentions'] = {
                    'symbol': symbol, 'status': 'unavailable',
                    'message': '公司提及资料本次未能完成核对，不能判断是否出现；已存ETF分析仍保留。',
                    'companies': [], 'unmatched_companies': [],
                    'source_requests': 0, 'model_calls': 0,
                }
        return result

    def _retain_profile_version(self, symbol):
        path = self.root / '.private-social/etf-onboarding-profile-v14' / (symbol + '.snapshot.json')
        if not path.exists():
            return False
        if path.stat().st_size > 12_000_000:
            raise ValueError('Profile history snapshot exceeds read bound')
        raw = path.read_bytes()
        if json.loads(raw).get('symbol') != symbol:
            raise ValueError('Profile history identity mismatch')
        digest = sha256(raw).hexdigest()
        history = self.root / '.private-social/etf-analytics-profile-history' / symbol
        history.mkdir(parents=True, exist_ok=True)
        destination = history / (digest + '.json')
        try:
            with destination.open('xb') as stream:
                stream.write(raw)
        except FileExistsError:
            if destination.read_bytes() != raw:
                raise ValueError('Immutable profile history changed')
        return True

    def refresh(self, symbol):
        self.require_symbol(symbol)
        if not self.lock.acquire(blocking=False):
            result = self.view(symbol)
            result['refresh'] = {'status': 'already_running', 'source_requests': 0,
                                 'message': '基金资料正在读取，没有重复发起。'}
            return result
        started = datetime.now(CN).isoformat()
        try:
            try:
                retained = self._retain_profile_version(symbol)
                captured = self.profile.snapshot(symbol, refresh=True)
                if captured.get('symbol') != symbol:
                    raise ValueError('Refreshed ETF identity mismatch')
                self._retain_profile_version(symbol)
                refresh = {key: captured.get(key) for key in ('status', 'source_requests', 'acquired_at')}
                refresh.update(started_at=started, prior_profile_retained=retained,
                               message='已检查公开基金概况与披露持仓；历史行情、新闻与社交材料未刷新。')
            except Exception:
                refresh = {'status': 'failed', 'started_at': started,
                           'message': '基金资料本次读取未完成，请核对缺失记录；没有自动重试。'}
            result = self.view(symbol)
            result['refresh'] = refresh
            result['source_requests'] = refresh.get('source_requests')
            return result
        finally:
            self.lock.release()
