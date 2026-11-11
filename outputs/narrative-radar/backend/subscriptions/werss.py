"""Explicit, single-user connector to a locally owned WeRSS service.

Only the operator's exact 127.0.0.1:8001 service is reachable. Browser inputs
cannot supply origins, feed URLs, upstream IDs, credentials or request paths.
Opening the UI/state never connects, authenticates or changes the database.
"""
from copy import deepcopy
import base64
from hashlib import sha256
import http.client
import json
from pathlib import Path
import re
import secrets
import socket
import struct
import threading
import time
import unicodedata
from urllib.parse import quote, urlencode
import uuid

from .feeds import MAX_BYTES, parse_feed, plain
from .store import pack, short_text

ORIGIN = 'http://127.0.0.1:8001'
API = '/api/v1/wx'
TTL = 15 * 60
MAX_JSON = 512_000
MAX_IMAGE = 512_000
TIMEOUT = 6
_FIELDS = {'enabled', 'origin', 'username', 'password', 'bearer_token'}
_WARNING = '添加会在你自己的 WeRSS 服务登记公众号；新公众号可能触发该服务已有的历史文章采集。本平台此步只登记订阅，文章需另行手动读取。'


def _text(value, maximum=120):
    value = plain(value if isinstance(value, str) else '')
    value = ''.join(c for c in value if unicodedata.category(c) not in {'Cc', 'Cf', 'Cs'})
    value = re.sub(r'https?://\S+', '链接已省略', value)
    return value.strip()[:maximum]


def _options(tags, use_brief, use_narrative):
    if not isinstance(tags, list) or len(tags) > 15:
        raise ValueError('标签必须是最多15个文字项')
    cleaned = []
    for tag in tags:
        tag = short_text(tag, 40)
        if plain(tag) != tag or any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs'} for c in tag):
            raise ValueError('标签请使用纯文字')
        if tag not in cleaned:
            cleaned.append(tag)
    if type(use_brief) is not bool or type(use_narrative) is not bool:
        raise ValueError('请选择简报与叙事用途')
    return cleaned


class _UpstreamError(ValueError):
    pass


