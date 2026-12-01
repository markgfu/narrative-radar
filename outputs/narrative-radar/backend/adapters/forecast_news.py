"""Dated article intake from selectable public sources in forecast experiments."""
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit
from urllib.request import Request, build_opener

from backend.adapters.opencli_sources import OPENCLI_PLATFORMS, collect_platform, wechat_article_url
from backend.adapters.xueqiu_source import NoRedirect

CN = timezone(timedelta(hours=8))
FORECAST_SOURCE_LABELS = {
    "saved": "工作台已存正文", "authority": "四家证券报", "sina": "新浪财经",
    "ths": "同花顺财经", "solarbe": "索比光伏网",
    **{key: row["label"] for key, row in OPENCLI_PLATFORMS.items() if row["supports_forecast"]},
}
_ARTICLES = {
    "sina": ({"finance.sina.com.cn"},
             re.compile(r"/(?:[A-Za-z0-9_-]+/)*(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})/doc-[a-z0-9]+\.shtml")),
    "solarbe": ({"news.solarbe.com"}, re.compile(r"/(?P<y>\d{4})(?P<m>\d{2})/(?P<d>\d{2})/\d+\.html")),
    "ths": ({"news.10jqka.com.cn", "goodsfu.10jqka.com.cn"},
            re.compile(r"/(?P<y>\d{4})(?P<m>\d{2})(?P<d>\d{2})/c\d+\.shtml")),
}
STAMP = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d")


def article_identity(url):
    if not isinstance(url, str) or len(url) > 600 or any(ch.isspace() for ch in url):
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme != "https" or parsed.fragment:
        return None
    if wechat_article_url(url):
        if parsed.path != "/s" and any(
                re.search(r"cookie|token|auth|password|session|secret|signature|key|ticket|^uin$|^sid$", key, re.I)
                for key, _ in parse_qsl(parsed.query)):
            return None
        return "weixin_opencli", None
    if parsed.query:
        return None
    for key, (hosts, path) in _ARTICLES.items():
        if parsed.netloc in hosts and (match := path.fullmatch(parsed.path)):
            return key, "-".join(match.group(part) for part in ("y", "m", "d"))
    return None


def validate_source_config(config):
    if not isinstance(config, dict) or set(config) != {"sources", "queries", "article_urls"}:
        raise ValueError("请提供来源、检索词和可选的原文链接")
    sources, queries, urls = (config[key] for key in ("sources", "queries", "article_urls"))
    for values, maximum in [(sources, len(FORECAST_SOURCE_LABELS)), (queries, 6), (urls, 24)]:
        if (not isinstance(values, list) or len(values) > maximum
                or any(not isinstance(v, str) or not v.strip() or v != v.strip() for v in values)
                or len(set(values)) != len(values)):
            raise ValueError("采集配置有重复、空值或超出范围")
    if not sources or not queries or any(s not in FORECAST_SOURCE_LABELS for s in sources):
        raise ValueError("请选择已接入的来源并填写检索词")
    if any(len(q) > 40 or any(ord(c) < 32 for c in q) for q in queries):
        raise ValueError("每条检索词最长 40 字")
    public_urls = []
    for url in urls:
        identity = article_identity(url)
        if not identity or identity[0] not in sources:
            raise ValueError("候选链接须为所选来源支持的 HTTPS 正文地址")
        public_urls.append(wechat_article_url(url) if identity[0] == "weixin_opencli" else url)
    if len(set(public_urls)) != len(public_urls):
        raise ValueError("候选链接有重复的文章身份")
    return config if public_urls == urls else {**config, "article_urls": public_urls}


def _fetch(url, directory):
    opener = build_opener(NoRedirect())
    with opener.open(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=9) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("来源页面过大")
    proof = sha256(raw).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / proof).write_bytes(raw)
    return raw, proof


def _soup(raw):
    from bs4 import BeautifulSoup
    return BeautifulSoup(raw, "html.parser", from_encoding=(
        "gb18030" if re.search(br"charset\s*=\s*['\"]?(gbk|gb2312|gb18030)", raw[:5000], re.I) else "utf-8"))


