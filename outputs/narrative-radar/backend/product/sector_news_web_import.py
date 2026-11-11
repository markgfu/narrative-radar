"""Explicit Codex web evidence import. No network, model or research writes.

Search receipts and source-page text are supplied by the local editor.  This is
an auditable import, never an executable URL fetcher or an Eastmoney adapter.
"""
from datetime import datetime, date, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from backend.product.etf_onboarding import safe_url
from backend.product.news_publication import (english_publication_options, parse_english_publication_display,
    chinese_publication_options, parse_chinese_publication_display)

VERSION = "sector-web-import-v1"
MACHINE_VERSION = "sector-machine-web-import-v1"
GENERIC_MACHINE_VERSION = "sector-machine-web-import-v2"
PROFILE_VERSION = "etf-news-profile-v1"
CONTRACT = "sector-web-publication-review-v1"
MACHINE_CONTRACT = "sector-web-publication-machine-v1"
KIND = "codex_web_search_reviewed_import"
MACHINE_KIND = "deepseek_web_search_machine_import"
SOURCE_KIND = "reviewed_web_source_text"
MACHINE_SOURCE_KIND = "machine_web_source_text"
IDENTITY_STATUS = "source_page_reported_identity_not_independently_verified"
CN = timezone(timedelta(hours=8))
FAILURES = {"page_unavailable", "body_unavailable", "publication_unverified", "access_denied", "date_conflict",
            "rate_limited", "search_unavailable", "unsupported_page", "paywall", "redirect_not_followed"}


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(value.encode("utf8") if isinstance(value, str) else value).hexdigest()


def validate_news_profile(value):
    """Validate a host-frozen ETF binding, not certify its economic content."""
    required = {'schema_version', 'sector_id', 'label', 'etf_tickers', 'theme_terms', 'profile_hash'}
    if (not isinstance(value, dict) or not required <= set(value) or set(value) - required - {'basis'}
            or value.get('schema_version') != PROFILE_VERSION or len(pack(value).encode('utf8')) > 60_000):
        raise ValueError('ETF资讯档案结构或版本不合法')
    text(value.get('label'), 120)
    tickers = value.get('etf_tickers'); terms = value.get('theme_terms')
    if (not isinstance(tickers, list) or len(tickers) != 1 or not isinstance(tickers[0], str)
            or re.fullmatch(r'(?:5\d{5}\.SH|1\d{5}\.SZ)', tickers[0]) is None
            or not isinstance(terms, list) or not 1 <= len(terms) <= 20
            or any(not isinstance(term, str) or not term.strip() or len(term) > 60 for term in terms)
            or len(set(terms)) != len(terms)
            or 'basis' in value and (not isinstance(value['basis'], dict) or len(pack(value['basis']).encode('utf8')) > 50_000)):
        raise ValueError('ETF资讯档案需要单一有效市场代码和有界主题')
    expected = 'semiconductor' if tickers[0] == '159995.SZ' else 'etf-' + tickers[0].lower().replace('.', '-')
    if (value.get('sector_id') != expected or value.get('profile_hash') != digest(pack({k: v for k, v in value.items() if k != 'profile_hash'}))):
        raise ValueError('ETF资讯档案绑定或哈希不一致')
    return json.loads(pack(value))


def profile_binding(value):
    if isinstance(value, dict) and value.get('schema_version') == PROFILE_VERSION:
        checked = validate_news_profile(value)
        return checked['sector_id'], checked['etf_tickers']
    if isinstance(value, dict) and value.get('sector_id') == 'semiconductor' and value.get('etf_tickers') == ['159995.SZ']:
        return 'semiconductor', ['159995.SZ']
    raise ValueError('资讯档案缺少可核对的ETF绑定；旧版仅支持半导体159995.SZ')


def profile_title(value):
    if value.get('schema_version') != PROFILE_VERSION:
        profile_binding(value)
        return '半导体ETF当日资讯'
    checked = validate_news_profile(value); label = checked['label']
    return label + ('当日资讯' if 'ETF' in label.upper() else 'ETF当日资讯')


def text(value, limit, empty=False):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value or not empty and not value.strip():
        raise ValueError("网页取证文字为空或超过限定范围")
    return value


