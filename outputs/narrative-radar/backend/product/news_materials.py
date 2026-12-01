"""Shared, rebuildable index of saved news. Collection policies stay with owners.

Bodies are content-addressed; observations retain each original receipt. Reads
revalidate originals and current subscription purposes. This module never fetches
a URL, runs a model, grants publication eligibility or edits an upstream store.
"""
from contextlib import closing
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import threading
from urllib.parse import urlsplit, urlunsplit

from backend.adapters.opencli_sources import OPENCLI_PLATFORMS, read_original

CN = timezone(timedelta(hours=8))
VERSION = 'shared-news-materials-v1'
KINDS = {'daily', 'public', 'subscription', 'channels', 'agent'}


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return sha256(value.encode('utf8')).hexdigest()


def instant(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed if parsed.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None


def article_url(value):
    # Do not guess tracking parameters, redirects or publisher equivalence.
    try:
        parts = urlsplit(value)
        if parts.scheme not in {'http', 'https'} or not parts.hostname or parts.username or parts.password:
            return None
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, parts.query, ''))
    except (ValueError, TypeError, AttributeError):
        return None


def publication_day(row):
    published = instant(row.get('published_at'))
    if published:
        return published.astimezone(CN).date().isoformat()
    kind = row['origin']['kind']
    if ((kind == 'daily' and row.get('publication_precision') == 'day')
            or (kind == 'channels' and row.get('publication_status') == 'published_in_day')):
        return row.get('published_date')
    return None


def material_version(platform, url, body_hash, *, source_identity=None, origin=None):
    identity = article_url(url) or platform + ':' + str(source_identity or pack(origin))
    return 'material-' + digest(pack([platform, identity, body_hash]))[:32]


def sync_saved(owner):
    """A derived-index failure must not relabel a successful original capture."""
    hub = getattr(owner, 'materials', None)
    if hub is None:
        return None
    try:
        return hub.sync()
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
        return {'status': 'index_unavailable', 'originals_preserved': True, 'external_requests': 0}


