"""Private saved-source library and exact, local lexical retrieval.

Saved references are immutable originals, not compiled facts or a market sample.
Reading this module never fetches URLs, transcribes audio or calls a model.
"""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from backend.product.etf_onboarding import safe_url, stamp

CN = timezone(timedelta(hours=8))
MAX_ITEMS = 500
MAX_BODY = 200_000
MAX_TOTAL_BYTES = 20_000_000
CHUNK_SIZE, CHUNK_OVERLAP = 900, 100
METHOD = "chinese_bigrams_and_ascii_tokens_lexical_bm25"
PRECISIONS = {"day", "date_only", "minute", "second", "millisecond", "microsecond", "unknown"}
TIME_FIELDS = ("published_at", "published_date", "time_precision", "edited_at", "captured_at", "available_at", "saved_at")
_PRIVATE_KEYS = {"_raw_record_file", "_raw_markdown_file", "_wiki_file", "_raw_markdown_hash", "_wiki_hash"}
_INDEX_START = "<!-- narrative-radar:saved-reference-index:start -->"
_INDEX_END = "<!-- narrative-radar:saved-reference-index:end -->"


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(value.encode("utf8")).hexdigest()


def _text(value, label, maximum, minimum=0, multiline=False):
    if (not isinstance(value, str) or len(value) > maximum or len(value.strip()) < minimum
            or any(ord(c) < 32 and (not multiline or c not in "\r\n\t") for c in value)):
        raise ValueError(label + "需要有界文字")
    return value


def _tags(values):
    if not isinstance(values, list) or len(values) > 10:
        raise ValueError("知识库标签最多10个")
    result = []
    for value in values:
        value = _text(value, "标签", 40, 1).strip()
        if value.casefold() not in {v.casefold() for v in result}:
            result.append(value)
    return result


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        date.fromisoformat(value)
        return value
    except ValueError:
        return None


def _selection(value):
    if not isinstance(value, dict) or len(pack(value).encode("utf8")) > 4000:
        raise ValueError("知识库需要准确的已保存来源身份")
    if re.search(r'"[^"\\]*(?:cookie|token|password|secret|session|authorization|headers)[^"\\]*"\s*:', pack(value), re.I):
        raise ValueError("来源身份不能包含登录信息")
    return json.loads(pack(value))


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"kb-[a-f0-9]{24}", value):
        raise ValueError("知识库条目身份不合法")
    return value


def _tokens(value):
    """Transparent ASCII tokens and overlapping Chinese character bigrams."""
    result = re.findall(r"[a-z0-9]+", value.casefold())
    for run in re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]+", value):
        if len(run) == 1:
            result.append("c" + format(ord(run), "x"))
        else:
            result.extend("c" + format(ord(a), "x") + "x" + format(ord(b), "x") for a, b in zip(run, run[1:]))
    return result


def _query_terms(query):
    query = _text(query, "检索问题", 1000, 1, multiline=True)
    expanded = query
    # This fixed, visible alias expansion is lexical, not semantic embedding.
    if re.search(r"\bAI\b|artificial intelligence|人工智能", query, re.I):
        expanded += " AI artificial intelligence 人工智能"
    return list(dict.fromkeys(_tokens(expanded)))[:128]


def _chunks(body):
    for start in range(0, len(body), CHUNK_SIZE - CHUNK_OVERLAP):
        end = min(start + CHUNK_SIZE, len(body))
        yield start, end, body[start:end]
        if end == len(body):
            break


def _fts(db):
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(item_id UNINDEXED,start UNINDEXED,end UNINDEXED,tokens,tokenize='unicode61')")


def _add_chunks(db, item, include_tags=False):
    # The persisted chunk index contains immutable title/body only. Snapshot
    # retrieval may index the snapshot's current user tags; listing reads
    # current tag settings separately, so old indexes never retain stale tags.
    metadata = item["title"]
    if include_tags:
        metadata += " " + " ".join(_tags(item.get("tags", [])))
    for start, end, quote in _chunks(item["body"]):
        db.execute("INSERT INTO chunks(item_id,start,end,tokens) VALUES(?,?,?,?)",
                   (item["id"], start, end, " ".join(_tokens(metadata + " " + quote))))


