"""Bounded public reads. No credentials, redirects, retries or paid endpoints.

Provider text is evidence to review, never a sentiment label. The returned
response entities are retained privately so normalization can be replayed.
"""
from base64 import b64decode, b64encode
from datetime import datetime, timezone
from hashlib import sha256
import ipaddress
import json
from pathlib import Path
import re
import socket
import time
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlsplit

from backend.adapters.opencli_sources import OPENCLI_PLATFORMS, collect_platform, platform_parameter, read_original
from backend.subscriptions.feeds import _PinnedHTTPS, plain, parse_feed

VERSION = 'public-discussion-v1'
PROVIDERS = {
    'reddit': {'label': 'Reddit · Arctic Shift', 'parameter': '子论坛（英文）', 'default': 'stocks',
               'note': '最新10篇与首篇最多5条评论；归档热度可能延迟，无完整覆盖保证。'},
    'hackernews': {'label': 'Hacker News', 'parameter': '', 'default': '',
                   'note': '最新3篇及每篇首条可得回复；链接帖标题不等于外链正文。'},
    'v2ex': {'label': 'V2EX 中文社区', 'parameter': '', 'default': '',
             'note': '最新主题前10篇；用于研究，非金融投资者代表样本。'},
    'polymarket': {'label': 'Polymarket 市场背景', 'parameter': '', 'default': '',
                   'note': '最多10个未关闭市场；仅作背景保存，不进入作者立场或情绪分母。'},
    'rsshub': {'label': 'RSSHub · GitHub 讨论订阅', 'parameter': '仓库（owner/repo）', 'default': 'DIYgod/RSSHub',
               'note': '公开实例的讨论RSS前10条；摘要不是完整帖子。新闻订阅仍使用已有RSS入口。'},
}
PROVIDERS.update({key: {'label': row['label'], 'parameter': row['parameter_label'],
                        'default': row['default_parameter'], 'note': row['note']} for key, row in OPENCLI_PLATFORMS.items()})
HOSTS = {'arctic-shift.photon-reddit.com', 'hacker-news.firebaseio.com',
         'www.v2ex.com', 'gamma-api.polymarket.com', 'rsshub.app'}
MAX_BYTES = 2_000_000


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(raw):
    return sha256(raw).hexdigest()


def plan(provider, parameter=''):
    if provider not in PROVIDERS or not isinstance(parameter, str):
        raise ValueError('未知公开来源')
    if provider in OPENCLI_PLATFORMS:
        query, group = platform_parameter(provider, parameter or PROVIDERS[provider]['default'])
        return {'provider': provider, 'parameter': f'{group}:{query}' if group else query,
                'url': None, 'adapter_version': VERSION, 'request_budget': 5, 'deadline_seconds': 150,
                'coverage': 'bounded_latest_prefix_not_complete_panel'}
    parameter = parameter.strip()
    if provider == 'reddit':
        parameter = parameter or PROVIDERS[provider]['default']
        if not re.fullmatch(r'[A-Za-z0-9_]{2,40}', parameter):
            raise ValueError('请输入子论坛英文名称，不含链接')
        url = 'https://arctic-shift.photon-reddit.com/api/posts/search?' + urlencode({'subreddit': parameter, 'limit': 10, 'sort': 'desc'})
    elif provider == 'rsshub':
        parameter = parameter or PROVIDERS[provider]['default']
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,50}/[A-Za-z0-9_.-]{1,100}', parameter) or '..' in parameter:
            raise ValueError('仓库格式应为 owner/repo')
        url = 'https://rsshub.app/github/issue/' + parameter
    else:
        if parameter:
            raise ValueError('此来源不接受额外地址或参数')
        url = {'hackernews': 'https://hacker-news.firebaseio.com/v0/newstories.json',
               'v2ex': 'https://www.v2ex.com/api/topics/latest.json',
               'polymarket': 'https://gamma-api.polymarket.com/markets/keyset?closed=false&limit=10'}[provider]
    return {'provider': provider, 'parameter': parameter, 'url': url, 'adapter_version': VERSION,
            'request_budget': 7, 'deadline_seconds': 30, 'coverage': 'bounded_latest_prefix_not_complete_panel'}


class ReadFailure(Exception):
    def __init__(self, code, status=None):
        self.code, self.status = code, status
        super().__init__(code)