class NewsMaterials:
    def __init__(self, path, *, daily=None, public=None, subscriptions=None, registry=None, settings=None, agent=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.daily, self.public, self.subscriptions = daily, public, subscriptions
        self.registry, self.settings = registry, settings
        self.jobs = None
        self.agent = agent
        self.lock = threading.RLock()
        with closing(self.db()) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS bodies(hash TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY, kind TEXT NOT NULL, receipt TEXT NOT NULL, hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS observations(id TEXT PRIMARY KEY, batch_id TEXT NOT NULL,
                    version_id TEXT NOT NULL, body_hash TEXT NOT NULL, payload TEXT NOT NULL, hash TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS observations_batch ON observations(batch_id);
                CREATE INDEX IF NOT EXISTS observations_version ON observations(version_id);
                CREATE TABLE IF NOT EXISTS sync_attempts(id TEXT PRIMARY KEY, sequence INTEGER NOT NULL);
            ''')
            for table in ('bodies', 'batches', 'observations'):
                for operation in ('UPDATE', 'DELETE'):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'immutable shared material'); END")

    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def _commit(self, kind, key, receipt, rows):
        batch_id = kind + ':' + key
        raw_receipt = pack(receipt)
        with closing(self.db()) as db, db:
            old = db.execute('SELECT * FROM batches WHERE id=?', (batch_id,)).fetchone()
            if old:
                if old['hash'] != digest(raw_receipt) or old['receipt'] != raw_receipt:
                    raise ValueError('共享资料的原始批次回执已变化')
                return
            for row in rows:
                body = row.get('body')
                if not isinstance(body, str) or digest(body) != row.get('body_hash'):
                    raise ValueError('共享资料正文哈希校验失败')
                # Empty candidates remain in the batch receipt, not text evidence.
                if not body:
                    continue
                url = article_url(row.get('url'))
                platform = row.get('platform') or 'news'
                origin = row['origin']
                version = material_version(platform, url, row['body_hash'],
                                           source_identity=row.get('source_identity'), origin=origin)
                value = {k: v for k, v in row.items() if k != 'body'}
                value.update(material_id=version, url=url, platform=platform,
                             metric_eligible=False, research_denominator_eligible=False,
                             daily_publish_eligible=False, narrative_accepted=False)
                raw = pack(value)
                obs_id = 'observation-' + digest(pack([batch_id, origin]))
                db.execute('INSERT OR IGNORE INTO bodies VALUES(?,?)', (row['body_hash'], body))
                db.execute('INSERT INTO observations VALUES(?,?,?,?,?,?)',
                           (obs_id, batch_id, version, row['body_hash'], raw, digest(raw)))
            db.execute('INSERT INTO batches VALUES(?,?,?,?)', (batch_id, kind, raw_receipt, digest(raw_receipt)))

    def _daily_batch(self, run_id):
        view = self.daily.view(run_id)
        run = view['run']
        if run['status'] not in {'completed', 'partial', 'failed', 'interrupted'}:
            return None
        rows = []
        for ref in view['documents']:
            doc = self.daily.document(run_id, ref['document_id'])
            rows.append({**doc, 'platform': doc.get('platform') or 'news',
                'available_at': run.get('finished_at') or doc.get('available_at'),
                'origin': {'kind': 'daily', 'run_id': run_id, 'document_id': doc['document_id']}})
        return {'run': run, 'coverage': view['coverage'], 'gaps': view['gaps']}, rows

    def _public_batch(self, run_id):
        from backend.product.public_sources import connect, load
        with closing(connect(self.public.path)) as db:
            row = db.execute('SELECT * FROM runs WHERE id=?', (run_id,)).fetchone()
            if not row:
                raise ValueError('公开采集批次缺失')
            value = load(db, row)
        # Diagnostic and market-price observations are not textual evidence.
        rows = [] if value['watch_id'] == '__probe__' else [{**d, 'available_at': value['finished_at'],
            'origin': {'kind': 'public', 'run_id': run_id, 'watch_id': value['watch_id'], 'doc_id': d['doc_id']}}
            for d in value['documents']]
        receipt = {k: value[k] for k in ('id', 'watch_id', 'definition_revision', 'plan', 'status', 'started_at', 'finished_at', 'failures')}
        receipt.update(document_count=len(value['documents']), market_count=len(value['markets']), coverage_complete=False)
        return receipt, rows

    def _subscription_batch(self, key, cache=None):
        from backend.subscriptions.browse import SubscriptionBrowser
        item_id, version_id = key.split(':', 1)
        browser = SubscriptionBrowser(self.subscriptions)
        with closing(browser._db()) as db:
            db.execute('BEGIN')
            item = db.execute('SELECT * FROM items WHERE id=?', (item_id,)).fetchone()
            version = db.execute('SELECT * FROM versions WHERE item_id=? AND version_id=?', (item_id, version_id)).fetchone()
            if not item or not version:
                raise ValueError('订阅版本缺失')
            source = browser._source(db, item['source_id'])
            doc = browser._version(version)
            _, proof = browser._original(db, source, item, version, doc, cache if cache is not None else {})
            if not proof:
                raise ValueError('订阅版本无法从保存的原始XML复现')
        row = {**doc, 'source_name': source['name'], 'source_kind': 'saved_subscription_text',
               'platform': 'wechat' if source['kind'] == 'wechat' else 'news',
               'captured_at': version['captured_at'], 'available_at': version['captured_at'],
               'raw_sha256': proof['feed_sha256'], 'subscription_source_id': source['source_id'],
               'origin': {'kind': 'subscription', 'source_id': source['source_id'], 'item_id': item_id, 'version_id': version_id}}
        return {'source_id': source['source_id'], 'proof': proof, 'coverage_complete': False}, [row]

    def _load(self, kind, key, cache=None):
        return getattr(self, '_' + kind + '_batch')(key, cache) if kind == 'subscription' else getattr(self, '_' + kind + '_batch')(key)

    def _channels_batch(self, job_id):
        from backend.product.sector_news_channels import SectorNewsChannels
        job = self.jobs.get(job_id)
        if not (job.get('channel_collection') or {}).get('available'):
            return None
        collection = SectorNewsChannels.public_result(self.jobs.channel_materials(job_id))
        rows = [{**row, 'platform': OPENCLI_PLATFORMS.get(row['method_id'], {}).get('platform',
                     row['method_id'] if row['method_id'] in {'x', 'xueqiu', 'xiaohongshu'} else 'news'),
                 'origin': {'kind': 'channels', 'job_id': job_id, 'document_id': row['id']}}
                for row in collection['materials']]
        return {'job_id': job_id, 'collection_sha256': digest(pack(collection)), 'counts': collection['counts'],
                'methods': collection['methods'], 'coverage_complete': False}, rows

    def _agent_batch(self, batch_id):
        path = Path(self.agent.path)
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            row = db.execute('SELECT payload,payload_hash FROM opencli_batches WHERE id=?', (batch_id,)).fetchone()
        if not row or digest(row[0]) != row[1]:
            raise ValueError('OpenCLI 助手采集批次校验失败')
        batch = json.loads(row[0])
        if batch['id'] != batch_id or batch['platform'] not in OPENCLI_PLATFORMS:
            raise ValueError('OpenCLI 助手采集批次不匹配')
        base = path.parent / 'opencli-originals' / batch_id
        verified = set()
        for request in batch['requests']:
            for file_key, hash_key in (('private_response_file', 'response_sha256'), ('markdown_file', 'markdown_sha256')):
                if name := request.get(file_key):
                    checksum = request[hash_key]
                    read_original(base, name, checksum)
                    verified.add(checksum)
        rows = []
        platform = OPENCLI_PLATFORMS[batch['platform']]['platform']
        for position, record in enumerate(batch['records']):
            if (digest(record['body']) != record['body_hash'] or record.get('platform') != platform
                    or (verified and record.get('raw_sha256') not in verified)):
                raise ValueError('OpenCLI 助手采集正文校验失败')
            public = {k: v for k, v in record.items() if k not in {'private_response_file', 'markdown_file'}}
            rows.append({**public, 'body_complete': False, 'source_identity': record['id'],
                         'origin': {'kind': 'agent', 'batch_id': batch_id, 'document_id': record['id'], 'position': position}})
        return {'batch_id': batch_id, 'platform': platform, 'payload_hash': row[1],
                'coverage_complete': False, 'document_count': len(rows)}, rows

    def sync(self, limit=200):
        """Index bounded missing saved batches, newest first; repeat to backfill."""
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('资料同步上限需为1至1000')
        with self.lock:
            with closing(self.db()) as db:
                known = {row[0] for row in db.execute('SELECT id FROM batches')}
                attempts = dict(db.execute('SELECT id,sequence FROM sync_attempts'))
            candidates = []
            for kind, owner, sql in (
                ('daily', self.daily, 'SELECT run_id AS id FROM sector_runs ORDER BY rowid DESC'),
                ('public', self.public, 'SELECT id FROM runs ORDER BY rowid DESC'),
                ('channels', self.jobs, 'SELECT job_id AS id FROM online_jobs ORDER BY rowid DESC'),
                ('agent', self.agent, 'SELECT id FROM opencli_batches ORDER BY rowid DESC'),
                ('subscription', self.subscriptions, "SELECT item_id || ':' || version_id AS id FROM versions ORDER BY rowid DESC")):
                if owner is None or not owner.path.is_file():
                    continue
                with closing(sqlite3.connect(owner.path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
                    if kind == 'agent' and not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='opencli_batches'").fetchone():
                        continue
                    candidates.extend((kind, row[0]) for row in db.execute(sql) if kind + ':' + row[0] not in known)
            candidates.sort(key=lambda r: attempts.get(r[0] + ':' + r[1], -1))
            sequence = max(attempts.values(), default=0)
            errors, indexed, pending, cache = [], 0, 0, {}
            for kind, key in candidates[:limit]:
                try:
                    batch = self._load(kind, key, cache)
                    if batch is None:
                        pending += 1
                        continue
                    self._commit(kind, key, *batch)
                    indexed += 1
                except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
                    errors.append({'kind': kind, 'batch_id': key, 'code': 'original_verification_failed'})
                finally:
                    sequence += 1
                    with closing(self.db()) as db, db:
                        db.execute('INSERT OR REPLACE INTO sync_attempts VALUES(?,?)', (kind + ':' + key, sequence))
            return {**self.status(), 'indexed_batches': indexed, 'remaining_batches': max(0, len(candidates) - limit),
                    'pending_batches': pending, 'errors': errors, 'external_requests': 0, 'model_calls': 0}

    def status(self):
        with closing(self.db()) as db:
            return {'schema_version': VERSION, 'batches': db.execute('SELECT COUNT(*) FROM batches').fetchone()[0],
                    'body_count': db.execute('SELECT COUNT(*) FROM bodies').fetchone()[0],
                    'material_versions': db.execute('SELECT COUNT(DISTINCT version_id) FROM observations').fetchone()[0],
                    'observations': db.execute('SELECT COUNT(*) FROM observations').fetchone()[0],
                    'by_kind': {r[0]: r[1] for r in db.execute('SELECT kind,COUNT(*) FROM batches GROUP BY kind')},
                    'coverage_complete': False, 'research_denominator_eligible': False}

    def catalog(self, sector_id=None):
        """Project existing owners' configurations; never create a competing list."""
        from backend.adapters.public_discussion import PROVIDERS
        result = {'schema_version': VERSION, 'public_providers': PROVIDERS,
                  'subscriptions': self.subscriptions.list() if self.subscriptions else [],
                  'collection_list': self.registry.snapshot() if self.registry else None}
        if sector_id is not None and self.settings is not None:
            result['daily_settings'] = self.settings.view(sector_id)
        return result

    def documents(self, *, purpose='narrative', limit=1500, cutoff=None, day=None, material_id=None,
                  origin=None, refresh=True):
        if purpose not in {'narrative', 'brief'} or type(limit) is not int or not 1 <= limit <= 1500:
            raise ValueError('资料用途或读取上限不合法')
        cutoff = instant(cutoff) if cutoff else datetime.now(CN)
        if cutoff is None:
            raise ValueError('资料截止时间需要时区')
        sync = self.sync() if refresh else {**self.status(), 'errors': []}
        permissions = {s['source_id']: s for s in self.subscriptions.list()} if self.subscriptions else {}
        errors, verified, originals, groups, raw_cache = list(sync['errors']), {}, {}, {}, {}
        with closing(self.db()) as db:
            # Filtering runs over metadata first; expensive original reads are
            # bounded by distinct versions and explicitly reported when omitted.
            statement = 'SELECT o.*,b.body FROM observations o JOIN bodies b ON o.body_hash=b.hash'
            where, args = (' WHERE o.version_id=?', (material_id,)) if material_id else ('', ())
            candidates = db.execute(statement + where + ' ORDER BY o.rowid DESC', args).fetchall()
        omitted = unknown_availability = future_availability = purpose_excluded = 0
        for saved in candidates:
            try:
                value = json.loads(saved['payload'])
                if digest(saved['payload']) != saved['hash'] or digest(saved['body']) != saved['body_hash'] or value['body_hash'] != saved['body_hash']:
                    raise ValueError('共享资料校验失败')
                observed_origin = value['origin']; kind, key = saved['batch_id'].split(':', 1)
                if (origin is not None and observed_origin != origin) or (day is not None and publication_day(value) != day):
                    continue
                available = instant(value.get('available_at'))
                if not available:
                    unknown_availability += 1
                    continue
                if available > cutoff:
                    future_availability += 1
                    continue
                subscription_id = observed_origin.get('source_id') if kind == 'subscription' else value.get('subscription_source_id')
                if subscription_id:
                    source = permissions.get(subscription_id, {})
                    if not source.get('active') or not source.get('use_' + purpose):
                        purpose_excluded += 1
                        continue
                if saved['version_id'] not in groups and len(groups) >= limit:
                    omitted += 1
                    continue
                if verified.get(saved['batch_id']) is False:
                    continue
                if saved['batch_id'] not in verified:
                    batch = self._load(kind, key, raw_cache)
                    if batch is None:
                        raise ValueError('采集尚未结束')
                    receipt, rows = batch
                    with closing(self.db()) as db:
                        stored = db.execute('SELECT * FROM batches WHERE id=?', (saved['batch_id'],)).fetchone()
                    if digest(stored['receipt']) != stored['hash'] or pack(receipt) != stored['receipt']:
                        raise ValueError('原始回执变化')
                    originals[saved['batch_id']] = {pack(r['origin']): r for r in rows}
                    verified[saved['batch_id']] = True
                original = originals[saved['batch_id']][pack(observed_origin)]
                if original['body'] != saved['body'] or any(original.get(k) != value.get(k) for k in
                        ('published_at', 'published_date', 'available_at', 'captured_at', 'body_complete', 'source_kind', 'raw_sha256')):
                    raise ValueError('原始正文变化')
                # Keep every observation's metadata rather than merging claims
                # about publication, authorship or body completeness.
                groups.setdefault(saved['version_id'], []).append({**value, 'body': saved['body']})
            except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
                verified[saved['batch_id']] = False
                errors.append({'batch_id': saved['batch_id'], 'code': 'original_verification_failed'})
        docs = []
        for version, observations in groups.items():
            observations.sort(key=lambda r: instant(r['available_at']))
            first = observations[0]
            docs.append({**first, 'doc_id': version,
                         'source_snapshot': {'kind': VERSION, 'material_id': version,
                           'origins': [{k: r.get(k) for k in ('origin', 'published_at', 'captured_at', 'available_at', 'source_name', 'source_kind', 'body_complete')} for r in observations]}})
        return {'documents': docs, 'errors': list({pack(e): e for e in errors}.values()), 'sync': sync,
                'omitted_observations': omitted, 'unknown_availability': unknown_availability,
                'future_availability': future_availability, 'purpose_excluded_observations': purpose_excluded,
                'external_requests': 0, 'model_calls': 0}

    def daily_context(self, scope):
        """Reusable leads only. Existing search/date/quote/review gates still apply."""
        from backend.product.sector_news_settings import allowed_url
        if not scope.get('collection_settings'):
            return {'documents': [], 'reason': 'no_frozen_source_selection', 'external_requests': 0}
        result = self.documents(purpose='brief')
        terms = scope.get('theme_terms', [])
        weixin_selected = 'weixin_opencli' in ((scope['collection_settings'].get('channels') or {}).get('method_ids') or [])
        rows = []
        for doc in result['documents']:
            from_opencli = doc['platform'] == 'wechat' and doc.get('origin', {}).get('kind') in {'channels', 'agent'}
            if (doc['platform'] not in {'news', 'wechat'} or not doc['url']
                    or (not (from_opencli and weixin_selected) and not allowed_url(scope, doc['url']))
                    or publication_day(doc) != scope['day']
                    or not doc.get('published_at') and doc['origin']['kind'] != 'daily'
                    or not any(term.casefold() in (doc.get('title', '') + doc['body']).casefold() for term in terms)):
                continue
            rows.append({k: doc.get(k) for k in ('material_id', 'title', 'url', 'published_at', 'body_hash', 'source_snapshot')})
        return {'documents': rows[:12], 'omitted': max(0, len(rows) - 12), 'errors': result['errors'],
                'external_requests': 0, 'daily_publish_eligible': False,
                'policy': 'saved_leads_only_recheck_with_existing_search_page_date_quote_and_semantic_review'}
