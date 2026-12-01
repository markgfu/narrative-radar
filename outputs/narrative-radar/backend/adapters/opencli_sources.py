"""Bounded read-only OpenCLI 2.0.3 intake and private original receipts."""
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

from backend.subscriptions.feeds import public_link


CN = timezone(timedelta(hours=8))
MAX_OUTPUT_BYTES = 2_000_000
DOCTOR_TIMEOUT_SECONDS = 15
READ_TIMEOUT_SECONDS = 30
MESSAGES = {
    "ok": "本次读取成功",
    "verified_empty": "本次检索返回空结果",
    "opencli_unavailable": "本机未检测到 OpenCLI",
    "opencli_browser_unavailable": "OpenCLI 守护进程或浏览器扩展未连接",
    "auth_required": "来源要求登录，本轮已停止",
    "access_denied": "来源拒绝访问或要求验证，本轮已停止",
    "rate_limited": "来源限流，本轮已停止",
    "timeout": "OpenCLI 调用超时",
    "response_too_large": "响应超过 2MB 上限",
    "schema_error": "OpenCLI 响应结构与预期不符",
    "opencli_error": "OpenCLI 读取失败",
    "skipped_after_previous_refusal": "同轮前序请求已停止，本项跳过",
}
ERROR_CODES = tuple(MESSAGES)
REFUSAL_STOP_CODES = frozenset({"auth_required", "access_denied", "rate_limited", "opencli_browser_unavailable"})

OPENCLI_PLATFORMS = {
    site + "_opencli": {
        "id": site + "_opencli", "label": label + "（OpenCLI）", "platform": platform,
        "parameter_label": parameter, "parameter_placeholder": placeholder, "default_parameter": "",
        "note": "通过本机浏览器有界读取。遇拒访、验证或限流停止本轮。",
        "supports_daily_channel": True, "supports_public_source": True, "supports_forecast": forecast,
    }
    for site, label, platform, parameter, placeholder, forecast in (
        ("weixin", "微信公众号", "wechat", "检索词", "半导体设备", True),
        ("weibo", "微博", "weibo", "检索词", "半导体设备", False),
        ("xiaohongshu", "小红书", "xiaohongshu", "检索词", "半导体设备", False),
        ("xueqiu", "雪球", "xueqiu", "证券代码（可留空）", "159995.SZ", True),
        ("twitter", "X / Twitter", "x", "检索词", "semiconductor equipment", False),
        ("zhihu", "知乎", "zhihu", "检索词", "半导体设备", True),
        ("zsxq", "知识星球", "zsxq", "检索词或星球编号:检索词", "半导体设备", False),
    )
}

_HOSTS = {
    "weixin": {"mp.weixin.qq.com"}, "weibo": {"weibo.com", "www.weibo.com", "m.weibo.cn"},
    "xiaohongshu": {"www.xiaohongshu.com", "xiaohongshu.com"},
    "xueqiu": {"xueqiu.com", "www.xueqiu.com"}, "twitter": {"x.com", "www.x.com", "twitter.com", "www.twitter.com"},
    "zhihu": {"zhihu.com", "www.zhihu.com", "zhuanlan.zhihu.com"}, "zsxq": {"wx.zsxq.com", "www.zsxq.com", "zsxq.com"},
}
_DATE_ONLY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{4}/[0-9]{2}/[0-9]{2}|[0-9]{4}年[0-9]{1,2}月[0-9]{1,2}日"
_CHINESE_DATETIME = r"([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日\s*([0-9]{1,2}):([0-9]{2})(?::([0-9]{2}))?"
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_RAW_FILE = re.compile(r"raw/[A-Za-z0-9_.-]{1,80}\.(?:json|md)")


