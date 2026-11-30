"""Bounded, explicit ETF background intake. No corpus or narrative promotion.

Eastmoney is an aggregator: its publisher label and research index are preserved
as claims. Official-host recognition does not certify an unread PDF or authorship.
"""
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from backend.adapters.xueqiu_source import NoRedirect
from backend.collection.news import clean_search, parse_article, read_jsonp, source_time
from backend.collection.store import CN, now

VERSION = "etf_authoritative_v14.2"
MAX_BYTES = 4_000_000
MAX_KEYWORDS = 3
MAX_BODY = 8
MAX_REPORTS = 5
ARTICLE_REDIRECT_POLICY = "same_article_host_once_https_v1"
AUTHORITY_LABELS = frozenset(("证券时报", "中国证券报", "上海证券报", "证券日报"))
OFFICIAL_HOSTS = {
    "www.stcn.com": "证券时报", "stcn.com": "证券时报",
    "www.cs.com.cn": "中国证券报", "cs.com.cn": "中国证券报",
    "www.cnstock.com": "上海证券报", "cnstock.com": "上海证券报",
    "news.cnstock.com": "上海证券报", "www.zqrb.cn": "证券日报", "zqrb.cn": "证券日报",
    "www.sse.com.cn": "上海证券交易所", "sse.com.cn": "上海证券交易所",
    "www.szse.cn": "深圳证券交易所", "szse.cn": "深圳证券交易所",
    "www.cninfo.com.cn": "巨潮资讯", "static.cninfo.com.cn": "巨潮资讯",
    "www.chinaamc.com": "华夏基金", "chinaamc.com": "华夏基金",
    "www.huatai-pb.com": "华泰柏瑞基金", "huatai-pb.com": "华泰柏瑞基金",
    "www.99fund.com": "汇添富基金", "99fund.com": "汇添富基金",
}


def digest(value):
    return sha256(value).hexdigest()


