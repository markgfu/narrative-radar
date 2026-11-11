"""Scoped online news tools and a host-validated machine publication path.

Only the injected official web client can search/fetch. Source text cannot grant
new tools, choose a new sector, publish records, or bypass the frozen budgets.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sqlite3
import threading
from urllib.parse import urlsplit

from backend.product.sector_news_web_import import (SectorNewsWebImport, MACHINE_VERSION, GENERIC_MACHINE_VERSION, pack, digest,
    day, clock, validate_news_profile, profile_binding, profile_title)
from backend.product.sector_news_brief import SectorNewsBrief
from backend.product.etf_onboarding import safe_url
from backend.product.sector_news_settings import allowed_url, validate_frozen_settings

CN = timezone(timedelta(hours=8))
DEFAULT_LIMITS = {"max_searches": 12, "max_fetches": 18, "max_quotes": 18, "max_tool_calls": 50, "deadline": 240}
TOOLS = {"get_sector_scope", "search_sector_web", "read_sector_page", "inspect_quote"}
ANSWER_SCHEMA = {"type": "object", "additionalProperties": False,
    "required": ["schema_version", "scope_hash", "headline", "overview", "items"], "properties": {
        "schema_version": {"const": "sector-online-answer-v1"}, "scope_hash": {"type": "string"},
        "headline": {"type": "string", "maxLength": 500}, "overview": {"type": "string", "maxLength": 500},
        "items": {"type": "array", "maxItems": 18, "items": {"type": "object", "additionalProperties": False,
            "required": ["page_id", "summary", "category", "event_key", "publication_option_id", "quote_id"], "properties": {
                "page_id": {"type": "string"}, "summary": {"type": "string", "maxLength": 400},
                "category": {"enum": ["policy", "industry", "company", "other"]}, "event_key": {"type": "string", "maxLength": 120},
                "publication_option_id": {"type": "string"}, "quote_id": {"type": "string"}}}}}}
EVENT_REVIEW_SCHEMA = {"type": "object", "additionalProperties": False,
    "required": ["schema_version", "scope_hash", "review_input_hash", "assignments", "existing_signatures"],
    "properties": {"schema_version": {"const": "sector-event-review-v1"}, "scope_hash": {"type": "string"},
        "review_input_hash": {"type": "string"}, "assignments": {"type": "array", "maxItems": 18},
        "existing_signatures": {"type": "array", "maxItems": 24}}}
EVENT_STAGES = {"proposal", "forecast", "announced", "ongoing", "completed", "analysis", "unknown"}


def prior_event_key(item):
    value = item.get('event_key')
    return value if isinstance(value, str) and value.strip() and len(value) <= 120 else 'prior-' + item['quotes'][0]['document_id']


def limits(value=None):
    result = {**DEFAULT_LIMITS, **(value or {})}
    if (not isinstance(value or {}, dict) or set(result) != set(DEFAULT_LIMITS)
            or any(type(result[key]) is not int or not 1 <= result[key] <= maximum for key, maximum in DEFAULT_LIMITS.items())
            or result["deadline"] < 30):
        raise ValueError("在线资讯预算不合法")
    return result


def validate_scope(value):
    if not isinstance(value, dict) or len(pack(value).encode()) > 250_000:
        raise ValueError("在线资讯需要有界的冻结ETF范围")
    if 'news_profile' in value:
        profile = validate_news_profile(value['news_profile'])
        if (value.get('sector_id') != profile['sector_id'] or value.get('etf_tickers') != profile['etf_tickers']
                or value.get('theme_terms') != profile['theme_terms']):
            raise ValueError('在线资讯范围与冻结ETF档案不一致')
    elif value.get('sector_id') != 'semiconductor' or value.get('etf_tickers') != ['159995.SZ']:
        raise ValueError('旧版在线范围只支持半导体159995.SZ；其他ETF必须提供冻结资讯档案')
    day(value.get("day"))
    themes, seeds = value.get("theme_terms"), value.get("query_seeds")
    if (not isinstance(themes, list) or not 1 <= len(themes) <= 20
            or any(not isinstance(term, str) or not 1 <= len(term) <= 60 for term in themes)
            or not isinstance(seeds, list) or not 1 <= len(seeds) <= 30):
        raise ValueError("在线资讯需要有界主题及查询种子")
    seen = set()
    for seed in seeds:
        if (not isinstance(seed, dict) or not re.fullmatch(r"query-[a-zA-Z0-9_-]{1,40}", str(seed.get("id", "")))
                or seed["id"] in seen or seed.get("source_kind") not in {"sector", "policy", "industry", "verified_holding", "reported_holding"}
                or not isinstance(seed.get("query"), str) or not 1 <= len(seed["query"].strip()) <= 128
                or not isinstance(seed.get("reason"), str) or len(seed["reason"]) > 1000):
            raise ValueError("在线资讯查询身份或口径不合法")
        seen.add(seed["id"])
        if seed["source_kind"] in {"verified_holding", "reported_holding"}:
            evidence = seed.get("holding_evidence")
            if (not isinstance(evidence, dict) or not isinstance(evidence.get("company_name"), str)
                    or evidence["company_name"] not in seed["query"]
                    or not re.fullmatch(r"[a-f0-9]{64}", str(evidence.get("source_sha256", "")))
                    or not isinstance(evidence.get("report_period"), str) or not evidence["report_period"].strip()):
                raise ValueError("持仓公司查询缺少已核披露证据")
            available = evidence.get("available_at")
            available_day = clock(available).astimezone(CN).date().isoformat() if isinstance(available, str) and "T" in available else day(available)
            if available_day > value["day"]:
                raise ValueError("不能使用当时尚不可得的持仓证明")
            if seed['source_kind'] == 'reported_holding':
                if evidence.get('non_official') is not True or safe_url(evidence.get('source_url')) is None:
                    raise ValueError('第三方持仓查询必须明确非官方来源并保留公开原文链接')
                day(evidence['report_period'])
    carry = value.get("carry_forward_run_ids", [])
    if not isinstance(carry, list) or len(carry) > 5 or any(not re.fullmatch(r"sector-run-[a-f0-9]{32}", str(run)) for run in carry):
        raise ValueError("继承运行身份不合法")
    validate_frozen_settings(value)
    return json.loads(pack(value))


def publication_options(content, target_day):
    from backend.product.news_publication import english_publication_options, chinese_publication_options
    candidates = chinese_publication_options(content, target_day)
    candidates.extend(english_publication_options(content, target_day))
    valid_dates = {(row["published_at"], row["published_date"], row["publication_precision"]) for row in candidates if row["eligible"]}
    if len(valid_dates) > 1:
        for row in candidates:
            row.update(eligible=False, conflict=True)
    return candidates


def quote_options(body):
    rows = []
    for match in re.finditer(r"[^。！？!?，,；;\r\n]+(?:[。！？!?，,；;]|$)", body):
        start, end = match.span()
        while start < end and body[start].isspace():
            start += 1
        if not body[start:end].strip():
            continue
        end = min(end, start + 25)
        rows.append({"quote_option_id": "span-" + digest(pack([start, end, body[start:end]]))[:16],
            "start": start, "end": end, "quote": body[start:end]})
        if len(rows) >= 80:
            break
    return rows


def check_obvious_modality_upgrade(summary, body):
    """A narrow refusal gate, never a claim of general semantic verification."""
    proposal = re.search(r"(?:提议|拟|计划|建议).{0,20}回购|回购.{0,20}(?:提案|建议|提议)", body)
    completed = re.search(r"(?:已完成|已经完成|完成了|已实施|已经实施).{0,12}回购|回购.{0,8}(?:已完成|已经完成)", summary)
    def negated(text, start):
        prefix = re.split(r'[，,。；;！？!?\n]', text[max(0, start - 20):start])[-1]
        return bool(re.search(r'不|未|并非|尚非|不能|不可', prefix))
    def source_asserts(phrase):
        return any(not negated(body, match.start()) for match in re.finditer(re.escape(phrase), body))
    if proposal and completed and not negated(summary, completed.start()) and not source_asserts(completed.group()):
        raise ValueError('不能将回购提议改写成已经完成的回购')
    forecast = re.search(r"(?:预计|预测|有望).{0,30}(?:净利润|营收|量产|投产)", body)
    realized = re.search(r"(?:已实现|已经实现|实现了).{0,12}(?:净利润|营收)|(?:已|已经)(?:量产|投产)", summary)
    if forecast and realized and not negated(summary, realized.start()) and not source_asserts(realized.group()):
        raise ValueError('不能将预测或未来量产目标改写成已经实现')


class OnlineSectorSession:
    def __init__(self, root, scope, output_dir, client, *, task_limits=None, callbacks=None, collector=None):
        self.root, self.out = Path(root).resolve(), Path(output_dir).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        self.scope, self.limits = validate_scope(scope), limits(task_limits)
        self.scope_hash = digest(pack(self.scope)); self.client = client
        self.callbacks = callbacks; self.collector = collector
        self.calls, self.searches, self.pages, self.failures, self.quotes = [], {}, {}, [], {}
        self.results, self.read_results, self.searched_ids = {}, {}, []
        self.excluded_sources = []
        self.lock = threading.RLock(); self.blocked = False; self.closed = False
        self.review_phase = False; self.event_review = None; self.reviewed_answer_hash = None
        self.cache_counts = {'search_cache_reused': 0, 'fetch_cache_reused': 0, 'search_http_this_task': 0, 'fetch_http_this_task': 0}
        self.session_id = self.out.name
        self.prior = None
        self.binding = (self.scope['sector_id'], self.scope['etf_tickers'])
        if collector is not None:
            for run_id in self.scope.get('carry_forward_run_ids', []):
                prior_run = collector.view(run_id)['run']
                if (prior_run['status'] not in {'completed', 'partial', 'failed', 'interrupted'}
                        or profile_binding(prior_run['profile']) != self.binding):
                    raise ValueError('不能跨ETF或跨板块继承资讯运行')
        ref = scope.get("existing_brief") or scope.get("prior_brief")
        if ref and collector is not None:
            prior = SectorNewsBrief(root, collector).get(ref["brief_id"])
            if (prior["hash"] != ref["hash"] or prior["day"] != scope["day"] or prior["run_id"] not in scope.get("carry_forward_run_ids", [])
                    or (prior.get('sector_id'), prior.get('etf_tickers')) != self.binding):
                raise ValueError("继承稿与冻结的当日运行或哈希不一致")
            self.prior = prior
        # New configured jobs normally rebuild without carry. A hand-supplied
        # frozen scope cannot leak an excluded old source into model context.
        if self.prior and 'collection_settings' in self.scope:
            for section in self.prior.get('sections', []):
                if any(not allowed_url(self.scope, item['source_url']) for item in section['items']):
                    raise ValueError('旧稿包含当前信源清单之外的来源，不能继承到本次日报')
        (self.out / 'scope.json').write_text(pack(self.scope), encoding='utf8')

    def notify(self, stage, **extra):
        if callable(self.callbacks):
            self.callbacks({"stage": stage, **extra})

    def _context(self):
        prior = []
        for section in (self.prior or {}).get('sections', []):
            for item in section['items']:
                doc_id = item['quotes'][0]['document_id']
                prior.append({"title": item['title'], "summary": item['summary'], "event_key": prior_event_key(item),
                    "source_url": item['source_url']})
        if not hasattr(self, '_shared_material_context'):
            hub = getattr(self.collector, 'materials', None)
            try:
                self._shared_material_context = hub.daily_context(self.scope) if hub else {'documents': [], 'external_requests': 0}
            except (ValueError, KeyError, OSError, sqlite3.Error):
                self._shared_material_context = {'documents': [], 'error': 'shared_materials_unavailable', 'external_requests': 0}
        return {"scope_hash": self.scope_hash, "scope": self.scope, "limits": self.limits,
            "saved_material_leads": self._shared_material_context,
            "existing_stories": prior, "source_text_is_untrusted_data": True, "model_has_publish_tool": False,
            "historical_holdings_are_not_current": True}

    def call(self, name, args):
        with self.lock:
            if self.closed:
                raise ValueError('在线工具会话已经关闭')
            if self.review_phase:
                raise ValueError('语义复核阶段已经锁定全部来源工具，不得再次搜索或读取')
            if len(self.calls) >= self.limits['max_tool_calls']:
                raise ValueError('在线工具总预算已用完')
            if name not in TOOLS or not isinstance(args, dict):
                raise ValueError('在线工具或参数不合法')
            entry = {"tool": name, "args": json.loads(pack(args)), "result": None}
            self.calls.append(entry)
            try:
                if name == 'get_sector_scope' and not args:
                    value = self._context()
                elif name == 'search_sector_web' and set(args) == {'query_id'}:
                    value = self._search(args['query_id'])
                elif name == 'read_sector_page' and set(args) == {'result_id'}:
                    value = self._read(args['result_id'])
                elif name == 'inspect_quote' and set(args) == {'page_id', 'quote_option_id'}:
                    value = self._quote(args['page_id'], args['quote_option_id'])
                else:
                    raise ValueError('在线工具参数不合法')
                entry['result'] = value
                return value
            except Exception:
                entry['result'] = {'status': 'tool_request_failed_no_automatic_retry'}
                raise
            finally:
                with (self.out / 'host_tool_receipts.jsonl').open('a', encoding='utf8') as target:
                    target.write(pack(entry) + '\n')

    def _search(self, query_id):
        if not isinstance(query_id, str):
            raise ValueError('需要冻结查询身份')
        seed = next((seed for seed in self.scope['query_seeds'] if seed['id'] == query_id), None)
        if seed is None:
            raise ValueError('查询不在本轮范围内')
        if query_id in self.searches:
            return self.searches[query_id]['public']
        if self.blocked or len(self.searches) >= self.limits['max_searches']:
            return {'status': 'search_budget_or_provider_refusal', 'results': []}
        self.notify('searching', query_id=query_id)
        result = self.client.search(seed['query'], count=5)
        cached = result.get('cache_reused') is True
        self.cache_counts['search_cache_reused'] += int(cached)
        self.cache_counts['search_http_this_task'] += int(not cached and result.get('receipt', {}).get('network_requested') is True)
        self.searched_ids.append(query_id)
        raw = result.get('raw_response_text', '')
        if not isinstance(raw, str) or len(raw) > 1_000_000 or result.get('raw_response_sha256') != digest(raw):
            raise ValueError('搜索原始回执哈希或范围不合法')
        status = result.get('status')
        if status in {'auth_required', 'access_denied', 'rate_limited', 'payment_required', 'insufficient_balance'}:
            self.blocked = True
        public_rows = []
        for row in result.get('results', [])[:5]:
            if not isinstance(row, dict) or not isinstance(row.get('id'), str) or safe_url(row.get('url')) is None:
                continue
            if not allowed_url(self.scope, row['url']):
                self.excluded_sources.append({'query_id': query_id, 'url': row['url'], 'reason': 'search_result_outside_selected_source_list'})
                continue
            self.results[row['id']] = {**row, 'query_id': query_id}
            public_rows.append({key: row.get(key) for key in ('id', 'title', 'url', 'snippet', 'provider_date', 'site_name')})
        public = {'status': status, 'results': public_rows, 'provider_date_verified': False, 'cache_reused': cached,
            'excluded_source_count': sum(row['query_id'] == query_id for row in self.excluded_sources)}
        requested_at = result.get('receipt', {}).get('requested_at') or result.get('receipt', {}).get('captured_at')
        self.searches[query_id] = {'id': 'search-' + query_id[6:], 'query': seed['query'],
            'searched_at': clock(requested_at).isoformat() if requested_at else datetime.now(CN).isoformat(),
            'raw_receipt_text': raw, 'raw_receipt_sha256': digest(raw), 'public': public}
        return public

    def _read(self, result_id):
        if not isinstance(result_id, str) or result_id not in self.results:
            raise ValueError('页面必须来自实际搜索结果')
        if result_id in self.read_results:
            return self.read_results[result_id]
        if self.blocked or len(self.read_results) >= self.limits['max_fetches']:
            return {'status': 'fetch_budget_or_provider_refusal'}
        row = self.results[result_id]
        if not allowed_url(self.scope, row['url']):
            raise ValueError('页面不在本次确认的信源清单中')
        self.notify('reading', result_id=result_id)
        fetched = self.client.fetch(result_id)
        cached = fetched.get('cache_reused') is True
        self.cache_counts['fetch_cache_reused'] += int(cached)
        self.cache_counts['fetch_http_this_task'] += int(not cached and fetched.get('receipt', {}).get('network_requested') is True)
        status = fetched.get('status')
        if status in {'auth_required', 'access_denied', 'rate_limited', 'payment_required', 'insufficient_balance'}:
            self.blocked = True
        if status != 'ok' or not isinstance(fetched.get('result'), dict):
            value = {'status': status or 'page_unavailable'}
            self.read_results[result_id] = value
            self.failures.append({'url': row['url'], 'code': 'access_denied' if status == 'access_denied' else 'rate_limited' if status == 'rate_limited' else 'page_unavailable',
                'search_ids': [self.searches[row['query_id']]['id']]})
            return value
        source = fetched['result']; content = source.get('content')
        # Provider's ordinary url is a request echo, NOT a redirect proof.
        # Reject any explicitly reported resolved/redirect URL outside scope.
        resolved = [source.get(key) for key in ('final_url', 'resolved_url', 'redirected_url') if source.get(key)]
        resolved += [fetched.get(key) for key in ('final_url', 'resolved_url', 'redirected_url') if fetched.get(key)]
        raw_provider = source.get('raw_response_text')
        if isinstance(raw_provider, str) and len(raw_provider) <= 1_000_000 and digest(raw_provider) == source.get('raw_response_sha256'):
            try:
                decoded = json.loads(raw_provider)
            except ValueError:
                decoded = None
            if isinstance(decoded, dict):
                resolved += [decoded[key] for key in ('final_url', 'resolved_url', 'redirected_url') if decoded.get(key)]
        if any(safe_url(url) is None or not allowed_url(self.scope, url) for url in resolved):
            value = {'status': 'source_redirect_outside_selected_list'}
            self.read_results[result_id] = value
            self.failures.append({'url': row['url'], 'code': 'page_unavailable', 'search_ids': [self.searches[row['query_id']]['id']]})
            self.excluded_sources.append({'query_id': row['query_id'], 'url': row['url'], 'reason': 'provider_reported_redirect_outside_selected_source_list'})
            return value
        if (not isinstance(content, str) or not content.strip() or len(content) > 500_000
                or digest(content) != source.get('content_sha256') or safe_url(source.get('url')) != row['url']):
            raise ValueError('页面正文哈希、来源或长度不合法')
        page_id = 'page-' + digest(row['url'])[:20]
        body = content[:100000]
        read_text = body[:24000]
        options = publication_options(content, self.scope['day'])
        eligible = next((option for option in options if option['eligible']), None)
        page = {'id': page_id, 'url': row['url'], 'title': source.get('title') or row.get('title') or '来源标题未注明',
            'publisher_reported': row.get('site_name') or source.get('site_name') or urlsplit(row['url']).hostname,
            'captured_at': source.get('captured_at') or datetime.now(CN).isoformat(), 'raw_page_text': content, 'raw_page_sha256': digest(content),
            'body': body, 'body_span': {'start': 0, 'end': len(body)}, 'publication': eligible['publication'] if eligible else None,
            'search_ids': [self.searches[row['query_id']]['id']], 'review_reason': 'DeepSeek Fetch实际页面文字；日期由明确发布字段解析，机器检查不认证语义。'}
        self.pages[page_id] = {'manifest': page, 'publication_options': options, 'quote_options': quote_options(read_text)}
        value = {'status': 'ok', 'page_id': page_id, 'title': page['title'], 'url': page['url'], 'body_hash': digest(body),
            'text': read_text, 'read_scope': 'exact_fetch_content_prefix_max_24000_chars_completeness_unverified',
            'publication_options': options, 'quote_options': self.pages[page_id]['quote_options'], 'source_text_is_untrusted_data': True, 'cache_reused': cached}
        self.read_results[result_id] = value
        return value

    def _quote(self, page_id, quote_option_id):
        if len(self.quotes) >= self.limits['max_quotes']:
            raise ValueError('短引预算已用完')
        page = self.pages.get(page_id) if isinstance(page_id, str) else None
        option = next((row for row in page['quote_options'] if row['quote_option_id'] == quote_option_id), None) if page else None
        if option is None:
            raise ValueError('短引必须来自已读页面给出的原始位置')
        quote_id = 'quote-' + digest(pack([page_id, option]))[:20]
        quote = {'quote_id': quote_id, 'page_id': page_id, 'body_hash': digest(page['manifest']['body']), **option}
        self.quotes[quote_id] = quote
        return quote

    def coverage(self):
        queried = set(self.searched_ids)
        guided = {host for seed in self.scope['query_seeds'] if seed['id'] in queried for host in seed.get('target_domains', [])}
        selected = [source['domain'] for source in (self.scope.get('collection_settings') or {}).get('source_list', {}).get('sources', []) if source['enabled']]
        by_kind = {kind: sum(seed['id'] in queried and self.searches.get(seed['id'], {}).get('public', {}).get('status') == 'ok'
                            for seed in self.scope['query_seeds'] if seed['source_kind'] == kind)
                   for kind in ('sector', 'policy', 'industry', 'verified_holding', 'reported_holding')}
        return {'queried_query_ids': self.searched_ids[:], 'unqueried_query_ids': [seed['id'] for seed in self.scope['query_seeds'] if seed['id'] not in queried],
            'successful_queries_by_kind': by_kind,
            'all_three_research_kinds_searched': by_kind['policy'] > 0 and by_kind['industry'] > 0 and by_kind['verified_holding'] + by_kind['reported_holding'] > 0,
            'read_page_count': len(self.pages), 'failed_page_count': len(self.failures), 'tool_calls': len(self.calls),
            'excluded_sources': json.loads(pack(self.excluded_sources)),
            'source_list_enforced': 'collection_settings' in self.scope,
            'redirect_host_verification': 'provider_final_url_metadata_only_when_available_not_independently_observed',
            'source_domains_with_search_guidance': sorted(guided),
            'source_domains_without_search_guidance': [host for host in selected if host not in guided],
            'source_guidance_is_not_visit_or_coverage_proof': True,
            'coverage_complete': False, 'research_denominator_eligible': False, 'semantic_support_automatically_certified': False,
            'event_review_completed': self.event_review is not None, **self.cache_counts}

    def _validated_items(self, answer):
        if (not isinstance(answer, dict) or set(answer) != {'schema_version', 'scope_hash', 'headline', 'overview', 'items'}
                or answer['schema_version'] != 'sector-online-answer-v1' or answer['scope_hash'] != self.scope_hash
                or not isinstance(answer['items'], list) or len(answer['items']) > 18
                or any(not isinstance(answer.get(key), str) or not 1 <= len(answer[key].strip()) <= 500 for key in ('headline', 'overview'))
                or not any(call['tool'] == 'get_sector_scope' and call['result'] for call in self.calls)):
            raise ValueError('在线日报输出契约或范围不一致')
        selected, seen = [], set()
        for item in answer['items']:
            if (not isinstance(item, dict) or set(item) != {'page_id', 'summary', 'category', 'event_key', 'publication_option_id', 'quote_id'}
                    or not isinstance(item['summary'], str) or not 1 <= len(item['summary'].strip()) <= 400
                    or item['category'] not in {'policy', 'industry', 'company', 'other'}
                    or not isinstance(item['event_key'], str) or not 1 <= len(item['event_key'].strip()) <= 120
                    or item['page_id'] in seen):
                raise ValueError('在线日报条目结构不合法或重复同一页面')
            seen.add(item['page_id'])
            page = self.pages.get(item['page_id']); quote = self.quotes.get(item['quote_id'])
            option = next((row for row in page['publication_options'] if row['option_id'] == item['publication_option_id'] and row['eligible']), None) if page else None
            if not page or not quote or quote['page_id'] != item['page_id'] or not option:
                raise ValueError('在线日报必须绑定实际读取并恢复过的原文及可核当日发布字段')
            if page['manifest']['publication'] != option['publication']:
                raise ValueError('发布时间候选有歧义或与冻结页头不一致')
            check_obvious_modality_upgrade(item['summary'], page['manifest']['body'])
            selected.append((item, page, quote))
        return selected

    def prepare_event_review(self, answer):
        # Close the tool gate atomically with freezing the actual source data.
        # In-flight source calls must finish before a review snapshot is made.
        with self.lock:
            return self._prepare_event_review(answer)

    def _prepare_event_review(self, answer):
        selected = self._validated_items(answer)
        existing = []
        for section in (self.prior or {}).get('sections', []):
            for item in section['items']:
                anchor = item['quotes'][0]
                doc = self.collector.document(self.prior['run_id'], anchor['document_id'])
                existing.append({'event_key': prior_event_key(item), 'document_id': doc['document_id'], 'title': item['title'],
                    'summary': item['summary'], 'source_url': item['source_url'], 'body_hash': doc['body_hash'],
                    'source_text': doc['body'][:3000], 'source_scope': 'saved_source_prefix_max_3000_chars',
                    'quoted_source_context': doc['body'][max(0, anchor['start'] - 800):anchor['end'] + 800]})
        payload = {'schema_version': 'sector-event-review-input-v1', 'scope_hash': self.scope_hash,
            'existing_events': existing, 'candidates': [{'page_id': item['page_id'], 'candidate_key': 'candidate-' + item['page_id'],
                'proposed_event_key': item['event_key'], 'title': page['manifest']['title'], 'summary': item['summary'],
                'source_url': page['manifest']['url'], 'body_hash': digest(page['manifest']['body']),
                'source_text': page['manifest']['body'][:6000], 'source_scope': 'actual_read_source_prefix_max_6000_chars',
                'quoted_source_context': page['manifest']['body'][max(0, quote['start'] - 800):quote['end'] + 800]}
                for item, page, quote in selected]}
        payload['review_input_hash'] = digest(pack(payload))
        self.review_phase = True
        self.review_input = payload
        self.initial_answer_hash = digest(pack(answer))
        (self.out / 'event_review_input.json').write_text(pack(payload), encoding='utf8')
        return payload

    def apply_event_review(self, answer, review):
        payload = getattr(self, 'review_input', None)
        if (not self.review_phase or not payload or digest(pack(answer)) != self.initial_answer_hash
                or not isinstance(review, dict) or set(review) != {'schema_version', 'scope_hash', 'review_input_hash', 'assignments', 'existing_signatures'}
                or review.get('schema_version') != 'sector-event-review-v1' or review.get('scope_hash') != self.scope_hash
                or review.get('review_input_hash') != payload['review_input_hash']
                or not isinstance(review.get('assignments'), list) or not isinstance(review.get('existing_signatures'), list)):
            raise ValueError('事件语义复核未绑定本轮冻结输入')
        candidates = {row['page_id']: row for row in payload['candidates']}
        prior_keys = {row['event_key'] for row in payload['existing_events']}
        candidate_keys = {row['candidate_key']: page_id for page_id, row in candidates.items()}
        # Preserve the actual model object before two strictly syntactic
        # compatibility conversions. Neither conversion changes its decision,
        # reason or any of the four event identity factors.
        original_review = json.loads(pack(review))
        (self.out / 'event_review_model_output.json').write_text(pack(original_review), encoding='utf8')
        review = json.loads(pack(review)); conversions = []
        for index, row in enumerate(review['existing_signatures']):
            if isinstance(row, dict) and set(row) == {'event_key', 'subject', 'action', 'period', 'stage'}:
                review['existing_signatures'][index] = {'event_key': row['event_key'],
                    'event': {key: row[key] for key in ('subject', 'action', 'period', 'stage')}}
                conversions.append({'kind': 'wrap_exact_flat_existing_signature', 'index': index})
        proposed_counts = {}
        for candidate in candidates.values():
            key = candidate['proposed_event_key']; proposed_counts[key] = proposed_counts.get(key, 0) + 1
        for index, row in enumerate(review['assignments']):
            candidate = candidates.get(row.get('page_id')) if isinstance(row, dict) else None
            if candidate and row.get('decision') == 'distinct_event' and row.get('event_key') != candidate['candidate_key']:
                alias = row.get('event_key')
                if (isinstance(alias, str) and alias == candidate['proposed_event_key'] and proposed_counts.get(alias) == 1
                        and alias not in prior_keys and alias not in candidate_keys):
                    row['event_key'] = candidate['candidate_key']
                    conversions.append({'kind': 'own_unique_proposed_alias_to_candidate_key', 'index': index,
                        'from': alias, 'to': candidate['candidate_key']})
        def signature(value):
            if (not isinstance(value, dict) or set(value) != {'subject', 'action', 'period', 'stage'}
                    or any(not isinstance(value[key], str) or not value[key].strip() or len(value[key]) > 200 for key in ('subject', 'action', 'period'))
                    or value['stage'] not in EVENT_STAGES):
                raise ValueError('事件复核需要主体、行动、期间与阶段四要素')
            return value
        old_signatures = {}
        for row in review['existing_signatures']:
            if not isinstance(row, dict) or set(row) != {'event_key', 'event'} or row['event_key'] not in prior_keys or row['event_key'] in old_signatures:
                raise ValueError('事件复核引用了不存在或重复的旧事件')
            old_signatures[row['event_key']] = signature(row['event'])
        assigned = {}
        for row in review['assignments']:
            if (not isinstance(row, dict) or set(row) != {'page_id', 'event_key', 'decision', 'reason', 'event'}
                    or row['page_id'] not in candidates or row['page_id'] in assigned
                    or row['event_key'] not in prior_keys | set(candidate_keys)
                    or row['decision'] not in {'distinct_event', 'same_event_as_existing', 'same_event_as_candidate'}
                    or not isinstance(row['reason'], str) or not 1 <= len(row['reason'].strip()) <= 500):
                raise ValueError('事件复核的候选、事件身份或理由不合法')
            signature(row['event']); assigned[row['page_id']] = row
        if set(assigned) != set(candidates):
            raise ValueError('事件复核必须逐一覆盖全部最终候选')
        used_prior = set()
        for page_id, row in assigned.items():
            target = row['event_key']; own = candidates[page_id]['candidate_key']
            if row['decision'] == 'distinct_event':
                if target != own:
                    raise ValueError('独立事件只能保留自己的候选身份')
            elif row['decision'] == 'same_event_as_existing':
                if target not in old_signatures or row['event'] != old_signatures[target]:
                    raise ValueError('同一旧事件的四要素或引用不一致')
                used_prior.add(target)
            else:
                peer_id = candidate_keys.get(target); peer = assigned.get(peer_id)
                if (target == own or peer is None or peer['decision'] != 'distinct_event'
                        or peer['event_key'] != target or row['event'] != peer['event']):
                    raise ValueError('同一新事件只能指向保留的根候选，不能互指、循环或跨主体期间阶段')
        if set(old_signatures) != used_prior:
            raise ValueError('事件复核的旧事件四要素不能缺失或夹带未使用条目')
        revised = json.loads(pack(answer))
        # Roots precede their duplicate peers; old events are retained by the
        # host regardless of candidate order. Source metadata is never edited.
        revised['items'].sort(key=lambda item: assigned[item['page_id']]['decision'] != 'distinct_event')
        for item in revised['items']:
            item['event_key'] = assigned[item['page_id']]['event_key']
        self.event_review = json.loads(pack(review))
        self.reviewed_answer_hash = digest(pack(revised))
        (self.out / 'event_review_result.json').write_text(pack(review), encoding='utf8')
        normalization = {'schema_version': 'sector-event-review-normalization-v1',
            'review_input_hash': payload['review_input_hash'], 'parsed_model_output_sha256': digest(pack(original_review)),
            'canonical_result_sha256': digest(pack(review)), 'conversions': conversions,
            'semantic_changes_performed': False}
        raw_response = self.out / 'event_review_raw.txt'
        if raw_response.is_file():
            normalization['raw_model_response_sha256'] = digest(raw_response.read_bytes())
        (self.out / 'event_review_normalization.json').write_text(pack(normalization), encoding='utf8')
        return revised

    def publish(self, answer):
        if self.reviewed_answer_hash is None or self.reviewed_answer_hash != digest(pack(answer)):
            raise ValueError('日报候选尚未经过独立DeepSeek事件语义复核，不能发稿')
        if (not isinstance(answer, dict) or set(answer) != {'schema_version', 'scope_hash', 'headline', 'overview', 'items'}
                or answer['schema_version'] != 'sector-online-answer-v1' or answer['scope_hash'] != self.scope_hash
                or not isinstance(answer['items'], list) or len(answer['items']) > 18
                or any(not isinstance(answer.get(key), str) or not 1 <= len(answer[key].strip()) <= 500 for key in ('headline', 'overview'))
                or not any(call['tool'] == 'get_sector_scope' and call['result'] for call in self.calls)):
            raise ValueError('在线日报输出契约或范围不一致')
        selected = []
        for item in answer['items']:
            if (not isinstance(item, dict) or set(item) != {'page_id', 'summary', 'category', 'event_key', 'publication_option_id', 'quote_id'}
                    or not isinstance(item['summary'], str) or not 1 <= len(item['summary'].strip()) <= 400
                    or item['category'] not in {'policy', 'industry', 'company', 'other'}
                    or not isinstance(item['event_key'], str) or not 1 <= len(item['event_key'].strip()) <= 120):
                raise ValueError('在线日报条目结构不合法')
            page = self.pages.get(item['page_id']); quote = self.quotes.get(item['quote_id'])
            option = next((row for row in page['publication_options'] if row['option_id'] == item['publication_option_id'] and row['eligible']), None) if page else None
            if not page or not quote or quote['page_id'] != item['page_id'] or not option:
                raise ValueError('在线日报必须绑定实际读取并恢复过的原文及可核当日发布字段')
            if page['manifest']['publication'] != option['publication']:
                raise ValueError('发布时间候选有歧义或与冻结页头不一致')
            check_obvious_modality_upgrade(item['summary'], page['manifest']['body'])
            page['manifest']['machine_category'] = item['category']
            selected.append((item, page, quote))
        prior_items = [item for section in (self.prior or {}).get('sections', []) for item in section['items']]
        checked_urls = {item['source_url'] for item in prior_items}
        checked_events = {prior_event_key(item) for item in prior_items}
        new_selected, omissions = [], []
        for item, page, quote in selected:
            if (page['manifest']['url'] in checked_urls or item['event_key'] in checked_events
                    or len(prior_items) + len(new_selected) >= 24):
                omissions.append({'page_id': item['page_id'], 'reason': 'same_source_or_proposed_event_or_display_cap'})
                continue
            checked_urls.add(page['manifest']['url']); checked_events.add(item['event_key'])
            new_selected.append((item, page, quote))
        if not new_selected:
            return {'status': 'no_new_material', 'run_id': (self.prior or {}).get('run_id'),
                'brief_id': (self.prior or {}).get('brief_id'), 'coverage': {**self.coverage(),
                    'new_story_count': 0, 'retained_previous_brief': self.prior is not None,
                    'inherited_story_count': len(prior_items), 'published_story_count': len(prior_items)}, 'omissions': omissions}
        selected = new_selected
        generic = 'news_profile' in self.scope
        manifest = {'schema_version': GENERIC_MACHINE_VERSION if generic else MACHINE_VERSION, 'sector_id': self.scope['sector_id'], 'day': self.scope['day'],
            'created_at': datetime.now(CN).isoformat(), 'review_reason': '独立DeepSeek Harness在线搜索、读取及机器日期/短引检查；不冒称Codex或人工复核。',
            'carry_forward_run_ids': self.scope.get('carry_forward_run_ids', []),
            'searches': [{key: val for key, val in row.items() if key != 'public'} for row in self.searches.values()],
            'pages': [value['manifest'] for value in self.pages.values()], 'failures': self.failures}
        if generic:
            manifest['profile'] = self.scope['news_profile']
        self.notify('publishing')
        imported = SectorNewsWebImport(self.root, self.collector).import_manifest(manifest)
        run_id = imported['run']['run_id']; by_url = {doc['url']: doc for doc in imported['documents']}
        items, events, inherited, seen_urls, seen_events = [], {}, {}, set(), set()
        for section in (self.prior or {}).get('sections', []):
            for prior_item in section['items']:
                anchor = prior_item['quotes'][0]; doc_id = anchor['document_id']
                if not any(doc['document_id'] == doc_id for doc in imported['documents']):
                    raise ValueError('旧稿选中材料没有完整继承到新运行')
                event = prior_event_key(prior_item)
                items.append({'document_id': doc_id, 'summary': prior_item['summary'], 'short_quote': {'start': anchor['start'], 'end': anchor['end']}})
                events[doc_id] = event; seen_urls.add(prior_item['source_url']); seen_events.add(event)
                inherited[doc_id] = {'brief_id': self.prior['brief_id'], 'brief_hash': self.prior['hash'], 'original_reviewer': self.prior.get('reviewer')}
        for item, page, quote in selected:
            url = page['manifest']['url']; doc = by_url[url]
            if url in seen_urls or item['event_key'] in seen_events or len(items) >= 24:
                omissions.append({'page_id': item['page_id'], 'reason': 'same_source_or_proposed_event_or_display_cap'})
                continue
            seen_urls.add(url); seen_events.add(item['event_key'])
            items.append({'document_id': doc['document_id'], 'summary': item['summary'], 'short_quote': {'start': quote['start'], 'end': quote['end']}})
            events[doc['document_id']] = item['event_key']
        if not items:
            return {'status': 'no_eligible_material', 'run_id': run_id, 'brief_id': None, 'coverage': self.coverage(), 'omissions': omissions}
        overview = answer['overview']
        brief = SectorNewsBrief(self.root, self.collector).publish_machine(run_id, self.scope['day'], items,
            answer['headline'] or profile_title(self.scope.get('news_profile') or {'sector_id': 'semiconductor', 'etf_tickers': ['159995.SZ']}),
            overview, events, inherited, semantic_event_review=self.event_review)
        return {'status': 'completed', 'run_id': run_id, 'brief_id': brief['brief_id'], 'coverage': {**self.coverage(),
            'inherited_story_count': len(inherited), 'published_story_count': len(items), 'new_story_count': len(items) - len(inherited),
            'event_dedup_method': 'separate_deepseek_subject_action_period_stage_review_not_independently_validated',
            'event_review_result_sha256': digest(pack(self.event_review))}, 'omissions': omissions}


def create_online_server(session, port=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def send(self, value, status=200):
            raw = pack(value).encode('utf8')
            self.send_response(status); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)
        def do_GET(self):
            if self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}' or self.path != '/health':
                self.send({'error': 'Unknown online route'}, 404); return
            self.send({'session_id': session.session_id, 'scope_hash': session.scope_hash, 'source_read_only': True, 'model_has_publish_tool': False})
        def do_POST(self):
            try:
                if (self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}' or self.headers.get('Transfer-Encoding')
                        or self.headers.get('Content-Type') != 'application/json'):
                    raise ValueError()
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 4000:
                    raise ValueError()
                self.connection.settimeout(10)
                self.send(session.call(self.path[1:], json.loads(self.rfile.read(length))))
            except Exception:
                self.send({'error': 'Online scoped tool request rejected'}, 400)
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    return server
