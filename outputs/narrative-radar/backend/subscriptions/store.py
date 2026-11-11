"""Append-only content versions for a single local user's subscriptions."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import uuid
from urllib.parse import urlsplit

from .feeds import feed_url, fetch_feed, parse_feed, aware_date, FeedReadError
from .updates import SubscriptionUpdates, first_success, read_update_fields, empty_counts

BJC = timezone(timedelta(hours=8))
KINDS = {'blog', 'podcast', 'newsletter', 'wechat', 'other'}


def now_iso():
    return datetime.now(BJC).isoformat(timespec='microseconds')


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def short_text(value, maximum):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError('名称或标签为空或过长')
    return value.strip()


class SubscriptionStore:
    def __init__(self, path, clock=now_iso):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        with self.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS source_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id TEXT, recorded_at TEXT, payload TEXT);
                CREATE TABLE IF NOT EXISTS items(id TEXT PRIMARY KEY, source_id TEXT, first_seen TEXT);
                CREATE TABLE IF NOT EXISTS versions(item_id TEXT, version_id TEXT, captured_at TEXT,
                    payload TEXT, PRIMARY KEY(item_id,version_id));
                CREATE TABLE IF NOT EXISTS reads(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id TEXT, captured_at TEXT, payload TEXT);
            ''')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @contextmanager
    def read_db(self):
        """A stable read snapshot must never reserve the single writer slot."""
        db = sqlite3.connect(self.path.resolve().as_uri() + '?mode=ro', uri=True, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            yield db
        finally:
            db.close()

    @staticmethod
    def source(db, source_id):
        row = db.execute('SELECT payload FROM sources WHERE id=?', (source_id,)).fetchone()
        if row is None:
            raise ValueError('找不到该订阅')
        return json.loads(row[0])

    @staticmethod
    def view_source(s):
        # Private feed tokens/path/identity never enter the read API or brief.
        return {k: v for k, v in s.items() if k != 'feed_url'} | {
            'host': 'WeRSS本机服务' if s.get('acquisition_mode')=='werss_service' else urlsplit(s['feed_url']).hostname if s['feed_url'] else 'XML文件导入'}

    def add(self, name, kind, url, tags=None, use_brief=True, use_narrative=True):
        name = short_text(name, 120)
        if kind not in KINDS:
            raise ValueError('订阅类型不支持')
        if url is not None:
            url = feed_url(url)
        if not isinstance(tags or [], list) or len(tags or []) > 15:
            raise ValueError('标签必须是最多15个文字项')
        tags = list(dict.fromkeys(short_text(x, 40) for x in (tags or [])))
        if type(use_brief) is not bool or type(use_narrative) is not bool:
            raise ValueError('用途必须为布尔值')
        with self.db() as db:
            for row in db.execute('SELECT payload FROM sources'):
                if url is not None and json.loads(row[0])['feed_url'] == url:
                    raise ValueError('该订阅链接已经添加')
            stamp = self.clock()
            s = {'source_id': 'subscription-' + uuid.uuid4().hex[:16], 'name': name,
                 'kind': kind, 'feed_url': url, 'tags': tags, 'active': True,
                 'acquisition_mode': 'remote_https' if url else 'xml_import_only',
                 'use_brief': use_brief, 'use_narrative': use_narrative,
                 'registered_at': stamp, 'source_pool': 'personal_subscriptions'}
            db.execute('INSERT INTO sources VALUES (?,?)', (s['source_id'], pack(s)))
            db.execute('INSERT INTO source_events(source_id,recorded_at,payload) VALUES (?,?,?)',
                       (s['source_id'], stamp, pack(s)))
        return self.view_source(s)

    def pause(self, source_id, paused):
        if type(paused) is not bool:
            raise ValueError('暂停状态必须为布尔值')
        with self.db() as db:
            s = self.source(db, source_id)
            s['active'] = not paused
            db.execute('UPDATE sources SET payload=? WHERE id=?', (pack(s), source_id))
            db.execute('INSERT INTO source_events(source_id,recorded_at,payload) VALUES (?,?,?)',
                       (source_id, self.clock(), pack(s)))
        return self.view_source(s)

    def list(self):
        with self.read_db() as db:
            update_view = SubscriptionUpdates(self).snapshot(db=db)
            result = []
            for row in db.execute('SELECT payload FROM sources ORDER BY rowid'):
                s = json.loads(row[0])
                last = db.execute('SELECT captured_at,payload FROM reads WHERE source_id=? ORDER BY seq DESC LIMIT 1',
                                  (s['source_id'],)).fetchone()
                view = self.view_source(s)
                view['last_read'] = None if last is None else {'captured_at': last[0], **json.loads(last[1])}
                view['update_baseline'] = update_view['sources'].get(s['source_id'])
                result.append(view)
            return result

    def failure(self, source_id, code):
        with self.db() as db:
            self.source(db, source_id)
            db.execute('INSERT INTO reads(source_id,captured_at,payload) VALUES (?,?,?)',
                       (source_id, self.clock(), pack({'status': 'failed', 'error_code': code,
                        'coverage': 'unknown_not_zero_discussion'})))

    def ingest(self, source_id, raw, acquisition='user_feed_xml'):
        with self.read_db() as db:
            s = self.source(db, source_id)
        if not s['active']:
            raise ValueError('该订阅已暂停')
        rows, report = parse_feed(raw, s['feed_url'] or '')
        # Save the exact XML privately; content versions cannot overwrite one another.
        directory = self.path.parent / 'raw'
        capture_id = uuid.uuid4().hex
        created, revisions = 0, 0
        with self.db() as db:
            # Check again after parsing/network work: pausing a source while a
            # request is in flight must prevent the eventual content commit.
            s = self.source(db, source_id)
            if not s['active']:
                raise ValueError('该订阅已暂停')
            stamp = self.clock()
            baseline = first_success(db, source_id)
            directory.mkdir(exist_ok=True)
            (directory / (capture_id + '.xml')).write_bytes(raw)
            new_intake, revised_ids = [], []
            for item in rows:
                item_id = 'subscription-item-' + sha256((source_id + '\0' + item['provider_id']).encode()).hexdigest()[:24]
                payload = {k: v for k, v in item.items() if k != 'provider_id'}
                version_id = sha256(pack(payload).encode()).hexdigest()
                new = db.execute('INSERT OR IGNORE INTO items VALUES (?,?,?)', (item_id, source_id, stamp)).rowcount
                created += new
                changed = db.execute('INSERT OR IGNORE INTO versions VALUES (?,?,?,?)',
                                     (item_id, version_id, stamp, pack(payload))).rowcount
                revisions += changed
                if new:
                    new_intake.append({'item_id': item_id, 'version_id': version_id,
                                       'published_at': payload.get('published_at')})
                elif changed:
                    revised_ids.append(item_id)
            report = {**report, 'status': 'ok', 'acquisition': acquisition, 'new_items': created,
                      'new_versions': revisions, 'feed_sha256': sha256(raw).hexdigest(),
                      'capture_id': capture_id, 'coverage': 'visible_feed_items_only_not_full_history',
                      'narrative_analysis_completed': False,
                      **read_update_fields(baseline, new_intake, revised_ids, stamp)}
            db.execute('INSERT INTO reads(source_id,captured_at,payload) VALUES (?,?,?)',
                       (source_id, stamp, pack(report)))
        from backend.product.news_materials import sync_saved
        shared = sync_saved(self)
        return {**report, 'shared_materials': shared} if shared is not None else report

    def unchanged(self, source_id, raw, acquisition):
        """Append a new observation, reusing only hash-verified saved XML.

        No intake memberships or old content/read rows are changed. A missing
        or damaged original capture falls back to a normal fresh ingest.
        """
        fingerprint = sha256(raw).hexdigest()
        with self.db() as db:
            source = self.source(db, source_id)
            if not source['active']:
                raise ValueError('该订阅已暂停')
            baseline = first_success(db, source_id)
            if baseline is None:
                return None
            for row in db.execute('SELECT payload FROM reads WHERE source_id=? ORDER BY seq DESC', (source_id,)):
                prior = json.loads(row[0])
                capture = prior.get('capture_id', '')
                if (prior.get('status') != 'ok' or prior.get('feed_sha256') != fingerprint
                        or not isinstance(capture, str) or not re.fullmatch(r'[a-f0-9]{32}', capture)):
                    continue
                try:
                    saved = (self.path.parent / 'raw' / (capture + '.xml')).read_bytes()
                    if sha256(saved).hexdigest() != fingerprint:
                        continue
                except OSError:
                    continue
                stamp = self.clock()
                report = {k: prior[k] for k in ('format', 'entry_count', 'parsed_rows',
                    'entry_limit_reached', 'full_history_verified') if k in prior}
                report.update({'status': 'ok', 'acquisition': acquisition, 'new_items': 0,
                    'new_versions': 0, 'feed_sha256': fingerprint, 'capture_id': capture,
                    'raw_capture_reused': True, 'unchanged': True,
                    'coverage': 'visible_feed_items_only_not_full_history',
                    'narrative_analysis_completed': False,
                    **read_update_fields(baseline, [], [], stamp)})
                db.execute('INSERT INTO reads(source_id,captured_at,payload) VALUES (?,?,?)',
                    (source_id, stamp, pack(report)))
                return report
        return None

    def refresh(self, source_id, fetcher=fetch_feed, *, acquisition='manual_https_read', reuse_unchanged=False):
        with self.read_db() as db:
            s = self.source(db, source_id)
        if not s['active']:
            raise ValueError('该订阅已暂停')
        if not s['feed_url']:
            raise ValueError('该信源仅用于文件导入，请选择“导入订阅XML”')
        try:
            raw = fetcher(s['feed_url'])
            if reuse_unchanged:
                reused = self.unchanged(source_id, raw, acquisition)
                if reused is not None:
                    return reused
            return self.ingest(source_id, raw, acquisition)
        except Exception as e:
            # URL paths, tokens, XML, headers and provider messages stay out of logs.
            code = e.code if isinstance(e, FeedReadError) else 'feed_read_or_parse_failed' if isinstance(e, ValueError) else 'network_unavailable'
            self.failure(source_id, code)
            raise FeedReadError('订阅读取失败：请检查正式HTTPS/RSS地址、登录要求或网络；覆盖状态未知',
                code, terminal=isinstance(e, FeedReadError) and e.terminal) from None

    def digest(self, cadence='daily', as_of=None):
        if cadence not in {'daily', 'weekly'}:
            raise ValueError('请选择日报或周报')
        stamp = as_of or self.clock()
        normalized = aware_date(stamp)
        if not normalized:
            raise ValueError('截止时间需要明确时区')
        end = datetime.fromisoformat(normalized).astimezone(BJC)
        start = end.replace(hour=0, minute=0, second=0, microsecond=0)
        if cadence == 'weekly':
            start -= timedelta(days=6)
        entries, library_entries, outside, missing_time, coverage = [], [], 0, 0, []
        with self.read_db() as db:
            update_view = SubscriptionUpdates(self).snapshot(end.isoformat(), db=db)
            # Respect actual registration/setting availability for older report cutoffs.
            sources = {}
            for row in db.execute('SELECT source_id,recorded_at,payload FROM source_events ORDER BY seq'):
                if datetime.fromisoformat(row[1]) <= end:
                    sources[row[0]] = json.loads(row[2])
            sources = {k: v for k, v in sources.items() if v['use_brief']}
            for sid, s in sources.items():
                prior = [r for r in db.execute('SELECT captured_at,payload FROM reads WHERE source_id=? ORDER BY seq', (sid,))
                         if datetime.fromisoformat(r[0]) <= end]
                last = prior[-1] if prior else None
                latest = json.loads(last[1]) if last else None
                # Previous success alone is not evidence the source was checked this period.
                checked_in_window = bool(last and datetime.fromisoformat(last[0]) >= start)
                coverage.append({'source_id': sid, 'name': s['name'], 'active': s['active'],
                                 'last_checked_at': last[0] if last else None,
                                 'checked_in_window': checked_in_window,
                                 'status': latest['status'] if latest else 'not_checked',
                                 'update_baseline': update_view['sources'].get(sid),
                                 'full_history_verified': False})
            for item in db.execute('SELECT * FROM items ORDER BY first_seen,id'):
                if item['source_id'] not in sources:
                    continue
                seen = datetime.fromisoformat(item['first_seen'])
                if not start <= seen <= end:
                    continue
                versions = [r for r in db.execute('SELECT captured_at,payload,version_id FROM versions WHERE item_id=? ORDER BY captured_at,rowid',
                            (item['id'],)) if datetime.fromisoformat(r[0]) <= end]
                if not versions:
                    continue
                v = versions[-1]
                payload = json.loads(v[1])
                s = sources[item['source_id']]
                published = aware_date(payload['published_at'])
                if not published:
                    missing_time += 1
                elif not start <= datetime.fromisoformat(published) <= end:
                    outside += 1
                classification = update_view['items'].get(item['id'], {})
                entry = {**payload, 'item_id': item['id'], 'version_id': v[2],
                    'source_name': s['name'], 'kind': s['kind'], 'tags': s['tags'],
                    'first_seen': item['first_seen'], 'captured_at': v[0],
                    'excerpt': payload['body'][:400], 'excerpt_truncated': len(payload['body']) > 400,
                    **classification}
                library_entries.append(entry)
                if classification.get('is_subscription_update'):
                    entries.append(entry)
        period_counts = empty_counts()
        for entry in library_entries:
            state = entry.get('subscription_state', 'unclassified_legacy')
            period_counts[state] += 1
            period_counts['revised_existing_item'] += int(entry.get('latest_version_is_revision', False))
        return {'mode': 'deterministic_subscription_excerpt_brief_not_model_synthesis',
                'cadence': cadence, 'as_of': end.isoformat(), 'window_start': start.isoformat(),
                'window_basis': 'new_publication_after_first_successful_baseline_observed_in_window',
                'source_pool': 'personal_subscriptions', 'items': entries, 'coverage': coverage,
                'count': len(entries), 'library_items': library_entries,
                'library_item_count': len(library_entries), 'update_counts': period_counts,
                'update_policy_version': update_view['update_policy_version'],
                'publication_outside_window': outside,
                'publication_time_unknown': missing_time, 'A_S_G_enabled': False,
                'model_calls': 0, 'narrative_candidates_created': 0}


def brief_text(d):
    title = '订阅日报' if d['cadence'] == 'daily' else '订阅周报'
    lines = [title + '（原文摘录版）', '截止：' + d['as_of'],
             '范围：' + d['window_start'] + ' 至截止时间首次收录、且在首次成功读取基线之后发布的订阅更新。',
             '首次导入为历史内容；旧文补录、修订和发表时间待核的内容不计新一期。',
             '此处展示订阅原文摘录，未生成模型综述、情绪指标或ETF影响判断。',
             f"订阅更新{d['count']}条；本期历史及待核收录{d.get('library_item_count', d['count']) - d['count']}条。", '']
    for i, item in enumerate(d['items'], 1):
        lines += [f"{i}. {item['title']}｜{item['source_name']}",
                  '发表：' + (item['published_at'] or '未知（未补年份或时区）'),
                  '首次收录：' + item['first_seen'],
                  '内容：' + ('订阅摘要' if item['body_kind'] == 'feed_description_or_summary' else 'feed文字，完整性未核验'),
                  '摘录：' + (item['excerpt'] or '无文字字段') + ('……（摘录截取）' if item['excerpt_truncated'] else ''),
                  '原文：' + (item['url'] or '链接未取得或含参数，暂不公开展示'),
                  '引用身份：' + item['item_id'] + ' / ' + item['version_id'][:12], '']
    lines += ['信源读取状态（成功仅指读取当次feed，不代表全部历史覆盖）']
    for s in d['coverage']:
        lines.append(f"{s['name']}：{s['status']}；本期检查={'是' if s['checked_in_window'] else '否'}；启用={'是' if s['active'] else '否'}")
    return '\n'.join(lines)
