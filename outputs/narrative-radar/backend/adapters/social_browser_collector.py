"""Bounded, visible-DOM social intake in an owner's dedicated browser profile.

This module deliberately has no platform HTTP client, cookie accessor, signed API
call, hidden application-state reader or challenge solver.  Browser login is an
explicit human operation.  Captured text is a candidate, not a verified article,
publication timestamp, financial fact, research denominator or hot-list claim.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import queue
import re
import threading
from urllib.parse import parse_qs, quote, unquote, urlsplit, urlunsplit
import uuid


VERSION = "social-browser-observation-v1"
PLATFORMS = ("xueqiu", "weibo", "xiaohongshu")
BODY_SCOPE = "visible_own_post_text_only_no_images_video_or_reposts"
HOMES = {"xueqiu": "https://xueqiu.com/", "weibo": "https://weibo.com/", "xiaohongshu": "https://www.xiaohongshu.com/"}
ROOT_SELECTORS = {
    "xueqiu": [".article--full", ".article__bd", ".status-detail"],
    "weibo": ["[class*='detail_wbtext']", "article", ".WB_detail"],
    "xiaohongshu": ["#noteContainer", ".note-detail-container", ".note-detail-mask .note-container"],
}
BODY_SELECTORS = {
    "xueqiu": [".article__bd__detail", ".article__bd__text", ".status-detail .status-content"],
    "weibo": ["[class*='detail_wbtext']", ".WB_text", "[node-type='feed_list_content_full']"],
    "xiaohongshu": ["#detail-desc", ".note-content .desc", ".note-content .note-text"],
}
SEARCH_SELECTORS = {
    "xueqiu": "a[href]", "weibo": ".card-wrap[mid] a[href], [class*='from'] a[href]",
    "xiaohongshu": "section.note-item a[href], .feeds-container a[href]",
}
MAX_DETAIL_TEXT = 100_000
MAX_DOM_TEXT = 250_000


class BrowserHalt(RuntimeError):
    def __init__(self, status, http_status=None, *, snapshot=None, navigation=None):
        self.status = status
        self.http_status = http_status
        self.snapshot = snapshot
        self.navigation = navigation
        super().__init__(status)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def validate_platform(platform):
    if platform not in PLATFORMS:
        raise ValueError("Unsupported visible-browser platform")
    return platform


def validate_queries(queries):
    if (not isinstance(queries, list) or not 1 <= len(queries) <= 2
            or any(not isinstance(q, str) or not q.strip() or len(q) > 80
                   or any(ord(c) < 32 for c in q) or re.search(r"https?://|(?:^|\s)site:", q, re.I) for q in queries)
            or len(set(queries)) != len(queries)):
        raise ValueError("One or two distinct literal queries, at most 80 characters each, required")
    return list(queries)


def search_url(platform, query):
    validate_platform(platform)
    validate_queries([query])
    escaped = quote(query, safe="")
    return {"xueqiu": "https://xueqiu.com/k?q=" + escaped,
            "weibo": "https://s.weibo.com/weibo?q=" + escaped,
            "xiaohongshu": "https://www.xiaohongshu.com/search_result?keyword=" + escaped + "&source=web_search_result_notes"}[platform]


def _search_query_values(platform, value):
    """Read only the platform keyword, with the observed AI-route extra encoding.

    Legacy routes keep exactly one parse_qs decode. The XHS AI search UI has
    actually emitted a doubly encoded keyword; only that exact route may apply
    one further strict UTF-8 unquote, whose canonical encoding must round-trip.
    Duplicate parameters remain duplicate values and cannot pass a one-query gate.
    """
    key = "keyword" if platform == "xiaohongshu" else "q"
    parsed = urlsplit(value)
    ai_route = platform == "xiaohongshu" and parsed.path.rstrip("/") == "/search_result_ai"
    values = parse_qs(parsed.query, keep_blank_values=True,
                      **({"encoding": "utf-8", "errors": "strict"} if ai_route else {})).get(key)
    if not ai_route or not values:
        return values
    decoded = []
    for raw in values:
        if "%" not in raw:
            decoded.append(raw)
            continue
        effective = unquote(raw, encoding="utf-8", errors="strict")
        if quote(effective, safe="") != raw:
            raise ValueError("Noncanonical AI-search keyword encoding")
        decoded.append(effective)
    return decoded


def observed_post_url(platform, value):
    """Validate an actually observed link; never construct a post from an ID."""
    validate_platform(platform)
    if not isinstance(value, str) or len(value) > 4000 or any(ord(c) < 32 for c in value):
        raise ValueError("Observed source URL required")
    u = urlsplit(value)
    if u.scheme != "https" or u.username or u.password or u.port not in (None, 443):
        raise ValueError("Public HTTPS source required")
    if platform == "xueqiu":
        match = re.fullmatch(r"/([1-9]\d{0,19})/([1-9]\d{0,19})/?", u.path)
        valid = u.hostname in {"xueqiu.com", "www.xueqiu.com"}
    elif platform == "weibo":
        match = re.fullmatch(r"/([1-9]\d{0,19})/([A-Za-z0-9]{1,30})/?", u.path)
        valid = u.hostname == "weibo.com"
    else:
        match = re.fullmatch(r"/(?:explore|search_result)/([0-9a-f]{24})/?", u.path)
        valid = u.hostname == "www.xiaohongshu.com"
    if not valid or match is None:
        raise ValueError("Source host/path is not an observed platform post")
    return urlunsplit(("https", u.hostname, u.path.rstrip("/"), "", "")), match.groups()[-1]


def parse_native_count(raw):
    """Preserve a bounded display count conservatively; approximate units stay null."""
    if raw is None:
        return None
    if not isinstance(raw, str) or len(raw) > 80:
        raise ValueError("Visible count display must be a bounded string or null")
    text = raw.strip()
    # '1.2万', '100+', '赞' and missing values do not prove an exact native count.
    return int(text.replace(",", "")) if re.fullmatch(r"(?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})", text) else None


def page_status(snapshot):
    """Read explicit visible blockers, not arbitrary words in a post's body."""
    if not isinstance(snapshot, dict):
        raise ValueError("Visible DOM snapshot object required")
    blockers = snapshot.get("blockers", [])
    if not isinstance(blockers, list):
        raise ValueError("Observed blockers must be a list")
    priorities = ("human_verification_required", "rate_limited", "needs_login", "access_denied")
    for status in priorities:
        if any(isinstance(b, dict) and b.get("visible") is True and b.get("kind") == status for b in blockers):
            return status
    return "normal"


def _text(value, maximum, required=False):
    if value is None and not required:
        return None
    if not isinstance(value, str) or len(value) > maximum or (required and not value):
        raise ValueError("Bounded visible text field required")
    return value