def resolve_opencli_command():
    if os.name == "nt":
        shim = shutil.which("opencli.cmd")
        if shim:
            folder = Path(shim).parent
            entry = folder / "node_modules/@jackwener/opencli/dist/src/main.js"
            node = folder / "node.exe"
            executable = str(node) if node.is_file() else shutil.which("node.exe") or shutil.which("node")
            if executable and Path(executable).suffix.lower() not in {".cmd", ".bat", ".ps1"} and entry.is_file():
                return [executable, str(entry)]
        binary = shutil.which("opencli.exe")
    else:
        binary = shutil.which("opencli")
    return [binary] if binary and Path(binary).suffix.lower() not in {".cmd", ".bat", ".ps1"} else None


def opencli_local_status():
    command = resolve_opencli_command()
    mode = "node_entry" if command and len(command) == 2 else "binary" if command else "unavailable"
    return {"available": bool(command), "command_mode": mode, "browser_checked": False, "external_requests": 0,
            "platforms": [{**{key: row[key] for key in ("id", "label", "platform", "note")}, "available": bool(command)}
                          for row in OPENCLI_PLATFORMS.values()]}


def _run(cmd, *, timeout, cwd):
    return subprocess.run(cmd, shell=False, capture_output=True, timeout=timeout, cwd=cwd,
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)


def _now(clock):
    return (clock() if clock else datetime.now(CN)).astimezone(CN).isoformat()


def _invalid_constant(value):
    raise ValueError("Invalid JSON constant")


def _failure(value):
    text = str(value).lower()
    patterns = (
        ("opencli_browser_unavailable", r"browser_connect|extension_not_connected|daemon_unavailable"),
        ("rate_limited", r"rate.limit|too many requests|\b429\b"),
        ("access_denied", r"security.block|anti.bot|access.denied|captcha|verification|环境异常|验证码|\b403\b"),
        ("auth_required", r"auth.required|login.wall|login required|requires login|not logged|\b401\b"),
        ("timeout", r"timed.out|timeout"),
        ("verified_empty", r"empty.result"),
    )
    return next((code for code, pattern in patterns if re.search(pattern, text)), "opencli_error")


def _invoke(command, arguments, runner, timeout, cwd):
    if not command:
        return "opencli_unavailable", None, None
    try:
        result = (runner or _run)([*command, *arguments], timeout=timeout, cwd=cwd)
    except (subprocess.TimeoutExpired, TimeoutError):
        return "timeout", None, None
    except FileNotFoundError:
        return "opencli_unavailable", None, None
    except OSError:
        return "opencli_error", None, None
    raw = result.stdout.encode() if isinstance(result.stdout, str) else result.stdout
    if not isinstance(raw, bytes):
        return "schema_error", None, None
    if len(raw) > MAX_OUTPUT_BYTES:
        return "response_too_large", None, None
    try:
        envelope = json.loads(raw, parse_constant=_invalid_constant)
    except (ValueError, UnicodeError):
        return (_failure(result.stderr) if result.returncode else "schema_error"), None, raw or None
    if not isinstance(envelope, dict) or type(envelope.get("ok")) is not bool:
        return "schema_error", None, raw
    if result.returncode or not envelope["ok"]:
        return _failure([envelope.get("error"), result.stderr]), None, raw
    return "ok", envelope.get("data"), raw


def opencli_doctor(runner=None):
    status, data, _ = _invoke(resolve_opencli_command(), ["doctor"], runner, DOCTOR_TIMEOUT_SECONDS, None)
    data = data if isinstance(data, dict) else {}
    connectivity = data.get("connectivity")
    flags = [data.get("daemonRunning"), data.get("extensionConnected"),
             connectivity.get("ok") if isinstance(connectivity, dict) else None]
    flags = [v if type(v) is bool else None for v in flags]
    if status == "ok":
        status = "opencli_browser_unavailable" if False in flags else "ok" if all(flags) else "schema_error"
    version = data.get("cliVersion")
    return {"status": status, "cli_version": version if isinstance(version, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) else None,
            "daemon_running": flags[0], "extension_connected": flags[1], "connectivity_ok": flags[2],
            "checked_at": _now(None), "error_code": None if status == "ok" else status,
            "message": "OpenCLI 守护进程与 Chrome 扩展均已连接。" if status == "ok" else MESSAGES[status]}


