"""Raw X schema normalization. Never use SDK-filled metrics or reconstructed RT text."""
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

VERSION = 'x-twscrape-raw-v0.1'


def now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat()


def settings(path):
    try:
        d = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        c = d.get('cookie', '')
        if not isinstance(c, str) or any(x in c for x in '\r\n'):
            raise ValueError()
        cookies = {}
        for item in c.split(';'):
            if '=' in item:
                k, v = item.strip().split('=', 1)
                if k in {'auth_token', 'ct0'}:
                    if k in cookies or not v or any(ord(x) < 33 or ord(x) > 126 for x in v):
                        raise ValueError()
                    cookies[k] = v
        queries, authors = d.get('search_queries', []), d.get('author_handles', [])
        if not isinstance(queries, list) or len(queries) > 2 or not all(isinstance(q, str) and 1 <= len(q) <= 256 and '\n' not in q and '\r' not in q for q in queries):
            raise ValueError()
        if not isinstance(authors, list) or len(authors) > 1 or not all(re.fullmatch(r'[A-Za-z0-9_]{1,15}', a) for a in authors):
            raise ValueError()
        pid = d.get('known_post_id', '')
        if not re.fullmatch(r'[1-9]\d{0,19}', pid):
            raise ValueError()
        budget, limit = d.get('max_platform_requests', 6), d.get('max_records_per_operation', 10)
        if type(budget) is not int or not 1 <= budget <= 6 or type(limit) is not int or not 1 <= limit <= 10:
            raise ValueError()
        proxy = d.get('local_http_proxy', '')
        if proxy:
            u = urlsplit(proxy)
            if u.scheme != 'http' or u.hostname not in {'127.0.0.1','localhost','::1'} or not u.port or u.username or u.password or u.path not in ('','/') or u.query or u.fragment:
                raise ValueError()
        return {'cookies': cookies, 'queries': queries, 'authors': authors, 'post_id': pid, 'budget': budget, 'limit': limit, 'local_http_proxy':proxy or None}
    except Exception:
        raise ValueError('Local X configuration invalid; values withheld') from None


def objects(data, typename):
    """Yield real objects with JSON pointers; bound nested response processing."""
    seen = 0
    def walk(x, pointer='', embedded=False, depth=0):
        nonlocal seen
        seen += 1
        if seen > 100000 or depth > 64:
            raise ValueError('Response tree too large')
        if isinstance(x, dict):
            if x.get('__typename') == typename:
                yield x, pointer, embedded
            for k, v in x.items():
                key = str(k).replace('~', '~0').replace('/', '~1')
                yield from walk(v, pointer + '/' + key, embedded or k in {'quoted_status_result', 'retweeted_status_result'}, depth + 1)
        elif isinstance(x, list):
            for i, v in enumerate(x):
                yield from walk(v, pointer + '/' + str(i), embedded, depth + 1)
    yield from walk(data)


def normalize(tweet, captured_at, pointer, embedded=False):
    legacy = tweet.get('legacy') or {}
    pid = tweet.get('rest_id') or legacy.get('id_str')
    if not isinstance(pid, str) or not re.fullmatch(r'[1-9]\d{0,19}', pid):
        raise ValueError('Provider post identity missing')
    note = ((tweet.get('note_tweet') or {}).get('note_tweet_results') or {}).get('result') or {}
    field = 'note_tweet.note_tweet_results.result.text' if isinstance(note.get('text'), str) else 'legacy.full_text'
    body = note.get('text') if field != 'legacy.full_text' else legacy.get('full_text')
    if not isinstance(body, str) or not 1 <= len(body) <= 100000:
        raise ValueError('Provider text missing or oversized')
    user = ((tweet.get('core') or {}).get('user_results') or {}).get('result') or (tweet.get('author_results') or {}).get('result') or {}
    ul = user.get('legacy') or {}; uc = user.get('core') or {}
    handle = ul.get('screen_name') or uc.get('screen_name')
    handle = handle if isinstance(handle, str) and re.fullmatch(r'[A-Za-z0-9_]{1,15}', handle) else None
    rawdate = legacy.get('created_at'); stamp = None
    try:
        dt = parsedate_to_datetime(rawdate)
        if dt.tzinfo and dt <= datetime.fromisoformat(captured_at):
            stamp = dt.isoformat()
    except (ValueError, TypeError, OverflowError):
        pass
    def count(k):
        v = legacy.get(k)
        return v if type(v) is int and v >= 0 else None
    def provider_id(v):
        return v if isinstance(v, str) and re.fullmatch(r'[1-9]\d{0,19}', v) else None
    parent = provider_id(legacy.get('in_reply_to_status_id_str'))
    edits = (tweet.get('edit_control') or {}).get('edit_tweet_ids')
    edits = [provider_id(x) for x in edits] if isinstance(edits, list) else None
    return {
        'doc_id': 'x:' + pid, 'record_id': 'x:' + pid, 'post_id': pid, 'platform': 'x',
        'record_kind': 'twscrape_raw_post', 'body': body, 'body_hash': sha256(body.encode('utf8')).hexdigest(),
        'text_field_selected': field, 'raw_json_pointer': pointer, 'embedded_reference': embedded,
        'author_id': provider_id(legacy.get('user_id_str') or user.get('rest_id')), 'author_handle': handle,
        'author_identity_status': 'provider_account_not_verified_real_world_identity',
        'url': f'https://x.com/{handle}/status/{pid}' if handle else None,
        'url_basis': 'provider_identity_constructed_link_browser_access_not_verified',
        'published_at': stamp, 'publication_raw': rawdate,
        'publication_basis': 'provider_current_post_created_at_not_original_edit_history_date',
        'edited_at': None, 'edit_history_ids': edits, 'original_publication_at': None,
        'in_reply_to_status_id': parent, 'conversation_id': provider_id(legacy.get('conversation_id_str')),
        'likes': count('favorite_count'), 'reposts': count('retweet_count'), 'replies': count('reply_count'),
        'quotes': count('quote_count'), 'bookmarks': count('bookmark_count'),
        'counts_captured_at': captured_at, 'counts_are_current_capture_not_historical': True,
        'body_complete': False, 'body_completeness_basis': 'raw_field_preserved_longtext_schema_pending_review',
        'captured_at': captured_at, 'available_at': captured_at, 'analysis_scope': 'text_only',
        'media_processing_status': 'excluded_by_user_request', 'quote_eligible': False, 'metric_eligible': False,
        'annotation_status': 'development_pending_review', 'market_scope': 'unclassified_pending_review',
        'explicit_159995_mention': '159995' in body,
    }


def extract(data, captured_at):
    records, rejected, seen = [], 0, set()
    for tweet, pointer, embedded in objects(data, 'Tweet'):
        try:
            record = normalize(tweet, captured_at, pointer, embedded)
            key = (record['post_id'], record['body_hash'], embedded)
            if key not in seen:
                seen.add(key); records.append(record)
        except (TypeError, ValueError, AttributeError):
            rejected += 1
    return records, rejected
