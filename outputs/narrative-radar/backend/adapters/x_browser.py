"""Own X visible-text intake. No cookies, hidden state, requests or ID time decoding."""
from datetime import timedelta, timezone
from hashlib import sha256
import re
from urllib.parse import urlsplit

from backend.domain.schemas import parse_aware

CN = timezone(timedelta(hours=8))


def status_url(value):
    p = urlsplit(value)
    match = re.fullmatch(r'/([A-Za-z0-9_]{1,15})/status/([1-9]\d{0,19})', p.path)
    if (p.scheme != 'https' or p.hostname != 'x.com' or p.username or p.password
            or p.port not in (None, 443) or not match):
        raise ValueError('Observed canonical HTTPS X status URL required')
    return p._replace(query='', fragment='').geturl(), match[1], match[2]


def fnv1a32(text):
    value = 2166136261
    data = text.encode('utf-16-le')
    for i in range(0, len(data), 2):
        value = ((value ^ int.from_bytes(data[i:i + 2], 'little')) * 16777619) & 0xffffffff
    return f'{value:08x}'


def normalize(packet, recorded_at):
    captured = parse_aware(recorded_at)
    url, handle, pid = status_url(packet['url'])
    canonical, canonical_handle, canonical_id = status_url(packet['canonical'])
    if canonical_id != pid or canonical_handle.lower() != handle.lower():
        raise ValueError('Rendered URL/canonical identity mismatch')
    observed_handle = packet['author_handle'].lstrip('@')
    if observed_handle.lower() != handle.lower():
        raise ValueError('Displayed author handle/status URL mismatch')
    body = packet['body']
    if not isinstance(body, str) or not 0 < len(body) <= 100000:
        raise ValueError('Bounded original own-post DOM text required')
    if packet.get('own_body_fields') != 1:
        raise ValueError('Resolve original and quoted text fields separately')
    if packet.get('body_utf16_length') != len(body.encode('utf-16-le')) // 2:
        raise ValueError('DOM text length mismatch')
    if packet.get('body_fnv1a32') != fnv1a32(body):
        raise ValueError('DOM text checksum mismatch')
    meta = packet.get('published_meta')
    stamp, precision, time_status = None, 'unknown', 'missing_source_timestamp'
    if isinstance(meta, str):
        try:
            source_time = parse_aware(meta)
            if source_time > captured:
                time_status = 'future_source_time_quarantined'
            else:
                stamp = source_time.isoformat()
                precision, time_status = 'source_metadata_second_or_millisecond', 'observed'
        except ValueError:
            time_status = 'invalid_source_time'
    display = packet.get('publication_raw')
    shown = re.fullmatch(r'(\d{1,2}):(\d{2}) · (\d{4})年(\d{1,2})月(\d{1,2})日', display or '')
    consistent = None
    if shown and stamp:
        local = parse_aware(stamp).astimezone(CN)
        hh, mm, year, month, day = map(int, shown.groups())
        consistent = (local.year, local.month, local.day, local.hour, local.minute) == (year, month, day, hh, mm)
        if not consistent:
            stamp, time_status = None, 'display_and_metadata_time_conflict_quarantined'
    context = packet.get('thread_context_url')
    context_id = status_url(context)[2] if context else None
    if context_id == pid:
        raise ValueError('Thread context cannot be the post itself')
    return {
        'record_id': 'x:' + pid, 'doc_id': 'x:' + pid, 'post_id': pid, 'platform': 'x',
        'record_kind': 'browser_own_post_text', 'url': canonical,
        'author_handle': observed_handle, 'author_display_name': packet.get('author_display_name'),
        'author_identity_status': 'public_handle_observed_real_world_identity_unverified',
        'body': body, 'body_hash': sha256(body.encode('utf8')).hexdigest(),
        'body_utf16_length': packet['body_utf16_length'], 'body_fnv1a32': packet['body_fnv1a32'],
        'body_scope': 'visible_own_post_text_only', 'body_complete': False,
        'body_completeness_basis': 'DOM_text_preserved_provider_long_text_completeness_not_certified',
        'expansion_marker_observed': packet.get('expansion_marker_observed', 'unknown'),
        'published_at': stamp, 'publication_raw': display, 'publication_metadata_raw': meta,
        'time_precision': precision, 'time_status': time_status,
        'publication_basis': 'same_canonical_page_public_article_published_time_metadata',
        'display_metadata_minute_matches_in_AsiaShanghai_context': consistent,
        'edited_at': None, 'edit_history_status': 'not_available_in_visible_capture',
        'captured_at': recorded_at, 'available_at': recorded_at,
        'availability_basis': 'conservative_host_recording_after_browser_observation',
        'thread_context_id': context_id,
        'thread_context_basis': 'observed_preceding_article_in_public_reply_detail' if context_id else None,
        'in_reply_to_status_id': None, 'direct_parent_status': 'requires_source_API_reference',
        'metrics_display': packet.get('metrics_display', {}), 'counts_are_current_capture_not_historical': True,
        'analysis_scope': 'visible_text_only', 'media_processing_status': 'excluded_by_user_request',
        'quote_eligible': False, 'metric_eligible': False, 'annotation_status': 'development_pending_review',
        'market_scope': packet.get('market_scope', 'unclassified_pending_review'),
        'explicit_159995_mention': '159995' in body,
        'acquisition': 'public_browser_DOM_with_public_document_metadata_no_authenticated_API',
    }


def metadata_view(record):
    return {k: v for k, v in record.items() if k != 'body'}
