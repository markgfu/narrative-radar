"""Single-request current front-end holdings route, news-query seeds only.

Separate from ETFProfile's frozen v14 cache/parser contract. The public fund
page's current JS uses this route with a normal cache-buster and Referer; no
login, challenge handling, proxy switching or retry is implemented.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import re
import threading
import time
import urllib.error
import urllib.request
from uuid import uuid4

from backend.adapters.etf_profile import normalize_holdings

CN = timezone(timedelta(hours=8))
VERSION = 'etf-news-holdings-front-end-v1'
MAX_BYTES = 2_000_000
FRONTEND_CONTRACT = {
    'source_url': 'https://j5.dfcfw.com/sc/js/web/f10_min_20250219.js',
    'source_sha256': '250d07de358a7b0fc3aba358b0dab916f2ad13bc16ddc023f834fb3d66b6d737',
    'observed_at': '2026-10-19T13:40:36.968317+08:00',
    'function': 'LoadStockPos',
    'route': 'FundArchivesDatas.aspx?type=jjcc&code={code}&topline={topline}&year={year}&month={month}&rt=Math.random()',
    'reference': 'AKShare fund_portfolio_em._get_fund_archives_data; host-owned bounded parser, upstream code not executed',
}
_LOCK = threading.RLock()


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _time(value):
    at = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(at, datetime) or at.tzinfo is None:
        raise ValueError('Holding acquisition requires an aware clock')
    return at.astimezone(CN)


def _symbol(symbol):
    if not isinstance(symbol, str) or not re.fullmatch(r'(?:5\d{5}\.SH|1\d{5}\.SZ)', symbol):
        raise ValueError('Exchange-qualified ETF required')
    return symbol


def _route(symbol, url):
    match = re.fullmatch(r'https://fundf10\.eastmoney\.com/FundArchivesDatas\.aspx\?type=jjcc&code='
                         + re.escape(symbol[:6]) + r'&topline=100&year=(\d{4})&month=&rt=0\.\d{1,17}', url)
    if not match:
        raise ValueError('Observed bounded front-end holding route required')
    return match


def normalize(raw, symbol, receipt):
    symbol = _symbol(symbol)
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES or not raw:
        raise ValueError('Bounded original holdings response required')
    if not isinstance(receipt, dict) or receipt.get('status') != 200 or sha256(raw).hexdigest() != receipt.get('sha256'):
        raise ValueError('Holdings original receipt/hash mismatch')
    match = _route(symbol, receipt.get('url', ''))
    acquired = _time(receipt['captured_at'])
    if match.group(1) != str(acquired.year):
        raise ValueError('Holdings query year does not match actual capture year')
    # Reuse the old HTML table algorithm under its original URL grammar; the
    # old cache is never touched. All public/source metadata below retains the
    # ACTUAL v1 URL, not the parser-only canonical URL.
    parser_url = receipt['url'].split('&rt=', 1)[0]
    part = normalize_holdings(raw, symbol, parser_url, acquired.isoformat(), receipt['sha256'])
    rows = [{**row, 'source_url': receipt['url']} for row in part['rows']]
    for row in rows:
        if isinstance(row['weight_pct_nav'], bool):
            raise ValueError('Invalid holdings weight')
    rows.sort(key=lambda row: (-row['weight_pct_nav'], row['code']))
    if sum(row['weight_pct_nav'] for row in rows) > 101:
        raise ValueError('Holdings NAV weights exceed their declared denominator')
    return {'schema_version': VERSION, 'symbol': symbol,
            'status': 'third_party_disclosure' if rows else 'unavailable',
            'report_period_end': part['latest_returned_period'], 'all_returned_periods': part['all_returned_periods'],
            'published_at': None, 'acquired_at': acquired.isoformat(), 'available_at': acquired.isoformat(),
            'source_url': receipt['url'], 'source_sha256': receipt['sha256'],
            'source_kind': 'third_party_reported_fund_holdings', 'provider': 'eastmoney_public_fund_archive',
            'source_label': '第三方基金档案转述持仓（公告时间未知，非实时）', 'non_official': True,
            'current_daily_portfolio': False, 'economic_exposure_verified': False,
            'latest_ever_disclosure_verified': False, 'usage': 'news_query_seed_only',
            'parser_contract': 'existing_v14_html_algorithm_actual_url_restored',
            'frontend_contract': dict(FRONTEND_CONTRACT), 'rows': rows, 'rejected': part['rejected'],
            'source_requests': 0, 'model_calls': 0}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class ETFNewsHoldings:
    def __init__(self, root, *, clock=None, transport=None):
        self.root = Path(root).resolve()
        self.private = self.root / '.private-social/etf-news-holdings-v1'
        self.clock = clock or (lambda: datetime.now(CN))
        self.transport = transport

    def _now(self):
        return _time(self.clock()).isoformat()

    def _write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
        temporary.write_text(pack(value), encoding='utf8')
        temporary.replace(path)

    def _freeze_raw_receipt(self, raw, receipt):
        if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
            raise ValueError('Bounded original response bytes required')
        digest = sha256(raw).hexdigest()
        path = self.private / 'raw' / (digest + '.bin')
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.read_bytes() != raw:
            raise ValueError('Immutable holdings original changed')
        if not path.exists():
            path.write_bytes(raw)
        receipt_hash = sha256(pack(receipt).encode('utf8')).hexdigest()
        receipt_path = self.private / 'receipts' / (receipt_hash + '.json')
        if receipt_path.is_file() and receipt_path.read_text(encoding='utf8') != pack(receipt):
            raise ValueError('Immutable holdings receipt changed')
        if not receipt_path.is_file():
            self._write(receipt_path, receipt)
        return receipt_hash

    def _store(self, symbol, raw, receipt):
        receipt_hash = self._freeze_raw_receipt(raw, receipt)
        value = normalize(raw, symbol, receipt)
        self._write(self.private / (symbol + '.json'), {'schema_version': VERSION, 'symbol': symbol,
                    'state': 'completed', 'receipt_hash': receipt_hash, 'receipt': receipt, 'value': value})
        return value

    def _attempt(self, symbol, value):
        digest = sha256(pack(value).encode('utf8')).hexdigest()
        version = self.private / 'attempts' / symbol / (digest + '.json')
        if not version.is_file():
            self._write(version, value)
        self._write(self.private / (symbol + '.attempt.json'), value)

    def import_probe(self, symbol, raw, receipt):
        """Host-only receipt import, no path/HTTP surface and no further request."""
        symbol = _symbol(symbol)
        if _time(receipt['captured_at']) > _time(self._now()):
            raise ValueError('Future holdings receipt cannot be imported')
        headers = receipt.get('headers') or {}
        if headers.get('Referer') != f'https://fundf10.eastmoney.com/ccmx_{symbol[:6]}.html' or headers.get('X-Requested-With') != 'XMLHttpRequest':
            raise ValueError('Observed public front-end headers required')
        with _LOCK:
            return self._store(symbol, raw, receipt)

    def snapshot(self, symbol, refresh=False):
        symbol = _symbol(symbol)
        if type(refresh) is not bool:
            raise ValueError('Explicit holdings refresh must be boolean')
        path = self.private / (symbol + '.json')
        with _LOCK:
            old = None
            attempt_path = self.private / (symbol + '.attempt.json')
            attempt = json.loads(attempt_path.read_text(encoding='utf8')) if attempt_path.is_file() else None
            if path.is_file():
                if path.stat().st_size > 4_000_000:
                    raise ValueError('Holdings snapshot exceeds read bound')
                old = json.loads(path.read_text(encoding='utf8'))
                if old.get('schema_version') != VERSION or old.get('symbol') != symbol:
                    raise ValueError('Holdings cache identity changed')
            if not refresh:
                if not old or old.get('state') != 'completed':
                    return {'symbol': symbol, 'status': 'unavailable', 'rows': [], 'source_requests': 0, 'model_calls': 0,
                            'attempt_state': (attempt or old or {}).get('state', 'not_attempted'),
                            'error': (attempt or old or {}).get('error'), 'http_status': (attempt or old or {}).get('http_status')}
                receipt = old['receipt']; receipt_hash = sha256(pack(receipt).encode('utf8')).hexdigest()
                if old.get('receipt_hash') != receipt_hash:
                    raise ValueError('Holdings receipt identity changed')
                frozen = self.private / 'receipts' / (receipt_hash + '.json')
                if frozen.read_text(encoding='utf8') != pack(receipt):
                    raise ValueError('Holdings receipt changed')
                digest = receipt.get('sha256', '')
                if not re.fullmatch(r'[a-f0-9]{64}', digest):
                    raise ValueError('Holdings raw identity changed')
                raw_path = self.private / 'raw' / (digest + '.bin')
                if raw_path.stat().st_size > MAX_BYTES:
                    raise ValueError('Holdings raw exceeds read bound')
                result = normalize(raw_path.read_bytes(), symbol, receipt)
                if result != old.get('value') or _time(result['available_at']) > _time(self._now()):
                    raise ValueError('Holdings normalized fields or time changed')
                return {**result, 'attempt_state': (attempt or {}).get('state', 'completed')}
            # Persist reservation first; interrupted/failed calls are never
            # repeated on a read. Only another explicit refresh can try again.
            started = self._now()
            url = (f'https://fundf10.eastmoney.com/FundArchivesDatas.aspx?type=jjcc&code={symbol[:6]}'
                   f'&topline=100&year={_time(started).year}&month=&rt={random.random():.16f}')
            headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36',
                       'Accept': '*/*', 'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
                       'Referer': f'https://fundf10.eastmoney.com/ccmx_{symbol[:6]}.html', 'X-Requested-With': 'XMLHttpRequest'}
            reserved = {'schema_version': VERSION, 'symbol': symbol, 'state': 'started', 'url': url, 'started_at': started}
            self._attempt(symbol, reserved)
            receipt = {'url': url, 'headers': headers, 'started_at': started, 'status': None}
            raw = None
            try:
                if self.transport:
                    raw = self.transport(url, MAX_BYTES, headers)
                    receipt['status'] = 200
                else:
                    timer = time.monotonic()
                    with urllib.request.build_opener(_NoRedirect()).open(urllib.request.Request(url, headers=headers), timeout=12) as response:
                        chunks, total = [], 0
                        while True:
                            chunk = response.read(65536)
                            if not chunk:
                                break
                            total += len(chunk)
                            if total > MAX_BYTES or time.monotonic() - timer > 18:
                                raise ValueError('Holdings response exceeded bound')
                            chunks.append(chunk)
                        raw, receipt['status'] = b''.join(chunks), response.status
                if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
                    raise ValueError('Bounded holdings bytes required')
                receipt.update(captured_at=self._now(), sha256=sha256(raw).hexdigest(), bytes=len(raw))
                value = self._store(symbol, raw, receipt)
                self._attempt(symbol, {**reserved, 'state': 'completed', 'receipt_hash': sha256(pack(receipt).encode('utf8')).hexdigest(), 'finished_at': self._now()})
                return {**value, 'source_requests': 1}
            except Exception as exc:
                if isinstance(exc, urllib.error.HTTPError):
                    receipt['status'] = exc.code
                    try:
                        raw = exc.read(MAX_BYTES + 1)
                    except Exception:
                        raw = None
                if isinstance(raw, bytes) and len(raw) <= MAX_BYTES:
                    receipt.update(captured_at=receipt.get('captured_at') or self._now(), sha256=sha256(raw).hexdigest(), bytes=len(raw))
                    self._freeze_raw_receipt(raw, receipt)
                self._attempt(symbol, {**reserved, 'state': 'failed', 'error': type(exc).__name__,
                                       'http_status': receipt.get('status'), 'finished_at': self._now(), 'receipt': receipt})
                return {'symbol': symbol, 'status': 'unavailable', 'rows': [], 'source_requests': 1, 'model_calls': 0,
                        'attempt_state': 'failed', 'error': type(exc).__name__, 'http_status': receipt.get('status')}