def fetch(url, deadline):
    p = urlsplit(url)
    if p.scheme != 'https' or p.hostname not in HOSTS or p.port not in (None, 443) or p.username or p.password or p.fragment:
        raise ReadFailure('destination_rejected')
    if time.monotonic() >= deadline:
        raise ReadFailure('deadline_exceeded')
    addresses = {x[4][0] for x in socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)}
    if not addresses or any(not ipaddress.ip_address(x).is_global for x in addresses):
        raise ReadFailure('non_public_address')
    conn = _PinnedHTTPS(p.hostname, sorted(addresses)[0], max(.1, min(8, deadline-time.monotonic())))
    try:
        conn.request('GET', p.path + ('?' + p.query if p.query else ''), headers={
            'User-Agent': 'NarrativeRadar-PublicResearch/1.0', 'Accept': 'application/json, application/rss+xml, application/atom+xml',
            'Accept-Encoding': 'identity'})
        response = conn.getresponse()
        if response.status != 200:
            raise ReadFailure({401: 'auth_required', 403: 'access_denied', 429: 'rate_limited'}.get(
                response.status, 'redirect_stopped' if 300 <= response.status < 400 else 'http_error'), response.status)
        if response.getheader('Content-Encoding', 'identity').lower() not in ('', 'identity'):
            raise ReadFailure('unsupported_encoding', 200)
        chunks, count = [], 0
        while True:
            if time.monotonic() >= deadline:
                raise ReadFailure('deadline_exceeded', 200)
            if conn.sock:
                conn.sock.settimeout(max(.1, min(8, deadline-time.monotonic())))
            chunk = response.read1(min(65536, MAX_BYTES + 1-count))
            if not chunk:
                return b''.join(chunks)
            count += len(chunk)
            if count > MAX_BYTES:
                raise ReadFailure('response_too_large', 200)
            chunks.append(chunk)
    finally:
        conn.close()