def serialized(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf8")


def normalize_keywords(keywords):
    if not isinstance(keywords, (list, tuple)) or not 1 <= len(keywords) <= MAX_KEYWORDS:
        raise ValueError("One to three explicit keywords required")
    result = []
    for word in keywords:
        if not isinstance(word, str) or not 1 <= len(word.strip()) <= 40 or any(ord(c) < 32 for c in word):
            raise ValueError("Invalid bounded keyword")
        word = word.strip()
        if word not in result:
            result.append(word)
    return result


def normalize_selection(profile):
    value = profile.get("_collection_selection")
    if value is None:
        return {"media_names": sorted(AUTHORITY_LABELS), "research_reports": True, "official_documents": True}
    if not isinstance(value, dict) or set(value) != {"media_names", "research_reports", "official_documents"}:
        raise ValueError("Source selection requires media_names, research_reports and official_documents")
    names = value["media_names"]
    if (not isinstance(names, list) or len(names) > len(AUTHORITY_LABELS)
            or any(not isinstance(name, str) or name not in AUTHORITY_LABELS for name in names)
            or len(set(names)) != len(names)):
        raise ValueError("Only the four registered securities newspaper names are selectable")
    if type(value["research_reports"]) is not bool or type(value["official_documents"]) is not bool:
        raise ValueError("Source group switches must be boolean")
    return {"media_names": sorted(names), "research_reports": value["research_reports"], "official_documents": value["official_documents"]}


def safe_public_url(value, official=False):
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password or parsed.port not in (None, 443):
            return None
        if not parsed.hostname or parsed.fragment:
            return None
        if official and parsed.hostname not in OFFICIAL_HOSTS:
            return None
        if re.search(r"(?:^|[?&])(?:cookie|token|auth|password|session)=", parsed.query, re.I):
            return None
        return "https://" + parsed.netloc + parsed.path + ("?" + parsed.query if parsed.query else "")
    except ValueError:
        return None


def observed_article_url(value, code):
    value = safe_public_url(value)
    if not value:
        return None
    p = urlsplit(value)
    if p.hostname not in {"finance.eastmoney.com", "stock.eastmoney.com"} or p.query or p.path != "/a/" + str(code) + ".html":
        return None
    if not re.fullmatch(r"\d{15,24}", str(code)):
        return None
    return value


def observed_article_redirect(original, location):
    """Resolve one observed same-ID channel move without guessing a URL.

    Some stock.eastmoney.com articles explicitly redirect to the finance
    channel using HTTP. Only these two already-approved article hosts and the
    exact same article path can be upgraded to HTTPS; no general redirects,
    authentication destinations, query parameters or alternate ports qualify.
    """
    if not isinstance(original, str) or not isinstance(location, str):
        return None
    try:
        before = urlsplit(original)
        code = re.fullmatch(r"/a/(\d{15,24})\.html", before.path)
        if (before.scheme != "https" or before.hostname not in {"finance.eastmoney.com", "stock.eastmoney.com"}
                or before.username or before.password or before.port not in (None, 443)
                or before.query or before.fragment or not code
                or any(ord(c) < 32 for c in location)):
            return None
        target = observed_article_url(location, code.group(1))
        # The sole supported move is to the other approved channel. A self
        # redirect cannot be evidence for retrying the same request.
        if not target or urlsplit(target).hostname == before.hostname:
            return None
        return target
    except ValueError:
        return None


def publisher_identity(url, reported=None, page_reported=None):
    try:
        host = urlsplit(url or "").hostname
    except ValueError:
        host = None
    recognized = OFFICIAL_HOSTS.get(host)
    return {"original_publisher": recognized, "publisher_verified": bool(recognized),
            "publisher_verification_scope": "recognized_official_host_only_document_and_authorship_unread" if recognized else "aggregator_reported_label_not_original_publisher_verification",
            "publisher_reported": reported or None, "page_publisher_reported": page_reported or None,
            "reported_publisher_consistent": (reported == page_reported) if reported and page_reported else None,
            "publisher_host": host}


def parse_news_body(raw, search_time, reported):
    from bs4 import BeautifulSoup
    result = parse_article(raw, search_time)
    encoding = "gb18030" if re.search(br'charset=["\s]*(gb2312|gbk)', raw[:5000], re.I) else "utf8"
    soup = BeautifulSoup(raw.decode(encoding), "html.parser")
    displays, page_publisher = [], None
    for node in soup.select(".item, .time"):
        text = node.get_text(" ", strip=True)
        if re.fullmatch(r"\d{4}年\d{2}月\d{2}日 \d{2}:\d{2}", text) or re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", text):
            displays.append(text)
        match = re.fullmatch(r"来源[：:]\s*(.{1,100})", text)
        if match:
            page_publisher = match.group(1).strip()
    displays = list(dict.fromkeys(displays))
    page_time, matched = None, None
    if len(displays) == 1:
        fmt = "%Y年%m月%d日 %H:%M" if "年" in displays[0] else "%Y-%m-%d %H:%M"
        page_time = datetime.strptime(displays[0], fmt).replace(tzinfo=CN)
        if search_time:
            matched = datetime.fromisoformat(search_time).replace(second=0, microsecond=0) == page_time
    # An absent minute check is unknown; a conflict excludes precise publication.
    result.update(published_at=search_time if matched is True else None,
                  published_at_reported=search_time, page_publication_display=displays[0] if len(displays) == 1 else None,
                  page_search_minute_matches=matched,
                  publication_basis="search_full_second_plus_page_minute_agreement_AsiaShanghai" if matched is True else "conflicting_or_unknown_page_time",
                  body_complete=False, quote_eligible=False,
                  body_scope="captured_ContentBody_text_images_and_edit_history_not_certified",
                  parser_version=VERSION)
    result["page_publisher_reported"] = page_publisher
    result["reported_publisher_consistent"] = reported == page_publisher if reported and page_publisher else None
    return result


def report_time(value):
    if not isinstance(value, str):
        return None, None
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}:\d{2})(\.\d{1,6})?)?", value)
    if not match:
        return None, None
    try:
        day = date.fromisoformat(match.group(1)).isoformat()
        # Midnight in this report index is date precision, not a known release time.
        exact = datetime.fromisoformat(value).replace(tzinfo=CN).isoformat() if match.group(2) not in (None, "00:00:00") else None
        return exact, day
    except ValueError:
        return None, None


