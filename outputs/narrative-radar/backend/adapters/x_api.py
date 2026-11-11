"""Own official GET-only X reader, disabled until explicitly configured. No upstream code."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler

from backend.domain.schemas import parse_aware

VERSION = 'x-official-reader-v0.1'
MAX_BYTES = 2_000_000


def now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat()


def identity(value):
    if not isinstance(value, str) or not re.fullmatch(r'[1-9]\d{0,19}', value):
        raise ValueError('Expected provider string identity')
    return value


def settings(path):
    data = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
    token = os.environ.get('X_BEARER_TOKEN') or data.get('bearer_token', '')
    if not isinstance(token, str) or any(c in token for c in ['\r', '\n']):
        raise ValueError('Single-line private bearer token required')
    paid = data.get('allow_paid_reads', False)
    if type(paid) is not bool:
        raise ValueError('allow_paid_reads must be Boolean')
    profile = data.get('api_field_profile', 'post_fields_current')
    if profile not in {'post_fields_current', 'tweet_fields_legacy'}:
        raise ValueError('Choose an explicit documented field profile; no automatic retries')
    return token.strip(), paid, profile


def normalize(post, users, captured_at, profile):
    pid = identity(post['id'])
    legacy = profile == 'tweet_fields_legacy'
    key = 'note_tweet' if legacy else 'note_post'
    long = post.get(key)
    body = long.get('text') if isinstance(long, dict) and isinstance(long.get('text'), str) else post.get('text')
    if not isinstance(body, str) or len(body) > 100000:
        raise ValueError('Expected bounded API text; descriptions not substituted')
    stamp = None
    try:
        stamp = parse_aware(post['created_at']).isoformat()
        if parse_aware(stamp) > parse_aware(captured_at):
            stamp = None
    except (ValueError, KeyError, TypeError):
        pass
    author_id = post.get('author_id')
    user = users.get(author_id, {})
    username = user.get('username')
    username = username if isinstance(username, str) and re.fullmatch(r'[A-Za-z0-9_]{1,15}', username) else None
    references = post.get('referenced_tweets' if legacy else 'referenced_posts', [])
    references = references if isinstance(references, list) else []
    parent = next((identity(r['id']) for r in references if isinstance(r, dict) and r.get('type') == 'replied_to'), None)
    history_key = 'edit_history_tweet_ids' if legacy else 'edit_history_post_ids'
    history = post.get(history_key)
    history = [identity(s) for s in history] if isinstance(history, list) else None
    metrics = post.get('public_metrics')
    metrics = metrics if isinstance(metrics, dict) else {}
    def count(key):
        n = metrics.get(key)
        return n if type(n) is int and n >= 0 else None
    return {
        'doc_id': 'x:' + pid, 'record_id': 'x:' + pid, 'post_id': pid, 'platform': 'x',
        'record_kind': 'official_API_post', 'body': body, 'body_hash': sha256(body.encode('utf8')).hexdigest(),
        'text_field_selected': key + '.text' if isinstance(long, dict) and isinstance(long.get('text'), str) else 'text',
        'author_id': author_id, 'author_handle': username, 'author_identity_status': 'API_account_not_real_world_identity_verification',
        'url': f'https://x.com/{username}/status/{pid}' if username else None,
        'url_basis': 'constructed_from_API_identity_not_browser_access_verified',
        'published_at': stamp, 'publication_raw': post.get('created_at'),
        'publication_basis': 'API_current_post_created_at_not_reconstructed_original_edit_history',
        'edit_history_ids': history, 'edit_history_status': 'provided' if history else 'unknown',
        'in_reply_to_status_id': parent, 'references': references,
        'conversation_id': post.get('conversation_id'), 'article_present': bool(post.get('article')),
        'body_complete': False, 'body_scope': 'requested_API_post_text_not_media_article_or_linked_webpage',
        'body_completeness_basis': 'pending_live_schema_and_long_text_validation',
        'likes': count('like_count'), 'replies': count('reply_count'),
        'reposts': count('retweet_count' if legacy else 'repost_count'),
        'captured_at': captured_at, 'available_at': captured_at, 'counts_captured_at': captured_at,
        'quote_eligible': False, 'metric_eligible': False, 'annotation_status': 'development_pending_review',
        'market_scope': 'unclassified_pending_review', 'api_field_profile': profile,
        'explicit_159995_mention': '159995' in body,
        'analysis_scope': 'text_only', 'media_processing_status': 'excluded_by_user_request',
    }


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class XApiClient:
    """At most one billable request, at most10 searched posts + expanded authors."""
    def __init__(self, token, paid_enabled, profile, private_dir, opener=None):
        self.token, self.paid_enabled, self.profile = token, paid_enabled, profile
        self.private_dir = Path(private_dir)
        self.opener = opener or build_opener(NoRedirect())
        self.attempted = False

    def parameters(self):
        if self.profile == 'post_fields_current':
            return {'post.fields': 'created_at,text,note_post,conversation_id,public_metrics,article',
                    'expansions': 'author_id', 'user.fields': 'username,name'}
        return {'tweet.fields': 'created_at,text,note_tweet,conversation_id,public_metrics,author_id,referenced_tweets,edit_history_tweet_ids',
                'expansions': 'author_id', 'user.fields': 'username,name'}

    def lookup(self, post_id):
        return self._fetch('/2/tweets/' + identity(post_id), self.parameters())

    def recent(self, query):
        if not isinstance(query, str) or not 1 <= len(query) <= 256 or any(c in query for c in ['\r', '\n']):
            raise ValueError('Bounded single query required')
        return self._fetch('/2/tweets/search/recent', {**self.parameters(), 'query': query, 'max_results': 10})

    def _fetch(self, path, params):
        if not self.token or not self.paid_enabled or self.attempted:
            return None, {'status': 'missing_token' if not self.token else 'paid_reads_disabled' if not self.paid_enabled else 'one_request_budget_exhausted', 'api_calls': 0}
        if not (re.fullmatch(r'/2/tweets/[1-9]\d{0,19}', path) or path == '/2/tweets/search/recent'):
            raise ValueError('Only official read endpoints allowed')
        self.attempted = True
        rec = {'status': 'network_error', 'api_calls': 1, 'path': path,
               'requested_at': now(), 'api_field_profile': self.profile, 'http_status': None}
        body, data = b'', None
        try:
            req = Request('https://api.x.com' + path + '?' + urlencode(params),
                          headers={'Authorization': 'Bearer ' + self.token, 'Accept': 'application/json'}, method='GET')
            try:
                with self.opener.open(req, timeout=15) as r:
                    rec['http_status'] = r.status
                    body = r.read(MAX_BYTES + 1)
            except HTTPError as e:
                rec['http_status'] = e.code
                body = e.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                rec['status'] = 'response_size_exceeded'
                body = body[:MAX_BYTES]
            elif rec['http_status'] != 200:
                rec['status'] = {401: 'auth_required', 402: 'credits_required', 403: 'access_denied', 429: 'rate_limited'}.get(rec['http_status'], 'http_error_no_retry')
            else:
                data = json.loads(body)
                if not isinstance(data, dict):
                    raise ValueError('Expected API object')
                rec['status'] = 'partial_success' if data.get('errors') else 'ok'
        except Exception as e:
            rec['error_type'] = type(e).__name__
        rec.update(captured_at=now(), bytes=len(body), response_sha256=sha256(body).hexdigest())
        self.private_dir.mkdir(parents=True, exist_ok=False)
        (self.private_dir / 'response.raw').write_bytes(body)
        return data, rec
