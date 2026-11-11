"""Manual discovery plans, isolated from the frozen narrative research registry.

The workbook is untrusted descriptive input.  Original rows stay disabled; only
the four existing authority-news routes below can become executable tasks.
Neither import nor preview performs network or model work.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import sqlite3
from uuid import uuid4
from zipfile import BadZipFile, ZipFile
import xml.etree.ElementTree as ET


CN = timezone(timedelta(hours=8))
LEGACY_VERSION = "sector-news-plan-v1"
V2_VERSION = "sector-news-plan-v2"
VERSION = "sector-news-plan-v3"
DEFAULT_SOURCE = Path("C:/Users/duoran/.codex/.chatgpt-projects/g-p-6ad02831cee88191b3cd0ed40c937d7d/newsroom/data/source_registry.xlsx")
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PROFILES_V1 = (
    {"sector_id": "semiconductor", "label": "半导体", "profile_version": 1,
     "etf_tickers": ["159995.SZ"], "theme_terms": ["半导体", "芯片", "集成电路"],
     "etf_binding_status": "existing_watch_observation_not_economic_exposure",
     "query": "半导体", "research_denominator_eligible": False},
    {"sector_id": "low_altitude", "label": "低空经济", "profile_version": 1,
     "etf_tickers": [], "theme_terms": ["低空经济", "通用航空", "无人机", "eVTOL"],
     "etf_binding_status": "unbound_pending_index_and_holdings_verification",
     "query": "低空经济", "research_denominator_eligible": False},
)
PROFILES_V2 = tuple({**profile, "profile_version": 2} for profile in PROFILES_V1)
ROUTES = (
    ("media-csb", "中国证券报"), ("media-ssb", "上海证券报"),
    ("media-stcn", "证券时报"), ("media-zqrb", "证券日报"),
)
# Explicit observed publisher spellings, frozen into v2 tasks.  Do not infer
# arbitrary aliases from URLs, partial names, imported metadata or user tags.
PUBLISHER_LABELS_V2 = {
    source_id: [label, "上海证券报·中国证券网"] if source_id == "media-ssb" else [label]
    for source_id, label in ROUTES
}
ACCEPTED_PUBLISHER_LABELS = {**PUBLISHER_LABELS_V2,
    "media-csb": ["中国证券报", "中国证券报·中证金牛座"],
    "media-stcn": ["证券时报", "证券时报网"]}
SECTOR_QUERIES_V3 = {"semiconductor": {"media-csb": "半导体", "media-ssb": "芯片",
    "media-stcn": "半导体", "media-zqrb": "集成电路"},
    "low_altitude": {source_id: "低空经济" for source_id, _ in ROUTES}}
PROFILES = tuple({**profile, "profile_version": 3,
                  "queries_by_source": SECTOR_QUERIES_V3[profile["sector_id"]]} for profile in PROFILES_V1)
VERSION_PROFILES = {LEGACY_VERSION: PROFILES_V1, V2_VERSION: PROFILES_V2, VERSION: PROFILES}
VERSION_LABELS = {V2_VERSION: PUBLISHER_LABELS_V2, VERSION: ACCEPTED_PUBLISHER_LABELS}
# Exact, reviewed links.  This is not fuzzy publisher/URL inference.
IMPORT_ROUTE_LINKS = {
    "M04": ("上海证券报·中国证券网", "https://www.cnstock.com/", "media-ssb", "上海证券报"),
    "M05": ("证券时报网", "https://www.stcn.com/", "media-stcn", "证券时报"),
}
LIMITS_V1_V2 = {
    "manual_only": True, "max_tasks": 4, "pages_per_query": 2, "page_size": 10,
    "max_body_requests": 8, "max_body_requests_per_task": 2, "lookback_days": 7,
    "research_denominator_eligible": False,
    "source_urls_are_executable": False, "automatic_watermark_advance": False,
    "coverage_complete": False, "company_terms_included": False,
    "disclosure": "定向发现新闻；每报至多2页、每页10条候选，每报至多2次正文请求，不代表全站或全部行业新闻覆盖。候选源未启用；不进入研究分母。",
}
LIMITS = {**LIMITS_V1_V2, "max_body_requests": 16, "max_body_requests_per_task": 4,
          "max_article_candidates_per_task": 2, "article_redirect_policy": "same_article_host_once_https_v1",
          "disclosure": "定向发现新闻；每报至多2页、每页10条候选，至多2篇正文候选、4次正文HTTP请求（含至多一次已观测同文章跨频道跳转），全轮至多16次正文请求。不代表完整行业新闻覆盖；不进入研究分母。"}
VERSION_LIMITS = {LEGACY_VERSION: LIMITS_V1_V2, V2_VERSION: LIMITS_V1_V2, VERSION: LIMITS}


def _pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return sha256(_pack(value).encode("utf-8")).hexdigest()


def _copy(value):
    return json.loads(_pack(value))


def _xml(blob):
    # Source OOXML uses UTF-8; reject NUL/UTF-16 rather than allowing an encoded
    # DTD to bypass the byte-level entity check before ElementTree sees it.
    if b"\x00" in blob or b"<!DOCTYPE" in blob.upper() or b"<!ENTITY" in blob.upper():
        raise ValueError("来源清单XML不能包含DTD或实体")
    try:
        return ET.fromstring(blob)
    except ET.ParseError:
        raise ValueError("来源清单XML不完整") from None


def _workbook(blob):
    """Read all actual rows on every sheet, never table/filter dimensions."""
    if not blob or len(blob) > 2_000_000:
        raise ValueError("来源清单文件为空或超过2MB")
    try:
        with ZipFile(BytesIO(blob)) as archive:
            members = archive.infolist()
            names = [x.filename for x in members]
            if len(names) > 200 or len(names) != len(set(names)) or sum(x.file_size for x in members) > 10_000_000:
                raise ValueError("来源清单ZIP结构超出范围")
            if any(x.flag_bits & 1 for x in members):
                raise ValueError("来源清单不能加密")
            strings = []
            if "xl/sharedStrings.xml" in names:
                strings = ["".join(x.itertext()) for x in _xml(archive.read("xl/sharedStrings.xml"))]
            relationships = {}
            for item in _xml(archive.read("xl/_rels/workbook.xml.rels")):
                if item.get("TargetMode") == "External":
                    continue
                relationships[item.attrib["Id"]] = item.attrib["Target"]
            sheets = []
            for sheet in _xml(archive.read("xl/workbook.xml")).findall("s:sheets/s:sheet", NS):
                target = relationships.get(sheet.get("{" + REL + "}id"))
                if not target:
                    raise ValueError("来源清单工作表关系无效")
                member = target.lstrip("/") if target.startswith("/") else posixpath.normpath("xl/" + target)
                if ".." in PurePosixPath(member).parts or not member.startswith("xl/") or "\\" in member:
                    raise ValueError("来源清单工作表路径越界")
                rows = []
                seen_rows = set()
                for row in _xml(archive.read(member)).findall("s:sheetData/s:row", NS):
                    number = int(row.attrib["r"])
                    if number <= 0 or number in seen_rows or len(rows) >= 2000:
                        raise ValueError("来源清单行号重复或超出范围")
                    seen_rows.add(number)
                    cells = {}
                    for cell in row.findall("s:c", NS):
                        address = cell.get("r", "")
                        match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]*)", address)
                        if not match or int(match.group(2)) != number or match.group(1) in cells:
                            raise ValueError("来源清单单元格地址无效")
                        if cell.find("s:f", NS) is not None:
                            raise ValueError("来源清单不能用公式作为来源字段")
                        value = cell.find("s:v", NS)
                        text = value.text or "" if value is not None else ""
                        if cell.get("t") == "s":
                            index = int(text)
                            if index < 0 or index >= len(strings):
                                raise ValueError("来源清单共享文字索引无效")
                            text = strings[index]
                        elif cell.get("t") == "inlineStr":
                            inline = cell.find("s:is", NS)
                            text = "".join(inline.itertext()) if inline is not None else ""
                        if len(text) > 20000:
                            raise ValueError("来源清单单元格文字过长")
                        cells[match.group(1)] = text
                    rows.append({"row": number, "cells": cells})
                sheets.append({"name": sheet.attrib["name"], "rows": rows})
            if len(sheets) > 10 or not sheets or len({s["name"] for s in sheets}) != len(sheets):
                raise ValueError("来源清单工作表数量或名称无效")
            return sheets
    except (BadZipFile, KeyError, IndexError, OverflowError, TypeError):
        raise ValueError("来源清单不是有效的OOXML工作簿") from None


def _parse(blob):
    sheets = _workbook(blob)
    candidates = [(s, r) for s in sheets for r in s["rows"] if "ID" in r["cells"].values()
                  and "信源名称" in r["cells"].values() and "入口URL" in r["cells"].values()]
    if len(candidates) != 1:
        raise ValueError("来源清单必须包含唯一的ID、信源名称、入口URL表头")
    sheet, header = candidates[0]
    labels = [x for x in header["cells"].values() if x]
    if len(labels) != len(set(labels)):
        raise ValueError("来源清单列名重复")
    id_column = next(k for k, v in header["cells"].items() if v == "ID")
    titles = [v for r in sheet["rows"] if r["row"] < header["row"] for v in r["cells"].values()]
    versions = [m.group(1) for t in titles if (m := re.search(r"信源清单\s*v([0-9]+(?:\.[0-9]+)+)", t))]
    if len(versions) != 1:
        raise ValueError("来源清单缺少唯一原始版本")
    sources, seen = [], set()
    for row in sheet["rows"]:
        if row["row"] <= header["row"] or not any(row["cells"].values()):
            continue
        identifier = row["cells"].get(id_column, "")
        if not re.fullmatch(r"[A-Z][A-Z0-9-]{1,31}", identifier):
            raise ValueError("来源清单存在缺失或非法ID")
        if identifier in seen:
            raise ValueError("来源清单ID重复")
        seen.add(identifier)
        fields = {label: row["cells"].get(column, "") for column, label in header["cells"].items() if label}
        if not fields["信源名称"].strip() or len(fields["信源名称"]) > 300:
            raise ValueError("来源清单信源名称无效")
        for value in fields.values():
            if any(ord(c) < 32 and c not in "\t\n\r" for c in value):
                raise ValueError("来源清单含非法控制字符")
        link = IMPORT_ROUTE_LINKS.get(identifier)
        mapping = None
        if link and fields["信源名称"] == link[0] and fields["入口URL"] == link[1]:
            mapping = {"source_id": link[2], "adapter": "authority_news", "publisher": link[3],
                       "status": "approved", "basis": "reviewed_exact_original_id_label_and_url"}
        sources.append({"id": identifier, "source_id": identifier, "label": fields["信源名称"],
                        "original_fields": fields, "original_sheet": sheet["name"],
                        "original_row": row["row"], "original_cells": row["cells"],
                        "original_row_sha256": _digest(row), "state": "candidate", "enabled": False,
                        "route_mapping": mapping, "research_denominator_eligible": False})
    if not sources or len(sources) > 500:
        raise ValueError("来源清单记录数无效")
    declared = [int(m.group(1)) for t in titles if (m := re.search(r"共\s*([0-9]+)\s*个信源", t))]
    if declared and (len(set(declared)) != 1 or declared[0] != len(sources)):
        raise ValueError("来源清单声明数量与实际全部记录不符")
    return {"source_registry_version": versions[0], "source_count": len(sources),
            "sheets": sheets, "sources": sources, "content_sha256": _digest(sheets)}


class SectorNewsPlan:
    def __init__(self, root, path=None, source_workbook=None):
        self.root = Path(root).resolve()
        self.path = Path(path).resolve() if path else self.root / ".private-social/sector-news/news.sqlite"
        self.source_workbook = Path(source_workbook).resolve() if source_workbook is not None else DEFAULT_SOURCE
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sector_source_imports(
                    import_id TEXT PRIMARY KEY, workbook_sha256 TEXT UNIQUE NOT NULL,
                    imported_at TEXT NOT NULL, payload TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
                    workbook_blob BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS sector_news_plans(
                    plan_id TEXT PRIMARY KEY, import_id TEXT NOT NULL, created_at TEXT NOT NULL,
                    payload TEXT NOT NULL, sha256 TEXT NOT NULL);
                CREATE TRIGGER IF NOT EXISTS sector_import_no_update BEFORE UPDATE ON sector_source_imports
                    BEGIN SELECT RAISE(ABORT, 'immutable sector source import'); END;
                CREATE TRIGGER IF NOT EXISTS sector_import_no_delete BEFORE DELETE ON sector_source_imports
                    BEGIN SELECT RAISE(ABORT, 'immutable sector source import'); END;
                CREATE TRIGGER IF NOT EXISTS sector_plan_no_update BEFORE UPDATE ON sector_news_plans
                    BEGIN SELECT RAISE(ABORT, 'immutable sector news plan'); END;
                CREATE TRIGGER IF NOT EXISTS sector_plan_no_delete BEFORE DELETE ON sector_news_plans
                    BEGIN SELECT RAISE(ABORT, 'immutable sector news plan'); END;
            """)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _stamp():
        return datetime.now(CN).isoformat()

    @staticmethod
    def _import_summary(payload):
        return {key: payload[key] for key in ("import_id", "workbook_sha256", "content_sha256", "source_registry_version", "source_count", "imported_at")}

    @staticmethod
    def _verified_import(row):
        if row is None:
            raise ValueError("请先迁入来源清单，再预览任务")
        payload = json.loads(row["payload"])
        if _digest(payload) != row["payload_sha256"] or payload.get("import_id") != row["import_id"]:
            raise ValueError("已保存来源清单校验失败")
        if sha256(row["workbook_blob"]).hexdigest() != row["workbook_sha256"] or payload.get("workbook_sha256") != row["workbook_sha256"]:
            raise ValueError("已保存原始工作簿校验失败")
        parsed = _parse(row["workbook_blob"])
        for key in ("source_registry_version", "source_count", "content_sha256", "sheets", "sources"):
            if payload.get(key) != parsed[key]:
                raise ValueError("已保存来源清单与原始工作簿不一致")
        return payload

    def catalogue(self):
        with closing(self._db()) as db:
            imports = [self._verified_import(r) for r in db.execute("SELECT * FROM sector_source_imports ORDER BY rowid DESC")]
        current = imports[0] if imports else None
        available = self.source_workbook.is_file()
        return {"schema_version": VERSION, "imports": [self._import_summary(x) for x in imports],
                "sources": _copy(current["sources"]) if current else [], "profiles": _copy(PROFILES),
                "counts": {"imported_sources": current["source_count"] if current else 0,
                           "candidate_disabled_sources": current["source_count"] if current else 0,
                           "approved_routes": 4, "planned_tasks_per_sector": 4},
                "import_available": {"available": available, "status": "available" if available else "missing",
                                     "source_label": "本机低空资讯来源清单", "path_exposed": False},
                "limits": _copy(LIMITS)}

    def import_sources(self):
        if not self.source_workbook.is_file():
            raise ValueError("本机来源工作簿不可用；已有导入与任务仍可读取")
        if self.source_workbook.stat().st_size > 2_000_000:
            raise ValueError("来源清单文件超过2MB")
        with self.source_workbook.open("rb") as source:
            blob = source.read(2_000_001)
        parsed = _parse(blob)
        digest = sha256(blob).hexdigest()
        with closing(self._db()) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM sector_source_imports WHERE workbook_sha256=?", (digest,)).fetchone()
            if existing:
                payload = self._verified_import(existing)
                reused = True
            else:
                payload = {**parsed, "schema_version": VERSION, "import_id": "sector-import-" + uuid4().hex,
                           "workbook_sha256": digest, "imported_at": self._stamp(),
                           "origin_label": "本机低空资讯来源清单", "research_denominator_eligible": False}
                db.execute("INSERT INTO sector_source_imports VALUES(?,?,?,?,?,?)",
                           (payload["import_id"], digest, payload["imported_at"], _pack(payload), _digest(payload), blob))
                reused = False
            db.commit()
        return {"imported": not reused, "reused": reused, "import": self._import_summary(payload), "catalogue": self.catalogue()}

    def preview(self, sector_id):
        if not isinstance(sector_id, str) or sector_id not in {x["sector_id"] for x in PROFILES}:
            raise ValueError("板块ID无效；仅支持半导体和低空经济模板")
        profile = _copy(next(x for x in PROFILES if x["sector_id"] == sector_id))
        with closing(self._db()) as db:
            db.execute("BEGIN IMMEDIATE")
            imported = self._verified_import(db.execute("SELECT * FROM sector_source_imports ORDER BY rowid DESC LIMIT 1").fetchone())
            stamp = self._stamp()
            cutoff = datetime.fromisoformat(stamp).astimezone(CN)
            tasks = []
            for index, (source_id, label) in enumerate(ROUTES, 1):
                imported_ids = [s["id"] for s in imported["sources"] if s.get("route_mapping", {}) and s["route_mapping"]["source_id"] == source_id]
                tasks.append({"id": "task-" + str(index).zfill(2), "task_id": "task-" + str(index).zfill(2),
                              "source_id": source_id, "source_label": label, "adapter": "authority_news",
                              "publisher": label, "query": profile["queries_by_source"][source_id], "state": "pending",
                              "accepted_publisher_labels": _copy(ACCEPTED_PUBLISHER_LABELS[source_id]),
                              "route_status": "approved", "source_origin": "existing_adapter_route",
                              "imported_source_ids": imported_ids, "research_denominator_eligible": False})
            payload = {"schema_version": VERSION, "plan_id": "sector-plan-" + uuid4().hex,
                       "import_id": imported["import_id"], "import_workbook_sha256": imported["workbook_sha256"],
                       "import_content_sha256": imported["content_sha256"], "source_registry_version": imported["source_registry_version"],
                       "profile": profile, "profile_version": profile["profile_version"], "sector_id": sector_id,
                       "created_at": stamp, "window": {"timezone": "Asia/Shanghai", "start": (cutoff - timedelta(days=7)).isoformat(),
                                                         "cutoff": cutoff.isoformat(), "lookback_days": 7},
                       "tasks": tasks, "coverage": {"imported_sources": imported["source_count"],
                           "candidate_disabled_sources": imported["source_count"], "approved_routes": 4,
                           "planned_tasks": 4, "imported_route_mappings": sum(bool(s["route_mapping"]) for s in imported["sources"]),
                           "coverage_complete": False}, "limits": _copy(LIMITS), "research_denominator_eligible": False}
            digest = _digest(payload)
            db.execute("INSERT INTO sector_news_plans VALUES(?,?,?,?,?)", (payload["plan_id"], payload["import_id"], stamp, _pack(payload), digest))
            db.commit()
        return {**payload, "hash": digest}

    def get_plan(self, plan_id):
        if not isinstance(plan_id, str) or not re.fullmatch(r"sector-plan-[0-9a-f]{32}", plan_id):
            raise ValueError("任务计划ID无效")
        with closing(self._db()) as db:
            row = db.execute("SELECT * FROM sector_news_plans WHERE plan_id=?", (plan_id,)).fetchone()
            if row is None:
                raise ValueError("任务计划不存在")
            payload = json.loads(row["payload"])
            if _digest(payload) != row["sha256"] or payload.get("plan_id") != plan_id or payload.get("import_id") != row["import_id"]:
                raise ValueError("任务计划完整性校验失败")
            imported = self._verified_import(db.execute("SELECT * FROM sector_source_imports WHERE import_id=?", (row["import_id"],)).fetchone())
            if payload.get("import_workbook_sha256") != imported["workbook_sha256"] or payload.get("import_content_sha256") != imported["content_sha256"]:
                raise ValueError("任务计划与冻结来源清单不一致")
            self._validate_plan(payload, imported)
        return {**payload, "hash": row["sha256"]}

    @staticmethod
    def _validate_plan(payload, imported):
        """Reject a recomputed checksum on a malformed or expanded worker spec."""
        expected_keys = {"schema_version", "plan_id", "import_id", "import_workbook_sha256", "import_content_sha256",
                         "source_registry_version", "profile", "profile_version", "sector_id", "created_at",
                         "window", "tasks", "coverage", "limits", "research_denominator_eligible"}
        version = payload.get("schema_version")
        profiles = VERSION_PROFILES.get(version, ()) if isinstance(version, str) else ()
        profile = next((p for p in profiles if p["sector_id"] == payload.get("sector_id")), None)
        if (set(payload) != expected_keys or profile is None
                or payload.get("profile") != profile or type(payload.get("profile_version")) is not int
                or payload["profile_version"] != profile["profile_version"] or payload.get("limits") != VERSION_LIMITS.get(version)
                or payload.get("research_denominator_eligible") is not False
                or payload.get("source_registry_version") != imported["source_registry_version"]):
            raise ValueError("任务计划配置校验失败")
        window = payload.get("window")
        if not isinstance(window, dict) or set(window) != {"timezone", "start", "cutoff", "lookback_days"}:
            raise ValueError("任务计划时间窗无效")
        try:
            start = datetime.fromisoformat(window["start"])
            cutoff = datetime.fromisoformat(window["cutoff"])
            created = datetime.fromisoformat(payload["created_at"])
            valid_window = (start.utcoffset() == timedelta(hours=8) and cutoff.utcoffset() == timedelta(hours=8)
                            and created == cutoff and cutoff - start == timedelta(days=7))
        except (TypeError, ValueError, KeyError):
            valid_window = False
        if not valid_window or window.get("timezone") != "Asia/Shanghai" or type(window.get("lookback_days")) is not int or window["lookback_days"] != 7:
            raise ValueError("任务计划时间窗无效")
        tasks = payload.get("tasks")
        if not isinstance(tasks, list) or len(tasks) != 4:
            raise ValueError("任务计划只能包含四报各一项任务")
        for index, ((source_id, label), task) in enumerate(zip(ROUTES, tasks), 1):
            imported_ids = [s["id"] for s in imported["sources"] if s["route_mapping"] and s["route_mapping"]["source_id"] == source_id]
            expected = {"id": "task-" + str(index).zfill(2), "task_id": "task-" + str(index).zfill(2),
                        "source_id": source_id, "source_label": label, "adapter": "authority_news", "publisher": label,
                        "query": profile["queries_by_source"][source_id] if version == VERSION else profile["query"], "state": "pending", "route_status": "approved",
                        "source_origin": "existing_adapter_route", "imported_source_ids": imported_ids,
                        "research_denominator_eligible": False}
            if version in VERSION_LABELS:
                expected["accepted_publisher_labels"] = VERSION_LABELS[version][source_id]
            if task != expected:
                raise ValueError("任务计划包含未批准或已更改的来源、查询或状态")
        expected_coverage = {"imported_sources": imported["source_count"], "candidate_disabled_sources": imported["source_count"],
                             "approved_routes": 4, "planned_tasks": 4,
                             "imported_route_mappings": sum(bool(s["route_mapping"]) for s in imported["sources"]),
                             "coverage_complete": False}
        if payload.get("coverage") != expected_coverage:
            raise ValueError("任务计划覆盖声明与冻结来源不符")
