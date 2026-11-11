"""One explicitly selected reading passage, frozen without saving a knowledge item."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import re

from backend.domain.schemas import parse_aware
from backend.market.context import canonical

MAX_READER_PASSAGE = 1200
TIME_FIELDS = ('published_at', 'published_date', 'time_precision', 'edited_at', 'captured_at', 'available_at')


def freeze_reader_selection(resolver, selection, clock=None):
    """Recover the exact saved body on the host; the client supplies no quote/URL."""
    if not isinstance(selection, dict):
        raise ValueError('阅读问答需要明确的原文选段')
    kind = selection.get('kind')
    fields = {'kind', 'id', 'body_hash', 'start', 'end'}
    if kind == 'subscription':
        fields.add('version_id')
    elif kind != 'evidence':
        raise ValueError('当前阅读来源尚不支持选段问答')
    if set(selection) != fields:
        raise ValueError('阅读选段身份或版本不完整')
    start, end = selection['start'], selection['end']
    if (type(start) is not int or type(end) is not int or not 0 <= start < end
            or end - start > MAX_READER_PASSAGE):
        raise ValueError('请选择不超过1200字的原文片段')
    if not isinstance(selection['body_hash'], str) or not re.fullmatch(r'[a-f0-9]{64}', selection['body_hash']):
        raise ValueError('阅读正文校验值无效')
    source_selection = {k: selection[k] for k in ('kind', 'id', 'version_id') if k in selection}
    doc = resolver(source_selection)
    body = doc.get('body')
    if (not isinstance(body, str) or not body or end > len(body)
            or sha256(body.encode('utf8')).hexdigest() != selection['body_hash']
            or doc.get('body_hash') != selection['body_hash']):
        raise ValueError('阅读正文或选段已变化，请重新选择')
    quote = body[start:end]
    if not quote.strip():
        raise ValueError('请选择包含文字的原文片段')
    as_of = (clock or (lambda: datetime.now(timezone.utc).isoformat()))()
    cutoff = parse_aware(as_of)
    for field in ('captured_at', 'available_at'):
        if doc.get(field) is not None and parse_aware(doc[field]) > cutoff:
            raise ValueError('阅读版本尚未在本次问答时点可用')
    podcast = doc.get('feed_kind') == 'podcast'
    frozen = {
        'source_selection': source_selection, 'item_id': selection['id'],
        'version_id': selection.get('version_id') or doc.get('version_id') or selection['body_hash'],
        'body_hash': selection['body_hash'], 'body_characters': len(body),
        'start': start, 'end': end, 'quote': quote,
        'passage_hash': sha256(quote.encode('utf8')).hexdigest(),
        'title': doc.get('title'), 'url': doc.get('url'), 'source_name': doc.get('source_name'),
        'feed_kind': doc.get('feed_kind'), 'published_at': doc.get('published_at'),
        'captured_at': doc.get('captured_at'), 'available_at': doc.get('available_at'),
        'source_kind': kind, 'body_kind': 'description_not_transcript' if podcast else doc.get('body_kind') or 'saved_text',
        'quote_kind': 'saved_feed_show_notes_not_audio_transcript' if podcast else 'exact_saved_text_not_full_source_certification',
        'body_complete': doc.get('body_complete') is True,
        'time_metadata': {key: doc.get(key) for key in TIME_FIELDS},
        'provenance': {'source_selection': source_selection, 'scope': doc.get('scope'),
                       'feed_kind': doc.get('feed_kind'),
                       'body_hash_verified_by_host': True, 'unicode_codepoint_offsets': True},
        'market_denominator_eligible': False, 'audio_fetched': False, 'knowledge_saved': False,
    }
    frozen['snapshot_id'] = 'reader-' + sha256(canonical(frozen).encode()).hexdigest()
    frozen['as_of'] = as_of
    return frozen


def reader_manifest(snapshot):
    """No article body or selected prose in get_chat_context; recover by tool."""
    return {key: value for key, value in snapshot.items() if key != 'quote'}


def checked_reader_snapshot(snapshot, manifest):
    if not isinstance(snapshot, dict) or not isinstance(manifest, dict):
        raise ValueError('缺少本次阅读选段快照')
    frozen = json.loads(canonical(snapshot))
    if reader_manifest(frozen) != manifest:
        raise ValueError('阅读选段与本次问答冻结范围不一致')
    base = {key: value for key, value in frozen.items() if key not in {'snapshot_id', 'as_of'}}
    if 'reader-' + sha256(canonical(base).encode()).hexdigest() != frozen.get('snapshot_id'):
        raise ValueError('阅读选段快照校验失败')
    quote, start, end = frozen.get('quote'), frozen.get('start'), frozen.get('end')
    if (not isinstance(quote, str) or type(start) is not int or type(end) is not int
            or not 0 <= start < end <= frozen.get('body_characters', 0)
            or end - start != len(quote) or not 1 <= len(quote) <= MAX_READER_PASSAGE
            or sha256(quote.encode('utf8')).hexdigest() != frozen.get('passage_hash')):
        raise ValueError('阅读选段文字或Unicode位置不一致')
    cutoff = parse_aware(frozen['as_of'])
    for field in ('captured_at', 'available_at'):
        stamp = frozen['time_metadata'].get(field)
        if stamp is not None and parse_aware(stamp) > cutoff:
            raise ValueError('阅读选段在冻结时点不可用')
    return frozen


def reader_passage(snapshot, item_id, version_id, body_hash, start, end):
    expected = {key: snapshot[key] for key in ('item_id', 'version_id', 'body_hash', 'start', 'end')}
    args = dict(item_id=item_id, version_id=version_id, body_hash=body_hash, start=start, end=end)
    if type(start) is not int or type(end) is not int or args != expected:
        raise ValueError('只能恢复用户为本轮问答选定的准确原文片段')
    return {**snapshot, 'library': 'reader', 'reader_snapshot_id': snapshot['snapshot_id'],
            'citation': {'start': start, 'end': end, 'quote': snapshot['quote']}}
