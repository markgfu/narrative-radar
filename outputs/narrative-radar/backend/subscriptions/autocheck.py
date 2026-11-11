"""Page-driven, single-source RSS checks; no scheduler or background worker.

SQLite claims coordinate tabs and server instances. Read-only status never
contacts a source. The browser may stop future calls when hidden/closed; an
already accepted single read may complete and save its receipt.
"""
from datetime import datetime, timedelta
import json
import uuid

from .feeds import FeedReadError, aware_date
from .store import pack

INTERVAL_SECONDS = 300
LEASE_SECONDS = 300
SAFE_FAILURES = {'http_401', 'http_403', 'http_429', 'http_redirect',
                 'http_unavailable', 'network_unavailable', 'feed_read_or_parse_failed'}
BLOCK_REASONS = {'http_401': '订阅服务要求登录，请检查信源后手动重试',
                 'http_403': '订阅服务拒绝访问，已停止自动重复，请检查后手动重试',
                 'http_429': '订阅服务限制读取频率，已停止自动重复，请稍后手动重试',
                 'http_redirect': '订阅地址发生跳转，请核对正式RSS地址后手动重试'}


def _date(value):
    parsed = aware_date(value) if isinstance(value, str) else None
    return datetime.fromisoformat(parsed) if parsed else None


