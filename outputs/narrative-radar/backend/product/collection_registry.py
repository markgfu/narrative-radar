"""Versioned, local collection-list settings, separate from evidence and source trust.

User taxonomy labels are literal organization metadata. They never certify an
issuer, raise an evidence grade, execute a prompt, or authorize a new network route.
Jobs consume an immutable snapshot, rather than following later list edits.
"""
from contextlib import contextmanager, closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from uuid import uuid4


VERSION = "collection-registry-v0.1"
CN = timezone(timedelta(hours=8))
SOURCE_TYPES = ("official", "fund_profile", "securities_research", "authority_media", "social", "community", "podcast", "blog", "newsletter", "other")
CONTENT_TYPES = ("announcement", "report", "news", "discussion", "research_metadata", "RSS", "official_document", "fund_profile")
VERIFICATION = ("verified_original", "provider_label_only", "metadata_only", "browser_required", "unverified")
MEDIA = ("中国证券报", "上海证券报", "证券时报", "证券日报")
SOCIAL = ("xueqiu", "x", "weibo", "xiaohongshu")
ADAPTERS = ("profile", "official_documents", "authority_news", "research_report", "social", "subscription_rss")
MAX_ACTIVE_SOURCES = 64
MAX_COLLECTION_BYTES = 150_000
MAX_WORKER_SPEC_BYTES = 300_000


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def now():
    return datetime.now(CN).isoformat()


def literal(value, maximum, field):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or any(
        unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value
    ):
        raise ValueError(field + "须为非空、无控制字符的文字，长度不能超过 " + str(maximum))
    return value.strip()


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9._-]{0,79}", value):
        raise ValueError("采集来源 ID 不合法")
    return value


def acquisition_text(value, maximum, field, multiline=False):
    # Descriptive metadata only: never consumed as a network route or command.
    if not isinstance(value, str):
        raise ValueError(field + "须为文字")
    value = value.replace("\r\n", "\n").strip()
    checked = value.replace("\n", "") if multiline else value
    if len(value) > maximum or any(unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in checked):
        raise ValueError(field + "含控制字符或超过 " + str(maximum) + " 字")
    return value


def _base_tags(source_type, content, topics=None):
    return {"type": source_type, "topics": topics or [], "content": content}


def defaults():
    rows = [
        {"id": "profile", "label": "ETF 基础资料与披露持仓", "adapter": "profile", "enabled": True,
         "settings": {}, "tags": _base_tags("fund_profile", "fund_profile", ["ETF", "跟踪指数", "披露持仓"])},
        {"id": "official-documents", "label": "已知官方文件与基金公告", "adapter": "official_documents", "enabled": True,
         "settings": {}, "tags": _base_tags("official", "official_document", ["基金公告", "原始披露"])},
    ]
    for source_id, media in zip(("media-csb", "media-ssb", "media-stcn", "media-zqrb"), MEDIA):
        rows.append({"id": source_id, "label": media, "adapter": "authority_news", "enabled": True,
                     "settings": {"media_name": media}, "tags": _base_tags("authority_media", "news", ["证券市场", "行业新闻"])})
    rows.append({"id": "research-reports", "label": "券商与机构研报目录", "adapter": "research_report", "enabled": True,
                 "settings": {}, "tags": _base_tags("securities_research", "research_metadata", ["行业研究", "研报目录"])})
    for platform, label in zip(SOCIAL, ("雪球", "X", "微博（浏览器与日期待核验）", "小红书（浏览器与日期待核验）")):
        rows.append({"id": "social-" + platform, "label": label, "adapter": "social",
                     "enabled": platform in {"xueqiu", "x"}, "settings": {"platform": platform},
                     "tags": _base_tags("social" if platform in {"x", "weibo"} else "community", "discussion", ["投资者讨论"])})
    return rows