def normalize_snapshot(platform, query, snapshot, observed_at):
    """Pure validator for own-post DOM fields; usable with actual CUA snapshots.

    snapshot fields: source_url, body_fields:[{selector,text,visible}], optional
    author/title/publication_raw/edited_raw, engagement_raw and blockers.  One
    unique visible own-text field is required.  No body-derived date guessing.
    """
    validate_platform(platform)
    validate_queries([query])
    stamp = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("Aware DOM observation time required")
    if page_status(snapshot) != "normal":
        raise ValueError("Visible blocker prevents material admission")
    if (snapshot.get("root_count") != 1 or type(snapshot.get("root_count")) is not int
            or snapshot.get("root_selector") not in ROOT_SELECTORS[platform]):
        raise ValueError("Exactly one trusted visible detail root required")
    source, post_id = observed_post_url(platform, snapshot.get("source_url"))
    fields = snapshot.get("body_fields")
    if not isinstance(fields, list) or len(fields) > 20:
        raise ValueError("Bounded own-post DOM fields required")
    visible = [field for field in fields if isinstance(field, dict) and field.get("visible") is True]
    unique = {}
    for field in visible:
        text = _text(field.get("text"), MAX_DETAIL_TEXT, required=True)
        selector = _text(field.get("selector"), 200, required=True)
        if selector not in BODY_SELECTORS[platform]:
            raise ValueError("Body selector is outside the reviewed own-post DOM fields")
        unique.setdefault(text, selector)
    if len(unique) != 1:
        raise ValueError("Missing or ambiguous own-post body; quoted/reply fields must be separate")
    body, selector = next(iter(unique.items()))
    raw = snapshot.get("engagement_raw", {})
    if not isinstance(raw, dict) or set(raw) - {"likes", "comments", "reposts", "bookmarks"}:
        raise ValueError("Expected the three distinct native engagement displays")
    engagement_raw = {key: _text(raw.get(key), 80) for key in ("likes", "comments", "reposts")}
    if "bookmarks" in raw:
        engagement_raw["bookmarks"] = _text(raw.get("bookmarks"), 80)
    engagement_root = None
    if platform == "xiaohongshu" and "engagement_root_count" in snapshot:
        count = snapshot.get("engagement_root_count")
        selector_value = snapshot.get("engagement_root_selector")
        if type(count) is not int or count < 0 or count > 100:
            raise ValueError("Invalid visible own-post toolbar count")
        # Earlier immutable captures used this generic selector. Keep their
        # readback compatible; new DOM collection uses only the own-post parent.
        accepted_selectors = snapshot_arguments(platform, "detail")["toolbarSelectors"] + [".interactions"]
        if selector_value is not None and selector_value not in accepted_selectors:
            raise ValueError("Unknown visible own-post toolbar selector")
        if count and selector_value is None:
            raise ValueError("A visible own-post toolbar needs its observed selector")
        if count != 1 and any(value is not None for value in engagement_raw.values()):
            raise ValueError("An ambiguous or missing own-post toolbar cannot supply counts")
        engagement_root = {"selector": selector_value, "count": count}
    date_evidence = snapshot.get("date_evidence", [])
    if not isinstance(date_evidence, list) or len(date_evidence) > 40:
        raise ValueError("Bounded visible date evidence required")
    date_evidence = [{"selector": _text(item.get("selector"), 200, required=True),
                      "text": _text(item.get("text"), 500),
                      "field": item.get("field"), "visible": True}
                     for item in date_evidence if isinstance(item, dict) and item.get("visible") is True]
    if any(item["field"] not in {"date", "edit"} for item in date_evidence):
        raise ValueError("Unknown visible date field")
    publication = _text(snapshot.get("publication_raw"), 500)
    edited = _text(snapshot.get("edited_raw"), 500)
    # Explicit editing labels cannot silently occupy the publication field.
    if publication and re.match(r"^\s*(?:编辑于|编辑时间|最后编辑|Edited|Updated)", publication, re.I):
        if edited and edited != publication:
            raise ValueError("Conflicting explicit edit displays")
        publication, edited = None, publication
    proof = {"source_url": source, "root_selector": snapshot["root_selector"], "root_count": 1,
             "body_selector": selector, "body": body,
             "publication_raw": publication, "edited_raw": edited, "engagement_raw": engagement_raw,
             "date_evidence": date_evidence, "engagement_root": engagement_root,
             "observed_at": observed_at, "own_body_unique_fields": 1}
    result = {"schema_version": VERSION, "platform": platform, "query": query,
              "source_url": source, "post_id": post_id,
              "author": _text(snapshot.get("author"), 500), "title": _text(snapshot.get("title"), 1000),
              "body": body, "body_hash": sha256(body.encode("utf8")).hexdigest(),
              "body_utf16_length": len(body.encode("utf-16-le")) // 2, "body_scope": BODY_SCOPE,
              "observed_at": observed_at, "publication_raw": publication, "edited_raw": edited,
              "published_at": None, "edited_at": None, "publication_status": "requires_independent_date_review",
              "date_evidence": date_evidence,
              "engagement_root": engagement_root,
              "engagement_raw": engagement_raw,
              "engagement": {key: parse_native_count(value) for key, value in engagement_raw.items()},
              "counts_observed_at": observed_at, "page_status": "captured",
              "body_complete": False, "body_completeness_basis": "visible_own_text_not_whole_multimedia_certification",
              "unexpanded_control_visible": snapshot.get("unexpanded_control_visible") is True,
              "acquisition": "dedicated_visible_browser_dom", "author_identity_verified": False,
              "metric_eligible": False, "quote_eligible": False, "daily_eligible": False,
              "heat_status": "requires_platform_policy_and_date_review", "media_processing_status": "excluded_by_user_request",
              "dom_proof": {"schema_version": "visible-social-dom-proof-v1", "body_selector": selector,
                            "root_selector": snapshot["root_selector"], "root_count": 1,
                            "own_body_unique_fields": 1, "snapshot_sha256": sha256(pack(proof).encode("utf8")).hexdigest(),
                            "proof_fields": proof}}
    if result["unexpanded_control_visible"]:
        result["body_completeness_basis"] = "visible_text_still_has_unexpanded_control"
    return result


def private_path(root, path):
    root = Path(root).resolve()
    private = (root / ".private-social").resolve()
    target = Path(path).resolve()
    if target == private or not target.is_relative_to(private):
        raise ValueError("Browser profiles and capture outputs must remain in .private-social")
    return target


def _platform_dir(root, platform):
    validate_platform(platform)
    return private_path(root, Path(root) / ".private-social/browser-collection" / platform)


def _write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8") as stream:
        stream.write(pack(value))


def _events(root, platform):
    path = _platform_dir(root, platform) / "stop-events.jsonl"
    if not path.exists():
        return []
    if path.stat().st_size > 500_000:
        raise ValueError("Browser stop journal requires manual review")
    rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line]
    if len(rows) > 1000 or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Invalid browser stop journal")
    return rows


def browser_stop(root, platform):
    active = None
    for event in _events(root, platform):
        if event.get("event") == "stop":
            active = event
        elif (event.get("event") == "human_login_confirmation" and active
              and active.get("status") == "needs_login" and event.get("acknowledged_stop_id") == active.get("id")):
            active = None
        elif (event.get("event") == "human_session_review" and active
              and active.get("status") in {"needs_login", "human_verification_required"}
              and event.get("acknowledged_stop_id") == active.get("id")
              and event.get("human_confirmed") is True
              and type(event.get("verified_post_links")) is int and event["verified_post_links"] > 0
              and isinstance(event.get("query"), str)
              and (active.get("query") is None or active["query"] == event["query"])):
            active = None
    return active


def _append_event(root, platform, event):
    directory = _platform_dir(root, platform)
    directory.mkdir(parents=True, exist_ok=True)
    _events(root, platform)
    with (directory / "stop-events.jsonl").open("a", encoding="utf8") as stream:
        stream.write(pack(event) + "\n")


def safe_destination(value):
    """Diagnostic origin only: never query, path, credentials or access markers."""
    try:
        u = urlsplit(value)
        host = u.hostname
        if host is not None and (len(host) > 255 or not re.fullmatch(r"[A-Za-z0-9.:-]+", host)):
            host = "invalid_host_withheld"
        return {"final_scheme": u.scheme if re.fullmatch(r"[a-zA-Z][a-zA-Z0-9+.-]{0,30}", u.scheme) else None,
                "final_host": host}
    except (ValueError, TypeError):
        return {"final_scheme": None, "final_host": None}


def _login_result(root, platform, answer):
    answer["finished_at"] = now()
    _write_new(_platform_dir(root, platform) / "login-receipts" / (answer["receipt_id"] + ".json"), answer)
    return answer


