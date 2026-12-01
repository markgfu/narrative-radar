"""Frozen, bounded supplements for ETF dailies, separate from verified news events.

Only explicit generation executes workers. Plans and frozen configuration contain
literal metadata, never credentials, private paths, arbitrary executable routes or
an assertion of representative discussion / a research denominator.
"""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace
from urllib.parse import urlsplit
from backend.adapters.opencli_sources import ERROR_CODES, OPENCLI_PLATFORMS, opencli_local_status
from backend.product.social_heat import social_heat_policy, validate_social_heat_policy, assess_social_heat

VERSION = "sector-news-channels-v1"
CN = timezone(timedelta(hours=8))
LEGACY_METHODS = ("authority", "xueqiu", "x", "weibo", "xiaohongshu", "subscriptions")
OPENCLI_METHODS = tuple(OPENCLI_PLATFORMS)
METHODS = LEGACY_METHODS + OPENCLI_METHODS
HEAT_METHOD_MAP = {"xueqiu": "xueqiu", "x": "x", "xueqiu_opencli": "xueqiu", "twitter_opencli": "x"}
MAX_RESULT_BYTES = 12_000_000
MAX_PUBLIC_BYTES = 1_500_000
LABELS = {"authority": "证券报、官方资料与研报目录", "xueqiu": "雪球讨论", "x": "X 讨论", "weibo": "微博", "xiaohongshu": "小红书", "subscriptions": "我的公众号、RSS 与播客"}
DESCRIPTIONS = {
    "authority": "复用证券报正文、官方资料和研报目录采集；AKShare 只补充新闻候选摘要，目录和摘要不能代替原文。",
    "xueqiu": "复用已有账号的有界检索及详情读取；保留原文、时间和样本内互动数，不代表平台热榜或市场情绪。",
    "x": "复用 twscrape 与已批准的本机代理；单账号、有界检索，遇拒绝或限流停止，不自动换账号、代理或重试。",
    "weibo": "沿用已有浏览器阅读与日期核验方式；后台自动正文采集尚不可用，保留待人工采集回执。",
    "xiaohongshu": "沿用网页正文、评论及日期规则复核；图片暂忽略，发布日期与编辑日期分开，后台自动采集尚不可用。",
    "subscriptions": "复用已添加且允许简报的公众号（RSS / we-mp-rss）、博客、Newsletter 和播客保存版本；核验原始 XML，不刷新订阅或下载音频，节目介绍不是逐字稿。",
}
LEGACY_DESCRIPTIONS = dict(DESCRIPTIONS)
DESCRIPTIONS["xueqiu"] += " 当日讨论须评论≥10、点赞≥20或转发≥10，满足一项；这是用户确认的候选筛选门槛。"
DESCRIPTIONS["x"] += " 当日讨论须回复≥10、点赞≥100或转发≥20，满足一项；平台分别筛选，不合并为研究指标。"

LABELS.update({key: row["label"] for key, row in OPENCLI_PLATFORMS.items()})
DESCRIPTIONS.update({key: row["note"] for key, row in OPENCLI_PLATFORMS.items()})


class ChannelWorkerNotIdle(RuntimeError):
    """The owned source process has not been proven reaped; do not continue."""
    worker_idle = False


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(pack(value).encode("utf8")).hexdigest()


def _copy(value):
    return json.loads(pack(value))


def _stamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None and parsed.utcoffset() is not None else None
    except ValueError:
        return None


def _literal(value, maximum):
    return isinstance(value, str) and 0 < len(value.strip()) <= maximum and not any(ord(c) < 32 for c in value)


def _query_rows(queries):
    # The shared settings validator preserves every original frozen row and
    # spelling. Individual adapters skip incompatible literals, never truncate.
    from backend.product.sector_news_settings import query_rows
    return query_rows(queries)


def _safe_source(row):
    """Only registered adapter identity is executable; descriptive routes aren't."""
    if not isinstance(row, dict) or not _literal(row.get("id"), 80):
        return None
    adapter, settings = row.get("adapter"), row.get("settings", {})
    settings = settings if isinstance(settings, dict) else {}
    result = {"id": row["id"], "label": str(row.get("label", row["id"]))[:120],
              "adapter": adapter, "enabled": row.get("enabled") is True}
    if adapter == "authority_news" and settings.get("media_name") in {"中国证券报", "上海证券报", "证券时报", "证券日报"}:
        result["settings"] = {"media_name": settings["media_name"]}
    elif adapter == "social" and settings.get("platform") in LEGACY_METHODS[1:5]:
        result["settings"] = {"platform": settings["platform"]}
    elif adapter in {"profile", "research_report", "official_documents"}:
        result["settings"] = {}
    elif adapter == "subscription_rss" and re.fullmatch(r"subscription-[a-f0-9]{16}", str(settings.get("source_id"))):
        result["settings"] = {"source_id": settings["source_id"]}
    else:
        return None
    return result