def parse_beijing_time(raw_value):
    unknown = {"published_at": None, "published_date": None, "publication_precision": "relative_or_unknown",
               "publication_basis": "opencli_unverified_relative_or_missing"}
    if not isinstance(raw_value, str) or len(raw_value) > 100:
        return unknown
    value = re.sub(r"^(?:发布于|发表于)\s*[:：]?\s*", "", raw_value.strip())
    exact_basis = "opencli_exact_datetime"
    try:
        if re.fullmatch(_DATE_ONLY, value):
            day = date(*(int(part) for part in re.findall(r"[0-9]+", value)))
            return {**unknown, "published_date": day.isoformat(), "publication_precision": "day",
                    "publication_basis": "opencli_date_only_no_midnight_backfill"}
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
                        r"(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:?[0-9]{2})?", value):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        elif match := re.fullmatch(_CHINESE_DATETIME, value):
            parsed = datetime(*(int(part or 0) for part in match.groups()))
        elif value.isascii() and re.match(r"^[A-Za-z]{3}[ ,]", value):
            parsed = parsedate_to_datetime(value)
            if parsed.tzinfo is None:
                return unknown
        else:
            return unknown
        parsed = (parsed if parsed.tzinfo else parsed.replace(tzinfo=CN)).astimezone(CN)
    except (ValueError, TypeError, OverflowError):
        return unknown
    return {"published_at": parsed.isoformat(), "published_date": parsed.date().isoformat(),
            "publication_precision": "exact_datetime", "publication_basis": exact_basis}


def normalize_symbol(value):
    if not isinstance(value, str):
        return None
    symbol = value.strip().upper()
    if match := re.fullmatch(r"([0-9]{6})\.(SZ|SH)", symbol):
        return match[2] + match[1]
    return symbol if re.fullmatch(r"(?:SZ|SH)[0-9]{6}", symbol) else None


def query_text(value):
    if (not isinstance(value, str) or _CONTROL.search(value) or not 1 <= len(value.strip()) <= 80
            or value.strip().startswith("-") or re.search(r"[a-z][a-z0-9+.-]*://", value, re.I)):
        raise ValueError("OpenCLI 检索词需要 1 至 80 字，不能包含控制字符、选项或网址")
    return value.strip()


def platform_parameter(platform_id, value):
    if platform_id == "xueqiu_opencli" and value == "":
        return "", None
    keyword = query_text(value)
    if platform_id == "zsxq_opencli" and (match := re.fullmatch(r"([0-9]{1,24})[:：](.*)", keyword)):
        return query_text(match[2]), match[1]
    if platform_id == "xueqiu_opencli":
        keyword = normalize_symbol(keyword) or keyword
    return keyword, None


def _parsed_url(site, url):
    if not isinstance(url, str) or len(url) > 4000 or any(c.isspace() for c in url) or _CONTROL.search(url) or "\\" in url:
        return None
    try:
        parsed = urlsplit(url)
        if (parsed.scheme == "https" and parsed.hostname in _HOSTS[site] and parsed.port in (None, 443)
                and not parsed.username and not parsed.password and not parsed.fragment):
            return parsed
    except ValueError:
        pass
    return None


def wechat_article_url(url):
    parsed = _parsed_url("weixin", url)
    if parsed and parsed.path == "/s" and parsed.query:
        return public_link(url)
    if parsed and re.fullmatch(r"/s/[A-Za-z0-9_-]+", parsed.path):
        return public_link("https://mp.weixin.qq.com" + parsed.path)
    return None


