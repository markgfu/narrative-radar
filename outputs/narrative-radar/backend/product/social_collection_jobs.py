"""Explicit owner-only XHS capture jobs; no model, scheduler, or stop recovery."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
from uuid import uuid4

from backend.adapters.social_browser_collector import observed_post_url, validate_queries
from backend.collection.store import process_identity


MAX_RESULT_BYTES = 8_000_000
TERMINAL = {"completed", "partial", "failed", "needs_login", "blocked", "interrupted", "needs_configuration"}
_ACTIVE = set()
_GUARD = threading.RLock()


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(raw):
    return sha256(raw.encode("utf8")).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def valid_time(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.tzinfo is not None and parsed.utcoffset() is not None
    except (AttributeError, TypeError, ValueError):
        return False


def validate_scope(query, max_details=3):
    if validate_queries([query]) != [query] or type(max_details) is not int or not 1 <= max_details <= 3:
        raise ValueError("请提供一条完整检索词；每次最多读取3篇文字帖子")
    return {"platform": "xiaohongshu", "query": query, "max_details": max_details,
            "images": "ignored", "automatic_retry": False, "research_denominator_eligible": False}


def validate_result(value, scope):
    """Verify the saved adapter result without upgrading its research status."""
    if (not isinstance(value, dict) or len(pack(value).encode("utf8")) > MAX_RESULT_BYTES
            or value.get("platform") != "xiaohongshu" or value.get("queries") != [scope["query"]]
            or value.get("model_calls") != 0 or value.get("cookies_read") is not False
            or value.get("daily_eligible") is not False
            or not re.fullmatch(r"social-browser-[a-f0-9]{16}", str(value.get("run_id")))):
        raise ValueError("采集结果身份或保存口径无法核对")
    records = value.get("records")
    if (not isinstance(records, list) or len(records) > scope["max_details"]
            or not isinstance(value.get("candidates"), list) or len(value["candidates"]) > 40
            or not isinstance(value.get("failures"), list) or len(value["failures"]) > 100):
        raise ValueError("采集结果超过本次有界范围")
    seen = set()
    for row in records:
        if not isinstance(row, dict):
            raise ValueError("帖子结果无法核对")
        source, post_id = observed_post_url("xiaohongshu", row.get("source_url"))
        if (source != row.get("source_url") or post_id != row.get("post_id") or post_id in seen
                or row.get("query") != scope["query"] or row.get("platform") != "xiaohongshu"
                or not isinstance(row.get("body"), str) or not 0 < len(row["body"]) <= 100_000
                or digest(row["body"]) != row.get("body_hash") or not valid_time(row.get("observed_at"))
                or any(row.get(key) is not False for key in ("daily_eligible", "metric_eligible", "quote_eligible"))
                or row.get("published_at") is not None or row.get("edited_at") is not None):
            raise ValueError("帖子正文、时间或身份无法核对")
        seen.add(post_id)
        counts = row.get("engagement")
        if (not isinstance(counts, dict) or set(counts) - {"likes", "bookmarks", "comments", "reposts"}
                or any(count is not None and (type(count) is not int or count < 0) for count in counts.values())):
            raise ValueError("互动数必须分别保留；缺失不能填零")
        if not isinstance(row.get("date_evidence", []), list) or len(row.get("date_evidence", [])) > 40:
            raise ValueError("日期依据无法核对")
        for key, maximum in (("title", 1000), ("author", 500), ("publication_raw", 500), ("edited_raw", 500)):
            if row.get(key) is not None and (not isinstance(row[key], str) or len(row[key]) > maximum):
                raise ValueError("帖子显示字段无法核对")
    return value


def public_record(row, *, body=False):
    keys = ("post_id", "title", "author", "source_url", "publication_raw", "edited_raw", "observed_at", "body_hash")
    value = {key: row.get(key) for key in keys}
    value["engagement"] = {key: row.get("engagement", {}).get(key) for key in ("likes", "bookmarks", "comments", "reposts")}
    value.update(published_at=None, edited_at=None, heat_status="not_configured", research_denominator_eligible=False,
                 daily_eligible=False, body_complete=False, media_processing_status="images_ignored")
    if body:
        value.update(body=row["body"], date_evidence=row.get("date_evidence", []),
                     engagement_raw=row.get("engagement_raw", {}), counts_observed_at=row.get("counts_observed_at"),
                     body_scope=row.get("body_scope"), body_completeness_basis=row.get("body_completeness_basis"))
    return value


class SocialCollectionJobs:
    def __init__(self, root, *, path=None, executor=None, enabled=True):
        self.root = Path(root).resolve()
        self.path = Path(path).resolve() if path else self.root / ".private-social/social-collection/jobs.sqlite"
        self.private = self.path.parent / "runs"
        self.enabled = bool(enabled)
        self.executor = executor or self._execute
        self.owner = "social-owner-" + uuid4().hex
        self.identity = process_identity(os.getpid())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS jobs(job_id TEXT PRIMARY KEY,request_id TEXT UNIQUE NOT NULL,scope_json TEXT NOT NULL,scope_hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,job_id TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL);""")
            for table in ("jobs", "events"):
                for operation in ("UPDATE", "DELETE"):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable social capture receipt'); END")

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

    def key(self, job_id):
        return (str(self.path), job_id)

    def _read(self, db, job_id):
        saved = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if saved is None or digest(saved["scope_json"]) != saved["scope_hash"]:
            raise ValueError("没有可核对的采集任务；请勿重复发起")
        previous, value = None, None
        for row in db.execute("SELECT * FROM events WHERE job_id=? ORDER BY id", (job_id,)):
            if digest(row["payload"]) != row["payload_hash"]:
                raise ValueError("采集回执校验失败")
            value = json.loads(row["payload"])
            if value.get("job_id") != job_id or value.get("scope_hash") != saved["scope_hash"] or value.get("previous_hash") != previous:
                raise ValueError("采集历史或范围校验失败")
            previous = row["payload_hash"]
        if value is None:
            raise ValueError("采集状态缺失")
        return value, json.loads(saved["scope_json"])

    def _append(self, db, value):
        prior = db.execute("SELECT payload_hash FROM events WHERE job_id=? ORDER BY id DESC LIMIT 1", (value["job_id"],)).fetchone()
        value = {**value, "previous_hash": prior[0] if prior else None, "updated_at": now()}
        raw = pack(value)
        db.execute("INSERT INTO events(job_id,payload,payload_hash) VALUES(?,?,?)", (value["job_id"], raw, digest(raw)))
        return value

    @staticmethod
    def public(value):
        keys = ("job_id", "platform", "query", "max_details", "status", "message", "created_at", "updated_at",
                "record_count", "candidate_count", "failure_count", "failure_codes", "result_available", "records", "runtime_process_reaped")
        return {key: value.get(key) for key in keys if key in value}

    def _recover(self, db, value):
        if value["status"] in {"queued", "running"} and self.key(value["job_id"]) not in _ACTIVE:
            recorded = value.get("owner_identity") or {}
            current = process_identity(recorded.get("pid")) if type(recorded.get("pid")) is int else {}
            dead = (current.get("state") in {"absent", "terminal"} or current.get("state") == "live"
                    and recorded.get("born") is not None and current.get("born") is not None and current["born"] != recorded["born"])
            if value.get("owner") != self.owner and not dead:
                return value
            # Coordinator death does not establish that its browser children closed.
            return self._append(db, {**value, "status": "interrupted", "message": "上次采集已中断，浏览器关闭情况待核对；没有自动重试。",
                                     "runtime_process_reaped": False})
        return value

    def get(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch(r"social-job-[a-f0-9]{24}", job_id):
            raise ValueError("采集任务身份不合法")
        with _GUARD, self.db() as db:
            value, _ = self._read(db, job_id)
            value = self._recover(db, value)
        if value.get("result_available"):
            self._result(job_id, value)
        return self.public(value)

    def _result(self, job_id, value=None):
        with self.db() as db:
            saved, scope = self._read(db, job_id)
        value = value or saved
        path = self.private / job_id / "result.json"
        if not value.get("result_available") or not path.is_file() or path.stat().st_size > MAX_RESULT_BYTES:
            raise ValueError("本次没有已保存的帖子正文")
        raw = path.read_text(encoding="utf8")
        if digest(raw) != value.get("result_hash"):
            raise ValueError("保存正文校验失败；未显示其他来源代替")
        return validate_result(json.loads(raw), scope)

    def document(self, job_id, post_id):
        self.get(job_id)
        if not isinstance(post_id, str) or not re.fullmatch(r"[a-f0-9]{24}", post_id):
            raise ValueError("帖子身份不合法")
        result = self._result(job_id)
        records = [row for row in result["records"] if row["post_id"] == post_id]
        if len(records) != 1:
            raise ValueError("这篇帖子不属于本次采集")
        return {"record": public_record(records[0], body=True)}

    def start(self, query, request_id, max_details=3):
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{12,96}", request_id):
            raise ValueError("采集请求身份不合法")
        scope = validate_scope(query, max_details)
        if not self.enabled:
            return {"status": "needs_configuration", "message": "当前演示或隔离环境未配置独立小红书会话；不会使用主工作台的登录态。"}
        raw_scope = pack(scope)
        with _GUARD, self.db() as db:
            existing = db.execute("SELECT * FROM jobs WHERE request_id=?", (request_id,)).fetchone()
            if existing:
                if existing["scope_json"] != raw_scope:
                    raise ValueError("同一次采集不能替换检索词或范围")
                value, _ = self._read(db, existing["job_id"])
                return {"job": self.public(self._recover(db, value))}
            for saved in db.execute("SELECT job_id FROM jobs ORDER BY rowid DESC").fetchall():
                value, _ = self._read(db, saved["job_id"])
                value = self._recover(db, value)
                if value["status"] in {"queued", "running"} or value.get("runtime_process_reaped") is not True:
                    return {"status": "blocked", "message": "已有采集任务正在执行或待核对；没有启动第二个浏览器。", "job": self.public(value)}
            job_id = "social-job-" + uuid4().hex[:24]
            db.execute("INSERT INTO jobs VALUES(?,?,?,?)", (job_id, request_id, raw_scope, digest(raw_scope)))
            value = self._append(db, {**scope, "job_id": job_id, "scope_hash": digest(raw_scope), "status": "queued",
                "message": "已提交小红书文字讨论采集，沿用本机既有采集会话。", "created_at": now(),
                "owner": self.owner, "owner_identity": self.identity, "runtime_process_reaped": False,
                "result_available": False, "record_count": 0, "candidate_count": 0, "failure_count": 0, "failure_codes": [], "records": []})
            _ACTIVE.add(self.key(job_id))
        try:
            threading.Thread(target=self._work, args=(job_id,), daemon=True).start()
        except Exception:
            self._update(job_id, {"status": "failed", "message": "采集任务未能启动，没有打开浏览器。", "runtime_process_reaped": True})
            with _GUARD:
                _ACTIVE.discard(self.key(job_id))
            raise
        return {"job": self.public(value)}

    def _update(self, job_id, changes):
        with _GUARD, self.db() as db:
            value, _ = self._read(db, job_id)
            return self._append(db, {**value, **changes})

    def _work(self, job_id):
        reaped = True
        try:
            self._update(job_id, {"status": "running", "message": "正在读取小红书搜索结果和帖子可见文字。", "runtime_process_reaped": True})
            with self.db() as db:
                _, scope = self._read(db, job_id)
            directory = self.private / job_id
            directory.mkdir(parents=True, exist_ok=False)
            result, reaped = self.executor(scope, directory, lambda changes: self._update(job_id, changes))
            validate_result(result, scope)
            target = directory / "result.json"
            if not target.exists():
                with target.open("x", encoding="utf8") as stream:
                    stream.write(pack(result))
            raw = target.read_text(encoding="utf8")
            if json.loads(raw) != result:
                raise ValueError("采集结果和保存文件不一致")
            original_status = result.get("status")
            records = result["records"]
            blocked = original_status in {"human_verification_required", "rate_limited", "access_denied", "blocked_previous_browser_stop", "profile_in_use"}
            status = ("completed" if original_status == "complete_bounded" else "partial" if records else
                      "needs_login" if original_status == "needs_login" else "blocked" if blocked else
                      "needs_configuration" if original_status in {"playwright_dependency_missing", "installed_browser_missing"} else "failed")
            if not reaped:
                status = "interrupted"
            codes = sorted({row["code"] for row in result["failures"] if isinstance(row, dict)
                            and isinstance(row.get("code"), str) and re.fullmatch(r"[a-z][a-z0-9_]{0,79}", row["code"])})
            message = (f"已保存{len(records)}篇文字讨论；日期按页面原串保留，热度与正文完整性尚未认证。" if records else
                       "小红书需要本人正常登录，未取得文字帖子。" if status == "needs_login" else
                       "现有采集停止记录尚未通过同词页面复核；未重新搜索，也没有自动恢复会话。" if original_status == "blocked_previous_browser_stop" else
                       "小红书采集被现有停止记录、验证或访问限制阻止；没有自动重试或更换会话。" if status == "blocked" else
                       "独立采集环境或已安装浏览器尚不可用；请检查本机配置，没有自动更换浏览器。" if status == "needs_configuration" else
                       "当前没有取得可核对的文字帖子；失败记录已保留，没有自动重试。")
            self._update(job_id, {"status": status, "message": message, "result_available": True, "result_hash": digest(raw),
                "record_count": len(records), "candidate_count": len(result["candidates"]), "failure_count": len(result["failures"]),
                "failure_codes": codes, "records": [public_record(row) for row in records], "runtime_process_reaped": reaped})
        except Exception as exc:
            with self.db() as db:
                last, _ = self._read(db, job_id)
            reaped = last.get("runtime_process_reaped") is True
            missing_runtime = isinstance(exc, FileNotFoundError) and reaped
            self._update(job_id, {"status": "needs_configuration" if missing_runtime else "failed" if reaped else "interrupted", "runtime_process_reaped": reaped,
                "message": "独立采集运行环境尚未安装；请检查本机工作台配置。" if missing_runtime else "本次独立采集未完成；已保留本地回执，没有自动重试。", "error_type": type(exc).__name__})
        finally:
            with _GUARD:
                _ACTIVE.discard(self.key(job_id))

    def _execute(self, scope, directory, callback):
        interpreter = self.root / ".venv-social/Scripts/python.exe"
        if not interpreter.is_file():
            raise FileNotFoundError("isolated_social_runtime_unavailable")
        spec, output = directory / "spec.json", directory / "result.json"
        spec.write_text(pack(scope), encoding="utf8")
        options = {"cwd": str(self.root)}
        if os.name == "nt":
            options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            options["start_new_session"] = True
        with (directory / "stdout.log").open("wb") as out, (directory / "stderr.log").open("wb") as err:
            proc = subprocess.Popen([str(interpreter), "-m", "backend.product.social_collection_worker", "--spec", str(spec), "--output", str(output)], stdout=out, stderr=err, **options)
            closed = False
            try:
                callback({"runtime_identity": process_identity(proc.pid), "runtime_process_reaped": False})
                code = proc.wait(timeout=300)
                closed = code == 0
            except BaseException:
                if proc.poll() is None:
                    if os.name == "nt":
                        killed = subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
                        closed = killed.returncode == 0
                    else:
                        import signal
                        os.killpg(proc.pid, signal.SIGKILL)
                        closed = True
                proc.wait(timeout=15)
                raise
            finally:
                callback({"runtime_process_reaped": closed and proc.poll() is not None})
            if code != 0 or not output.is_file() or output.stat().st_size > MAX_RESULT_BYTES:
                raise RuntimeError("social_worker_result_unavailable")
            return json.loads(output.read_text(encoding="utf8")), True
