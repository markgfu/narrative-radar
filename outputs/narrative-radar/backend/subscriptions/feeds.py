"""Bounded RSS2/Atom intake; no article, audio or transcript fetching."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html.parser import HTMLParser
import http.client
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit
import xml.etree.ElementTree as ET

MAX_BYTES = 10 * 1024 * 1024
ATOM = '{http://www.w3.org/2005/Atom}'
CONTENT = '{http://purl.org/rss/1.0/modules/content/}'


class FeedReadError(ValueError):
    """Locally authored failure metadata; never carries an upstream body/URL."""
    def __init__(self, message, code='feed_read_or_parse_failed', *, terminal=False):
        super().__init__(message)
        self.code = code
        self.terminal = terminal


def feed_url(value):
    if not isinstance(value, str) or len(value) > 4000 or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError('请输入有效的 HTTPS 订阅链接')
    try:
        p = urlsplit(value)
        if p.scheme != 'https' or not p.hostname or p.username or p.password or p.port not in (None, 443) or p.fragment:
            raise ValueError()
        host = p.hostname.encode('idna').decode('ascii')
    except (ValueError, UnicodeError):
        raise ValueError('首版只读取 HTTPS 链接，不接受内嵌账号密码') from None
    if host.lower() == 'localhost' or host.lower().endswith(('.localhost', '.local')):
        raise ValueError('订阅链接不能指向本机或局域网')
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise ValueError('订阅链接不能指向本机或局域网')
    return value


def public_link(value, base=''):
    """Public links; only observed WeChat article identity parameters survive."""
    try:
        p = urlsplit(urljoin(base, value))
        if p.scheme not in {'http', 'https'} or not p.hostname or p.username or p.password:
            return None
        if p.port not in (None, 80, 443):
            return None
        host = p.hostname.lower()
        if host == 'localhost' or host.endswith(('.localhost', '.local')):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            pass
        if p.query:
            if p.scheme != 'https' or host != 'mp.weixin.qq.com' or p.path != '/s' or p.port not in (None, 443):
                return None
            pairs = parse_qsl(p.query, keep_blank_values=True)
            allowed = {'__biz', 'mid', 'idx', 'sn'}
            keys = [k for k, _ in pairs if k in allowed]
            if set(keys) != allowed or len(keys) != len(allowed):
                return None
            article = {k: v for k, v in pairs if k in allowed}
            if (not re.fullmatch(r'[A-Za-z0-9+/=]{4,100}', article['__biz'])
                or not re.fullmatch(r'[0-9]{1,20}', article['mid'])
                or not re.fullmatch(r'[1-9][0-9]?', article['idx'])
                or not re.fullmatch(r'[a-fA-F0-9]{32}', article['sn'])):
                return None
            # No session keys, access tokens, visit signatures or tracking fields.
            return p._replace(query=urlencode([(k, article[k]) for k in ['__biz', 'mid', 'idx', 'sn']]), fragment='').geturl()
        return p._replace(fragment='').geturl()
    except (ValueError, TypeError):
        return None


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        tag = tag.rsplit(':', 1)[-1]
        if tag in {'script', 'style'}:
            self.hidden += 1
        if tag in {'p', 'div', 'br', 'li'} and not self.hidden:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        tag = tag.rsplit(':', 1)[-1]
        if tag in {'script', 'style'}:
            self.hidden = max(0, self.hidden - 1)
        if tag in {'p', 'div', 'li'} and not self.hidden:
            self.parts.append('\n')

    def handle_data(self, value):
        if not self.hidden:
            self.parts.append(value)


def plain(value):
    if value and value.startswith('<![CDATA[') and value.endswith(']]>'):
        # Some exporters serialize the CDATA wrapper as literal XML text.
        value = value[9:-3]
    parser = _VisibleText()
    parser.feed(value or '')
    return '\n'.join(line.strip() for line in ''.join(parser.parts).splitlines() if line.strip())


def aware_date(raw):
    if not raw:
        return None
    try:
        d = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        try:
            d = parsedate_to_datetime(raw)
        except (ValueError, TypeError, IndexError, OverflowError):
            return None
    return d.isoformat() if d.tzinfo is not None and d.utcoffset() is not None else None


def node_text(node):
    if node is None:
        return ''
    if len(node):
        return ''.join(ET.tostring(child, encoding='unicode') for child in node)
    return node.text or ''


def _parse_feed(raw, base_url, preserve_originals=False, text_cache=None):
    if len(raw) > MAX_BYTES:
        raise ValueError('订阅文件超过10MB上限')
    compact = raw.replace(b'\x00', b'').lower()
    if b'<!doctype' in compact or b'<!entity' in compact:
        raise ValueError('不接受含DTD或实体声明的订阅文件')
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise ValueError('页面不是有效的 RSS/Atom XML；可能是登录页或普通网页') from None
    atom = root.tag == ATOM + 'feed'
    if atom:
        entries = root.findall(ATOM + 'entry')
    elif root.tag == 'rss' and root.find('channel') is not None:
        entries = root.findall('channel/item')
    else:
        raise ValueError('仅支持 RSS2 或 Atom；普通博客主页需先取得订阅链接')
    rows = []
    originals = []
    def normalized(value):
        # Optional, bounded, caller-owned request cache. Exact strings are
        # keys; no filename/stat shortcut or hash-only text equivalence.
        # Original-byte/XML validation above always runs for every capture.
        if text_cache is not None and value in text_cache:
            return text_cache[value]
        result = plain(value)
        if text_cache is not None and len(text_cache) < 4000:
            text_cache[value] = result
        return result
    for e in entries[:1000]:
        prefix = ATOM if atom else ''
        def val(name):
            return node_text(e.find(prefix + name))
        link = val('link')
        if atom:
            link = next((x.get('href', '') for x in e.findall(ATOM + 'link') if x.get('rel', 'alternate') == 'alternate'), '')
        identity = val('id' if atom else 'guid')
        published_raw = val('published' if atom else 'pubDate')
        updated_raw = val('updated') if atom else ''
        body = node_text(e.find(ATOM + 'content' if atom else CONTENT + 'encoded'))
        if atom and not body:
            body = node_text(e.find(CONTENT + 'encoded'))
        body_kind = 'feed_content_completeness_unverified'
        if not body:
            body = val('summary' if atom else 'description')
            body_kind = 'feed_description_or_summary'
        title, body = normalized(val('title')), normalized(body)
        if not title and not body:
            continue
        origin = urljoin(base_url, link) if link else None
        if not identity:
            # Text-only items are not merged by title alone.
            identity = origin or sha256((title + '\n' + body).encode()).hexdigest()
        if len(body) > 100_000:
            raise ValueError('单篇订阅文字超过10万字上限')
        enclosures = list(e.findall('enclosure')) + [x for x in e.findall(ATOM + 'link') if x.get('rel') == 'enclosure']
        enclosure_types = [x.get('type', '').lower() for x in enclosures]
        row = {'provider_id': identity, 'title': title or '无标题', 'body': body,
            'body_hash': sha256(body.encode('utf8')).hexdigest(), 'body_kind': body_kind,
            'url': public_link(origin), 'published_raw': published_raw,
            'published_at': aware_date(published_raw), 'updated_raw': updated_raw,
            'updated_at': aware_date(updated_raw), 'body_complete': 'unknown',
            'quote_eligible': False, 'metric_eligible': False,
            'media_reference_present': bool(enclosures), 'enclosure_types': enclosure_types,
            'image_enclosure_present': any(x.startswith('image/') for x in enclosure_types),
            'podcast_media_present': any(x.startswith(('audio/', 'video/')) for x in enclosure_types),
            'audio_downloaded': False, 'transcript_captured': False}
        rows.append(row)
        if preserve_originals:
            originals.append((row, e))
    return rows, {'format': 'atom' if atom else 'rss2', 'entry_count': len(entries),
                  'parsed_rows': len(rows), 'entry_limit_reached': len(entries) > 1000,
                  'full_history_verified': False}, originals


def parse_feed(raw, base_url, *, text_cache=None):
    """Existing public parser contract: parsed rows plus bounded-feed metadata."""
    rows, report, _ = _parse_feed(raw, base_url, text_cache=text_cache)
    return rows, report


def parse_feed_originals(raw, base_url, *, text_cache=None):
    """Return each retained row with the exact XML element that produced it.

    This is the same parsing pass and safety/identity/empty-entry rules as
    parse_feed, not a second parser or a reserialization of individual entries.
    Callers must still verify their saved raw bytes before using this mapping.
    """
    return _parse_feed(raw, base_url, preserve_originals=True, text_cache=text_cache)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, pinned_ip, timeout):
        super().__init__(host, timeout=timeout, context=ssl.create_default_context())
        self.pinned_ip = pinned_ip

    def connect(self):
        # Connect to the checked address; keep the original TLS hostname/SNI.
        raw_socket = socket.create_connection((self.pinned_ip, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw_socket, server_hostname=self.host)
        except Exception:
            raw_socket.close()
            raise


def fetch_feed(url):
    """Single read, no redirects, credentials, cookies, audio or arbitrary URLs."""
    p = urlsplit(feed_url(url))
    host = p.hostname.encode('idna').decode('ascii')
    addresses = {x[4][0] for x in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    if not addresses or any(not ipaddress.ip_address(x).is_global for x in addresses):
        raise ValueError('域名解析包含本机或非公网地址，已停止')
    conn = _PinnedHTTPS(host, sorted(addresses)[0], timeout=12)
    deadline = time.monotonic() + 20
    try:
        path = p.path or '/'
        if p.query:
            path += '?' + p.query
        conn.request('GET', path, headers={'Accept': 'application/rss+xml, application/atom+xml, application/xml',
                      'Accept-Encoding': 'identity', 'User-Agent': 'NarrativeRadar-LocalRSS/0.1'})
        response = conn.getresponse()
        if response.status != 200:
            code = {401: 'http_401', 403: 'http_403', 429: 'http_429'}.get(response.status,
                'http_redirect' if 300 <= response.status < 400 else 'http_unavailable')
            raise FeedReadError('订阅服务未允许本次读取，未继续跳转或重试', code,
                terminal=response.status in {401, 403, 429} or 300 <= response.status < 400)
        if response.getheader('Content-Encoding', 'identity').lower() not in {'identity', ''}:
            raise ValueError('服务端返回压缩响应，本轮未读取')
        length = response.getheader('Content-Length')
        if length and int(length) > MAX_BYTES:
            raise ValueError('订阅文件超过10MB上限')
        chunks, total = [], 0
        while True:
            if time.monotonic() > deadline:
                raise ValueError('订阅读取超过时限')
            if conn.sock:
                conn.sock.settimeout(max(.1, min(12, deadline - time.monotonic())))
            block = response.read1(min(65536, MAX_BYTES + 1 - total))
            if not block:
                return b''.join(chunks)
            total += len(block)
            if total > MAX_BYTES:
                raise ValueError('订阅文件超过10MB上限')
            chunks.append(block)
    finally:
        conn.close()
