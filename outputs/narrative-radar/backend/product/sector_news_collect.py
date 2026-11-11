"""Explicit bounded sector-news runs, separate from all research denominators.

Frozen plans only select existing authority routes. Imports, tags and arbitrary
URLs never become executable routes. Raw provider results stay private; public
responses are projections, and captured text is not certified full-text/truth.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import threading
from urllib.parse import urlsplit
from uuid import uuid4

from backend.adapters.etf_authoritative import (ETFAuthoritative, AUTHORITY_LABELS,
    ARTICLE_REDIRECT_POLICY, observed_article_redirect, observed_article_url)
from backend.collection.store import process_identity
from backend.product.etf_onboarding import safe_url, stamp
from backend.product.sector_news_plan import (VERSION, VERSION_LIMITS, VERSION_LABELS,
    PROFILES, SECTOR_QUERIES_V3)

CN = timezone(timedelta(hours=8))
SOURCES = {"media-csb": "中国证券报", "media-ssb": "上海证券报",
           "media-stcn": "证券时报", "media-zqrb": "证券日报"}
PUBLISHER_LABELS = {key: [label] for key, label in SOURCES.items()}
PUBLISHER_LABELS["media-ssb"] = ["上海证券报", "上海证券报·中国证券网"]
TERMINAL = {"completed", "partial", "failed", "interrupted"}
MAX_BODY_REQUESTS = 8
MAX_BODY_PER_TASK = 2
MAX_RESULT_BYTES = 12_000_000
SAFE_FAILURES = {"auth_required", "access_denied", "rate_limited", "redirect_not_followed",
    "http_error_no_retry", "transport_error_no_retry", "response_size_exceeded",
    "invalid_search_schema", "article_parse_failed_no_retry", "partial_article_parse_failure",
    "body_budget_exhausted", "article_candidate_budget_exhausted", "skipped_after_same_source_failure", "skipped_after_host_failure",
    "executor_failed", "invalid_executor_result", "interrupted_no_automatic_retry"}
STOP_FAILURES = {"auth_required", "access_denied", "rate_limited", "redirect_not_followed",
                 "transport_error_no_retry", "http_error_no_retry"}
_ACTIVE = {}
_GUARD = threading.RLock()


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(value.encode("utf8") if isinstance(value, str) else value).hexdigest()


def now():
    return datetime.now(CN).isoformat()


def _id(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(re.escape(prefix) + r"[a-f0-9]{32}", value):
        raise ValueError("板块采集身份不合法")
    return value


def _text(value, cap):
    return value[:cap] if isinstance(value, str) else None


def _safe_count(value):
    return value if type(value) is int and 0 <= value <= 1_000_000 else None


def _hash(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) else None


def _validate_plan(plan):
    if not isinstance(plan, dict):
        raise ValueError("冻结计划不存在")
    _id(plan.get("plan_id"), "sector-plan-")
    original = {k: v for k, v in plan.items() if k != "hash"}
    if plan.get("hash") != digest(pack(original)):
        raise ValueError("冻结计划哈希检查失败")
    tasks = plan.get("tasks")
    if not isinstance(tasks, list) or len(tasks) != 4:
        raise ValueError("本阶段仅支持冻结的四报四任务")
    seen = set()
    schema = plan.get("schema_version")
    if schema not in {"sector-news-plan-v1", "sector-news-plan-v2", VERSION}:
        raise ValueError("冻结计划版本不受支持")
    for task in tasks:
        sid = task.get("source_id") if isinstance(task, dict) else None
        if (sid not in SOURCES or sid in seen or task.get("publisher") != SOURCES[sid]
                or task.get("adapter") != "authority_news" or task.get("route_status") != "approved"
                or task.get("state") != "pending"):
            raise ValueError("计划包含未经批准的采集路由")
        seen.add(sid)
        expected_labels = VERSION_LABELS[schema][sid] if schema in VERSION_LABELS else [task["publisher"]]
        if (schema in VERSION_LABELS and task.get("accepted_publisher_labels") != expected_labels
                or schema == "sector-news-plan-v1" and task.get("accepted_publisher_labels", expected_labels) != expected_labels):
            raise ValueError("冻结计划来源标签映射不合法")
        query = task.get("query")
        task_id = task.get("id")
        if (not isinstance(query, str) or not 1 <= len(query.strip()) <= 40
                or re.search(r"[\x00-\x1f]", query)
                or not isinstance(task_id, str) or not re.fullmatch(r"task-0[1-4]", task_id)
                or task.get("task_id", task_id) != task_id):
            raise ValueError("计划任务身份或查询不合法")
    if len({t["id"] for t in tasks}) != 4:
        raise ValueError("计划任务身份重复")
    window = plan.get("window", {})
    start, cutoff = stamp(window.get("start")), stamp(window.get("cutoff"))
    if not start or not cutoff or datetime.fromisoformat(start) >= datetime.fromisoformat(cutoff):
        raise ValueError("观察窗需要有效的起止时钟")
    limits = plan.get("limits", {})
    expected_limits = VERSION_LIMITS[schema]
    if (window.get("timezone") != "Asia/Shanghai" or limits.get("manual_only") is not True
            or limits.get("max_tasks") != 4 or limits.get("pages_per_query") != 2
            or limits.get("page_size") != 10 or limits.get("max_body_requests") != expected_limits["max_body_requests"]
            or limits.get("max_body_requests_per_task") != expected_limits["max_body_requests_per_task"]
            or limits.get("research_denominator_eligible") is not False):
        raise ValueError("冻结计划采集限额与本阶段执行器不一致")
    if schema == VERSION:
        profile = next((p for p in PROFILES if p["sector_id"] == plan.get("sector_id")), None)
        if (profile is None or plan.get("profile") != profile or plan.get("profile_version") != 3
                or limits != expected_limits
                or any(t["query"] != SECTOR_QUERIES_V3[profile["sector_id"]][t["source_id"]] for t in tasks)):
            raise ValueError("冻结计划v3口径或查询未经批准")
    elif "article_redirect_policy" in limits or "max_article_candidates_per_task" in limits:
        raise ValueError("旧冻结计划不能启用新正文策略")
    return json.loads(pack(plan))


class _BoundedAuthority(ETFAuthoritative):
    """Reuse the guarded transport/parser, with a shared explicit body budget."""
    def __init__(self, root, context):
        policy = context.get("limits", {}).get("article_redirect_policy")
        if policy:
            super().__init__(root, article_redirect_policy=policy)
        else:
            super().__init__(root)
        self.private = Path(context["task_private"]) / "adapter"
        self.context = context
        self.task_body_count = 0
        self.article_codes = set()
        self.article_hop_count = 0

    def publisher_filter_label(self, reported):
        if (reported in self.context.get("accepted_publisher_labels", [])
                and self.context.get("task_publisher") in AUTHORITY_LABELS):
            return self.context["task_publisher"]
        return reported

    def _request_article(self, url, directory, receipts):
        self.article_hop_count = 0
        raw, receipt = super()._request_article(url, directory, receipts)
        if receipt.get("status") in STOP_FAILURES:
            self.context["stopped_hosts"].update((urlsplit(url).hostname, urlsplit(receipt["url"]).hostname))
        return raw, receipt

    def _request(self, url, operation, directory, receipts):
        host = urlsplit(url).hostname
        limits = self.context.get("limits", {})
        reason = None
        if host in self.context["stopped_hosts"]:
            reason = "skipped_after_host_failure"
        if operation == "authority_news_body":
            self.article_hop_count += 1
            code = urlsplit(url).path
            candidate_cap = limits.get("max_article_candidates_per_task")
            if candidate_cap is not None and code not in self.article_codes and len(self.article_codes) >= candidate_cap:
                reason = "article_candidate_budget_exhausted"
            if (self.task_body_count >= limits.get("max_body_requests_per_task", MAX_BODY_PER_TASK)
                    or self.context["body_requests"] >= limits.get("max_body_requests", MAX_BODY_REQUESTS)):
                reason = "body_budget_exhausted"
        if reason:
            receipt = {"sequence": len(receipts) + 1, "operation": operation, "url": url,
                       "requested_at": now(), "captured_at": now(), "status": reason,
                       "http_status": None, "bytes": 0, "response_sha256": digest(b""),
                       "private_response_file": f"raw/{len(receipts) + 1:03d}.raw",
                       "network_requested": False}
            target = directory / receipt["private_response_file"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"")
            receipts.append(receipt)
            return None, receipt
        if operation == "authority_news_body":
            self.article_codes.add(urlsplit(url).path)
            self.task_body_count += 1
            self.context["body_requests"] += 1
        raw, receipt = super()._request(url, operation, directory, receipts)
        receipt["network_requested"] = True
        intermediate_redirect = (operation == "authority_news_body" and self.article_hop_count == 1
            and self.article_redirect_policy == ARTICLE_REDIRECT_POLICY
            and receipt.get("http_status") in (301, 302, 303, 307, 308)
            and receipt["status"] == "redirect_not_followed"
            and observed_article_redirect(url, receipt.get("redirect_location")) is not None)
        if receipt["status"] in STOP_FAILURES and not intermediate_redirect:
            self.context["stopped_hosts"].add(host)
        return raw, receipt


class SectorNewsCollector:
    def __init__(self, root, plans, path=None, executor=None):
        self.root = Path(root).resolve()
        self.path = Path(path).resolve() if path else self.root / ".private-social/sector-news/runs.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.private = self.path.parent / "runs"
        self.private.mkdir(parents=True, exist_ok=True)
        self.plans = plans
        self.executor = executor or self._execute
        self.owner = "sector-owner-" + uuid4().hex
        self.identity = process_identity()
        self.lock = threading.RLock()
        with self.db() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS sector_runs(
                run_id TEXT PRIMARY KEY, plan_id TEXT NOT NULL UNIQUE,
                payload TEXT NOT NULL, payload_hash TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS sector_tasks(
                run_id TEXT NOT NULL,task_id TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL,
                PRIMARY KEY(run_id,task_id));
              CREATE TABLE IF NOT EXISTS sector_documents(
                run_id TEXT NOT NULL,document_id TEXT NOT NULL,body TEXT NOT NULL,
                body_hash TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL,
                PRIMARY KEY(run_id,document_id));
              CREATE TABLE IF NOT EXISTS sector_events(
                id INTEGER PRIMARY KEY,run_id TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS sector_document_hits(
                run_id TEXT NOT NULL,document_id TEXT NOT NULL,hit_hash TEXT NOT NULL,
                payload TEXT NOT NULL,PRIMARY KEY(run_id,document_id,hit_hash));
              CREATE TRIGGER IF NOT EXISTS sector_documents_no_update BEFORE UPDATE ON sector_documents
                BEGIN SELECT RAISE(ABORT,'Immutable sector document'); END;
              CREATE TRIGGER IF NOT EXISTS sector_documents_no_delete BEFORE DELETE ON sector_documents
                BEGIN SELECT RAISE(ABORT,'Immutable sector document'); END;
              CREATE TRIGGER IF NOT EXISTS sector_events_no_update BEFORE UPDATE ON sector_events
                BEGIN SELECT RAISE(ABORT,'Immutable sector receipt'); END;
              CREATE TRIGGER IF NOT EXISTS sector_events_no_delete BEFORE DELETE ON sector_events
                BEGIN SELECT RAISE(ABORT,'Immutable sector receipt'); END;
              CREATE TRIGGER IF NOT EXISTS sector_document_hits_no_update BEFORE UPDATE ON sector_document_hits
                BEGIN SELECT RAISE(ABORT,'Immutable sector hit'); END;
              CREATE TRIGGER IF NOT EXISTS sector_document_hits_no_delete BEFORE DELETE ON sector_document_hits
                BEGIN SELECT RAISE(ABORT,'Immutable sector hit'); END;""")
        self._recover()

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _read(row):
        if row is None or digest(row["payload"]) != row["payload_hash"]:
            raise ValueError("板块采集回执缺失或哈希检查失败")
        return json.loads(row["payload"])

    def _save_run(self, db, value):
        raw = pack(value)
        db.execute("UPDATE sector_runs SET payload=?,payload_hash=? WHERE run_id=?",
                   (raw, digest(raw), value["run_id"]))
        event = pack({"status": value["status"], "at": now(), "plan_hash": value["plan_hash"],
                      "reason": value.get("failure_code")})
        db.execute("INSERT INTO sector_events(run_id,payload,payload_hash) VALUES(?,?,?)",
                   (value["run_id"], event, digest(event)))

    def _recover(self):
        with _GUARD, self.lock, self.db() as db:
            for row in db.execute("SELECT * FROM sector_runs").fetchall():
                value = self._read(row)
                key = (str(self.path), value["run_id"])
                if value["status"] in TERMINAL or key in _ACTIVE:
                    continue
                owner = value.get("process_identity", {})
                try:
                    actual = process_identity(owner.get("pid")) if owner.get("pid") else {}
                except Exception:
                    actual = {"state": "unknown"}
                # Another still-live process may own this exact run. Never
                # duplicate it or declare its in-flight requests cancelled.
                if (actual.get("state") == "live" and owner.get("born") is not None
                        and actual.get("born") == owner.get("born")
                        and owner.get("pid") != self.identity.get("pid")):
                    continue
                dead = actual.get("state") in {"absent", "terminal"}
                reused = (actual.get("born") is not None and owner.get("born") is not None
                          and actual.get("born") != owner.get("born"))
                same_coordinator = owner.get("pid") == self.identity.get("pid")
                if not (dead or reused or same_coordinator):
                    if value.get("failure_code") != "process_identity_uncertain":
                        value.update(manual_review_required=True, failure_code="process_identity_uncertain")
                        self._save_run(db, value)
                    continue
                value.update(status="interrupted", finished_at=now(),
                             failure_code="interrupted_no_automatic_retry", manual_review_required=True)
                self._save_run(db, value)
                for task in db.execute("SELECT * FROM sector_tasks WHERE run_id=?", (value["run_id"],)).fetchall():
                    item = self._read(task)
                    if item["status"] in {"queued", "running"}:
                        item.update(status="interrupted", failure_codes=["interrupted_no_automatic_retry"])
                        raw = pack(item)
                        db.execute("UPDATE sector_tasks SET payload=?,payload_hash=? WHERE run_id=? AND task_id=?",
                                   (raw, digest(raw), value["run_id"], item["task_id"]))

    @staticmethod
    def _public_run(value):
        output = {k: value.get(k) for k in ("run_id", "plan_id", "plan_hash", "import_id", "profile",
            "window", "status", "started_at", "finished_at", "failure_code", "manual_review_required",
            "body_requests", "limits", "model_calls", "narratives_created", "research_denominator_eligible")}
        output["limits"] = value.get("limits") or value.get("plan", {}).get("limits")
        if value.get("collection_kind") in {"codex_web_search_reviewed_import", "deepseek_web_search_machine_import"}:
            output["collection_kind"] = value["collection_kind"]
            output["web_import"] = value.get("web_import")
        return output

    def recent(self, limit=10):
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("采集记录列表限额不合法")
        self._recover()
        with self.db() as db:
            return [self._public_run(self._read(row)) for row in db.execute(
                "SELECT * FROM sector_runs ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()]

    def run_reference(self, run_id):
        """Read only the saved run receipt for routing, without source reads.

        No recovery, task/document query, manifest read or acquisition happens
        here. A later view()/document() still performs its full source checks.
        """
        _id(run_id, 'sector-run-')
        db = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            row = db.execute('SELECT * FROM sector_runs WHERE run_id=?', (run_id,)).fetchone()
            value = self._read(row)
        finally:
            db.close()
        if (not isinstance(value, dict) or value.get('run_id') != run_id or value.get('plan_id') != row['plan_id']
                or not isinstance(value.get('plan_hash'), str) or re.fullmatch(r'[a-f0-9]{64}', value['plan_hash']) is None):
            raise ValueError('采集运行引用的身份或计划哈希不一致')
        _id(value['plan_id'], 'sector-plan-')
        from backend.product.sector_news_web_import import profile_binding
        profile_binding(value.get('profile'))
        return {**self._public_run(value), 'reference_kind': 'saved_run_receipt', 'source_evidence_revalidated': False}

    def start(self, plan_id):
        _id(plan_id, "sector-plan-")
        plan = _validate_plan(self.plans.get_plan(plan_id))
        if plan["plan_id"] != plan_id:
            raise ValueError("冻结计划身份不匹配")
        self._recover()
        with _GUARD, self.lock, self.db() as db:
            existing = db.execute("SELECT * FROM sector_runs WHERE plan_id=?", (plan_id,)).fetchone()
            if existing:
                value = self._read(existing)
                if value["plan_hash"] != plan["hash"]:
                    raise ValueError("相同计划身份的内容已经变化")
                return self._public_run(value)
            for row in db.execute("SELECT * FROM sector_runs").fetchall():
                if self._read(row)["status"] not in TERMINAL:
                    raise ValueError("已有手动采集仍在运行，请查看其回执")
            run_id = "sector-run-" + uuid4().hex
            value = {"run_id": run_id, "plan_id": plan_id, "plan_hash": plan["hash"],
                     "import_id": plan.get("import_id"), "profile": plan.get("profile"),
                     "window": plan["window"], "status": "queued", "started_at": now(),
                     "limits": plan["limits"],
                     "finished_at": None, "failure_code": None, "manual_review_required": False,
                     "body_requests": 0,
                     "model_calls": 0, "narratives_created": 0, "research_denominator_eligible": False,
                     "owner": self.owner, "process_identity": self.identity, "plan": plan}
            raw = pack(value)
            db.execute("INSERT INTO sector_runs(run_id,plan_id,payload,payload_hash) VALUES(?,?,?,?)",
                       (run_id, plan_id, raw, digest(raw)))
            for task in plan["tasks"]:
                item = self._task_seed(task)
                raw = pack(item)
                db.execute("INSERT INTO sector_tasks VALUES(?,?,?,?)", (run_id, item["task_id"], raw, digest(raw)))
            worker = threading.Thread(target=self._work, args=(run_id, plan), daemon=True,
                                      name="sector-news-" + run_id[-8:])
            _ACTIVE[(str(self.path), run_id)] = worker
        try:
            worker.start()
        except Exception:
            with _GUARD:
                _ACTIVE.pop((str(self.path), run_id), None)
            self._recover()
            raise ValueError("手动采集未能启动，请查看中断回执") from None
        return self._public_run(value)

    @staticmethod
    def _task_seed(task):
        return {"task_id": task["id"], "source_id": task["source_id"],
                "source_label": task.get("source_label") or task["publisher"],
                "publisher": task["publisher"], "query": task["query"], "status": "queued",
                "accepted_publisher_labels": task.get("accepted_publisher_labels", [task["publisher"]]),
                "candidate_count": None, "captured_text_count": None, "dated_count": None,
                "in_window_count": None, "request_count": None, "provider_rows": None,
                "filtered_publisher_count": None, "failure_codes": [],
                "search_status": None, "body_status": None, "observation_codes": [],
                "research_denominator_eligible": False}

    def _execute(self, task, context):
        context["accepted_publisher_labels"] = task.get("accepted_publisher_labels", [task["publisher"]])
        context["task_publisher"] = task["publisher"]
        client = _BoundedAuthority(self.root, context)
        return client.collect([task["query"]], {"sector_plan_id": context["plan_id"],
            "sector_plan_hash": context["plan_hash"], "run_id": context["run_id"],
            "window": context["window"], "_collection_selection": {
                "media_names": [task["publisher"]], "research_reports": False, "official_documents": False}})

    def _write_task(self, run_id, value):
        raw = pack(value)
        with self.db() as db:
            db.execute("UPDATE sector_tasks SET payload=?,payload_hash=? WHERE run_id=? AND task_id=?",
                       (raw, digest(raw), run_id, value["task_id"]))

    def _work(self, run_id, plan):
        documents, completed, failures = {}, 0, 0
        context = {"run_id": run_id, "plan_id": plan["plan_id"], "plan_hash": plan["hash"],
                   "window": plan["window"], "limits": plan["limits"], "body_requests": 0, "stopped_hosts": set()}
        try:
            with self.db() as db:
                value = self._read(db.execute("SELECT * FROM sector_runs WHERE run_id=?", (run_id,)).fetchone())
                value["status"] = "running"
                self._save_run(db, value)
            for task in plan["tasks"]:
                item = self._task_seed(task)
                item.update(status="running", started_at=now())
                self._write_task(run_id, item)
                directory = self.private / run_id / task["id"]
                directory.mkdir(parents=True, exist_ok=True)
                context["task_private"] = str(directory)
                try:
                    result = self.executor(json.loads(pack(task)), context)
                    pending_documents = json.loads(pack(documents))
                    self._consume(task, result, item, pending_documents, plan["window"], plan["limits"])
                    private_result = pack(result)
                    if len(private_result.encode("utf8")) > MAX_RESULT_BYTES:
                        raise ValueError("oversized")
                    (directory / "result.json").write_text(private_result, encoding="utf8")
                    (directory / "receipt.json").write_text(pack({"result_sha256": digest(private_result),
                        "plan_hash": plan["hash"], "task_id": task["id"], "captured_at": now()}), encoding="utf8")
                    # Commit each task's bodies before moving on. A restart
                    # must retain completed task material, not just its counts.
                    with self.db() as db:
                        self._persist_documents(db, run_id, pending_documents)
                    documents = pending_documents
                    if item["failure_codes"]:
                        item["status"] = "partial" if item["candidate_count"] else "failed"
                        failures += 1
                    else:
                        item["status"] = "completed"
                        completed += 1
                except Exception as exc:
                    item.update(status="failed", failure_codes=["invalid_executor_result" if isinstance(exc, (ValueError, TypeError, KeyError)) else "executor_failed"])
                    failures += 1
                    # Exception text may contain request headers, credentials or
                    # local paths. Store only a closed machine-readable code.
                    (directory / "failure.json").write_text(pack({"status": item["status"],
                        "failure_codes": item["failure_codes"], "at": now()}), encoding="utf8")
                item["finished_at"] = now()
                self._write_task(run_id, item)
                with self.db() as db:
                    progress = self._read(db.execute("SELECT * FROM sector_runs WHERE run_id=?", (run_id,)).fetchone())
                    progress["body_requests"] = context["body_requests"]
                    self._save_run(db, progress)
            with self.db() as db:
                value = self._read(db.execute("SELECT * FROM sector_runs WHERE run_id=?", (run_id,)).fetchone())
                value.update(status="completed" if not failures else "partial" if completed or documents else "failed",
                             finished_at=now(), body_requests=context["body_requests"])
                self._save_run(db, value)
        except Exception:
            with self.db() as db:
                value = self._read(db.execute("SELECT * FROM sector_runs WHERE run_id=?", (run_id,)).fetchone())
                value.update(status="failed", failure_code="executor_failed", finished_at=now(), manual_review_required=True)
                self._save_run(db, value)
        finally:
            from backend.product.news_materials import sync_saved
            sync_saved(self)
            with _GUARD:
                _ACTIVE.pop((str(self.path), run_id), None)

    def _consume(self, task, result, item, documents, window, limits=None):
        max_requests = 7 if (limits or {}).get("article_redirect_policy") == ARTICLE_REDIRECT_POLICY else 5
        if (not isinstance(result, dict) or not isinstance(result.get("records"), list)
                or len(result["records"]) > 20 or not isinstance(result.get("requests"), list)
                or len(result["requests"]) > max_requests or not isinstance(result.get("sources"), list)):
            raise ValueError("有界采集结果结构不合法")
        serialized = pack(result)
        if len(serialized.encode("utf8")) > MAX_RESULT_BYTES:
            raise ValueError("有界采集结果过大")
        sequences = {r.get("sequence"): r for r in result["requests"] if isinstance(r, dict) and type(r.get("sequence")) is int}
        def is_intermediate(r):
            following = sequences.get(r.get("followed_by_sequence"))
            return ((limits or {}).get("article_redirect_policy") == ARTICLE_REDIRECT_POLICY
                and r.get("status") == "redirect_not_followed"
                and r.get("redirect_resolution") == "approved_same_article_host_https_move"
                and isinstance(following, dict) and following.get("redirected_from_sequence") == r.get("sequence")
                and observed_article_redirect(r.get("url"), r.get("redirect_location")) == following.get("url"))
        codes = sorted({r.get("status") for r in result["requests"] + result["sources"]
                        if isinstance(r, dict) and r.get("status") in SAFE_FAILURES and not is_intermediate(r)})
        item["failure_codes"] = codes
        item["request_count"] = sum(r.get("network_requested", True) is True for r in result["requests"] if isinstance(r, dict))
        source = next((r for r in result["sources"] if isinstance(r, dict) and str(r.get("slot", "")).startswith("authority.news.")), {})
        item["provider_rows"] = _safe_count(source.get("provider_rows"))
        item["filtered_publisher_count"] = _safe_count(source.get("filtered_nonselected_publisher_count"))
        observed = {"ok", "verified_empty", "no_selected_publishers_in_bounded_results",
                    "no_authority_candidate_in_bounded_results", "disabled_by_source_selection"} | SAFE_FAILURES
        item["search_status"] = source.get("status") if source.get("status") in observed else "unknown"
        bodies = next((r for r in result["sources"] if isinstance(r, dict) and r.get("slot") == "authority.news_bodies"), {})
        item["body_status"] = bodies.get("status") if bodies.get("status") in observed else "unknown"
        item["observation_codes"] = sorted({status for status in (item["search_status"], item["body_status"])
                                             if status not in {"ok", "unknown"}})
        normal = [self._normalize(row, task, window) for row in result["records"]]
        item.update(candidate_count=len(normal), captured_text_count=sum(bool(row["body"]) for row in normal),
                    dated_count=sum(bool(row["published_at"]) for row in normal),
                    in_window_count=sum(row["window_status"] == "in_window" for row in normal),
                    raw_candidates_preserved=True,
                    candidate_scope="selected_publisher_candidates_with_full_raw_query_responses_preserved")
        for row in normal:
            key = row["document_id"]
            if key in documents:
                if documents[key]["body"] != row["body"]:
                    raise ValueError("候选正文身份冲突")
                documents[key]["hits"].extend(hit for hit in row["hits"] if hit not in documents[key]["hits"])
            else:
                documents[key] = row

    @staticmethod
    def _persist_documents(db, run_id, documents):
        for document_id, doc in documents.items():
            body = doc["body"]
            raw = pack({k: v for k, v in doc.items() if k not in {"body", "hits"}} | {"hits": []})
            existing = db.execute("SELECT * FROM sector_documents WHERE run_id=? AND document_id=?",
                                  (run_id, document_id)).fetchone()
            if existing:
                SectorNewsCollector._document(existing)
                if existing["body_hash"] != digest(body):
                    raise ValueError("新闻正文版本不一致")
            else:
                db.execute("INSERT INTO sector_documents VALUES(?,?,?,?,?,?)",
                           (run_id, document_id, body, digest(body), raw, digest(raw)))
            for hit in doc["hits"]:
                payload = pack(hit)
                db.execute("INSERT OR IGNORE INTO sector_document_hits VALUES(?,?,?,?)",
                           (run_id, document_id, digest(payload), payload))

    @staticmethod
    def _normalize(row, task, window):
        if not isinstance(row, dict) or row.get("platform") != "news":
            raise ValueError("本阶段仅接受新闻候选")
        body = row.get("body", "")
        if not isinstance(body, str) or len(body) > 100_000 or row.get("body_hash") != digest(body):
            raise ValueError("新闻候选正文哈希不匹配")
        label = row.get("publisher_reported") or row.get("source_name")
        if label not in task.get("accepted_publisher_labels", [task["publisher"]]):
            raise ValueError("候选来源未命中冻结任务")
        identity = _text(row.get("source_identity") or row.get("id"), 200)
        if not identity:
            raise ValueError("候选来源身份缺失")
        url = safe_url(row.get("url"))
        article_id = "sector-article-" + digest(pack([url or identity]))[:24]
        document_id = "sector-doc-" + digest(pack([url or identity, digest(body)]))[:32]
        reported = stamp(row.get("published_at_reported")) or stamp(row.get("published_at"))
        # Search-only records use published_at for the provider's clock in the
        # legacy adapter. It becomes our checked publication clock only when
        # actual captured page text passed the adapter's minute comparison.
        published = stamp(row.get("published_at")) if body and row.get("page_search_minute_matches") is True else None
        scope = "unknown"
        if published:
            time = datetime.fromisoformat(published)
            scope = "in_window" if datetime.fromisoformat(window["start"]) <= time <= datetime.fromisoformat(window["cutoff"]) else "outside_window"
        gaps = []
        if not body:
            gaps.append("missing_body")
        else:
            gaps.append("fulltext_completeness_unverified")
        if not published:
            gaps.append("publication_time_unverified_or_missing")
        if not url:
            gaps.append("missing_approved_source_url")
        if scope == "outside_window":
            gaps.append("outside_observation_window_retained")
        gaps.append("original_publisher_unverified_reprint_label_only")
        resolved = row.get("resolved_url")
        original_code = re.fullmatch(r"/a/(\d{15,24})\.html", urlsplit(url or "").path)
        resolved = observed_article_url(resolved, original_code.group(1)) if original_code else None
        sequences = row.get("body_request_sequences")
        sequences = sequences if (isinstance(sequences, list) and 0 < len(sequences) <= 2
            and all(type(n) is int and 1 <= n <= 7 for n in sequences)
            and sequences == sorted(set(sequences))) else []
        return {"document_id": document_id, "article_id": article_id, "source_identity": identity,
            "title": _text(row.get("title"), 500) or "未命名新闻候选", "url": url,
            "resolved_url": resolved, "body_request_sequences": sequences,
            "publisher_reported": _text(label, 120), "page_publisher_reported": _text(row.get("page_publisher_reported"), 120),
            "original_publisher": None, "publisher_verified": False,
            "publisher_verification_scope": "aggregator_reported_label_not_original_publisher_verification",
            "reported_publisher_consistent": row.get("reported_publisher_consistent") if type(row.get("reported_publisher_consistent")) is bool else None,
            "source_kind": "authority_news_reprint_text" if body else "news_aggregator_candidate", "body": body, "body_hash": digest(body),
            "body_char_count": len(body), "body_status": "captured_text_completeness_unverified" if body else "missing",
            "body_complete": False, "quote_eligible": False,
            "body_fetch_status": row.get("body_fetch_status") if row.get("body_fetch_status") in SAFE_FAILURES | {"ok", "not_selected_non_authority_or_budget", "captured_text_completeness_unverified"} else "unknown",
            "search_excerpt": _text(row.get("search_excerpt"), 2000),
            "published_at": published, "published_at_reported": reported,
            "published_date": _text(row.get("published_date"), 10),
            "publication_precision": "second_provider_plus_page_minute_agreement" if published and row.get("page_search_minute_matches") is True else "provider_reported_second_unverified" if reported else "unknown",
            "publication_basis": _text(row.get("publication_basis"), 250),
            "page_publication_display": _text(row.get("page_publication_display"), 120),
            "page_search_minute_matches": row.get("page_search_minute_matches") if type(row.get("page_search_minute_matches")) is bool else None,
            "edited_at": stamp(row.get("edited_at")), "captured_at": stamp(row.get("captured_at")),
            "available_at": stamp(row.get("available_at")), "window_status": scope,
            "raw_sha256": _hash(row.get("raw_sha256")), "search_raw_sha256": _hash(row.get("search_raw_sha256")),
            "hits": [{"task_id": task["id"], "source_id": task["source_id"],
                      "publisher": task["publisher"], "query": task["query"],
                      "publisher_reported": _text(label, 120),
                      "provider_rank": _safe_count(row.get("provider_rank"))}],
            "gaps": gaps, "research_denominator_eligible": False, "metric_eligible": False,
            "narrative_accepted": False, "etf_exposure_verified": False}

    def view(self, run_id):
        _id(run_id, "sector-run-")
        self._recover()
        with self.db() as db:
            value = self._read(db.execute("SELECT * FROM sector_runs WHERE run_id=?", (run_id,)).fetchone())
            tasks = [self._read(row) for row in db.execute("SELECT * FROM sector_tasks WHERE run_id=? ORDER BY task_id", (run_id,)).fetchall()]
            documents = [self._document_with_hits(db, row, body=False) for row in db.execute("SELECT * FROM sector_documents WHERE run_id=? ORDER BY document_id", (run_id,)).fetchall()]
        web_import = value.get("collection_kind") in {"codex_web_search_reviewed_import", "deepseek_web_search_machine_import"}
        if web_import:
            from backend.product.sector_news_web_import import verify_saved_document, web_publication_valid, checked_publication_day
            for document in documents:
                if document.get("source_kind") in {"reviewed_web_source_text", "machine_web_source_text"}:
                    verify_saved_document(self, value, document)
        coverage = {"task_count": len(tasks), "completed_task_count": sum(t["status"] == "completed" for t in tasks),
            "failed_or_partial_task_count": sum(t["status"] in {"failed", "partial", "interrupted"} for t in tasks),
            "candidate_count": len(documents), "candidate_hit_count": sum(len(d["hits"]) for d in documents),
            "captured_text_count": sum(d["body_char_count"] > 0 for d in documents),
            "dated_count": sum(bool(d["published_at"]) for d in documents),
            "in_window_count": sum(d["window_status"] == "in_window" for d in documents),
            "unknown_time_count": sum(d["window_status"] == "unknown" for d in documents),
            "outside_window_count": sum(d["window_status"] == "outside_window" for d in documents),
            "coverage_complete": False, "research_denominator_eligible": False,
            "sampling": "bounded_keyword_query_not_complete_source_panel",
            "window_filter": "retained_candidates_including_outside_or_unknown",
            "all_provider_candidates_preserved_in_private_raw": True,
            "max_body_requests": value["plan"]["limits"]["max_body_requests"], "body_completeness_certified_count": 0}
        if web_import:
            publication_days = [checked_publication_day(d) for d in documents]
            manifest_day = value["window"]["day"]
            coverage.update(dated_count=sum(d is not None for d in publication_days),
                in_window_count=sum(d == manifest_day for d in publication_days),
                unknown_time_count=sum(d is None for d in publication_days),
                outside_window_count=sum(d is not None and d != manifest_day for d in publication_days),
                sampling="deepseek_web_search_machine_evidence_import" if value.get("collection_kind") == "deepseek_web_search_machine_import" else "codex_native_web_search_manual_evidence_import", all_provider_candidates_preserved_in_private_raw=False,
                window_filter="explicit_manifest_shanghai_publication_day_retained_candidates_including_outside_or_unknown",
                all_supplied_search_receipts_preserved=True, program_network_requests=0,
                imported_page_count=value["web_import"]["page_count"], imported_search_count=value["web_import"]["search_count"],
                inherited_document_count=value["web_import"]["inherited_document_count"])
        gaps = [{"code": code, "task_id": task["task_id"]} for task in tasks for code in task["failure_codes"]]
        for task in tasks:
            for code in task.get("observation_codes", []):
                if code not in task["failure_codes"] and code != "disabled_by_source_selection":
                    gaps.append({"code": code, "task_id": task["task_id"]})
        for code in sorted({g for doc in documents for g in doc["gaps"]}):
            gaps.append({"code": code, "count": sum(code in d["gaps"] for d in documents)})
        gaps.append({"code": "web_search_import_not_complete_source_panel" if web_import else "bounded_search_not_research_denominator"})
        if not documents and value["status"] in TERMINAL:
            gaps.append({"code": "no_selected_candidates_in_observed_bounded_run"})
        return {"run": self._public_run(value), "tasks": tasks, "documents": documents,
                "coverage": coverage, "gaps": gaps, "model_calls": 0, "narratives_created": 0}

    @staticmethod
    def _document(row, body=False):
        item = SectorNewsCollector._read(row)
        if digest(row["body"]) != row["body_hash"] or item.get("body_hash") != row["body_hash"]:
            raise ValueError("板块新闻正文哈希检查失败")
        if body:
            item["body"] = row["body"]
        return item

    @staticmethod
    def _document_with_hits(db, row, body=False):
        item = SectorNewsCollector._document(row, body)
        hits = []
        for hit in db.execute("SELECT * FROM sector_document_hits WHERE run_id=? AND document_id=? ORDER BY rowid",
                              (row["run_id"], row["document_id"])).fetchall():
            if digest(hit["payload"]) != hit["hit_hash"]:
                raise ValueError("新闻命中回执哈希检查失败")
            hits.append(json.loads(hit["payload"]))
        item["hits"] = hits
        return item

    def document(self, run_id, document_id):
        _id(run_id, "sector-run-")
        _id(document_id, "sector-doc-")
        with self.db() as db:
            value = self._read(db.execute("SELECT * FROM sector_runs WHERE run_id=?", (run_id,)).fetchone())
            row = db.execute("SELECT * FROM sector_documents WHERE run_id=? AND document_id=?", (run_id, document_id)).fetchone()
            document = self._document_with_hits(db, row, body=True)
        if document.get("source_kind") in {"reviewed_web_source_text", "machine_web_source_text"}:
            from backend.product.sector_news_web_import import verify_saved_document
            verify_saved_document(self, value, document)
        return document
