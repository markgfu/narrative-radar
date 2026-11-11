"""Durable personal research sessions, composed from existing verified stores.

A walkthrough receipt proves that an operation happened. It does not certify
the source claim, investor adoption, ETF exposure, causality, or predictions.
This module performs no network requests and never invokes a language model.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from backend.product.chat import validate_chat_answer
from backend.product.etf_onboarding import stamp

CN = timezone(timedelta(hours=8))
CASE_ID = "amat-ai-staffing-v1"
CASE_SELECTION = {"kind": "evidence", "id": "corpus:em:202610133894391137"}
CASE_BODY_HASH = "c9165d9bb34f00606ae3866f543df24158d242bd90c37a8937216dffb8f0a6a2"
CASE_START, CASE_END = 1715, 1879
CASE_EXCERPT_HASH = "069de871f7f3bc418de5f24d11775beb4b19bd9b98ee4c41f054c643109025c7"
CHECKS = ("quote", "attribution", "condition", "horizon", "limits")
STEPS = (("save", "保存原文"), ("extract", "AI提取"), ("review", "核对并确认"),
         ("track", "读取与跟踪"), ("observe", "ETF观察"), ("ask", "引用问答"))
MAX_STUDIES = 100


def process_liveness(pid):
    """Read an OS process handle; uncertainty never proves termination.

    Windows retains a conservative alive result for PID reuse. Access denial,
    missing metadata, or an unsupported platform does not authorize recovery.
    No signals are sent to terminate a process.
    """
    result = {"pid": pid, "status": "unknown", "proof": "process_identity_unavailable",
              "checked_at": datetime.now(CN).isoformat()}
    if type(pid) is not int or not 0 < pid < 2 ** 32:
        return result
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        try:
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            kernel.WaitForSingleObject.restype = wintypes.DWORD
            kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
            kernel.CloseHandle.restype = wintypes.BOOL
            handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
            if not handle:
                error = ctypes.get_last_error()
                if error == 87:  # ERROR_INVALID_PARAMETER: no such PID
                    result.update(status="dead", proof="windows_no_process_for_recorded_pid")
                else:
                    result.update(proof="windows_process_handle_unavailable")
                return result
            try:
                state = kernel.WaitForSingleObject(handle, 0)
                if state == 0:  # WAIT_OBJECT_0: exited process handle
                    result.update(status="dead", proof="windows_recorded_process_handle_signaled")
                elif state == 258:  # WAIT_TIMEOUT: running process, no sleep
                    result.update(status="alive", proof="windows_recorded_pid_process_handle_running")
                else:
                    result.update(proof="windows_process_state_unavailable")
            finally:
                kernel.CloseHandle(handle)
        except (OSError, AttributeError, TypeError):
            result.update(proof="windows_process_check_unavailable")
        return result
    if os.name == "posix":
        try:
            os.kill(pid, 0)  # existence test only; no delivered signal
        except ProcessLookupError:
            result.update(status="dead", proof="os_recorded_pid_not_found")
        except (PermissionError, OSError):
            result.update(proof="os_process_state_unavailable")
        else:
            result.update(status="alive", proof="os_recorded_pid_exists")
    return result


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(value.encode("utf8")).hexdigest()


def text(value, label, maximum, minimum=0):
    if (not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum
            or any(ord(c) < 32 and c not in "\n\t\r" for c in value)):
        raise ValueError(label + "需要有界文字")
    return value.strip()


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"study-[a-f0-9]{24}", value):
        raise ValueError("请选择准确的研究会话")
    return value


def template():
    return {"id": CASE_ID, "title": "AI辅助研发，会让员工增长慢于公司规模吗？",
            "description": "从一段已保存的应用材料新闻出发，保留未来、条件和说话人，观察芯片ETF与宽基对照。",
            "source_selection": dict(CASE_SELECTION), "source_start": CASE_START, "source_end": CASE_END,
            "default_symbols": ["159995.SZ", "510300.SH"],
            "source_is_saved_real_article": True, "development_case_not_independent_gold": True,
            "review_prompts": {
                "quote": "候选解释是否由所引原句支持？",
                "attribution": "这是应用材料首席执行官的媒体转述，还是作者自己的判断？",
                "condition": "是否保留公司规模或营收翻倍的前提？",
                "horizon": "是否保留未来几年的预计，而没有写成已经发生？",
                "limits": "员工增长不同比例，是否被误写成已裁员、净就业减少或AI导致营收翻倍？"}}


class NarrativeStudy:
    def __init__(self, root, resolver, notes, tracking, knowledge, path=None, clock=None):
        self.root = Path(root).resolve()
        self.path = Path(path).resolve() if path else self.root / ".private-social" / "narrative-study" / "studies.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.resolver, self.notes, self.tracking, self.knowledge = resolver, notes, tracking, knowledge
        self.clock = clock or (lambda: datetime.now(CN).isoformat())
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS events(study_id TEXT NOT NULL,revision INTEGER NOT NULL,kind TEXT NOT NULL,created_at TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL,PRIMARY KEY(study_id,revision))")
            for table in ("sessions", "events"):
                for action in ("UPDATE", "DELETE"):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable study receipt'); END")

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=20)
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
            raise ValueError("研究会话需要带时区的记录时间")
        return value

    @staticmethod
    def _read(row):
        if row is None:
            raise ValueError("没有这个研究会话")
        if digest(row["payload"]) != row["payload_hash"]:
            raise ValueError("研究会话记录完整性检查失败")
        value = json.loads(row["payload"])
        if not isinstance(value, dict) or value.get("created_at") != row["created_at"]:
            raise ValueError("研究会话记录身份检查失败")
        return value

    def _session(self, db, id):
        identifier(id)
        value = self._read(db.execute("SELECT * FROM sessions WHERE id=?", (id,)).fetchone())
        if value.get("id") != id:
            raise ValueError("研究会话身份不一致")
        return value

    def _events(self, db, id):
        rows = db.execute("SELECT * FROM events WHERE study_id=? ORDER BY revision", (id,)).fetchall()
        result = []
        for expected, row in enumerate(rows, 1):
            value = self._read(row)
            if (value.get("study_id"), value.get("revision"), value.get("kind")) != (id, expected, row["kind"]):
                raise ValueError("研究会话步骤顺序检查失败")
            result.append(value)
        return result

    def _event(self, db, id, kind, data):
        self._session(db, id)
        revision = len(self._events(db, id)) + 1
        value = {"study_id": id, "revision": revision, "kind": kind, "created_at": self.now(), "data": data}
        encoded = pack(value)
        if len(encoded.encode("utf8")) > 160_000:
            raise ValueError("研究会话步骤内容过大")
        db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)", (id, revision, kind, value["created_at"], encoded, digest(encoded)))
        return value

    @staticmethod
    def _latest(events, kind):
        return next((e for e in reversed(events) if e["kind"] == kind), None)

    def _source(self):
        source = self.resolver(dict(CASE_SELECTION))
        if (not isinstance(source, dict) or source.get("selection") != CASE_SELECTION
                or not isinstance(source.get("body"), str) or digest(source["body"]) != CASE_BODY_HASH
                or source.get("body_hash") != CASE_BODY_HASH
                or digest(source["body"][CASE_START:CASE_END]) != CASE_EXCERPT_HASH):
            raise ValueError("案例原文版本或摘录位置已经变化，请核对已保存正文")
        # Resolver fields are whitelisted: request headers, arbitrary paths and
        # login configuration must never become walkthrough content.
        keys = ("title", "url", "source_name", "published_at", "published_date", "time_precision", "edited_at", "captured_at", "available_at", "body_kind")
        return {**{k: source.get(k) for k in keys}, "selection": dict(CASE_SELECTION), "body": source["body"],
                "body_hash": CASE_BODY_HASH, "source_start": CASE_START, "source_end": CASE_END,
                "excerpt": source["body"][CASE_START:CASE_END], "excerpt_hash": CASE_EXCERPT_HASH,
                "market_denominator_eligible": False}

    def _create(self, mode, case_id=None, restart_of=None, watch_id=None, note_id=None):
        if restart_of is not None:
            identifier(restart_of)
        created_at = self.now()
        value = {"id": "study-" + uuid4().hex[:24], "mode": mode, "case_id": case_id,
                 "title": template()["title"] if case_id else "叙事研究详情", "created_at": created_at,
                 "restart_of": restart_of, "watch_id": watch_id, "note_id": note_id,
                 "market_denominator_eligible": False, "human_gold": False}
        with self.db() as db:
            if restart_of:
                previous = self._session(db, restart_of)
                if previous.get("case_id") != case_id:
                    raise ValueError("重新开始须使用同一个案例")
            if db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] >= MAX_STUDIES:
                raise ValueError("首版最多保存100个研究会话")
            encoded = pack(value)
            db.execute("INSERT INTO sessions VALUES(?,?,?,?)", (value["id"], created_at, encoded, digest(encoded)))
        return {"study": self.view(value["id"])}

    def create(self, case_id=CASE_ID, restart_of=None):
        if case_id != CASE_ID:
            raise ValueError("请选择已保存原文的真实案例")
        self._source()
        return self._create("case", case_id=case_id, restart_of=restart_of)

    def open_watch(self, watch_id):
        # The unified read view supports personal watches and registered
        # dossiers; get_watch is intentionally limited to editable watches.
        watch = self.tracking.view(watch_id)["watch"]
        with self.db() as db:
            for row in db.execute("SELECT * FROM sessions ORDER BY rowid DESC"):
                saved = self._read(row)
                if saved.get("mode") == "existing_watch" and saved.get("watch_id") == watch["id"]:
                    id = saved["id"]
                    break
            else:
                id = None
        if id:
            return {"study": self.view(id)}
        return self._create("existing_watch", watch_id=watch["id"])

    def listing(self):
        with self.db() as db:
            rows = db.execute("SELECT * FROM sessions ORDER BY rowid DESC LIMIT ?", (MAX_STUDIES,)).fetchall()
            items = []
            for row in rows:
                value = self._read(row)
                if value.get("id") != row["id"]:
                    raise ValueError("研究会话身份不一致")
                events = self._events(db, value["id"])
                saved = self._latest(events, "saved")
                reviewed = self._latest(events, "reviewed")
                items.append({**value, "revision": len(events), "updated_at": events[-1]["created_at"] if events else value["created_at"],
                              "note_id": saved["data"]["note_id"] if saved else value.get("note_id"),
                              "watch_id": reviewed["data"]["watch_id"] if reviewed else value.get("watch_id")})
        return {"items": items, "latest_id": items[0]["id"] if items else None, "case": template(),
                "model_calls": 0, "external_requests": 0}

    def _state(self, id):
        with self.db() as db:
            study = self._session(db, id)
            events = self._events(db, id)
        saved, reviewed = self._latest(events, "saved"), self._latest(events, "reviewed")
        note_id = saved["data"]["note_id"] if saved else study.get("note_id")
        selected = self.notes.get(note_id) if note_id else None
        confirmation = selected.get("confirmation") if selected else None
        if study.get("mode") == "case" and selected:
            note = selected["note"]
            if (note.get("kind"), note.get("note_hash"), note.get("source_start"), note.get("source_end"), (note.get("source") or {}).get("body_hash")) != (
                    "saved_excerpt", CASE_EXCERPT_HASH, CASE_START, CASE_END, CASE_BODY_HASH):
                raise ValueError("案例随记与原文摘录不一致")
        watch_id = confirmation["watch_id"] if confirmation else study.get("watch_id")
        if reviewed and (not confirmation or any(confirmation.get(k) != reviewed["data"].get(k) for k in ("id", "extraction_id", "candidate_index", "watch_id"))):
            raise ValueError("研究核对记录与真实确认不一致")
        return study, events, selected, confirmation, watch_id

    def view(self, id, symbol=None):
        study, events, selected, confirmation, watch_id = self._state(id)
        source = self._source() if study["mode"] == "case" else None
        extraction = None
        if selected:
            extraction = (next((e for e in selected["extractions"] if e["id"] == confirmation["extraction_id"]), None)
                          if confirmation else (selected["extractions"][0] if selected["extractions"] else None))
            if extraction:
                self.notes.validate_answer(selected["note"], {key: extraction[key] for key in ("note_id", "note_hash", "candidates", "limitations")})
        reviewed = self._latest(events, "reviewed")
        scanned = self._latest(events, "scanned")
        observed = self._latest(events, "observed")
        answered = self._latest(events, "answered")
        knowledge_event = self._latest(events, "knowledge_saved")
        knowledge = self.knowledge.document(knowledge_event["data"]["id"])["item"] if knowledge_event else None
        if knowledge and selected and knowledge.get("source_selection") != {"kind": "note", "id": selected["note"]["id"]}:
            raise ValueError("案例知识库身份不一致")
        tracking = self.tracking.view(watch_id, symbol) if watch_id else None
        scan_current = bool(tracking and tracking.get("scan") and not tracking.get("definition_stale"))
        recorded_scan = bool(scanned and scan_current and scanned["data"]["watch_id"] == watch_id
                             and scanned["data"]["definition_revision"] == tracking["watch"]["revision"])
        observation_current = bool(observed and tracking and observed["data"]["watch_id"] == watch_id
                                   and observed["data"]["definition_revision"] == tracking["watch"]["revision"])
        states = {"save": bool(selected), "extract": bool(extraction), "review": bool(reviewed and confirmation),
                  "track": recorded_scan, "observe": observation_current, "ask": bool(answered and observation_current)}
        if study["mode"] == "existing_watch":
            states["track"] = scan_current
        steps = []
        preceding = True
        next_step = None
        for key, label in STEPS:
            complete = states[key]
            status = "complete" if complete else "available" if preceding else "locked"
            if study["mode"] == "existing_watch" and key in {"save", "extract", "review"}:
                status = "not_recorded"
                steps.append({"key": key, "label": label, "status": status})
                continue
            if study["mode"] == "existing_watch" and key == "ask" and not selected:
                status = "not_recorded"
            steps.append({"key": key, "label": label, "status": status})
            if next_step is None and status == "available":
                next_step = key
            preceding = preceding and complete
        jobs = {"extract": None, "ask": None}
        for event in events:
            if event["kind"] == "job":
                jobs[event["data"]["step"]] = event["data"]
        return {"schema_version": "personal-narrative-study-v0.1", "study": {**study, "revision": len(events),
                    "title": tracking["watch"]["title"] if tracking else study["title"],
                    "note_id": selected["note"]["id"] if selected else None, "watch_id": watch_id,
                    "updated_at": events[-1]["created_at"] if events else study["created_at"]},
                "case": template() if study["mode"] == "case" else None, "source": source,
                "note": selected["note"] if selected else None, "extraction": extraction,
                "review": reviewed["data"] if reviewed else None, "confirmation": confirmation,
                "tracking": tracking, "knowledge": knowledge,
                "observation": observed["data"] if observed else None, "answer": answered["data"] if answered else None,
                "steps": steps, "next_step": next_step, "jobs": jobs,
                "watchlist": self.tracking._watchlist(),
                "model_calls": 0, "external_requests": 0, "catalogue_mutated": False,
                "human_gold": False, "market_denominator_eligible": False}

    def save(self, id, collect_knowledge=False, use_agent=True, tags=None):
        if type(collect_knowledge) is not bool or type(use_agent) is not bool:
            raise ValueError("请明确选择是否收藏和供助手使用")
        tags = [] if tags is None else tags
        if not isinstance(tags, list) or len(tags) > 10 or any(not isinstance(t, str) or not 1 <= len(t.strip()) <= 40 for t in tags):
            raise ValueError("标签须为最多10项有界文字")
        source = self._source()
        with self.db() as db:
            study = self._session(db, id)
            if study["mode"] != "case":
                raise ValueError("已有观察详情不会补造历史保存记录")
            events = self._events(db, id)
            saved = self._latest(events, "saved")
            if saved:
                note_id = saved["data"]["note_id"]
            else:
                comment = "研究流程案例 " + id + "；已保存新闻的个人观察，非独立金标准或ETF影响证明。"
                # Recover an already-created immutable note if a subsequent
                # study-DB write failed. Never reuse another user's old note.
                recovered = next((n for n in self.notes.list()["items"] if n.get("comment") == comment
                                  and n.get("note_hash") == CASE_EXCERPT_HASH), None)
                note = recovered or self.notes.create("saved_excerpt", source["excerpt"], comment, source["selection"], CASE_START, CASE_END, None)["note"]
                note_id = note["id"]
                self._event(db, id, "saved", {"note_id": note_id, "note_hash": note["note_hash"]})
        if collect_knowledge:
            result = self.knowledge.save({"kind": "note", "id": note_id}, tags, use_agent)
            with self.db() as db:
                previous = self._latest(self._events(db, id), "knowledge_saved")
                if not previous or previous["data"]["id"] != result["item"]["id"]:
                    self._event(db, id, "knowledge_saved", {"id": result["item"]["id"], "body_hash": result["item"]["body_hash"]})
        return self.view(id)

    def confirm(self, id, extraction_id, candidate_index, symbols, reason, checks):
        if not isinstance(checks, dict) or set(checks) != set(CHECKS) or any(checks[k] is not True for k in CHECKS):
            raise ValueError("请逐项核对原句、归属、条件、时间和推断边界后再确认")
        text(reason, "观察理由", 500, 1)
        study, events, selected, prior, watch_id = self._state(id)
        if study["mode"] != "case" or not selected:
            raise ValueError("请先保存这个案例的原文")
        if not selected["extractions"]:
            raise ValueError("请先实际提取候选叙事")
        if not prior and selected["extractions"][0]["id"] != extraction_id:
            raise ValueError("提取结果已更新，请核对当前候选")
        result = self.notes.confirm(selected["note"]["id"], extraction_id, candidate_index, symbols, reason)
        candidate = next(e for e in selected["extractions"] if e["id"] == extraction_id)["candidates"][candidate_index]
        confirmation = result["confirmation"]
        with self.db() as db:
            previous = self._latest(self._events(db, id), "reviewed")
            if not previous:
                self._event(db, id, "reviewed", {**confirmation, "checks": dict(checks), "candidate_hash": digest(pack(candidate)),
                                               "review_scope": "explicit_local_user_hypothesis_not_independent_semantic_gold"})
        return self.view(id)

    def scan(self, id):
        study, events, selected, confirmation, watch_id = self._state(id)
        if not watch_id or (study["mode"] == "case" and not self._latest(events, "reviewed")):
            raise ValueError("请先核对并确认观察假说")
        watch = self.tracking.get_watch(watch_id)
        if watch.get("kind") == "registered":
            raise ValueError("已登记档案详情读取既有证据，不生成个人扫描")
        result = self.tracking.scan(watch_id, watch["revision"])
        with self.db() as db:
            self._event(db, id, "scanned", {"watch_id": watch_id, "scan_id": result["scan"]["id"],
                                          "definition_revision": watch["revision"], "evidence_count": result["evidence_count"],
                                          "new_collection_started": False})
        return self.view(id)

    def observe(self, id, symbol, expected_revision, reason="", peek=False):
        if type(peek) is not bool or type(expected_revision) is not int:
            raise ValueError("ETF观察需要准确会话版本和明确的查看方式")
        study, events, selected, confirmation, watch_id = self._state(id)
        if len(events) != expected_revision:
            raise ValueError("研究会话已更新，请刷新后再记录ETF观察")
        current = self.view(id, symbol)
        tracking = current.get("tracking")
        if not tracking or symbol not in tracking["watch"]["symbols"]:
            raise ValueError("请选择本叙事中实际关联的自选ETF")
        if peek:
            return current
        text(reason, "ETF观察说明", 500, 1)
        if study["mode"] == "case" and next(s for s in current["steps"] if s["key"] == "track")["status"] != "complete":
            raise ValueError("请先读取已保存材料，再一起查看叙事与ETF")
        alignment = tracking.get("etf_alignment")
        if not alignment or not alignment.get("price_points"):
            raise ValueError("此ETF尚无可核验的已保存日频价格，无法完成曲线观察")
        proof = {"symbol": symbol, "watch_id": watch_id, "definition_revision": tracking["watch"]["revision"],
                 "scan_id": tracking["scan"]["id"] if tracking.get("scan") else None,
                 "alignment_hash": digest(pack(alignment)), "daily_price_points": len(alignment["price_points"]),
                 "intraday_price_points": len(alignment.get("intraday_points", [])), "reason": reason.strip(),
                 "observed_at": self.now(), "exposure_verified": False, "causal_effect_estimated": False,
                 "scope": "explicit_view_of_saved_curves_not_evidence_of_ETF_influence"}
        with self.db() as db:
            if len(self._events(db, id)) != expected_revision:
                raise ValueError("查看期间会话已更新，请刷新")
            self._event(db, id, "observed", proof)
        return self.view(id, symbol)

    def chat_context(self, id):
        """Minimal host-owned context; personal opt-out remains authoritative."""
        current = self.view(id)
        if any(s["status"] != "complete" for s in current["steps"] if s["key"] in {"save", "extract", "review", "track", "observe"}):
            raise ValueError("请先完成原文核对、材料跟踪和ETF观察")
        note, item, tracking, observation = current["note"], current["knowledge"], current["tracking"], current["observation"]
        if (not item or not item.get("active") or not item.get("use_agent")
                or item.get("source_selection") != {"kind": "note", "id": note["id"]}
                or item.get("body_hash") != note["note_hash"]):
            raise ValueError("请明确收藏本会话的原文，并启用其供助手使用")
        return {"study_id": id, "note_id": note["id"], "note_hash": note["note_hash"],
                "knowledge_item_id": item["id"], "watch_id": tracking["watch"]["id"],
                "watch_revision": tracking["watch"]["revision"], "symbol": observation["symbol"],
                "observation_reason": observation["reason"], "scan_id": observation["scan_id"],
                "personal_hypothesis_not_independent_gold": True,
                "exposure_verified": False, "causal_effect_estimated": False}

    def bind_job(self, id, step, job_id, runtime_pid=None):
        if step not in {"extract", "ask"} or not isinstance(job_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", job_id):
            raise ValueError("研究任务身份不支持")
        current = self.view(id)
        if step == "extract" and not current["note"]:
            raise ValueError("请先保存原文再提取")
        if step == "extract" and current["confirmation"]:
            raise ValueError("本会话已确认原文解释；需要重新提取时请新开案例以保留原确认")
        if step == "ask" and next(s for s in current["steps"] if s["key"] == "observe")["status"] != "complete":
            raise ValueError("请先记录ETF曲线观察再完成案例问答")
        if step == "ask":
            self.chat_context(id)
        if runtime_pid is not None and (type(runtime_pid) is not int or not 0 < runtime_pid < 2 ** 32):
            raise ValueError("研究运行进程身份需要准确的正整数")
        with self.db() as db:
            jobs = [e["data"] for e in self._events(db, id) if e["kind"] == "job"]
            previous = next((j for j in reversed(jobs) if j["step"] == step), None)
            if previous and previous["status"] == "running":
                if previous["job_id"] != job_id:
                    raise ValueError("本步骤已经有运行中的任务")
                return previous
            payload = {"job_id": job_id, "step": step, "status": "running", "run_id": None, "error_type": None,
                       "note_id": current["note"]["id"] if current["note"] else None, "started_at": self.now(),
                       "runtime_pid": runtime_pid}
            self._event(db, id, "job", payload)
        return payload

    def finish_job(self, id, step, job_id, run_id, status, error_type=None):
        if step not in {"extract", "ask"} or status not in {"succeeded", "failed"}:
            raise ValueError("研究任务结果不支持")
        if run_id is not None and (not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", run_id) or run_id in {".", ".."}):
            raise ValueError("研究报告需要安全的本地身份")
        if error_type is not None:
            text(error_type, "任务错误类型", 120)
        current = self.view(id)
        with self.db() as db:
            previous = next((e["data"] for e in reversed(self._events(db, id)) if e["kind"] == "job" and e["data"]["step"] == step), None)
            if not previous or previous["job_id"] != job_id:
                raise ValueError("任务不属于此会话的当前步骤")
            if previous["status"] != "running":
                if (previous["status"], previous["run_id"], previous["error_type"]) != (status, run_id, error_type):
                    raise ValueError("不能改变已完成任务的历史结果")
                return previous
            if status == "succeeded":
                if step == "extract" and (not current["extraction"] or current["extraction"].get("report_ref") != run_id):
                    raise ValueError("提取成功须有真实保存且属于本次运行的结果")
                if step == "ask" and (not current["answer"] or current["answer"].get("job_id") != job_id):
                    raise ValueError("问答成功须有本任务的已核引用结果")
            payload = {**previous, "status": status, "run_id": run_id, "error_type": error_type, "finished_at": self.now()}
            self._event(db, id, "job", payload)
        return payload

    def recover_dead_job(self, id, checker=None):
        """Fail only a positively exited coordinator, without model resubmit.

        `runtime_pid` identifies the preview/server coordinator, not all SDK
        child processes. The receipt explicitly avoids claiming child cleanup.
        A still-live or unknown process, including an apparent reused PID,
        remains running until an authoritative terminal receipt arrives.
        """
        check = checker or process_liveness
        with self.db() as db:
            self._session(db, id)
            events = self._events(db, id)
            jobs = {}
            for event in events:
                if event["kind"] == "job":
                    jobs[event["data"]["step"]] = event["data"]
            recovered, retained = [], []
            for step, previous in jobs.items():
                if previous["status"] != "running":
                    continue
                try:
                    proof = check(previous.get("runtime_pid"))
                except Exception:
                    proof = None
                valid_dead = (isinstance(proof, dict) and proof.get("status") == "dead"
                              and type(previous.get("runtime_pid")) is int and previous["runtime_pid"] > 0
                              and proof.get("pid") == previous["runtime_pid"]
                              and isinstance(proof.get("proof"), str) and 1 <= len(proof["proof"]) <= 120
                              and stamp(proof.get("checked_at")))
                if not valid_dead:
                    retained.append({"step": step, "job_id": previous["job_id"], "status": "running",
                                     "process_status": proof.get("status", "unknown") if isinstance(proof, dict) else "unknown"})
                    continue
                payload = {**previous, "status": "failed", "error_type": "RestartInterrupted", "finished_at": self.now(),
                           "coordinator_exit": {key: proof[key] for key in ("pid", "status", "proof", "checked_at")},
                           "recovery_scope": "coordinator_process_exited_runtime_children_not_certified",
                           "model_resubmitted": False}
                self._event(db, id, "job", payload)
                recovered.append(payload)
        return {"recovered": recovered, "retained": retained, "study": self.view(id),
                "model_calls": 0, "external_requests": 0}

    def record_answer(self, id, job_id, answer, receipts, context, question):
        """Host-only entry point: never expose model answer submission to users."""
        question = text(question, "研究问题", 1200, 1)
        current = self.view(id)
        if not current["note"] or not current["observation"]:
            raise ValueError("案例问答需要已保存原文和实际ETF观察")
        expected_study = self.chat_context(id)
        frozen_study = context.get("study") if isinstance(context, dict) else None
        if not isinstance(frozen_study, dict) or any(frozen_study.get(key) != value for key, value in expected_study.items()):
            raise ValueError("问答范围不属于当前会话的核对与观察版本")
        if context.get("selection") != {"kind": "knowledge", "id": expected_study["knowledge_item_id"]}:
            raise ValueError("案例问答须使用本会话明确启用的知识库资料")
        if not isinstance(answer, dict):
            raise ValueError("需要真实问答结果")
        # Runner answers can contain host-enriched citation metadata; recover
        # the strict model schema and independently validate actual receipts.
        keys = ("chat_context_id", "answer_chinese", "citations", "limitations")
        try:
            canonical = {key: answer[key] for key in keys}
            canonical["citations"] = [{key: c[key] for key in ("library", "item_id", "body_hash", "start", "end", "quote", "url")} for c in answer["citations"]]
        except (KeyError, TypeError):
            raise ValueError("问答缺少原文引用字段") from None
        checks, citations = validate_chat_answer(canonical, receipts, context)
        note = current["note"]
        eligible_knowledge = self.knowledge.snapshot(enabled=True)["items"]
        kb_ids = {i["id"] for i in eligible_knowledge if i.get("source_selection") == {"kind": "note", "id": note["id"]}
                  and i.get("body_hash") == note["note_hash"]}
        supported = any((c["library"] == "knowledge" and c["item_id"] in kb_ids and c["body_hash"] == note["note_hash"]
                         and 0 <= c["start"] < c["end"] <= len(note["text"]) and note["text"][c["start"]:c["end"]] == c["quote"])
                        or (c["library"] == "evidence" and c["item_id"] in {CASE_SELECTION["id"], CASE_SELECTION["id"].removeprefix("corpus:")}
                            and c["body_hash"] == CASE_BODY_HASH and CASE_START <= c["start"] < c["end"] <= CASE_END
                            and note["text"][c["start"]-CASE_START:c["end"]-CASE_START] == c["quote"])
                        for c in citations)
        if not supported:
            raise ValueError("问答必须实际引用本会话的原文片段，不能用别的资料替代")
        jobs = current["jobs"]
        if not jobs["ask"] or jobs["ask"]["job_id"] != job_id or jobs["ask"]["status"] != "running":
            raise ValueError("问答不属于本会话的运行中任务")
        display_scope = {key: context.get(key) for key in ("selection", "action", "as_of", "method_as_of", "chat_context_id", "study")}
        display_scope["knowledge"] = {**(context.get("knowledge") or {}),
                                      "knowledge_searched": checks["knowledge_searched"], "knowledge_citations": checks["knowledge_citations"]}
        proof = {"job_id": job_id, "question": question,
                 "answer": {**canonical, "citations": citations, "human_scope": display_scope,
                            "etf": context.get("etf"), "semantic_support_automatically_certified": False},
                 "context": {k: context.get(k) for k in ("chat_context_id", "context_key", "selection", "action", "knowledge", "dataset_id", "as_of", "method_as_of", "study")},
                 "validation": checks, "receipt_hash": digest(pack(receipts)), "recorded_at": self.now(),
                 "scope": "citation_validated_research_answer_not_semantic_gold_or_trading_signal"}
        with self.db() as db:
            self._event(db, id, "answered", proof)
        return self.view(id)
