"""Validate visible-browser XHS captures. No login, requests or signature code."""
from hashlib import sha256
import re
from urllib.parse import urlsplit

from backend.domain.schemas import parse_aware
from backend.adapters.xiaohongshu_dates import resolve_display_date


def identity(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{24}', value):
        raise ValueError('Expected observed24-character platform identity')
    return value


def original_url(value, note_id):
    p = urlsplit(value)
    if (p.scheme != 'https' or p.hostname != 'www.xiaohongshu.com' or p.username or p.password
        or p.port not in (None, 443) or p.path not in {f'/search_result/{note_id}', f'/explore/{note_id}'}):
        raise ValueError('Source URL does not match observed note identity')
    return p._replace(query='', fragment='').geturl()


def publication(raw):
    """A full displayed datetime needs a year and an explicit timezone."""
    if not isinstance(raw, str):
        return None, 'unknown'
    if re.match(r'^\s*编辑于', raw):
        return None, 'displayed_edit_not_publication'
    match = re.search(r'(?<!\d)(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2}))(?!\d)', raw)
    if match:
        try:
            return parse_aware(match[1]).isoformat(), 'displayed_full_datetime_with_zone'
        except ValueError:
            return None, 'invalid_displayed_datetime'
    if re.search(r'(?<!\d)\d{4}[-年/]\d{1,2}', raw):
        return None, 'displayed_date_incomplete_clock_or_timezone'
    if re.search(r'(?<!\d)\d{2}-\d{2}(?!\d)', raw):
        return None, 'month_day_year_and_clock_unknown'
    if re.search(r'今天|昨天|前天|\d+\s*(?:分钟|小时|天)前', raw):
        return None, 'relative_time_no_exact_timestamp'
    return None, 'unknown'


def text_record(packet, recorded_at, kind='note', date_rule=None, date_review_at=None):
    body = packet.get('body')
    if not isinstance(body, str) or len(body) > 100000:
        raise ValueError('Bounded original DOM text required')
    expected = packet.get('body_utf16_length')
    if type(expected) is not int or expected != len(body.encode('utf-16-le')) // 2:
        raise ValueError('Exported DOM text length mismatch')
    raw = packet.get('publication_raw')
    stamp, precision = publication(raw)
    if stamp and parse_aware(stamp) > parse_aware(recorded_at):
        stamp, precision = None, 'future_displayed_time_quarantined'
    return {'body': body, 'body_hash': sha256(body.encode('utf8')).hexdigest(),
            'body_utf16_length': expected, 'body_unicode_length': len(body),
            'body_scope': 'visible_dom_text_field_not_images_or_video',
            'body_complete': 'unknown_provider_completeness',
            'publication_raw': raw, 'published_at': stamp, 'time_precision': precision,
            'capture_recorded_at': recorded_at, 'available_at': recorded_at,
            'availability_basis': 'conservative_host_recording_of_prior_browser_observation',
            'actual_dom_observation_timestamp': None,
            'quote_eligible': False, 'metric_eligible': False,
            'explicit_159995_mention': '159995' in body,
            'semantic_review': 'pending_not_human_gold',
            **resolve_display_date(raw, recorded_at, kind, date_rule, date_review_at)}


def normalize(packet, recorded_at, *, date_rule=None, date_review_at=None):
    parse_aware(recorded_at)
    nid = identity(packet['note_id'])
    url = original_url(packet['source_url'], nid)
    title = packet.get('title')
    if not isinstance(title, str) or not title or len(title) > 500:
        raise ValueError('Observed title required')
    note = {**text_record(packet, recorded_at, 'note', date_rule, date_review_at), 'record_id': 'xhs:' + nid,
            'note_id': nid, 'platform': 'xiaohongshu', 'kind': 'note', 'title': title,
            'author_name': packet.get('author_name'), 'url': url,
            'source_link_basis': 'observed_browser_link_without_access_parameters',
            'parameter_free_url_access_verified': False,
            'contains_embedded_media': packet.get('contains_embedded_media', 'unknown'),
            'media_transcribed': False, 'acquisition': 'browser_dom_read',
            'selection': 'semiconductor_etf_default_search_purposive_development_sample'}
    comments = []
    seen = set()
    for c in packet.get('comments', []):
        cid = identity(c['comment_id'])
        if cid in seen:
            raise ValueError('Duplicate comment identity in capture')
        seen.add(cid)
        is_reply = c.get('is_reply')
        if type(is_reply) is not bool:
            raise ValueError('Observed reply classification required')
        thread = identity(c['thread_root_id']) if c.get('thread_root_id') else None
        # DOM grouping identifies the thread, not necessarily direct reply target.
        if c.get('parent_comment_id') is not None:
            raise ValueError('Browser-only captures cannot assert API direct parent identity')
        comments.append({**text_record(c, recorded_at, 'comment', date_rule, date_review_at), 'record_id': 'xhs-comment:' + cid,
            'comment_id': cid, 'note_id': nid, 'platform': 'xiaohongshu', 'kind': 'comment',
            'url': url, 'author_name': (c.get('author_name') or '').split('\n')[0],
            'author_display_raw': c.get('author_name'), 'is_reply': is_reply,
            'thread_root_id': thread, 'thread_basis': 'observed_parent_comment_DOM_group',
            'parent_comment_id': None,
            'parent_comment_resolution': 'not_exposed_by_visible_dom' if is_reply else 'top_level_comment',
            'contains_embedded_media': bool(c.get('contains_image')), 'media_transcribed': False})
    roots = {c['comment_id'] for c in comments if not c['is_reply']}
    for c in comments:
        if c['thread_root_id'] is not None and c['thread_root_id'] not in roots:
            raise ValueError('Comment thread root missing from observed batch')
    displayed = packet.get('comments_count_display')
    if displayed is not None:
        if not re.fullmatch(r'\d{1,8}', str(displayed)):
            raise ValueError('Comment count display is not numeric')
        displayed = int(displayed)
    report = {'note_id': nid, 'observed_comment_rows': len(comments),
              'displayed_comment_count': displayed,
              'visible_row_count_matches_display': None if displayed is None else len(comments) == displayed,
              'list_end_visible': bool(packet.get('thread_end_visible')),
              'global_or_historical_comment_completeness_verified': False,
              'time_complete_records': sum(any(x[k] is not None for k in ['published_at', 'edited_at', 'commented_at']) for x in [note, *comments]),
              'day_resolved_records': sum(x['displayed_date'] is not None for x in [note, *comments]),
              'quote_eligible_records': 0}
    return note, comments, report


def metadata_view(record):
    # Full text belongs to the user's local private capture; review exports stay compact.
    return {k: v for k, v in record.items() if k != 'body'}
