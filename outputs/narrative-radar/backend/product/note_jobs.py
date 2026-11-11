"""Durable, host-owned receipts for explicit single-note extraction requests.

This store never starts a model, retries a request, or terminates a process.
An exited coordinator does not establish that its model children were reaped.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
from uuid import uuid4

from backend.product.etf_onboarding import stamp
from backend.product.narrative_study import process_liveness

CN = timezone(timedelta(hours=8))
TERMINAL = {"completed", "failed", "interrupted"}


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(value.encode("utf8")).hexdigest()


def identifier(value, pattern, label):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(label + "身份不合法")
    return value


class NoteJobs:
    def __init__(self, root, notes, path=None, clock=None, checker=None, owner_id=None, runtime_pid=None):
        self.path = Path(path).resolve() if path else Path(root).resolve() / ".private-social/narrative-notes/jobs.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.notes = notes
        self.clock = clock or (lambda: datetime.now(CN).isoformat())
        self.checker = checker or process_liveness
        self.owner_id = owner_id or "note-owner-" + uuid4().hex
        self.runtime_pid = runtime_pid if runtime_pid is not None else os.getpid()
        identifier(self.owner_id, r"[A-Za-z0-9_-]{8,100}", "运行所有者")
        if type(self.runtime_pid) is not int or not 0 < self.runtime_pid < 2 ** 32:
            raise ValueError("运行进程身份不合法")
        self.lock = threading.RLock()
        self.active = set()
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS requests(job_id TEXT PRIMARY KEY,note_id TEXT NOT NULL,note_hash TEXT NOT NULL,action TEXT NOT NULL,request_id TEXT NOT NULL,UNIQUE(note_id,note_hash,action,request_id))")
            db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,job_id TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS note_job_events ON events(job_id,id)")
            for table in ("requests", "events"):
                for operation in ("UPDATE", "DELETE"):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable note job receipt'); END")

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

    def now(self):
        value = self.clock()
        value = value.isoformat() if isinstance(value, datetime) else value
        if not stamp(value):
            raise ValueError("任务回执需要带时区的时间")
        return value

    @staticmethod
    def _read(db, job_id):
        identity = db.execute("SELECT * FROM requests WHERE job_id=?", (job_id,)).fetchone()
        if identity is None:
            raise ValueError("没有此任务回执；不能据此自动重发")
        rows = db.execute("SELECT * FROM events WHERE job_id=? ORDER BY id", (job_id,)).fetchall()
        if not rows:
            raise ValueError("任务回执缺少状态")
        previous_hash = None
        payload = None
        for row in rows:
            if digest(row["payload"]) != row["payload_hash"]:
                raise ValueError("任务回执完整性检查失败")
            payload = json.loads(row["payload"])
            if (not isinstance(payload, dict) or payload.get("previous_hash") != previous_hash
                    or any(payload.get(key) != identity[key] for key in ("job_id", "note_id", "note_hash", "action", "request_id"))):
                raise ValueError("任务回执身份或历史检查失败")
            previous_hash = row["payload_hash"]
        return payload

    def _append(self, db, payload):
        previous = db.execute("SELECT payload_hash FROM events WHERE job_id=? ORDER BY id DESC LIMIT 1", (payload["job_id"],)).fetchone()
        value = {**payload, "previous_hash": previous[0] if previous else None, "updated_at": self.now()}
        raw = pack(value)
        db.execute("INSERT INTO events(job_id,payload,payload_hash) VALUES(?,?,?)", (value["job_id"], raw, digest(raw)))
        return value

    @staticmethod
    def public(value):
        # Process identity is useful for manual reconciliation; no credentials,
        # note text, arbitrary exception strings, or provider paths are stored.
        return {key: item for key, item in value.items() if key != "previous_hash"}

    def _recover(self, db, value):
        selected = self.notes.get(value["note_id"])
        if selected["note"]["note_hash"] != value["note_hash"]:
            raise ValueError("任务原文版本已经变化")
        if value["status"] == "completed":
            if not any(item["id"] == value.get("extraction_id") and item.get("report_ref") == value.get("run_id")
                       and item.get("note_hash") == value["note_hash"] for item in selected["extractions"]):
                raise ValueError("已完成任务的原文结果无法恢复，需要对账")
            return value
        if value["status"] in TERMINAL:
            return value
        if value["runtime_owner"] == self.owner_id and value["job_id"] in self.active:
            return value
        if value.get("run_id"):
            matches = [item for item in selected["extractions"] if item.get("report_ref") == value["run_id"]
                       and item.get("note_hash") == value["note_hash"]]
            if len(matches) > 1:
                raise ValueError("同一运行有多个结果，需要人工对账")
            if matches:
                return self._append(db, {**value, "status": "completed", "extraction_id": matches[0]["id"],
                    "finished_at": self.now(), "error_type": None, "recovered_saved_extraction": True,
                    "retry_blocked": value.get("runtime_process_reaped") is not True,
                    "manual_review_required": value.get("runtime_process_reaped") is not True,
                    "model_resubmitted": False})
        try:
            proof = self.checker(value.get("runtime_pid"))
        except Exception:
            proof = None
        valid_dead = (isinstance(proof, dict) and proof.get("status") == "dead"
                      and proof.get("pid") == value["runtime_pid"]
                      and isinstance(proof.get("proof"), str) and 1 <= len(proof["proof"]) <= 120
                      and stamp(proof.get("checked_at")))
        status = "interrupted" if valid_dead else "uncertain"
        reason = "RestartInterrupted" if valid_dead else "CoordinatorIdentityUncertain"
        process_status = proof.get("status", "unknown") if isinstance(proof, dict) else "unknown"
        if value["status"] == status and value.get("process_status") == process_status:
            return value
        recovered = {**value, "status": status, "error_type": reason, "process_status": process_status,
                     "retry_blocked": True, "manual_review_required": True,
                     "recovery_scope": "coordinator_only_runtime_children_not_certified", "model_resubmitted": False}
        if valid_dead:
            recovered.update(finished_at=self.now(), coordinator_exit={key: proof[key] for key in ("pid", "status", "proof", "checked_at")})
        return self._append(db, recovered)

    def reconcile_all(self):
        """Startup reconciliation only; neither absent results nor dead PIDs retry."""
        with self.lock, self.db() as db:
            values = [self._recover(db, self._read(db, row[0]))
                      for row in db.execute("SELECT job_id FROM requests ORDER BY rowid").fetchall()]
        return {"items": [self.public(value) for value in values], "model_calls": 0, "external_requests": 0}

    def latest_many(self, note_ids):
        """One bounded jobs read for the already validated notes-list surface."""
        if not isinstance(note_ids, list) or len(note_ids) > 200:
            raise ValueError("随记列表需要有界身份")
        for note_id in note_ids:
            identifier(note_id, r"note-[a-f0-9]{24}", "随记")
        result = {note_id: None for note_id in note_ids}
        with self.lock, self.db() as db:
            for row in db.execute("SELECT job_id,note_id FROM requests ORDER BY rowid DESC").fetchall():
                if row["note_id"] in result and result[row["note_id"]] is None:
                    value = self._recover(db, self._read(db, row["job_id"]))
                    result[row["note_id"]] = self.public(value)
        return result

    def get(self, job_id=None, note_id=None, request_id=None):
        if job_id is not None:
            if note_id is not None or request_id is not None:
                raise ValueError("请选择任务身份或随记身份")
            identifier(job_id, r"note-job-[a-f0-9]{24}", "任务")
        else:
            selected = self.notes.get(note_id)["note"]
            if request_id is not None:
                identifier(request_id, r"[A-Za-z0-9_-]{8,100}", "请求")
        with self.lock, self.db() as db:
            if job_id is None:
                where = "note_id=? AND note_hash=? AND action='extract'"
                args = [note_id, selected["note_hash"]]
                if request_id is not None:
                    where += " AND request_id=?"
                    args.append(request_id)
                row = db.execute("SELECT job_id FROM requests WHERE " + where + " ORDER BY rowid DESC LIMIT 1", args).fetchone()
                if row is None:
                    return {"status": "not_started", "job_id": None, "note_id": note_id,
                            "note_hash": selected["note_hash"], "request_id": request_id,
                            "model_resubmitted": False}
                job_id = row[0]
            value = self._recover(db, self._read(db, job_id))
        return self.public(value)

    def start(self, note_id, request_id=None):
        """Reserve before dispatch. Caller starts a worker only when launch=True."""
        selected = self.notes.get(note_id)
        note = selected["note"]
        if request_id is not None:
            identifier(request_id, r"[A-Za-z0-9_-]{8,100}", "请求")
        with self.lock, self.db() as db:
            rows = db.execute("SELECT job_id,request_id FROM requests WHERE note_id=? AND note_hash=? AND action='extract' ORDER BY rowid DESC", (note_id, note["note_hash"])).fetchall()
            # Every existing request is reconciled before even an explicit new
            # request. Legacy callers retrieve their latest receipt forever.
            values = [self._recover(db, self._read(db, row["job_id"])) for row in rows]
            for value in values:
                if request_id is None or value["request_id"] == request_id:
                    return {"launch": False, "job": self.public(value)}
            if any(value["status"] in {"running", "uncertain", "interrupted"} or value.get("retry_blocked") for value in values):
                raise ValueError("已有提取运行尚待对账；系统不会重发模型请求")
            if len(selected["extractions"]) >= 10 or len(rows) >= 100:
                raise ValueError("此随记已达到提取或任务回执上限")
            request_id = request_id or "legacy-" + uuid4().hex
            job_id = "note-job-" + uuid4().hex[:24]
            db.execute("INSERT INTO requests(job_id,note_id,note_hash,action,request_id) VALUES(?,?,?,?,?)", (job_id, note_id, note["note_hash"], "extract", request_id))
            value = self._append(db, {"job_id": job_id, "note_id": note_id, "note_hash": note["note_hash"],
                "action": "extract", "request_id": request_id, "runtime_owner": self.owner_id,
                "runtime_pid": self.runtime_pid, "status": "running", "started_at": self.now(),
                "run_id": None, "extraction_id": None, "error_type": None, "runtime_process_reaped": None,
                "retry_blocked": True, "manual_review_required": False, "model_resubmitted": False})
            self.active.add(job_id)
        return {"launch": True, "job": self.public(value)}

    def bind_run(self, job_id, run_id, runtime_process_reaped=None):
        identifier(run_id, r"[A-Za-z0-9_.-]{1,160}", "运行报告")
        if run_id in {".", ".."} or runtime_process_reaped is not None and type(runtime_process_reaped) is not bool:
            raise ValueError("运行报告身份或清理状态不合法")
        with self.lock, self.db() as db:
            value = self._read(db, job_id)
            self._owned(value)
            if value.get("run_id") is not None and value["run_id"] != run_id:
                raise ValueError("不能更换运行身份")
            return self.public(self._append(db, {**value, "run_id": run_id, "runtime_process_reaped": runtime_process_reaped}))

    def _owned(self, value):
        if value["runtime_owner"] != self.owner_id or value["job_id"] not in self.active:
            raise ValueError("此服务不拥有该任务")
        if value["status"] not in {"running", "uncertain"}:
            raise ValueError("任务已结束，不能改写")

    def finish(self, job_id, extraction_id=None, error_type=None, runtime_process_reaped=None):
        if error_type is not None:
            identifier(error_type, r"[A-Za-z0-9_.-]{1,120}", "错误类型")
        if runtime_process_reaped is not None and type(runtime_process_reaped) is not bool:
            raise ValueError("运行清理状态需要明确布尔值")
        with self.lock, self.db() as db:
            value = self._read(db, job_id)
            self._owned(value)
            completion_warning = None
            # A result commit may have succeeded even if the caller then lost
            # its acknowledgement. Its validated immutable result takes
            # precedence over a subsequent coordinator exception.
            if extraction_id is None and value.get("run_id"):
                selected = self.notes.get(value["note_id"])
                matches = [item for item in selected["extractions"] if item.get("report_ref") == value["run_id"]
                           and item.get("note_hash") == value["note_hash"]]
                if len(matches) > 1:
                    raise ValueError("同一运行有多个结果，需要人工对账")
                if matches:
                    extraction_id, completion_warning, error_type = matches[0]["id"], error_type, None
            if extraction_id is not None:
                selected = self.notes.get(value["note_id"])
                matched = next((item for item in selected["extractions"] if item["id"] == extraction_id), None)
                if (matched is None or matched["note_hash"] != value["note_hash"] or not value.get("run_id")
                        or matched.get("report_ref") != value["run_id"] or error_type is not None):
                    raise ValueError("提取成功需要本任务真实保存的结果")
            elif error_type is None:
                raise ValueError("失败回执需要错误类型")
            reaped = runtime_process_reaped if runtime_process_reaped is not None else value.get("runtime_process_reaped")
            result = self._append(db, {**value, "status": "completed" if extraction_id else "failed",
                "extraction_id": extraction_id, "error_type": error_type, "finished_at": self.now(),
                "runtime_process_reaped": reaped, "retry_blocked": reaped is not True,
                "manual_review_required": reaped is not True,
                **({"completion_warning": completion_warning, "recovered_saved_extraction": True} if completion_warning else {})})
            self.active.discard(job_id)
        return self.public(result)