def clock(value):
    try:
        result = datetime.fromisoformat(value) if isinstance(value, str) else None
        if result is None or result.tzinfo is None or result.utcoffset() is None:
            raise ValueError()
        return result
    except ValueError:
        raise ValueError("网页取证时钟必须有明确时区") from None


def day(value):
    try:
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError()
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError("网页取证日期必须为完整年月日") from None


def identity(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(re.escape(prefix) + r"[a-f0-9]{32}", value):
        raise ValueError("网页取证身份不合法")
    return value


def span(value, source, cap):
    if not isinstance(value, dict) or set(value) != {"start", "end"}:
        raise ValueError("网页取证需要原始Unicode连续位置")
    start, end = value["start"], value["end"]
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(source) or end - start > cap:
        raise ValueError("网页取证位置越界")
    return source[start:end]


def parse_publication(display):
    """Parse only an explicit publication display, never a guessed midnight."""
    return parse_chinese_publication_display(display)


def web_publication_valid(doc):
    """Metadata contract; collector.document additionally rechecks source bytes."""
    machine = doc.get("source_kind") == MACHINE_SOURCE_KIND
    if (doc.get("source_kind") not in {SOURCE_KIND, MACHINE_SOURCE_KIND}
            or doc.get("publication_contract") != (MACHINE_CONTRACT if machine else CONTRACT)
            or doc.get("publication_verification_status") != ("page_display_parsed_machine" if machine else "page_display_parsed_reviewed")
            or doc.get("page_search_minute_matches") is not None):
        return False
    evidence = doc.get("publication_evidence")
    if not isinstance(evidence, dict) or evidence.get("kind") != "published":
        return False
    try:
        if evidence.get("timezone") == "Asia/Shanghai":
            published, published_date, precision = parse_publication(evidence.get("display"))
        else:
            published, published_date, precision, source_timezone = parse_english_publication_display(evidence.get("display"))
            if published is None or source_timezone == "unknown" or evidence.get("timezone") != source_timezone:
                return False
        start, end = evidence.get("start"), evidence.get("end")
        return (doc.get("published_at") == published and doc.get("published_date") == published_date
            and doc.get("publication_precision") == precision and type(start) is int and type(end) is int
            and 0 <= start < end and end - start == len(evidence["display"])
            and isinstance(doc.get("raw_sha256"), str) and re.fullmatch(r"[a-f0-9]{64}", doc["raw_sha256"]) is not None
            and evidence.get("raw_page_sha256") == doc["raw_sha256"])
    except (ValueError, TypeError):
        return False


def checked_publication_day(doc):
    if doc.get("source_kind") in {SOURCE_KIND, MACHINE_SOURCE_KIND}:
        return doc.get("published_date") if web_publication_valid(doc) else None
    if doc.get("page_search_minute_matches") is not True or not doc.get("published_at"):
        return None
    try:
        return clock(doc["published_at"]).astimezone(CN).date().isoformat()
    except ValueError:
        return None


def normalize_page(page, manifest_day, search_ids, machine=False):
    required = {"id", "url", "title", "publisher_reported", "captured_at", "raw_page_text", "raw_page_sha256",
                "body", "body_span", "publication", "search_ids", "review_reason"}
    optional_category = "machine_category" if machine else "reviewed_category"
    if (not isinstance(page, dict) or not required <= set(page) or set(page) - required - {optional_category}
            or not re.fullmatch(r"page-[a-zA-Z0-9_-]{1,50}", str(page.get("id", "")))):
        raise ValueError("网页页面回执字段或身份不合法")
    if optional_category in page and page[optional_category] not in {"policy", "industry", "company", "other"}:
        raise ValueError("网页编辑分类不在固定目录中")
    url = safe_url(page["url"])
    if url is None:
        raise ValueError("网页页面需要安全公开来源链接")
    title, publisher = text(page["title"], 500), text(page["publisher_reported"], 120)
    text(page["review_reason"], 2000)
    captured = clock(page["captured_at"]).isoformat()
    raw = text(page["raw_page_text"], 500_000, empty=True)
    if digest(raw) != page["raw_page_sha256"]:
        raise ValueError("网页原始页面哈希核验失败")
    body = text(page["body"], 100_000, empty=True)
    if body:
        if span(page["body_span"], raw, 100_000) != body:
            raise ValueError("网页正文必须是保存页面中的连续原文")
    elif page["body_span"] is not None:
        raise ValueError("无正文的候选不能附带正文位置")
    references = page["search_ids"]
    if (not isinstance(references, list) or len(references) > 40 or len(set(references)) != len(references)
            or any(not isinstance(ref, str) or ref not in search_ids for ref in references)):
        raise ValueError("网页搜索回执引用不存在或重复")
    published, published_date, precision, evidence = None, None, "unknown", None
    publication = page["publication"]
    if publication is not None:
        if (not isinstance(publication, dict) or set(publication) != {"kind", "display", "start", "end", "timezone"}
                or publication["kind"] != "published"
                or span({key: publication[key] for key in ("start", "end")}, raw, 80) != publication["display"]):
            raise ValueError("网页发布日期必须绑定页面中的发布字段原文，不能使用编辑日期")
        if publication["timezone"] == "Asia/Shanghai":
            published, published_date, precision = parse_publication(publication["display"])
            # Only the newly supported escaped-display path adds a label gate.
            # Saved unescaped machine manifests predate that proof contract and
            # must remain readable without rewriting their immutable evidence.
            # New online selection independently requires an explicit field.
            escaped_display = bool(re.search(r"\\[-/:]", publication["display"]))
            if machine and escaped_display and not any(option["publication"] == publication and option["eligible"]
                                                       for option in chinese_publication_options(raw, published_date)):
                raise ValueError("机器导入中文发布日期必须有相邻发布字段和一致的原文位置")
        else:
            published, published_date, precision, source_timezone = parse_english_publication_display(publication["display"])
            if (published is None or source_timezone == "unknown" or publication["timezone"] != source_timezone
                    or not any(option["publication"] == publication and option["eligible"]
                               for option in english_publication_options(raw, published_date))):
                raise ValueError("英文发布日期必须有相邻发布字段、明确时区和一致的原文位置")
        evidence = {**publication, "raw_page_sha256": page["raw_page_sha256"]}
    gaps = ["fulltext_completeness_unverified"] if body else ["missing_body"]
    if publication is None:
        gaps.append("publication_time_unverified_or_missing")
    scope = "unknown" if published_date is None else "in_window" if published_date == manifest_day else "outside_window"
    if scope == "outside_window":
        gaps.append("outside_observation_window_retained")
    gaps.append("source_identity_not_independently_verified")
    body_hash = digest(body)
    value = {"document_id": "sector-doc-" + digest(pack([url, body_hash]))[:32],
        "article_id": "sector-article-" + digest(pack([url]))[:24], "source_identity": url,
        "title": title, "url": url, "resolved_url": url, "publisher_reported": publisher,
        "page_publisher_reported": publisher, "original_publisher": None, "publisher_verified": False,
        "publisher_verification_scope": "source_page_reported_identity_not_independently_verified",
        "source_identity_status": IDENTITY_STATUS, "reported_publisher_consistent": None,
        "source_kind": MACHINE_SOURCE_KIND if machine else SOURCE_KIND, "body": body, "body_hash": body_hash, "body_char_count": len(body),
        "body_status": "captured_text_completeness_unverified" if body else "missing", "body_complete": False,
        "quote_eligible": False, "body_fetch_status": "explicit_local_evidence_import_no_program_fetch",
        "search_excerpt": None, "published_at": published, "published_at_reported": None,
        "published_date": published_date, "publication_precision": precision,
        "publication_basis": "explicit_source_page_publication_display" if publication else "publication_not_verified",
        "page_publication_display": publication["display"] if publication else None,
        "page_search_minute_matches": None, "publication_contract": MACHINE_CONTRACT if machine else CONTRACT,
        "publication_verification_status": ("page_display_parsed_machine" if machine else "page_display_parsed_reviewed") if publication else "unverified",
        "publication_evidence": evidence, "body_evidence": {**(page["body_span"] or {}), "raw_page_sha256": page["raw_page_sha256"]},
        "edited_at": None, "captured_at": captured, "available_at": captured, "window_status": scope,
        "raw_sha256": page["raw_page_sha256"], "search_raw_sha256": None,
        "web_page_id": page["id"], "body_scope": "saved_source_page_text_completeness_unverified",
        "hits": [{"task_id": page["id"], "source_id": "web:" + urlsplit(url).hostname,
            "publisher": publisher, "query": ref, "search_id": ref, "publisher_reported": publisher,
            "origin": "deepseek_web_search_machine_import" if machine else "codex_native_web_search_reviewed_import"} for ref in references],
        "gaps": gaps, "research_denominator_eligible": False, "metric_eligible": False,
        "narrative_accepted": False, "etf_exposure_verified": False}
    if optional_category in page:
        value[optional_category] = page[optional_category]
    return value


def verify_saved_document(collector, run, doc):
    """Reload the immutable import receipt; never trust a loose gate boolean."""
    inherited = doc.get("inherited_from")
    if inherited and inherited.get("run_id") != run["run_id"]:
        original = collector.document(inherited["run_id"], inherited["document_id"])
        ignored = {"body", "hits", "inherited_from", "window_status", "inherited_original_window_status", "carried_from_run_id"}
        if original.get("body_hash") != inherited.get("body_hash") or any(
                doc.get(key) != value for key, value in original.items() if key not in ignored):
            raise ValueError("继承网页材料与原运行不一致")
        return
    receipt = run.get("web_import")
    if not isinstance(receipt, dict) or run.get("collection_kind") not in {KIND, MACHINE_KIND}:
        raise ValueError("网页正文缺少独立导入回执")
    path = collector.private / run["run_id"] / "web-import" / "manifest.json"
    raw = path.read_bytes()
    if len(raw) > 24_000_000 or digest(raw) != receipt.get("manifest_sha256"):
        raise ValueError("网页导入原始回执哈希核验失败")
    manifest = json.loads(raw)
    page = next((page for page in manifest["pages"] if page["id"] == doc.get("web_page_id")), None)
    if page is None:
        raise ValueError("网页正文没有对应页面回执")
    generic = manifest.get('schema_version') == GENERIC_MACHINE_VERSION
    if generic:
        profile = validate_news_profile(manifest.get('profile'))
        if run.get('profile') != profile or run['profile']['sector_id'] != manifest.get('sector_id'):
            raise ValueError('网页保存运行与冻结ETF档案不一致')
    expected = normalize_page(page, manifest["day"], {row["id"] for row in manifest["searches"]}, manifest["schema_version"] in {MACHINE_VERSION, GENERIC_MACHINE_VERSION})
    for key, value in expected.items():
        if key in {"body", "hits"}:
            continue
        if doc.get(key) != value:
            raise ValueError("网页正文、来源或发布证据与冻结回执不一致")
    if doc.get("body_hash") != expected["body_hash"]:
        raise ValueError("网页正文哈希与页面原文不一致")


class SectorNewsWebImport:
    def __init__(self, root, collector):
        self.root = Path(root).resolve()
        self.collector = collector

    def import_manifest(self, manifest):
        required = {"schema_version", "sector_id", "day", "created_at", "review_reason",
                    "carry_forward_run_ids", "searches", "pages", "failures"}
        generic = isinstance(manifest, dict) and manifest.get('schema_version') == GENERIC_MACHINE_VERSION
        if (not isinstance(manifest, dict) or set(manifest) != required | ({'profile'} if generic else set())
                or manifest["schema_version"] not in {VERSION, MACHINE_VERSION, GENERIC_MACHINE_VERSION}
                or not generic and manifest["sector_id"] != "semiconductor"):
            raise ValueError("网页导入清单版本或板块不合法")
        profile = validate_news_profile(manifest.get('profile')) if generic else None
        if generic and manifest['sector_id'] != profile['sector_id']:
            raise ValueError('网页导入板块与ETF档案不一致')
        binding = profile_binding(profile) if generic else ('semiconductor', ['159995.SZ'])
        raw = pack(manifest)
        machine = manifest["schema_version"] in {MACHINE_VERSION, GENERIC_MACHINE_VERSION}
        if len(raw.encode("utf8")) > 24_000_000:
            raise ValueError("网页导入清单超过24MB")
        manifest_day = day(manifest["day"])
        created = clock(manifest["created_at"]).isoformat()
        text(manifest["review_reason"], 2000)
        searches, pages, failures, carry = (manifest[key] for key in ("searches", "pages", "failures", "carry_forward_run_ids"))
        if (not isinstance(searches, list) or len(searches) > 40 or not isinstance(pages, list) or len(pages) > 40
                or not isinstance(failures, list) or len(failures) > 100 or not isinstance(carry, list) or len(carry) > 5
                or any(not isinstance(value, str) for value in carry) or len(set(carry)) != len(carry)):
            raise ValueError("网页导入页数、搜索或继承数量超过限制")
        search_ids = set()
        for search in searches:
            if (not isinstance(search, dict) or set(search) != {"id", "query", "searched_at", "raw_receipt_text", "raw_receipt_sha256"}
                    or not re.fullmatch(r"search-[a-zA-Z0-9_-]{1,50}", str(search.get("id", ""))) or search["id"] in search_ids):
                raise ValueError("网页搜索回执字段或身份不合法")
            search_ids.add(search["id"])
            text(search["query"], 1000); clock(search["searched_at"])
            if digest(text(search["raw_receipt_text"], 1_000_000, empty=True)) != search["raw_receipt_sha256"]:
                raise ValueError("网页搜索原始回执哈希不一致")
        for failure in failures:
            if (not isinstance(failure, dict) or set(failure) != {"url", "code", "search_ids"}
                    or safe_url(failure["url"]) is None or failure["code"] not in FAILURES
                    or not isinstance(failure["search_ids"], list)
                    or any(ref not in search_ids for ref in failure["search_ids"])):
                raise ValueError("网页失败回执不合法")
        documents, inherited_hashes, page_ids = {}, [], set()
        # Copy old immutable documents, including unsuccessful candidates.  Their
        # legacy publication gates stay unchanged and they never become web text.
        for run_id in carry:
            identity(run_id, "sector-run-")
            view = self.collector.view(run_id)
            if (view["run"]["status"] not in {"completed", "partial", "failed", "interrupted"}
                    or profile_binding(view['run']['profile']) != binding):
                raise ValueError("只能继承同一ETF板块的已结束运行")
            for summary in view["documents"]:
                doc = self.collector.document(run_id, summary["document_id"])
                doc["inherited_from"] = doc.get("inherited_from") or {"run_id": run_id, "document_id": doc["document_id"], "body_hash": doc["body_hash"]}
                if machine or doc.get("source_kind") in {SOURCE_KIND, MACHINE_SOURCE_KIND}:
                    doc["carried_from_run_id"] = run_id
                doc["inherited_original_window_status"] = doc.get("window_status")
                inherited_day = checked_publication_day(doc)
                doc["window_status"] = "unknown" if inherited_day is None else "in_window" if inherited_day == manifest_day else "outside_window"
                doc["hits"].append({"task_id": "carry-" + run_id[-8:], "source_id": "inherited_saved_run",
                    "query": "explicit_carry_forward", "origin": "inherited", **doc["inherited_from"]})
                inherited_hashes.append(digest(pack(doc)))
                if doc["document_id"] in documents:
                    documents[doc["document_id"]]["hits"].extend(hit for hit in doc["hits"] if hit not in documents[doc["document_id"]]["hits"])
                else:
                    documents[doc["document_id"]] = doc
        for page in pages:
            doc = normalize_page(page, manifest_day, search_ids, machine)
            if page["id"] in page_ids:
                raise ValueError("网页页面身份重复")
            page_ids.add(page["id"])
            if doc["document_id"] in documents:
                documents[doc["document_id"]]["hits"].extend(hit for hit in doc["hits"] if hit not in documents[doc["document_id"]]["hits"])
            else:
                documents[doc["document_id"]] = doc
        fingerprint = digest(pack({"manifest_sha256": digest(raw), "inherited_hashes": inherited_hashes}))
        run_id, plan_id = "sector-run-" + fingerprint[:32], "sector-plan-" + fingerprint[32:]
        profile = profile if generic else {"sector_id": "semiconductor", "label": "半导体", "profile_version": "web-import-v1", "etf_tickers": ["159995.SZ"], "research_denominator_eligible": False}
        limits = {"manual_only": True, "program_network_requests": 0, "max_body_requests": 0, "max_import_pages": 40,
                  "research_denominator_eligible": False, "coverage_complete": False}
        plan = {"schema_version": "sector-web-import-plan-v2" if generic else "sector-web-import-plan-v1", "plan_id": plan_id, "profile": profile,
            "day": manifest_day, "limits": limits, "manifest_sha256": digest(raw), "carry_forward_run_ids": carry,
            "inherited_document_hashes": inherited_hashes}
        run = {"run_id": run_id, "plan_id": plan_id, "plan_hash": digest(pack(plan)), "import_id": None,
            "profile": profile, "window": {"timezone": "Asia/Shanghai", "day": manifest_day, "start": None, "cutoff": created},
            "status": "partial" if failures or any(not doc["body"] or not doc.get("published_at") and not web_publication_valid(doc) for doc in documents.values()) else "completed",
            "started_at": created, "finished_at": created, "failure_code": None, "manual_review_required": False,
            "body_requests": 0, "limits": limits, "model_calls": 0, "narratives_created": 0,
            "research_denominator_eligible": False, "collection_kind": MACHINE_KIND if machine else KIND, "plan": plan,
            "web_import": {"manifest_sha256": digest(raw), "page_count": len(pages), "search_count": len(searches),
                "failure_count": len(failures), "carry_forward_run_ids": carry, "inherited_document_count": len(inherited_hashes),
                "program_network_requests": 0, "all_returned_search_receipts_preserved": True}}
        target = self.collector.private / run_id / "web-import" / "manifest.json"
        with self.collector.lock, self.collector.db() as db:
            existing = db.execute("SELECT * FROM sector_runs WHERE run_id=?", (run_id,)).fetchone()
            if existing:
                saved = self.collector._read(existing)
                if saved.get("web_import") != run["web_import"] or not target.is_file() or digest(target.read_bytes()) != digest(raw):
                    raise ValueError("同一网页导入身份的原始回执已经变化")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists() and target.read_text(encoding="utf8") != raw:
                    raise ValueError("网页导入原始回执路径已有不同内容")
                target.write_text(raw, encoding="utf8")
                payload = pack(run)
                db.execute("INSERT INTO sector_runs VALUES(?,?,?,?)", (run_id, plan_id, payload, digest(payload)))
                self.collector._persist_documents(db, run_id, documents)
                tasks = [{"task_id": search["id"], "source_id": "deepseek_web_search" if machine else "codex_native_web_search", "source_label": "DeepSeek网页搜索" if machine else "Codex网页搜索",
                    "publisher": None, "query": search["query"], "status": "completed", "failure_codes": [],
                    "observation_codes": [], "request_count": 0, "provider_rows": None,
                    "candidate_count": sum(search["id"] in page["search_ids"] for page in pages), "captured_text_count": None,
                    "dated_count": None, "in_window_count": None} for search in searches]
                tasks.extend({"task_id": f"web-failure-{index:03d}", "source_id": "web_page", "source_label": urlsplit(failure["url"]).hostname,
                    "query": failure["url"], "status": "failed", "failure_codes": [failure["code"]],
                    "observation_codes": [], "request_count": 0} for index, failure in enumerate(failures))
                for task in tasks:
                    payload = pack(task)
                    db.execute("INSERT INTO sector_tasks VALUES(?,?,?,?)", (run_id, task["task_id"], payload, digest(payload)))
                event = pack({"kind": "explicit_deepseek_machine_evidence_import" if machine else "explicit_codex_web_evidence_import", "at": created, "manifest_sha256": digest(raw), "plan_hash": run["plan_hash"]})
                db.execute("INSERT INTO sector_events(run_id,payload,payload_hash) VALUES(?,?,?)", (run_id, event, digest(event)))
        from backend.product.news_materials import sync_saved
        result = self.collector.view(run_id)
        shared = sync_saved(self.collector)
        return {**result, 'shared_materials': shared} if shared is not None else result