class SubscriptionAutoCheck:
    def __init__(self, store, manual_reader=None, auto_reader=None):
        self.store = store
        self.manual_reader = manual_reader or store.refresh
        self.auto_reader = auto_reader or (lambda sid: store.refresh(sid,
            acquisition='page_open_https_read', reuse_unchanged=True))
        with store.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS rss_check_state(
                source_id TEXT PRIMARY KEY, payload TEXT NOT NULL)''')

    def _now(self):
        value = _date(self.store.clock())
        if value is None:
            raise ValueError('RSS检查时间需要明确时区')
        return value

    @staticmethod
    def _id(source_id):
        if not isinstance(source_id, str) or not source_id or len(source_id) > 200 or source_id.strip() != source_id:
            raise ValueError('请选择有效的订阅')
        return source_id

    @staticmethod
    def _saved(db, source_id):
        row = db.execute('SELECT payload FROM rss_check_state WHERE source_id=?', (source_id,)).fetchone()
        return json.loads(row[0]) if row else {}

    @staticmethod
    def _put(db, source_id, saved):
        db.execute('INSERT INTO rss_check_state VALUES (?,?) ON CONFLICT(source_id) DO UPDATE SET payload=excluded.payload',
                   (source_id, pack(saved)))

    def _view(self, db, source, saved, now):
        sid = source['source_id']
        latest = db.execute('SELECT captured_at FROM reads WHERE source_id=? ORDER BY seq DESC LIMIT 1', (sid,)).fetchone()
        observed = _date(latest[0]) if latest else None
        finished, started = _date(saved.get('last_checked_at')), _date(saved.get('last_started_at'))
        last = max((d for d in (observed, finished) if d is not None), default=None)
        next_at = _date(saved.get('next_check_at'))
        if last is not None:
            after_observed = last + timedelta(seconds=INTERVAL_SECONDS)
            next_at = max((d for d in (next_at, after_observed) if d is not None))
        lease = _date(saved.get('lease_until'))
        inflight = bool(saved.get('claim_id') and lease and lease > now)
        if inflight:
            next_at = max((d for d in (next_at, lease) if d is not None))
        mode = source.get('acquisition_mode', 'remote_https' if source.get('feed_url') else 'xml_import_only')
        eligible = bool(source.get('active') and mode == 'remote_https' and source.get('feed_url'))
        blocked = bool(saved.get('blocked'))
        skipped = ('该订阅已暂停' if not source.get('active') else
                   '公众号本机服务需手动读取；自动检查不会登录或触发上游采集' if mode == 'werss_service' else
                   '文件导入来源没有可自动检查的RSS地址' if mode != 'remote_https' or not source.get('feed_url') else None)
        return {'source_id': sid, 'name': source['name'], 'active': bool(source.get('active')),
                'kind': source.get('kind'), 'mode': mode, 'acquisition_mode': mode,
                'eligible': eligible, 'due': bool(eligible and not blocked and not inflight and (next_at is None or next_at <= now)),
                'inflight': inflight, 'in_flight': inflight, 'blocked': blocked,
                'requires_manual_retry': blocked,
                'block_reason': BLOCK_REASONS.get(saved.get('failure_code'), '读取已暂停，请检查后手动重试') if blocked else None,
                'skip_reason': skipped, 'last_checked_at': last.isoformat() if last else None,
                'last_started_at': started.isoformat() if started else None,
                'next_check_at': next_at.isoformat() if next_at else None,
                'failure_code': saved.get('failure_code') if saved.get('failure_code') in SAFE_FAILURES else None,
                'failure_count': saved.get('failure_count', 0), 'last_result': saved.get('last_result', 'not_checked')}

    def state(self):
        now = self._now()
        with self.store.read_db() as db:
            sources = [json.loads(r[0]) for r in db.execute('SELECT payload FROM sources ORDER BY rowid')]
            rows = [self._view(db, s, self._saved(db, s['source_id']), now) for s in sources]
        return {'interval_seconds': INTERVAL_SECONDS, 'server_now': now.isoformat(),
                'mode': 'visible_page_only', 'sources': rows}

    def _claim(self, source_id, manual):
        self._id(source_id)
        now = self._now()
        with self.store.db() as db:
            source = self.store.source(db, source_id)
            saved = self._saved(db, source_id)
            view = self._view(db, source, saved, now)
            status = ('paused' if not source.get('active') else
                      'unsupported' if not manual and not view['eligible'] else
                      'in_flight' if view['inflight'] else
                      'blocked' if not manual and view['blocked'] else
                      'cooldown' if not manual and not view['due'] else None)
            if status:
                return None, {'status': status, 'checked': False, **view}
            token = uuid.uuid4().hex
            saved.update({'claim_id': token, 'last_started_at': now.isoformat(),
                          'lease_until': (now + timedelta(seconds=LEASE_SECONDS)).isoformat()})
            self._put(db, source_id, saved)
        return token, None

    def _finish(self, source_id, token, error=None):
        now = self._now()
        with self.store.db() as db:
            saved = self._saved(db, source_id)
            if saved.get('claim_id') != token:
                return self._view(db, self.store.source(db, source_id), saved, now)
            count = min(1000, saved.get('failure_count', 0) + 1) if error else 0
            terminal = bool(isinstance(error, FeedReadError) and error.terminal)
            code = error.code if isinstance(error, FeedReadError) and error.code in SAFE_FAILURES else 'network_unavailable'
            delay = min(3600, INTERVAL_SECONDS * 2 ** min(max(0, count - 1), 4))
            saved.update({'claim_id': None, 'lease_until': None,
                'last_checked_at': now.isoformat(), 'failure_count': count,
                'failure_code': code if error else None, 'blocked': terminal,
                'last_result': 'blocked' if terminal else 'failed' if error else 'ok',
                'next_check_at': (now + timedelta(seconds=delay)).isoformat()})
            self._put(db, source_id, saved)
            return self._view(db, self.store.source(db, source_id), saved, now)

    def check(self, source_id):
        token, skipped = self._claim(source_id, False)
        if skipped:
            return skipped
        try:
            report = self.auto_reader(source_id)
        except Exception as error:
            view = self._finish(source_id, token, error)
            return {'status': 'blocked' if view['blocked'] else 'failed', 'checked': True, **view}
        view = self._finish(source_id, token)
        return {'status': 'checked', 'checked': True, **view, 'report': report}

    def manual(self, source_id):
        token, skipped = self._claim(source_id, True)
        if skipped:
            return skipped
        try:
            report = self.manual_reader(source_id)
        except Exception as error:
            self._finish(source_id, token, error)
            raise
        self._finish(source_id, token)
        return report