class CollectionRegistry:
    def __init__(self, root, path=None, *, subscription_validator=None, clock=None):
        self.root = Path(root).resolve()
        self.path = Path(path).resolve() if path else self.root / ".private-social/etf-onboarding/collection-list.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.subscription_validator = subscription_validator
        self.clock = clock or now
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS registry_state(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS collection_sources(id TEXT PRIMARY KEY, natural_key TEXT UNIQUE NOT NULL,
                    payload TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0, archived_at TEXT);
                CREATE TABLE IF NOT EXISTS collection_snapshots(revision INTEGER PRIMARY KEY,
                    recorded_at TEXT NOT NULL, action TEXT NOT NULL, source_id TEXT,
                    payload TEXT NOT NULL, sha256 TEXT NOT NULL);
                CREATE TRIGGER IF NOT EXISTS collection_snapshot_no_update BEFORE UPDATE ON collection_snapshots
                    BEGIN SELECT RAISE(ABORT, 'immutable collection snapshot'); END;
                CREATE TRIGGER IF NOT EXISTS collection_snapshot_no_delete BEFORE DELETE ON collection_snapshots
                    BEGIN SELECT RAISE(ABORT, 'immutable collection snapshot'); END;
            """)
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute("SELECT revision FROM registry_state WHERE id=1").fetchone() is None:
                    stamp = self._now()
                    for source in defaults():
                        row, key = self._new_source(source, stamp)
                        db.execute("INSERT INTO collection_sources VALUES(?,?,?,0,NULL)", (row["id"], key, pack(row)))
                    db.execute("INSERT INTO registry_state VALUES(1,1)")
                    self._save_snapshot(db, 1, stamp, "initialized", None)
                db.commit()
            except BaseException:
                db.rollback()
                raise
        # Verify the persisted current snapshot before exposing it to a worker.
        self.snapshot()

    def _now(self):
        value = self.clock()
        if not isinstance(value, str):
            raise ValueError("采集清单时钟必须是含时区时间")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError()
        except (ValueError, TypeError):
            raise ValueError("采集清单时钟必须是含时区时间") from None
        return parsed.isoformat()

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def taxonomy():
        return {"schema_version": VERSION,
                "types": [{"value": value, "label": label} for value, label in zip(SOURCE_TYPES,
                    ("官方机构", "基金基础资料", "证券研究", "权威媒体", "社交平台", "社区", "播客", "博客", "Newsletter", "其他"))],
                "content": [{"value": value, "label": label} for value, label in zip(CONTENT_TYPES,
                    ("公告", "报告", "新闻", "讨论", "研报目录", "RSS", "官方文件", "基金资料"))],
                "verification": [{"value": value, "label": label} for value, label in zip(VERIFICATION,
                    ("原始资料已核验", "仅供应商来源标签", "仅目录或基础信息", "需浏览器或日期核验", "未核验"))],
                "adapters": list(ADAPTERS), "media_names": list(MEDIA), "social_platforms": list(SOCIAL),
                "editable_fields": ["label", "enabled", "source_location", "collection_note", "tags.type", "tags.topics", "tags.content"],
                "managed_fields": ["id", "adapter", "tags.verification", "created_at", "updated_at"],
                "topic_limit": 8, "topic_length_limit": 30, "max_active_sources": MAX_ACTIVE_SOURCES,
                "max_snapshot_bytes": MAX_COLLECTION_BYTES,
                "explanation": "标签用于组织用户的采集清单。类型、主题与内容标签不能提高来源可信度、论文评级或原文核验等级。主题只按文字保存，不作为指令执行。",
                "verification_scope": "核验状态由适配器能力约束，不代表整个来源的未来文章都已核验；每份原文仍需独立验证。",
                "unsupported_social_policy": "微博和小红书保留在清单中，首版暂停后台采集，需浏览器与日期核验。",
                "acquisition_metadata_policy": "采集来源和方式说明是可编辑的文字记录，随清单版本保存；填写网址不改变已接通的采集路线。新的 RSS 接入请在我的订阅中添加。",
                "subscription_policy": "仅引用服务器已验证存在的个人订阅 ID；固定配置不接受新的 RSS URL、Cookie 或请求头。"}

    def _settings(self, adapter, settings):
        if adapter not in ADAPTERS or not isinstance(settings, dict):
            raise ValueError("采集适配器或配置不支持")
        if adapter in {"profile", "official_documents", "research_report"}:
            if settings:
                raise ValueError("该固定适配器不接受网址、请求头或额外配置")
            return {}, adapter, "metadata_only"
        if adapter == "authority_news":
            if set(settings) != {"media_name"} or settings["media_name"] not in MEDIA:
                raise ValueError("媒体采集仅支持清单中的四家证券报")
            return {"media_name": settings["media_name"]}, adapter + ":" + settings["media_name"], "provider_label_only"
        if adapter == "social":
            if set(settings) != {"platform"} or settings["platform"] not in SOCIAL:
                raise ValueError("社交采集仅支持已配置的四个平台")
            platform = settings["platform"]
            return {"platform": platform}, adapter + ":" + platform, "browser_required" if platform in {"weibo", "xiaohongshu"} else "unverified"
        if set(settings) != {"source_id"} or not isinstance(settings["source_id"], str) or not re.fullmatch(r"subscription-[a-f0-9]{16}", settings["source_id"]):
            raise ValueError("RSS 清单仅支持现有个人订阅 ID")
        if self.subscription_validator is None:
            raise ValueError("尚未接入个人订阅核验，暂不能添加 RSS 引用")
        try:
            verified = self.subscription_validator(settings["source_id"])
        except Exception:
            raise ValueError("找不到可引用的个人订阅") from None
        if verified is not True and not (isinstance(verified, dict) and verified.get("source_id") == settings["source_id"]):
            raise ValueError("找不到可引用的个人订阅")
        return {"source_id": settings["source_id"]}, adapter + ":" + settings["source_id"], "metadata_only"

    @staticmethod
    def _tags(tags, verification, previous=None):
        if not isinstance(tags, dict) or set(tags) - {"type", "topics", "content", "verification"}:
            raise ValueError("来源标签字段不支持")
        result = dict(previous or _base_tags("other", "news"))
        result.update(tags)
        if result.get("type") not in SOURCE_TYPES or result.get("content") not in CONTENT_TYPES:
            raise ValueError("来源类型或内容类型不支持")
        topics = result.get("topics", [])
        if not isinstance(topics, list) or len(topics) > 8:
            raise ValueError("主题标签最多 8 项")
        result["topics"] = list(dict.fromkeys(literal(value, 30, "主题标签") for value in topics))
        if "verification" in tags and tags["verification"] != verification:
            raise ValueError("原文核验状态由系统维护，不能通过用户标签升级")
        result["verification"] = verification
        return result

    @staticmethod
    def _enabled(value, adapter, settings):
        if type(value) is not bool:
            raise ValueError("采集启用状态必须为布尔值")
        if value and adapter == "social" and settings["platform"] in {"weibo", "xiaohongshu"}:
            raise ValueError("该平台后台正文与日期仍需核验，请暂时保持暂停")
        return value

    def _new_source(self, source, stamp):
        if not isinstance(source, dict) or set(source) - {"id", "label", "adapter", "enabled", "tags", "settings", "source_location", "collection_note"}:
            raise ValueError("采集来源字段不支持")
        adapter = source.get("adapter")
        settings, key, verification = self._settings(adapter, source.get("settings", {}))
        return {"id": identifier(source.get("id", "collection-" + uuid4().hex[:16])),
                "label": literal(source.get("label"), 120, "来源名称"), "adapter": adapter,
                "enabled": self._enabled(source.get("enabled", True), adapter, settings),
                "tags": self._tags(source.get("tags", {}), verification), "settings": settings,
                "source_location": acquisition_text(source.get("source_location", ""), 500, "采集来源"),
                "collection_note": acquisition_text(source.get("collection_note", ""), 600, "采集方式说明", multiline=True),
                "created_at": stamp, "updated_at": stamp}, key

    @staticmethod
    def _current_revision(db):
        return db.execute("SELECT revision FROM registry_state WHERE id=1").fetchone()[0]

    @classmethod
    def _revision_guard(cls, db, expected):
        if type(expected) is not int or expected != cls._current_revision(db):
            raise ValueError("采集清单版本已变化，请刷新后重试")

    @staticmethod
    def _save_snapshot(db, revision, stamp, action, source_id):
        sources = [json.loads(row[0]) for row in db.execute("SELECT payload FROM collection_sources WHERE archived=0 ORDER BY rowid")]
        snapshot = {"schema_version": VERSION, "revision": revision, "sources": sources,
                    "recorded_at": stamp, "source_tags_are_user_metadata": True,
                    "automatic_collection": False, "model_calls": 0}
        payload = pack(snapshot)
        digest = sha256(payload.encode()).hexdigest()
        if len(pack({**snapshot, "snapshot_sha256": digest}).encode()) > MAX_COLLECTION_BYTES:
            raise ValueError("采集清单整体超过 150,000 字节，请减少来源或标签")
        db.execute("INSERT INTO collection_snapshots VALUES(?,?,?,?,?,?)", (revision, stamp, action, source_id, payload, digest))
        db.execute("UPDATE registry_state SET revision=? WHERE id=1", (revision,))

    def snapshot(self, revision=None):
        with self.db() as db:
            if revision is None:
                revision = self._current_revision(db)
            if type(revision) is not int or revision < 1:
                raise ValueError("采集清单版本不合法")
            row = db.execute("SELECT payload,sha256 FROM collection_snapshots WHERE revision=?", (revision,)).fetchone()
            if row is None:
                raise ValueError("找不到该采集清单历史版本")
            if sha256(row["payload"].encode()).hexdigest() != row["sha256"]:
                raise ValueError("采集清单快照校验不一致")
            result = json.loads(row["payload"])
            if result["revision"] != revision:
                raise ValueError("采集清单快照版本不一致")
            result["snapshot_sha256"] = row["sha256"]
            return result

    def history(self, limit=100):
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("清单历史数量超出允许范围")
        with self.db() as db:
            rows = db.execute("SELECT revision,recorded_at,action,source_id,sha256,payload FROM collection_snapshots ORDER BY revision DESC LIMIT ?", (limit,)).fetchall()
            return [{"revision": row["revision"], "recorded_at": row["recorded_at"], "action": row["action"],
                     "source_id": row["source_id"], "snapshot_sha256": row["sha256"],
                     "source_count": len(json.loads(row["payload"])["sources"])} for row in rows]

    def add(self, source, expected_revision):
        stamp = self._now()
        row, key = self._new_source(source, stamp)
        with self.db() as db:
            self._revision_guard(db, expected_revision)
            existing = db.execute("SELECT id,payload,archived FROM collection_sources WHERE natural_key=?", (key,)).fetchone()
            if existing and not existing["archived"]:
                raise ValueError("该采集来源已在清单中，同一平台或媒体不能重复添加")
            if db.execute("SELECT COUNT(*) FROM collection_sources WHERE archived=0").fetchone()[0] >= MAX_ACTIVE_SOURCES:
                raise ValueError("采集清单最多 64 项")
            if existing:
                old = json.loads(existing["payload"])
                if "id" in source and row["id"] != existing["id"]:
                    raise ValueError("恢复同一采集来源时须使用原 ID")
                row.update(id=existing["id"], created_at=old["created_at"])
                db.execute("UPDATE collection_sources SET payload=?,archived=0,archived_at=NULL WHERE id=?", (pack(row), row["id"]))
                action = "restored"
            else:
                if db.execute("SELECT id FROM collection_sources WHERE id=?", (row["id"],)).fetchone():
                    raise ValueError("来源 ID 已使用，不能替换成另一采集路线")
                db.execute("INSERT INTO collection_sources VALUES(?,?,?,0,NULL)", (row["id"], key, pack(row)))
                action = "added"
            self._save_snapshot(db, expected_revision + 1, stamp, action, row["id"])
        return self.snapshot(expected_revision + 1)

    def update(self, source_id, changes, expected_revision):
        identifier(source_id)
        if not isinstance(changes, dict) or not changes or set(changes) - {"label", "enabled", "tags", "settings", "source_location", "collection_note"}:
            raise ValueError("只可修改名称、采集来源与说明、启用状态、用户标签或允许的固定配置")
        with self.db() as db:
            self._revision_guard(db, expected_revision)
            stored = db.execute("SELECT payload FROM collection_sources WHERE id=? AND archived=0", (source_id,)).fetchone()
            if stored is None:
                raise ValueError("找不到当前采集来源")
            row = json.loads(stored["payload"])
            old = pack(row)
            settings, key, verification = self._settings(row["adapter"], changes.get("settings", row["settings"]))
            # A route is one stable source identity; changing platform/media requires remove+add.
            _, old_key, _ = self._settings(row["adapter"], row["settings"])
            if key != old_key:
                raise ValueError("不能把已有来源改成另一平台或媒体，请移除后另行添加")
            row["settings"] = settings
            for field, maximum in (("source_location", 500), ("collection_note", 600)):
                if field in changes:
                    row[field] = acquisition_text(changes[field], maximum, "采集来源" if field == "source_location" else "采集方式说明", multiline=field == "collection_note")
            if "label" in changes:
                row["label"] = literal(changes["label"], 120, "来源名称")
            if "enabled" in changes:
                row["enabled"] = self._enabled(changes["enabled"], row["adapter"], settings)
            if "tags" in changes:
                row["tags"] = self._tags(changes["tags"], verification, row["tags"])
            changed = pack(row) != old
            if changed:
                stamp = self._now()
                row["updated_at"] = stamp
                db.execute("UPDATE collection_sources SET payload=? WHERE id=?", (pack(row), source_id))
                self._save_snapshot(db, expected_revision + 1, stamp, "updated", source_id)
        return self.snapshot(expected_revision + 1 if changed else expected_revision)

    def remove(self, source_id, expected_revision):
        identifier(source_id)
        with self.db() as db:
            self._revision_guard(db, expected_revision)
            if not db.execute("SELECT id FROM collection_sources WHERE id=? AND archived=0", (source_id,)).fetchone():
                raise ValueError("找不到当前采集来源")
            stamp = self._now()
            db.execute("UPDATE collection_sources SET archived=1,archived_at=? WHERE id=?", (stamp, source_id))
            self._save_snapshot(db, expected_revision + 1, stamp, "removed", source_id)
        return self.snapshot(expected_revision + 1)
