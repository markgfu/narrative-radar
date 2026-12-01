"""Source-separated claim stance, exact evidence reviews and immutable snapshots.

No model, collection, research eligibility promotion or legacy label conversion.
The observation is the saved sample, never the population of investors.
"""
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import threading

from backend.adapters.opencli_sources import OPENCLI_PLATFORMS

RULE = 'claim-source-comparison-v2'
PLATFORMS = {'news': '新闻', 'xueqiu': '雪球', 'x': 'X', 'xiaohongshu': '小红书', 'wechat': '公众号'}
LABELS = ('support', 'oppose', 'report', 'mixed', 'undetermined')
SCOPE_FIELDS = ('target', 'variable', 'condition', 'horizon')
ALIASES = {'twitter': 'x', 'x.com': 'x', 'xhs': 'xiaohongshu', 'weixin': 'wechat', 'eastmoney': 'news'}
ALIASES.update({key: row['platform'] for key, row in OPENCLI_PLATFORMS.items()})
AFFECT_LABELS = ('worry','fear','panic','optimism','joy','anger','disappointment','other')


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def hashed(value):
    return sha256(packed(value).encode('utf8')).hexdigest()


def bounded(value, name, limit=500):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(name + '需要有界非空文字')
    return value.strip()


def instant(value):
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return result.astimezone(timezone.utc) if result.tzinfo else None
    except ValueError:
        return None


def scope_value(value):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != set(SCOPE_FIELDS):
        raise ValueError('比较范围需包括对象、变量、条件和期限')
    return {k: bounded(value[k], k, 300) for k in SCOPE_FIELDS}


def window_value(value):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {'start', 'end'}:
        raise ValueError('观察窗口需要开始与结束时间')
    start, end = instant(value['start']), instant(value['end'])
    if start is None or end is None or start >= end:
        raise ValueError('观察窗必须有时区且开始早于结束，采用左闭右开区间')
    return {'start': start.isoformat(), 'end': end.isoformat()}


def external_entry(entry):
    return entry.get('platform') != 'personal_note' and entry.get('source_kind') != 'personal_discovery_seed_not_market_document' and not str(entry.get('scope', '')).startswith('personal_')


