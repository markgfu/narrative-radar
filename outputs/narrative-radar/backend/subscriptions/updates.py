"""Saved RSS update semantics, without fetching or rewriting old captures.

The first successful feed read (including an empty valid feed) is a historical
baseline.  Only an item first encountered later and *published after* that
baseline is a subscription update.  Publication, observation and revision are
separate facts.  Existing XML, item versions and read receipts remain intact.
"""
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
import re
import sqlite3

from .feeds import aware_date, parse_feed

POLICY_VERSION = 'subscription-updates-v1'
STATES = ('baseline_history', 'new_publication', 'historical_backfill',
          'publication_time_unknown', 'publication_time_future', 'unclassified_legacy')
REASONS = {
    'baseline_history': '首次成功读取的历史内容，不计订阅更新',
    'new_publication': '基线建立后发布，之后首次收录的新内容',
    'historical_backfill': '后来补入的旧内容，发表时间未晚于订阅基线',
    'publication_time_unknown': '缺少明确发表时间，待核；编辑时间不能替代',
    'publication_time_future': '发表时间晚于首次收录时间，待核',
    'unclassified_legacy': '旧记录缺少可证明的首次读取归属，暂不计更新',
}


def _time(value):
    normalized = aware_date(value) if isinstance(value, str) else None
    return datetime.fromisoformat(normalized) if normalized else None


def empty_counts():
    return {key: 0 for key in (*STATES, 'revised_existing_item')}


def first_success(db, source_id, cutoff=None):
    """Sequence is commit order, so identical wall-clock times are unambiguous."""
    for row in db.execute('SELECT seq,captured_at,payload FROM reads WHERE source_id=? ORDER BY seq', (source_id,)):
        stamp = _time(row['captured_at'])
        if cutoff is not None and (stamp is None or stamp > cutoff):
            continue
        report = json.loads(row['payload'])
        if report.get('status') == 'ok':
            return {'seq': row['seq'], 'captured_at': row['captured_at'], 'report': report}
    return None


def classify_new(published_at, observed_at, baseline):
    if baseline is None:
        return 'baseline_history'
    published, observed, base = _time(published_at), _time(observed_at), _time(baseline['captured_at'])
    if published is None:
        return 'publication_time_unknown'
    if observed is None or base is None:
        return 'unclassified_legacy'
    if published > observed:
        return 'publication_time_future'
    return 'new_publication' if published > base else 'historical_backfill'


def read_update_fields(baseline, new_items, revised_item_ids, stamp):
    """Append-only metadata for the read being committed, not a data migration.

    new_items entries contain item_id, version_id and original published_at.
    Provider IDs, feed addresses and XML never enter public update metadata.
    """
    counts = empty_counts()
    intake = []
    for item in new_items:
        state = classify_new(item.get('published_at'), stamp, baseline)
        counts[state] += 1
        intake.append({'item_id': item['item_id'], 'version_id': item['version_id'],
                       'subscription_state': state})
    revisions = list(dict.fromkeys(revised_item_ids))
    counts['revised_existing_item'] = len(revisions)
    return {'update_policy_version': POLICY_VERSION, 'baseline_created': baseline is None,
            'update_counts': counts, 'update_intake': intake,
            'updated_existing_item_ids': revisions}