class SectorNewsChannels:
    def __init__(self, root, registry=None, subscriptions=None, executor=None, enabled=True):
        self.root = Path(root).resolve()
        self.registry, self.subscriptions = registry, subscriptions
        self._custom_executor = executor is not None
        self.executor, self.enabled = executor or self._execute, bool(enabled)

    def plan(self):
        gaps = []
        try:
            registry = self.registry.snapshot() if hasattr(self.registry, "snapshot") else self.registry
            registry = registry if isinstance(registry, dict) else {}
            sources = [safe for row in registry.get("sources", [])[:64] if (safe := _safe_source(row))]
        except Exception:
            registry, sources = {}, []
            gaps.append("原有研究采集清单暂不可读，未用默认清单冒充已保存设置。")
        try:
            subs = self.subscriptions.list() if hasattr(self.subscriptions, "list") else self.subscriptions
            subs = subs.get("sources", []) if isinstance(subs, dict) else subs
            if not isinstance(subs, list):
                subs = []
            eligible = [{"source_id": row["source_id"], "name": str(row.get("name", "订阅"))[:120],
                         "kind": row.get("kind") if row.get("kind") in {"wechat", "blog", "newsletter", "podcast", "other"} else "other",
                         "acquisition_mode": row.get("acquisition_mode") if row.get("acquisition_mode") in {"remote_https", "xml_import_only", "werss_service"} else "unknown",
                         "active": True, "use_brief": True}
                        for row in subs[:64] if isinstance(row, dict) and row.get("active") is True and row.get("use_brief") is True
                        and re.fullmatch(r"subscription-[a-f0-9]{16}", str(row.get("source_id")))]
            excluded = sum(isinstance(row, dict) and not (row.get("active") is True and row.get("use_brief") is True) for row in subs)
        except Exception:
            eligible, excluded = [], 0
            gaps.append("已保存订阅暂不可读，未推断为没有文章。")
        eligible.sort(key=lambda row: row["source_id"])
        methods = []
        opencli_available = self.enabled and opencli_local_status().get("available")
        for identity in METHODS:
            matching = [row for row in sources if (identity == "authority" and row["adapter"] in {"authority_news", "research_report", "official_documents"})
                        or (identity in LEGACY_METHODS[1:5] and row["adapter"] == "social" and row["settings"].get("platform") == identity)]
            active = [row for row in matching if row["enabled"]]
            browser = identity in {"weibo", "xiaohongshu"}
            selected = bool(eligible) if identity == "subscriptions" else bool(active)
            status = "needs_browser_collection" if browser else "saved_sources_available" if identity == "subscriptions" and eligible else "no_eligible_subscriptions" if identity == "subscriptions" else "available_not_tested" if active else "disabled_in_collection_list"
            if identity in OPENCLI_METHODS:
                status = "available_not_tested" if opencli_available else "opencli_unavailable"
                selected = identity == "weixin_opencli" and bool(opencli_available)
            methods.append({"id": identity, "label": LABELS[identity], "method": "opencli" if identity in OPENCLI_METHODS else {"authority": "etf_authoritative_and_akshare_candidates", "x": "twscrape", "subscriptions": "verified_saved_rss_versions"}.get(identity, "browser_manual_date_review" if browser else "xueqiu_existing_session"),
                            "status": status, "automatic": not browser, "default_selected": selected,
                            "description": DESCRIPTIONS[identity], "sources": matching,
                            "subscription_source_ids": [row["source_id"] for row in eligible] if identity == "subscriptions" else [],
                            "coverage_complete": False, "fresh_feed_requests": 0 if identity == "subscriptions" else None,
                            "configuration_checked": False})
        result = {"schema_version": VERSION, "registry_revision": registry.get("revision"),
                  "registry_hash": registry.get("snapshot_sha256") if re.fullmatch(r"[a-f0-9]{64}", str(registry.get("snapshot_sha256"))) else digest(sources),
                  "methods": methods, "subscription_sources": eligible,
                  "excluded_subscription_count": excluded, "gaps": gaps,
                  "research_denominator_eligible": False, "model_calls": 0,
                  "execution": "explicit_daily_generation_only", "fresh_subscription_refresh": False,
                  "social_heat_policy": social_heat_policy()}
        result["plan_hash"] = digest(result)
        return result

    def freeze(self, method_ids, queries):
        if not isinstance(method_ids, list) or len(method_ids) > len(METHODS) or any(not isinstance(item, str) or item not in METHODS for item in method_ids) or len(set(method_ids)) != len(method_ids):
            raise ValueError("请选择已支持的补充采集方式")
        plan = self.plan()
        plan_hash = plan["plan_hash"]
        if not any(identity in OPENCLI_METHODS for identity in method_ids):
            # Existing saved settings were hashed with the original six-method plan.
            legacy_plan = {key: value for key, value in plan.items() if key != "plan_hash"}
            legacy_plan["methods"] = plan["methods"][:len(LEGACY_METHODS)]
            plan_hash = digest(legacy_plan)
        result = {"schema_version": VERSION, "plan_hash": plan_hash,
                  "registry_revision": plan["registry_revision"], "registry_hash": plan["registry_hash"],
                  "method_ids": [item for item in METHODS if item in method_ids],
                  "methods": [row for row in plan["methods"] if row["id"] in method_ids],
                  "subscription_sources": plan["subscription_sources"] if "subscriptions" in method_ids else [],
                  "queries": _query_rows(queries), "research_denominator_eligible": False, "model_calls": 0,
                  "social_heat_policy": plan["social_heat_policy"]}
        result["sha256"] = digest(result)
        return self.validate(result)

    @staticmethod
    def validate(frozen):
        if not isinstance(frozen, dict) or len(pack(frozen).encode()) > 80_000:
            raise ValueError("冻结补充采集配置需要有界对象")
        expected = {"schema_version", "plan_hash", "registry_revision", "registry_hash", "method_ids", "methods", "subscription_sources", "queries", "research_denominator_eligible", "model_calls", "sha256"}
        if set(frozen) not in (expected, expected | {"social_heat_policy"}) or frozen.get("schema_version") != VERSION or frozen.get("research_denominator_eligible") is not False or frozen.get("model_calls") != 0:
            raise ValueError("冻结补充采集配置口径不一致")
        has_heat_policy = "social_heat_policy" in frozen
        if has_heat_policy:
            validate_social_heat_policy(frozen["social_heat_policy"])
        for key in ("plan_hash", "registry_hash", "sha256"):
            if not re.fullmatch(r"[a-f0-9]{64}", str(frozen.get(key))):
                raise ValueError("冻结补充采集哈希缺失")
        ids = frozen.get("method_ids")
        if not isinstance(ids, list) or any(not isinstance(item, str) or item not in METHODS for item in ids) or ids != [item for item in METHODS if item in ids] or len(ids) != len(set(ids)):
            raise ValueError("补充采集方式身份不一致")
        if (not isinstance(frozen.get("methods"), list) or not all(isinstance(row, dict) for row in frozen["methods"])
                or [row.get("id") for row in frozen["methods"]] != ids):
            raise ValueError("冻结采集方式行不一致")
        if _query_rows(frozen.get("queries")) != frozen["queries"]:
            raise ValueError("冻结检索词发生改变")
        for row in frozen["methods"]:
            if (set(row) != {"id", "label", "method", "status", "automatic", "default_selected", "description", "sources", "subscription_source_ids", "coverage_complete", "fresh_feed_requests", "configuration_checked"}
                    or row.get("label") != LABELS.get(row["id"]) or row.get("description") != (DESCRIPTIONS if has_heat_policy else LEGACY_DESCRIPTIONS).get(row["id"])
                    or (row["id"] in OPENCLI_METHODS and (not has_heat_policy or row.get("method") != "opencli"))
                    or type(row.get("automatic")) is not bool or row.get("automatic") is (row["id"] in {"weibo", "xiaohongshu"})
                    or not isinstance(row.get("sources"), list) or len(row["sources"]) > 64
                    or any(_safe_source(source) != source for source in row["sources"])):
                raise ValueError("冻结采集方法含不支持字段")
            if (len({source["id"] for source in row["sources"]}) != len(row["sources"])
                    or any(not ((row["id"] == "authority" and source["adapter"] in {"authority_news", "research_report", "official_documents"})
                               or (row["id"] in LEGACY_METHODS[1:5] and source["adapter"] == "social" and source["settings"].get("platform") == row["id"])) for source in row["sources"])):
                raise ValueError("冻结来源与采集方法不匹配")
        subs = frozen.get("subscription_sources")
        if not isinstance(subs, list) or len(subs) > 64:
            raise ValueError("冻结订阅列表不合法")
        for row in subs:
            if (not isinstance(row, dict) or set(row) != {"source_id", "name", "kind", "acquisition_mode", "active", "use_brief"}
                    or not re.fullmatch(r"subscription-[a-f0-9]{16}", str(row.get("source_id")))
                    or not _literal(row.get("name"), 120) or row.get("active") is not True or row.get("use_brief") is not True
                    or row.get("kind") not in {"wechat", "blog", "newsletter", "podcast", "other"}
                    or row.get("acquisition_mode") not in {"remote_https", "xml_import_only", "werss_service", "unknown"}):
                raise ValueError("冻结订阅元数据不合法")
        if len({row["source_id"] for row in subs}) != len(subs) or ("subscriptions" not in ids and subs):
            raise ValueError("冻结订阅身份重复或未选中")
        for row in frozen["methods"]:
            if row["subscription_source_ids"] != ([source["source_id"] for source in subs] if row["id"] == "subscriptions" else []):
                raise ValueError("冻结订阅引用与来源清单不匹配")
        if digest({k: value for k, value in frozen.items() if k != "sha256"}) != frozen["sha256"]:
            raise ValueError("冻结补充采集配置校验失败")
        return _copy(frozen)

    def collect(self, scope, frozen, private_dir, callbacks=None):
        frozen = self.validate(frozen)
        private_dir = Path(private_dir).resolve()
        if not private_dir.is_relative_to(self.root / ".private-social") or private_dir == self.root / ".private-social":
            raise ValueError("补充采集必须使用独立私有目录")
        if not isinstance(scope, dict) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(scope.get("day"))):
            raise ValueError("日报日期必需")
        target = date.fromisoformat(scope["day"])
        start = datetime.combine(target, datetime.min.time(), tzinfo=CN)
        observed = _stamp(scope.get("scope_as_of"))
        if not observed or observed <= start:
            raise ValueError("日报需要非未来的有效观察截止时间")
        end = min(start + timedelta(days=1), observed)
        tickers = scope.get("etf_tickers", [])
        if not isinstance(tickers, list) or not tickers or not re.fullmatch(r"\d{6}\.(SZ|SH)", str(tickers[0])):
            raise ValueError("明确ETF身份必需")
        spec = {"symbol": tickers[0], "day": target.isoformat(), "publication_window_start": start.isoformat(),
                "publication_window_end": end.isoformat(), "frozen": frozen,
                "official_documents": []}
        # Only pre-existing official-link metadata is reusable. No holdings/profile
        # refresh is performed here and a link is never an unread PDF's body.
        profile = scope.get("news_profile") or {}
        if isinstance(profile, dict) and isinstance(profile.get("official_documents"), list):
            spec["official_documents"] = profile["official_documents"][:10]
        basis = scope.get("holdings_basis") or {}
        if isinstance(basis, dict) and basis.get("source_url"):
            from backend.adapters.etf_authoritative import safe_public_url
            link = safe_public_url(basis["source_url"], official=True)
            if link and not any(row.get("url") == link for row in spec["official_documents"] if isinstance(row, dict)):
                spec["official_documents"].append({"title": "ETF 已披露持仓原始文件（目录入口）", "url": link,
                                                  "published_at": basis.get("published_at"), "source_sha256": basis.get("source_sha256"),
                                                  "body_status": "existing_official_link_metadata_not_fetched"})
        private_dir.mkdir(parents=True, exist_ok=True)
        methods, materials, runtimes, heat_exclusions, candidate_count = [], [], {}, [], 0
        heat_policy = frozen.get("social_heat_policy")
        def on_runtime(event):
            runtimes[event["method_id"]] = event.get("reaped") is True
            if callable(callbacks):
                callbacks(event)
        for method in frozen["methods"]:
            identity = method["id"]
            if identity in {"weibo", "xiaohongshu"}:
                methods.append({"id": identity, "label": method["label"], "status": "needs_browser_collection",
                                "returned": None, "attempted": 0, "description": method["description"], "coverage_complete": False})
                continue
            if not self.enabled:
                methods.append({"id": identity, "label": method["label"], "status": "execution_disabled", "returned": None, "attempted": 0, "coverage_complete": False})
                continue
            try:
                result = self.executor(identity, spec, private_dir / identity) if self._custom_executor else self._execute(identity, spec, private_dir / identity, callbacks=on_runtime)
                safe_methods, safe_materials = self._normalize(identity, result, start, end)
                candidate_count += len(safe_materials)
                if candidate_count > 150:
                    raise ValueError("补充候选超出总量上限")
                if identity in HEAT_METHOD_MAP and heat_policy is not None:
                    safe_materials, exclusions, heat_counts = self._filter_social(identity, safe_materials, heat_policy)
                    safe_methods["heat_counts"] = heat_counts
                    safe_methods["returned"] = len(safe_materials) if safe_methods["returned"] is not None else None
                    heat_exclusions.extend(exclusions)
                    if heat_counts["candidate_count"] and not safe_materials and safe_methods["status"] not in ERROR_CODES[2:]:
                        safe_methods["status"] = "no_daily_discussion_passed_heat_and_date"
                else:
                    for material in safe_materials:
                        material.pop("_heat_captured_at", None)
                methods.append({"id": identity, "label": method["label"], **safe_methods})
                materials.extend(safe_materials)
            except ChannelWorkerNotIdle:
                # Never continue to another source/model when termination is
                # unknown. The coordinator owns recovery through callbacks.
                raise
            except (Exception,) as exc:
                code = "worker_timeout" if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) else "isolated_runtime_unavailable" if isinstance(exc, FileNotFoundError) else "worker_or_provenance_failed"
                methods.append({"id": identity, "label": method["label"], "status": code, "returned": None, "attempted": None, "coverage_complete": False})
        if len(materials) > 150:
            raise ValueError("补充材料超出总量上限")
        seen, unique, duplicate_bodies = set(), [], {}
        for material in materials:
            key = material["id"]
            if key in seen:
                continue
            seen.add(key)
            fingerprint = material["body_hash"] if material["body"] else None
            material["duplicate_of"] = duplicate_bodies.get(fingerprint) if fingerprint else None
            if fingerprint:
                duplicate_bodies.setdefault(fingerprint, key)
            unique.append(material)
        omitted, displayed, size = [], [], 0
        display_budget = min(1_300_000, MAX_PUBLIC_BYTES - len(pack(heat_exclusions).encode()) - len(pack(methods).encode()) - 30_000)
        for row in unique:
            row_size = len(pack(row).encode())
            reason = "body_over_display_limit" if len(row["body"]) > 60_000 else "display_material_limit" if len(displayed) >= 60 else "display_byte_budget" if size + row_size > display_budget else None
            if reason:
                omitted.append({"id": row["id"], "method_id": row["method_id"], "body_hash": row["body_hash"], "body_chars": len(row["body"]), "reason": reason})
            else:
                displayed.append(row)
                size += row_size
        result = {"schema_version": VERSION, "day": target.isoformat(), "sector_id": scope.get("sector_id"),
                  "etf_tickers": [tickers[0]], "configuration_hash": frozen["sha256"],
                  "publication_window_start": start.isoformat(), "publication_window_end": end.isoformat(),
                  "window_boundary": "start_inclusive_end_exclusive", "methods": methods, "materials": displayed, "omitted_materials": omitted,
                  "counts": {"captured_materials": len(unique), "unique_nonempty_bodies": len(duplicate_bodies),
                             "published_today": sum(row["publication_status"] == "published_in_day" for row in unique),
                             "pending_publication": sum(row["publication_status"] == "publication_pending" for row in unique),
                             "outside_day": sum(row["publication_status"] == "outside_day" for row in unique),
                             "uncollected_methods": sum(row["returned"] is None for row in methods), "displayed_materials": len(displayed), "display_omitted_materials": len(omitted)},
                  "research_denominator_eligible": False, "model_calls": 0, "coverage_complete": False,
                  "fresh_feed_requests": 0, "audio_requests": 0,
                  "publication_policy": "supplements_are_not_verified_primary_news_events_or_research_denominator", "source_tools_idle": all(runtimes.values()),
                  "heat_policy": heat_policy, "heat_exclusions": heat_exclusions}
        if len(pack(result).encode()) > MAX_RESULT_BYTES:
            raise ValueError("补充材料超过保存上限")
        return self.public_result(result)

    @staticmethod
    def _filter_social(identity, rows, policy):
        """Filter a daily candidate sample; full worker files stay untouched."""
        selected, excluded = [], []
        counts = {"candidate_count": len(rows), "selected": 0, "below_threshold": 0,
                  "counts_missing": 0, "publication_not_in_day": 0}
        for row in rows:
            assessment = assess_social_heat(HEAT_METHOD_MAP[identity], row.get("engagement"), policy)
            # Counters are a capture-time snapshot, never their publication-time
            # value. _normalize preserves the adapter's native observation clock.
            row.update(assessment, heat_captured_at=row.pop("_heat_captured_at", None))
            reason = ("publication_not_in_day" if row["publication_status"] != "published_in_day" else
                      "heat_counts_missing" if assessment["heat_status"] == "counts_missing" else
                      "below_heat_threshold" if assessment["heat_status"] == "below_threshold" else None)
            if reason is None:
                counts["selected"] += 1
                selected.append(row)
                continue
            counts[{"publication_not_in_day": "publication_not_in_day", "heat_counts_missing": "counts_missing", "below_heat_threshold": "below_threshold"}[reason]] += 1
            metadata = {key: row.get(key) for key in ("id", "method_id", "source_name", "title", "url", "engagement",
                        "captured_at", "body_hash", "publication_status", "published_at", "published_date", "edited_at",
                        "body_complete", "heat_status", "heat_thresholds", "heat_captured_at")}
            excluded.append({**metadata, "reason": reason})
        return selected, excluded, counts

    @staticmethod
    def public_result(value):
        """Strict safe readback of saved supplemental results, including bodies."""
        if not isinstance(value, dict) or len(pack(value).encode()) > MAX_PUBLIC_BYTES or value.get("schema_version") != VERSION:
            raise ValueError("补充材料公开结果超限或版本不一致")
        expected = {"schema_version", "day", "sector_id", "etf_tickers", "configuration_hash", "publication_window_start", "publication_window_end", "window_boundary", "methods", "materials", "omitted_materials", "counts", "research_denominator_eligible", "model_calls", "coverage_complete", "fresh_feed_requests", "audio_requests", "publication_policy", "source_tools_idle"}
        if set(value) not in (expected, expected | {"heat_policy", "heat_exclusions"}) or value.get("research_denominator_eligible") is not False or value.get("model_calls") != 0:
            raise ValueError("补充材料公开字段不一致")
        heat_policy = value.get("heat_policy")
        if heat_policy is not None:
            validate_social_heat_policy(heat_policy)
        rows = value.get("materials")
        if not isinstance(rows, list) or len(rows) > 60 or not isinstance(value.get("methods"), list) or len(value["methods"]) > len(METHODS):
            raise ValueError("补充材料公开条目上限")
        allowed_material = {"source_name", "source_kind", "title", "url", "body", "body_hash", "body_complete", "published_at", "published_date", "edited_at", "captured_at", "available_at", "publication_basis", "engagement", "search_excerpt", "body_fetch_status", "subscription_source_id", "publisher_reported", "original_publisher", "id", "method_id", "publication_status", "text_verification", "original_response_hash_verified", "exact_original_text_verified", "media_processing_status", "research_denominator_eligible", "narrative_accepted", "ETF_exposure_verified", "model_calls", "duplicate_of"}
        for row in rows:
            heat_fields = {"heat_status", "heat_thresholds", "heat_captured_at"}
            fields = allowed_material
            if isinstance(row, dict) and row.get("method_id") in OPENCLI_METHODS:
                fields = allowed_material | {"raw_sha256", "publication_precision", "published_at_reported"}
                if (row.get("body_complete") is not False or (row.get("raw_sha256") is not None
                        and not re.fullmatch(r"[a-f0-9]{64}", str(row["raw_sha256"])))):
                    raise ValueError("OpenCLI 补充材料的正文口径或原件标识不一致")
            if (not isinstance(row, dict) or set(row) not in (fields, fields | heat_fields) or row.get("method_id") not in METHODS
                    or not isinstance(row.get("body"), str) or len(row["body"]) > 60_000
                    or sha256(row["body"].encode("utf8")).hexdigest() != row.get("body_hash")
                    or row.get("research_denominator_eligible") is not False or row.get("model_calls") != 0):
                raise ValueError("补充材料正文或字段不一致")
            if row.get("url") is not None:
                from backend.product.etf_onboarding import safe_url
                if safe_url(row["url"]) != row["url"]:
                    raise ValueError("补充材料来源链接不安全")
            if row["method_id"] in HEAT_METHOD_MAP and heat_policy is not None:
                assessment = assess_social_heat(HEAT_METHOD_MAP[row["method_id"]], row.get("engagement"), heat_policy)
                if (row.get("publication_status") != "published_in_day" or assessment["heat_status"] != "passed"
                        or any(row.get(key) != val for key, val in assessment.items())
                        or set(row) != fields | heat_fields
                        or row.get("heat_captured_at") is not None and not _stamp(row["heat_captured_at"])):
                    raise ValueError("公开社交材料未满足当日热度门槛")
            elif set(row) != fields:
                raise ValueError("未应用热度规则的材料不能声称已筛选")
        exclusions = value.get("heat_exclusions", [])
        allowed_exclusion = {"id", "method_id", "source_name", "title", "url", "engagement", "captured_at", "body_hash", "publication_status", "published_at", "published_date", "edited_at", "body_complete", "heat_status", "heat_thresholds", "heat_captured_at", "reason"}
        if not isinstance(exclusions, list) or len(exclusions) > 150 or (heat_policy is None and exclusions):
            raise ValueError("社交排除回执字段不一致")
        for row in exclusions:
            if (not isinstance(row, dict) or set(row) != allowed_exclusion or row.get("method_id") not in HEAT_METHOD_MAP
                    or not re.fullmatch(r"daily-material-[a-f0-9]{24}", str(row.get("id")))
                    or not re.fullmatch(r"[a-f0-9]{64}", str(row.get("body_hash")))
                    or not isinstance(row.get("title"), str) or len(row["title"]) > 500
                    or row.get("publication_status") not in {"published_in_day", "outside_day", "publication_pending"}):
                raise ValueError("社交排除回执不合法")
            from backend.product.etf_onboarding import safe_url
            if row.get("url") is not None and safe_url(row["url"]) != row["url"]:
                raise ValueError("社交排除链接不安全")
            engagement = row.get("engagement")
            if (not isinstance(engagement, dict) or set(engagement) != {"comments", "likes", "reposts", "views"}
                    or any(val is not None and (type(val) is not int or val < 0) for val in engagement.values())):
                raise ValueError("社交排除计数不合法")
            assessment = assess_social_heat(HEAT_METHOD_MAP[row["method_id"]], engagement, heat_policy)
            reason = ("publication_not_in_day" if row["publication_status"] != "published_in_day" else
                      "heat_counts_missing" if assessment["heat_status"] == "counts_missing" else
                      "below_heat_threshold" if assessment["heat_status"] == "below_threshold" else None)
            if reason is None or row["reason"] != reason or any(row.get(key) != val for key, val in assessment.items()):
                raise ValueError("社交排除原因与门槛不一致")
            if row.get("heat_captured_at") is not None and not _stamp(row["heat_captured_at"]):
                raise ValueError("社交热度快照时间不合法")
        allowed_method = {"id", "label", "status", "returned", "attempted", "description", "coverage_complete", "source_receipts", "heat_counts"}
        for row in value["methods"]:
            if not isinstance(row, dict) or set(row) - allowed_method or row.get("id") not in METHODS or row.get("label") != LABELS[row["id"]]:
                raise ValueError("补充材料方法回执字段不一致")
            if "heat_counts" in row:
                counts = row["heat_counts"]
                if (row["id"] not in HEAT_METHOD_MAP or heat_policy is None or not isinstance(counts, dict)
                        or set(counts) != {"candidate_count", "selected", "below_threshold", "counts_missing", "publication_not_in_day"}
                        or any(type(val) is not int or val < 0 for val in counts.values())
                        or counts["candidate_count"] != sum(counts[k] for k in counts if k != "candidate_count")):
                    raise ValueError("社交热度筛选计数不一致")
            for receipt in row.get("source_receipts", []):
                if not isinstance(receipt, dict) or set(receipt) - {"source_id", "status", "query", "returned", "attempted", "sort_requested", "provider_sort_verified", "subscription_source_id", "coverage_complete", "query_ids", "unqueried_query_ids"}:
                    raise ValueError("补充材料来源回执字段不一致")
        return _copy(value)

    def _normalize(self, identity, result, start, end):
        from backend.product.etf_onboarding import ETFOnboarding, normalize_record
        if not isinstance(result, dict) or len(pack(result).encode()) > MAX_RESULT_BYTES or result.get("model_calls", 0) != 0:
            raise ValueError("采集结果需要有界、无模型调用的对象")
        group = "subscription_rss" if identity == "subscriptions" else identity
        if identity == "subscriptions":
            from backend.product.sector_news_channels_worker import verify_saved_subscription_records
            verify_saved_subscription_records(self.root, result)
        # This checks saved response bytes, not a per-body exact-text proof.
        proofs = ETFOnboarding._raw_proofs(SimpleNamespace(root=self.root), result, group)
        summaries, rows = ETFOnboarding._normalize_group(SimpleNamespace(), result, group)
        known = bool(rows) or any(row["returned"] is not None for row in summaries)
        output = []
        for raw in rows:
            published, captured, available = (_stamp(raw.get(k)) for k in ("published_at", "captured_at", "available_at"))
            future = bool(published and (not captured or published > captured))
            publication_verified = identity in {"x", "xueqiu", "subscriptions"} or raw.get("publication_basis") == "search_full_second_plus_page_minute_agreement_AsiaShanghai"
            if identity in OPENCLI_METHODS:
                publication_verified = bool(published and raw.get("publication_basis") == "opencli_exact_datetime")
            status = "publication_pending" if not published or future or not publication_verified else "published_in_day" if start <= published < end else "outside_day"
            safe = {key: raw.get(key) for key in ("source_name", "source_kind", "title", "url", "body", "body_hash", "body_complete", "published_at", "published_date", "edited_at", "captured_at", "available_at", "publication_basis", "engagement", "search_excerpt", "body_fetch_status", "subscription_source_id", "publisher_reported", "original_publisher")}
            matching_response = raw.get("raw_sha256") in {proof["sha256"] for proof in proofs}
            safe.update(id="daily-material-" + digest([identity, raw["source_identity"], raw["body_hash"], raw.get("url")])[:24],
                        method_id=identity, publication_status=status,
                        text_verification="exact_saved_feed_original_verified" if identity == "subscriptions" and matching_response else "adapter_normalized_body_with_saved_response_hash" if matching_response else "adapter_normalized_candidate_not_original_verified",
                        original_response_hash_verified=matching_response, exact_original_text_verified=identity == "subscriptions" and matching_response,
                        media_processing_status="excluded_images_and_audio", research_denominator_eligible=False,
                        narrative_accepted=False, ETF_exposure_verified=False, model_calls=0)
            if identity in OPENCLI_METHODS:
                safe.update({key: raw.get(key) for key in ("raw_sha256", "publication_precision", "published_at_reported")})
            if identity in HEAT_METHOD_MAP:
                safe["_heat_captured_at"] = raw.get("heat_observed_at") or raw.get("captured_at")
            # RSS has already been recovered from the saved XML by the worker;
            # its payload/body/hash will be rechecked there, never by a raw SHA alone.
            if identity == "subscriptions" and result.get("exact_originals_verified") is not True:
                raise ValueError("保存的RSS原文逐条回读证据缺失")
            if identity == "subscriptions" and not proofs and safe["body"]:
                raise ValueError("保存的RSS原始XML缺失")
            output.append(safe)
        source_receipts = [{key: row.get(key) for key in ("source_id", "status", "query", "returned", "attempted", "sort_requested", "provider_sort_verified", "subscription_source_id", "coverage_complete")} for row in summaries]
        extras = result.get("channel_receipts", [])
        # Worker extra receipts are controlled status and count projections only.
        for extra in extras[:8] if isinstance(extras, list) else []:
            if isinstance(extra, dict):
                source_receipts.append({key: extra.get(key) for key in ("source_id", "status", "returned", "attempted", "query_ids", "unqueried_query_ids") if key in extra})
        status = "captured_bounded_supplement" if output else "verified_empty_bounded_sample" if known else "not_collected_or_unavailable"
        if source_receipts and all(row.get("status") in {"not_selected", "no_eligible_subscriptions", "blocked_profile_unavailable", "no_compatible_literal_queries"} for row in source_receipts):
            status = source_receipts[0]["status"]
        if identity in OPENCLI_METHODS and not any(row["body"] for row in output):
            status = next((row["status"] for row in source_receipts if row.get("status") in ERROR_CODES[2:]), status)
        return {"status": status, "returned": len(output) if known else None,
                "attempted": sum(row["attempted"] for row in summaries if type(row.get("attempted")) is int) if any(type(row.get("attempted")) is int for row in summaries) else None,
                "source_receipts": source_receipts, "coverage_complete": False}, output

    def _execute(self, identity, spec, private_dir, callbacks=None):
        if identity not in {"authority", "xueqiu", "x", "subscriptions", *OPENCLI_METHODS}:
            raise ValueError("后台采集方式不支持")
        private_dir = Path(private_dir).resolve()
        if not private_dir.is_relative_to(self.root / ".private-social"):
            raise ValueError("采集工作目录必须在私有区")
        interpreter = Path(sys.executable) if identity in OPENCLI_METHODS else self.root / (".venv-x" if identity == "x" else ".venv-data") / "Scripts/python.exe"
        if not interpreter.is_file():
            raise FileNotFoundError("isolated_runtime_unavailable")
        private_dir.mkdir(parents=True, exist_ok=True)
        spec_path, result_path = private_dir / "worker-spec.json", private_dir / "worker-result.json"
        if result_path.exists():
            raise ValueError("不自动重复执行已存在的采集任务")
        spec_path.write_text(pack(spec), encoding="utf8")
        with (private_dir / "worker.stdout.log").open("wb") as out, (private_dir / "worker.stderr.log").open("wb") as err:
            options = {"cwd": str(self.root), "stdout": out, "stderr": err}
            if os.name == "nt":
                options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                options["start_new_session"] = True
            proc = subprocess.Popen([str(interpreter), "-m", "backend.product.sector_news_channels_worker", "--method", identity,
                                     "--spec", str(spec_path), "--output", str(result_path)], **options)
            from backend.collection.store import process_identity
            runtime_identity = process_identity(proc.pid)
            try:
                if callable(callbacks):
                    callbacks({"type": "channel_runtime", "method_id": identity, "identity": runtime_identity, "reaped": False})
                code = proc.wait(timeout={"authority": 300, "xueqiu": 180, "x": 150, "subscriptions": 60}.get(identity, 180))
            except BaseException as exc:
                if proc.poll() is None:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
                    else:
                        import signal
                        os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=15)
                if isinstance(exc, subprocess.TimeoutExpired):
                    raise TimeoutError("owned_worker_deadline") from None
                raise
            finally:
                reaped = proc.poll() is not None
                try:
                    if callable(callbacks):
                        callbacks({"type": "channel_runtime", "method_id": identity, "identity": runtime_identity, "reaped": reaped})
                finally:
                    if not reaped:
                        raise ChannelWorkerNotIdle("source_worker_termination_unconfirmed")
        if code or not result_path.is_file() or result_path.stat().st_size > MAX_RESULT_BYTES:
            raise RuntimeError("worker_result_unavailable")
        return json.loads(result_path.read_text(encoding="utf8"))