def _public_url(site, url):
    if site == "weixin":
        return wechat_article_url(url)
    parsed = _parsed_url(site, url)
    return public_link(f"https://{parsed.hostname}{parsed.path}") if parsed else None


def _native_id(row, *, alphanumeric=False):
    value = row.get("id", row.get("topic_id"))
    value = str(value) if type(value) is int else value
    pattern = r"[A-Za-z0-9]{1,32}" if alphanumeric else r"[0-9]{1,32}"
    return value if isinstance(value, str) and re.fullmatch(pattern, value) else None


def _search(site, query, symbol, target_day, group_args):
    if site == "xueqiu":
        return (["comments", symbol, "--limit", "15"] if symbol else ["hot", "--limit", "15"]), 15
    options = {"weixin": (5, ["--page", "1"]), "weibo": (8, []),
               "xiaohongshu": (8, ["--publish-time", "day" if target_day else "week"]),
               "twitter": (10, ["--product", "live"]), "zhihu": (8, ["--type", "all"]), "zsxq": (10, group_args)}
    limit, args = options[site]
    return ["search", query, "--limit", str(limit), *args], limit


def _detail(site, row, group_args):
    url, identity = row.get("url"), _native_id(row, alphanumeric=(site == "weibo"))
    link = _public_url(site, url)
    if site == "weixin" and link:
        return ["download", "--url", link]
    if site == "weibo" and identity:
        return ["comments", identity, "--limit", "10"]
    if site == "xiaohongshu" and link:
        return ["note", url]
    if site == "twitter" and identity:
        card = row.get("card")
        card_link = _public_url(site, card.get("url")) if isinstance(card, dict) else None
        if row.get("article") or row.get("article_id") or any("/i/article/" in url for url in (link, card_link) if url):
            return ["article", identity]
        if row.get("is_thread") is True:
            return ["thread", identity, "--limit", "20"]
    if site == "zhihu":
        if link and re.fullmatch(r"https://zhuanlan\.zhihu\.com/p/[0-9]+", link):
            return ["download", "--url", link]
        if link and re.search(r"/answer/[0-9]+$", link):
            return ["answer-detail", link]
        if row.get("type") == "answer" and identity:
            return ["answer-detail", identity]
    if site == "zsxq" and identity:
        return ["topic", identity, *group_args, "--comment_limit", "10"]
    return None


def _string(value, size):
    return value[:size] if isinstance(value, str) and value.strip() and value != "-" else None


def _count(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,18}", value.strip()):
        value = int(value)
    return value if type(value) is int and value >= 0 else None


def _reported(row, site):
    value = next((row[key] for key in ("publish_time", "published_at", "created_at", "time")
                  if key in row and row[key] not in (None, "", "-")), None)
    if site == "zhihu" and type(value) is int and 0 < value < 10_000_000_000:
        return datetime.fromtimestamp(value, CN).isoformat()
    return _string(value, 100)