def summarize(entries, reviews, scope, window, stale=False, affects=None):
    """Pure aggregation; identical bodies count once per source, conflicts stay unknown."""
    buckets = defaultdict(list)
    for entry in entries:
        if external_entry(entry):
            platform = ALIASES.get(entry.get('platform'), entry.get('platform')) or 'unknown'
            buckets[platform].append(entry)
    platforms = dict(PLATFORMS)
    extra_labels = {'reddit': 'Reddit', 'hackernews': 'Hacker News', 'v2ex': 'V2EX', 'rsshub': 'RSSHub 讨论', 'weibo': '微博', 'zhihu': '知乎', 'zsxq': '知识星球', 'unknown': '平台待核'}
    platforms.update({key: extra_labels.get(key, key) for key in buckets if key not in platforms})
    result, qvalues = [], []
    for platform, label in platforms.items():
        raw = buckets[platform]
        dated, unknown_time, outside, unavailable = [], 0, 0, 0
        for entry in raw:
            pub, available = instant(entry.get('published_at')), instant(entry.get('available_at'))
            if window:
                start, end = instant(window['start']), instant(window['end'])
                if pub is None or entry.get('chronology_status') == 'publication_after_capture':
                    unknown_time += 1
                    continue
                if not start <= pub < end:
                    outside += 1
                    continue
                if available is None or available >= end:
                    unavailable += 1
                    continue
            dated.append(entry)
        # Retain the latest saved version of a source item, rather than counting edits.
        latest = {}
        for entry in dated:
            key = entry.get('source_document_key') or entry['document_ref']
            previous = latest.get(key)
            floor = datetime.min.replace(tzinfo=timezone.utc)
            if previous is None or (instant(entry.get('available_at')) or floor, entry['id']) > (instant(previous.get('available_at')) or floor, previous['id']):
                latest[key] = entry
        groups = defaultdict(list)
        for entry in latest.values():
            groups[entry['body_hash']].append(entry)
        counts = dict.fromkeys(LABELS, 0)
        units, authors, missing_authors, pending, conflict, incomplete = [], set(), 0, 0, 0, 0
        for body_hash, group in sorted(groups.items()):
            valid_reviews = [reviews[e['id']] for e in group if e['id'] in reviews and not stale]
            labels = {r['label'] for r in valid_reviews if r['perspective'] == 'author'}
            chosen = next(iter(labels)) if len(labels) == 1 else 'undetermined' if len(labels) > 1 else None
            if chosen:
                counts[chosen] += 1
            else:
                pending += 1
            if len(labels) > 1:
                conflict += 1
            if any(e.get('body_complete') is not True for e in group):
                incomplete += 1
            for e in group:
                account = (e.get('provider_identity') or {}).get('account_key')
                if account:
                    authors.add(str(account))
                else:
                    missing_authors += 1
            affect_reviews = [(affects or {})[e['id']] for e in group if e['id'] in (affects or {}) and not stale]
            units.append({'body_hash': body_hash, 'label': chosen, 'conflicting_reviews': len(labels) > 1,
                          'evidence_ids': [e['id'] for e in group], 'title': group[0].get('title') or '已保存原文',
                          'reviews': valid_reviews, 'affect_reviews': affect_reviews, 'source_records': len(group)})
        denominator = counts['support'] + counts['oppose']
        blockers = []
        if not scope: blockers.append('未指定对象、变量、条件和期限')
        elif any(v.strip().lower() in {'未知','未指定','待核','不详','unknown','unspecified','na'} for v in scope.values()):
            blockers.append('比较范围包含未知条件')
        if not window: blockers.append('未指定可比的发表与可得时间窗')
        if stale: blockers.append('当前叙事定义与材料版本不一致')
        if pending: blockers.append('仍有待复核文本')
        if incomplete: blockers.append('部分正文完整性未确认')
        if unknown_time or unavailable: blockers.append('部分文本时间或窗口可得性不满足')
        if conflict: blockers.append('同文立场复核冲突')
        if not denominator: blockers.append('没有方向明确的作者立场')
        q = round(counts['support'] / denominator, 6) if not blockers else None
        if q is not None: qvalues.append((platform, q))
        result.append({'platform': platform, 'label': label, 'saved_records': len(raw), 'window_records': len(dated),
                       'source_documents': len(latest), 'unique_bodies': len(groups), 'duplicate_records': len(latest)-len(groups),
                       'reviewed_bodies': sum(counts.values()), 'pending_bodies': pending, 'counts': counts,
                       'known_authors': len(authors), 'author_identity_missing_records': missing_authors,
                       'incomplete_bodies': incomplete, 'unknown_time_records': unknown_time,
                       'outside_window_records': outside, 'not_available_in_window': unavailable,
                       'support_share': q, 'directional_denominator': denominator, 'share_blockers': blockers,
                       'coverage_status': 'saved_sample' if raw else 'no_linked_saved_text',
                       'live_collection_status': 'not_checked', 'units': units,
                       'last_saved_at': max((e.get('captured_at') for e in raw if instant(e.get('captured_at'))), key=instant, default=None)})
    divergence = None if len(qvalues) < 2 else round(max(q for _, q in qvalues)-min(q for _, q in qvalues), 6)
    return {'platforms': result, 'divergence': divergence, 'divergence_platforms': [p for p, _ in qvalues],
            'divergence_status': 'selected_saved_samples_only' if divergence is not None else 'insufficient_comparable_sources',
            'formal_metrics': {'A': None, 'S': None, 'G': None}, 'research_metric_eligible': False,
            'human_gold': False, 'scope': scope, 'window': window, 'rule_version': RULE,
            'denominator_basis': 'per_platform_deduplicated_saved_bodies_not_market_panel',
            'excluded_personal_records': sum(not external_entry(e) for e in entries)}


