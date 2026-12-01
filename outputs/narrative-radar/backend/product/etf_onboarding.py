"""One-shot, private ETF source initialization; no model or corpus promotion.

Adding an ETF queues a bounded job once. The queue is not a scheduler, and quote
polling never invokes it. All source results and timestamps remain captured
snapshots. Public responses contain whitelisted data only, never request headers,
account configuration, raw file paths or provider error messages.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import ipaddress
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
from urllib.parse import urlsplit, parse_qsl
from uuid import uuid4

from backend.adapters.opencli_sources import MAX_OUTPUT_BYTES, OPENCLI_PLATFORMS, read_original
from backend.collection.store import process_identity
from backend.product.collection_registry import MAX_COLLECTION_BYTES, MAX_WORKER_SPEC_BYTES

CN = timezone(timedelta(hours=8))
OPENCLI_PLATFORM_MAP = {key: row["platform"] for key, row in OPENCLI_PLATFORMS.items()}
GROUPS = ("profile", "authority", "xueqiu", "x", "subscription_rss")
DEADLINES = {"profile": 75, "authority": 240, "xueqiu": 180, "x": 150, "subscription_rss": 45}
FILTERS = {"all", "news", "authority", "research_report", "official", "xueqiu", "x", "subscription_rss", "text", "fragments"}
MAX_RESULT_BYTES = 8_000_000
_RUNNERS, _GUARD = {}, threading.Lock()


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def now():
    return datetime.now(CN).isoformat()


def stamp(value):
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", value):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value if parsed.tzinfo is not None and parsed.utcoffset() is not None else None
    except ValueError:
        return None


def safe_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        p = urlsplit(value)
        if p.scheme not in {"http", "https"} or p.username or p.password or p.port not in (None, 80, 443) or p.fragment:
            return None
        host = p.hostname or ""
        if "." not in host or not re.fullmatch(r"[a-zA-Z0-9.-]+", host) or host.endswith((".local", ".localhost")):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            pass
        for key, _ in parse_qsl(p.query):
            if re.search(r"cookie|token|auth|password|session|secret|signature|api.?key", key, re.I):
                return None
        return value
    except ValueError:
        return None


def _text(value, cap=500):
    return value[:cap] if isinstance(value, str) else None


def _count(value):
    return value if type(value) is int and value >= 0 else None


def safe_profile(profile, symbol):
    if not isinstance(profile, dict) or profile.get("symbol") != symbol:
        raise ValueError("ETF profile identity mismatch")
    result = {key: profile.get(key) for key in ("schema_version", "symbol", "label", "full_name", "status", "holdings_period", "acquired_at")}
    for key in ("index", "manager"):
        part = profile.get(key) or {}
        result[key] = {k: part.get(k) for k in ("name", "code", "source_kind", "verification_basis", "source_sha256")}
        result[key].update(source_url=safe_url(part.get("source_url")), verified=part.get("verified") is True)
    result["holdings"] = [{k: row.get(k) for k in ("name", "code", "weight_pct_nav", "weight_precision", "period", "source_kind", "source_sha256", "published_at", "available_at")}
                          | {"source_url": safe_url(row.get("source_url")), "current_daily_portfolio": False, "index_constituent_verified": False}
                          for row in profile.get("holdings", [])[:100] if isinstance(row, dict)]
    result["query_seeds"] = [{"term": _text(row.get("term"), 80), "type": _text(row.get("type"), 80),
                               "source_url": safe_url(row.get("source_url")), "evidence": _text(row.get("evidence"), 500)}
                              for row in profile.get("query_seeds", [])[:12] if isinstance(row, dict)]
    result["official_documents"] = [{k: row.get(k) for k in ("title", "published_at", "publication_precision", "source_kind", "source_sha256", "source_pages", "verified", "body_status", "acquired_at", "acquisition_basis")}
                                    | {"url": safe_url(row.get("url")), "body_complete": False}
                                    for row in profile.get("official_documents", [])[:10] if isinstance(row, dict)]
    coverage = profile.get("coverage") or {}
    result["coverage"] = {key: coverage.get(key) for key in ("basic_fields", "holdings_rows", "holdings_period", "all_returned_holdings_periods", "current_daily_holdings_verified", "latest_ever_disclosure_verified", "index_constituents_verified", "official_document_count", "official_document_fulltext_extracted")}
    discrepancy = coverage.get("holdings_official_comparison")
    if isinstance(discrepancy, dict):
        result["coverage"]["holdings_official_comparison"] = {k: discrepancy.get(k) for k in ("period", "official_rows", "third_party_rows", "status", "only_third_party_codes", "only_official_codes", "exposure_eligible")}
    return result


def query_plan(profile):
    """Literal recall from observed identity; no inferred economic exposure."""
    seeds = profile.get("query_seeds", [])
    priorities = ("official_index_scope", "tracking_index", "etf_name", "disclosed_holding", "etf_code")
    ordered = sorted((x for x in seeds if isinstance(x, dict)), key=lambda x: priorities.index(x.get("type")) if x.get("type") in priorities else 99)
    words = []
    for item in ordered:
        term = item.get("term")
        if not isinstance(term, str) or not 1 <= len(term) <= 40 or re.search(r"[:/\\\"'<>\r\n]", term):
            continue
        if term not in words:
            words.append(term)
    industry = []
    observed_index = (profile.get("index") or {}).get("name") or ""
    for token in ("半导体", "芯片"):
        if token in observed_index and token not in industry:
            industry.append(token)
    for item in ordered:
        if item.get("type") in {"official_index_scope", "tracking_index", "disclosed_holding"}:
            term = item.get("term")
            if isinstance(term, str) and 1 <= len(term) <= 40 and not re.search(r"[:/\\\"'<>\r\n]", term) and term not in industry:
                industry.append(term)
    return {"authority_keywords": words[:3], "social_keywords": industry[:2],
            "basis": "literal_observed_index_or_disclosure_terms_for_recall_not_verified_ETF_exposure",
            "window_days": 30, "social_max_per_query": 10}


def default_collection_list():
    sources = [{"id": "profile", "adapter": "profile", "enabled": True, "tags": {}, "settings": {}},
               {"id": "official-documents", "adapter": "official_documents", "enabled": True, "tags": {}, "settings": {}},
               {"id": "research-reports", "adapter": "research_report", "enabled": True, "tags": {}, "settings": {}}]
    for key, name in (("csb", "中国证券报"), ("ssb", "上海证券报"), ("stcn", "证券时报"), ("zqrb", "证券日报")):
        sources.append({"id": "media-" + key, "adapter": "authority_news", "enabled": True, "tags": {}, "settings": {"media_name": name}})
    for platform in ("xueqiu", "x", "weibo", "xiaohongshu"):
        sources.append({"id": "social-" + platform, "adapter": "social", "enabled": platform in {"xueqiu", "x"}, "tags": {}, "settings": {"platform": platform}})
    return {"revision": 0, "sources": sources, "basis": "host_default_before_optional_registry_injection"}


def selection(collection):
    selected = [s for s in collection.get("sources", []) if s.get("enabled") is True]
    platforms = {s.get("settings", {}).get("platform") for s in selected if s.get("adapter") == "social"}
    authority = {"media_names": [s.get("settings", {}).get("media_name") for s in selected if s.get("adapter") == "authority_news"],
                 "research_reports": any(s.get("adapter") == "research_report" for s in selected),
                 "official_documents": any(s.get("adapter") == "official_documents" for s in selected)}
    return {"profile": any(s.get("adapter") == "profile" for s in selected),
            "authority": bool(authority["media_names"] or authority["research_reports"] or authority["official_documents"]),
            "xueqiu": "xueqiu" in platforms, "x": "x" in platforms,
            "subscription_rss": any(s.get("adapter") == "subscription_rss" for s in selected),
            "authority_config": authority,
            "unvalidated_platforms": sorted(platforms - {"xueqiu", "x"})}


def source_projection(collection, predicate, basis):
    """Frozen taxonomy metadata, never an upgrade of article evidence grade."""
    return [{"id": source["id"], "label": source.get("label"),
             "source_location": source.get("source_location", ""), "collection_note": source.get("collection_note", ""),
             "tags": json.loads(pack(source.get("tags", {}))), "revision": collection.get("revision"),
             "match_basis": basis, "verification_scope": "frozen_user_taxonomy_does_not_certify_original_or_fulltext"}
            for source in collection.get("sources", []) if source.get("enabled") is True and predicate(source)]


def attach_projection(row, matches, collection):
    row["collection_revision"] = collection.get("revision")
    row["collection_sources"] = matches
    row["collection_source_id"] = matches[0]["id"] if len(matches) == 1 else None
    row["collection_source_label"] = matches[0]["label"] if len(matches) == 1 else None
    row["collection_source_tags"] = matches[0]["tags"] if len(matches) == 1 else None


def document_projection(record, collection):
    platform = record["platform"]
    if platform in {"xueqiu", "x"}:
        return source_projection(collection, lambda s: s.get("adapter") == "social" and s.get("settings", {}).get("platform") == platform,
                                 "captured_platform_identity_not_inferred_from_source_name")
    if platform == "subscription_rss":
        sid = record.get("subscription_source_id")
        return source_projection(collection, lambda s: bool(sid) and s.get("adapter") == "subscription_rss" and s.get("settings", {}).get("source_id") == sid,
                                 "exact_saved_subscription_source_id")
    if platform == "news":
        verified = record.get("publisher_verified") is True and record.get("original_publisher")
        media = record.get("original_publisher") if verified else record.get("publisher_reported")
        basis = "recognized_original_host_identity_only_not_article_authorship" if verified else "provider_reported_media_label_not_verified_original"
        return source_projection(collection, lambda s: bool(media) and s.get("adapter") == "authority_news" and s.get("settings", {}).get("media_name") == media, basis)
    adapter = {"official_document": "official_documents", "research_report": "research_report"}.get(platform)
    return source_projection(collection, lambda s: bool(adapter) and s.get("adapter") == adapter,
                             "official_candidate_link_metadata_not_fetched_fulltext" if platform == "official_document" else "research_directory_metadata_not_verified_report_fulltext")


def fragments(record):
    body, result = record["body"], []
    for match in re.finditer(r"[^\n。！？；]+(?:[。！？；]|$)", body):
        raw = match.group(0)
        quote = raw.strip()
        if 4 <= len(quote) <= 1000 and re.search(r"因为|由于|导致|带动|驱动", quote):
            start = match.start() + len(raw) - len(raw.lstrip())
            result.append({"doc_id": record["doc_id"], "quote": quote, "start": start,
                           "end": start + len(quote), "body_hash": record["body_hash"],
                           "status": "pending_review", "kind": "causal_connector_literal_recall",
                           "narrative_accepted": False, "metric_eligible": False})
            if len(result) == 3:
                break
    return result


def normalize_record(row, group, source_id, position):
    if not isinstance(row, dict):
        raise ValueError("Source record must be an object")
    body = row.get("body") or ""
    if not isinstance(body, str) or len(body) > 100_000:
        raise ValueError("Source body exceeds the bounded record contract")
    digest = sha256(body.encode()).hexdigest()
    if row.get("body_hash") != digest:
        raise ValueError("Source body hash mismatch")
    identity = str(row.get("id") or row.get("doc_id") or row.get("source_identity") or position)
    doc_id = "onboard-doc-" + sha256(pack([group, source_id, position, identity, digest]).encode()).hexdigest()[:24]
    platform = row.get("platform") if group == "authority" else group
    if platform not in {"news", "research_report", "official_document", "xueqiu", "x", "subscription_rss"}:
        platform = "news" if group == "authority" else group
    platform = OPENCLI_PLATFORM_MAP.get(group, platform)
    supplied = row.get("engagement") if isinstance(row.get("engagement"), dict) else {}
    engagement = {k: _count(supplied.get(k)) for k in ("comments", "likes", "reposts", "views")}
    kind = _text(row.get("source_kind"), 120) if group in {"authority", "subscription_rss", *OPENCLI_PLATFORM_MAP} else "social_discussion_text_candidate"
    publication = {}
    if group in OPENCLI_PLATFORM_MAP:
        publication = {"published_at_reported": _text(row.get("published_at_reported"), 100),
                       "publication_precision": _text(row.get("publication_precision"), 40)}
    return {"doc_id": doc_id, "source_identity": _text(identity, 200), "source_id": source_id,
            "source_name": _text(row.get("source_name"), 120) or {"xueqiu": "雪球", "x": "X"}.get(platform, "来源未标明"),
            "source_kind": kind or "news_aggregator_candidate", "platform": platform,
            "title": _text(row.get("title"), 500) or "", "url": safe_url(row.get("url")),
            "body": body, "body_hash": digest, "body_complete": group not in OPENCLI_PLATFORM_MAP and row.get("body_complete") is True,
            "quote_eligible": row.get("quote_eligible") is True and bool(body) and bool(safe_url(row.get("url"))),
            "published_at": stamp(row.get("published_at")), "published_date": _text(row.get("published_date"), 10),
            "published_at_reported": stamp(row.get("published_at_reported")), **publication,
            "publication_basis": _text(row.get("publication_basis") or row.get("time_precision"), 250),
            "published_time_raw": _text(row.get("published_at"), 100) if row.get("published_at") and not stamp(row.get("published_at")) else None,
            "edited_at": stamp(row.get("edited_at")), "captured_at": stamp(row.get("captured_at")),
            "available_at": stamp(row.get("available_at")), "engagement": engagement,
            "heat_observed_at": stamp(row.get("heat_observed_at") or row.get("counts_captured_at")),
            "provider_rank": row.get("provider_rank", row.get("provider_returned_rank")),
            "query": _text(row.get("query"), 180), "search_excerpt": _text(row.get("search_excerpt"), 1000),
            "publisher_reported": _text(row.get("publisher_reported"), 120),
            "page_publisher_reported": _text(row.get("page_publisher_reported"), 120),
            "reported_publisher_consistent": row.get("reported_publisher_consistent") if type(row.get("reported_publisher_consistent")) is bool else None,
            "original_publisher": _text(row.get("original_publisher"), 120),
            "publisher_verified": row.get("publisher_verified") is True,
            "publisher_verification_scope": _text(row.get("publisher_verification_scope"), 250),
            "raw_sha256": row.get("raw_sha256") if re.fullmatch(r"[a-f0-9]{64}", str(row.get("raw_sha256"))) else None,
            "body_fetch_status": _text(row.get("body_fetch_status") or row.get("body_quality"), 250),
            "in_requested_lookback": row.get("in_requested_lookback") if type(row.get("in_requested_lookback")) is bool else None,
            "sample_engagement_rank": None, "metric_eligible": False,
            "narrative_accepted": False, "ETF_exposure_verified": False,
            "subscription_source_id": row.get("subscription_source_id") if re.fullmatch(r"subscription-[a-f0-9]{16}", str(row.get("subscription_source_id"))) else None,
            "sampling": "bounded_observed_source_sample_not_platform_hot_list_or_daily_denominator"}


class ETFOnboarding:
    def __init__(self, root, monitor, path=None, executor=None, enabled=True, registry=None):
        self.root, self.monitor = Path(root).resolve(), monitor
        self.path = Path(path).resolve() if path else self.root / ".private-social" / "etf-onboarding" / "onboarding.sqlite"
        self.private = self.path.parent
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.executor, self.enabled = executor or self._execute, bool(enabled)
        self.registry = registry
        with self.db() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY,symbol TEXT,state TEXT,phase TEXT,created_at TEXT,
                started_at TEXT,finished_at TEXT,acquisition_mode TEXT,spec TEXT,
                profile TEXT,owner TEXT,error TEXT);
                CREATE INDEX IF NOT EXISTS job_symbol ON jobs(symbol,created_at);
                CREATE TABLE IF NOT EXISTS groups(job_id TEXT,group_name TEXT,path TEXT,
                sha256 TEXT,status TEXT,PRIMARY KEY(job_id,group_name));""")
            for row in db.execute("SELECT * FROM jobs WHERE state='running'").fetchall():
                owner = json.loads(row["owner"] or "{}")
                current = process_identity(owner.get("pid")) if owner.get("pid") else {"state": "absent"}
                if current.get("state") in {"absent", "terminal"} or (current.get("state") == "live" and current.get("born") != owner.get("born")):
                    db.execute("UPDATE jobs SET state='interrupted',phase='interrupted',finished_at=?,error=? WHERE id=?", (now(), "previous_owner_terminal_or_changed_no_automatic_retry", row["id"]))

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

    def _require(self, symbol):
        if not isinstance(symbol, str) or not re.fullmatch(r"\d{6}\.(?:SH|SZ)", symbol):
            raise ValueError("Current exchange-qualified watched ETF required")
        rows = self.monitor.state().get("watchlist", [])
        if symbol not in {row["symbol"] for row in rows}:
            raise ValueError("ETF is not in the current validated watchlist")
        return symbol

    def _latest(self, symbol, db):
        return db.execute("SELECT * FROM jobs WHERE symbol=? ORDER BY rowid DESC LIMIT 1", (symbol,)).fetchone()

    def _collection_snapshot(self):
        value = self.registry.snapshot() if self.registry is not None else default_collection_list()
        if not isinstance(value, dict) or type(value.get("revision")) is not int or not isinstance(value.get("sources"), list) or len(value["sources"]) > 64:
            raise ValueError("A bounded immutable collection-list snapshot is required")
        frozen = json.loads(pack(value))
        if len(pack(frozen).encode()) > MAX_COLLECTION_BYTES:
            raise ValueError("Collection-list snapshot exceeds the bound")
        return frozen

    def start(self, symbol, refresh=False):
        self._require(symbol)
        if type(refresh) is not bool:
            raise ValueError("Explicit refresh must be a boolean")
        with self.db() as db:
            active = db.execute("SELECT * FROM jobs WHERE symbol=? AND state IN ('queued','running') ORDER BY rowid DESC LIMIT 1", (symbol,)).fetchone()
            old = active or self._latest(symbol, db)
            if old and (active or not refresh):
                job_id = old["id"]
                reused = True
            else:
                frozen = self._collection_snapshot()
                job_id, created = "etf-seed-" + uuid4().hex[:16], now()
                spec = {"symbol": symbol, "refresh": refresh, "history_days": 30, "collection_list": frozen,
                        "publication_window_start": (datetime.fromisoformat(created) - timedelta(days=30)).isoformat(),
                        "publication_window_end": created}
                db.execute("INSERT INTO jobs VALUES(?,?,'queued','queued',?,NULL,NULL,'live_onboarding',?,NULL,NULL,NULL)", (job_id, symbol, created, pack(spec)))
                reused = False
        if self.enabled:
            self._kick()
        return {"job": self._summary(job_id), "reused": reused, "model_calls": 0}

    def _kick(self):
        with _GUARD:
            key = str(self.path)
            if key in _RUNNERS and _RUNNERS[key].is_alive():
                return
            thread = threading.Thread(target=self._drain, name="ETF-source-initialization", daemon=True)
            _RUNNERS[key] = thread
            thread.start()

    def _drain(self):
        while True:
            with self.db() as db:
                if db.execute("SELECT 1 FROM jobs WHERE state='running' LIMIT 1").fetchone():
                    return
                row = db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY rowid LIMIT 1").fetchone()
                if not row:
                    # Retire under the same queue transaction as the empty
                    # check. A concurrent start cannot enqueue into the tiny
                    # alive-but-exiting runner gap and leave its job stranded.
                    with _GUARD:
                        if _RUNNERS.get(str(self.path)) is threading.current_thread():
                            _RUNNERS.pop(str(self.path), None)
                    return
                db.execute("UPDATE jobs SET state='running',phase='profile',started_at=?,owner=? WHERE id=?", (now(), pack(process_identity()), row["id"]))
            try:
                self._run(row["id"], row["symbol"], json.loads(row["spec"]))
            except BaseException as exc:
                with self.db() as db:
                    db.execute("UPDATE jobs SET state='failed',phase='failed',finished_at=?,error=? WHERE id=?", (now(), type(exc).__name__, row["id"]))

    def _run(self, job_id, symbol, spec):
        self._require(symbol)
        private_dir = self.private / "runs" / job_id
        private_dir.mkdir(parents=True, exist_ok=True)
        profile = None
        chosen = selection(spec["collection_list"])
        for group in GROUPS:
            self._require(symbol)
            with self.db() as db:
                db.execute("UPDATE jobs SET phase=? WHERE id=?", (group, job_id))
            try:
                if not chosen[group]:
                    result = {"sources": [{"status": "not_selected", "returned_records": None}], "model_calls": 0}
                    if group == "profile":
                        name = next(row["name"] for row in self.monitor.state()["watchlist"] if row["symbol"] == symbol)
                        result.update(symbol=symbol, label=name, status="not_selected", index={}, manager={},
                                      query_seeds=[{"term": symbol[:6], "type": "etf_code", "evidence": "current validated watchlist identity; profile adapter disabled"}])
                elif group != "profile" and not profile:
                    result = {"sources": [{"status": "blocked_profile_unavailable", "returned_records": None}], "model_calls": 0}
                else:
                    work_profile = {**profile, "_collection_selection": chosen["authority_config"]} if profile else None
                    work_spec = {**spec, "profile": work_profile, "query_plan": query_plan(profile) if profile else None}
                    result = self.executor(group, work_spec, private_dir / group)
                if group == "profile":
                    profile = safe_profile(result, symbol)
                    with self.db() as db:
                        db.execute("UPDATE jobs SET profile=? WHERE id=?", (pack(profile), job_id))
                self._save_group(job_id, group, result)
            except Exception as exc:
                result = {"sources": [{"status": "worker_timeout" if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) else "worker_failed", "returned_records": None}], "error_class": type(exc).__name__, "model_calls": 0}
                self._save_group(job_id, group, result)
        with self.db() as db:
            db.execute("UPDATE jobs SET state='completed',phase='finished',finished_at=? WHERE id=?", (now(), job_id))

    def _execute(self, group, spec, private_dir):
        private_dir = Path(private_dir).resolve()
        if group not in GROUPS or not private_dir.is_relative_to(self.root / ".private-social"):
            raise ValueError("Private bounded worker required")
        private_dir.mkdir(parents=True, exist_ok=True)
        interpreter = self.root / (".venv-x" if group == "x" else ".venv-data") / "Scripts" / "python.exe"
        if not interpreter.is_file():
            raise RuntimeError("isolated_runtime_not_available")
        spec_path, result_path = private_dir / "worker-spec.json", private_dir / "worker-result.json"
        if len(pack(spec).encode()) > MAX_WORKER_SPEC_BYTES:
            raise ValueError("Worker specification exceeds the shared size bound")
        spec_path.write_text(pack(spec), encoding="utf-8")
        command = [str(interpreter), str(self.root / "etf_onboarding_worker.py"), "--group", group,
                   "--spec", str(spec_path), "--output", str(result_path)]
        with (private_dir / "worker.stdout.log").open("wb") as out, (private_dir / "worker.stderr.log").open("wb") as err:
            options = {"cwd": str(self.root), "stdout": out, "stderr": err}
            if os.name == "nt":
                options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                options["start_new_session"] = True
            proc = subprocess.Popen(command, **options)
            try:
                code = proc.wait(timeout=DEADLINES[group])
            except subprocess.TimeoutExpired:
                # The just-created handle is the only process identity targeted.
                if proc.poll() is None:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
                    else:
                        import signal
                        os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=15)
                raise TimeoutError("owned_worker_deadline")
        if code or not result_path.is_file() or result_path.stat().st_size > MAX_RESULT_BYTES:
            raise RuntimeError("worker_failed_or_result_unavailable")
        return json.loads(result_path.read_text(encoding="utf-8"))

    def _raw_proofs(self, result, group):
        base = result.get("_private_raw_base")
        if not base and group == "authority" and result.get("private_result_path"):
            base = str(Path(result["private_result_path"]).parent)
        requests = result.get("requests") or [r for source in result.get("sources", []) for r in source.get("requests", [])]
        if not base:
            return []
        base = Path(base).resolve()
        allowed = self.root / (".private-subscriptions" if group == "subscription_rss" else ".private-social")
        if not base.is_relative_to(allowed):
            raise ValueError("Source original must stay in private workspace")
        proofs, seen = [], set()
        for receipt in requests:
            if group in OPENCLI_PLATFORM_MAP and receipt.get("markdown_file"):
                filename, checksum = receipt["markdown_file"], receipt.get("markdown_sha256")
                read_original(base, filename, checksum)
                proofs.append({"path": str(base / filename), "sha256": checksum})
            filename = receipt.get("private_response_file") or receipt.get("private_snapshot")
            digest = receipt.get("response_sha256") or receipt.get("sha256")
            if not filename or not digest:
                continue
            pattern, maximum = (
                (r"raw/[a-f0-9]{32}\.xml", 10_485_760) if group == "subscription_rss" else
                (r"(?:raw/)?[A-Za-z0-9_.-]{1,80}\.(?:raw|bin|json|md)", MAX_OUTPUT_BYTES) if group in OPENCLI_PLATFORM_MAP else
                (r"(?:raw/)?[A-Za-z0-9_.-]{1,80}\.(?:raw|bin)", 4_000_000)
            )
            filename_ok = re.fullmatch(pattern, filename)
            if not filename_ok or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("Invalid source original identity")
            path = (base / filename).resolve()
            if not path.is_relative_to(base) or not path.is_file() or path.stat().st_size > maximum:
                raise ValueError("Source original unavailable")
            if sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError("Source original hash mismatch")
            if (str(path), digest) not in seen:
                proofs.append({"path": str(path), "sha256": digest})
                seen.add((str(path), digest))
        return proofs

    def _save_group(self, job_id, group, result):
        if group not in GROUPS or not isinstance(result, dict) or len(pack(result).encode()) > MAX_RESULT_BYTES or result.get("model_calls", result.get("models_called", 0)) != 0:
            raise ValueError("Bounded data-only group required")
        self._raw_proofs(result, group)
        # Validate records before saving any result, preserving source metadata
        # while refusing an altered body even when its apparent title is valid.
        if group != "profile":
            self._normalize_group(result, group)
        directory = self.private / "runs" / job_id
        directory.mkdir(parents=True, exist_ok=True)
        raw = pack(result).encode()
        path = directory / (group + ".captured.json")
        if path.exists():
            raise ValueError("Captured group is immutable")
        path.write_bytes(raw)
        with self.db() as db:
            db.execute("INSERT INTO groups VALUES(?,?,?,?,?)", (job_id, group, str(path), sha256(raw).hexdigest(), "saved"))

    def import_probe(self, symbol, profile, group_results):
        self._require(symbol)
        profile = safe_profile(profile, symbol)
        if not isinstance(group_results, dict) or set(group_results) - set(GROUPS[1:]):
            raise ValueError("Known data-only probe groups required")
        for group, result in group_results.items():
            self._raw_proofs(result, group)
            self._normalize_group(result, group)
        frozen = self._collection_snapshot()
        job_id, created = "etf-seed-" + uuid4().hex[:16], now()
        spec = {"symbol": symbol, "refresh": False, "history_days": 30, "collection_list": frozen,
                "imported_source_provenance": "legacy_probe_actual_source_scope_not_execution_of_current_collection_list",
                "publication_window_start": (datetime.fromisoformat(created) - timedelta(days=30)).isoformat(),
                "publication_window_end": created, "window_basis": "import_job_envelope_source_specific_windows_preserved"}
        with self.db() as db:
            if db.execute("SELECT 1 FROM jobs WHERE symbol=? AND state IN ('running','queued')", (symbol,)).fetchone():
                raise ValueError("Active initialization cannot be replaced by a probe")
            db.execute("INSERT INTO jobs VALUES(?,?,'running','probe_import',?,?,NULL,'development_probe_import',?,?,?,NULL)", (job_id, symbol, created, created, pack(spec), pack(profile), pack(process_identity())))
        try:
            self._save_group(job_id, "profile", profile)
            for group in GROUPS[1:]:
                self._save_group(job_id, group, group_results.get(group) or {"sources": [{"status": "not_in_imported_probe", "returned_records": None}], "model_calls": 0})
            with self.db() as db:
                db.execute("UPDATE jobs SET state='completed',phase='finished',finished_at=? WHERE id=?", (now(), job_id))
        except Exception as exc:
            with self.db() as db:
                db.execute("UPDATE jobs SET state='failed',phase='failed',finished_at=?,error=? WHERE id=?", (now(), type(exc).__name__, job_id))
            raise
        return {"job": self._summary(job_id), "model_calls": 0}

    def _load(self, job_id):
        result = {}
        with self.db() as db:
            rows = db.execute("SELECT * FROM groups WHERE job_id=?", (job_id,)).fetchall()
        expected = (self.private / "runs" / job_id).resolve()
        for row in rows:
            path = Path(row["path"]).resolve()
            if path != expected / (row["group_name"] + ".captured.json") or not path.is_file() or path.stat().st_size > MAX_RESULT_BYTES:
                raise ValueError("Captured group identity or path changed")
            raw = path.read_bytes()
            if sha256(raw).hexdigest() != row["sha256"]:
                raise ValueError("Captured group snapshot hash mismatch")
            parsed = json.loads(raw)
            self._raw_proofs(parsed, row["group_name"])
            result[row["group_name"]] = parsed
        return result

    def _normalize_group(self, result, group):
        sources, records = [], []
        source_rows = result.get("sources", [])
        if not isinstance(source_rows, list) or len(source_rows) > 64:
            raise ValueError("Bounded source summaries required")
        flat = result.get("records") if group in {"authority", "subscription_rss", *OPENCLI_PLATFORM_MAP} else None
        if flat is not None and (not isinstance(flat, list) or len(flat) > (20 if group == "subscription_rss" else 30 if group in OPENCLI_PLATFORM_MAP else 150)):
            raise ValueError("Bounded authority records required")
        for index, source in enumerate(source_rows):
            if not isinstance(source, dict):
                raise ValueError("Source summary must be an object")
            source_id = group + ":" + str(source.get("slot") or index)
            query = source.get("query")
            sources.append({"source_id": source_id, "group": group, "status": _text(source.get("status"), 120),
                            "query": _text(query, 180) if isinstance(query, str) else [_text(x, 80) for x in query[:3] if isinstance(x, str)] if isinstance(query, list) else None,
                            "returned": _count(source.get("returned", source.get("returned_records"))),
                            "attempted": _count(source.get("attempted")),
                            "sort_requested": _text(source.get("sort_requested") or source.get("requested_sort"), 120),
                            "provider_sort_verified": source.get("provider_sort_verified") is True,
                            "subscription_source_id": source.get("subscription_source_id") if re.fullmatch(r"subscription-[a-f0-9]{16}", str(source.get("subscription_source_id"))) else None,
                            "coverage_complete": False, "metric_eligible": False,
                            "source_window": {k: result["requested_window"].get(k) for k in ("symbol", "start", "end", "lookback_days", "coverage")} if isinstance(result.get("requested_window"), dict) else None})
            if group not in {"authority", "subscription_rss", *OPENCLI_PLATFORM_MAP}:
                rows = source.get("records", [])
                if not isinstance(rows, list) or len(rows) > 10:
                    raise ValueError("Social response exceeds the requested source cap")
                records.extend(normalize_record(row, group, source_id, position) for position, row in enumerate(rows))
        if flat is not None:
            records.extend(normalize_record(row, group, group + ":captured", position) for position, row in enumerate(flat))
        return sources, records

    def _contents(self, job):
        groups = self._load(job["id"])
        profile = safe_profile(groups["profile"], job["symbol"]) if "profile" in groups and groups["profile"].get("symbol") else None
        sources, records = [], []
        for group in GROUPS[1:]:
            if group in groups:
                new_sources, new_records = self._normalize_group(groups[group], group)
                sources.extend(new_sources)
                records.extend(new_records)
            else:
                sources.append({"source_id": group + ":pending", "group": group, "status": "not_collected_yet", "query": None, "returned": None,
                                "coverage_complete": False, "metric_eligible": False})
        spec = json.loads(job["spec"])
        frozen = spec.get("collection_list", default_collection_list())
        window_start, window_end = stamp(spec.get("publication_window_start")), stamp(spec.get("publication_window_end"))
        known_window = bool(window_start and window_end and datetime.fromisoformat(window_start) <= datetime.fromisoformat(window_end))
        for record in records:
            record["source_in_requested_lookback"] = record["in_requested_lookback"]
            record["has_body_text"] = bool(record["body"])
            record["body_characters"] = len(record["body"])
            record["publication_window_basis"] = "original_publication_time_compared_with_frozen_job_window_not_capture_time"
            if not known_window:
                record["publication_window_status"], record["in_requested_lookback"] = "window_bounds_unknown", None
            elif not record["published_at"]:
                record["publication_window_status"], record["in_requested_lookback"] = "publication_time_unknown", None
            else:
                inside = datetime.fromisoformat(window_start) <= datetime.fromisoformat(record["published_at"].replace("Z", "+00:00")) <= datetime.fromisoformat(window_end)
                record["publication_window_status"] = "within_window" if inside else "outside_window"
                record["in_requested_lookback"] = inside
            attach_projection(record, document_projection(record, frozen), frozen)
        for source in sources:
            group, source_id = source["group"], source["source_id"]
            if group in {"xueqiu", "x"}:
                matched = source_projection(frozen, lambda s: s.get("adapter") == "social" and s.get("settings", {}).get("platform") == group,
                                            "explicit_platform_stage_not_verified_content")
            elif group == "subscription_rss":
                sid = source.get("subscription_source_id")
                matched = source_projection(frozen, lambda s: bool(sid) and s.get("adapter") == "subscription_rss" and s.get("settings", {}).get("source_id") == sid,
                                            "exact_saved_subscription_source_id")
            elif source_id.endswith("authority.industry_reports"):
                matched = source_projection(frozen, lambda s: s.get("adapter") == "research_report", "research_directory_stage_not_report_fulltext")
            elif source_id.endswith("authority.official_documents"):
                matched = source_projection(frozen, lambda s: s.get("adapter") == "official_documents", "official_link_metadata_stage_not_verified_pdf_fulltext")
            elif group == "authority":
                query = source.get("query")
                candidates = [r for r in records if r["platform"] == "news" and (r.get("query") == query or isinstance(query, list) and r.get("query") in query)]
                if source_id.endswith("authority.news_bodies"):
                    candidates = [r for r in candidates if r["body"]]
                matches = {m["id"]: m for r in candidates for m in r["collection_sources"]}
                matched = list(matches.values())
            else:
                matched = []
            attach_projection(source, matched, frozen)
            authority_adapters = {"research_report"} if source_id.endswith("authority.industry_reports") else {"official_documents"} if source_id.endswith("authority.official_documents") else {"authority_news"} if ":authority.news" in source_id else {"authority_news", "research_report", "official_documents"}
            source["configured_collection_sources"] = source_projection(frozen,
                lambda s: (group in {"xueqiu", "x"} and s.get("adapter") == "social" and s.get("settings", {}).get("platform") == group)
                or (group == "authority" and s.get("adapter") in authority_adapters)
                or (group == "subscription_rss" and bool(source.get("subscription_source_id")) and s.get("adapter") == "subscription_rss" and s.get("settings", {}).get("source_id") == source.get("subscription_source_id")),
                "configured_scope_only_not_observed_publisher_or_article")
        for platform in ("xueqiu", "x"):
            sampled = [r for r in records if r["platform"] == platform]
            sampled.sort(key=lambda r: tuple((r["engagement"][k] is not None, r["engagement"][k] if r["engagement"][k] is not None else -1) for k in ("comments", "likes", "reposts")), reverse=True)
            for rank, record in enumerate(sampled, 1):
                record["sample_engagement_rank"] = rank if any(record["engagement"][k] is not None for k in ("comments", "likes", "reposts")) else None
        platform_order = {"news": 0, "research_report": 1, "official_document": 2, "xueqiu": 3, "x": 4, "subscription_rss": 5}
        records.sort(key=lambda r: (platform_order[r["platform"]], r["sample_engagement_rank"] or 9999))
        known = bool(records) or any(source.get("returned") is not None for source in sources)
        texts = [r for r in records if r["body"]]
        complete = [r for r in texts if r["body_complete"]]
        coverage = {"documents": len(records) if known else None, "text_documents": len(texts) if known else None,
                    "unique_texts": len({r["body_hash"] for r in texts}) if known else None,
                    "body_complete": len(complete) if known else None,
                    "dated": sum(bool(r["published_at"]) for r in records) if known else None,
                    "unknown_dates": sum(not r["published_at"] for r in records) if known else None,
                    "within_window_documents": sum(r["publication_window_status"] == "within_window" for r in records) if known and known_window else None,
                    "outside_window_documents": sum(r["publication_window_status"] == "outside_window" for r in records) if known and known_window else None,
                    "captured_time_unknown": sum(not r["captured_at"] for r in records) if known else None,
                    "personal_subscription_documents": sum(r["platform"] == "subscription_rss" for r in records) if known else None,
                    "complete_source_panel": False, "platform_hot_list_verified": False,
                    "cross_platform_heat_comparable": False, "narrative_metrics_ready": False,
                    "narratives_created": 0, "model_calls": 0}
        gaps = []
        if not profile:
            gaps.append("ETF基础资料尚未取得或校验失败；未用名称猜测行业。")
        elif profile.get("status") != "ok":
            gaps.append("ETF基础资料部分可得，缺少的披露不等于没有持仓。")
        if profile and (profile.get("coverage", {}).get("holdings_official_comparison") or {}).get("status") == "disclosure_discrepancy_requires_review":
            gaps.append("第三方持仓与同一期官方披露存在差异，ETF暴露待复核。")
        good = {"ok", "verified_empty", "metadata_only", "no_authority_candidate_in_bounded_results", "no_keyword_match_in_bounded_index", "not_selected", "disabled_by_source_selection", "saved_subscription_snapshot_not_refreshed"}
        for source in sources:
            if source.get("status") not in good:
                gaps.append(source["source_id"] + "：" + str(source.get("status") or "unknown") + "；未完成来源不视为零讨论。")
        if coverage["unknown_dates"]:
            gaps.append("部分材料发布日期精度不足或未知，未以采集日期替代。")
        if coverage["outside_window_documents"]:
            gaps.append("保留了原发布日期在本批冻结窗口之外的材料，已逐条标为窗外，未算作窗内讨论。")
        if any(r["platform"] in {"official_document", "research_report"} and not r["body"] for r in records):
            gaps.append("研报目录及官方PDF链接只作待读取材料，不能作为已抓取全文。")
        gaps.append("初始化检索和热帖样本用于发现线索；不代表全平台热度、投资者情绪、已形成叙事或A/S/G分母。")
        for platform in selection(frozen)["unvalidated_platforms"]:
            gaps.append(platform + "采集尚未验证，本次未请求该平台。")
        if any(r["platform"] == "subscription_rss" for r in records):
            gaps.append("RSS为用户个人兴趣的已存条目补充，未刷新或转写音频，不进入市场叙事分母。")
        return profile, sources, records, coverage, gaps

    def _summary(self, job_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        spec = json.loads(row["spec"])
        return {key: row[key] for key in ("id", "symbol", "state", "phase", "created_at", "started_at", "finished_at", "acquisition_mode")} | {"run_id": row["id"], "model_calls": 0, "needs_explicit_refresh": row["state"] in {"failed", "interrupted"}, "publication_window_start": spec.get("publication_window_start"), "publication_window_end": spec.get("publication_window_end"), "collection_revision": spec.get("collection_list", {}).get("revision"), "collection_list_sha256": sha256(pack(spec.get("collection_list", {})).encode()).hexdigest()}

    def listing(self, symbol=None):
        watched = [row["symbol"] for row in self.monitor.state().get("watchlist", [])]
        if symbol is not None:
            watched = [self._require(symbol)]
        items = []
        with self.db() as db:
            latest = [self._latest(s, db) for s in watched]
        for job in latest:
            if job:
                summary = self._summary(job["id"])
                _, _, _, coverage, gaps = self._contents(job)
                items.append({**summary, "coverage": coverage, "gaps": gaps})
        return {"items": items, "model_calls": 0, "execution": "one_shot_onboarding_not_scheduler"}

    def view(self, symbol, filter="all", query=""):
        self._require(symbol)
        if filter not in FILTERS or not isinstance(query, str) or len(query) > 80:
            raise ValueError("Bounded saved-source filter required")
        with self.db() as db:
            job = self._latest(symbol, db)
        if not job:
            return {"symbol": symbol, "job": None, "profile": None, "sources": [], "documents": [], "fragments": [],
                    "coverage": {k: None for k in ("documents", "text_documents", "unique_texts", "body_complete", "dated", "unknown_dates", "within_window_documents", "outside_window_documents")},
                    "gaps": ["尚未执行该ETF的一次性资料初始化。"], "query_plan": None, "model_calls": 0}
        profile, sources, records, coverage, gaps = self._contents(job)
        selected = []
        for record in records:
            matches = filter == "all" or filter == record["platform"] or filter == "authority" and record["platform"] == "news" or filter == "official" and record["platform"] == "official_document" or filter == "text" and bool(record["body"]) or filter == "fragments" and bool(fragments(record))
            if matches and (not query.strip() or query.strip().casefold() in (record["title"] + " " + record["body"] + " " + (record["search_excerpt"] or "")).casefold()):
                selected.append(record)
        shown = selected[:100]
        docs = [{k: v for k, v in record.items() if k != "body"} | {"snippet": (record["body"] or record["search_excerpt"] or "")[:300],
                "snippet_source": "body" if record["has_body_text"] else "search_excerpt" if record["search_excerpt"] else "none"}
                for record in shown]
        recalled = [fragment for record in shown for fragment in fragments(record)][:50]
        return {"symbol": symbol, "job": self._summary(job["id"]), "profile": profile, "sources": sources,
                "documents": docs, "fragments": recalled, "coverage": coverage, "gaps": gaps,
                "query_plan": query_plan(profile) if profile else None, "model_calls": 0,
                "collection_list": json.loads(job["spec"]).get("collection_list"),
                "imported_source_provenance": json.loads(job["spec"]).get("imported_source_provenance"),
                "matched_documents": len(selected), "truncated": len(selected) > 100,
                "fragment_status": "literal_connector_recall_pending_review_not_extracted_narratives"}

    def document(self, symbol, doc_id):
        self._require(symbol)
        if not isinstance(doc_id, str) or not re.fullmatch(r"onboard-doc-[a-f0-9]{24}", doc_id):
            raise ValueError("Saved document identity required")
        with self.db() as db:
            job = self._latest(symbol, db)
        if not job:
            raise ValueError("No saved initialization for this ETF")
        _, _, records, _, _ = self._contents(job)
        record = next((row for row in records if row["doc_id"] == doc_id), None)
        if not record:
            raise ValueError("Document is not in the current ETF snapshot")
        return {"symbol": symbol, "job_id": job["id"], "document": record,
                "fragments": fragments(record), "model_calls": 0}