def _record(platform_id, site, search, detail, proof, status, query, rank, captured, markdown=None, *, identity=None):
    row = {**search, **{k: v for k, v in detail.items() if v not in (None, "", "-")}}
    spec = OPENCLI_PLATFORMS[platform_id]
    link = _public_url(site, row.get("url")) or _public_url(site, search.get("url"))
    author = _string(row.get("author"), 120)
    # Search-only titles and excerpts are metadata, never promoted to source text.
    content = next((text for k in ("content", "body", "text") if (text := _string(row.get(k), MAX_OUTPUT_BYTES))), "")
    body = markdown if markdown is not None else content
    if len(body) > 100_000:
        body, status = "", "response_too_large"
    reported = _reported(detail, site) or _reported(search, site)
    publication = parse_beijing_time(reported)
    edited = row.get("edited_at") or (reported if reported and reported.startswith("编辑于") else None)
    if not edited and site == "zhihu":
        edited = _reported({"created_at": row.get("updated_at")}, site)
    edited_at = parse_beijing_time(edited.removeprefix("编辑于").lstrip(" ：:") if isinstance(edited, str) else None)["published_at"]
    title = _string(row.get("title") or row.get("question_title"), 500) or body[:80]
    identity = identity or _native_id(row, alphanumeric=(site == "weibo")) or link or title
    excerpt = search.get("summary") or search.get("snippet") or (search.get("title") if site == "weibo" else None)
    return {
        "id": platform_id + ":" + sha256(str(identity).encode()).hexdigest()[:24],
        "platform": spec["platform"], "source_kind": "opencli_article_text" if site in {"weixin", "zhihu"} else "opencli_discussion_text",
        "source_name": spec["label"], "publisher_reported": author, "original_publisher": None,
        "title": title, "url": link, "body": body, "body_hash": sha256(body.encode()).hexdigest(),
        "body_complete": False, "quote_eligible": bool(body.strip() and link), **publication,
        "published_at_reported": reported, "edited_at": edited_at, "captured_at": captured, "available_at": captured,
        "engagement": {key: next((_count(row[k]) for k in aliases if k in row), None) for key, aliases in (
            ("comments", ("comments", "replies")), ("likes", ("likes", "votes")),
            ("reposts", ("reposts", "retweets")), ("views", ("views", "readers")))},
        "query": query, "search_excerpt": _string(excerpt, 1000), "provider_rank": rank,
        **{k: proof[k] for k in ("private_response_file", "response_sha256", "markdown_file", "markdown_sha256") if k in proof},
        "raw_sha256": proof.get("markdown_sha256") or proof.get("response_sha256"),
        "body_fetch_status": "opencli_text_observed" if body else "opencli_body_unavailable" if status in {"ok", "verified_empty"} else status,
        "metric_eligible": False, "research_denominator_eligible": False,
        "media_processing_status": "excluded_images_and_audio", "model_calls": 0,
    }


def read_original(base, filename, expected):
    if not isinstance(filename, str) or not _RAW_FILE.fullmatch(filename):
        raise ValueError("OpenCLI 原件文件名无效")
    base = Path(base).resolve()
    path = (base / filename).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise ValueError("OpenCLI 原件文件缺失")
    with path.open("rb") as file:
        raw = file.read(MAX_OUTPUT_BYTES + 1)
    if len(raw) > MAX_OUTPUT_BYTES or sha256(raw).hexdigest() != expected:
        raise ValueError("OpenCLI 原件校验失败")
    return raw