def _snapshot_items(snapshot):
    if (not isinstance(snapshot, dict) or not isinstance(snapshot.get("items"), list)
            or len(snapshot["items"]) > MAX_ITEMS or not stamp(snapshot.get("as_of"))):
        raise ValueError("知识库检索快照不完整")
    result, total = {}, 0
    for item in snapshot["items"]:
        if not isinstance(item, dict):
            raise ValueError("知识库快照条目不完整")
        identifier = _identifier(item.get("id"))
        body = _text(item.get("body"), "保存正文", MAX_BODY, 1, multiline=True)
        total += len(body.encode("utf8"))
        if (identifier in result or digest(body) != item.get("body_hash") or item.get("active") is not True
                or item.get("use_agent") is not True or total > MAX_TOTAL_BYTES):
            raise ValueError("知识库快照完整性或可用范围检查失败")
        cutoff = datetime.fromisoformat(snapshot["as_of"].replace("Z", "+00:00"))
        for key in ("saved_at", "captured_at", "available_at"):
            value = item.get(key)
            if value is not None and (not stamp(value) or datetime.fromisoformat(value.replace("Z", "+00:00")) > cutoff):
                raise ValueError("知识库快照不能引用尚未可用的版本")
        result[identifier] = item
    return result


def _passage(item, start, end):
    return {"library": "knowledge", "item_id": item["id"], "version_id": item["version_id"],
            "title": item["title"], "body_hash": item["body_hash"], "start": start, "end": end,
            "quote": item["body"][start:end], "source_selection": item["source_selection"],
            "source_kind": item["source_kind"], "body_kind": item["body_kind"], "quote_kind": item["quote_kind"],
            "url": item.get("url"), "source_name": item["source_name"],
            "time_metadata": {key: item.get(key) for key in TIME_FIELDS}, "provenance": item["provenance"]}


def search_snapshot(snapshot, query, limit=4):
    """Read only the frozen eligible originals; return exact code-point spans."""
    if type(limit) is not int or not 1 <= limit <= 12:
        raise ValueError("一次最多检索12段知识库原文")
    items, terms = _snapshot_items(snapshot), _query_terms(query)
    matches = []
    if terms and items:
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        try:
            _fts(db)
            for item in items.values():
                _add_chunks(db, item, include_tags=True)
            rows = db.execute("SELECT item_id,start,end,bm25(chunks) AS score FROM chunks WHERE chunks MATCH ? ORDER BY score,item_id,start LIMIT ?",
                              (" OR ".join('"' + token + '"' for token in terms), min(100, limit * 16))).fetchall()
            seen = set()
            for row in rows:
                if row["item_id"] in seen:
                    continue
                seen.add(row["item_id"])
                item = items[row["item_id"]]
                passage = _passage(item, int(row["start"]), int(row["end"]))
                query_tokens = set(terms)
                basis = [name for name, text in (("body", passage["quote"]), ("title", item["title"]),
                          ("tags", " ".join(_tags(item.get("tags", []))))) if query_tokens.intersection(_tokens(text))]
                matches.append({**passage, "score": row["score"], "match_basis": basis,
                                "metadata_only_match": "body" not in basis})
                if len(matches) == limit:
                    break
        finally:
            db.close()
    return {"query": query, "query_terms": terms, "method": METHOD, "matches": matches,
            "limitations": ["按标题、正文与用户标签的中文字二元组及英文词匹配，AI与人工智能使用固定别名；没有语义向量检索。",
                            "标签仅用于召回；标签匹配不能作为正文事实或观点的引文依据。",
                            "用户选择保存的材料不代表市场关注总量；来源观点、个人转述与已核验事实须区分。"]}


def passage_snapshot(snapshot, item_id, body_hash, start, end):
    items = _snapshot_items(snapshot)
    item = items.get(_identifier(item_id))
    if item is None or item["body_hash"] != body_hash:
        raise ValueError("不能引用其他知识库范围或版本")
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(item["body"]) or end - start > 1200:
        raise ValueError("知识库引文需要准确Unicode位置且不超过1200字")
    return _passage(item, start, end)