def timestamp(value):
    try:
        if isinstance(value, str):
            d = datetime.fromisoformat(value.replace('Z', '+00:00'))
            return d.astimezone(timezone.utc).isoformat() if d.tzinfo else None
        if type(value) in (int, float) and value > 0:
            return datetime.fromtimestamp(value, timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def identifier(value, reddit=False):
    s = str(value)
    return s if re.fullmatch(r'[a-z0-9]{1,16}' if reddit else r'[1-9][0-9]{0,19}', s) else None


def parse(provider, kind, raw, captured_at, url):
    """Reproducible projection from an exact saved response, including omissions."""
    docs, markets = [], []
    def invalid_constant(value):
        raise ValueError('non_finite_json')
    data = None if provider == 'rsshub' else json.loads(raw, parse_constant=invalid_constant)
    if provider in OPENCLI_PLATFORMS:
        return _parse_opencli(provider, kind, data), markets, data
    def add(pid, title, body, published, author=None, link=None, complete=False, body_kind='provider_text', parent=None, engagement=None):
        if not pid or not isinstance(body, str) or not body.strip() or body in ('[deleted]', '[removed]') or len(body) > 100000:
            return
        title = title[:500] if isinstance(title, str) else ''
        author = author if isinstance(author, str) and 0 < len(author) <= 100 and author not in ('[deleted]', '[removed]') else None
        docs.append({'doc_id': provider + ':' + pid, 'source_identity': pid, 'platform': provider,
            'source_name': PROVIDERS[provider]['label'], 'source_kind': body_kind, 'title': title or body[:80],
            'body': body, 'body_hash': digest(body.encode()), 'body_complete': complete,
            'url': link, 'published_at': timestamp(published), 'captured_at': captured_at,
            'published_at_reported': published, 'publication_basis': 'provider_reported',
            'author': author, 'parent_id': parent, 'engagement': engagement or {},
            'raw_sha256': digest(raw), 'raw_kind': kind, 'quote_eligible': False, 'metric_eligible': False,
            'market_denominator_eligible': False,
            'verified_provider_identity': {'status': 'raw_provider_fields_recovered',
                'account_key': provider + ':' + author if author else None,
                'references': [], 'independent_origin_verified': False}})
    if provider == 'reddit':
        if not isinstance(data, dict) or not isinstance(data.get('data'), list):
            raise ValueError('reddit_schema')
        for r in data['data'][:10 if kind == 'posts' else 5]:
            pid = identifier(r.get('id'), True)
            if not pid:
                continue
            text = r.get('selftext') if kind == 'posts' else r.get('body')
            if kind == 'posts' and not text and isinstance(r.get('title'), str):
                add('post:' + pid, r['title'], r['title'], r.get('created_utc'), r.get('author'), 'https://www.reddit.com/comments/' + pid, body_kind='title_only')
            else:
                parent = r.get('link_id')
                root = parent.removeprefix('t3_') if isinstance(parent, str) else None
                link = 'https://www.reddit.com/comments/' + pid if kind == 'posts' else ('https://www.reddit.com/comments/' + root + '/comment/' + pid if identifier(root, True) else None)
                add(('post:' if kind == 'posts' else 'comment:') + pid, r.get('title'), text, r.get('created_utc'), r.get('author'), link,
                    body_kind='archive_post_text' if kind == 'posts' else 'archive_comment_text', parent=r.get('parent_id'),
                    engagement={k: r.get(k) if type(r.get(k)) is int else None for k in ('score', 'num_comments')})
    elif provider == 'hackernews':
        if kind == 'listing':
            if not isinstance(data, list) or not all(type(x) is int and x > 0 for x in data):
                raise ValueError('hn_listing_schema')
        elif data is None:
            pass
        elif not isinstance(data, dict) or not identifier(data.get('id')):
            raise ValueError('hn_item_schema')
        elif not data.get('deleted') and not data.get('dead') and data.get('type') in ('story', 'comment'):
            pid = str(data['id']); body = plain(data['text']) if isinstance(data.get('text'), str) else None
            add(pid, plain(data.get('title', '')), body or plain(data.get('title', '')), data.get('time'), data.get('by'),
                'https://news.ycombinator.com/item?id=' + pid, complete=bool(body),
                body_kind='provider_html_text' if body else 'title_only', parent=data.get('parent'))
    elif provider == 'v2ex':
        if not isinstance(data, list):
            raise ValueError('v2ex_schema')
        for r in data[:10]:
            pid = identifier(r.get('id'))
            add(pid, r.get('title'), r.get('content'), r.get('created'), (r.get('member') or {}).get('username'),
                'https://www.v2ex.com/t/' + pid if pid else None, body_kind='provider_post_text')
    elif provider == 'polymarket':
        rows = data.get('data', data.get('markets')) if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ValueError('polymarket_schema')
        for r in rows[:10]:
            if not isinstance(r, dict) or not isinstance(r.get('question'), str):
                raise ValueError('polymarket_market_schema')
            markets.append({k: r.get(k) for k in ('id', 'question', 'slug', 'outcomes', 'outcomePrices', 'volume', 'liquidity', 'closed', 'updatedAt')})
    elif provider == 'rsshub':
        rows, _ = parse_feed(raw, url)
        for r in rows[:10]:
            add(digest(str(r['provider_id']).encode())[:24], r['title'], r['body'] or r['title'], r['published_at'],
                link=r['url'], body_kind=r['body_kind'])
    return docs, markets, data


def _parse_opencli(provider, kind, data):
    if (kind != 'opencli_bundle' or not isinstance(data, dict) or data.get('schema') != 'opencli-public-capture-v1'
            or data.get('provider') != provider or not isinstance(data.get('records'), list)
            or not isinstance(data.get('cli_receipts'), list) or not isinstance(data.get('originals'), dict)
            or len(data['records']) > 30 or len(data['cli_receipts']) > 5):
        raise ValueError('opencli_bundle_schema')
    originals = {name: digest(b64decode(raw, validate=True)) for name, raw in data['originals'].items()}
    for receipt in data['cli_receipts']:
        for file_key, sha_key in (('private_response_file', 'response_sha256'), ('markdown_file', 'markdown_sha256')):
            if receipt.get(file_key) and originals.get(receipt[file_key]) != receipt[sha_key]:
                raise ValueError('opencli_bundle_original')
    docs = []
    for row in data['records']:
        if digest(row['body'].encode()) != row['body_hash'] or row['raw_sha256'] not in originals.values():
            raise ValueError('opencli_bundle_body')
        if not row['body'].strip():
            continue
        docs.append({k: v for k, v in row.items() if k not in {'id', 'private_response_file', 'markdown_file'}} |
                    {'doc_id': row['id'], 'source_identity': row['id'], 'platform': OPENCLI_PLATFORMS[provider]['platform'],
                     'author': row['publisher_reported'], 'body_complete': False, 'metric_eligible': False,
                     'research_denominator_eligible': False, 'raw_kind': kind})
    return docs


def _capture_opencli(spec, directory, runner):
    started = now()
    provider = spec['provider']
    query, group = platform_parameter(provider, spec['parameter'])
    documents, responses, failures = [], [], []
    try:
        value = collect_platform(provider, [query] if query else [], directory, group_id=group, runner=runner)
        receipts = value['requests']
        codes = dict.fromkeys(row['status'] for row in value['channel_receipts'] if row['status'] not in {'ok', 'verified_empty'})
        failures.extend({'code': code, 'http_status': None} for code in codes)
        originals = {}
        for receipt in receipts:
            for file_key, sha_key in (('private_response_file', 'response_sha256'), ('markdown_file', 'markdown_sha256')):
                if name := receipt.get(file_key):
                    originals[name] = b64encode(read_original(directory, name, receipt[sha_key])).decode('ascii')
        raw = json.dumps({'schema': 'opencli-public-capture-v1', 'provider': provider, 'parameter': spec['parameter'],
                          'records': value['records'], 'cli_receipts': receipts, 'originals': originals},
                         ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        if len(raw) > MAX_BYTES:
            raise ReadFailure('response_too_large')
        captured = now()
        documents, _, _ = parse(provider, 'opencli_bundle', raw, captured, None)
        responses.append({'url': None, 'kind': 'opencli_bundle', 'requested_at': started, 'captured_at': captured,
                          'http_status': None, 'sha256': digest(raw), 'raw': raw})
    except (ReadFailure, ValueError, KeyError, TypeError, OSError) as exc:
        failures.append({'code': exc.code if isinstance(exc, ReadFailure) else 'schema_error', 'http_status': None})
    return {'plan': spec, 'started_at': started, 'finished_at': now(),
            'status': 'partial' if failures and documents else 'failed' if failures else 'completed',
            'responses': responses, 'documents': documents, 'markets': [], 'failures': failures,
            'model_calls': 0, 'paid_api_calls': 0, 'full_coverage': False}


def capture(provider, parameter='', reader=fetch, *, opencli_runner=None, private_dir=None):
    spec = plan(provider, parameter)
    if provider in OPENCLI_PLATFORMS:
        if private_dir is not None:
            return _capture_opencli(spec, Path(private_dir), opencli_runner)
        with TemporaryDirectory(prefix='opencli-public-') as folder:
            return _capture_opencli(spec, Path(folder), opencli_runner)
    responses, documents, markets, failures = [], [], [], []
    deadline = time.monotonic() + spec['deadline_seconds']
    def read(url, kind):
        if len(responses) >= spec['request_budget']:
            raise ReadFailure('request_budget')
        row = {'url': url, 'kind': kind, 'requested_at': now(), 'http_status': None}
        responses.append(row)
        raw = reader(url, deadline)
        if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
            raise ReadFailure('response_too_large')
        row.update(raw=raw, captured_at=now(), http_status=200, sha256=digest(raw))
        docs, ms, data = parse(provider, kind, raw, row['captured_at'], url)
        documents.extend(docs); markets.extend(ms)
        return data
    try:
        data = read(spec['url'], 'posts' if provider == 'reddit' else 'listing')
        if provider == 'reddit' and data['data']:
            pid = identifier(data['data'][0].get('id'), True)
            if pid:
                read('https://arctic-shift.photon-reddit.com/api/comments/search?' + urlencode({'link_id': pid, 'limit': 5}), 'comments')
        if provider == 'hackernews':
            for pid in data[:3]:
                item = read(f'https://hacker-news.firebaseio.com/v0/item/{pid}.json', 'item')
                kids = item.get('kids') if isinstance(item, dict) else None
                if isinstance(kids, list) and kids and type(kids[0]) is int and kids[0] > 0:
                    read(f'https://hacker-news.firebaseio.com/v0/item/{kids[0]}.json', 'comment')
    except Exception as exc:
        reason = getattr(exc, 'reason', exc)
        code = exc.code if isinstance(exc, ReadFailure) else 'network_permission_denied' if isinstance(reason, PermissionError) else 'dns_error' if isinstance(reason, socket.gaierror) else 'timeout' if isinstance(reason, TimeoutError) else 'schema_error' if isinstance(exc, (ValueError, KeyError, TypeError, AttributeError)) else 'transport_error'
        failures.append({'code': code, 'http_status': getattr(exc, 'status', None), 'error_type': type(reason).__name__})
        if responses and responses[-1]['http_status'] is None:
            responses[-1]['http_status'] = getattr(exc, 'status', None)
    return {'plan': spec, 'started_at': responses[0]['requested_at'], 'finished_at': now(),
            'status': 'partial' if failures and (documents or markets) else 'failed' if failures else 'completed',
            'responses': responses, 'documents': documents, 'markets': markets, 'failures': failures,
            'model_calls': 0, 'paid_api_calls': 0, 'full_coverage': False}
