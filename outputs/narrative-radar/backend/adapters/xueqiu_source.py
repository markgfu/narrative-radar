"""Independent, bounded Xueqiu reader. No upstream crawler implementation is copied."""
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, build_opener, HTTPRedirectHandler

from backend.adapters.akshare_source import CN, now
from backend.domain.schemas import parse_aware

VERSION = "xueqiu-reader-v0.1"
MAX_BYTES = 3 * 1024 * 1024


def valid_id(value):
    value = str(value)
    if not re.fullmatch(r"[1-9]\d{0,19}", value):
        raise ValueError("Invalid public post/author id")
    return value


def load_settings(path):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig")) if Path(path).exists() else {}
    settings = data.get("xueqiu", {})
    cookie = os.environ.get("XUEQIU_COOKIE") or settings.get("cookie", "")
    if not isinstance(cookie, str) or any(x in cookie for x in ("\r", "\n")):
        raise ValueError("Cookie must be a single-line string")
    authors = settings.get("author_ids", [])
    if not isinstance(authors, list) or len(authors) > 5:
        raise ValueError("author_ids must be a list with at most 5 ids")
    return cookie.strip(), list(dict.fromkeys(valid_id(x) for x in authors))


class TextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden, self.media = [], 0, False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        if tag in ("br", "p", "div", "li") and not self.hidden:
            self.parts.append("\n")
        if tag in ("img", "video", "iframe", "audio"):
            self.media = True

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)
        if tag in ("p", "div", "li") and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, value):
        if not self.hidden:
            self.parts.append(value)


def plain_text(value):
    parser = TextParser()
    parser.feed(value)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in "".join(parser.parts).split("\n")]
    return "\n".join(line for line in lines if line), parser.media


def milliseconds(value):
    # Endpoint field is milliseconds; ambiguous seconds/relative dates are not guessed.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 10**12 <= value < 10**14:
        return None
    try:
        return datetime.fromtimestamp(value / 1000, timezone.utc).astimezone(CN).isoformat(timespec="milliseconds")
    except (ValueError, OverflowError, OSError):
        return None