class NarrativeComparison:
    def __init__(self, tracking, path=None, clock=None):
        self.tracking = tracking
        self.path = Path(path) if path else tracking.path.parent / 'comparison.sqlite'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock or tracking.now
        self.lock = threading.RLock()
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS stance_reviews(seq INTEGER PRIMARY KEY AUTOINCREMENT,watch_id TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS affect_reviews(seq INTEGER PRIMARY KEY AUTOINCREMENT,watch_id TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS comparison_snapshots(id TEXT PRIMARY KEY,watch_id TEXT NOT NULL,recorded_at TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL)')
            for table in ('stance_reviews', 'affect_reviews', 'comparison_snapshots'):
                for action in ('UPDATE', 'DELETE'):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable comparison record'); END")

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    @staticmethod
    def unpack(row):
        value = json.loads(row['payload'])
        if hashed(value) != row['payload_hash']:
            raise ValueError('对照记录校验失败')
        return value

    def _current(self, id, scope=None, window=None):
        scope, window = scope_value(scope), window_value(window)
        current = self.tracking.view(id)
        watch, scan = current['watch'], current.get('scan') or {}
        evidence_watch = current.get('evidence_watch') or watch
        legacy_definition = hashed(evidence_watch)
        registered = scan.get('mode') == 'registered_dossier_exact_links_not_keyword_scan'
        definition = (hashed({'hash': evidence_watch['definition_hash'], 'version': evidence_watch['revision']})
                      if registered else legacy_definition)
        # Earlier receipts can still match the watch as originally projected.
        # New registered receipts bind the definition and version, so an
        # unrelated archive review does not remove a current sample judgment.
        matching_definitions = {definition, legacy_definition}
        entries = current['evidence']
        selected, revision, affects, affect_revision = {}, 0, {}, 0
        with self.db() as db:
            for row in db.execute('SELECT seq,payload,payload_hash FROM stance_reviews WHERE watch_id=? ORDER BY seq', (id,)):
                review = self.unpack(row)
                revision = row['seq']
                entry = next((e for e in entries if e['id'] == review['evidence_id']), None)
                if (entry and review['definition_hash'] in matching_definitions and review['body_hash'] == entry['body_hash']
                        and review['scope'] == scope):
                    selected[entry['id']] = review
            for row in db.execute('SELECT seq,payload,payload_hash FROM affect_reviews WHERE watch_id=? ORDER BY seq', (id,)):
                review = self.unpack(row)
                affect_revision = row['seq']
                entry = next((e for e in entries if e['id'] == review['evidence_id']), None)
                if entry and review['definition_hash'] in matching_definitions and review['body_hash'] == entry['body_hash']:
                    affects[entry['id']] = review
        source_rows = [{k:e.get(k) for k in ('id','document_ref','source_document_key','body_hash','platform','published_at','available_at','body_complete','provider_identity','source_kind')} for e in entries]
        scan_identity = scan
        if registered:
            # A dossier reports the read time here. Its scan ID already binds
            # the catalogue revision, frozen evidence and exact originals.
            scan_identity = {key: value for key, value in scan.items() if key != 'recorded_at'}
        token = hashed({'definition': definition, 'scan': scan_identity, 'sources': source_rows, 'review_revision': revision,
                        'scope': scope, 'window': window, 'rule': RULE, 'affect_revision': affect_revision})
        summary = summarize(entries, selected, scope, window, current.get('definition_stale', False), affects)
        return {**summary, 'watch_id': id, 'watch_title': watch['title'], 'definition_hash': definition,
                'definition_revision': watch['revision'], 'scan_id': scan.get('id'), 'token': token, 'review_revision': revision,
                'definition_stale': current.get('definition_stale', False), 'affect_revision': affect_revision,
                'input_scope': scan.get('input_scope', []), 'source_gaps': scan.get('source_gaps', []),
                'source_panel': scan.get('current_collection_list'), 'scan_cutoff': scan.get('evidence_cutoff'),
                'evidence': [{k:e.get(k) for k in ('id','title','platform','source_name','body_hash','published_at','available_at','captured_at','body_complete','url','document_ref','source_kind','provider_identity')} for e in entries],
                'model_calls': 0, 'external_requests': 0, 'catalogue_mutated': False}, current

    def view(self, id, scope=None, window=None):
        with self.lock:
            result, _ = self._current(id, scope, window)
            with self.db() as db:
                history = [self.unpack(r) for r in db.execute('SELECT * FROM comparison_snapshots WHERE watch_id=? ORDER BY rowid DESC LIMIT 50', (id,))]
            result['history'] = [{k:s[k] for k in ('id','recorded_at','definition_revision','scope','window','token')} for s in history]
            return result

    def review(self, id, evidence_id, expected_token, scope, window, label, perspective, quote, reason):
        if not isinstance(label, str) or label not in LABELS or perspective not in ('author', 'attributed_speaker'):
            raise ValueError('请选择主张立场及表达主体')
        scope = scope_value(scope)
        if scope is None: raise ValueError('先填写比较范围')
        reason = bounded(reason, '复核理由', 1000)
        with self.lock:
            current, tracking = self._current(id, scope, window)
            if expected_token != current['token'] or current['definition_stale']:
                raise ValueError('比较材料或定义已变化，请刷新后复核')
            entry = next((e for e in tracking['evidence'] if e['id'] == evidence_id), None)
            if entry is None or not external_entry(entry): raise ValueError('请选择当前叙事的外部原文')
            document = self.tracking.document(id, evidence_id, current['scan_id'])['document']
            body = document.get('body')
            if not isinstance(body,str) or sha256(body.encode('utf8')).hexdigest() != entry['body_hash']:
                raise ValueError('原文版本校验失败')
            if not isinstance(quote,dict) or set(quote) != {'start','end','text'}:
                raise ValueError('需要精确原文引用')
            start,end = quote['start'],quote['end']
            if type(start) is not int or type(end) is not int or not 0<=start<end<=len(body) or end-start>5000 or body[start:end]!=quote['text']:
                raise ValueError('引用与原文字符位置不匹配')
            receipt = {'watch_id':id,'evidence_id':evidence_id,'definition_hash':current['definition_hash'],
                       'definition_revision':current['definition_revision'],'body_hash':entry['body_hash'],'scope':scope,
                       'label':label,'perspective':perspective,'quote':quote,'reason':reason,'recorded_at':self.clock(),
                       'reviewer_kind':'local_user_annotation_identity_unverified','human_gold':False,'metric_eligible':False}
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                latest=db.execute('SELECT COALESCE(MAX(seq),0) FROM stance_reviews WHERE watch_id=?',(id,)).fetchone()[0]
                affect_latest=db.execute('SELECT COALESCE(MAX(seq),0) FROM affect_reviews WHERE watch_id=?',(id,)).fetchone()[0]
                if latest!=current['review_revision'] or affect_latest!=current['affect_revision']:raise ValueError('另一复核已保存，请刷新后重试')
                db.execute('INSERT INTO stance_reviews(watch_id,payload,payload_hash) VALUES(?,?,?)',(id,packed(receipt),hashed(receipt)))
            return self.view(id,scope,window)

    def review_affect(self, id, evidence_id, expected_token, scope, window, status, references, reason):
        """Explicit affect is independent of claim stance and object valuation.

        A new receipt replaces this document's current affect annotation set;
        earlier sets and frozen snapshots remain readable.
        """
        if status not in ('references_detected','no_explicit_expression','undetermined'):
            raise ValueError('请选择情绪表达核对状态')
        if not isinstance(references,list) or len(references)>5 or bool(references)!=(status=='references_detected'):
            raise ValueError('明确情绪需提供1至5条引用；无明确表达或无法判断不附情绪标签')
        reason=bounded(reason,'情绪核对理由',1000)
        with self.lock:
            current, tracking = self._current(id,scope,window)
            if expected_token!=current['token'] or current['definition_stale']:
                raise ValueError('材料或定义已变化，请刷新后核对情绪')
            entry=next((e for e in tracking['evidence'] if e['id']==evidence_id),None)
            if entry is None or not external_entry(entry):raise ValueError('请选择当前叙事的外部原文')
            document=self.tracking.document(id,evidence_id,current['scan_id'])['document']
            body=document.get('body')
            if not isinstance(body,str) or sha256(body.encode('utf8')).hexdigest()!=entry['body_hash']:
                raise ValueError('原文版本校验失败')
            if status=='no_explicit_expression' and document.get('body_complete') is not True:
                raise ValueError('正文完整性待核，不能判定全文没有明确情绪；可保留无法判断')
            cleaned=[]
            for ref in references:
                if not isinstance(ref,dict) or set(ref)!={'label','experiencer','perspective','reference_status','quote'}:
                    raise ValueError('情绪记录需包含标签、体验主体、表达视角、肯否状态与引文')
                if ref['label'] not in AFFECT_LABELS or ref['reference_status'] not in ('present','negated','attenuated','uncertain') or ref['perspective'] not in ('writer_expression','self_report','reported_attributed_affect','undetermined'):
                    raise ValueError('情绪标签、视角或肯否状态不合法')
                experiencer=bounded(ref['experiencer'],'情绪体验主体',300)
                quote=ref['quote']
                if not isinstance(quote,dict) or set(quote)!={'start','end','text'}:raise ValueError('需要精确原文引用')
                start,end=quote['start'],quote['end']
                if type(start) is not int or type(end) is not int or not 0<=start<end<=len(body) or end-start>5000 or body[start:end]!=quote['text']:
                    raise ValueError('情绪引用与原文字符位置不匹配')
                cleaned.append({**ref,'experiencer':experiencer})
            receipt={'watch_id':id,'evidence_id':evidence_id,'definition_hash':current['definition_hash'],
                     'definition_revision':current['definition_revision'],'body_hash':entry['body_hash'],
                     'status':status,'references':cleaned,'reason':reason,'recorded_at':self.clock(),
                     'reviewer_kind':'local_user_annotation_identity_unverified','human_gold':False,'metric_eligible':False}
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                latest=db.execute('SELECT COALESCE(MAX(seq),0) FROM affect_reviews WHERE watch_id=?',(id,)).fetchone()[0]
                stance=db.execute('SELECT COALESCE(MAX(seq),0) FROM stance_reviews WHERE watch_id=?',(id,)).fetchone()[0]
                if latest!=current['affect_revision'] or stance!=current['review_revision']:raise ValueError('另一核对已保存，请刷新后重试')
                db.execute('INSERT INTO affect_reviews(watch_id,payload,payload_hash) VALUES(?,?,?)',(id,packed(receipt),hashed(receipt)))
            return self.view(id,scope,window)

    def freeze(self, id, expected_token, scope=None, window=None):
        with self.lock:
            result, _ = self._current(id,scope,window)
            if expected_token != result['token'] or result['definition_stale']:
                raise ValueError('比较材料或定义已变化，请刷新后保存')
            identifier='comparison-'+result['token'][:32]
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                existing=db.execute('SELECT * FROM comparison_snapshots WHERE id=? AND watch_id=?',(identifier,id)).fetchone()
                if existing:return {'snapshot':self.unpack(existing),'reused':True}
                result.update(id=identifier,recorded_at=self.clock())
                db.execute('INSERT INTO comparison_snapshots VALUES(?,?,?,?,?)',(identifier,id,result['recorded_at'],packed(result),hashed(result)))
            return {'snapshot':result,'reused':False}

    def snapshot(self,id,snapshot_id):
        self.tracking.get_watch(id)
        with self.db() as db:
            row=db.execute('SELECT * FROM comparison_snapshots WHERE id=? AND watch_id=?',(snapshot_id,id)).fetchone()
        if row is None:raise ValueError('快照不属于这条叙事')
        return {'snapshot':self.unpack(row)}

    def document(self,id,snapshot_id,evidence_id):
        snapshot=self.snapshot(id,snapshot_id)['snapshot']
        evidence=next((e for e in snapshot['evidence'] if e['id']==evidence_id),None)
        if evidence is None:raise ValueError('原文不属于此快照')
        result=self.tracking.document(id,evidence_id,snapshot['scan_id'])
        if result['document']['body_hash']!=evidence['body_hash']:raise ValueError('原文已变化，历史快照仍保留，不能替换历史原文')
        return result

    def compare(self,id,left_id,right_id):
        left=self.snapshot(id,left_id)['snapshot'];right=self.snapshot(id,right_id)['snapshot']
        reasons=[]
        for key,label in {'definition_hash':'叙事定义','scope':'比较对象、变量、条件或期限','rule_version':'汇总规则版本','source_panel':'来源面板'}.items():
            if left.get(key)!=right.get(key):reasons.append(label+'发生变化')
        if not left.get('window') or not right.get('window'):reasons.append('未指定观察窗')
        else:
            a,b=left['window'],right['window']
            if max(instant(a['start']),instant(b['start']))<min(instant(a['end']),instant(b['end'])):reasons.append('观察窗口重叠')
            if instant(a['end'])-instant(a['start'])!=instant(b['end'])-instant(b['start']):reasons.append('观察窗口长度不同')
        if not left.get('source_panel') or not right.get('source_panel'):reasons.append('固定来源面板未确认')
        if left.get('source_gaps') or right.get('source_gaps'):reasons.append('来源覆盖存在缺口')
        if any(p['support_share'] is None for p in left['platforms'] if p['saved_records']) or any(p['support_share'] is None for p in right['platforms'] if p['saved_records']):reasons.append('存在不可比平台样本')
        lp={p['platform']:p for p in left['platforms'] if p['support_share'] is not None}
        rp={p['platform']:p for p in right['platforms'] if p['support_share'] is not None}
        if set(lp)!=set(rp):reasons.append('有效平台集合变化')
        common=sorted(set(lp)&set(rp))
        if not common:reasons.append('没有共同可比平台')
        # Saved scans are deliberately not a complete executed source panel.
        reasons.append('保存材料快照不构成完整连续日频面板')
        old_units={(p['platform'],u['body_hash']):u for p in left['platforms'] for u in p['units']}
        new_units={(p['platform'],u['body_hash']):u for p in right['platforms'] for u in p['units']}
        shared=set(old_units)&set(new_units)
        same_scope=all(left.get(k)==right.get(k) for k in ('definition_hash','scope','rule_version'))
        same_definition=left.get('definition_hash')==right.get('definition_hash')
        changes={'added_body_units':len(set(new_units)-set(old_units)),
                 'absent_body_units':len(set(old_units)-set(new_units)),
                 'retained_body_units':len(shared),
                 'stance_updated_units':sum(old_units[k]['reviews']!=new_units[k]['reviews'] for k in shared) if same_scope else None,
                 'stance_label_changed_units':sum(old_units[k]['label']!=new_units[k]['label'] for k in shared) if same_scope else None,
                 'affect_updated_units':sum(old_units[k].get('affect_reviews',[])!=new_units[k].get('affect_reviews',[]) for k in shared) if same_definition else None,
                 'basis':'platform_and_exact_body_hash_within_each_snapshot',
                 'note':'仅比较两次快照中的平台内去重正文；新增或离开可由观察窗口、补采、重扫或去重变化造成，不自动解释为讨论增长或消退。'}
        return {'watch_id':id,'left_id':left_id,'right_id':right_id,'comparable':False,'reasons':reasons,
                'change_breakdown':changes,
                'common_platforms':common,'support_share_changes':None,
                'sample_changes':{k:sum(p[k] for p in right['platforms'])-sum(p[k] for p in left['platforms']) for k in ('saved_records','unique_bodies','reviewed_bodies')},
                'research_metric_eligible':False,'model_calls':0}
