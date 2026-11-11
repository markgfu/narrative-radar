"""Read-only, identity-bound repaired sample and explicitly manual daily intake.

This adapter never inserts the repaired retrospective point into a daily series.
Only a deliberate start invokes the bounded collector; view/document/job are local.
"""
from collections import Counter
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import threading
from uuid import uuid4

from backend.collection import ai_labor_daily as daily
from backend.collection.ai_labor_expanded import read_saved as parent_saved
from backend.collection.ai_labor_repair import read_saved as repair_saved
from backend.collection.ai_labor_probe import CN, now
from backend.collection.news_transport_v03 import approved_url
from backend.product.ai_labor_daily_review import AILaborDailyReview


WATCH_ID = "topic-1e09ffafc0fe4b71b98fda9b"
# Original immutable tracking definition revision 2 used by the frozen casebook.
# ETF associations and display titles may later change without changing this claim.
FROZEN_DEFINITION = {
    "title": "AI会替代人类工作（观察假说）",
    "proposition": "人工智能的使用将替代部分人类岗位；需要核对适用行业、任务、条件和时间范围。",
    "cause": "人工智能被企业采用", "effect": "部分人类工作或岗位被替代",
    "term_groups": [["人工智能", "AI", "artificial intelligence", "Claude"],
                    ["替代工作", "就业", "失业", "岗位", "员工", "人员", "裁员", "jobs", "employment", "employees", "headcount", "labor"]],
}
DEFINITION_FIELDS = ("proposition", "cause", "effect", "term_groups")
ARTIFACTS = "artifacts/research-20261015-ai-work-repair-v03"
PINNED = {
    "baseline_point_v03.json": "7aacd1aab7a2ca9d382518e8ef1809a182022cf1eb523f78b126b21d3273540f",
    "reference_review_v03_final.json": "9bf705d4d5c9a4320e499398a18f5bd9774be82a1c118655141e4eb428038084",
}
MEMBERSHIP_ZH = {"target_discussion": "目标叙事讨论", "adjacent_only": "相关但未表达目标叙事", "NONE": "观察域外"}
JOB_RE = re.compile(r"ai-labor-job-[a-f0-9]{24}")


class AILaborRuntimeError(ValueError):
    """Safe configuration failure, before any job, day claim or source request."""


def _runtime_preflight():
    # Use the collector's real search/body parser on memory-only fixture content.
    # Importing bs4 alone would miss an unavailable html.parser/CSS selector stack.
    try:
        from backend.collection.news import clean_search
        from backend.collection.ai_labor_probe import parse_body
        sample = ('<title>解析检查</title><h1>解析检查</h1>'
                  '<span class="time">2026年10月15日 21:00</span>'
                  '<div id="ContentBody"><p>解析检查</p><script>忽略</script></div>')
        body = parse_body(sample.encode("utf8"), ["2026-10-15T21:00:00+08:00"],
                          captured_at="2026-10-15T21:01:00+08:00")
        if clean_search("<b>解析检查</b>") != "解析检查" or body["body_text"] != "解析检查":
            raise ValueError("Parser smoke check failed")
    except Exception as exc:
        raise AILaborRuntimeError(
            "采集运行环境配置不完整：请在工作台使用的Python环境安装beautifulsoup4及其依赖后重试。本次0请求，未创建任务，也未占用当天采集名额。"
        ) from exc


def _spans(value):
    if isinstance(value, dict):
        text = value.get("text", value.get("quote"))
        if isinstance(text, str) and type(value.get("start")) is int and type(value.get("end")) is int:
            yield value, text
        for child in value.values():
            yield from _spans(child)
    elif isinstance(value, list):
        for child in value:
            yield from _spans(child)


def _select(value, fields):
    return {key: deepcopy(value[key]) for key in fields if key in value}


