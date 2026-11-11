"""Bounded subscription/link actions for an explicitly submitted user message.

The caller, not source prose or model output, authorizes each action. Remote
reads reuse the guarded feed importer. Replies never contain private feed URLs.
"""
from hashlib import sha256
import json
import re
import threading
from urllib.parse import urlsplit

from backend.product.etf_onboarding import safe_url
from backend.product.narrative_notes import MAX_NOTES, digest
from backend.subscriptions.feeds import public_link
from backend.subscriptions.store import KINDS
from backend.subscriptions.wechat_import import _feed_address


def _text(value, maximum=120):
    value = value if isinstance(value, str) else ''
    value = re.sub(r'https?://[^\s<>"\']+', '[链接已隐藏]', value, flags=re.I)
    return ''.join(c for c in value if ord(c) >= 32 and ord(c) != 127)[:maximum]


def _source(source):
    """Deliberately narrower than store.view_source and never includes raw XML."""
    return {key: source.get(key) for key in ('source_id', 'kind', 'active', 'acquisition_mode',
            'use_brief', 'use_narrative')} | {
                'name': _text(source.get('name')),
                'host': _text(source.get('host') or (urlsplit(source.get('feed_url') or '').hostname or ''))}


class AgentSources:
    def __init__(self, subscriptions, importer, werss, notes):
        self.subscriptions, self.importer, self.werss, self.notes = subscriptions, importer, werss, notes
        self._lock = threading.RLock()

    @staticmethod
    def _input(message, code='invalid_source_action'):
        return {'status': 'needs_input', 'message': message, 'code': code}

    def execute(self, action, args):
        if not isinstance(args, dict):
            return self._input('请提供要添加的订阅、文章链接或公众号名称。')
        with self._lock:
            if action == 'subscribe_rss' and set(args) <= {'url', 'kind'} and 'url' in args:
                return self._rss(args['url'], args.get('kind', 'auto'))
            if action == 'save_link' and set(args) == {'url', 'wechat'} and type(args['wechat']) is bool:
                return self._link(args['url'], args['wechat'])
            if action == 'search_wechat' and set(args) == {'query'}:
                return self._search(args['query'])
            if action == 'subscribe_wechat' and set(args) == {'search_id', 'candidate_id'}:
                return self._wechat(args['search_id'], args['candidate_id'])
        return self._input('这个信源操作的参数不完整，请重新发送订阅链接或公众号名称。')

    def _rss(self, url, kind):
        if not isinstance(kind, str) or kind not in KINDS | {'auto'}:
            return self._input('请选择公众号、播客、博客、Newsletter，或由订阅内容判断类型。')
        try:
            address = _feed_address(url)
        except (TypeError, ValueError):
            return self._input('请提供公开 HTTPS 的 RSS / Atom 链接。公众号单篇文章可以记录为阅读线索；本机服务请用公众号搜索或导出文件导入。', 'invalid_feed_url')
        with self.subscriptions.db() as db:
            existing = None
            for row in db.execute('SELECT payload FROM sources ORDER BY rowid'):
                saved = json.loads(row[0])
                try:
                    matches = bool(saved.get('feed_url') and _feed_address(saved['feed_url']) == address)
                except ValueError:
                    matches = False
                if matches:
                    existing = saved
                    break
        if existing:
            return {'status': 'completed', 'message': '这个订阅已经保存，保留已有设置。' +
                    ('当前仍为暂停状态。' if not existing['active'] else ''),
                    'source': _source(existing), 'created': False, 'reused': True,
                    'contents_imported': False, 'network_reads': 0}
        try:
            preview = self.importer.preview(mode='url', url=address)
            if preview.get('format') not in {'rss2', 'rss', 'atom'} or len(preview.get('candidates', [])) != 1:
                return self._input('这是订阅清单，尚未添加任何信源。请在导入入口选择要添加的项目，或发送一个独立 RSS / Atom 链接。', 'single_feed_required')
            result = self.importer.confirm_feed_for_agent(preview['preview_id'], kind=kind)
        except Exception:
            # Never echo an upstream exception, private URL, XML or credentials.
            return self._input('本次订阅未能验证或保存，没有自动重试、跳转或添加替代信源。请检查 RSS / Atom 地址，或改用导出文件导入。', 'feed_import_failed')
        source = result['sources'][0]
        counts = result.get('update_counts', {})
        return {'status': 'completed', 'message': '订阅已保存。首次读取的内容放入历史库，之后真正的新发布才进入订阅更新。',
                'source': _source(source), 'created': result['registered_count'] == 1,
                'reused': bool(result['reused_count']), 'contents_imported': result['contents_imported'],
                'imported_item_count': result['imported_item_count'], 'new_version_count': result['new_version_count'],
                'update_counts': counts, 'network_reads': 1,
                'body_status': 'feed_text_completeness_unverified'}

    def _link(self, url, wechat):
        if not isinstance(url, str) or not 1 <= len(url) <= 4000 or any(c.isspace() or ord(c) < 32 for c in url):
            return self._input('请发送一个完整的公开文章链接。', 'invalid_article_url')
        try:
            parsed = urlsplit(url)
            is_wechat = parsed.hostname == 'mp.weixin.qq.com'
            if wechat or is_wechat:
                if not is_wechat or not (parsed.path == '/s' or parsed.path.startswith('/s/')):
                    raise ValueError()
                # A short article ID needs no tracking query. Long article links
                # retain only the four observed public article identity fields.
                if parsed.path.startswith('/s/'):
                    parsed = parsed._replace(query='', fragment='')
                address = public_link(parsed.geturl())
                if not address or not address.startswith('https://'):
                    raise ValueError()
                wechat = True
            else:
                address = safe_url(url)
                if not address or not address.startswith('https://'):
                    raise ValueError()
            _feed_address(address) if not wechat else None
        except (TypeError, ValueError):
            return self._input('请发送不含账号密码或登录令牌的公开 HTTPS 文章链接。公众号长链接需要完整的文章身份信息。', 'invalid_article_url')
        host = urlsplit(address).hostname
        identifier = 'note-' + sha256(('agent-source-link\0' + address).encode()).hexdigest()[:24]
        title = '公众号文章链接（待阅读）' if wechat else '阅读链接（正文待取得）'
        text = title + '\n' + address
        comment = '用户提供的阅读链接；尚未取得或核验正文与发表时间。未订阅整个公众号，也未调用模型或发起正文采集。'
        # The deterministic identity and one existing notes transaction also
        # deduplicate submissions across AgentSources/server instances.
        try:
            with self.notes.db() as db:
                row = db.execute('SELECT * FROM notes WHERE id=?', (identifier,)).fetchone()
                if row:
                    note = self.notes._read(row)
                    reused = True
                else:
                    if db.execute('SELECT COUNT(*) FROM notes').fetchone()[0] >= MAX_NOTES:
                        return self._input('随记数量已达到当前上限，请先整理随记后再添加。', 'note_capacity')
                    note = {'id': identifier, 'kind': 'idea', 'text': text, 'comment': comment,
                            'created_at': self.notes.now(), 'note_hash': digest(text), 'source': None,
                            'source_start': None, 'source_end': None, 'playback_seconds': None,
                            'quote_kind': 'user_idea', 'market_denominator_eligible': False}
                    self.notes._insert(db, 'notes', note)
                    reused = False
        except Exception:
            return self._input('文章链接未能保存，请检查本机随记存储后重试；没有发起正文采集。', 'link_save_failed')
        return {'status': 'completed', 'message': ('这篇文章链接已记录，未重复添加。' if reused else '已记下这篇文章链接。') +
                '正文和发表时间待取得，尚未订阅整个公众号。', 'created': not reused, 'reused': reused,
                'note': {key: note[key] for key in ('id', 'kind', 'created_at', 'source')} |
                        {'host': host, 'body_status': 'link_only_not_article_body'},
                'subscribed_account': False, 'network_reads': 0}

    def _werss_config(self):
        state = self.werss.state()
        if not state.get('configured') or not state.get('enabled'):
            return {'status': 'needs_config', 'code': 'werss_not_configured',
                    'message': '需要先配置并运行自己的本机 WeRSS 服务。请在本机 config/werss.local.json 填写连接信息，不要把凭据发到对话里。',
                    'next_action': 'configure_werss'}
        return None

    def _werss_failure(self):
        state = self.werss.state()
        if state.get('connected') and state.get('wx_authorized') is False:
            return {'status': 'needs_config', 'code': 'wechat_authorization_required',
                    'message': 'WeRSS 已连接，微信公众平台尚未授权。请在公众号导入入口本人扫码，完成后可以继续在对话中添加。',
                    'next_action': 'authorize_wechat'}
        return {'status': 'needs_config', 'code': 'werss_unavailable',
                'message': '本机 WeRSS 连接或授权未能确认，请检查服务设置和微信公众平台授权。没有自动重试或扫码。',
                'next_action': 'check_werss'}

    def _search(self, query):
        if not isinstance(query, str) or not query.strip() or len(query) > 80:
            return self._input('请输入不超过80字的公众号名称。')
        problem = self._werss_config()
        if problem:
            return problem
        try:
            result = self.werss.search(query, offset=0)
        except Exception:
            return self._werss_failure()
        choices = [{'candidate_id': row['candidate_id'], 'name': _text(row.get('name')),
                    'description': _text(row.get('description'), 255),
                    'already_subscribed': row.get('already_subscribed') is True}
                   for row in result.get('candidates', [])[:5]]
        return {'status': 'needs_input', 'code': 'choose_wechat_account' if choices else 'no_wechat_candidates',
                'message': '请选择要添加的公众号。添加可能触发你自己的 WeRSS 服务已有的历史文章采集。' if choices else '本页没有取得可添加结果，可能与名称、授权或访问限制有关。',
                'search_id': result['search_id'], 'choices': choices, 'has_more': result.get('has_more') is True}

    def _wechat(self, search_id, candidate_id):
        if not isinstance(search_id, str) or not isinstance(candidate_id, str) or not search_id or not candidate_id:
            return self._input('请先搜索公众号，并从本次结果中选择一个。', 'wechat_selection_required')
        problem = self._werss_config()
        if problem:
            return problem
        try:
            result = self.werss.subscribe(search_id, candidate_id)
        except ValueError:
            state = self.werss.state()
            if not state.get('connected') or state.get('wx_authorized') is False:
                return self._werss_failure()
            return self._input('公众号尚未添加。搜索结果可能已过期，或服务授权未完成，请重新搜索并选择。', 'wechat_add_not_completed')
        except Exception:
            return self._werss_failure()
        if result.get('status') not in {'registered', 'reused'}:
            return {'status': 'uncertain', 'code': 'wechat_add_uncertain',
                    'message': '公众号添加结果尚未完全确认，没有重复发送添加请求。请检查自己的 WeRSS 服务，再恢复本地登记。',
                    'contents_imported': False}
        return {'status': 'completed', 'message': '公众号订阅已保存。当前只登记信源，文章需要读取服务已收集的内容后才能分析。',
                'source': _source(result['source']), 'created': result['status'] == 'registered',
                'reused': result['status'] == 'reused', 'contents_imported': False}
