"""Local, append-only text adjudication and explicit daily-point publication.

Capture receipts are never changed. A released point is an additional immutable
layer, indexed at its actual label availability, not its target/publication day.
"""
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import threading
from backend.product.metric_evidence import MetricEvidence, LEGACY, MEASUREMENT_VERSION as EVIDENCE_VERSION, validate_snapshot
from uuid import uuid4
from urllib.parse import urlsplit

from backend.collection import ai_labor_daily as daily
from backend.collection.ai_labor_probe import now, serialized
from backend.collection.news_transport_v03 import approved_url, article_code


MEASUREMENT_VERSION = "ai-labor-daily-captured-text-manual-v03.1"
STORE = ".private-social/ai-labor-daily/product-reviews"
MEMBERSHIPS = ("target_discussion", "adjacent_only", "NONE", "unknown")
STANCES = ("support", "reject", "mixed", "reported", "unclear", "none")
REVIEWER_KINDS = ("local_user", "codex_saved_text_review")
SCOPE = "fixed_neutral_query_prefix_supplier_listing_ID_captured_text_not_full_day_or_independent_events"
MEASUREMENT_CONTRACT = {
    "version": MEASUREMENT_VERSION, "scope": SCOPE, "formula": "T/N",
    "N": "target_discussion_plus_adjacent_only_all_stable_supplier_IDs_captured_text",
    "T": "explicit_substitution_or_task_delegation_or_job_hiring_reduction_discussion_including_rejection",
    "unknown_policy": "any_unknown_missing_identity_time_text_or_review_suppresses_scalar",
    "N_zero": "NA", "time_basis": "actual_feature_available_at_no_targetday_backfill",
    "source_frame": daily.CONTRACT_SHA256, "not_supporter_share": True,
    "publisher_original_and_whole_article_not_certified": True,
}
MEASUREMENT_CONTRACT_SHA256 = sha256(serialized(MEASUREMENT_CONTRACT)).hexdigest()
_LOCKS, _GUARD = {}, threading.Lock()


def _hash(value):
    return sha256(serialized(value)).hexdigest()


def _observed_url(value):
    """Expose an observed public address as evidence, never as fetch permission."""
    if not isinstance(value, str) or re.search(r"[\x00-\x20\x7f]", value):
        return None
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme in {"https", "http"} and parsed.hostname and parsed.username is None and parsed.password is None else None
    except ValueError:
        return None


def _time(value):
    if not isinstance(value, str):
        raise ValueError("时间缺失，不能释放日级点")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("时间缺少时区，不能释放日级点")
    return parsed


def _seal(value):
    return {**value, "record_sha256": _hash(value)}


def _unseal(value):
    core = {k: v for k, v in value.items() if k != "record_sha256"}
    if value.get("record_sha256") != _hash(core):
        raise ValueError("复核或发布记录指纹不一致，保留原件并停止计算")
    return value


