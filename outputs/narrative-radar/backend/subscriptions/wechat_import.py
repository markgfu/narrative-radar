"""Explicit WeChat feed import, with private previews and atomic confirmation.

This module does not connect to WeRSS administration, authenticate a WeChat
account, fetch an OPML candidate, or change the ordinary public-feed reader.
The preview cache is process-local; its contents never enter a read API.
"""
import base64
import binascii
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import re
import secrets
import threading
import time
import unicodedata
from urllib.parse import urlsplit
import uuid
import xml.etree.ElementTree as ET

from .feeds import ATOM, feed_url, fetch_feed, parse_feed, plain
from .store import KINDS, pack
from .updates import first_success, read_update_fields, empty_counts, POLICY_VERSION


MAX_FILE_BYTES = 1_000_000
MAX_OUTLINES = 50
MAX_PREVIEWS = 20
PREVIEW_TTL_SECONDS = 15 * 60
FEED_SCOPE = '仅收录这份 RSS/Atom 的文字；正文完整性、公众号身份和引用资格尚未独立核验。'
OPML_SCOPE = 'OPML 仅登记所选订阅链接；确认时不读取这些链接，也不导入文章。'
_LOCAL_ADVICE = '暂不直连本机或局域网的 WeRSS；请先从该服务导出 RSS/Atom XML，再选择文件导入。'


def _name(value, default='未命名公众号'):
    """Feed/OPML titles are untrusted display text, never an HTML fragment."""
    value = plain(value if isinstance(value, str) else '')
    value = ''.join(c for c in value if unicodedata.category(c) not in {'Cc', 'Cf', 'Cs'})
    # A feed title sometimes repeats its private subscription URL.
    def host_only(match):
        try:
            return urlsplit(match.group()).hostname or '订阅链接'
        except ValueError:
            return '订阅链接'
    value = re.sub(r'https?://[^\s<>]+', host_only, value)
    return (value.strip() or default)[:120]


def _literal(value, maximum, label):
    if (not isinstance(value, str) or not value.strip() or len(value) > maximum
            or any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs'} for c in value)):
        raise ValueError(label + '为空、过长或含控制字符')
    value = value.strip()
    if plain(value) != value:
        raise ValueError(label + '请使用纯文字')
    return value


def _feed_address(value):
    """Narrower input advice; the shared HTTPS/DNS guard remains authoritative."""
    try:
        parsed = urlsplit(value) if isinstance(value, str) else None
        host = parsed.hostname.lower() if parsed and parsed.hostname else ''
        if host == 'mp.weixin.qq.com' and (parsed.path == '/s' or parsed.path.startswith('/s/')):
            raise ValueError('这是单篇公众号文章链接。请使用公众号的 RSS 订阅链接，或导出 RSS/Atom XML 文件。')
        if (host in {'localhost', '127.0.0.1', '::1'} or host.endswith(('.localhost', '.local', '.internal', '.lan', '.home'))
                or (parsed and parsed.scheme == 'http' and (host.startswith(('10.', '192.168.', '127.'))
                    or host == '0.0.0.0'))):
            raise ValueError(_LOCAL_ADVICE)
        validated = feed_url(value)
        parsed = urlsplit(validated)
        host = parsed.hostname.encode('idna').decode('ascii').lower()
        if '@' in parsed.netloc or '%' in host or (':' not in host and '.' not in host):
            raise ValueError('请使用公开 HTTPS 的正式 RSS 订阅链接；本机服务请导出 XML 文件。')
        # Browser-style abbreviated/octal numeric hosts are not public DNS names.
        if re.fullmatch(r'[0-9.]+', host):
            import ipaddress
            try:
                ipaddress.ip_address(host)
            except ValueError:
                raise ValueError(_LOCAL_ADVICE) from None
        netloc = '[' + host + ']' if ':' in host else host
        return parsed._replace(scheme='https', netloc=netloc, path=parsed.path or '/').geturl()
    except (TypeError, UnicodeError):
        raise ValueError('请提供公开 HTTPS 的正式 RSS 订阅链接；也可以导出 XML 文件后导入。') from None
    except ValueError as exc:
        # All messages here are local constants, never remote exception text.
        message = str(exc)
        if message in {_LOCAL_ADVICE} or message.startswith(('这是单篇公众号', '请使用公开 HTTPS')):
            raise
        raise ValueError('请提供公开 HTTPS 的正式 RSS 订阅链接；本机或局域网服务请导出 XML 文件后导入。') from None


def _xml_root(raw):
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_FILE_BYTES:
        raise ValueError('请选择不超过 1MB 的 RSS、Atom 或 OPML 文件')
    compact = raw.replace(b'\x00', b'').lower()
    if b'<!doctype' in compact or b'<!entity' in compact:
        raise ValueError('不接受含 DTD 或实体声明的 XML 文件')
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError, LookupError):
        raise ValueError('文件不是有效的 RSS、Atom 或 OPML XML；请检查是否导出了登录页或普通网页') from None
    count = 0
    stack = [(root, 1)]
    while stack:
        node, depth = stack.pop()
        count += 1
        if depth > 32 or count > 10_000:
            raise ValueError('XML 文件层级或节点数量过多，请拆分后导入')
        stack.extend((child, depth + 1) for child in node)
    return root