class ETFAuthoritative:
    def __init__(self, root, *, clock=None, transport=None, article_redirect_policy=None):
        if article_redirect_policy not in (None, ARTICLE_REDIRECT_POLICY):
            raise ValueError("Unknown bounded article redirect policy")
        self.root = Path(root)
        self.private = self.root / ".private-social" / "etf-onboarding-authority-v14"
        self.clock = clock or now
        self.transport = transport
        self.article_redirect_policy = article_redirect_policy
        self.opener = build_opener(NoRedirect())

    def publisher_filter_label(self, reported):
        """Identity by default; subclasses may define an explicit frozen map.

        This hook only selects a route. The provider/page reported labels below
        remain unchanged and never certify the original publisher's identity.
        """
        return reported

    def _request(self, url, operation, directory, receipts):
        p = urlsplit(url)
        valid = ((p.hostname == "search-api-web.eastmoney.com" and p.path == "/search/jsonp") or
                 (p.hostname in {"finance.eastmoney.com", "stock.eastmoney.com"} and re.fullmatch(r"/a/\d{15,24}\.html", p.path) and not p.query) or
                 (p.hostname == "reportapi.eastmoney.com" and p.path == "/report/list"))
        if p.scheme != "https" or not valid or p.username or p.password or p.port not in (None, 443) or p.fragment:
            raise ValueError("Unapproved public authority request")
        receipt = {"sequence": len(receipts) + 1, "operation": operation, "url": url,
                   "requested_at": self.clock(), "status": "transport_error_no_retry", "http_status": None}
        raw = b""
        try:
            if self.transport:
                value = self.transport(url, operation=operation)
                if isinstance(value, tuple) and len(value) == 3:
                    status, raw, headers = value
                    if not isinstance(headers, dict):
                        raise ValueError("Transport headers must be a dictionary")
                    location = headers.get("Location")
                    if isinstance(location, str) and len(location) <= 2048:
                        receipt["redirect_location"] = location
                else:
                    status, raw = value if isinstance(value, tuple) else (200, value)
                if not isinstance(raw, bytes):
                    raise ValueError("Transport must return response bytes")
                receipt["http_status"] = int(status)
            else:
                try:
                    with self.opener.open(Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json,text/html,*/*", "Referer": "https://data.eastmoney.com/"}), timeout=12) as response:
                        receipt["http_status"] = response.status
                        raw = response.read(MAX_BYTES + 1)
                except HTTPError as exc:
                    receipt["http_status"] = exc.code
                    location = exc.headers.get("Location") if exc.headers else None
                    if isinstance(location, str) and len(location) <= 2048:
                        receipt["redirect_location"] = location
                    raw = exc.read(MAX_BYTES + 1)
            status = receipt["http_status"]
            if len(raw) > MAX_BYTES:
                receipt["status"] = "response_size_exceeded"
                raw = raw[:MAX_BYTES]
            elif status == 200:
                receipt["status"] = "ok"
            else:
                receipt["status"] = {401: "auth_required", 403: "access_denied", 429: "rate_limited"}.get(status, "redirect_not_followed" if 300 <= status < 400 else "http_error_no_retry")
        except Exception as exc:
            receipt["error_type"] = type(exc).__name__
        receipt.update(captured_at=self.clock(), bytes=len(raw), response_sha256=digest(raw),
                       private_response_file="raw/" + f'{receipt["sequence"]:03d}.raw')
        target = directory / receipt["private_response_file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        receipts.append(receipt)
        return raw if receipt["status"] == "ok" else None, receipt

    def _request_article(self, url, directory, receipts):
        """Default refuses redirects; explicit policy allows one metered hop.

        Each hop calls the overridable request method so a sector collector's
        shared network/body budget and failure gates apply to both requests.
        """
        raw, receipt = self._request(url, "authority_news_body", directory, receipts)
        if (self.article_redirect_policy != ARTICLE_REDIRECT_POLICY or raw is not None
                or receipt.get("http_status") not in (301, 302, 303, 307, 308)
                or receipt.get("status") != "redirect_not_followed"):
            return raw, receipt
        target = observed_article_redirect(url, receipt.get("redirect_location"))
        if not target:
            receipt["redirect_resolution"] = "refused_unapproved_or_same_host_destination"
            return raw, receipt
        receipt.update(redirect_resolution="approved_same_article_host_https_move",
                       redirect_policy=ARTICLE_REDIRECT_POLICY, observed_redirect_https_target=target)
        following_raw, following = self._request(target, "authority_news_body", directory, receipts)
        receipt["followed_by_sequence"] = following["sequence"]
        following.update(redirected_from_sequence=receipt["sequence"], redirect_policy=ARTICLE_REDIRECT_POLICY)
        # A second redirect remains a refusal; never recurse or auto-retry.
        return following_raw, following

    def _cached(self, directory, fingerprint):
        try:
            manifest = json.loads((directory / "receipt.json").read_text(encoding="utf8"))
            raw = (directory / "result.json").read_bytes()
            if manifest["result_sha256"] != digest(raw):
                return None
            result = json.loads(raw)
            if result.get("input_sha256") != fingerprint or manifest.get("input_sha256") != fingerprint:
                return None
            for receipt in result["requests"]:
                name = receipt["private_response_file"]
                if not re.fullmatch(r"raw/\d{3}\.raw", name) or digest((directory / name).read_bytes()) != receipt["response_sha256"]:
                    return None
            if result["adapter_version"] != VERSION:
                return None
            result["cache_reused"] = True
            return result
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def collect(self, keywords, profile=None, *, target_day=None):
        keywords = normalize_keywords(keywords)
        if profile is not None and not isinstance(profile, dict):
            raise ValueError("Profile must be a bounded dictionary")
        profile = profile or {}
        if len(serialized(profile)) > 100_000:
            raise ValueError("Oversized profile")
        selection = normalize_selection(profile)
        selected_media = set(selection["media_names"])
        spec = {"adapter_version": VERSION, "keywords": keywords, "profile": profile, "selection_config": selection}
        if target_day is not None:
            if not isinstance(target_day,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",target_day):
                raise ValueError("Target day must be YYYY-MM-DD")
            spec["body_target_day_AsiaShanghai"] = target_day
        if self.article_redirect_policy is not None:
            spec["article_redirect_policy"] = self.article_redirect_policy
        fingerprint = digest(serialized(spec))
        directory = self.private / ("batch-" + fingerprint[:20])
        cached = self._cached(directory, fingerprint)
        if cached:
            return cached
        # Refusals are retained for the same input. A corrupted receipt requires
        # explicit investigation; it is not permission for a fresh network retry.
        if directory.exists() and any(directory.iterdir()):
            raise ValueError("Incomplete or corrupted cached intake failed provenance check; no automatic recollection")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "spec.json").write_bytes(serialized(spec))
        records, sources, requests, seen = [], [], [], set()
        candidates, stopped = [], None
        for keyword in keywords:
            rows_kept, provider_rows, attempted, rejected, filtered, status = [], 0, 0, 0, 0, "ok"
            if not selected_media:
                sources.append(self._summary("authority.news." + keyword, "disabled_by_source_selection", keyword, 0, [],
                                             selected_media_names=[], filtered_nonselected_publisher_count=0))
                continue
            if stopped:
                sources.append(self._summary("authority.news." + keyword, "skipped_after_same_source_failure", keyword, 0, [], stop_reason=stopped))
                continue
            for page in range(1, 3):
                inner = {"uid": "", "keyword": keyword, "type": ["cmsArticleWebOld"], "client": "web", "clientType": "web", "clientVersion": "curr",
                         "param": {"cmsArticleWebOld": {"searchScope": "default", "sort": "time", "pageIndex": page, "pageSize": 10, "preTag": "", "postTag": ""}}}
                url = "https://search-api-web.eastmoney.com/search/jsonp?" + urlencode({"cb": "narrativeCallback", "param": json.dumps(inner, ensure_ascii=False)})
                raw, receipt = self._request(url, "news_search", directory, requests)
                attempted += 1
                if raw is None:
                    status = stopped = receipt["status"]
                    break
                try:
                    rows = read_jsonp(raw.decode("utf8"))
                    if len(rows) > 10:
                        raise ValueError("Search exceeded requested page bound")
                except (ValueError, TypeError, UnicodeDecodeError):
                    status = stopped = "invalid_search_schema"
                    break
                provider_rows += len(rows)
                for rank, item in enumerate(rows, start=(page - 1) * 10 + 1):
                    code = item.get("code") if isinstance(item, dict) else None
                    if not isinstance(code, str) or not re.fullmatch(r"\d{15,24}", code):
                        rejected += 1
                        continue
                    label = clean_search(item.get("mediaName"))
                    filter_label = self.publisher_filter_label(label)
                    if filter_label not in selected_media:
                        filtered += 1
                        continue
                    identity = "authority-news-" + code
                    if identity in seen:
                        continue
                    seen.add(identity)
                    url = observed_article_url(item.get("url"), code)
                    record = {"id": identity, "source_identity": code, "platform": "news", "source_kind": "news_aggregator_candidate",
                              "source_name": label or "东方财富聚合资讯（来源未标明）", "title": clean_search(item.get("title")), "url": url,
                              "published_at": source_time(item.get("date")), "published_at_reported": source_time(item.get("date")),
                              "publication_basis": "search_provider_reported_full_second_AsiaShanghai_not_page_verified",
                              "captured_at": receipt["captured_at"], "available_at": receipt["captured_at"],
                              "body": "", "body_hash": digest(b""), "body_complete": False, "quote_eligible": False,
                              "search_excerpt": clean_search(item.get("content")), "heat": None, "metric_eligible": False,
                              "raw_sha256": receipt["response_sha256"], "search_raw_sha256": receipt["response_sha256"],
                              "query": keyword, "provider_rank": rank, "body_fetch_status": "not_selected_non_authority_or_budget",
                              "relevance_status": "keyword_candidate_not_verified_ETF_exposure",
                              "url_basis": "provider_observed_link_HTTPS_upgrade" if url else "missing_or_unapproved_provider_link",
                              **publisher_identity(url, label)}
                    records.append(record)
                    rows_kept.append(record)
                    if (filter_label in AUTHORITY_LABELS and url and
                        (target_day is None or (record["published_at_reported"] or "")[:10] == target_day)):
                        candidates.append(record)
                if len(rows) < 10:
                    break
            sources.append(self._summary("authority.news." + keyword, status if status != "ok" else "ok" if rows_kept else "no_selected_publishers_in_bounded_results" if provider_rows else "verified_empty", keyword, attempted, rows_kept,
                                         provider_rows=provider_rows, rejected_items=rejected, requested_sort="time", requested_pages_max=2, requested_page_size=10,
                                         selected_media_names=selection["media_names"], filtered_nonselected_publisher_count=filtered,
                                         publisher_filter_basis="aggregator_cross_publisher_query_then_keep_selected_reported_media_labels_only"))
        # Prefer the four securities newspapers, while retaining labels as claims.
        body_status, bodies_attempted, body_records = "ok", 0, []
        if not selected_media:
            body_status = "disabled_by_source_selection"
        elif stopped:
            body_status = "skipped_after_same_source_failure"
        else:
            for record in candidates[:MAX_BODY]:
                first_sequence = len(requests) + 1
                raw, receipt = self._request_article(record["url"], directory, requests)
                bodies_attempted += 1
                record["body_fetch_status"] = receipt["status"]
                record["captured_at"] = record["available_at"] = receipt["captured_at"]
                if self.article_redirect_policy is not None:
                    record.update(article_redirect_policy=self.article_redirect_policy,
                                  body_request_sequences=list(range(first_sequence, len(requests) + 1)),
                                  resolved_url=receipt["url"] if raw is not None else None)
                if raw is None:
                    body_status = receipt["status"]
                    break
                try:
                    parsed = parse_news_body(raw, record["published_at_reported"], record["publisher_reported"])
                    record.update(parsed, raw_sha256=receipt["response_sha256"], source_kind="authority_news_reprint_text",
                                  body_fetch_status="captured_text_completeness_unverified")
                    body_records.append(record)
                except (ValueError, UnicodeDecodeError):
                    record["body_fetch_status"] = "article_parse_failed_no_retry"
                    body_status = "partial_article_parse_failure"
        sources.append(self._summary("authority.news_bodies", body_status if body_records else body_status if body_status != "ok" else "no_authority_candidate_in_bounded_results", keywords,
                                     bodies_attempted, body_records, max_bodies=MAX_BODY, publisher_labels_only=True,
                                     selected_media_names=selection["media_names"]))
        # Same public industry report route as toolkit §2.1; no PDF download.
        at = datetime.fromisoformat(self.clock()).date()
        params = {"industryCode": "*", "pageSize": "50", "industry": "*", "rating": "*", "ratingChange": "*",
                  "beginTime": (at - timedelta(days=90)).isoformat(), "endTime": (at + timedelta(days=1)).isoformat(), "pageNo": "1", "fields": "", "qType": "1"}
        raw, receipt = (self._request("https://reportapi.eastmoney.com/report/list?" + urlencode(params), "industry_reports_index", directory, requests)
                        if selection["research_reports"] else (None, {"status": "disabled_by_source_selection"}))
        selected, report_status, scanned = [], receipt["status"], None
        if raw is not None:
            try:
                payload = json.loads(raw)
                rows = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(rows, list) or len(rows) > 50 or not isinstance(payload.get("TotalPage"), (int, float)):
                    raise ValueError("Unknown report index schema")
                scanned = len(rows)
                for item in rows:
                    if not isinstance(item, dict):
                        continue
                    title = clean_search(item.get("title"))
                    industry = clean_search(item.get("industryName"))
                    if not any(word in title + " " + industry for word in keywords):
                        continue
                    code = item.get("infoCode")
                    if not isinstance(code, str) or not re.fullmatch(r"AP\d{10,30}", code):
                        continue
                    if "authority-report-" + code in seen:
                        continue
                    seen.add("authority-report-" + code)
                    exact, day = report_time(item.get("publishDate"))
                    org = clean_search(item.get("orgSName") or item.get("orgName"))
                    record = {"id": "authority-report-" + code, "source_identity": code, "platform": "research_report",
                              "source_kind": "securities_research_report_index_metadata" if "证券" in org else "research_report_index_metadata",
                              "source_name": org or "机构未标明", "title": title, "url": "https://data.eastmoney.com/report/zw_industry.jshtml?infocode=" + code,
                              "url_basis": "provider_ID_template_not_observed_or_fetched_original",
                              "pdf_candidate_url": "https://pdf.dfcfw.com/pdf/H3_" + code + "_1.pdf", "pdf_url_verified": False,
                              "published_at": exact, "published_date": day, "provider_time_raw": item.get("publishDate"),
                              "publication_basis": "provider_reported_timestamp" if exact else "provider_calendar_date_exact_release_time_unknown",
                              "captured_at": receipt["captured_at"], "available_at": receipt["captured_at"], "body": "", "body_hash": digest(b""),
                              "body_complete": False, "quote_eligible": False, "body_fetch_status": "not_downloaded_report_metadata_only",
                              "original_publisher": None, "publisher_reported": org or None, "publisher_verified": False,
                              "publisher_verification_scope": "aggregator_reported_institution_original_not_verified",
                              "heat": None, "metric_eligible": False, "raw_sha256": receipt["response_sha256"],
                              "industry_name_reported": industry, "industry_code_reported": item.get("industryCode"),
                              "relevance_status": "keyword_match_in_bounded_index_not_verified_ETF_exposure"}
                    selected.append(record)
                    records.append(record)
                    if len(selected) == MAX_REPORTS:
                        break
                report_status = "metadata_only" if selected else "no_keyword_match_in_bounded_index"
            except (ValueError, TypeError, UnicodeDecodeError):
                report_status = "invalid_report_schema"
        sources.append(self._summary("authority.industry_reports", report_status, keywords, int(selection["research_reports"]), selected, raw_index_rows_scanned=scanned,
                                     requested_index_size=50, retained_records_max=MAX_REPORTS, pdfs_downloaded=0))
        official = []
        docs = profile.get("official_documents", profile.get("official_materials", [])) if selection["official_documents"] else []
        if isinstance(docs, list):
            for item in docs[:10]:
                if not isinstance(item, dict):
                    continue
                url = safe_public_url(item.get("url"), official=True)
                if not url:
                    continue
                identity = "authority-official-" + digest(url.encode())[:24]
                if identity in seen:
                    continue
                seen.add(identity)
                title = clean_search(item.get("title"))[:500]
                record = {"id": identity, "platform": "official_document", "source_kind": "official_document_candidate",
                          "source_name": OFFICIAL_HOSTS[urlsplit(url).hostname], "title": title, "url": url,
                          "url_basis": "profile_supplied_official_host_link_not_fetched_by_intake", "published_at": None,
                          "published_at_reported": item.get("published_at"), "publication_basis": "profile_metadata_unread_by_this_adapter",
                          "captured_at": self.clock(), "available_at": self.clock(), "body": "", "body_hash": digest(b""), "body_complete": False,
                          "quote_eligible": False, "body_fetch_status": "not_downloaded_official_candidate_only", "metric_eligible": False, "heat": None,
                          "raw_sha256": None, "profile_source_sha256": item.get("source_sha256") if re.fullmatch(r"[a-f0-9]{64}", str(item.get("source_sha256"))) else None,
                          "relevance_status": "profile_candidate_not_verified_ETF_exposure", **publisher_identity(url)}
                official.append(record)
                records.append(record)
        sources.append(self._summary("authority.official_documents", "disabled_by_source_selection" if not selection["official_documents"] else "metadata_only" if official else "not_configured", None, 0, official,
                                     documents_downloaded=0, candidate_links_from_profile_only=True))
        text_groups = {}
        for record in records:
            if record.get("body"):
                key = record["body_hash"]
                record["content_duplicate_of"] = text_groups.get(key)
                record["duplicate_content_group"] = key
                text_groups.setdefault(key, record["id"])
        result = {"adapter_version": VERSION, "batch_id": directory.name, "input_sha256": fingerprint, "keywords": keywords, "sources": sources,
                  "selection_config": selection,
                  "records": records, "requests": requests, "cache_reused": False, "captured_at": self.clock(),
                  "private_result_path": str(directory / "result.json"), "model_calls": 0, "narratives_created": 0,
                  "sampling": "bounded_keyword_initialization_not_fixed_daily_denominator_or_heat_population",
                  "official_report_fulltext_verified": False, "authority_original_host_articles_collected": 0,
                  "unique_captured_body_hashes": len(text_groups),
                  "content_deduplication": "same captured body hash is one text version, not independent source adoption"}
        (directory / "result.json").write_bytes(serialized(result))
        (directory / "receipt.json").write_bytes(serialized({"result_sha256": digest(serialized(result)), "input_sha256": fingerprint}))
        return result

    @staticmethod
    def _summary(slot, status, query, attempted, records, **extra):
        return {"slot": slot, "status": status, "query": query, "selection": "bounded_keyword_results_authority_label_priority_not_market_heat_rank",
                "attempted": attempted, "returned": len(records) if attempted or status in {"metadata_only", "no_authority_candidate_in_bounded_results", "not_configured", "disabled_by_source_selection"} else None,
                "body_complete_count": sum(bool(r.get("body_complete")) for r in records), "captured_body_count": sum(bool(r.get("body")) for r in records),
                "metric_eligible": False, "coverage_complete": False, **extra}