def failure_proof(directory, platform, query, stage, status, snapshot, observed_at=None):
    """Private visible evidence, omitting every transient link query/access token."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    source = snapshot.get("source_url")
    origin = safe_destination(source)
    try:
        if not isinstance(source, str):
            raise ValueError("No visible final source URL")
        source_parts = urlsplit(source)
        path = source_parts.path
        path = path if len(path) <= 2000 and not any(ord(c) < 32 for c in path) else None
    except (ValueError, TypeError):
        path = None
    observed_query = None
    try:
        navigation_gate(platform, source, "search")
        values = _search_query_values(platform, source)
        if (values and len(values) == 1 and 0 < len(values[0]) <= 80
                and not any(ord(c) < 32 for c in values[0])):
            observed_query = values[0]
    except (BrowserHalt, ValueError, TypeError):
        pass
    links = []
    for link in snapshot.get("links", [])[:120]:
        if not isinstance(link, dict):
            continue
        try:
            canonical, post_id = observed_post_url(platform, link.get("href"))
        except (ValueError, TypeError):
            continue
        links.append({"source_url": canonical, "post_id": post_id, "display_raw": _text(link.get("text"), 1000)})
    blockers = []
    for blocker in snapshot.get("blockers", [])[:40]:
        if isinstance(blocker, dict):
            blockers.append({"kind": _text(blocker.get("kind"), 100), "selector": _text(blocker.get("selector"), 300),
                             "visible": blocker.get("visible") is True, "display_raw": _text(blocker.get("display_raw"), 4000)})
    visible_fields = []
    for field in snapshot.get("body_fields", [])[:20]:
        if isinstance(field, dict) and field.get("visible") is True:
            visible_fields.append({"selector": _text(field.get("selector"), 200), "visible": True,
                                   "text": _text(field.get("text"), MAX_DETAIL_TEXT)})
    proof = {"schema_version": "visible-social-dom-failure-v1", "platform": platform, "query": query,
             "stage": stage, "status": status, "observed_at": observed_at or now(),
             **origin, "final_path": path, "blockers": blockers, "root_selector": snapshot.get("root_selector"),
             "observed_search_query": observed_query,
             "observed_search_query_basis": "single_platform_query_parameter_of_DOM_observed_url" if observed_query is not None else "missing_invalid_or_not_a_search_route",
             "root_count": snapshot.get("root_count"), "body_fields": visible_fields,
             "post_links": links, "visible_dom_text": _text(snapshot.get("dom_text"), MAX_DOM_TEXT),
             "cookie_or_hidden_state_read": False}
    filename = "failed-dom-" + uuid.uuid4().hex[:12] + ".json"
    _write_new(Path(directory) / filename, proof)
    return {"capture_file": filename, "capture_sha256": sha256(pack(proof).encode("utf8")).hexdigest()}


@contextmanager
def profile_lock(root, platform, *, require_clear=False):
    directory = _platform_dir(root, platform)
    directory.mkdir(parents=True, exist_ok=True)
    stream = (directory / "profile.lock").open("a+b")
    stream.seek(0)
    if not stream.read(1):
        stream.write(b"0")
        stream.flush()
    stream.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, BlockingIOError):
        stream.close()
        raise RuntimeError("dedicated_browser_profile_busy") from None
    try:
        # The preflight may have run before another owner process wrote its
        # refusal. Recheck while holding the same profile's exclusive lock.
        if require_clear and browser_stop(root, platform):
            raise BrowserHalt("blocked_previous_browser_stop")
        yield directory / "profile"
    finally:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def runtime_status(root, platform, channel="msedge"):
    validate_platform(platform)
    if channel not in {"msedge", "chrome", "chromium"}:
        raise ValueError("Supported installed browser channel required")
    dependency = importlib.util.find_spec("playwright") is not None
    edge = [Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Microsoft/Edge/Application/msedge.exe"]
    chrome = [Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Google/Chrome/Application/chrome.exe",
              Path(os.environ.get("LOCALAPPDATA", "C:/Users/Default/AppData/Local")) / "Google/Chrome/Application/chrome.exe"]
    installed = any(path.is_file() for path in (edge if channel == "msedge" else chrome)) if os.name == "nt" and channel != "chromium" else None
    stopped = browser_stop(root, platform)
    return {"schema_version": VERSION, "platform": platform, "playwright_available": dependency,
            "channel": channel, "installed_channel_detected": installed,
            "profile_present": (_platform_dir(root, platform) / "profile").is_dir(),
            "browser_stop": {key: stopped.get(key) for key in ("id", "status", "observed_at")} if stopped else None,
            "api_stops_untouched": True, "cookies_read": False, "network_checked": False, "browser_started": False,
            "status": "playwright_dependency_missing" if not dependency else "installed_browser_missing" if installed is False else "local_configuration_only_not_login_check"}


# This script reads document/visible DOM only. It has no fetch/XHR, cookies,
# storage, page globals, React/Vue state, request interception or hidden JSON.
DOM_SCRIPT = r"""(arg) => {
  const visible = el => !!el && !!el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden' && getComputedStyle(el).display !== 'none';
  const text = el => visible(el) ? el.innerText : null;
  const all = (sel, base=document) => [...(base.matches && base.matches(sel)?[base]:[]),...base.querySelectorAll(sel)].filter(visible);
  const first = (selectors, base=document) => { for(const s of selectors){ const nodes=all(s,base); if(nodes.length===1)return {selector:s,text:text(nodes[0]),visible:true}; }return null;};
  const explicit = [];
  const blockerSelectors = ['[role="dialog"]','.login-container','.login-modal','.login-box','.captcha-container','[class*="captcha"]','[id*="captcha"]','.verify-box','.error-page','.error-wrap'];
  for(const sel of blockerSelectors)for(const node of all(sel)){
    const value=(text(node)||'').slice(0,4000);
    const explicitChallenge=/安全验证|拖动滑块|滑动完成|完成验证|人机验证|异常访问|图形验证码|图片验证码|点击(?:下图|图片|图中)|Verify you are human|Security verification/i.test(value);
    const challengeWidget=/captcha|verify/.test(sel)&&all('canvas,[role="slider"],[class*="slider"],[class*="puzzle"],img[alt*="验证码"]',node).length>0;
    let kind=explicitChallenge||challengeWidget?'human_verification_required':/操作频繁|请求频繁|访问频繁|稍后再试|Too many requests/i.test(value)?'rate_limited':/扫码登录|请先登录|登录后查看|登录后可|手机登录|登录或注册|验证码登录|短信验证码|手机验证码|获取验证码|发送验证码|Log in to continue/i.test(value)?'needs_login':/禁止访问|访问受限|Access denied/i.test(value)?'access_denied':null;
    if(kind)explicit.push({visible:true,kind,selector:sel,display_raw:value});
  }
  let root=null,rootSelector=null,rootCount=0;for(const s of arg.rootSelectors){const found=all(s);if(found.length){rootCount=found.length;rootSelector=s;if(found.length===1)root=found[0];break;}}
  const searchLinks=arg.mode==='search'?all(arg.searchSelector).slice(0,120):[];
  const limitedBody = (text(document.body)||'').slice(0,250000);
  if(limitedBody.length < 800 && !explicit.length && rootCount===0 && searchLinks.length===0){
    const kind=/安全验证|拖动滑块|人机验证|图形验证码|图片验证码|完成验证|Verify you are human/i.test(limitedBody)?'human_verification_required':/访问频繁|请求频繁|Too many requests/i.test(limitedBody)?'rate_limited':/请先登录|登录后查看|扫码登录|验证码登录|短信验证码|获取验证码/i.test(limitedBody)?'needs_login':null;
    if(kind)explicit.push({visible:true,kind,selector:'body_short_blocking_page',display_raw:limitedBody.slice(0,4000)});
  }
  if(arg.mode==='search')return {source_url:location.href,blockers:explicit,links:searchLinks.map(a=>({href:a.href,text:(text(a)||'').slice(0,1000)})),dom_text:limitedBody};
  const gate={source_url:location.href,blockers:explicit,root_selector:rootSelector,root_count:rootCount};
  if(arg.mode==='gate'||!root)return {...gate,body_fields:[],dom_text:limitedBody};
  const fields=[];for(const s of arg.bodySelectors)for(const el of all(s,root))fields.push({selector:s,text:text(el),visible:true});
  const dateEvidence=[];for(const [field,selectors] of [['date',arg.dateSelectors],['edit',arg.editSelectors]])for(const s of selectors)for(const el of all(s,root)){
    if(dateEvidence.length<40)dateEvidence.push({field,selector:s,text:text(el),visible:true});
  }
  const consistent = field => {const values=[...new Set(dateEvidence.filter(e=>e.field===field).map(e=>e.text))];return values.length===1?values[0]:null;};
  const author=first(arg.authorSelectors,root),title=first(arg.titleSelectors,root);
  // Never let a comment's like count stand in for the own-post toolbar.
  let countRoot=root,countRootSelector=null,countRootCount=null;
  if(arg.toolbarSelectors){countRoot=null;countRootCount=0;for(const s of arg.toolbarSelectors){const found=all(s,root);if(found.length){countRootCount=found.length;countRootSelector=s;if(found.length===1)countRoot=found[0];break;}}}
  const counts={};for(const key of Object.keys(arg.countSelectors)){const item=countRoot?first(arg.countSelectors[key],countRoot):null;counts[key]=item?item.text:null;}
  const expand=all(arg.expandSelector,root).filter(el=>/^(展开|展开全文|全文|查看全文|Show more)$/.test((text(el)||'').trim()));
  return {...gate,body_fields:fields,author:author?author.text:null,title:title?title.text:null,publication_raw:consistent('date'),edited_raw:consistent('edit'),date_evidence:dateEvidence,engagement_raw:counts,engagement_root_selector:countRootSelector,engagement_root_count:countRootCount,unexpanded_control_visible:expand.length>0,dom_text:limitedBody};
}"""


def navigation_gate(platform, final_url, mode, response=None, expected_id=None):
    """A refusal or unexpected final destination stops before any UI expansion."""
    status = getattr(response, "status", None)
    if status in {401, 403, 429}:
        raise BrowserHalt({401: "needs_login", 403: "access_denied", 429: "rate_limited"}[status], status)
    try:
        u = urlsplit(final_url)
        if (u.scheme != "https" or u.username or u.password or u.port not in (None, 443)):
            raise ValueError("Untrusted final navigation")
        login = (u.hostname in {"passport.weibo.com", "passport.weibo.cn"}
                 or u.hostname in {"weibo.com", "xueqiu.com", "www.xueqiu.com", "www.xiaohongshu.com"}
                 and re.search(r"/(?:login|signin|passport|account/login)(?:/|$)", u.path, re.I))
        if mode in {"home", "home_confirmed"}:
            homes = {"xueqiu": {"xueqiu.com", "www.xueqiu.com"}, "weibo": {"weibo.com", "passport.weibo.com", "passport.weibo.cn"},
                     "xiaohongshu": {"www.xiaohongshu.com"}}[platform]
            if u.hostname not in homes:
                raise ValueError("Login navigation left the selected platform")
            normal_hosts = {"xueqiu": {"xueqiu.com", "www.xueqiu.com"}, "weibo": {"weibo.com"}, "xiaohongshu": {"www.xiaohongshu.com"}}[platform]
            if mode == "home_confirmed" and (login or u.hostname not in normal_hosts):
                raise BrowserHalt("needs_login")
            return
        if login:
            raise BrowserHalt("needs_login")
        if mode == "search":
            allowed = {"xueqiu": {("xueqiu.com", "/k"), ("www.xueqiu.com", "/k")}, "weibo": {("s.weibo.com", "/weibo")},
                       "xiaohongshu": {("www.xiaohongshu.com", "/search_result"),
                                         ("www.xiaohongshu.com", "/search_result_ai")}}[platform]
            if (u.hostname, u.path.rstrip("/")) not in allowed:
                raise ValueError("Search left the selected platform route")
        else:
            _, actual = observed_post_url(platform, final_url)
            if actual != expected_id:
                raise ValueError("Detail identity differs from observed candidate")
    except (ValueError, TypeError):
        raise BrowserHalt("unexpected_navigation_destination") from None


def detail_gate(platform, snapshot):
    status = page_status(snapshot)
    if status != "normal":
        raise BrowserHalt(status)
    if (type(snapshot.get("root_count")) is not int or snapshot["root_count"] != 1
            or snapshot.get("root_selector") not in ROOT_SELECTORS[platform]):
        raise BrowserHalt("detail_root_missing_or_ambiguous")
    return snapshot["root_selector"]


def _navigate_observe(page, platform, target_url, *, mode, query=None, expected_id=None,
                      proof_directory=None, stage=None, render_ms=1500):
    """One navigation, then inspect that same visible page even after a load timeout.

    Returns (snapshot, navigation_receipt). No navigation/refresh/retry follows a
    timeout. HTTP refusals always win over a rendered or cached document. The
    receipt does not contain transient URL parameters or source access tokens.
    """
    receipt = {"started_at": now(), "finished_at": None, "navigation_count": 1,
               "wait_until": "domcontentloaded", "timeout_ms": 25_000,
               "timed_out": False, "timeout_at": None, "error_type": None,
               "http_status": None, "response_seen": False, "dom_observed_at": None,
               "observed_search_query": None, "continued_from_same_navigation": False}
    statuses = []
    captured = None
    def received(response):
        if (response.request.is_navigation_request()
                and response.frame == page.main_frame):
            statuses.append(response.status)
    listening = hasattr(page, "on")
    if listening:
        page.on("response", received)
    try:
        response = None
        navigation_error = False
        try:
            response = page.goto(target_url, wait_until="domcontentloaded", timeout=25_000)
        except Exception as exc:
            # Playwright's TimeoutError is lazy-loaded; builtin TimeoutError is
            # also accepted for isolated fake-runtime tests, never arbitrary errors.
            is_timeout = isinstance(exc, TimeoutError) or (type(exc).__name__ == "TimeoutError"
                         and type(exc).__module__.startswith("playwright"))
            if not is_timeout:
                receipt["error_type"] = type(exc).__name__
                navigation_error = True
            else:
                receipt.update(timed_out=True, timeout_at=now(), error_type=type(exc).__name__)
        returned_status = getattr(response, "status", None)
        if returned_status is not None:
            statuses.append(returned_status)
        receipt.update(safe_destination(page.url), response_seen=bool(statuses),
                       http_status=statuses[-1] if statuses else None)
        refusal = next((status for status in reversed(statuses) if status in {401, 403, 429}), None)
        if refusal is not None:
            receipt["http_status"] = refusal
            raise BrowserHalt({401: "needs_login", 403: "access_denied", 429: "rate_limited"}[refusal],
                              refusal, navigation=receipt)
        if navigation_error:
            raise BrowserHalt("navigation_failed", navigation=receipt)
        navigation_gate(platform, page.url, mode, response, expected_id)
        if not receipt["timed_out"] and render_ms:
            page.wait_for_timeout(render_ms)
        try:
            captured = page.evaluate(DOM_SCRIPT, snapshot_arguments(platform, mode))
            receipt["dom_observed_at"] = now()
        except Exception as exc:
            receipt["dom_error_type"] = type(exc).__name__
            raise BrowserHalt("navigation_dom_observation_failed", navigation=receipt) from None
        # Browser events can be delivered while the render wait / DOM read runs.
        receipt.update(response_seen=bool(statuses), http_status=statuses[-1] if statuses else None)
        refusal = next((status for status in reversed(statuses) if status in {401, 403, 429}), None)
        if refusal is not None:
            receipt["http_status"] = refusal
            raise BrowserHalt({401: "needs_login", 403: "access_denied", 429: "rate_limited"}[refusal],
                              refusal, snapshot=captured, navigation=receipt)
        if mode == "search":
            try:
                values = _search_query_values(platform, captured.get("source_url", ""))
            except (TypeError, ValueError):
                values = None
            if values and len(values) == 1:
                receipt["observed_search_query"] = values[0]
            review_search_gate(platform, query, page.url, captured)
        elif mode in {"detail", "gate"}:
            navigation_gate(platform, captured.get("source_url"), "detail", expected_id=expected_id)
            navigation_gate(platform, page.url, "detail", expected_id=expected_id)
            detail_gate(platform, captured)
        elif page_status(captured) not in {"normal", "needs_login"}:
            raise BrowserHalt(page_status(captured))
        receipt["continued_from_same_navigation"] = receipt["timed_out"]
        return captured, receipt
    except BrowserHalt as exc:
        exc.snapshot = captured
        exc.navigation = receipt
        raise
    finally:
        receipt["finished_at"] = now()
        if receipt["timed_out"] and proof_directory is not None:
            receipt["timeout_proof"] = failure_proof(proof_directory, platform, query,
                stage or mode, "navigation_wait_timed_out", captured or {"source_url": page.url})
        if listening:
            remover = getattr(page, "remove_listener", None) or getattr(page, "off", None)
            if remover:
                remover("response", received)


def xhs_search_visible_ui(page, query, *, proof_directory=None):
    """Use the observed search input once; read visible results, never hidden state.

    At most one ordinary HOME navigation and one fill/Enter pair are allowed.
    Six visible-DOM reads and a 12-second polling window bound normal readiness
    checks. A synchronous DOM evaluation still needs the caller's process deadline.
    This function does not clear a persisted login/refusal stop or certify login.
    """
    from time import monotonic

    validate_queries([query])
    platform = "xiaohongshu"
    stamp = lambda: datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    receipt = {"schema_version": "xhs-visible-ui-search-v1", "started_at": stamp(),
               "finished_at": None, "status": "pending", "query": query,
               "navigation_count": 0, "ui_action_count": 0, "fill_count": 0,
               "submit_count": 0, "dom_read_count": 0, "max_dom_reads": 6,
               "poll_budget_ms": 12_000, "response_seen": False, "http_status": None,
               "verified_post_links": None, "cookies_read": False,
               "navigations": [], "steps": []}
    statuses, captured = [], None

    def destination(value):
        safe = safe_destination(value)
        try:
            parsed = urlsplit(value)
            safe["final_path"] = parsed.path if len(parsed.path) <= 2000 else None
            values = _search_query_values(platform, value)
            safe["observed_search_query"] = (values[0] if values and len(values) == 1
                and 0 < len(values[0]) <= 80 and not any(ord(c) < 32 for c in values[0]) else None)
        except (TypeError, ValueError):
            safe.update(final_path=None, observed_search_query=None)
        return safe

    def route(value):
        try:
            parsed = urlsplit(value)
            if (parsed.scheme != "https" or parsed.hostname != "www.xiaohongshu.com"
                    or parsed.username or parsed.password or parsed.port not in (None, 443)):
                return "untrusted"
            path = parsed.path.rstrip("/")
            if path in {"", "/explore"}:
                return "home"
            if path in {"/search_result", "/search_result_ai"}:
                values = _search_query_values(platform, value)
                return "matching_search" if values == [query] else "different_search"
            return "other_platform_path"
        except (TypeError, ValueError):
            return "untrusted"

    def received(response):
        if response.request.is_navigation_request() and response.frame == page.main_frame:
            statuses.append(response.status)
            receipt["steps"].append({"stage": "main_document_response", "observed_at": stamp(),
                                     "http_status": response.status})

    def refusal():
        receipt.update(response_seen=bool(statuses), http_status=statuses[-1] if statuses else None)
        code = next((value for value in reversed(statuses) if value in {401, 403, 429}), None)
        if code is not None:
            receipt["http_status"] = code
            raise BrowserHalt({401: "needs_login", 403: "access_denied", 429: "rate_limited"}[code], code)

    def inspect(stage):
        nonlocal captured
        refusal()
        step = {"stage": stage, "started_at": stamp()}
        receipt["steps"].append(step)
        receipt["dom_read_count"] += 1
        try:
            captured = page.evaluate(DOM_SCRIPT, snapshot_arguments(platform, "search"))
            if not isinstance(captured, dict):
                raise ValueError("Expected a visible snapshot object")
        except Exception as exc:
            step["error_type"] = type(exc).__name__
            raise BrowserHalt("visible_search_dom_observation_failed") from None
        finally:
            step["finished_at"] = stamp()
        step.update(current=destination(page.url), observed=destination(captured.get("source_url")))
        refusal()
        status = page_status(captured)
        if status != "normal":
            raise BrowserHalt(status)
        return captured

    listening = hasattr(page, "on")
    if listening:
        page.on("response", received)
    try:
        if route(page.url) != "untrusted":
            inspect("preflight_visible_page")
        if (route(page.url) not in {"home", "matching_search"}
                or captured is None or route(captured.get("source_url")) not in {"home", "matching_search"}):
            receipt["navigation_count"] = 1
            try:
                captured, navigation = _navigate_observe(page, platform, HOMES[platform], mode="home",
                    query=query, proof_directory=proof_directory, stage="visible_search_home", render_ms=300)
            except BrowserHalt as exc:
                if exc.navigation:
                    receipt["navigations"].append(exc.navigation)
                captured = exc.snapshot or captured
                raise
            receipt["navigations"].append(navigation)
            if navigation.get("dom_observed_at"):
                receipt["dom_read_count"] += 1
            refusal()
            status = page_status(captured)
            if status != "normal":
                raise BrowserHalt(status)
            if route(page.url) != "home" or route(captured.get("source_url")) != "home":
                raise BrowserHalt("unexpected_navigation_destination")
        # Both controls have been observed in the real normal page. Newer XHS
        # home pages hide the old input and expose the feeds textarea instead.
        control = page.locator("#search-input:visible, #search-input-in-feeds:visible")
        if control.count() != 1 or not control.is_visible():
            raise BrowserHalt("visible_search_input_missing_or_ambiguous")
        for action in ("fill", "submit"):
            refusal()
            step = {"stage": "visible_input_" + action, "started_at": stamp()}
            receipt["steps"].append(step)
            receipt["ui_action_count"] += 1
            receipt[action + "_count"] += 1
            try:
                if action == "fill":
                    control.fill(query, timeout=3000)
                else:
                    control.press("Enter", timeout=3000)
            except Exception as exc:
                step["error_type"] = type(exc).__name__
                raise BrowserHalt("visible_search_input_action_failed") from None
            finally:
                step["finished_at"] = stamp()
        polling_started = monotonic()
        receipt["poll_started_at"] = stamp()
        while receipt["dom_read_count"] < receipt["max_dom_reads"]:
            if monotonic() - polling_started >= 12:
                break
            inspect("poll_visible_results")
            try:
                links = review_search_gate(platform, query, page.url, captured)
            except BrowserHalt as exc:
                receipt["last_readiness_status"] = exc.status
                if (route(page.url) not in {"home", "matching_search", "different_search"}
                        or route(captured.get("source_url")) not in {"home", "matching_search", "different_search"}
                        or exc.status not in {"unexpected_navigation_destination", "review_search_query_mismatch",
                                              "review_has_no_verified_post_links"}):
                    raise
            else:
                refusal()
                receipt.update(status="visible_ui_search_ready", verified_post_links=links,
                    current=destination(page.url), observed=destination(captured.get("source_url")))
                return captured, receipt
            remaining_ms = int((12 - (monotonic() - polling_started)) * 1000)
            if receipt["dom_read_count"] >= receipt["max_dom_reads"] or remaining_ms <= 0:
                break
            page.wait_for_timeout(min(2000, remaining_ms))
        raise BrowserHalt("visible_search_results_not_ready")
    except Exception as exc:
        halt = exc if isinstance(exc, BrowserHalt) else BrowserHalt("visible_search_runtime_error")
        if halt is not exc:
            receipt["error_type"] = type(exc).__name__
        receipt.update(status=halt.status, current=destination(page.url),
                       observed=destination(captured.get("source_url")) if isinstance(captured, dict) else None)
        if proof_directory is not None:
            receipt["failure_proof"] = failure_proof(proof_directory, platform, query,
                "visible_search_ui", halt.status, captured or {"source_url": page.url})
        halt.snapshot, halt.navigation = captured, receipt
        raise halt from None
    finally:
        receipt["finished_at"] = stamp()
        if listening:
            remover = getattr(page, "remove_listener", None) or getattr(page, "off", None)
            if remover:
                remover("response", received)


def snapshot_arguments(platform, mode):
    validate_platform(platform)
    common = {"mode": mode, "searchSelector": SEARCH_SELECTORS[platform],
              "rootSelectors": ROOT_SELECTORS[platform], "bodySelectors": BODY_SELECTORS[platform],
              "expandSelector": "button,a,span[role='button'],div[role='button']"}
    if platform == "xiaohongshu":
        return {**common, "dateSelectors": [".bottom-container .date", ".note-content .date", ".note-content .time"],
                "editSelectors": [".note-content .edit-time"], "authorSelectors": [".author-container .username", ".author .username"],
                "titleSelectors": ["#detail-title", ".note-content .title"],
                "toolbarSelectors": [".interaction-container > .interactions.engage-bar",
                                     ".interaction-container > .interactions"],
                "countSelectors": {"likes": [".like-wrapper .count"],
                                   "comments": [".chat-wrapper .count"],
                                   "reposts": [".share-wrapper .count"],
                                   "bookmarks": [".collect-wrapper .count"]}}
    if platform == "weibo":
        return {**common, "dateSelectors": [".WB_from a:first-child", "[class*='head-info_time']", "[class*='detail_time']"],
                "editSelectors": ["[class*='edit_time']"], "authorSelectors": [".WB_info .W_f14", "[class*='head_name']"],
                "titleSelectors": ["h1"], "countSelectors": {"likes": ["[data-testid='like-count']"],
                "comments": ["[data-testid='comment-count']"], "reposts": ["[data-testid='repost-count']"]}}
    return {**common, "dateSelectors": [".article__time", ".article__bd__time", ".status-detail .time"],
            "editSelectors": [".article__edited-time"], "authorSelectors": [".article__author .name", ".article__author-name"],
            "titleSelectors": [".article__bd__title", "h1"], "countSelectors": {"likes": [".status-detail .like-count"],
            "comments": [".status-detail .comment-count"], "reposts": [".status-detail .retweet-count"]}}


def _envelope(platform, queries, max_details):
    return {"schema_version": VERSION, "platform": platform, "run_id": "social-browser-" + uuid.uuid4().hex[:16],
            "started_at": now(), "finished_at": None, "status": "pending", "queries": queries,
            "budgets": {"queries": len(queries), "max_details_per_query": max_details, "search_candidates_per_query": 20,
                        "max_expansions_per_detail": 2, "max_scrolls_per_page": 1, "timeout_seconds_per_navigation": 25},
            "records": [], "candidates": [], "failures": [], "coverage_complete": False,
            "navigations": [],
            "model_calls": 0, "cookies_read": False, "network_route": "dedicated_visible_browser_profile",
            "api_stop_state_modified": False, "daily_eligible": False}


def _finish(result, status, output):
    result.update(status=status, finished_at=now())
    if output:
        _write_new(output, result)
    return result


def metadata_view(result):
    """CLI-safe summary: no body, author, source access tokens or browser storage."""
    return {key: result.get(key) for key in ("schema_version", "platform", "run_id", "started_at", "finished_at", "status", "budgets", "coverage_complete", "model_calls", "cookies_read", "api_stop_state_modified")} | {
        "record_count": len(result.get("records", [])), "candidate_count": len(result.get("candidates", [])),
        "failure_count": len(result.get("failures", [])), "failure_codes": sorted(set(row["code"] for row in result.get("failures", [])))}


def collect(root, platform, queries, *, max_details=5, channel="msedge", output=None, navigation_mode="direct"):
    """Explicit bounded collection. Does not run during status checks or imports."""
    validate_platform(platform)
    queries = validate_queries(queries)
    if navigation_mode not in {"direct", "visible_ui"} or (navigation_mode == "visible_ui" and platform != "xiaohongshu"):
        raise ValueError("Visible search UI mode is supported only for Xiaohongshu")
    if type(max_details) is not int or not 1 <= max_details <= 5:
        raise ValueError("One to five details per query required")
    health = runtime_status(root, platform, channel)
    result = _envelope(platform, queries, max_details)
    result["navigation_mode"] = navigation_mode
    target = private_path(root, output or (_platform_dir(root, platform) / result["run_id"] / "result.json"))
    if target.exists():
        raise ValueError("Capture output already exists; keep the immutable prior run")
    stop = browser_stop(root, platform)
    if stop:
        result["failures"].append({"code": "blocked_previous_browser_stop", "prior_status": stop.get("status"), "observed_at": now(), "attempted": False})
        return _finish(result, "blocked_previous_browser_stop", target)
    if health["status"] in {"playwright_dependency_missing", "installed_browser_missing"}:
        result["failures"].append({"code": health["status"], "attempted": False, "observed_at": now()})
        return _finish(result, health["status"], target)
    if not health["profile_present"]:
        result["failures"].append({"code": "dedicated_login_profile_missing_run_wait_login", "attempted": False, "observed_at": now()})
        return _finish(result, "needs_login", target)
    from playwright.sync_api import sync_playwright
    halt = None
    try:
        with profile_lock(root, platform, require_clear=True) as profile, sync_playwright() as runtime:
            options = {"headless": False, "viewport": {"width": 1280, "height": 900}, "accept_downloads": False,
                       "locale": "zh-CN", "timezone_id": "Asia/Shanghai"}
            if channel != "chromium":
                options["channel"] = channel
            context = runtime.chromium.launch_persistent_context(str(profile), **options)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_timeout(5000)
                for query in queries:
                    if halt:
                        result["failures"].append({"query": query, "code": "skipped_after_same_platform_stop", "attempted": False, "observed_at": now()})
                        continue
                    try:
                        search = None
                        if navigation_mode == "visible_ui":
                            search, navigation = xhs_search_visible_ui(page, query, proof_directory=target.parent)
                        else:
                            search, navigation = _navigate_observe(page, platform, search_url(platform, query),
                                mode="search", query=query, proof_directory=target.parent, stage="search")
                        result["navigations"].append({"stage": "search", "query": query, **navigation})
                        status = page_status(search)
                        if status != "normal":
                            halt = status
                            result["failures"].append({"query": query, "code": status, "stage": "search", "attempted": True, "observed_at": now(),
                                                       **failure_proof(target.parent, platform, query, "search", status, search)})
                            break
                        links = []
                        seen = set()
                        for item in search.get("links", []):
                            try:
                                canonical, pid = observed_post_url(platform, item.get("href"))
                            except (ValueError, TypeError):
                                continue
                            if pid in seen:
                                continue
                            seen.add(pid)
                            candidate = {"platform": platform, "query": query, "source_url": canonical, "post_id": pid,
                                         "title": _text(item.get("text"), 1000), "observed_at": now(), "status": "not_selected_detail_budget"}
                            result["candidates"].append(candidate)
                            links.append((item["href"], candidate))
                            if len(links) == 20:
                                break
                        # The stored proof has only canonical source paths, never transient access query values.
                        _write_new(target.parent / ("search-" + str(queries.index(query) + 1) + ".json"),
                                   {"query": query, "observed_at": now(), "page_status": status,
                                    "candidates": [row for row in result["candidates"] if row["query"] == query],
                                    "visible_dom_text": _text(search.get("dom_text"), MAX_DOM_TEXT)})
                        if not links:
                            result["failures"].append({"query": query, "code": "no_verified_post_links_unknown_coverage", "stage": "search", "attempted": True, "observed_at": now()})
                        for observed_link, candidate in links[:max_details]:
                            candidate["status"] = "detail_attempted"
                            try:
                                gate, snapshot = None, None
                                gate, navigation = _navigate_observe(page, platform, observed_link,
                                    mode="gate", query=query, expected_id=candidate["post_id"],
                                    proof_directory=target.parent, stage="detail", render_ms=1200)
                                result["navigations"].append({"stage": "detail", "query": query,
                                                             "post_id": candidate["post_id"], **navigation})
                                root_selector = detail_gate(platform, gate)
                                root = page.locator(root_selector + ":visible")
                                if root.count() != 1:
                                    raise BrowserHalt("detail_root_changed_before_expansion")
                                for _ in range(2):
                                    # Only visible UI controls with an exact expansion label; no forced clicks.
                                    controls = root.get_by_text(re.compile(r"^(展开全文|展开|全文|查看全文|Show more)$"), exact=True)
                                    clicked = False
                                    for index in range(min(controls.count(), 10)):
                                        control = controls.nth(index)
                                        if control.is_visible():
                                            control.click(timeout=3000)
                                            page.wait_for_timeout(300)
                                            clicked = True
                                            break
                                    if not clicked:
                                        break
                                page.mouse.wheel(0, 500)
                                page.wait_for_timeout(300)
                                snapshot = page.evaluate(DOM_SCRIPT, snapshot_arguments(platform, "detail"))
                                stamp = now()
                                navigation_gate(platform, page.url, "detail", expected_id=candidate["post_id"])
                                status = page_status(snapshot)
                                if status != "normal":
                                    halt = status
                                    candidate["status"] = status
                                    result["failures"].append({"query": query, "source_url": candidate["source_url"], "code": status, "stage": "detail", "attempted": True, "observed_at": stamp,
                                                               **failure_proof(target.parent, platform, query, "detail", status, snapshot, stamp)})
                                    break
                                if navigation_mode == "visible_ui" and not any(
                                        isinstance(field, dict) and field.get("visible") is True
                                        and isinstance(field.get("text"), str) and field["text"].strip()
                                        for field in snapshot.get("body_fields", [])):
                                    candidate["status"] = "own_post_text_missing"
                                    result["failures"].append({"query": query, "source_url": candidate["source_url"],
                                        "code": "own_post_text_missing", "stage": "detail", "attempted": True,
                                        "observed_at": stamp, **failure_proof(target.parent, platform, query,
                                            "detail", "own_post_text_missing", snapshot, stamp)})
                                    continue
                                row = normalize_snapshot(platform, query, snapshot, stamp)
                                if row["post_id"] != candidate["post_id"]:
                                    raise ValueError("Detail identity differs from the observed search link")
                                row["dom_proof"]["capture_file"] = "detail-" + str(len(result["records"]) + 1) + ".json"
                                _write_new(target.parent / row["dom_proof"]["capture_file"],
                                           {"record": row, "visible_dom_text": _text(snapshot.get("dom_text"), MAX_DOM_TEXT)})
                                result["records"].append(row)
                                candidate["status"] = "captured"
                            except BrowserHalt as exc:
                                candidate["status"] = exc.status
                                if exc.navigation:
                                    result["navigations"].append({"stage": "detail", "query": query,
                                        "post_id": candidate["post_id"], **exc.navigation})
                                result["failures"].append({"query": query, "source_url": candidate["source_url"], "code": exc.status,
                                                           "http_status": exc.http_status, "stage": "detail", "attempted": True, "observed_at": now(),
                                                           **failure_proof(target.parent, platform, query, "detail", exc.status, exc.snapshot or snapshot or gate or {"source_url": page.url})})
                                halt = exc.status
                                break
                            except Exception as exc:
                                candidate["status"] = "detail_or_dom_failed"
                                result["failures"].append({"query": query, "source_url": candidate["source_url"], "code": "detail_or_dom_failed", "error_type": type(exc).__name__, "stage": "detail", "attempted": True, "observed_at": now(),
                                                           **failure_proof(target.parent, platform, query, "detail", "detail_or_dom_failed", snapshot or gate or {"source_url": page.url})})
                                halt = "browser_runtime_error"
                                break
                        if halt:
                            break
                    except BrowserHalt as exc:
                        if exc.navigation:
                            result["navigations"].append({"stage": "search", "query": query, **exc.navigation})
                        result["failures"].append({"query": query, "code": exc.status, "http_status": exc.http_status,
                                                   "stage": "search", "attempted": True, "observed_at": now(),
                                                   **failure_proof(target.parent, platform, query, "search", exc.status, exc.snapshot or search or {"source_url": page.url})})
                        halt = exc.status
                        break
                    except Exception as exc:
                        result["failures"].append({"query": query, "code": "search_navigation_or_dom_failed", "error_type": type(exc).__name__, "attempted": True, "observed_at": now(),
                                                   **failure_proof(target.parent, platform, query, "search", "search_navigation_or_dom_failed", search or {"source_url": page.url})})
                        # Unknown source/network failures are not retried or called empty.
                        halt = "browser_runtime_error"
                        break
            finally:
                if halt in {"needs_login", "human_verification_required", "rate_limited", "access_denied"}:
                    failed_query = next((row.get("query") for row in reversed(result["failures"]) if row.get("code") == halt and row.get("query")), None)
                    _append_event(root, platform, {"event": "stop", "id": uuid.uuid4().hex, "status": halt, "observed_at": now(), "route": "dedicated_visible_browser_dom", "run_id": result["run_id"], "query": failed_query})
                    result["browser_stop_recorded"] = True
                context.close()
    except BrowserHalt as exc:
        result["failures"].append({"code": exc.status, "attempted": False, "observed_at": now()})
        halt = exc.status
    except Exception as exc:
        result["failures"].append({"code": "browser_runtime_error", "error_type": type(exc).__name__, "attempted": True, "observed_at": now()})
        halt = halt or "browser_runtime_error"
    if halt in {"needs_login", "human_verification_required", "rate_limited", "access_denied"} and not result.get("browser_stop_recorded"):
        _append_event(root, platform, {"event": "stop", "id": uuid.uuid4().hex, "status": halt, "observed_at": now(), "route": "dedicated_visible_browser_dom", "run_id": result["run_id"]})
    return _finish(result, halt or ("partial" if result["failures"] else "complete_bounded"), target)


def _bounded_confirmation(timeout_seconds, prompt=None):
    responses = queue.Queue(maxsize=1)
    def read():
        try:
            responses.put(input(prompt or "正常登录完成后按回车确认；输入 q 取消。请勿输入密码、验证码或 Cookie："))
        except (EOFError, KeyboardInterrupt):
            responses.put("q")
    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    try:
        value = responses.get(timeout=timeout_seconds)
        return value == ""
    except queue.Empty:
        return False


def _stopped_query(root, platform, prior, query):
    """Bind recovery to the immutable failed query, including pre-query journals."""
    validate_queries([query])
    if isinstance(prior.get("query"), str):
        if prior["query"] != query:
            raise ValueError("Session review query differs from stopped query")
        return query
    run_id = prior.get("run_id")
    if not isinstance(run_id, str) or not re.fullmatch(r"social-browser-[0-9a-f]{16}", run_id):
        raise ValueError("An original failed-query receipt is required")
    path = private_path(root, _platform_dir(root, platform) / run_id / "result.json")
    if not path.is_file() or path.stat().st_size > 12_000_000:
        raise ValueError("Original bounded collection receipt is unavailable")
    receipt = json.loads(path.read_text(encoding="utf8"))
    if (receipt.get("schema_version") != VERSION or receipt.get("platform") != platform or receipt.get("run_id") != run_id
            or query not in receipt.get("queries", []) or not any(isinstance(row, dict) and row.get("query") == query
                and row.get("code") == prior["status"] for row in receipt.get("failures", []))):
        raise ValueError("Failed receipt does not prove this exact query")
    return query


def review_search_gate(platform, query, final_url, snapshot):
    # Bind both the DOM capture's own URL and the subsequently observed page URL
    # to the stopped query. A late SPA navigation cannot relabel older links.
    for url in (snapshot.get("source_url"), final_url):
        navigation_gate(platform, url, "search")
        try:
            values = _search_query_values(platform, url)
        except (TypeError, ValueError):
            raise BrowserHalt("review_search_query_mismatch") from None
        if values != [query]:
            raise BrowserHalt("review_search_query_mismatch")
    status = page_status(snapshot)
    if status != "normal":
        raise BrowserHalt(status)
    links = set()
    for row in snapshot.get("links", [])[:120]:
        if not isinstance(row, dict):
            continue
        try:
            _, post_id = observed_post_url(platform, row.get("href"))
            links.add(post_id)
        except (ValueError, TypeError):
            continue
    if not links:
        raise BrowserHalt("review_has_no_verified_post_links")
    return len(links)


def review_session(root, platform, query, *, channel="msedge", timeout_seconds=300, confirm=None, human_confirmed_search=False, navigation_mode="direct"):
    """Human-only recovery at the exact stopped search; never searches itself.

    Only login/challenge stops are reviewable. The user navigates and completes
    ordinary verification; confirmation alone cannot acknowledge a refusal.
    Existing stop events and unrelated API stops remain immutable.

    human_confirmed_search is only for a trusted, fresh human statement that
    this same query now has results after normal verification. It authorizes
    exactly one ordinary search navigation, recorded as automated_searches=1;
    it never authorizes a retry loop, detail collection or denied API calls.
    """
    if type(timeout_seconds) is not int or not 10 <= timeout_seconds <= 900:
        raise ValueError("A bounded 10–900 second review window is required")
    if type(human_confirmed_search) is not bool:
        raise ValueError("Explicit human-confirmed search flag must be boolean")
    if navigation_mode not in {"direct", "visible_ui"} or (navigation_mode == "visible_ui" and platform != "xiaohongshu"):
        raise ValueError("Visible search UI mode is supported only for Xiaohongshu")
    validate_platform(platform)
    validate_queries([query])
    health = runtime_status(root, platform, channel)
    answer = {"schema_version": VERSION, "platform": platform, "query": query,
              "receipt_id": "browser-review-" + uuid.uuid4().hex[:16], "started_at": now(),
              "status": "session_review_pending", "network_attempted": False, "network_checked": False,
              "cookies_read": False, "api_stop_state_modified": False, "collection_started": False,
              "automated_searches": 0, "login_identity_verified": False, "restored": False,
              "navigation_mode": navigation_mode,
              "human_confirmation_basis": "explicit_user_statement_same_query_results" if human_confirmed_search else "interactive_same_query_confirmation",
              "http_status": None, "final_scheme": None, "final_host": None, "proofs": [], "navigations": []}
    directory = _platform_dir(root, platform) / "session-reviews" / answer["receipt_id"]
    def finish():
        answer["finished_at"] = now()
        _write_new(directory / "result.json", answer)
        return answer
    prior = browser_stop(root, platform)
    if not prior or prior.get("status") not in {"needs_login", "human_verification_required"}:
        answer["status"] = "session_review_not_allowed_for_this_stop"
        return finish()
    answer["reviewed_stop_id"] = prior.get("id")
    try:
        _stopped_query(root, platform, prior, query)
    except (ValueError, OSError, KeyError):
        answer["status"] = "session_review_original_query_unverified"
        return finish()
    if health["status"] in {"playwright_dependency_missing", "installed_browser_missing"}:
        answer["status"] = health["status"]
        return finish()
    from playwright.sync_api import sync_playwright
    try:
        with profile_lock(root, platform) as profile, sync_playwright() as runtime:
            current = browser_stop(root, platform)
            if not current or current.get("id") != prior.get("id"):
                answer["status"] = "session_review_active_stop_changed"
                return finish()
            options = {"headless": False, "accept_downloads": False, "locale": "zh-CN", "timezone_id": "Asia/Shanghai"}
            if channel != "chromium":
                options["channel"] = channel
            context = runtime.chromium.launch_persistent_context(str(profile), **options)
            page, captured = None, None
            try:
                page = context.pages[0] if context.pages else context.new_page()
                navigation_refusal = []
                def navigation_response(response):
                    if (response.status in {401, 403, 429} and response.request.is_navigation_request()
                            and response.frame == page.main_frame):
                        navigation_refusal.append(response.status)
                if hasattr(page, "on"):
                    page.on("response", navigation_response)
                answer["network_attempted"] = True
                target_url = search_url(platform, query) if human_confirmed_search else HOMES[platform]
                answer["automated_searches"] = 1 if human_confirmed_search else 0
                if human_confirmed_search and navigation_mode == "visible_ui":
                    captured, navigation = xhs_search_visible_ui(page, query, proof_directory=directory)
                else:
                    captured, navigation = _navigate_observe(page, platform, target_url,
                        mode="search" if human_confirmed_search else "home", query=query,
                        proof_directory=directory, stage="session_review", render_ms=1500 if human_confirmed_search else 0)
                answer["navigations"].append(navigation)
                answer["network_checked"] = navigation["response_seen"]
                answer.update(safe_destination(page.url), http_status=navigation["http_status"])
                proof_stage = "review_explicit_human_statement_search" if human_confirmed_search else "review_initial"
                answer["proofs"].append(failure_proof(directory, platform, query, proof_stage, page_status(captured), captured))
                if page_status(captured) in ({"needs_login", "human_verification_required", "rate_limited", "access_denied"} if human_confirmed_search else {"rate_limited", "access_denied"}):
                    raise BrowserHalt(page_status(captured))
                if not human_confirmed_search:
                    prompt = "请由本人完成正常登录或验证，并在同一浏览器手动搜索“" + query + "”，看到帖子结果后按回车；q取消。不要输入密码、验证码或 Cookie："
                    accepted = confirm(timeout_seconds) if confirm else _bounded_confirmation(timeout_seconds, prompt)
                    if not accepted:
                        answer["status"] = "session_review_not_confirmed_before_deadline"
                        return finish()
                    captured = page.evaluate(DOM_SCRIPT, snapshot_arguments(platform, "search"))
                    answer["proofs"].append(failure_proof(directory, platform, query, "review_after_human_confirmation", page_status(captured), captured))
                answer.update(safe_destination(page.url))
                if navigation_refusal:
                    status = navigation_refusal[-1]
                    raise BrowserHalt({401: "needs_login", 403: "access_denied", 429: "rate_limited"}[status], status)
                link_count = review_search_gate(platform, query, page.url, captured)
                current = browser_stop(root, platform)
                if not current or current.get("id") != prior.get("id"):
                    raise BrowserHalt("session_review_active_stop_changed")
                event = {"event": "human_session_review", "id": uuid.uuid4().hex, "observed_at": now(),
                         "acknowledged_stop_id": prior["id"], "acknowledged_status": prior["status"], "query": query,
                         "human_confirmed": True, "verified_post_links": link_count,
                         "reviewed_host": urlsplit(page.url).hostname, "reviewed_search_path": urlsplit(page.url).path,
                         "proof_sha256": answer["proofs"][-1]["capture_sha256"], "automated_searches": answer["automated_searches"],
                         "human_confirmation_basis": answer["human_confirmation_basis"]}
                _append_event(root, platform, event)
                answer.update(status="human_session_review_restored_exact_search", restored=True, verified_post_links=link_count)
                return finish()
            except BrowserHalt as exc:
                answer["status"] = exc.status
                if exc.navigation:
                    answer["navigations"].append(exc.navigation)
                    answer["network_checked"] = exc.navigation["response_seen"]
                    answer.update(safe_destination(page.url), http_status=exc.navigation["http_status"])
                captured = exc.snapshot or captured
                if exc.http_status is not None:
                    answer["http_status"] = exc.http_status
                if not answer["proofs"]:
                    answer["proofs"].append(failure_proof(directory, platform, query, "review_failure", exc.status,
                                                         captured or {"source_url": page.url if page else None}))
                if exc.status in {"needs_login", "human_verification_required", "rate_limited", "access_denied"}:
                    _append_event(root, platform, {"event": "stop", "id": uuid.uuid4().hex, "status": exc.status,
                                                  "observed_at": now(), "query": query, "route": "dedicated_visible_browser_dom",
                                                  "operation": "review-session", "reviewed_stop_id": prior["id"]})
                return finish()
            finally:
                context.close()
    except Exception as exc:
        answer.update(status="browser_runtime_error", error_type=type(exc).__name__)
        return finish()


def wait_login(root, platform, *, channel="msedge", timeout_seconds=300, confirm=None):
    """Open only this platform's home; a human completes ordinary login.

    This never collects posts and never clears API refusal logs. Only an old
    browser *login* stop can be acknowledged after human confirmation and a
    blocker-free visible page. Other refusal classes require manual review.
    """
    if type(timeout_seconds) is not int or not 10 <= timeout_seconds <= 900:
        raise ValueError("A bounded 10–900 second login window is required")
    health = runtime_status(root, platform, channel)
    answer = {"schema_version": VERSION, "platform": platform, "status": health["status"],
              "receipt_id": "browser-login-" + uuid.uuid4().hex[:16], "started_at": now(),
              "network_checked": False, "cookies_read": False, "api_stop_state_modified": False,
              "network_attempted": False, "http_status": None, "final_scheme": None, "final_host": None,
              "collection_started": False, "login_identity_verified": False}
    if health["status"] in {"playwright_dependency_missing", "installed_browser_missing"}:
        return _login_result(root, platform, answer)
    prior = browser_stop(root, platform)
    if prior and prior.get("status") != "needs_login":
        answer["status"] = "previous_browser_refusal_requires_manual_review"
        return _login_result(root, platform, answer)
    from playwright.sync_api import sync_playwright
    try:
        with profile_lock(root, platform) as profile, sync_playwright() as runtime:
            options = {"headless": False, "accept_downloads": False, "locale": "zh-CN", "timezone_id": "Asia/Shanghai"}
            if channel != "chromium":
                options["channel"] = channel
            context = runtime.chromium.launch_persistent_context(str(profile), **options)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                answer["network_attempted"] = True
                response = page.goto(HOMES[platform], wait_until="domcontentloaded", timeout=25_000)
                answer["network_checked"] = True
                answer.update(safe_destination(page.url), http_status=getattr(response, "status", None))
                navigation_gate(platform, page.url, "home", response)
                before = page.evaluate(DOM_SCRIPT, snapshot_arguments(platform, "search"))
                initial_status = page_status(before)
                if initial_status not in {"normal", "needs_login"}:
                    raise BrowserHalt(initial_status)
                accepted = (confirm or _bounded_confirmation)(timeout_seconds)
                if not accepted:
                    answer["status"] = "login_not_confirmed_before_deadline"
                    return _login_result(root, platform, answer)
                snapshot = page.evaluate(DOM_SCRIPT, snapshot_arguments(platform, "search"))
                answer.update(safe_destination(page.url))
                navigation_gate(platform, page.url, "home_confirmed")
                status = page_status(snapshot)
                if status != "normal":
                    raise BrowserHalt(status)
                prior = browser_stop(root, platform)
                if prior and prior.get("status") != "needs_login":
                    answer["status"] = "previous_browser_refusal_requires_manual_review"
                    return _login_result(root, platform, answer)
                _append_event(root, platform, {"event": "human_login_confirmation", "id": uuid.uuid4().hex,
                                              "observed_at": now(), "acknowledged_stop_id": prior.get("id") if prior else None,
                                              "visible_page_status": "normal", "login_identity_verified": False})
                answer["status"] = "human_confirmed_profile_ready_not_independent_login_verification"
                return _login_result(root, platform, answer)
            except BrowserHalt as exc:
                if exc.status in {"needs_login", "human_verification_required", "rate_limited", "access_denied"}:
                    _append_event(root, platform, {"event": "stop", "id": uuid.uuid4().hex, "status": exc.status,
                                                  "observed_at": now(), "route": "dedicated_visible_browser_dom", "operation": "wait-login"})
                    answer["browser_stop_recorded"] = True
                raise
            finally:
                context.close()
    except BrowserHalt as exc:
        answer.update(status=exc.status)
        if exc.http_status is not None:
            answer["http_status"] = exc.http_status
        if exc.status in {"needs_login", "human_verification_required", "rate_limited", "access_denied"} and not answer.get("browser_stop_recorded"):
            _append_event(root, platform, {"event": "stop", "id": uuid.uuid4().hex, "status": exc.status,
                                          "observed_at": now(), "route": "dedicated_visible_browser_dom", "operation": "wait-login"})
        return _login_result(root, platform, answer)
    except Exception as exc:
        answer.update(status="browser_runtime_error", error_type=type(exc).__name__)
        return _login_result(root, platform, answer)