def collect_platform(platform_id, queries, private_dir, *, symbol=None, target_day=None, group_id=None,
                     explicit_urls=None, max_queries=2, max_details=3, runner=None, clock=None):
    if platform_id not in OPENCLI_PLATFORMS:
        raise ValueError("不支持的 OpenCLI 来源")
    if type(max_queries) is not int or not 0 <= max_queries <= 2 or type(max_details) is not int or not 0 <= max_details <= 3:
        raise ValueError("OpenCLI 采集预算无效")
    if not isinstance(queries, (list, tuple)) or (explicit_urls is not None and not isinstance(explicit_urls, (list, tuple))):
        raise ValueError("OpenCLI 检索词与文章地址需要列表")
    queries = [query_text(q) for q in queries[:max_queries]]
    site = platform_id.removesuffix("_opencli")
    if group_id is not None and (site != "zsxq" or not re.fullmatch(r"[0-9]{1,24}", str(group_id))):
        raise ValueError("知识星球编号无效")
    group_args = ["--group_id", str(group_id)] if group_id is not None else []
    direct = []
    for url in (explicit_urls or [])[:max_details]:
        link = _public_url(site, url)
        if not link or site not in {"weixin", "zhihu"} or not _detail(site, {"url": link}, group_args):
            raise ValueError("OpenCLI 文章链接不受支持")
        if link not in direct:
            direct.append(link)
    searches = [(q, normalize_symbol(symbol) or normalize_symbol(q)) for q in queries]
    if site == "xueqiu":
        # Multiple non-symbol queries would read the same hot list.
        by_symbol = {}
        for query, code in (searches or [(None, normalize_symbol(symbol))]):
            by_symbol.setdefault(code, query)
        searches = [(query, code) for code, query in by_symbol.items()]
    base = Path(private_dir).resolve()
    raw_dir = base / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    requests, sources, receipts, records = [], [], [], []
    command = resolve_opencli_command()
    stopped = False
    remaining = min(max_details, 2) if site == "weibo" else max_details
    observed_ids = set()
    batch = uuid4().hex

    def call(args, query, output=None, limit=None):
        nonlocal stopped
        status, data, raw = _invoke(command, [site, *args, "-f", "json"], runner, READ_TIMEOUT_SECONDS, base)
        proof = {}
        name = f"opencli_{batch}_{len(requests) + 1}"
        if raw is not None:
            (raw_dir / (name + ".json")).write_bytes(raw)
            proof.update(private_response_file=f"raw/{name}.json", response_sha256=sha256(raw).hexdigest())
        markdown = None
        rows = []
        if status == "ok":
            if isinstance(data, list) and all(isinstance(row, dict) for row in data):
                rows = data[:limit]
            else:
                status = "schema_error"
            for row in rows:
                value = str(row.get("status", ""))
                if value and value.lower() not in {"ok", "success"}:
                    status = "access_denied" if site == "weixin" and re.search(r"failed|verification|环境异常|验证码", value, re.I) else _failure(value)
                    break
            if status == "ok" and output is not None and rows:
                saved = rows[0].get("saved")
                original = None
                try:
                    if not isinstance(saved, str) or saved == "-":
                        files = list(output.glob("*/*.md"))
                        path = files[0] if len(files) == 1 else None
                    else:
                        path = None if "\x00" in saved else base / saved
                    if (path is not None and path.resolve().is_relative_to(output)
                            and path.suffix.lower() == ".md" and path.is_file()):
                        with path.open("rb") as file:
                            original = file.read(MAX_OUTPUT_BYTES + 1)
                except (OSError, ValueError):
                    original = None
                if original is None:
                    status = "schema_error"
                elif len(original) > MAX_OUTPUT_BYTES:
                    status = "response_too_large"
                else:
                    (raw_dir / (name + ".md")).write_bytes(original)
                    proof.update(markdown_file=f"raw/{name}.md", markdown_sha256=sha256(original).hexdigest())
                    try:
                        content = original.decode("utf-8-sig")
                        content = content.replace("\r\n", "\n").replace("\r", "\n")
                        header, divider, article = content.partition("\n\n---\n\n")
                        markdown = article if divider and header.startswith("# ") else content
                    except UnicodeError:
                        status = "schema_error"
            if status == "ok" and not rows:
                status = "verified_empty"
        stopped = status in REFUSAL_STOP_CODES
        captured_at = _now(clock)
        requests.append({"command": args[0], "query": query, "status": status, "captured_at": captured_at, **proof})
        return status, rows, proof, markdown, captured_at

    def receipt(query, status, count=None, attempted=0):
        row = {"source_id": platform_id, "status": status, "query": query, "returned": count,
               "attempted": attempted, "coverage_complete": False}
        sources.append(row)
        receipts.append(dict(row))

    def collect_detail(row, args, query, rank, search_proof, captured):
        nonlocal remaining
        remaining -= 1
        if args[0] == "download" and command:
            # The CLI chooses Unicode filenames. Read only within a fresh
            # staging directory and retain the verified bytes by ASCII name.
            with TemporaryDirectory(prefix="opencli-") as folder:
                output = Path(folder).resolve()
                flags = ["--output", str(output), "--download-images", "false"]
                if site == "weixin":
                    flags += ["--verification-timeout", "0"]
                status, rows, proof, markdown, at = call([*args, *flags], query, output, 1)
        else:
            status, rows, proof, markdown, at = call(args, query, limit=20)
        detail = {}
        if status == "ok" and site == "xiaohongshu":
            if all(isinstance(r.get("field"), str) and "value" in r for r in rows):
                detail = {r["field"]: r["value"] for r in rows}
            else:
                status = requests[-1]["status"] = "schema_error"
        elif status == "ok" and site == "twitter" and args[0] == "thread":
            detail = next((r for r in rows if _native_id(r) == _native_id(row)), {})
        elif status == "ok" and site != "weibo":
            detail = rows[0]
        primary_proof = proof if detail or markdown is not None or not search_proof else search_proof
        record = _record(platform_id, site, row, detail, primary_proof, status, query, rank,
                         at if detail or markdown is not None else captured, markdown)
        if record["body_fetch_status"] == "response_too_large" and status == "ok":
            status = requests[-1]["status"] = "response_too_large"
        comments = []
        if status == "ok" and site == "weibo":
            # Search rows carry previews. Store comments as their own observations
            # and retain the parent URL only as a locator. The raw response keeps
            # all ten returned rows, including any outside the normalized budget.
            for index, comment in enumerate(rows[:7], 1):
                if not _string(comment.get("text"), MAX_OUTPUT_BYTES):
                    continue
                comment_id = f"{record['id']}:{index}:{sha256(comment['text'].encode()).hexdigest()}"
                item = _record(platform_id, site, {**comment, "url": record["url"]}, {}, proof, status,
                               query, index, at, identity=comment_id)
                comments.append({**item, "source_kind": "opencli_weibo_comment_text", "quote_eligible": False})
        return status, record, comments

    for url in direct:
        if stopped:
            receipt(None, "skipped_after_previous_refusal")
            continue
        row = {"url": url}
        observed_ids.add(_record(platform_id, site, row, {}, {}, "ok", None, None, None)["id"])
        status, record, _ = collect_detail(row, _detail(site, row, group_args), None, None, {}, _now(clock))
        if status == "ok":
            records.append(record)
        receipt(None, status, int(status == "ok") if status in {"ok", "verified_empty"} else None, int(bool(command)))

    for query, code in searches:
        if stopped:
            receipt(query, "skipped_after_previous_refusal")
            continue
        before = len(requests)
        args, limit = _search(site, query, code, target_day, group_args)
        status, rows, proof, _, captured = call(args, query, limit=limit)
        emitted = 0
        for rank, row in enumerate(rows if status == "ok" else [], 1):
            detail_args = _detail(site, row, group_args)
            if stopped:
                receipt(query, "skipped_after_previous_refusal")
                continue
            record = _record(platform_id, site, row, {}, proof, "ok", query, rank, captured)
            if site == "xueqiu" and args[0] == "hot" and len(record["body"]) >= 200:
                # OpenCLI's hot adapter caps the rendered description at 200 characters.
                record.update(search_excerpt=record["body"], body="", body_hash=sha256(b"").hexdigest(),
                              quote_eligible=False, body_fetch_status="opencli_body_unavailable")
            if record["id"] in observed_ids:
                continue
            observed_ids.add(record["id"])
            if remaining and detail_args:
                detail_status, record, comments = collect_detail(row, detail_args, query, rank, proof, captured)
                if detail_status not in {"ok", "verified_empty"}:
                    receipt(query, detail_status)
                records.extend(comments)
                emitted += len(comments)
            elif record["body_fetch_status"] == "response_too_large":
                receipt(query, "response_too_large")
            records.append(record)
            emitted += 1
        receipt(query, status, emitted if status in {"ok", "verified_empty"} else None, len(requests) - before if command else 0)

    return {"sources": sources, "records": records, "requests": requests, "_private_raw_base": str(base),
            "model_calls": 0, "channel_receipts": receipts}