def count_or_na(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def normalize_post(post, captured_at, fetched_from, request_id, origin, expected_id=None):
    parse_aware(captured_at)
    if not isinstance(post, dict):
        raise ValueError("Post must be an object")
    post_id = valid_id(post.get("id"))
    if expected_id is not None and post_id != valid_id(expected_id):
        raise ValueError("Detail returned another post id")
    user = post.get("user") if isinstance(post.get("user"), dict) else {}
    raw_author = post.get("user_id") or user.get("id")
    try:
        author_id = valid_id(raw_author) if raw_author else None
    except ValueError:
        author_id = None  # Deleted/unknown authors may be represented by -1 or 0.
    text = post.get("text")
    text = text if isinstance(text, str) else ""
    body, has_media = plain_text(text)
    excerpt = post.get("description") if isinstance(post.get("description"), str) else None
    blocked = any(post.get(x) is True for x in ("blocked", "blocking", "is_private"))
    truncated = post.get("truncated") if isinstance(post.get("truncated"), bool) else None
    complete = bool(body) and truncated is False and not blocked
    published_at = milliseconds(post.get("created_at"))
    target = post.get("target")
    source_url = None
    url_basis = "not_observed"
    if isinstance(target, str) and re.fullmatch(r"/[1-9]\d{0,19}/[1-9]\d{0,19}", target) and target.rsplit("/", 1)[-1] == post_id:
        if author_id is None or target.split("/")[1] == author_id:
            source_url, url_basis = "https://xueqiu.com" + target, "provider_target"
    if origin == "public_post_page":
        source_url, url_basis = fetched_from, "fetched_page_identity_verified"
    future = published_at is not None and parse_aware(published_at) > parse_aware(captured_at)
    if blocked:
        quality = "blocked_or_private"
    elif not body:
        quality = "missing_text_description_not_substituted"
    elif truncated is True:
        quality = "truncated_requires_detail"
    elif truncated is None:
        quality = "unknown_truncation_flag"
    else:
        quality = "provider_untruncated_text"
    return {
        "doc_id": "xueqiu:" + post_id, "platform": "xueqiu", "post_id": post_id,
        "adapter_version": VERSION, "body": body, "body_hash": sha256(body.encode()).hexdigest(),
        "source_text_html_hash": sha256(text.encode()).hexdigest(),
        "title": post.get("title") if isinstance(post.get("title"), str) else None,
        "search_excerpt": excerpt, "body_complete": complete,
        "body_quality": quality, "body_scope": "text_field_only_no_OCR_or_transcription",
        "contains_embedded_media": has_media, "truncated": truncated,
        "author_hash": sha256(("xueqiu:" + author_id).encode()).hexdigest() if author_id else None,
        "author_category": "account_identity_not_verified" if author_id else "missing_or_deleted_author", "url": source_url,
        "url_basis": url_basis, "request_id": request_id, "fetched_from": fetched_from,
        "capture_origin": origin, "published_at": published_at, "publication_raw": post.get("created_at"),
        "time_precision": "provider_millisecond" if published_at else "unknown",
        "edited_at": milliseconds(post.get("edited_at")), "edit_time_raw": post.get("edited_at"),
        "captured_at": captured_at, "available_at": captured_at, "availability_basis": "first_capture_this_version",
        "quote_eligible": bool(complete and published_at and not future and source_url),
        "future_publication": future,
        "likes": count_or_na(post.get("like_count")), "replies": count_or_na(post.get("reply_count")),
        "reposts": count_or_na(post.get("retweet_count")), "counts_captured_at": captured_at,
        "parent_post_id": str(post.get("retweet_status_id")) if post.get("retweet_status_id") else None,
        "relation_status": "candidate_not_accepted", "annotation_status": "waiting_review"}


def page_post(text, expected_id):
    match = re.search(r"(?:window\.)?SNOWMAN_STATUS\s*=\s*", text)
    if not match:
        raise ValueError("No embedded post object; HTTP200 is not a body")
    post, _ = json.JSONDecoder().raw_decode(text[match.end():].lstrip())
    if not isinstance(post, dict) or str(post.get("id")) != valid_id(expected_id):
        raise ValueError("Page identity mismatch")
    return post


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward a Cookie to a redirected destination.


class XueqiuClient:
    def __init__(self, cookie, private_dir, max_requests=40, timeout=10, interval=1, allowed_hosts=None, referer=None):
        self.cookie, self.private_dir = cookie, Path(private_dir)
        self.private_dir.mkdir(parents=True, exist_ok=False)
        self.max_requests, self.timeout, self.interval = max_requests, timeout, interval
        self.requests, self.last_request = [], 0.0
        self.denied_hosts, self.rate_limited = set(), False
        self.allowed_hosts = set(allowed_hosts or ("xueqiu.com", "www.xueqiu.com", "api.xueqiu.com"))
        self.referer = referer or "https://xueqiu.com/S/SZ159995"
        self.opener = build_opener(NoRedirect())

    def fetch(self, path, params=None, kind="json"):
        host = urlparse(path).hostname
        if host not in self.allowed_hosts or not path.startswith("https://"):
            raise ValueError("Only configured HTTPS platform hosts are allowed")
        host_key = "xueqiu.com" if host == "www.xueqiu.com" else host
        if len(self.requests) >= self.max_requests or self.rate_limited or host_key in self.denied_hosts:
            reason = "budget_exhausted" if len(self.requests) >= self.max_requests else "skipped_rate_limited" if self.rate_limited else "skipped_host_denied"
            return None, {"request_id": None, "url": path, "captured_at": now(), "status": reason}
        delay = self.interval - (time.monotonic() - self.last_request)
        if delay > 0:
            time.sleep(delay)
        url = path + ("?" + urlencode(params) if params else "")
        request_id = f"request-{len(self.requests) + 1:03d}"
        rec = {"request_id": request_id, "url": url, "requested_at": now(),
               "login_configured": bool(self.cookie), "http_status": None, "status": "network_error"}
        headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json,text/html",
                   "Referer": self.referer}
        if self.cookie:
            headers["Cookie"] = self.cookie
        body, obj = b"", None
        try:
            try:
                with self.opener.open(Request(url, headers=headers), timeout=self.timeout) as response:
                    rec["http_status"] = response.status
                    body = response.read(MAX_BYTES + 1)
            except HTTPError as exc:
                rec["http_status"] = exc.code
                body = exc.read(MAX_BYTES + 1)
                if exc.code in (301,302,303,307,308):
                    target = urlparse(exc.headers.get('Location',''))
                    rec['redirect_target_host'] = target.hostname
                    rec['redirect_target_path'] = target.path
            if len(body) > MAX_BYTES:
                rec["status"] = "response_size_exceeded"
                body = body[:MAX_BYTES]
            else:
                try:
                    obj = json.loads(body.decode("utf-8")) if kind == "json" else body.decode("utf-8")
                except (ValueError, UnicodeError):
                    rec["status"] = "not_json_or_decode_error"
                if rec["http_status"] in (401, 403, 429):
                    rec["status"] = {401: "auth_required", 403: "access_denied", 429: "rate_limited"}[rec["http_status"]]
                elif rec["http_status"] in (301, 302, 303, 307, 308):
                    rec["status"] = "redirect_not_followed"
                elif isinstance(obj, dict) and (obj.get("error_code") not in (None, 0, "0") or obj.get("error_description")):
                    code = str(obj.get("error_code", ""))
                    rec["provider_error_code"] = code if re.fullmatch(r"[-\w]{1,30}", code) else "omitted"
                    message = str(obj.get("error_description", ""))
                    rec["status"] = "auth_required" if any(x in message.lower() for x in ("登录", "登陆", "token", "expired", "授权")) else "provider_error"
                elif rec["http_status"] != 200:
                    rec["status"] = "http_error"
                elif obj is not None:
                    rec["status"] = "ok"
        except Exception as exc:
            # Never emit an exception string that may contain the request headers/proxy credentials.
            rec["error_type"] = type(exc).__name__
        finally:
            self.last_request = time.monotonic()
            rec.update(captured_at=now(), bytes=len(body), sha256=sha256(body).hexdigest(),
                       private_snapshot=request_id + ".raw")
            (self.private_dir / rec["private_snapshot"]).write_bytes(body)
            self.requests.append(rec)
            if rec["status"] in ("auth_required", "access_denied"):
                self.denied_hosts.add(host_key)
            elif rec["status"] == "rate_limited":
                self.rate_limited = True
        return obj if rec["status"] == "ok" else None, rec

    def symbol_page(self):
        return self.fetch("https://api.xueqiu.com/query/v1/symbol/search/status.json",
                          {"symbol": "SZ159995", "sort": "time", "page": 1, "count": 20, "source": "all", "q": "", "type": 11, "comment": 0, "hl": 0})

    def author_page(self, author_id):
        return self.fetch("https://xueqiu.com/statuses/user_timeline.json",
                          {"user_id": valid_id(author_id), "page": 1, "count": 5})

    def detail(self, post_id):
        return self.fetch("https://api.xueqiu.com/statuses/show.json", {"id": valid_id(post_id)})