class WechatImport:
    def __init__(self, store):
        self.store = store
        self._previews = {}
        self._lock = threading.RLock()

    def _stamp(self):
        stamp = self.store.clock()
        try:
            parsed = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError()
        except (TypeError, AttributeError, ValueError):
            raise ValueError('本机时间需要明确时区') from None
        return parsed.isoformat()

    def _expire(self):
        cutoff = time.monotonic()
        for key in list(self._previews):
            if self._previews[key]['expires'] <= cutoff:
                del self._previews[key]

    def preview(self, mode, url=None, xml_base64=None):
        fetched_at = None
        if mode == 'url' and xml_base64 is None:
            address = _feed_address(url)
            try:
                raw = fetch_feed(address)  # Exactly one guarded read, no retry.
            except Exception:
                raise ValueError('订阅链接未能读取；未跳转或重试。请检查正式 RSS 地址，或改为导入导出的 XML 文件。') from None
            fetched_at = self._stamp()
        elif mode == 'file' and url is None:
            address = None
            if not isinstance(xml_base64, str) or len(xml_base64) > 4 * ((MAX_FILE_BYTES + 2) // 3):
                raise ValueError('请选择不超过 1MB 的 RSS、Atom 或 OPML 文件')
            try:
                raw = base64.b64decode(xml_base64, validate=True)
            except (binascii.Error, ValueError):
                raise ValueError('文件编码无效，请重新选择 RSS、Atom 或 OPML 文件') from None
        else:
            raise ValueError('请选择订阅链接或本机文件，不能混合两种导入方式')
        root = _xml_root(raw)
        warnings = []
        candidates = []
        private = {}
        duplicate_count = 0
        if root.tag == 'opml':
            outlines = list(root.iter('outline'))
            if len(outlines) > MAX_OUTLINES:
                raise ValueError('OPML 最多包含 50 个 outline 项，请拆分文件后导入；未截断或登记任何订阅')
            if root.find('body') is None:
                raise ValueError('OPML 文件缺少订阅清单 body')
            seen = set()
            for outline in root.find('body').iter('outline'):
                # An ordinary folder is organization, not an invalid feed row.
                if 'xmlUrl' not in outline.attrib and any(child.tag == 'outline' for child in outline):
                    continue
                identifier = 'candidate-' + secrets.token_hex(12)
                row = {'id': identifier, 'name': _name(outline.get('title') or outline.get('text')),
                       'host': '未取得有效订阅地址', 'enabled': False}
                reason = None
                address_value = None
                if 'xmlUrl' not in outline.attrib:
                    reason = '该项缺少 RSS 订阅地址；普通网页地址不能作为 RSS 导入。'
                elif outline.get('type', '').lower() not in {'', 'rss', 'atom'}:
                    reason = '该项类型不是 RSS 或 Atom，暂不登记。'
                else:
                    try:
                        address_value = _feed_address(outline.get('xmlUrl'))
                        row['host'] = urlsplit(address_value).hostname
                    except ValueError as exc:
                        reason = str(exc)
                if address_value is not None and reason is None:
                    if address_value in seen:
                        duplicate_count += 1
                        reason = '清单内订阅地址重复，请选择首次出现的那一项。'
                    else:
                        seen.add(address_value)
                        row['enabled'] = True
                        private[identifier] = {'url': address_value}
                if reason:
                    row['reason'] = reason
                candidates.append(row)
            if not candidates:
                raise ValueError('OPML 中没有可预览的订阅项，请检查是否导出了 RSS 订阅清单')
            if duplicate_count:
                warnings.append(f'清单内有 {duplicate_count} 项重复链接，已禁用重复项。')
            if any(not row['enabled'] for row in candidates):
                warnings.append('不可用项已保留在预览中，请检查各项说明；它们不会被登记。')
            warnings.append('确认只登记所选链接；需要内容时再手动读取订阅。')
            format_name, scope = 'opml', OPML_SCOPE
        else:
            if root.tag == 'rss' and root.findtext('channel/title', '').strip() == 'WeRSS订阅':
                raise ValueError('这是 WeRSS 的公众号目录，不能作为文章导入。请导出某个公众号的独立 RSS，或使用 OPML 订阅清单。')
            try:
                rows, report = parse_feed(raw, address or '')
            except Exception:
                raise ValueError('文件不是可导入的 RSS/Atom，或条目文字超过限制；未登记任何订阅') from None
            format_name, scope = report['format'], FEED_SCOPE
            title = root.findtext(ATOM + 'title', '') if format_name == 'atom' else root.findtext('channel/title', '')
            identifier = 'candidate-' + secrets.token_hex(12)
            candidates.append({'id': identifier, 'name': _name(title),
                               'host': urlsplit(address).hostname if address else 'XML 文件导入',
                               'enabled': True, 'item_count': len(rows)})
            podcast_namespaces = ('http://www.itunes.com/dtds/podcast-1.0.dtd',
                                  'https://podcastindex.org/namespace/1.0',
                                  'http://www.google.com/schemas/play-podcasts/1.0')
            podcast_hint = (any(row.get('podcast_media_present') for row in rows)
                            or any(node.tag.startswith(tuple('{' + value + '}' for value in podcast_namespaces))
                                   for node in root.iter()))
            private[identifier] = {'url': address, 'raw': raw, 'rows': rows, 'report': report,
                                   'kind_hint': 'podcast' if podcast_hint else 'other'}
            if not rows:
                warnings.append('这份订阅当前没有可收录的文字条目；确认后将保留此次空 feed 的读取记录。')
            if report.get('entry_limit_reached'):
                raise ValueError('文件超过 1000 个 feed 条目，请拆分后导入；未截断或登记任何订阅')
            channel_link = root.findtext('channel/link', '') if format_name == 'rss2' else next(
                (node.get('href', '') for node in root.findall(ATOM + 'link') if node.get('rel', 'alternate') == 'alternate'), '')
            combined = False
            for possible in [address, channel_link]:
                try:
                    combined = combined or bool(possible and re.search(r'/feed/all\.[^/]+$', urlsplit(possible).path, re.IGNORECASE))
                except ValueError:
                    pass
            if combined:
                warnings.append('这是可能合并多个公众号的 feed；订阅名称不证明每篇文章的公众号归属，建议分别导入每个公众号的独立 RSS。')
            summaries = sum(row['body_kind'] == 'feed_description_or_summary' for row in rows)
            empty = sum(not row['body'] for row in rows)
            if summaries:
                warnings.append(f'有 {summaries} 条仅取得摘要、简介或空内容，不能作为已核验全文。')
            if empty:
                warnings.append(f'有 {empty} 条没有正文文字；标题与条目记录仍保留，正文覆盖未知。')
            warnings.append('仅保留当前文件中的文字与原文链接；不认证全文、完整历史或微信公众号身份。')
        previewed_at = self._stamp()
        result = {'preview_id': 'wechat-preview-' + secrets.token_hex(20), 'format': format_name,
                  'candidates': candidates, 'warnings': warnings, 'scope': scope,
                  'expires_in_seconds': PREVIEW_TTL_SECONDS, 'duplicate_count': duplicate_count}
        with self._lock:
            self._expire()
            while len(self._previews) >= MAX_PREVIEWS:
                del self._previews[next(iter(self._previews))]
            self._previews[result['preview_id']] = {'expires': time.monotonic() + PREVIEW_TTL_SECONDS,
                'public': deepcopy(result), 'private': private, 'mode': mode,
                'previewed_at': previewed_at, 'fetched_at': fetched_at}
        return deepcopy(result)

    @staticmethod
    def _receipt(db, key, available):
        if not available:
            return None
        import json
        row = db.execute('SELECT payload FROM wechat_import_receipts WHERE identity=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _content_key(candidate):
        raw = candidate.get('raw')
        return 'xml:' + sha256(((candidate['url'] or '') + '\0').encode() + raw).hexdigest() if raw is not None else None

    def _verify_saved_capture(self, db, receipt, candidate):
        """A durable idempotency receipt cannot substitute for its original."""
        import json
        message = '此前导入的原始文件或来源记录缺失、已改变，暂不能复用；请先检查本机订阅存档。'
        try:
            if not isinstance(receipt, dict):
                raise ValueError()
            capture_id = receipt.get('capture_id')
            expected_hash = sha256(candidate['raw']).hexdigest()
            if (not isinstance(capture_id, str) or not re.fullmatch(r'[a-f0-9]{32}', capture_id)
                    or receipt.get('feed_sha256') != expected_hash):
                raise ValueError()
            source = self.store.source(db, receipt['source_id'])
            address = _feed_address(source['feed_url']) if source.get('feed_url') else None
            if address != candidate['url']:
                raise ValueError()
            bound = False
            for row in db.execute('SELECT captured_at,payload FROM reads WHERE source_id=?', (source['source_id'],)):
                report = json.loads(row[1])
                if (report.get('status') == 'ok' and report.get('capture_id') == capture_id
                        and report.get('feed_sha256') == expected_hash and row[0] == receipt.get('imported_at')
                        and report.get('imported_at') == receipt.get('imported_at')):
                    bound = True
                    break
            if not bound:
                raise ValueError()
            raw = (self.store.path.parent / 'raw' / (capture_id + '.xml')).read_bytes()
            if sha256(raw).hexdigest() != expected_hash:
                raise ValueError()
        except (KeyError, TypeError, ValueError, OSError):
            raise ValueError(message) from None

    def confirm(self, preview_id, selections, tags, use_brief, use_narrative):
        return self._confirm(preview_id, selections, tags, use_brief, use_narrative)

    def confirm_feed_for_agent(self, preview_id, kind='auto'):
        """Internal single-feed action; the existing HTTP confirmation stays WeChat.

        Only a previously guarded RSS/Atom preview can be committed. No URL or
        caller-provided source identity is used here, and no second fetch occurs.
        """
        if not isinstance(kind, str) or kind not in KINDS | {'auto'}:
            raise ValueError('订阅类型不支持')
        with self._lock:
            self._expire()
            plan = self._previews.get(preview_id) if isinstance(preview_id, str) else None
            if (not plan or plan['public']['format'] not in {'rss2', 'rss', 'atom'}
                    or len(plan['public']['candidates']) != 1):
                raise ValueError('需要已核验的单个 RSS 或 Atom 订阅')
            candidate = plan['public']['candidates'][0]
            source_kind = plan['private'][candidate['id']].get('kind_hint', 'other') if kind == 'auto' else kind
            name = candidate['name']
            if name == '未命名公众号' and source_kind != 'wechat':
                name = '未命名订阅'
            return self._confirm(preview_id, [{'id': candidate['id'], 'name': name}],
                                 [], True, True, source_kind=source_kind)

    def _confirm(self, preview_id, selections, tags, use_brief, use_narrative, *, source_kind='wechat'):
        if (not isinstance(preview_id, str) or not re.fullmatch(r'wechat-preview-[a-f0-9]{40}', preview_id)
                or not isinstance(selections, list) or not 1 <= len(selections) <= MAX_OUTLINES):
            raise ValueError('请选择有效预览中的 1 至 50 个订阅')
        if not isinstance(tags, list) or len(tags) > 15:
            raise ValueError('标签必须是最多 15 个文字项')
        checked_tags = list(dict.fromkeys(_literal(tag, 40, '标签') for tag in tags))
        if type(use_brief) is not bool or type(use_narrative) is not bool:
            raise ValueError('订阅用途必须为布尔值')
        with self._lock:
            self._expire()
            plan = self._previews.get(preview_id)
            if plan is None:
                raise ValueError('这份预览已过期或本机服务已重启，请重新预览后确认')
            selected = []
            seen = set()
            public_rows = {row['id']: row for row in plan['public']['candidates']}
            for selection in selections:
                if not isinstance(selection, dict) or set(selection) != {'id', 'name'}:
                    raise ValueError('每个所选订阅需要预览中的 ID 和名称')
                identifier = selection['id']
                if not isinstance(identifier, str) or identifier not in public_rows or identifier in seen:
                    raise ValueError('所选订阅不在这份预览中，或重复选择了同一项')
                if not public_rows[identifier]['enabled']:
                    raise ValueError('不可用或重复的订阅项不能确认，请重新检查预览')
                seen.add(identifier)
                selected.append({'id': identifier, 'name': _literal(selection['name'], 120, '订阅名称')})
            signature_fields = {'selections': sorted(selected, key=lambda row: row['id']),
                'tags': checked_tags, 'use_brief': use_brief, 'use_narrative': use_narrative}
            if source_kind != 'wechat':
                signature_fields['source_kind'] = source_kind
            signature = sha256(pack(signature_fields).encode()).hexdigest()
            return self._commit(plan, preview_id, selected, checked_tags, use_brief, use_narrative, signature,
                                source_kind=source_kind)

    def _commit(self, plan, preview_id, selections, tags, use_brief, use_narrative, signature, *, source_kind='wechat'):
        """One SQLite mutation; raw files are removed if its transaction fails."""
        import json
        created_files = []
        raw_directory = self.store.path.parent / 'raw'
        directory_created = False
        try:
            with self.store.db() as db:
                receipts_available = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wechat_import_receipts'").fetchone() is not None
                prior = self._receipt(db, 'plan:' + preview_id, receipts_available)
                if prior:
                    if prior['signature'] != signature:
                        raise ValueError('这份预览已按另一组选择确认，请重新预览后再修改')
                    for selection in selections:
                        candidate = plan['private'][selection['id']]
                        content_key = self._content_key(candidate)
                        if content_key:
                            self._verify_saved_capture(db, self._receipt(db, content_key, receipts_available), candidate)
                    result = deepcopy(prior['result'])
                    result['sources'] = [self.store.view_source(self.store.source(db, source['source_id'])) for source in result['sources']]
                    result['replayed'] = True
                    return result
                # BEGIN IMMEDIATE in store.db serializes duplicate checks across
                # service instances, including older ordinary store.add calls.
                existing = [json.loads(row[0]) for row in db.execute('SELECT payload FROM sources ORDER BY rowid')]
                by_url = {}
                for source in existing:
                    if source.get('feed_url'):
                        try:
                            by_url.setdefault(_feed_address(source['feed_url']), source)
                        except ValueError:
                            pass
                actions = []
                stamp = self._stamp()
                for selection in selections:
                    candidate = plan['private'][selection['id']]
                    address = candidate['url']
                    raw = candidate.get('raw')
                    content_key = self._content_key(candidate)
                    content_prior = self._receipt(db, content_key, receipts_available) if content_key else None
                    if content_prior:
                        self._verify_saved_capture(db, content_prior, candidate)
                    source = self.store.source(db, content_prior['source_id']) if content_prior else by_url.get(address) if address else None
                    reused = source is not None
                    if source is None:
                        source = {'source_id': 'subscription-' + uuid.uuid4().hex[:16], 'name': selection['name'],
                            'kind': source_kind, 'feed_url': address, 'tags': tags, 'active': True,
                            'acquisition_mode': 'remote_https' if address else 'xml_import_only',
                            'use_brief': use_brief, 'use_narrative': use_narrative,
                            'registered_at': stamp, 'source_pool': 'personal_subscriptions'}
                        if address:
                            by_url[address] = source
                    rows, report = None, None
                    if raw is not None and not content_prior:
                        if not source['active']:
                            raise ValueError('该订阅已经暂停；请先恢复订阅，或取消本次导入')
                        # Existing sources retain their original URL and parser
                        # base so saved-version proof continues to use it.
                        rows, report = parse_feed(raw, source['feed_url'] or '')
                    actions.append({'selection': selection, 'candidate': candidate, 'source': source,
                        'reused': reused, 'raw': raw, 'rows': rows, 'report': report,
                        'content_key': content_key, 'content_prior': content_prior})
                # No persistent schema or source/raw write occurs until every
                # selection and existing-source constraint has been checked.
                db.execute('CREATE TABLE IF NOT EXISTS wechat_import_receipts(identity TEXT PRIMARY KEY, recorded_at TEXT NOT NULL, payload TEXT NOT NULL)')
                results = []
                sources = []
                new_sources = imported_items = new_versions = 0
                aggregate_counts = empty_counts()
                for action in actions:
                    source = action['source']
                    if not action['reused']:
                        db.execute('INSERT INTO sources VALUES (?,?)', (source['source_id'], pack(source)))
                        db.execute('INSERT INTO source_events(source_id,recorded_at,payload) VALUES (?,?,?)',
                                   (source['source_id'], stamp, pack(source)))
                        new_sources += 1
                    count, versions = 0, 0
                    imported = action['rows'] is not None
                    update_fields = {'update_policy_version': POLICY_VERSION, 'baseline_created': False,
                                     'update_counts': empty_counts()}
                    if imported:
                        baseline = first_success(db, source['source_id'])
                        new_intake, revised_ids = [], []
                        if not raw_directory.exists():
                            raw_directory.mkdir()
                            directory_created = True
                        capture_id = uuid.uuid4().hex
                        path = raw_directory / (capture_id + '.xml')
                        with path.open('xb') as output:
                            created_files.append(path)
                            output.write(action['raw'])
                        for item in action['rows']:
                            item_id = 'subscription-item-' + sha256((source['source_id'] + '\0' + item['provider_id']).encode()).hexdigest()[:24]
                            payload = {key: value for key, value in item.items() if key != 'provider_id'}
                            version_id = sha256(pack(payload).encode()).hexdigest()
                            new = db.execute('INSERT OR IGNORE INTO items VALUES (?,?,?)', (item_id, source['source_id'], stamp)).rowcount
                            changed = db.execute('INSERT OR IGNORE INTO versions VALUES (?,?,?,?)', (item_id, version_id, stamp, pack(payload))).rowcount
                            count += new; versions += changed
                            if new:
                                new_intake.append({'item_id': item_id, 'version_id': version_id,
                                                   'published_at': payload.get('published_at')})
                            elif changed:
                                revised_ids.append(item_id)
                        update_fields = read_update_fields(baseline, new_intake, revised_ids, stamp)
                        report = {**action['report'], 'status': 'ok',
                            'acquisition': 'wechat_import_url' if plan['mode'] == 'url' else 'wechat_import_file',
                            'new_items': count, 'new_versions': versions,
                            'feed_sha256': sha256(action['raw']).hexdigest(), 'capture_id': capture_id,
                            'coverage': 'visible_feed_items_only_not_full_history', 'narrative_analysis_completed': False,
                            'fetched_at': plan['fetched_at'], 'previewed_at': plan['previewed_at'], 'imported_at': stamp,
                            **update_fields}
                        db.execute('INSERT INTO reads(source_id,captured_at,payload) VALUES (?,?,?)',
                                   (source['source_id'], stamp, pack(report)))
                        db.execute('INSERT INTO wechat_import_receipts VALUES (?,?,?)',
                                   (action['content_key'], stamp, pack({'source_id': source['source_id'],
                                    'feed_sha256': report['feed_sha256'], 'capture_id': capture_id,
                                    'fetched_at': plan['fetched_at'], 'imported_at': stamp})))
                    sources.append(self.store.view_source(source))
                    results.append({'id': action['selection']['id'], 'source_id': source['source_id'],
                        'name': source['name'], 'reused': action['reused'], 'contents_imported': imported,
                        'new_items': count, 'new_versions': versions, **update_fields})
                    for key, value in update_fields['update_counts'].items():
                        aggregate_counts[key] += value
                    imported_items += count
                    new_versions += versions
                warnings = []
                if any(action['reused'] for action in actions):
                    warnings.append('已存在的订阅保留原名称、类别、标签与用途设置；未覆盖原设置。')
                result = {'sources': sources, 'results': results, 'registered_count': new_sources,
                    'reused_count': len(actions) - new_sources,
                    'contents_imported': any(row['contents_imported'] for row in results),
                    'imported_item_count': imported_items, 'new_version_count': new_versions,
                    'update_counts': aggregate_counts, 'update_policy_version': POLICY_VERSION,
                    'replayed': False, 'warnings': warnings, 'scope': plan['public']['scope'],
                    'format': plan['public']['format'], 'fetched_at': plan['fetched_at'], 'imported_at': stamp}
                db.execute('INSERT INTO wechat_import_receipts VALUES (?,?,?)',
                           ('plan:' + preview_id, stamp, pack({'signature': signature, 'result': result})))
            return deepcopy(result)
        except BaseException:
            for path in created_files:
                path.unlink(missing_ok=True)
            if directory_created:
                try:
                    raw_directory.rmdir()
                except OSError:
                    pass
            raise