class KnowledgeBase:
    def __init__(self, root, resolver, notes, path=None, clock=None):
        self.root = Path(root).resolve()
        self.path = Path(path).resolve() if path else self.root / ".private-knowledge" / "library.sqlite"
        self.home = self.path.parent
        self.home.mkdir(parents=True, exist_ok=True)
        self.resolver, self.notes = resolver, notes
        self.clock = clock or (lambda: datetime.now(CN).isoformat())
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS entries(id TEXT PRIMARY KEY,identity TEXT UNIQUE NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL,body_bytes INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS settings(item_id TEXT NOT NULL,revision INTEGER PRIMARY KEY,payload TEXT NOT NULL,payload_hash TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS revisions(revision INTEGER PRIMARY KEY,item_id TEXT NOT NULL,action TEXT NOT NULL,created_at TEXT NOT NULL,payload_hash TEXT NOT NULL)")
            for table in ("entries", "settings", "revisions"):
                for op in ("UPDATE", "DELETE"):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{op.lower()} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable knowledge record'); END")
            _fts(db)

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
            raise ValueError("知识库需要带时区的保存时间")
        return value

    @staticmethod
    def _revision(db):
        return db.execute("SELECT COALESCE(MAX(revision),0) FROM revisions").fetchone()[0]

    def _file(self, relative):
        if not isinstance(relative, str) or not re.fullmatch(r"(?:raw|wiki)/saved-sources/[a-z0-9.-]+\.(?:json|md)", relative):
            raise ValueError("知识库原文路径不合法")
        resolved = (self.home / relative).resolve()
        if not resolved.is_relative_to(self.home):
            raise ValueError("知识库原文路径越界")
        return resolved

    def _verify(self, row):
        if row is None or digest(row["payload"]) != row["payload_hash"]:
            raise ValueError("知识库条目不存在或完整性检查失败")
        item = json.loads(row["payload"])
        if item.get("id") != row["id"] or digest(item.get("body", "")) != item.get("body_hash"):
            raise ValueError("知识库正文身份检查失败")
        for file_key, hash_key, cap in (("_raw_record_file", "raw_record_hash", MAX_BODY * 4 + 30_000),
                                       ("_raw_markdown_file", "_raw_markdown_hash", MAX_BODY * 4 + 10_000),
                                       ("_wiki_file", "_wiki_hash", 15_000)):
            path = self._file(item.get(file_key))
            if not path.is_file() or path.stat().st_size > cap or sha256(path.read_bytes()).hexdigest() != item.get(hash_key):
                raise ValueError("知识库原文或引用卡文件完整性检查失败")
        record = json.loads(self._file(item["_raw_record_file"]).read_text(encoding="utf8"))
        if record.get("body") != item["body"] or record.get("body_hash") != item["body_hash"] or record.get("source_selection") != item["source_selection"]:
            raise ValueError("知识库原文与保存记录不一致")
        return item

    def _settings(self, db, identifier):
        row = db.execute("SELECT * FROM settings WHERE item_id=? ORDER BY revision DESC LIMIT 1", (identifier,)).fetchone()
        if row is None or digest(row["payload"]) != row["payload_hash"]:
            raise ValueError("知识库设置完整性检查失败")
        result = json.loads(row["payload"])
        if result.get("item_id") != identifier or result.get("settings_revision") != row["revision"]:
            raise ValueError("知识库设置身份检查失败")
        return {key: result[key] for key in ("tags", "use_agent", "active", "settings_revision")}

    def _entry(self, db, identifier):
        item = self._verify(db.execute("SELECT * FROM entries WHERE id=?", (_identifier(identifier),)).fetchone())
        return {**{k: v for k, v in item.items() if k not in _PRIVATE_KEYS},
                "preview": item["body"][:240], **self._settings(db, identifier)}

    def _state(self, db):
        items = [self._settings(db, row["id"]) for row in db.execute("SELECT id FROM entries")]
        return {"revision": self._revision(db), "count": len(items),
                "active_count": sum(item["active"] for item in items),
                "archived_count": sum(not item["active"] for item in items),
                "agent_enabled_count": sum(item["active"] and item["use_agent"] for item in items),
                "max_items": MAX_ITEMS, "max_total_bytes": MAX_TOTAL_BYTES,
                "body_bytes": db.execute("SELECT COALESCE(SUM(body_bytes),0) FROM entries").fetchone()[0],
                "retrieval_method": METHOD, "personal_selection_bias": True,
                "knowledge_status": "saved_source_reference_not_compiled_fact", "initialized": (self.home / "wiki" / "index.md").is_file()}

    def state(self):
        with self.db() as db:
            return self._state(db)

    def _source(self, selection):
        selection = _selection(selection)
        if selection.get("kind") == "note":
            if set(selection) != {"kind", "id"}:
                raise ValueError("随记来源需要准确身份")
            note = self.notes.get(selection["id"])["note"]
            body = note["text"]
            if digest(body) != note["note_hash"]:
                raise ValueError("随记原文完整性检查失败")
            original = note.get("source") or {}
            original_title = original.get("title")
            title = (original_title[:460] + (" · 摘录" if note["kind"] == "saved_excerpt" else " · 听后随记")) if original_title and note["kind"] in {"saved_excerpt", "podcast_note"} else " ".join(body.strip().split())[:100]
            source = {"selection": selection, "body": body, "body_hash": note["note_hash"],
                      "title": title, "source_name": "我的随记",
                      "body_kind": {"idea": "user_idea", "pasted_excerpt": "user_pasted_unverified",
                                    "saved_excerpt": "saved_text_exact_excerpt", "podcast_note": "user_hearing_paraphrase"}[note["kind"]],
                      "quote_kind": note["quote_kind"], "captured_at": note["created_at"], "available_at": note["created_at"],
                      "url": original.get("url"), "feed_kind": original.get("feed_kind", ""),
                      **{key: original.get(key) for key in ("published_at", "published_date", "edited_at", "time_precision")}}
            provenance = {"selection": selection, "note_kind": note["kind"], "note_source": original,
                          "source_start": note.get("source_start"), "source_end": note.get("source_end"),
                          "playback_seconds": note.get("playback_seconds"), "comment": note.get("comment", "")}
        else:
            source = self.resolver(selection)
            if not isinstance(source, dict):
                raise ValueError("知识库需要准确已保存的正文版本")
            source = dict(source)
            provenance = {"selection": _selection(source.get("selection"))}
        body = _text(source.get("body"), "保存正文", MAX_BODY, 1, multiline=True)
        if digest(body) != source.get("body_hash"):
            raise ValueError("信源正文哈希检查失败")
        canonical = _selection(source.get("selection"))
        podcast_description = canonical.get("kind") == "subscription" and source.get("feed_kind") == "podcast"
        body_kind = "description_not_transcript" if podcast_description else source.get("body_kind") or "saved_text"
        quote_kind = source.get("quote_kind") or ("podcast_description_not_spoken_quote" if podcast_description else "saved_text_exact")
        provenance.update(selection=canonical, body_kind=body_kind, quote_kind=quote_kind)
        # Note source metadata is produced by NarrativeNotes' whitelist; other
        # resolver extras (headers, response bodies and credentials) are ignored.
        result = {"body": body, "body_hash": digest(body), "source_selection": canonical,
                  "source_kind": canonical.get("kind") or "saved_source", "body_kind": _text(body_kind, "正文类型", 100, 1),
                  "quote_kind": _text(quote_kind, "引语类型", 100, 1),
                  "kind": "note" if canonical.get("kind") == "note" else "podcast" if podcast_description else "article",
                  "feed_kind": _text(source.get("feed_kind") or "", "订阅类型", 40),
                  "title": _text(source.get("title") or "已保存材料", "信源标题", 500, 1, multiline=True),
                  "source_name": _text(source.get("source_name") or "已保存信源", "信源名称", 200, 1),
                  "url": safe_url(source.get("url")), "provenance": provenance,
                  "published_date": _day(source.get("published_date")),
                  "time_precision": source.get("time_precision") if isinstance(source.get("time_precision"), str) and source["time_precision"] in PRECISIONS else None,
                  **{key: stamp(source.get(key)) for key in ("published_at", "edited_at", "captured_at", "available_at")}}
        if len(pack(provenance).encode("utf8")) > 12_000:
            raise ValueError("知识库来源信息过大")
        return result

    def _initialize_wiki(self):
        for name in ("raw", "wiki"):
            path = self.home / name
            path.mkdir(exist_ok=True)
            keep = path / ".gitkeep"
            if not keep.exists():
                keep.write_text("", encoding="utf8")
            (path / "saved-sources").mkdir(exist_ok=True)
        for name, heading in (("index.md", "# Knowledge Base Index\n"), ("log.md", "# Wiki Log\n")):
            path = self.home / "wiki" / name
            if not path.exists():
                with path.open("x", encoding="utf8") as handle:
                    handle.write(heading)

    def _references(self, item):
        self._initialize_wiki()
        day = item["saved_at"][:10]
        stem = day + "-" + item["id"]
        relative_json = "raw/saved-sources/" + stem + ".json"
        relative_raw = "raw/saved-sources/" + stem + ".md"
        relative_card = "wiki/saved-sources/" + stem + ".md"
        line = lambda value: str(value or "Unknown").replace("\r", " ").replace("\n", " ")
        record = pack(item)
        raw = (f"# {line(item['title'])}\n\n> Source: {line(item['url'] or item['source_name'])}\n"
               f"> Collected: {day}\n> Published: {line(item['published_date'] or item['published_at'])}\n"
               f"> Body kind: {item['body_kind']}\n> Body SHA256: {item['body_hash']}\n\n{item['body']}")
        excerpt = item["body"][:900]
        card = (f"# {line(item['title'])}\n\n> Sources: {line(item['source_name'])}, {line(item['published_date'] or item['published_at'])}\n"
                f"> Raw: [Original](../../{relative_raw}); [Original record](../../{relative_json})\n> Updated: {day}\n\n"
                "## Reference status\n\nsaved_source_reference_not_compiled_fact — 保存的来源引用卡；未合成知识结论，未核实作者观点为事实。\n\n"
                f"## Original excerpt\n\n" + "\n".join("> " + row for row in excerpt.split("\n")) + "\n")
        for path, value in ((relative_json, record), (relative_raw, raw), (relative_card, card)):
            with self._file(path).open("x", encoding="utf8", newline="") as handle:
                handle.write(value)
        return {"_raw_record_file": relative_json, "raw_record_hash": digest(record),
                "_raw_markdown_file": relative_raw, "_raw_markdown_hash": digest(raw),
                "_wiki_file": relative_card, "_wiki_hash": digest(card)}

    def _wiki_log(self, action, item, revision):
        path = self.home / "wiki" / "log.md"
        if not path.is_file():
            return
        marker = f"- Operation: {action}:{item['id']}:{revision}\n"
        # A retry after a post-commit publication failure repairs the index,
        # without duplicating an already published append-only log operation.
        if marker in path.read_text(encoding="utf8"):
            return
        with path.open("a", encoding="utf8", newline="") as handle:
            handle.write(f"\n## [{self.now()[:10]}] {action} | {item['id']}\n- Disposition: Saved reference; no compiled factual synthesis\n- Revision: {revision}\n" + marker)
            if action == "ingest":
                handle.write(f"- Raw: {item['_raw_markdown_file']}\n")

    def _wiki_index(self, db):
        path = self.home / "wiki" / "index.md"
        text = path.read_text(encoding="utf8")
        rows = []
        for row in db.execute("SELECT * FROM entries ORDER BY rowid"):
            item = self._verify(row)
            title = item["title"].replace("\n", " ").replace("\r", " ").replace("|", "\\|").replace("[", "\\[").replace("]", "\\]")
            rows.append(f"| [{title}]({item['_wiki_file'][5:]}) | [Saved reference] {item['body_kind']} | {item['saved_at'][:10]} |")
        block = (_INDEX_START + "\n\n## saved-sources\n\n保存的来源引用；不等于编译或核验后的事实。\n\n"
                 "| Article | Summary | Updated |\n|---------|---------|---------|\n" + "\n".join(rows) + "\n\n" + _INDEX_END)
        if _INDEX_START in text and _INDEX_END in text:
            start, end = text.index(_INDEX_START), text.index(_INDEX_END) + len(_INDEX_END)
            text = text[:start] + block + text[end:]
        else:
            text = text.rstrip() + "\n\n" + block + "\n"
        if path.read_text(encoding="utf8") == text:
            return
        temporary = path.with_name("index-" + uuid4().hex + ".tmp")
        temporary.write_text(text, encoding="utf8", newline="")
        temporary.replace(path)

    def _publish(self, identifier, revision, action="ingest"):
        """Publish only committed entries; retryable without rewriting raws."""
        try:
            with self.db() as db:
                item = self._verify(db.execute("SELECT * FROM entries WHERE id=?", (identifier,)).fetchone())
                if action == "ingest":
                    self._wiki_index(db)
                self._wiki_log(action, item, revision)
            return "complete"
        except (OSError, ValueError, sqlite3.Error):
            # The original has already committed. A filesystem interruption
            # cannot silently roll back or replace that saved source version.
            return "pending"

    def save(self, selection, tags, use_agent, folder=""):
        if type(use_agent) is not bool:
            raise ValueError("是否用于Agent需要明确开关")
        tags = _tags(tags)
        folder = _text(folder, "收藏分组", 80).strip()
        source, saved_at = self._source(selection), self.now()
        cutoff = datetime.fromisoformat(saved_at.replace("Z", "+00:00"))
        if any(datetime.fromisoformat(source[key].replace("Z", "+00:00")) > cutoff
               for key in ("captured_at", "available_at") if source[key]):
            raise ValueError("尚未可用的信源版本不能提前保存")
        identity = digest(pack({"selection": source["source_selection"], "body_hash": source["body_hash"]}))
        with self.db() as db:
            found = db.execute("SELECT id FROM entries WHERE identity=?", (identity,)).fetchone()
            if found:
                item = self._entry(db, found["id"])
                revision = db.execute("SELECT MIN(revision) FROM settings WHERE item_id=?", (item["id"],)).fetchone()[0]
                result = {"item": item, "state": self._state(db), "already_saved": True}
            else:
                count, total = db.execute("SELECT COUNT(*),COALESCE(SUM(body_bytes),0) FROM entries").fetchone()
                body_bytes = len(source["body"].encode("utf8"))
                if count >= MAX_ITEMS or total + body_bytes > MAX_TOTAL_BYTES:
                    raise ValueError("知识库最多500份材料，正文总量不超过20MB")
                revision = self._revision(db) + 1
                item = {"id": "kb-" + uuid4().hex[:24], "version_id": "kbv-" + identity[:24],
                        "created_at": saved_at, "saved_at": saved_at, "folder": folder, **source,
                        "knowledge_status": "saved_source_reference_not_compiled_fact", "market_denominator_eligible": False}
                item.update(self._references(item))
                encoded = pack(item)
                db.execute("INSERT INTO entries VALUES(?,?,?,?,?)", (item["id"], identity, encoded, digest(encoded), body_bytes))
                self._change(db, item["id"], revision, tags, use_agent, True, saved_at, "save")
                _add_chunks(db, item)
                result = {"item": self._entry(db, item["id"]), "state": self._state(db), "already_saved": False}
        result["wiki_sync_status"] = self._publish(item["id"], revision)
        return result

    @staticmethod
    def _change(db, identifier, revision, tags, use_agent, active, created_at, action):
        settings = {"item_id": identifier, "settings_revision": revision, "tags": tags, "use_agent": use_agent, "active": active}
        encoded = pack(settings)
        db.execute("INSERT INTO settings VALUES(?,?,?,?)", (identifier, revision, encoded, digest(encoded)))
        db.execute("INSERT INTO revisions VALUES(?,?,?,?,?)", (revision, identifier, action, created_at, digest(encoded)))

    def update(self, identifier, changes, expected_revision):
        if (not isinstance(changes, dict) or not changes or not set(changes) <= {"use_agent", "tags", "active"}
                or type(expected_revision) is not int or expected_revision < 0):
            raise ValueError("知识库设置或版本不合法")
        for key in ("active", "use_agent"):
            if key in changes and type(changes[key]) is not bool:
                raise ValueError("知识库开关需要明确布尔值")
        if "tags" in changes:
            changes = {**changes, "tags": _tags(changes["tags"])}
        with self.db() as db:
            if expected_revision != self._revision(db):
                raise ValueError("知识库已变化，请刷新后再修改")
            item = self._entry(db, identifier)
            settings = {key: changes.get(key, item[key]) for key in ("tags", "use_agent", "active")}
            if all(settings[key] == item[key] for key in settings):
                return {"item": item, "state": self._state(db), "unchanged": True}
            revision = expected_revision + 1
            self._change(db, identifier, revision, **settings, created_at=self.now(), action="settings")
            result = {"item": self._entry(db, identifier), "state": self._state(db), "unchanged": False}
        result["wiki_sync_status"] = self._publish(identifier, revision, "settings")
        return result

    def document(self, identifier):
        with self.db() as db:
            return {"item": self._entry(db, identifier), "state": self._state(db)}

    def listing(self, query="", kind="all", tag=None):
        query = _text(query, "知识库搜索", 1000, multiline=True).strip()
        if kind not in {"all", "article", "podcast", "note", "archived"}:
            raise ValueError("知识库类型不支持")
        if tag == "":
            tag = None
        if tag is not None:
            tag = _text(tag, "知识库标签", 40, 1).strip()
        with self.db() as db:
            matched = None
            query_tokens = set()
            if query:
                terms = _query_terms(query)
                query_tokens = set(terms)
                matched = {row[0] for row in db.execute("SELECT DISTINCT item_id FROM chunks WHERE chunks MATCH ?", (" OR ".join('"' + value + '"' for value in terms),))} if terms else set()
            items, all_tags = [], set()
            for row in db.execute("SELECT id FROM entries ORDER BY rowid DESC"):
                item = self._entry(db, row["id"])
                if item["active"]:
                    all_tags.update(item["tags"])
                if ((kind == "archived" and item["active"]) or (kind != "archived" and not item["active"])
                        or (kind not in {"all", "archived"} and item["kind"] != kind)
                        or (tag is not None and tag not in item["tags"])
                        or (matched is not None and item["id"] not in matched and not query_tokens.intersection(_tokens(" ".join(item["tags"]))))):
                    continue
                items.append({key: value for key, value in item.items() if key not in {"body", "provenance"}})
            return {"items": items, "state": self._state(db), "tags": sorted(all_tags), "count": len(items)}

    def snapshot(self, enabled=True, selected_id=None):
        if type(enabled) is not bool:
            raise ValueError("Agent知识库范围需要明确开关")
        if selected_id is not None:
            _identifier(selected_id)
        as_of = self.now()
        with self.db() as db:
            revision = self._revision(db)
            items = []
            if enabled:
                rows = db.execute("SELECT id FROM entries ORDER BY rowid").fetchall()
                for row in rows:
                    if selected_id is not None and row["id"] != selected_id:
                        continue
                    settings = self._settings(db, row["id"])
                    if settings["active"] and settings["use_agent"]:
                        item = self._entry(db, row["id"])
                        cutoff = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
                        if any(datetime.fromisoformat(item[key].replace("Z", "+00:00")) > cutoff for key in ("saved_at", "captured_at", "available_at") if item[key]):
                            continue
                        items.append(item)
                if selected_id is not None and not items:
                    raise ValueError("该材料未启用Agent参考或已经归档")
        identity = pack({"revision": revision, "enabled": enabled, "selected_id": selected_id,
                         "items": [{key: item[key] for key in ("id", "version_id", "body_hash", "settings_revision")} for item in items]})
        result = {"snapshot_id": "kbs-" + digest(identity)[:24], "revision": revision, "as_of": as_of,
                  "enabled": enabled, "selected_id": selected_id, "items": items, "retrieval_method": METHOD,
                  "personal_selection_bias": True, "market_denominator_eligible": False,
                  "knowledge_status": "saved_source_reference_not_compiled_fact"}
        _snapshot_items(result)
        return result

    search_snapshot = staticmethod(search_snapshot)
    passage_snapshot = staticmethod(passage_snapshot)