def _exclusive_json(path, value):
    """Publish complete bytes atomically, without replacing an existing record."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(".pending-" + uuid4().hex)
    try:
        with pending.open("xb") as handle:
            handle.write(serialized(value))
            handle.flush()
            os.fsync(handle.fileno())
        os.link(pending, path)
    finally:
        pending.unlink(missing_ok=True)


class AILaborDailyReview:
    def __init__(self, root, watch_getter, scope_getter, *, clock=None):
        self.root, self.watch_getter, self.scope_getter = Path(root), watch_getter, scope_getter
        self.clock = clock or now
        with _GUARD:
            self.lock = _LOCKS.setdefault(str(self.root.resolve()), threading.RLock())

    def _scope(self, identifier):
        return self.scope_getter(self.watch_getter(identifier))

    def _definition(self, scope):
        contract = daily.load_contract(self.root)
        return {"measurement_version": MEASUREMENT_VERSION,
                "measurement_contract_sha256": MEASUREMENT_CONTRACT_SHA256,
                "contract_sha256": daily.CONTRACT_SHA256,
                "definition": {k: scope["frozen_definition"][k] for k in scope["compared_fields"]},
                "denominator": contract["denominator"], "scope": SCOPE}

    def _capture(self, identifier, run_id):
        scope = self._scope(identifier)
        run_id = daily._run_id(run_id)
        matches = []
        for path in (self.root / daily.BASE / "days").glob("*.json"):
            claim = json.loads(path.read_text(encoding="utf8"))
            if claim.get("run_id") == run_id:
                matches.append((path, claim))
        if len(matches) != 1:
            raise ValueError("该批次未绑定唯一的实际日级或诊断采集名额")
        path, claim = matches[0]
        if (claim.get("attempt_class") not in {"daily", "diagnostic"} or
                claim.get("contract_sha256") != daily.CONTRACT_SHA256 or
                path.name != daily._target_date(claim.get("target_date")) + "." + claim["attempt_class"] + ".json"):
            raise ValueError("采集名额、日期或冻结清单身份不一致")
        result = daily.read_saved(self.root, run_id)
        if (result.get("schema_version") != "ai-labor-daily-run-v0.3" or result.get("adapter_version") != daily.VERSION or
                set(result.get("capture_source_sha256", {})) != set(daily.SOURCE_FILES) or
                result["timing"]["target_date"] != claim["target_date"] or
                result["timing"]["attempt_class"] != claim["attempt_class"] or
                result["started_at"] != claim.get("claimed_at")):
            raise ValueError("采集版本、源文件或名额绑定未通过核验")
        directory = self.root / daily.BASE / "runs" / run_id
        result_hash = sha256((directory / "result.json").read_bytes()).hexdigest()
        docs = result.get("documents", [])
        if len({d["id"] for d in docs}) != len(docs):
            raise ValueError("采集候选ID重复，不能建立复核层")
        return scope, result, result_hash

    def _directory(self, run_id):
        return self.root / STORE / daily._run_id(run_id)

    @contextmanager
    def _mutation(self, run_id):
        with self.lock:
            directory = self._directory(run_id)
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / "mutation.lock"
            try:
                descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError as exc:
                raise ValueError("另一次复核正在保存；请保留输入并刷新后重试。若服务曾中断，请先检查锁记录。") from exc
            try:
                os.write(descriptor, serialized({"pid": os.getpid(), "at": self.clock()}))
                os.close(descriptor)
                yield
            finally:
                path.unlink(missing_ok=True)

    def _read_layer(self, result, result_hash, definition):
        directory = self._directory(result["run_id"])
        reviews, revision, previous, last_at = {}, 0, None, None
        documents = {d["id"]: d for d in result["documents"]}
        definition_hash = _hash(definition)
        for path in sorted(directory.glob("[0-9]*.json")):
            value = _unseal(json.loads(path.read_text(encoding="utf8")))
            revision += 1
            if (path.name != f"{revision:06d}.json" or value.get("revision") != revision or
                    value.get("schema_version") != "ai-labor-local-review-v1" or
                    value.get("run_id") != result["run_id"] or value.get("capture_result_sha256") != result_hash or
                    value.get("previous_record_sha256") != previous or
                    value.get("measurement_definition_sha256") != definition_hash or
                    value.get("measurement_definition") != definition or value.get("reviewer_kind") not in REVIEWER_KINDS or
                    not re.fullmatch(r"[a-f0-9]{64}", value.get("review_module_sha256", ""))):
                raise ValueError("复核版本链、测量定义或采集指纹不一致")
            doc = documents.get(value.get("document_id"))
            if doc is None:
                raise ValueError("复核记录包含批次以外的材料")
            label = value["review"]
            self._validate_review(doc, label, stored=True)
            kind = value["reviewer_kind"]
            if kind == "codex_saved_text_review":
                basis = value.get("review_basis_sha256")
                if (not isinstance(basis, str) or not re.fullmatch(r"[a-f0-9]{64}", basis) or
                        label.get("review_basis_sha256") != basis):
                    raise ValueError("Codex复核依据指纹缺失或内外不一致")
            elif "review_basis_sha256" in value or "review_basis_sha256" in label:
                raise ValueError("用户复核不能冒用Codex复核依据")
            reviewed_at = _time(label["reviewed_at"])
            if (label.get("reviewer_kind") != kind or label["reviewed_at"] != value.get("created_at") or
                    reviewed_at < _time(result["completed_at"] or result["started_at"]) or
                    (last_at is not None and reviewed_at < last_at)):
                raise ValueError("复核时间不可早于采集或已有版本")
            reviews[doc["id"]] = deepcopy(label)
            previous, last_at = value["record_sha256"], reviewed_at
        release = None
        release_path = directory / "release.json"
        if release_path.exists():
            released = _unseal(json.loads(release_path.read_text(encoding="utf8")))
            if (released.get("run_id") != result["run_id"] or released.get("revision") != revision or
                    released.get("schema_version") != "ai-labor-daily-publication-v1" or
                    released.get("capture_result_sha256") != result_hash or
                    released.get("review_chain_sha256") != previous or
                    released.get("measurement_definition_sha256") != definition_hash):
                raise ValueError("日级发布记录与采集、复核版本不一致")
            release = deepcopy(released["point"])
            if release.get("label_release_at") != released.get("released_at"):
                raise ValueError("发布记录内外释放时间不一致")
        return reviews, revision, previous, release

    @staticmethod
    def _validate_review(doc, review, *, stored=False):
        if not isinstance(review, dict):
            raise ValueError("请提交逐篇复核内容")
        allowed = {"document_id", "body_hash", "membership", "author_stance", "reason", "quotes", "full_text_read",
                   "condition", "horizon", "speaker"}
        if stored:
            allowed |= {"reviewed_at", "reviewer_kind", "review_basis_sha256"}
        if set(review) - allowed:
            raise ValueError("复核中含有不允许修改的字段")
        if review.get("document_id", doc["id"]) != doc["id"] or review.get("body_hash", doc["body_hash"]) != doc["body_hash"]:
            raise ValueError("复核正文指纹或材料ID已变化")
        if review.get("membership") not in MEMBERSHIPS or review.get("author_stance") not in STANCES:
            raise ValueError("请选择有效的叙事归属和作者立场")
        if type(review.get("full_text_read")) is not bool:
            raise ValueError("请明确是否已读完已存文字")
        if not isinstance(review.get("reason"), str) or not 1 <= len(review["reason"].strip()) <= 4000:
            raise ValueError("请填写不超过4000字的复核理由")
        for key in ("condition", "horizon", "speaker"):
            if review.get(key) is not None and (not isinstance(review[key], str) or len(review[key]) > 2000):
                raise ValueError("条件、期限和说话者应为不超过2000字的文字")
        quotes, body = review.get("quotes"), doc["body_text"]
        if not isinstance(quotes, list) or len(quotes) > 20:
            raise ValueError("每篇最多保存20段可定位引用")
        for quote in quotes:
            if not isinstance(quote, dict) or set(quote) != {"text", "start", "end", "body_hash"}:
                raise ValueError("引用需同时包含原文、起止位置和正文指纹")
            s, e, text = quote["start"], quote["end"], quote["text"]
            if (type(s) is not int or type(e) is not int or not isinstance(text, str) or
                    not 0 <= s < e <= len(body) or not text.strip() or len(text) > 8000 or
                    body[s:e] != text or quote["body_hash"] != doc["body_hash"]):
                raise ValueError("引用与已存正文不一致，请重新选择原文；位置按Unicode字符计数")
        if not body and (review["membership"] != "unknown" or review["full_text_read"] or quotes):
            raise ValueError("正文缺失只能保留待定和缺失说明，不能认定叙事或已读")

    @staticmethod
    def _doc_meta(doc, review):
        missing = []
        if not doc.get("body_text"):
            missing.append("正文缺失")
        if doc.get("identity_status") != "stable_supplier_listing_id" or doc.get("redirected_article_code_changed"):
            missing.append("供应商ID或重定向身份待核")
        if (doc.get("publication_precision") != "minute" or not doc.get("published_at") or
                doc.get("publication_time_conflict") or doc.get("provider_publication_time_conflict")):
            missing.append("发表时间缺失或冲突")
        if not review:
            missing.append("尚未逐篇复核")
        elif review["membership"] == "unknown" or not review["full_text_read"] or not review["quotes"]:
            missing.append("复核归属、已读或引用未齐")
        source = doc.get("final_url") or doc.get("url")
        return {"document_id": doc["id"], "id": doc["id"], "title": doc.get("title", ""),
                "body_hash": doc["body_hash"], "body_chars": len(doc.get("body_text", "")),
                "body_status": doc["body_fetch_status"], "body_complete": False,
                "review_status": "not_reviewed" if not review else "reviewed_pending" if missing else "review_complete",
                "membership": review["membership"] if review else "unknown",
                "source_url": approved_url(source), "source_name": " / ".join(doc.get("publisher_labels_reported", [])),
                "observed_source_urls": [_observed_url(u) for u in doc.get("observed_urls", [])],
                "publisher_verified": False, "published_at": doc.get("published_at"),
                "publication_precision": doc.get("publication_precision", "unknown"),
                "provider_publication_times": doc.get("provider_publication_times", []),
                "edited_at": doc.get("edited_at"), "edit_time_status": "unknown_not_inferred",
                "captured_at": doc.get("captured_at"), "available_at": doc.get("available_at"),
                "row_ids": doc.get("row_ids", []), "missing_records": missing}

    def _publication_point(self, result, reviews, revision, definition, released_at, code_hash, *, evidence_snapshot=None, legacy=False):
        """One deterministic definition for writing and validating every point field.

        The release module hash is recorded provenance: later reader code can
        change without falsely replacing it with the current file's hash.
        """
        if not isinstance(code_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", code_hash):
            raise ValueError("发布模块溯源指纹缺失或无效")
        release_clock = _time(released_at)
        clocks = [_time(result["completed_at"])] + [_time(d["available_at"]) for d in result["documents"]]
        clocks += [_time(r["reviewed_at"]) for r in reviews.values()]
        available = max([release_clock] + clocks).isoformat()
        if release_clock < max(clocks) or release_clock > _time(self.clock()):
            raise ValueError("发布实际时钟不能早于材料与复核，或晚于当前时间")
        counts = Counter(r["membership"] for r in reviews.values())
        N, T = counts["target_discussion"] + counts["adjacent_only"], counts["target_discussion"]
        if N <= 0:
            raise ValueError("发布日级点需要正的已知分母")
        run_id = result["run_id"]
        if not legacy:
            evidence_snapshot = evidence_snapshot or MetricEvidence(self.root, clock=self.clock).snapshot()
            validate_snapshot(evidence_snapshot)
            if release_clock < _time(evidence_snapshot['frozen_at']):
                raise ValueError('指标发布不能早于文献依据冻结时间。')
            if not evidence_snapshot['metric_states']['discussion_share']['M1_pass']:
                raise ValueError('讨论占比的文献依据尚未通过。')
        point = {
            "point_id": "ai-labor-daily-point-" + run_id, "run_id": run_id,
            "target_date": result["timing"]["target_date"], "revision": revision,
            "measurement_version": MEASUREMENT_VERSION, "measurement_contract_sha256": MEASUREMENT_CONTRACT_SHA256,
            "review_module_sha256": code_hash, "measurement_definition_sha256": _hash(definition),
            "contract_sha256": daily.CONTRACT_SHA256,
            "at": available, "feature_available_at": available, "label_release_at": released_at,
            "observed_at": result["completed_at"], "capture_started_at": result["started_at"],
            "value": T / N, "A_snapshot": T / N, "N": N, "T": T,
            "adjacent": counts["adjacent_only"], "domain_out": counts["NONE"],
            "stance_counts": dict(Counter(r["author_stance"] for r in reviews.values() if r["membership"] == "target_discussion")),
            "A_main": None, "B": None, "R": None, "forecast_probability": None, "ETF_correlation": None,
            "eligible_daily_point": True, "status": "released_valid", "scope": SCOPE,
            "is_supporter_share": False, "is_realized_layoff_rate": False,
            "independent_human_gold": False, "publisher_verified": False, "body_complete": False, "images_ignored": True,
            "coverage": {"candidate_rows": len(result["search_rows"]), "unique_documents": len(result["documents"]),
                         "body_captured": len(result["documents"]), "missing_body": 0, "unknown_membership": 0,
                         "prefix_search_complete": True, "provider_date_order_verified": True},
            "source_document_ids": [d["id"] for d in result["documents"]],
            "target_document_ids": [d for d, r in reviews.items() if r["membership"] == "target_discussion"],
            "adjudication_sha256": _hash(reviews), "evidence_route": "/api/tracking/ai-labor/daily/review/document",
        }
        if not legacy:
            point.update(measurement_version=MEASUREMENT_VERSION + ':' + EVIDENCE_VERSION,
                         measurement_definition_sha256=_hash([definition, evidence_snapshot]),
                         metric_evidence=deepcopy(evidence_snapshot))
        return point

    def _build(self, identifier, scope, result, result_hash, reviews, revision, release):
        docs, rows = result["documents"], result["search_rows"]
        coverage = daily.coverage_summary(result)
        metadata = [self._doc_meta(d, reviews.get(d["id"])) for d in docs]
        gates = []

        def gate(key, label, passed, missing_ids=None, details=""):
            gates.append({"id": key, "key": key, "label": label, "passed": bool(passed),
                          "missing_ids": missing_ids or [], "details": details})

        gate("capture_integrity", "采集名额、冻结清单、原始响应和正文指纹核验通过", True)
        gate("definition", "目标叙事仍与冻结命题和分母规则一致", scope["current_matches"])
        timing = result["timing"]
        actual_timing = daily._timing(daily.load_contract(self.root), timing["target_date"], result["started_at"],
                                     timing.get("attempt_class") == "diagnostic")
        gate("timing", "实际为目标日21:00—21:30内启动的日级采集", timing.get("attempt_class") == "daily" and
             timing.get("daily_timing_eligible") is True and timing.get("actual_start_in_operational_window") is True and
             not timing.get("off_target_explicit") and timing == actual_timing)
        gate("capture_complete", "采集已完成且无中断或持续拒绝", result["status"] == "completed_capture_review_pending")
        expected_slots = [(q, p, 10, "time") for q in daily.KEYWORDS for p in (1, 2)]
        actual_slots = [(p.get("keyword"), p.get("page"), p.get("page_size"), p.get("sort")) for p in result["search_pages"]]
        gate("prefix_complete", "四组词八个页面前缀完成且报告时间顺序可核验",
             coverage["prefix_search_complete"] and coverage["provider_date_order_verified"] and actual_slots == expected_slots)
        by_id = {d["id"]: d for d in docs}
        assigned = [rid for d in docs for rid in d.get("row_ids", [])]
        row_ids = [r["row_id"] for r in rows]
        bad_identity = [d["id"] for d in docs if d.get("identity_status") != "stable_supplier_listing_id" or
                        d.get("redirected_article_code_changed") or not approved_url(d.get("url")) or
                        article_code(d.get("url")) != d["id"].removeprefix("em:")]
        rows_ok = (Counter(assigned) == Counter(row_ids) and len(set(row_ids)) == len(row_ids) and
                   all(r.get("canonical_id") in by_id and r["row_id"] in by_id[r["canonical_id"]]["row_ids"] and
                       r.get("listing_url_code_conflict") is False and r.get("row_status") == "retained" and
                       r.get("raw_row_sha256") == _hash(r.get("raw_row")) for r in rows))
        gate("identity", "全部返回候选保留且供应商ID与链接、重定向身份一致", rows_ok and not bad_identity, bad_identity)
        missing_body = [d["id"] for d in docs if not d.get("body_text") or not d.get("available_at") or not d.get("captured_at")]
        gate("body", "全部候选已取得可核对的已存文字与实际取得时间", not missing_body, missing_body,
             "只认证保存文字，不认证图片或原站完整全文。")
        bad_times = []
        for d in docs:
            try:
                published, available, captured = _time(d.get("published_at")), _time(d.get("available_at")), _time(d.get("captured_at"))
                chronology = d.get("page_publication_chronology", {})
                if (d.get("publication_precision") != "minute" or d.get("publication_time_conflict") or
                        d.get("provider_publication_time_conflict") or chronology.get("future_minute_conflict") is not False or
                        not d.get("source_listing_minute_independently_verified") or
                        published.replace(second=0, microsecond=0) > available.replace(second=0, microsecond=0) or
                        not _time(result["started_at"]) <= captured <= available <= _time(result["completed_at"])):
                    bad_times.append(d["id"])
            except (TypeError, ValueError):
                bad_times.append(d["id"])
        gate("publication_time", "全部候选发表分钟与供应商报告、取得时间一致且无未来冲突", not bad_times, bad_times,
             "编辑日期未知可以保留，不将发表分钟伪装成精确秒。")
        incomplete = [d["id"] for d in docs if d["id"] not in reviews or
                      reviews[d["id"]]["membership"] == "unknown" or
                      not reviews[d["id"]]["full_text_read"] or not reviews[d["id"]]["quotes"]]
        gate("reviews", "全部材料已逐篇阅读并明确归属、理由和可定位原文引用", not incomplete, incomplete)
        known = Counter(r["membership"] for r in reviews.values())
        known_N, known_T = known["target_discussion"] + known["adjacent_only"], known["target_discussion"]
        gate("positive_denominator", "复核完成后AI—劳动相关分母N大于0", not incomplete and known_N > 0,
             details="N=0保留为NA，不解释为0%讨论。")
        clock_ok = True
        try:
            clocks = [_time(result["started_at"]), _time(result["completed_at"])]
            clocks += [_time(d["available_at"]) for d in docs if d.get("available_at")]
            clocks += [_time(r["reviewed_at"]) for r in reviews.values()]
            clock_ok = (_time(daily.load_contract(self.root)["frozen_at"]) <= _time(result["started_at"]) <= _time(result["completed_at"]) and
                        all(t <= _time(self.clock()) for t in clocks) and
                        all(_time(result["started_at"]) <= _time(r["requested_at"]) <= _time(r["captured_at"]) <=
                            _time(result["completed_at"]) for r in result["requests"]) and
                        all(_time(result["started_at"]) <= _time(r["captured_at"]) <= _time(result["completed_at"])
                            for r in rows))
        except (TypeError, ValueError):
            clock_ok = False
        gate("availability", "采集、正文和复核实际时间均已发生且不回填", clock_ok)
        historical_eligible = release and all(g["passed"] for g in gates if g["key"] != "definition")
        method = MetricEvidence(self.root, clock=self.clock).assessment()
        gate('literature_M1', '讨论占比的逐项文献依据和项目映射核验通过',
             method['status'] == 'ready' and method['metrics']['discussion_share']['M1_pass'],
             details=method['metrics']['discussion_share']['reason'])
        eligible = all(g["passed"] for g in gates)
        value = known_T / known_N if eligible else None
        stances = Counter(r["author_stance"] for r in reviews.values() if r["membership"] == "target_discussion")
        calculation = {"N": known_N if not incomplete else None, "T": known_T if not incomplete else None,
                       "adjacent": known["adjacent_only"], "domain_out": known["NONE"],
                       "unknown": len(incomplete), "reviewed": len(reviews), "total": len(docs),
                       "known_counts": {"N": known_N, "T": known_T, "adjacent": known["adjacent_only"], "domain_out": known["NONE"]},
                       "value": value, "A_snapshot": value, "A_main": None, "B": None, "R": None,
                       "ETF_correlation": None, "forecast_probability": None,
                       "stance_counts": dict(stances), "stance_count_scope": "target_discussion_only_descriptive_not_support_advantage",
                       "formula": "T/N", "status": "eligible_unreleased" if eligible else "NA_ineligible_or_incomplete",
                       "is_supporter_share": False, "is_realized_layoff_rate": False}
        if release:
            # Recompute every field, including auxiliary counts, scope, evidence
            # IDs, coverage, disabled metrics and flags; a seal is not a signature.
            expected = self._publication_point(result, reviews, revision, self._definition(scope),
                                               release.get("label_release_at"), release.get("review_module_sha256"),
                                               evidence_snapshot=release.get('metric_evidence'),
                                               legacy='metric_evidence' not in release)
            if not historical_eligible or _hash(release) != _hash(expected):
                raise ValueError("已发布日级点与冻结复核的完整指标、来源、口径或时间不一致")
            calculation["status"] = "published_daily_point"
            value = release['value']
            calculation['value'] = calculation['A_snapshot'] = value
        coverage.update(denominator_known=not incomplete and not missing_body and not bad_identity and not bad_times and rows_ok,
                        N=calculation["N"], T=calculation["T"], A_snapshot=value,
                        status=calculation["status"], reviewed_documents=len(reviews),
                        unknown_or_unreviewed_documents=len(incomplete))
        failures = [{k: request.get(k) for k in ("sequence", "operation", "status", "http_status", "requested_at", "captured_at")}
                    for request in result["requests"] if request.get("http_status") not in {200, 301, 302, 303, 307, 308}]
        return {"watch_id": identifier, "run_id": result["run_id"], "revision": revision,
                "target_date": timing["target_date"], "status": result["status"], "timing": deepcopy(timing),
                "started_at": result["started_at"], "completed_at": result["completed_at"],
                "measurement_version": MEASUREMENT_VERSION, "scope": SCOPE, "definition_scope": scope,
                "documents": metadata, "reviews": deepcopy(reviews), "gates": gates,
                "calculation": calculation, "counts": deepcopy(calculation), "metric": {"value": value},
                "can_release": eligible and not release, "released": bool(release), "release": release, "point": release,
                "current_scope_eligible": scope["current_matches"],
                "metric_evidence": method, "literature_gate": method,
                "legacy_release": deepcopy(LEGACY) if release and 'metric_evidence' not in release else None,
                "coverage": coverage, "search_pages": [{k: v for k, v in p.items() if k != "url"} for p in result["search_pages"]],
                "candidate_rows": [{k: r.get(k) for k in ("row_id", "canonical_id", "query_id", "keyword", "page", "rank_in_page",
                                                         "publisher_reported", "provider_publication_at", "captured_at", "row_status",
                                                         "raw_row_sha256", "raw_response_sha256")} |
                                   {"observed_url": _observed_url(r.get("observed_url"))} for r in rows],
                "missing_records": [{"document_id": d["document_id"], "reasons": d["missing_records"]} for d in metadata if d["missing_records"]],
                "failures": failures, "exact_body_duplicate_alerts": deepcopy(result.get("exact_body_duplicate_alerts", [])),
                "review_provenance": {"reviewer_kind_counts": dict(Counter(r["reviewer_kind"] for r in reviews.values())),
                                      "codex_review_basis_sha256": sorted({r["review_basis_sha256"] for r in reviews.values()
                                                                          if r["reviewer_kind"] == "codex_saved_text_review"}),
                                      "independent_human_gold": False},
                "independent_human_gold": False, "publisher_verified": False, "body_complete": False,
                "note": "讨论占比包含支持、反驳和附条件讨论；不是支持率或实际裁员率。只统计固定检索前缀的供应商记录ID，重复事件仍可能多次出现。发布时以实际复核释放时间进入曲线，不回填到目标日或文章发表日。"}

    def _state(self, identifier, run_id):
        scope, result, result_hash = self._capture(identifier, run_id)
        definition = self._definition(scope)
        reviews, revision, previous, release = self._read_layer(result, result_hash, definition)
        return scope, result, result_hash, definition, reviews, revision, previous, release

    def view(self, id, run_id):
        with self.lock:
            scope, result, result_hash, definition, reviews, revision, previous, release = self._state(id, run_id)
            return self._build(id, scope, result, result_hash, reviews, revision, release)

    def document(self, id, run_id, document_id):
        with self.lock:
            scope, result, result_hash, definition, reviews, revision, previous, release = self._state(id, run_id)
            doc = next((d for d in result["documents"] if d["id"] == document_id), None)
            if doc is None:
                raise ValueError("该原文不在此日级批次的完整候选中")
            return {"watch_id": id, "run_id": run_id, "revision": revision,
                    "document": {**self._doc_meta(doc, reviews.get(document_id)), "body": doc["body_text"]},
                    "review": deepcopy(reviews.get(document_id)), "released": bool(release)}

    def save(self, id, run_id, document_id, review, expected_revision):
        """Public UI saves always describe the actual local user review path."""
        return self._save_review(id, run_id, document_id, review, expected_revision, reviewer_kind="local_user")

    def save_codex_review(self, id, run_id, document_id, review, expected_revision, *, review_basis_sha256):
        """Trusted local adjudication only; deliberately not exposed by HTTP routing.

        The basis hash refers to the separately retained Codex review/adjudication
        artifact. It establishes provenance, never independent human acceptance.
        """
        return self._save_review(id, run_id, document_id, review, expected_revision,
                                 reviewer_kind="codex_saved_text_review", review_basis_sha256=review_basis_sha256)

    def _save_review(self, id, run_id, document_id, review, expected_revision, *, reviewer_kind, review_basis_sha256=None):
        if reviewer_kind not in REVIEWER_KINDS:
            raise ValueError("未知复核来源")
        if reviewer_kind == "codex_saved_text_review":
            if not isinstance(review_basis_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", review_basis_sha256):
                raise ValueError("Codex复核需要可核对的依据指纹")
            provenance = {"reviewer_kind": reviewer_kind, "review_basis_sha256": review_basis_sha256}
        else:
            if review_basis_sha256 is not None:
                raise ValueError("用户复核不能指定Codex依据")
            provenance = {"reviewer_kind": reviewer_kind}
        self._scope(id)
        with self._mutation(run_id):
            scope, result, result_hash, definition, reviews, revision, previous, release = self._state(id, run_id)
            if type(expected_revision) is not int or expected_revision != revision:
                raise ValueError("复核版本已变化，请保留输入并重新打开该批次")
            if release:
                raise ValueError("该批次已发布，原复核冻结；如需修订应建立明确的新测量版本")
            doc = next((d for d in result["documents"] if d["id"] == document_id), None)
            if doc is None:
                raise ValueError("材料不属于此日级候选池")
            self._validate_review(doc, review)
            reviewed_at = self.clock()
            if (_time(reviewed_at) < _time(result["completed_at"] or result["started_at"]) or
                    any(_time(reviewed_at) < _time(r["reviewed_at"]) for r in reviews.values())):
                raise ValueError("实际复核时钟早于采集或已有复核，请检查本机时间")
            label = {**deepcopy(review), "document_id": document_id, "body_hash": doc["body_hash"],
                     "reviewed_at": reviewed_at, **provenance}
            for key in ("condition", "horizon", "speaker"):
                label.setdefault(key, None)
            record = _seal({"schema_version": "ai-labor-local-review-v1", "run_id": run_id,
                            "revision": revision + 1, "document_id": document_id, "review": label,
                            "created_at": reviewed_at, **provenance,
                            "review_module_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
                            "capture_result_sha256": result_hash, "previous_record_sha256": previous,
                            "measurement_definition": definition, "measurement_definition_sha256": _hash(definition)})
            _exclusive_json(self._directory(run_id) / f"{revision + 1:06d}.json", record)
            return self.view(id, run_id)

    def release(self, id, run_id, expected_revision):
        self._scope(id)
        with self._mutation(run_id):
            scope, result, result_hash, definition, reviews, revision, previous, release = self._state(id, run_id)
            if type(expected_revision) is not int or expected_revision != revision:
                raise ValueError("复核版本已变化，请核对最新结果后再发布")
            if release:
                return self.view(id, run_id)
            view = self._build(id, scope, result, result_hash, reviews, revision, release)
            if not view["can_release"]:
                failed = "；".join(g["label"] for g in view["gates"] if not g["passed"])
                raise ValueError("尚不能发布有效日级点：" + failed)
            released_at = self.clock()
            point = self._publication_point(result, reviews, revision, definition, released_at,
                                            sha256(Path(__file__).read_bytes()).hexdigest())
            record = _seal({"schema_version": "ai-labor-daily-publication-v1", "run_id": run_id, "revision": revision,
                            "capture_result_sha256": result_hash, "review_chain_sha256": previous,
                            "measurement_definition_sha256": _hash(definition), "released_at": released_at, "point": point})
            if MetricEvidence(self.root, clock=self.clock).snapshot() != point['metric_evidence']:
                raise ValueError('日级指标计算期间文献依据发生变化。')
            _exclusive_json(self._directory(run_id) / "release.json", record)
            return self.view(id, run_id)

    def series(self, id, runs):
        points, gaps, errors = [], [], []
        for run in runs:
            if run.get("status") == "timing_not_in_window":
                continue
            try:
                view = self.view(id, run["run_id"])
                run["review"] = {"revision": view["revision"], "reviewed": view["calculation"]["reviewed"],
                                 "total": view["calculation"]["total"], "unknown": view["calculation"]["unknown"],
                                 "can_release": view["can_release"], "released": view["released"],
                                 "calculation": view["calculation"], "gates": view["gates"]}
                run["eligible_daily_point"] = view["released"] and view["current_scope_eligible"]
                if view["released"] and view["current_scope_eligible"]:
                    points.append(deepcopy(view["point"]))
                elif run["timing"]["attempt_class"] == "daily":
                    gaps.append({"target_date": run["target_date"], "run_id": run["run_id"], "status": "not_released",
                                 "reasons": [g["label"] for g in view["gates"] if not g["passed"]] or ["复核已齐，等待明确发布"]})
            except Exception:
                errors.append({"run_id": run["run_id"], "status": "review_integrity_check_failed",
                               "message": "该批次复核或发布完整性无法核验；保留记录并停止将其作为日级点。"})
        points.sort(key=lambda p: (_time(p["at"]), p["run_id"]))
        previous = None
        for point in points:
            reasons = []
            if previous:
                if point["measurement_definition_sha256"] != previous["measurement_definition_sha256"]:
                    reasons.append("measurement_version_changed")
                if datetime.fromisoformat(point["target_date"]).date() != datetime.fromisoformat(previous["target_date"]).date() + timedelta(days=1):
                    reasons.append("target_dates_not_consecutive")
                if _time(point["at"]) <= _time(previous["at"]):
                    reasons.append("availability_not_strictly_increasing")
            else:
                reasons.append("first_point")
            point["break_before"], point["break_reasons"] = bool(reasons), reasons
            previous = point
        return {"points": points, "point_count": len(points), "series_gaps": gaps, "review_errors": errors,
                "draw_continuous_line": any(not p["break_before"] for p in points),
                "readiness": {"status": "released_observations" if points else "no_valid_daily_point",
                              "valid_points": len(points), "prediction_enabled": False, "correlation_enabled": False,
                              "time_basis": "actual_feature_available_at", "retrospective_baseline_excluded": True}}