class SubscriptionUpdates:
    def __init__(self, store):
        self.store = store

    def _baseline_members(self, source, baseline, text_cache=None):
        if baseline is None:
            return set(), False
        report = baseline['report']
        # New receipts have exact item/version membership bound to the read's seq.
        if report.get('update_policy_version') == POLICY_VERSION and isinstance(report.get('update_intake'), list):
            return {entry['item_id'] for entry in report['update_intake']
                    if isinstance(entry, dict) and isinstance(entry.get('item_id'), str)}, True
        capture = report.get('capture_id', '')
        if not isinstance(capture, str) or not re.fullmatch(r'[a-f0-9]{32}', capture):
            return set(), False
        try:
            raw = (self.store.path.parent / 'raw' / (capture + '.xml')).read_bytes()
            if sha256(raw).hexdigest() != report.get('feed_sha256'):
                return set(), False
            rows, _ = parse_feed(raw, source.get('feed_url') or '', text_cache=text_cache)
        except (OSError, ValueError):
            return set(), False
        return {'subscription-item-' + sha256((source['source_id'] + '\0' + item['provider_id']).encode()).hexdigest()[:24]
                for item in rows}, True

    def snapshot(self, as_of=None, db=None, *, text_cache=None, item_id=None):
        """Read-only classification for all saved items; no schema/raw writes.

        db may be an existing SQLite read transaction.  Callers should reuse it
        so payloads and classifications cannot straddle a concurrent import.
        An explicit item_id limits both source and version reads to that item;
        its returned counts describe only that scope, not the entire library.
        """
        cutoff = _time(as_of or self.store.clock())
        if cutoff is None:
            raise ValueError('订阅更新截止时间需要明确时区')
        if item_id is not None and (not isinstance(item_id, str)
                or not re.fullmatch(r'subscription-item-[a-f0-9]{24}', item_id)):
            raise ValueError('请使用已保存的订阅条目')
        if db is None:
            with closing(sqlite3.connect(self.store.path.resolve().as_uri() + '?mode=ro', uri=True)) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute('BEGIN')
                return self.snapshot(cutoff.isoformat(), connection, text_cache=text_cache, item_id=item_id)
        sources, items, counts = {}, {}, empty_counts()
        source_query = ('SELECT payload FROM sources ORDER BY rowid' if item_id is None else
                        'SELECT payload FROM sources WHERE id=(SELECT source_id FROM items WHERE id=?)')
        for source_row in db.execute(source_query, () if item_id is None else (item_id,)):
            source = json.loads(source_row[0]); sid = source['source_id']
            registered = _time(source.get('registered_at'))
            if registered is None or registered > cutoff:
                continue
            reads = [r for r in db.execute('SELECT seq,captured_at,payload FROM reads WHERE source_id=? ORDER BY seq', (sid,))
                     if _time(r['captured_at']) is not None and _time(r['captured_at']) <= cutoff]
            baseline = first_success(db, sid, cutoff)
            members, membership_verified = self._baseline_members(source, baseline, text_cache=text_cache)
            basetime = baseline['captured_at'] if baseline else None
            sources[sid] = {'baseline_at': basetime, 'baseline_read_seq': baseline['seq'] if baseline else None,
                            'baseline_established': baseline is not None,
                            'baseline_membership_verified': membership_verified,
                            'update_policy_version': POLICY_VERSION, 'counts': empty_counts()}
            origins = {}
            for read in reads:
                report = json.loads(read['payload'])
                if report.get('status') != 'ok' or report.get('update_policy_version') != POLICY_VERSION:
                    continue
                for entry in report.get('update_intake', []):
                    if isinstance(entry, dict) and entry.get('subscription_state') in STATES:
                        origins.setdefault(entry.get('item_id'), (read, entry))
            item_query = ('SELECT * FROM items WHERE source_id=?' if item_id is None else
                          'SELECT * FROM items WHERE source_id=? AND id=?')
            for item in db.execute(item_query, (sid,) if item_id is None else (sid, item_id)):
                seen = _time(item['first_seen'])
                if seen is None or seen > cutoff:
                    continue
                versions = [v for v in db.execute('SELECT rowid,* FROM versions WHERE item_id=? ORDER BY rowid', (item['id'],))
                            if _time(v['captured_at']) is not None and _time(v['captured_at']) <= cutoff]
                if not versions:
                    continue
                # Insertion order is authoritative, even if a later clock is corrected.
                first, latest = versions[0], versions[-1]
                first_payload = json.loads(first['payload'])
                serialized = json.dumps(first_payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
                first_integrity = (sha256(serialized.encode()).hexdigest() == first['version_id']
                                   and isinstance(first_payload.get('body'), str)
                                   and sha256(first_payload['body'].encode()).hexdigest() == first_payload.get('body_hash'))
                origin = origins.get(item['id'])
                if not first_integrity:
                    state = 'unclassified_legacy'
                elif (origin and origin[1].get('version_id') == first['version_id']
                        and origin[0]['captured_at'] == first['captured_at']):
                    state = classify_new(first_payload.get('published_at'), item['first_seen'],
                                         None if baseline and origin[0]['seq'] == baseline['seq'] else baseline)
                    # Stored labels are descriptive audit metadata, never permission
                    # to bypass recomputing original publication/observation times.
                    if origin[1]['subscription_state'] != state:
                        state = 'unclassified_legacy'
                elif baseline and item['id'] in members and item['first_seen'] == basetime:
                    state = 'baseline_history'
                elif baseline and seen > _time(basetime):
                    state = classify_new(first_payload.get('published_at'), item['first_seen'], baseline)
                else:
                    state = 'unclassified_legacy'
                update = state == 'new_publication'
                value = {'subscription_state': state, 'is_subscription_update': update,
                         'baseline_at': basetime, 'first_observed_at': item['first_seen'],
                         'first_published_at': first_payload.get('published_at'),
                         'latest_version_is_revision': latest['version_id'] != first['version_id'],
                         'update_eligible_version_id': first['version_id'] if update else None,
                         'update_observed_at': item['first_seen'] if update else None,
                         'classification_reason': REASONS[state], 'update_policy_version': POLICY_VERSION}
                items[item['id']] = value
                counts[state] += 1; sources[sid]['counts'][state] += 1
                if value['latest_version_is_revision']:
                    counts['revised_existing_item'] += 1
                    sources[sid]['counts']['revised_existing_item'] += 1
        return {'sources': sources, 'items': items, 'counts': counts, 'as_of': cutoff.isoformat(),
                'update_policy_version': POLICY_VERSION, 'read_only': True,
                'model_calls': 0, 'new_collection_requests': 0}