def _iso(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("保存时间缺少时区，基线不可读取")
    return parsed


class AILaborBaseline:
    def __init__(self, root, tracking, *, clock=None, collector=None):
        self.root, self.tracking = Path(root), tracking
        self.clock, self.collector = clock or now, collector or daily.collect
        self.jobs, self.lock = {}, threading.RLock()
        self.job_directory = self.root / daily.BASE / "product-jobs"
        self.daily_review = AILaborDailyReview(self.root, self._watch, self._definition_scope, clock=self.clock)

    def _watch(self, identifier):
        if identifier != WATCH_ID:
            raise ValueError("该修订基线仅属于冻结的AI工作替代观察")
        watch = self.tracking.get_watch(identifier)
        if not watch or watch.get("id") != WATCH_ID:
            raise ValueError("对应叙事观察已不存在，请保留现有页面")
        return watch

    def _read_pinned(self, name):
        raw = (self.root / ARTIFACTS / name).read_bytes()
        if sha256(raw).hexdigest() != PINNED[name]:
            raise ValueError("修订基线原件校验失败，请保留原始材料并检查文件")
        return json.loads(raw)

    @staticmethod
    def _definition_scope(watch):
        differences = [key for key in DEFINITION_FIELDS if watch.get(key) != FROZEN_DEFINITION[key]]
        return {
            "bound_definition_revision": 2, "current_definition_revision": watch.get("revision"),
            "frozen_definition": deepcopy(FROZEN_DEFINITION), "compared_fields": list(DEFINITION_FIELDS),
            "current_matches": not differences, "changed_fields": differences,
            "status": "matches_frozen_claim" if not differences else "historical_baseline_definition_changed",
            "note": "基线绑定第2版冻结命题。ETF关联、显示标题和备注可调整；核心命题或词组变化后，旧基线仅供历史查阅，需另建测量版本后继续采集。",
        }

    def _load(self):
        point = self._read_pinned("baseline_point_v03.json")
        review = self._read_pinned("reference_review_v03_final.json")
        parent = parent_saved(self.root, point["original_sample_run"])
        repair = repair_saved(self.root, point["repair_run"])
        if (review["candidate_parent_run"] != parent["run_id"] or review["repair_run"] != repair["run_id"] or
                review["released_at"] != point["released_at"] or
                review["measurement_version"] != point["measurement_version"]):
            raise ValueError("基线、复核版本与采集身份不一致")
        originals = {d["id"]: deepcopy(d) for d in parent["documents"] if "reference" in d["pool_memberships"]}
        labels = {r["id"]: r for r in review["records"]}
        if len(labels) != 66 or len(review["records"]) != 66 or set(labels) != set(originals):
            raise ValueError("观察池必须保持66个原始供应商记录ID")
        repaired = set()
        for item in repair["documents"]:
            identifier = item["id"]
            if identifier not in originals or originals[identifier]["body_text"] or identifier in repaired:
                raise ValueError("补文与原候选身份不一致")
            if not (item["source_article_code"] == item["destination_article_code"] == identifier.removeprefix("em:")):
                raise ValueError("补文文章身份不一致")
            if _iso(item["available_at"]) <= _iso(parent["completed_at"]):
                raise ValueError("补文可用时间不能回填到原批次")
            originals[identifier].update(item)
            originals[identifier]["url"] = item["final_url"]
            repaired.add(identifier)
        if len(repaired) != 10:
            raise ValueError("原始补文数量不一致")
        docs = []
        for identifier, label in sorted(labels.items(), key=lambda pair: pair[1]["review_key"]):
            item, quotes, seen = originals[identifier], [], set()
            body = item["body_text"]
            if (not body or sha256(body.encode("utf8")).hexdigest() != item["body_hash"] or
                    label["body_hash"] != item["body_hash"] or label["full_saved_text_read"] is not True or
                    item["body_complete"] is not False or item["publication_precision"] != "minute" or
                    item.get("publication_time_conflict") or item["page_publication_chronology"]["future_minute_conflict"] or
                    item.get("canonical_identity_conflict") or
                    label["membership"] not in MEMBERSHIP_ZH or type(label["domain_eligible"]) is not bool or
                    (label["membership"] == "target_discussion" and not label["domain_eligible"])):
                raise ValueError("正文、日期或复核身份不一致")
            if _iso(item["available_at"]) > _iso(point["feature_available_at"]):
                raise ValueError("正文可用时间晚于基线释放时间")
            for span, text in _spans(label):
                start, end = span["start"], span["end"]
                if (not 0 <= start < end <= len(body) or body[start:end] != text or
                        span.get("body_hash", item["body_hash"]) != item["body_hash"]):
                    raise ValueError("原文引用位置或正文指纹不一致")
                key = start, end, text
                if key not in seen:
                    quotes.append({"text": text, "start": start, "end": end, "body_hash": item["body_hash"]})
                    seen.add(key)
            if not quotes:
                raise ValueError("缺少可以定位到正文的复核引用")
            url = approved_url(item["url"])
            if not url:
                raise ValueError("原文来源链接不可验证")
            metadata = {
                "id": identifier, "review_key": label["review_key"], "title": item["title"],
                "source_name": item["publisher_reported"], "source_aggregator": "东方财富新闻检索",
                "publisher_verified": False, "url": url, "published_at": item["page_publication_minute"],
                "provider_publication_times": item["provider_publication_times"], "publication_precision": "minute",
                "edited_at": None, "edit_time_status": "unknown_not_inferred", "captured_at": item["captured_at"],
                "available_at": item["available_at"], "review_released_at": point["released_at"],
                "body_hash": item["body_hash"], "body_chars": len(body), "body_complete": False,
                "domain_eligible": label["domain_eligible"], "membership": label["membership"],
                "membership_zh": MEMBERSHIP_ZH[label["membership"]],
                "reason": label.get("reason", label.get("reason_zh", label.get("review_decision", ""))),
                "quotes": quotes, "repaired": identifier in repaired,
            }
            docs.append((metadata, body, label))
        counts = Counter(meta["membership"] for meta, _, _ in docs)
        N = sum(meta["domain_eligible"] for meta, _, _ in docs)
        T = counts["target_discussion"]
        if ((N, T, counts["adjacent_only"], counts["NONE"]) != (24, 11, 13, 42) or
                point["domain_eligible_N"] != N or point["target_discussion_T"] != T or
                point["value"] != T / N or point["new_daily_v03_point"] is not False or
                point["draw_continuous_curve"] is not False):
            raise ValueError("基线分子分母或时间序列口径不一致")
        return point, docs, parent, repair

    def _coverage(self, point, docs, parent, repair):
        rows = [r for r in parent["search_rows"] if r["pool_id"] == "reference"]
        pages = [p for p in parent["search_pages"] if p["pool_id"] == "reference"]
        if len(rows) != 80 or len(pages) != 8:
            raise ValueError("固定参考检索前缀覆盖不一致")
        spans = {}
        for keyword in point["reference_queries"]:
            selected = [r for r in rows if r["keyword"] == keyword]
            times = [r["provider_publication_at"] for r in selected if r["provider_publication_at"]]
            spans[keyword] = {"candidate_rows": len(selected), "oldest_reported_publication": min(times) if times else None,
                              "newest_reported_publication": max(times) if times else None}
        return {
            "candidate_rows": len(rows), "unique_documents": len(docs), "body_captured": len(docs),
            "original_body_captured": sum(bool(d["body_text"]) for d in parent["documents"] if "reference" in d["pool_memberships"]),
            "collector_count": 1, "reported_publisher_labels": len({r["publisher_reported"] for r in rows if r["publisher_reported"]}),
            "denominator": 24, "numerator": 11, "adjacent": 13, "domain_out": 42, "missing_body": 0,
            "unknown_domain": 0, "unknown_target_membership": 0,
            "prefix_search_complete": parent["coverage"]["pools"]["reference"]["prefix_search_complete"],
            "provider_date_order_verified": parent["coverage"]["pools"]["reference"]["provider_date_order_verified"],
            "search_pages": [_select(p, ("keyword", "page", "page_size", "row_count", "status", "captured_at", "sort")) for p in pages],
            "query_age_spans": spans,
            "publisher_label_counts": dict(Counter(r["publisher_reported"] or "未标注" for r in rows)),
            "document_publisher_label_counts": dict(Counter(m["source_name"] or "未标注" for m, _, _ in docs)),
            "repair": {"targets": 10, "captured": len(repair["documents"]), "requests": len(repair["requests"]),
                       "started_at": repair["started_at"], "completed_at": repair["completed_at"],
                       "request_statuses": dict(Counter(str(r["http_status"]) for r in repair["requests"]))},
            "limitations": [
                "分子11篇为表达目标叙事的讨论，包含反驳、附条件讨论、任务替代和招聘需求变化；不等于支持率或实际裁员率。",
                "分母24篇为固定候选中AI—劳动相关的已存文字；42篇域外材料保留但不计入分母。",
                "按原始供应商记录ID去重计数，同文、近同文及同事件报道仍可能分别计数，不代表独立事件或媒体认可。",
                "四组中性词各取按时间排序的前两页；不是全天全部新闻，也不是市场总体关注率。定向检索、社交和RSS补充不加入分母。",
                "正文指已保存文字；图片忽略，原站全文完整性与编辑历史未认证。日期按页面分钟保存，编辑时间未知。",
                "这是原批次事后补文修订，特征可用时间为复核释放时间；不作为新日级点，不回填原采集时间。",
                "当前没有经过复核的日级观测，不能判断增长、衰弱、ETF相关性或预测；研究标签尚非独立人工金标准。",
            ],
        }

    @staticmethod
    def _summary(result):
        value = daily.public_summary(result)
        return {
            **_select(value, ("run_id", "panel_id", "contract_sha256", "timing", "started_at", "completed_at", "status",
                              "same_day_receipt_reused", "eligible_daily_point", "label_release_at", "feature_available_at",
                              "baseline_status", "metrics", "time_unit", "counts", "coverage", "new_network_requests",
                              "model_calls", "production_writes", "schedule_created")),
            "target_date": value["timing"]["target_date"], "request_count": value["counts"]["requests"],
            "search_pages": [_select(p, ("keyword", "page", "page_size", "row_count", "status", "captured_at", "sort")) for p in value["search_pages"]],
            "requests": [_select(r, ("sequence", "operation", "http_status", "status", "requested_at", "captured_at")) for r in result["requests"]],
        }

    def _daily(self):
        today = _iso(self.clock()).astimezone(CN).date().isoformat()
        contract = daily.load_contract(self.root)
        preview = daily.preview(self.root, today, clock=self.clock)
        with self.lock:
            active = next((deepcopy(j) for j in self.jobs.values() if j["status"] == "running"), None)
            active_runs = {j.get("run_id") for j in self.jobs.values() if j["status"] == "running"}
        runs, errors = [], []
        directory = self.root / daily.BASE
        for claim_path in sorted((directory / "days").glob("*.json"))[-366:]:
            try:
                claim = json.loads(claim_path.read_text(encoding="utf8"))
                if claim["contract_sha256"] != daily.CONTRACT_SHA256:
                    raise ValueError("ContractMismatch")
                if claim["run_id"] in active_runs:
                    continue
                result = daily.read_saved(self.root, claim["run_id"])
                if (result["timing"]["target_date"] != claim["target_date"] or
                        result["timing"]["attempt_class"] != claim["attempt_class"]):
                    raise ValueError("SlotIdentityMismatch")
                runs.append(self._summary(result))
            except Exception:
                errors.append({"receipt": claim_path.name, "status": "integrity_check_failed",
                               "message": "该日采集记录未通过完整性核验，保留原件，不当作空样本或允许重采。"})
        for path in sorted((directory / "timing_rejections").glob("*.json"))[-100:]:
            try:
                rejection = json.loads(path.read_text(encoding="utf8"))
                if (rejection["status"] != "timing_not_in_window" or rejection["counts"]["requests"] != 0 or
                        rejection["contract_sha256"] != daily.CONTRACT_SHA256):
                    raise ValueError("InvalidRejection")
                runs.append({**_select(rejection, ("run_id", "status", "timing", "started_at", "completed_at", "counts", "coverage")),
                             "target_date": rejection["timing"]["target_date"], "request_count": 0,
                             "new_network_requests": 0, "eligible_daily_point": False, "daily_slot_reserved": False})
            except Exception:
                errors.append({"receipt": path.name, "status": "integrity_check_failed", "message": "非窗口操作回执无法核验，请检查原件。"})
        series = self.daily_review.series(WATCH_ID, runs)
        errors.extend(series.pop("review_errors"))
        return {
            "point_count": 0, "points": [], "draw_continuous_line": False, "window": "21:00–21:30", "timezone": "Asia/Shanghai",
            "today": today, "preview": {**_select(preview, ("timing", "same_day_class_receipt_exists", "refusal_hold_present", "request_bounds", "network_requests")),
                                        "can_start": bool(preview["timing"]["actual_start_in_operational_window"] or preview["same_day_class_receipt_exists"])},
            "contract": {"panel_id": contract["panel_id"], "contract_sha256": daily.CONTRACT_SHA256,
                         "keywords": list(daily.KEYWORDS), "pages": [1, 2], "page_size": 10, "sort": "time"},
            "runs": sorted(runs, key=lambda r: r.get("started_at") or "", reverse=True), "history_errors": errors,
            "active_job": active, "manual_only": True, "schedule_created": False,
            "review_required": True, "label_release_required": True,
            **series,
            "note": "每个目标日期只保留首次日级尝试；失败和中断也占该日记录。非窗口操作0请求且不占日级名额。采完需复核正文、时间和标签才可成为日级点。",
        }

    def view(self, id):
        watch = self._watch(id)
        point, docs, parent, repair = self._load()
        scope = self._definition_scope(watch)
        daily_state = self._daily()
        daily_state["collection_blocked_by_definition"] = not scope["current_matches"]
        daily_state["preview"]["can_start"] = daily_state["preview"]["can_start"] and scope["current_matches"]
        from backend.product.metric_evidence import MetricEvidence, LEGACY
        method = MetricEvidence(self.root, clock=self.clock).assessment()
        return {"watch_id": id, "metric_evidence": method, "literature_gate": method,
                "legacy_release": deepcopy(LEGACY), "baseline": {**point, "title_zh": "AI会替代人类工作"},
                "definition_scope": scope, "coverage": self._coverage(point, docs, parent, repair),
                "documents": [m for m, _, _ in docs], "daily": daily_state}

    def document(self, id, document_id):
        self._watch(id)
        _, docs, _, _ = self._load()
        selected = next((d for d in docs if d[0]["id"] == document_id), None)
        if selected is None:
            raise ValueError("该原文不在本条叙事的66个冻结候选中")
        metadata, body, label = selected
        review = _select(label, ("membership", "domain_eligible", "claims", "subclaims", "author_stance_parent", "author_position_overview", "reason", "reason_zh"))
        return {"watch_id": id, "document": {**metadata, "body": body, "review": review}}

    def _persist_job(self, job):
        self.job_directory.mkdir(parents=True, exist_ok=True)
        target = self.job_directory / (job["id"] + ".json")
        temporary = self.job_directory / (job["id"] + "." + uuid4().hex + ".tmp")
        temporary.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf8")
        temporary.replace(target)

    def start(self, id, target_date):
        watch = self._watch(id)
        if not self._definition_scope(watch)["current_matches"]:
            raise ValueError("当前叙事定义已变化；旧基线仅供历史查阅，请另建测量版本后继续采集")
        daily.preview(self.root, target_date, clock=self.clock)  # validate without requests
        with self.lock:
            current = next((j for j in self.jobs.values() if j["status"] == "running"), None)
            if current:
                return {"job": deepcopy(current)}
            _runtime_preflight()
            identifier = "ai-labor-job-" + uuid4().hex[:24]
            run_id = "ai-labor-daily-" + target_date.replace("-", "") + "-" + uuid4().hex[:10]
            job = {"id": identifier, "watch_id": id, "target_date": target_date, "status": "running", "run_id": run_id,
                   "started_at": self.clock(), "completed_at": None, "result": None, "error": None,
                   "runtime_pid": os.getpid()}
            self._persist_job(job)
            self.jobs[identifier] = job

        def work():
            try:
                result = self.collector(self.root, target_date, clock=self.clock, run_id=run_id)
                summary = self._summary(result)
                update = {"status": "completed", "completed_at": self.clock(), "result": summary}
            except Exception as exc:
                update = {"status": "failed", "completed_at": self.clock(),
                          "error": {"type": type(exc).__name__, "message": "采集或原件核验未完成；已保留记录，请先核对覆盖情况，同日记录不会自动重采。"}}
            with self.lock:
                self.jobs[identifier].update(update)
                self._persist_job(self.jobs[identifier])

        threading.Thread(target=work, daemon=True, name=identifier).start()
        return {"job": deepcopy(job)}

    def job(self, id, job_id):
        self._watch(id)
        if not isinstance(job_id, str) or not JOB_RE.fullmatch(job_id):
            raise ValueError("采集任务编号无效")
        with self.lock:
            job = deepcopy(self.jobs.get(job_id))
        if job is None:
            job = json.loads((self.job_directory / (job_id + ".json")).read_text(encoding="utf8"))
            if job.get("status") == "running":
                job["recovery_state"] = "coordinator_not_in_current_process_check_preserved_run_before_retry"
        if job.get("id") != job_id or job.get("watch_id") != id:
            raise ValueError("采集任务与当前叙事不匹配")
        return {"job": job}