class WeRSS:
    """transport, when supplied by offline tests, has the same bounded contract
    as _http(method, path, headers, body, max_bytes) -> (status, headers, bytes).
    No transport is selected by browser input.
    """
    def __init__(self, root, store, config_path=None, transport=None):
        self.root = Path(root)
        self.store = store
        self.config_path = Path(config_path) if config_path is not None else self.root / 'config' / 'werss.local.json'
        self._transport = transport or self._http
        self._lock = threading.RLock()
        self._fingerprint = None
        self._token_value = None
        self._token_until = 0
        self._searches = {}
        self._qr = None
        self._qr_until = 0
        self._connected = False
        self._wx = None

    def _config(self, require=True):
        if not self.config_path.is_file():
            raise ValueError('尚未配置本机 WeRSS 服务，请先填写 config/werss.local.json。')
        try:
            raw = self.config_path.read_bytes()
            if len(raw) > 16_000:
                raise ValueError()
            data = json.loads(raw.decode('utf-8-sig'))
            if (not isinstance(data, dict) or set(data) != _FIELDS or type(data['enabled']) is not bool
                    or data['origin'] != ORIGIN):
                raise ValueError()
            for key in ['username', 'password', 'bearer_token']:
                value = data[key]
                if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 or ord(c) == 127 for c in value):
                    raise ValueError()
            if data['bearer_token'] and (data['username'] or data['password']):
                raise ValueError()
            if bool(data['username']) != bool(data['password']):
                raise ValueError()
            if data['enabled'] and not (data['bearer_token'] or (data['username'] and data['password'])):
                raise ValueError()
        except (ValueError, UnicodeError, OSError):
            raise ValueError('WeRSS 本机配置无效：首版仅支持 http://127.0.0.1:8001，请完整填写一组服务账号密码或 Bearer Token。') from None
        fingerprint = sha256(raw).hexdigest()
        if fingerprint != self._fingerprint:
            self._fingerprint = fingerprint
            self._token_value = None
            self._token_until = 0
            self._searches.clear()
            self._qr = None
            self._connected = False
            self._wx = None
        if require and not data['enabled']:
            raise ValueError('WeRSS 尚未启用。请先启动自己的本机服务，再修改本地配置并点击“检查连接”。')
        return data

    def state(self):
        with self._lock:
            try:
                config = self._config(require=False)
            except ValueError:
                exists = self.config_path.is_file()
                return {'configured': False, 'enabled': False, 'connected': False, 'wx_authorized': None,
                        'qr_available': False, 'status': 'config_invalid' if exists else 'not_configured',
                        'message': '请先配置自己的本机 WeRSS 服务；此处不会自动登录或启动服务。'}
            return {'configured': True, 'enabled': config['enabled'], 'connected': self._connected,
                    'wx_authorized': self._wx, 'qr_available': bool(self._qr and time.monotonic() < self._qr_until),
                    'status': 'ready' if config['enabled'] else 'disabled',
                    'message': '可点击“检查连接”验证服务和公众号授权。' if config['enabled'] else '本机服务尚未启用；RSS链接与导出文件仍可使用。'}

    @staticmethod
    def _path_allowed(method, path):
        if method == 'POST':
            return path in {API + '/auth/login', API + '/mps'}
        if method != 'GET':
            return False
        if path in {API + '/auth/verify', API + '/auth/qr/status', API + '/auth/qr/code', '/static/wx_qrcode.png'}:
            return True
        return bool(re.fullmatch(re.escape(API) + r'/mps/search/(?:[A-Za-z0-9_.~%-])+\?limit=5&offset=[0-9]{1,3}', path)
                    or re.fullmatch(re.escape(API) + r'/mps/MP_WXS_[A-Za-z0-9_-]{1,100}', path)
                    or re.fullmatch(r'/feed/MP_WXS_[A-Za-z0-9_-]{1,100}\.rss\?limit=30', path))

    @staticmethod
    def _http(method, path, headers, body, max_bytes):
        connection = http.client.HTTPConnection('127.0.0.1', 8001, timeout=TIMEOUT)
        deadline = time.monotonic() + TIMEOUT
        # Socket timeouts alone restart for each header/chunk read. A slow
        # peer must not keep a user action alive by dripping header bytes.
        def abort_deadline():
            sock = connection.sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            connection.close()
        timer = threading.Timer(TIMEOUT, abort_deadline)
        timer.daemon = True
        timer.start()
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            length = response.getheader('Content-Length')
            if length is not None and (not length.isdigit() or int(length) > max_bytes):
                raise ValueError()
            result = bytearray()
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                if connection.sock is not None:
                    connection.sock.settimeout(remaining)
                block = response.read1(min(65536, max_bytes + 1 - len(result)))
                if not block:
                    break
                result.extend(block)
                if len(result) > max_bytes:
                    raise ValueError()
            return response.status, dict(response.getheaders()), bytes(result)
        finally:
            timer.cancel()
            connection.close()

    def _request(self, method, path, token=None, body=None, max_bytes=MAX_JSON, content_type='application/json'):
        if not self._path_allowed(method, path):
            raise ValueError('不支持的 WeRSS 操作')
        headers = {'Accept': 'application/json', 'Connection': 'close'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        if body is not None:
            headers['Content-Type'] = content_type
        try:
            status, response_headers, raw = self._transport(method, path, headers, body, max_bytes)
            if type(status) is not int or not isinstance(raw, bytes) or len(raw) > max_bytes or status < 200 or status >= 300:
                raise ValueError()
            return status, response_headers, raw
        except Exception:
            self._connected = False
            raise _UpstreamError('本机 WeRSS 请求未完成，请检查服务、授权或限制；未自动重试。') from None

    def _json(self, method, path, token=None, payload=None, form=None):
        body = None
        content_type = 'application/json'
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        if form is not None:
            body = urlencode(form).encode('utf-8')
            content_type = 'application/x-www-form-urlencoded'
        _, _, raw = self._request(method, path, token, body, content_type=content_type)
        try:
            data = json.loads(raw.decode('utf-8'))
            if isinstance(data, dict) and isinstance(data.get('detail'), dict):
                data = data['detail']
            if not isinstance(data, dict) or type(data.get('code')) is not int or data['code'] != 0:
                raise ValueError()
            return data.get('data')
        except (ValueError, UnicodeError):
            self._connected = False
            raise _UpstreamError('WeRSS 未确认操作成功，请检查服务授权或访问限制；未自动重试。') from None

    def _token(self, config):
        if config['bearer_token']:
            return config['bearer_token']
        if self._token_value and time.monotonic() < self._token_until:
            return self._token_value
        data = self._json('POST', API + '/auth/login', form={'username': config['username'], 'password': config['password']})
        token = data.get('access_token') if isinstance(data, dict) else None
        if not isinstance(token, str) or not token or len(token) > 8192 or any(c.isspace() or ord(c) < 32 for c in token):
            raise _UpstreamError('WeRSS 服务登录未取得有效凭据，请检查本地配置。')
        self._token_value = token
        self._token_until = time.monotonic() + 60
        return token

    def _authorized(self, config, require_wx=False):
        token = self._token(config)
        verified = self._json('GET', API + '/auth/verify', token)
        if not isinstance(verified, dict) or verified.get('is_valid') is not True:
            raise _UpstreamError('WeRSS 服务认证未通过，请检查本地配置。')
        data = self._json('GET', API + '/auth/qr/status', token)
        if not isinstance(data, dict) or type(data.get('login_status')) is not bool or type(data.get('qr_code')) is not bool:
            raise _UpstreamError('WeRSS 公众号授权状态无法确认。')
        self._connected = True
        self._wx = data['login_status']
        if require_wx and not self._wx:
            raise ValueError('服务已连接，但公众号平台尚未授权；请先主动获取二维码并完成扫码。')
        return token, data

    def check(self):
        with self._lock:
            config = self._config()
            self._authorized(config)
            return self.state() | {'status': 'connected', 'message': '服务已连接，公众号平台已授权。' if self._wx else '服务已连接；请扫码授权后搜索公众号。'}

    def _capture_qr(self, token):
        self._qr = None
        _, _, raw = self._request('GET', '/static/wx_qrcode.png', token, max_bytes=MAX_IMAGE)
        if len(raw) < 33 or not raw.startswith(b'\x89PNG\r\n\x1a\n') or raw[12:16] != b'IHDR':
            raise ValueError('WeRSS 二维码图片尚未就绪，请稍后手动检查状态。')
        width, height = struct.unpack('>II', raw[16:24])
        if not (1 <= width <= 2048 and 1 <= height <= 2048):
            raise ValueError('WeRSS 二维码图片格式不支持。')
        self._qr, self._qr_until = raw, time.monotonic() + 120

    def qr_start(self):
        with self._lock:
            config = self._config()
            token = self._token(config)
            self._qr = None
            data = self._json('GET', API + '/auth/qr/code', token)
            # Ignore returned code URLs: they must never select a proxy target.
            if not isinstance(data, dict) or type(data.get('is_exists')) is not bool:
                raise ValueError('WeRSS 二维码状态无法确认，请手动检查状态。')
            warning = None
            if data['is_exists']:
                try:
                    self._capture_qr(token)
                except ValueError:
                    warning = '二维码图片尚未取得；请稍后点击检查扫码状态。'
            return self.state() | {'status': 'qr_pending', 'message': warning or '已请求二维码；若尚未出现，请稍后手动检查扫码状态。'}

    def qr_status(self):
        with self._lock:
            config = self._config()
            token, data = self._authorized(config)
            if data['login_status']:
                self._qr = None
            elif data['qr_code']:
                try:
                    self._capture_qr(token)
                except ValueError:
                    self._qr = None
            else:
                self._qr = None
            return self.state() | {'status': 'authorized' if self._wx else 'qr_pending',
                                   'message': '公众号平台已授权，可以搜索。' if self._wx else '尚未确认扫码授权；二维码可能仍在准备或已失效，请手动检查。'}

    def qr_image(self):
        with self._lock:
            self._config()
            if not self._qr or time.monotonic() >= self._qr_until:
                raise ValueError('二维码尚未取得或已过期，请主动获取或检查扫码状态。')
            return self._qr

    @staticmethod
    def _service_key():
        return sha256(ORIGIN.encode()).hexdigest()

    def _existing(self, db, candidate_key):
        for row in db.execute('SELECT payload FROM sources'):
            source = json.loads(row[0])
            if source.get('acquisition_mode') == 'werss_service' and source.get('werss_binding') == candidate_key:
                return source
        return None

    def search(self, query, offset=0):
        if (not isinstance(query, str) or not query.strip() or len(query) > 80
                or any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs'} for c in query)
                or '/' in query or '\\' in query or query.strip() in {'.', '..'}):
            raise ValueError('请输入不超过80字的公众号名称')
        if type(offset) is not int or not 0 <= offset <= 100 or offset % 5:
            raise ValueError('请选择有效的搜索页码')
        query = query.strip()
        with self._lock:
            config = self._config()
            token, _ = self._authorized(config, require_wx=True)
            data = self._json('GET', API + '/mps/search/' + quote(query, safe='') + '?limit=5&offset=' + str(offset), token)
            if not isinstance(data, dict) or not isinstance(data.get('list'), list) or len(data['list']) > 5:
                raise ValueError('WeRSS 搜索结果格式不支持，请检查服务版本。')
            candidates, private = [], {}
            with self.store.db() as db:
                for item in data['list']:
                    if not isinstance(item, dict):
                        continue
                    fakeid = item.get('fakeid')
                    if not isinstance(fakeid, str) or not re.fullmatch(r'[A-Za-z0-9+/=]{4,255}', fakeid):
                        continue
                    try:
                        decoded_id = base64.b64decode(fakeid, validate=True).decode('utf8')
                        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', decoded_id):
                            continue
                    except (ValueError, UnicodeError):
                        continue
                    name = _text(item.get('nickname'))
                    if not name:
                        continue
                    key = sha256((self._service_key() + '\0' + fakeid).encode()).hexdigest()
                    cid = secrets.token_urlsafe(18)
                    info = {'fakeid': fakeid, 'feed_id': 'MP_WXS_' + decoded_id, 'name': name, 'description': _text(item.get('signature'), 255), 'key': key}
                    private[cid] = info
                    candidates.append({'candidate_id': cid, 'name': name, 'description': info['description'],
                                       'already_subscribed': self._existing(db, key) is not None})
            now = time.monotonic()
            self._searches = {k: v for k, v in self._searches.items() if v['expires'] > now}
            while len(self._searches) >= 20:
                del self._searches[next(iter(self._searches))]
            sid = secrets.token_urlsafe(24)
            self._searches[sid] = {'expires': now + TTL, 'fingerprint': self._fingerprint, 'candidates': private}
            total = data.get('total')
            more = len(data['list']) == 5 and (type(total) is not int or total > offset + 5)
            return {'search_id': sid, 'query': query, 'offset': offset, 'limit': 5, 'candidates': candidates,
                    'has_more': more, 'coverage': 'visible_page_only', 'warnings': [_WARNING],
                    'message': '仅展示当前可见的一页结果，公众号身份请自行核对。' if candidates else '本页未取得可添加结果；不等于公众号不存在，也可能与授权或访问限制有关。'}

    @staticmethod
    def _receipt_table(db):
        db.execute('CREATE TABLE IF NOT EXISTS werss_actions(action_key TEXT PRIMARY KEY, payload TEXT NOT NULL)')

    @staticmethod
    def _advance_receipt(db, key, receipt):
        """A slow original POST must not undo a later proven recovery."""
        row = db.execute('SELECT payload FROM werss_actions WHERE action_key=?', (key,)).fetchone()
        current = json.loads(row[0]) if row else {}
        if current.get('status') == 'registered':
            return False
        if receipt['status'] == 'uncertain' and current.get('status') != 'pending':
            return False
        db.execute('UPDATE werss_actions SET payload=? WHERE action_key=?', (pack(receipt), key))
        return True

    def _reply(self, status, source=None, message=None):
        return {'status': status, 'source': self.store.view_source(source) if source else None,
                'registered_count': int(status == 'registered'), 'reused_count': int(status == 'reused'),
                'contents_imported': False, 'message': message or ('已添加公众号；请手动读取文章。' if status == 'registered' else '已复用现有订阅，保留原名称、标签、用途和暂停状态。'),
                'warnings': [_WARNING]}

    def _register(self, info, feed_id, tags, use_brief, use_narrative):
        with self.store.db() as db:
            existing = self._existing(db, info['key'])
            if existing:
                return self._reply('reused', existing)
            stamp = self.store.clock()
            source = {'source_id': 'subscription-' + uuid.uuid4().hex[:16], 'name': info['name'],
                      'kind': 'wechat', 'feed_url': None, 'tags': tags, 'active': True,
                      'acquisition_mode': 'werss_service', 'werss_binding': info['key'],
                      'use_brief': use_brief, 'use_narrative': use_narrative,
                      'registered_at': stamp, 'source_pool': 'personal_subscriptions'}
            db.execute('INSERT INTO sources VALUES (?,?)', (source['source_id'], pack(source)))
            db.execute('INSERT INTO source_events(source_id,recorded_at,payload) VALUES (?,?,?)', (source['source_id'], stamp, pack(source)))
            receipt = {'status': 'registered', 'feed_id': feed_id, 'source_id': source['source_id'],
                       'service_key': self._service_key(), 'registered_at': stamp}
            db.execute('UPDATE werss_actions SET payload=? WHERE action_key=?', (pack(receipt), info['key']))
            return self._reply('registered', source)

    def subscribe(self, search_id, candidate_id, tags=None, use_brief=True, use_narrative=True):
        tags = _options([] if tags is None else tags, use_brief, use_narrative)
        with self._lock:
            config = self._config()
            plan = self._searches.get(search_id) if isinstance(search_id, str) else None
            info = plan['candidates'].get(candidate_id) if plan and isinstance(candidate_id, str) else None
            if (not plan or not info or plan['expires'] <= time.monotonic() or plan['fingerprint'] != self._fingerprint):
                raise ValueError('搜索结果已失效，请重新搜索并选择公众号。')
            info = deepcopy(info)
            with self.store.db() as db:
                existing = self._existing(db, info['key'])
                if existing:
                    return self._reply('reused', existing)
                self._receipt_table(db)
                row = db.execute('SELECT payload FROM werss_actions WHERE action_key=?', (info['key'],)).fetchone()
                receipt = json.loads(row[0]) if row else None
            if receipt and receipt.get('status') in {'pending', 'uncertain'}:
                # Explicit recovery reads just the deterministic account detail;
                # the upstream list omits faker_id and cannot prove identity.
                try:
                    token, _ = self._authorized(config, require_wx=True)
                    recovered = self._json('GET', API + '/mps/' + info['feed_id'], token)
                    if (not isinstance(recovered, dict) or recovered.get('id') != info['feed_id']
                            or recovered.get('faker_id') != info['fakeid']):
                        raise ValueError()
                    with self.store.db() as db:
                        self._advance_receipt(db, info['key'], {'status': 'upstream_added', 'feed_id': info['feed_id'], 'service_key': self._service_key()})
                    return self._register(info, info['feed_id'], tags, use_brief, use_narrative)
                except Exception:
                    return self._reply('uncertain', message='上次添加结果仍无法确认，未再次向 WeRSS 发送添加请求。请先在自己的 WeRSS 服务核查该公众号。')
            if receipt and receipt.get('status') == 'upstream_added':
                try:
                    return self._register(info, receipt['feed_id'], tags, use_brief, use_narrative)
                except Exception:
                    return self._reply('partial', message='WeRSS 已登记公众号，但本地订阅尚未保存。可再次点击恢复本地登记；不会重复请求 WeRSS 添加。')
            token, _ = self._authorized(config, require_wx=True)
            # Reserve before the external side effect. An interrupted or ambiguous
            # POST cannot silently run again, including in another process.
            with self.store.db() as db:
                self._receipt_table(db)
                created = db.execute('INSERT OR IGNORE INTO werss_actions VALUES (?,?)',
                                     (info['key'], pack({'status': 'pending', 'recorded_at': self.store.clock(), 'service_key': self._service_key()}))).rowcount
            if not created:
                return self._reply('uncertain', message='已有该公众号的添加记录，未重复发送请求；请刷新搜索或检查 WeRSS。')
            try:
                added = self._json('POST', API + '/mps', token, payload={'mp_name': info['name'], 'mp_id': info['fakeid'], 'avatar': None, 'mp_intro': info['description']})
                feed_id = added.get('id') if isinstance(added, dict) else None
                if not isinstance(feed_id, str) or not re.fullmatch(r'MP_WXS_[A-Za-z0-9_-]{1,100}', feed_id):
                    raise ValueError()
                if added.get('faker_id') != info['fakeid'] or feed_id != info['feed_id']:
                    raise ValueError()
            except Exception:
                with self.store.db() as db:
                    self._advance_receipt(db, info['key'], {'status': 'uncertain', 'recorded_at': self.store.clock(), 'service_key': self._service_key()})
                    existing = self._existing(db, info['key'])
                    if existing:
                        return self._reply('reused', existing)
                return self._reply('uncertain', message='WeRSS 添加结果无法确认，未自动重试，也未创建本地订阅。请先到自己的 WeRSS 核查，避免重复添加。')
            with self.store.db() as db:
                self._advance_receipt(db, info['key'], {'status': 'upstream_added', 'feed_id': feed_id, 'service_key': self._service_key()})
            try:
                return self._register(info, feed_id, tags, use_brief, use_narrative)
            except Exception:
                return self._reply('partial', message='WeRSS 已登记公众号，但本地订阅尚未保存。可再次点击恢复本地登记；不会重复请求 WeRSS 添加。')

    def read(self, source_id):
        with self._lock:
            config = self._config()
            with self.store.db() as db:
                source = self.store.source(db, source_id)
                if source.get('acquisition_mode') != 'werss_service' or not source.get('active'):
                    raise ValueError('该信源不是启用的 WeRSS 订阅')
                exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='werss_actions'").fetchone()
                row = db.execute('SELECT payload FROM werss_actions WHERE action_key=?', (source.get('werss_binding'),)).fetchone() if exists else None
                receipt = json.loads(row[0]) if row else None
                if (not receipt or receipt.get('status') != 'registered' or receipt.get('source_id') != source_id
                        or receipt.get('service_key') != self._service_key()
                        or not re.fullmatch(r'MP_WXS_[A-Za-z0-9_-]{1,100}', receipt.get('feed_id', ''))):
                    raise ValueError('WeRSS 订阅绑定缺失，未发起读取')
            try:
                # Feed read never sends the service password/JWT and never queues
                # an upstream update or article-detail acquisition.
                _, _, raw = self._request('GET', '/feed/' + receipt['feed_id'] + '.rss?limit=30', max_bytes=MAX_BYTES)
                for secret in [config['password'], config['bearer_token'], self._token_value or '']:
                    if len(secret) >= 8 and secret.encode('utf8') in raw:
                        raise ValueError()
                parse_feed(raw, '')
                report = self.store.ingest(source_id, raw, 'manual_werss_service_read')
            except Exception:
                self.store.failure(source_id, 'werss_read_or_parse_failed')
                raise ValueError('公众号文章读取失败，覆盖状态未知。请检查 WeRSS 的采集与 RSS_LOCAL 配置；未自动补抓或重试。') from None
            return {'status': 'ok', 'source_id': source_id, 'report': report,
                    'message': '已保存本次 feed 原文和时间；仅覆盖当前最多30条可见条目，不代表全部历史。RSS文字完整性仍待核验。'}