def _timestamp(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("页面发布时间需带时区")
    return stamp.astimezone(CN)


def parse_body(source, day, url, raw, observed):
    if article_identity(url) != (source, day):
        raise ValueError("原文地址日期与归组日不符")
    soup = _soup(raw)
    heading = soup.find("h1")
    if not heading:
        raise ValueError("来源未返回正文标题")
    provider = FORECAST_SOURCE_LABELS[source]
    if source == "sina":
        def meta(key):
            node = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
            return node.get("content") if node else None
        first = meta("bytedance:published_time")
        if not first:
            raise ValueError("未能核实首发时刻")
        published = _timestamp(first)
        latest = max(_timestamp(meta(key) or first) for key in (
            "bytedance:published_time", "bytedance:updated_time", "article:published_time"))
        body = soup.select_one("#artibody")
    elif source == "solarbe":
        meta = next((data for n in soup.select('script[type="application/ld+json"]')
                     if isinstance((data := json.loads(n.get_text())), dict)
                     and data.get("@type") == "NewsArticle" and data.get("url") == url), None)
        if not meta:
            raise ValueError("索比页面缺少本篇发布时间")
        published = _timestamp(meta["datePublished"])
        latest = max(published, _timestamp(meta.get("dateModified") or meta["datePublished"]))
        body = soup.find("article")
    else:
        stamps = {text for text in heading.parent.stripped_strings if STAMP.fullmatch(text)}
        if len(stamps) != 1:
            raise ValueError("同花顺正文标题区的发布时间无法核实")
        published = datetime.fromisoformat(stamps.pop()).replace(tzinfo=CN)
        latest = published
        body = soup.select_one(".article-content")
    if published.date().isoformat() != day or not published <= latest <= observed:
        raise ValueError("正文日期错配或可见时刻未到")
    if not body:
        raise ValueError("来源未返回可读正文")
    for node in body.select("script,style,iframe"):
        node.decompose()
    text = body.get_text("\n", strip=True)
    if not text or len(text) > 250_000:
        raise ValueError("正文为空或过长")
    return {"url": url, "source_name": provider, "title": heading.get_text(" ", strip=True),
            "published_at": published.isoformat(), "source_version_at": latest.isoformat(),
            "available_at": observed.isoformat(), "body": text, "body_hash": sha256(text.encode()).hexdigest(),
            "body_complete": False, "raw_sha256": sha256(raw).hexdigest()}


def _index_pages(source, queries):
    if source == "solarbe":
        for query in queries:
            yield "https://news.solarbe.com/search.php?" + urlencode({"kw": query}), [query]
    elif source == "ths":
        for url in ("https://news.10jqka.com.cn/", "https://goodsfu.10jqka.com.cn/"):
            yield url, queries
    else:
        yield "https://finance.sina.com.cn/roll/", queries


def _opencli_timestamp(value):
    try:
        return _timestamp(value)
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise ValueError("来源时间无法解析为带时区的精确时刻") from None


def _opencli_news(source, config, day, directory, history_urls, observed, collector):
    explicit = list(dict.fromkeys(u for u in (*history_urls, *config["article_urls"]) if article_identity(u) == (source, None)))
    page = {"source": FORECAST_SOURCE_LABELS[source] + " · 正文", "status": "ok",
            "returned": 0, "omitted": max(0, len(explicit) - 3), "articles": [], "source_receipts": []}
    docs = []
    try:
        result = collector(source, config["queries"], directory / source, target_day=day,
                           explicit_urls=explicit[:3], clock=observed)
    except (OSError, ValueError, TypeError):
        return docs, {**page, "status": "request_failed"}
    at = observed()
    page["source_receipts"] = result.get("channel_receipts", [])
    for record in result["records"]:
        item = {"url": record.get("url"), "origin": "OpenCLI 有界读取", "proof": record.get("raw_sha256")}
        try:
            precision = record.get("publication_precision")
            if (not isinstance(precision, str) or precision in {"day", "date", "date_only", "relative", "relative_or_unknown", "unknown"}
                    or not record.get("published_at")):
                raise ValueError("未能核实精确的首发时刻")
            published = _opencli_timestamp(record["published_at"])
            captured = _opencli_timestamp(record["captured_at"]) if record.get("captured_at") else at
            if published.date().isoformat() != day:
                raise ValueError("北京时间首发日期与归组日不同")
            if not published <= captured <= at:
                raise ValueError("首发、采集与观察时间顺序无法核实")
            edited = _opencli_timestamp(record["edited_at"]) if record.get("edited_at") else published
            if not published <= edited <= captured:
                raise ValueError("正文版本时间超出已核实的可见范围")
            body = record.get("body")
            if (not isinstance(body, str) or not body.strip() or sha256(body.encode()).hexdigest() != record.get("body_hash")
                    or not record.get("url")):
                raise ValueError("缺少可校验的正文或来源地址")
            docs.append({k: v for k, v in record.items() if k not in {"private_response_file", "markdown_file"}} |
                        {"body_complete": False, "published_at": published.isoformat(), "source_version_at": edited.isoformat(),
                         "available_at": at.isoformat()})
            item["status"] = "pending_review"
        except ValueError as exc:
            item.update(status="unverified", reason=str(exc))
        page["articles"].append(item)
    page["returned"] = len(docs)
    failures = [r["status"] for r in page["source_receipts"] if r["status"] not in {"ok", "verified_empty"}]
    if page["omitted"] or any(item["status"] == "unverified" for item in page["articles"]) or failures:
        page["status"] = failures[0] if failures and not docs else "partial"
    elif page["source_receipts"] and all(r["status"] == "verified_empty" for r in page["source_receipts"]):
        page["status"] = "verified_empty"
    return docs, page


def collect_configured_news(config, day, private, fetch=_fetch, *, history_urls=(), clock=None, opencli_collector=None):
    observed = clock or (lambda: datetime.now(CN))
    directory = Path(private) / "configured-news"
    reports, docs = [], []
    for source in (s for s in config["sources"] if s in _ARTICLES):
        hints = [u for u in config["article_urls"] if article_identity(u)==(source,day)]
        urls = {u:"冻结后登记的补采原文" for u in history_urls if article_identity(u)==(source,day)}
        ranked = {q:[] for q in config["queries"]}
        for page, queries in _index_pages(source, config["queries"]):
            search = {"source": FORECAST_SOURCE_LABELS[source], "url": page, "queries": queries, "day":day,
                      "boundary": "公开检索首屏" if source == "solarbe" else "当前公开栏目索引按日期与标题检索",
                      "status": "ok", "returned": 0}
            reports.append(search)
            try:
                raw, search["proof"] = fetch(page, directory)
                listing = _soup(raw)
                seen, dated, indexed = set(), set(), set()
                for a in listing.select("a[href]"):
                    href = urljoin(page,a["href"])
                    if href.startswith("http://"):
                        href = "https://" + href.split("//", 1)[1]
                    identity = article_identity(href)
                    if identity and identity[0] == source:
                        indexed.add(href)
                    if identity != (source, day):
                        continue
                    dated.add(href)
                    label = a.get_text(" ", strip=True).casefold()
                    for q in queries:
                        # In sector columns the first term identifies the subject. Other terms broaden
                        # the subject's context (inventory OR price etc.) without requiring a causal claim.
                        words = q.casefold().split()
                        if not (words[0] in label and (len(words)==1 or any(k in label for k in words[1:]))):
                            continue
                        seen.add(href)
                        if href not in ranked[q]:
                            ranked[q].append(href)
                        if href in ranked[q][:4]:
                            urls.setdefault(href,"栏目检索")
                search.update(returned=len(seen), dated=len(dated), indexed=len(indexed))
                if not indexed:
                    search["status"] = "empty_index"
                elif not seen:
                    search["status"] = "no_matches"
            except (OSError, ValueError, ImportError) as exc:
                search.update(status="request_failed", error_type=type(exc).__name__)
        reports.append({"source":FORECAST_SOURCE_LABELS[source]+" · 检索范围","status":"bounded_search",
                        "limit":4, "queries":[{"query":q,"eligible":len(u),"selected":u[:4]} for q,u in ranked.items()],
                        "unmatched_hints":[u for u in hints if u not in urls]})
        page_report = {"source": FORECAST_SOURCE_LABELS[source] + " · 正文", "status": "ok",
                       "returned": 0, "omitted": max(len(urls) - 24, 0), "articles": []}
        for url, origin in list(urls.items())[:24]:
            row = {"url": url, "origin": origin}
            try:
                raw, row["proof"] = fetch(url, directory)
                doc = parse_body(source, day, url, raw, observed())
                docs.append(doc)
                row["status"] = "pending_review"
                page_report["returned"] += 1
            except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
                row.update(status="unverified", reason=str(exc)[:180])
            page_report["articles"].append(row)
        if page_report["omitted"] or any(r["status"] == "unverified" for r in page_report["articles"]):
            page_report["status"] = "partial"
        reports.append(page_report)
    for source in config["sources"]:
        if source in OPENCLI_PLATFORMS and OPENCLI_PLATFORMS[source]["supports_forecast"]:
            rows, page = _opencli_news(source, config, day, directory, history_urls, observed, opencli_collector or collect_platform)
            docs.extend(rows)
            reports.append(page)
    return docs, reports

