"""Manual free-source intake with replayable, append-only private evidence."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from backend.adapters.opencli_sources import OPENCLI_PLATFORMS
from backend.adapters.public_discussion import PROVIDERS, VERSION, capture, parse, plan, now

LABELS = {'network_permission_denied': '本机网络权限阻止连接，未收到平台响应',
          'opencli_unavailable': '本机未检测到 OpenCLI',
          'opencli_browser_unavailable': 'OpenCLI 守护进程或浏览器扩展未连接',
          'opencli_error': 'OpenCLI 读取失败，本轮未自动重试',
          'skipped_after_previous_refusal': '同轮前序请求已拒访或限流，后续请求已跳过',
          'dns_error': '域名解析失败，未收到平台响应',
          'auth_required': '来源要求登录，已停止', 'access_denied': '来源拒绝访问，已停止',
          'rate_limited': '来源限流，已停止', 'redirect_stopped': '来源要求跳转，本轮未跟随',
          'timeout': '连接或读取超时', 'transport_error': '网络连接未完成',
          'schema_error': '响应结构与接口契约不一致', 'deadline_exceeded': '达到本轮时限',
          'http_error': '来源返回错误状态', 'response_too_large': '响应超过读取上限',
          'non_public_address': '域名解析不是公开地址', 'unsupported_encoding': '响应编码暂不支持'}


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def hashed(value):
    return sha256(packed(value).encode()).hexdigest()


def connect(path):
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    return db


def load(db, row):
    payload = json.loads(row['payload'])
    if hashed(payload) != row['payload_hash'] or payload['id'] != row['id'] or payload['watch_id'] != row['watch_id']:
        raise ValueError('公开来源回执校验失败')
    if payload['plan']['adapter_version'] != VERSION:
        raise ValueError('此来源快照需要对应版本的解析器')
    docs, markets = [], []
    for meta in payload['responses']:
        if not meta.get('sha256'):
            continue
        saved = db.execute('SELECT body FROM responses WHERE run_id=? AND ordinal=?', (row['id'], meta['ordinal'])).fetchone()
        if not saved or sha256(saved['body']).hexdigest() != meta['sha256']:
            raise ValueError('公开来源原响应校验失败')
        try:
            d, m, _ = parse(payload['plan']['provider'], meta['kind'], saved['body'], meta['captured_at'], meta['url'])
        except (ValueError, KeyError, TypeError, AttributeError):
            if not any(f['code'] == 'schema_error' for f in payload['failures']):
                raise ValueError('公开来源解析无法复现') from None
            continue
        docs.extend(d); markets.extend(m)
    if docs != payload['documents'] or markets != payload['markets']:
        raise ValueError('公开来源正文与原响应不一致')
    return payload


def summary(payload):
    return {k: payload[k] for k in ('id', 'watch_id', 'definition_revision', 'status', 'started_at', 'finished_at', 'plan', 'model_calls', 'paid_api_calls')} | {
        'document_count': len(payload['documents']), 'market_count': len(payload['markets']),
        'request_count': len(payload['responses']), 'full_coverage': False,
        'failures': [{**f, 'message': LABELS.get(f['code'], '本轮读取停止，未自动重试')} for f in payload['failures']],
        'markets': payload['markets'], 'documents': [{k: d.get(k) for k in ('doc_id', 'title', 'platform', 'url', 'published_at', 'source_kind')} for d in payload['documents']]}


class PublicSources:
    def __init__(self, tracking=None, path=None, collector=capture, enabled=True, *, opencli_runner=None):
        self.tracking = tracking
        self.path = Path(path) if path else tracking.path.parent / 'public-sources.sqlite'
        self.collector, self.enabled = collector, enabled
        self.opencli_runner = opencli_runner
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(connect(self.path)) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS requests(request_id TEXT PRIMARY KEY, spec_hash TEXT NOT NULL,
                    provider TEXT NOT NULL, run_id TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS one_running ON requests(state) WHERE state='running';
                CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, watch_id TEXT NOT NULL, payload TEXT NOT NULL, payload_hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS responses(run_id TEXT, ordinal INTEGER, body BLOB NOT NULL, PRIMARY KEY(run_id,ordinal));
                CREATE TRIGGER IF NOT EXISTS runs_no_update BEFORE UPDATE ON runs BEGIN SELECT RAISE(ABORT,'immutable'); END;
                CREATE TRIGGER IF NOT EXISTS runs_no_delete BEFORE DELETE ON runs BEGIN SELECT RAISE(ABORT,'immutable'); END;
                CREATE TRIGGER IF NOT EXISTS responses_no_update BEFORE UPDATE ON responses BEGIN SELECT RAISE(ABORT,'immutable'); END;
                CREATE TRIGGER IF NOT EXISTS responses_no_delete BEFORE DELETE ON responses BEGIN SELECT RAISE(ABORT,'immutable'); END;
            ''')

    def _watch(self, id, expected_revision=None):
        if self.tracking:
            w = self.tracking.get_watch(id)
            if w['kind'] != 'topic':
                raise ValueError('请在个人叙事观察中采集材料')
        else:
            if id != '__probe__':
                raise ValueError('命令行诊断不绑定其他观察')
            w = {'id': id, 'revision': 0, 'kind': 'diagnostic'}
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision != w['revision']):
            raise ValueError('叙事观察已更新，请刷新后采集')
        return w

    def history(self, id):
        self._watch(id)
        rows = []
        with closing(connect(self.path)) as db:
            for row in db.execute('SELECT * FROM runs WHERE watch_id=? ORDER BY rowid DESC LIMIT 20', (id,)):
                try:
                    rows.append(summary(load(db, row)))
                except ValueError:
                    rows.append({'id': row['id'], 'status': 'integrity_error', 'document_count': None, 'market_count': None,
                                 'failures': [{'message': '保存的来源原件校验失败，不能当作零讨论'}]})
        return {'runs': rows, 'providers': PROVIDERS, 'enabled': self.enabled, 'model_calls': 0}

    def collect(self, id, expected_revision, provider, parameter, request_id):
        if not self.enabled:
            raise ValueError('当前工作区未启用外部采集')
        watch = self._watch(id, expected_revision)
        spec = plan(provider, parameter)
        if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{12,80}', request_id):
            raise ValueError('需要有效的采集请求编号')
        fingerprint = hashed({'watch': watch, 'plan': spec})
        run_id = 'public-' + uuid4().hex
        with closing(connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM requests WHERE request_id=?', (request_id,)).fetchone()
            if old:
                if old['spec_hash'] != fingerprint:
                    raise ValueError('同一请求编号不能用于不同采集范围')
                row = db.execute('SELECT * FROM runs WHERE id=?', (old['run_id'],)).fetchone()
                if row:
                    return {'run': summary(load(db, row)), 'reused': True}
                raise ValueError('原采集仍在执行或被中断，请先核对回执，勿重复请求')
            prior = db.execute('SELECT runs.payload FROM runs JOIN requests ON runs.id=requests.run_id WHERE requests.provider=?', (provider,)).fetchall()
            for row in prior:
                p = json.loads(row['payload'])
                if p['plan']['provider'] == provider and any(f['code'] in ('access_denied', 'auth_required', 'rate_limited') for f in p['failures']):
                    raise ValueError('该来源曾拒绝访问或限流，已保留暂停状态，需核对来源恢复情况')
            try:
                db.execute('INSERT INTO requests VALUES(?,?,?,?,?,?)', (request_id, fingerprint, provider, run_id, 'running', now()))
            except sqlite3.IntegrityError:
                raise ValueError('已有公开来源采集正在执行，请等待本轮回执') from None
        try:
            if provider in OPENCLI_PLATFORMS and self.collector is capture:
                result = capture(provider, parameter, opencli_runner=self.opencli_runner,
                                 private_dir=self.path.parent / 'opencli-originals' / run_id)
            else:
                result = self.collector(provider, parameter)
        except Exception:
            result = {'plan': spec, 'started_at': now(), 'finished_at': now(), 'status': 'failed', 'responses': [],
                      'documents': [], 'markets': [], 'failures': [{'code': 'collector_error', 'http_status': None}], 'model_calls': 0, 'paid_api_calls': 0}
        raws = []
        for i, response in enumerate(result['responses']):
            response['ordinal'] = i
            raw = response.pop('raw', None)
            if raw is not None:
                raws.append((run_id, i, raw))
        payload = {**result, 'id': run_id, 'watch_id': id, 'definition_revision': watch['revision'],
                   'definition_snapshot': watch, 'request_id': request_id}
        with closing(connect(self.path)) as db, db:
            db.executemany('INSERT INTO responses VALUES(?,?,?)', raws)
            db.execute('INSERT INTO runs VALUES(?,?,?,?)', (run_id, id, packed(payload), hashed(payload)))
            db.execute("UPDATE requests SET state='finished' WHERE request_id=?", (request_id,))
        from backend.product.news_materials import sync_saved
        return {'run': summary(payload), 'reused': False, 'shared_materials': sync_saved(self)}

    def document(self, id, run_id, doc_id):
        self._watch(id)
        if not isinstance(run_id, str) or not re.fullmatch(r'public-[a-f0-9]{32}', run_id) or not isinstance(doc_id, str) or len(doc_id) > 200:
            raise ValueError('原文编号无效')
        with closing(connect(self.path)) as db:
            row = db.execute('SELECT * FROM runs WHERE id=? AND watch_id=?', (run_id, id)).fetchone()
            if not row:
                raise ValueError('未找到属于当前观察的原文')
            payload = load(db, row)
            doc = next((d for d in payload['documents'] if d['doc_id'] == doc_id), None)
            if not doc:
                raise ValueError('此批次没有指定原文')
            return {'document': doc, 'available_at': payload['finished_at'], 'run_id': run_id}


def saved_documents(path, watch_id):
    """Read only; no DB creation and no collector invocation during a scan."""
    if not Path(path).is_file():
        return [], [], []
    documents, scopes, gaps = [], [], []
    with closing(connect(path)) as db:
        for row in db.execute('SELECT * FROM runs WHERE watch_id=? ORDER BY rowid DESC LIMIT 100', (watch_id,)):
            try:
                p = load(db, row)
                scopes.append({'kind': 'manual_public_source', 'batch_id': p['id'], 'provider': p['plan']['provider'],
                               'definition_revision': p['definition_revision'], 'plan': p['plan'], 'documents': len(p['documents']),
                               'status': p['status'], 'full_coverage': False, 'finalized_at': p['finished_at']})
                gaps.append({'batch': p['id'], 'gaps': ['手动读取的最新前缀样本，未执行完整来源面板。'] + [LABELS.get(f['code'], f['code']) for f in p['failures']]})
                # Polymarket is deliberately absent from text evidence.
                for d in p['documents']:
                    documents.append({**d, 'doc_id': d['doc_id'] + '@' + p['id'], 'available_at': p['finished_at'],
                        'availability_basis': 'manual_intake_completed_not_historical_public_availability',
                        'source_snapshot': {'batch_id': p['id'], 'definition_revision': p['definition_revision']}})
            except (ValueError, KeyError, TypeError):
                gaps.append({'batch': row['id'], 'gaps': ['公开来源原件校验失败，未作为零讨论。']})
    return documents, scopes, gaps
