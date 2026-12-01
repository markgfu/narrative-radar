"""Owner-triggered collection, immutable prediction receipts and settlement."""
from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3
import subprocess
import threading
from uuid import uuid4

from backend.adapters.akshare_source import SYMBOLS
from backend.adapters.etf_authoritative import ARTICLE_REDIRECT_POLICY, AUTHORITY_LABELS, ETFAuthoritative
from backend.adapters.etf_live import CSI300
from backend.adapters.forecast_news import FORECAST_SOURCE_LABELS, article_identity, collect_configured_news, validate_source_config
from backend.adapters.forecast_panel import load_panel, register_panel
from backend.market.context import MarketContext, validate_bar
from backend.product.etf_news_profiles import sector_for_symbol
from backend.product.forecast_replay import (
    CN, STANDARD_SETTINGS, VERIFIED_FEATURES, extend_2026_calendar, instant, label, moment, pack, price_result, replay,
    replay_options, session_day, source_url,
)

FIELDS = ("open", "close", "open", "close")
SETTINGS = {"scope", "layout", "offset", "penalty"}


def digest(value):
    return sha256(pack(value).encode()).hexdigest()


def window(snapshot, day):
    if session_day(day) not in snapshot["days"]:
        raise ValueError("请选择快照范围内的归组日")
    calendar = snapshot["calendar"]
    i = calendar.index(day)
    return calendar[i-1], moment(calendar[i+1],21), calendar[i+2], calendar[i+6]


def prospective_deadline(topic, freeze, entry):
    # A configured forecast must be saved during the scheduled Beijing minute.
    # Previously created historical experiments keep their original rules.
    return freeze + timedelta(minutes=1) if topic.get("source_config") else moment(entry,9,30)


def missing_quotes(snapshot, day, at, *, outcome=False):
    previous, _, entry, exit_day = window(snapshot, day)
    dates = [(entry,0),(exit_day,1)] if outcome else [(previous,1),(day,1)]
    symbols = (snapshot["asset"],snapshot["benchmark"])
    return [{"day":d,"index":2*i+j,"symbol":symbol,"field":FIELDS[j],
             **({"instrument":"index"} if i==1 and snapshot.get("benchmark_type")=="index" else {}),
             "ready":moment(d,9,30) <= at if j==0 else moment(d,15) <= at}
            for d,j in dates for i,symbol in enumerate(symbols)
            if snapshot["bars"].get(d,[None]*4)[2*i+j] is None]


class ForecastPriceSource:
    def __init__(self, root, private, *, online, etfs=None):
        self.root, self.private, self.online = Path(root), Path(private), online
        self.etfs = etfs

    def __call__(self, cells, at):
        wanted = {(c["symbol"],c["day"]) for c in cells if c.get("instrument")!="index"}
        index_days = [c["day"] for c in cells if c.get("instrument")=="index" and c["symbol"]==CSI300]
        quotes, reports = {}, [{"source":symbol,"status":"index_quote_manual"}
                               for symbol in sorted({c["symbol"] for c in cells if c.get("instrument")=="index"
                                                     and (c["symbol"]!=CSI300 or not (self.online and self.etfs))})]
        if index_days and self.online and self.etfs:
            try:
                rows, sources = self.etfs.daily(CSI300,index_days,index=True)
                quotes.update({(CSI300,day):row for day,row in rows.items()})
                reports.extend(sources)
            except (OSError, ValueError) as exc:
                reports.append({"source":CSI300,"status":"provider_unavailable","error_type":type(exc).__name__})
        if self.online:
            try:
                saved = MarketContext(self.root).read() or {}
                for item in saved.get("bars",[]):
                    key = (item["symbol"],item["date"])
                    if key not in wanted or instant(item["available_at"]) > at:
                        continue
                    bar = validate_bar(item)
                    if not bar.get("source_sha256") or not bar.get("source_id"):
                        continue
                    old = quotes.get(key)
                    if old and instant(old["source_at"]) >= instant(bar["available_at"]):
                        if (instant(old["source_at"]) == instant(bar["available_at"]) and
                            (old["open"],old["close"]) != (float(bar["open"]),float(bar["close"]))):
                            raise ValueError("Conflicting stored bars")
                        continue
                    quotes[key] = {"open":float(bar["open"]),"close":float(bar["close"]),"basis":"unadjusted_price",
                                   "source":bar["source_id"],"source_at":bar["available_at"],"proof":bar["source_sha256"]}
            except (KeyError, OSError, ValueError, TypeError):
                quotes = {key:row for key,row in quotes.items() if key[0]==CSI300}
                reports.append({"source":"项目原始日线快照","status":"read_error"})
        remaining = wanted-quotes.keys()
        if self.online and self.etfs:
            for symbol in sorted({s for s,_ in remaining}):
                try:
                    rows, sources = self.etfs.daily(symbol,[d for s,d in remaining if s==symbol])
                    quotes.update({(symbol,day):row for day,row in rows.items()})
                    reports.extend(sources)
                except (OSError, ValueError) as exc:
                    reports.append({"source":symbol,"status":"provider_unavailable","error_type":type(exc).__name__})
            remaining = wanted-quotes.keys()
            if not remaining or not any(s in SYMBOLS for s,_ in remaining):
                return quotes,reports
        runner = self.root/".venv-data/Scripts/python.exe"
        if not self.online or not runner.is_file():
            return quotes,reports+[{"source":"东方财富不复权日线","status":"provider_unavailable"}]
        if remaining:
            folder = self.private/("price-"+uuid4().hex)
            folder.mkdir(parents=True)
        for symbol in sorted({s for s,_ in remaining}):
            if symbol not in SYMBOLS:
                reports.append({"source":symbol,"status":"unsupported_symbol"})
                continue
            days = sorted(d for s,d in remaining if s==symbol)
            output = folder/(symbol+".json")
            args = [str(runner),str(self.root/"data_cli.py"),"_worker","--kind","market","--provider","em",
                    "--symbol",symbol,"--start",days[0],"--end",days[-1],"--output",str(output)]
            try:
                result = subprocess.run(args,cwd=self.root,capture_output=True,timeout=20)
                if result.returncode or not output.is_file() or output.stat().st_size>1_000_000:
                    raise ValueError("Missing bounded response")
                raw = output.read_bytes()
                proof = sha256(raw).hexdigest()
                result = json.loads(raw)
                reports.append({"source":symbol+" 东方财富","status":result["status"],"proof":proof,
                                "error_type":(result.get("error") or {}).get("type")})
                if result["status"] in ("ok","partial") and result["function"]=="fund_etf_hist_em":
                    for item in result["normalized"]:
                        key = (symbol,item["date"])
                        if item["symbol"]==symbol and key in remaining and instant(item["retrieved_at"]) >= moment(item["date"],15):
                            quotes[key] = {"open":item["open"],"close":item["close"],"basis":"unadjusted_price",
                                           "source":"东方财富 ETF 日线 · 不复权","source_at":item["retrieved_at"],"proof":proof}
            except (OSError, KeyError, ValueError, TypeError, subprocess.TimeoutExpired) as exc:
                reports.append({"source":symbol+" 东方财富","status":"request_failed","error_type":type(exc).__name__})
        return quotes,reports


class ForecastCollection:
    """A bounded supplement. A targeted search does not certify the full daily panel."""
    def __init__(self, root, private, materials, *, online):
        self.root, self.private, self.materials, self.online = root, private, materials, online

    def column_context(self, symbol, day, report_id=None):
        """Read dated source material without creating a forecast receipt."""
        sector = sector_for_symbol(symbol)
        session_day(day)
        columns = getattr(self.materials, "columns", None)
        if columns is None:
            raise ValueError("当前工作台尚未连接栏目日报")
        at = columns.now()
        if day > at.date().isoformat():
            raise ValueError("资料日期不能晚于今天")
        result = columns.search(sector_id=sector, day=day, **({"id": report_id} if report_id is not None else {}))
        items, reports = {}, []
        errors = result["errors"]
        for report in result["reports"]:
            if symbol not in report["etf_tickers"] or report["day"] != day or instant(report["generated_at"]) > at:
                continue
            reference = {key: report[key] for key in ("id", "title", "day", "sector_id", "generated_at", "basis")}
            reports.append(reference)
            for item in report["items"]:
                material = item["material_id"]
                if material in items:
                    if len(items[material]["daily_columns"]) < 3:
                        items[material]["daily_columns"].append(reference)
                    continue
                if len(items) >= 24:
                    break
                try:
                    doc = columns.document(item["id"])
                    available = instant(doc["available_at"])
                    published = instant(doc["published_at"]) if doc["published_at"] is not None else None
                    if doc["material_id"] != material or doc["published_date"] != day or available > at:
                        raise ValueError("原文范围或时间不一致")
                    if published and (published.date().isoformat() != day or published > available):
                        raise ValueError("原文发表时间不在查阅范围内")
                except (ValueError, KeyError, OSError, sqlite3.Error):
                    errors += 1
                    continue
                fields = ("id", "title", "url", "source_name", "published_date", "body_hash", "material_id", "excerpt")
                items[material] = {**{key: doc[key] for key in fields},
                                   "published_at": published.isoformat() if published else None,
                                   "available_at": available.isoformat(),
                                   "daily_columns": [reference]}
        return {"symbol": symbol, "day": day, "reports": reports, "items": list(items.values()),
                "errors": errors, "context_only": True}

    def register_panel(self, topic_id, config, folder):
        return register_panel(self.private, topic_id, config, folder)

    def __call__(self, topic, day, at):
        return self._collect(topic,day,at,history=False,urls=[])

    def collect_after_freeze(self,topic,day,at,urls):
        return self._collect(topic,day,at,history=True,urls=urls)

    def _collect(self,topic,day,at,*,history,urls):
        config = topic.get("source_config")
        panel = None
        if config:
            validate_source_config(config)
            panel = load_panel(self.private, topic["id"], config, day)
            if panel is not None and not history:
                return panel["documents"], panel["reports"]
        selected = config["sources"] if config else ("saved","authority")
        terms = config["queries"] if config else topic.get("search_queries",[])
        keywords = list(dict.fromkeys(terms or [topic["title"]]))
        groups = [[term.lower() for term in group] for group in topic.get("term_groups",[])]
        if config:
            groups = []
            online_terms = keywords
        elif topic["id"]=="ai-work":
            online_terms = ["AI 岗位 替代","人工智能 员工 自动化"]
        elif topic["id"]=="memory-supply":
            online_terms = ["DRAM 存储 服务器","内存 合约价 产能"]
        else:
            online_terms = [q for q in keywords if len(q) <= 40 and any("\u4e00" <= c <= "\u9fff" for c in q)][:2]
        documents, reports = [], []
        # Reuse only already verified saved bodies. Query matches recall candidates.
        if self.materials and "saved" in selected:
            try:
                local = self.materials.documents(cutoff=at.isoformat())
                key_groups = [q.lower().split() for q in keywords]
                for row in local["documents"]:
                    try:
                        source_day = instant(row["published_at"]).date().isoformat()
                    except (ValueError,KeyError):
                        continue
                    text = ((row.get("title") or "")+" "+row["body"]).lower()
                    if source_day!=day:
                        continue
                    matches = (all(any(term in text for term in group) for group in groups) if groups else
                               any(len(set(words)&{w for w in words if w in text})>=min(2,len(set(words))) for words in key_groups))
                    if matches:
                        documents.append(row)
                omitted = local.get("omitted_observations",0)
                reports.append({"source":"工作台已存正文","status":"partial" if local["errors"] or omitted else "ok",
                                "returned":len(documents),"source_errors":len(local["errors"]),"omitted":omitted})
            except (OSError,ValueError,KeyError,sqlite3.Error):
                reports.append({"source":"工作台已存正文","status":"read_error"})
            columns = getattr(self.materials, "columns", None)
            material_ids = [row["material_id"] for row in documents if row.get("material_id")]
            if columns is not None and material_ids:
                try:
                    references = columns.provenance(material_ids, cutoff=at.isoformat())
                except (OSError, ValueError, sqlite3.Error):
                    references = {}
                documents = [
                    {**row, "daily_columns": references[row["material_id"]][:3]}
                    if row.get("material_id") in references else row
                    for row in documents
                ]
        elif config and "saved" in selected:
            reports.append({"source":"工作台已存正文","status":"provider_unavailable","queries":terms})
        if self.online and online_terms and "authority" in selected:
            adapter = ETFAuthoritative(self.root,article_redirect_policy=ARTICLE_REDIRECT_POLICY)
            adapter.private = self.private/"news-originals"
            authority = {"media_names":sorted(AUTHORITY_LABELS),"research_reports":False,"official_documents":False}
            for start in range(0,len(online_terms),3):
                try:
                    result = adapter.collect(online_terms[start:start+3],{"requested_day":day,"topic":topic["id"],"_collection_selection":authority},
                                             target_day=day)
                    for row in result["records"]:
                        stamp = row.get("published_at") or row.get("published_at_reported")
                        if stamp and instant(stamp).date().isoformat()==day:
                            documents.append(row)
                    reports.extend({"source":r["slot"],"status":r["status"],"returned":r["returned"],
                                    "attempted":r["attempted"],"batch":result["batch_id"],"reused":result.get("cache_reused",False)}
                                   for r in result["sources"] if not r["status"].startswith("disabled"))
                except (OSError,ValueError,KeyError,ImportError) as exc:
                    reports.append({"source":"东方财富 · 四家证券报","status":"request_failed","error_type":type(exc).__name__})
        if config and self.online:
            industry, receipts = collect_configured_news(config,day,self.private,history_urls=urls)
            documents.extend(industry)
            reports.extend(receipts)
        elif config and any(source!="saved" for source in selected):
            reports.append({"source":"已选在线来源","status":"provider_unavailable","queries":terms})
        if panel is not None:
            # On later collections a new source edition may be recorded in history. A different
            # extraction of an edition already archived in the registered panel is not a new article.
            versions = {d["url"]:instant(d["source_version_at"]) for d in panel["documents"]}
            documents = panel["documents"]+[d for d in documents if d["url"] not in versions or
                         instant(d.get("source_version_at",d["published_at"]))>versions[d["url"]]]
            reports = panel["reports"]+reports
        return documents,reports


class ForecastOperations:
    def __init__(self, replay_service, path, collector, price_source, *, clock=None):
        self.replay = replay_service
        self.path = Path(path)
        self.collector = collector
        self.price_source = price_source
        self.clock = clock or (lambda:datetime.now(CN))
        self.jobs = set()
        self.lock = threading.Lock()

    def now(self):
        at = self.clock()
        return instant(at if isinstance(at,str) else at.isoformat())

    @contextmanager
    def db(self, write=False):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path,timeout=15)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS events (
              seq INTEGER PRIMARY KEY, experiment TEXT NOT NULL, topic TEXT NOT NULL, day TEXT NOT NULL,
              kind TEXT NOT NULL, payload TEXT NOT NULL, hash TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS events_scope ON events(experiment,topic,day,kind)")
            for action in ("UPDATE","DELETE"):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS events_no_{action} BEFORE {action} ON events "
                           "BEGIN SELECT RAISE(ABORT,'Immutable forecast receipt'); END")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _read(db, id, kind, topic=None, day=None):
        sql = "SELECT payload,hash FROM events WHERE experiment=? AND kind=?"
        params = [id,kind]
        for column,value in (("topic",topic),("day",day)):
            if value is not None:
                sql += " AND "+column+"=?"
                params.append(value)
        result = []
        for raw,proof in db.execute(sql+" ORDER BY seq",params):
            if sha256(raw.encode()).hexdigest()!=proof:
                raise ValueError("已存操作回执校验失败")
            result.append(json.loads(raw))
        return result

    @staticmethod
    def _write(db,id,topic,day,kind,value):
        raw = pack(value)
        db.execute("INSERT INTO events(experiment,topic,day,kind,payload,hash) VALUES(?,?,?,?,?,?)",
                   (id,topic,day,kind,raw,sha256(raw.encode()).hexdigest()))
        return value

    def _base(self,id,topic_id,day):
        snapshot = self._dated_snapshot(id,self.now())
        topic = next((t for t in snapshot["topics"] if t["id"]==topic_id),None)
        if topic is None:
            raise ValueError("请选择快照内的叙事")
        return snapshot,topic,window(snapshot,day)

    def _dated_snapshot(self,id,at):
        snapshot = self.replay.export(id)
        if snapshot.get("rolling_calendar"):
            days,calendar = snapshot["days"],snapshot["calendar"]
            after = calendar.index(days[-1])+1
            days.extend(d for d in calendar[after:-6] if d<=at.date().isoformat())
        return snapshot

    def listing(self):
        listing = self.replay.listing()
        at = self.now()
        for item in listing["snapshots"]:
            if item.get("rolling_calendar"):
                item["end"] = self._dated_snapshot(item["id"],at)["days"][-1]
        return listing

    def _saved_score(self,db,experiment,topic,day,proof,at):
        scores = self._read(db,experiment,"settle",topic,day)
        return next((score for score in scores if score["prediction_sha256"]==proof and instant(score["at"])<=at),None)

    def _comparison(self,db,snapshots,at):
        # A curated comparison identifies complete saved historical receipts for
        # the same topic, settings, price basis and actual five-day window.
        config = self.replay.home_comparison()
        if not config:
            return None
        day,topic = config["day"],config["topic_id"]
        rows,signature = [],None
        for experiment in config["experiment_ids"]:
            snapshot = snapshots.get(experiment)
            if snapshot is None:
                return None
            freezes = self._read(db,experiment,"freeze",topic,day)
            if not freezes or freezes[-1]["kind"]!="historical_replay":
                return None
            frozen = freezes[-1]
            score = self._saved_score(db,experiment,topic,day,digest(frozen),at)
            if score is None:
                return None
            identity = (snapshot["benchmark"],snapshot.get("benchmark_type","etf"),snapshot["price_basis"],
                        frozen["entry"],frozen["exit"],frozen["settings"],frozen["training"],
                        frozen["sample"]["included"],score["prices"]["values"][2:])
            if signature is not None and identity!=signature:
                return None
            signature = identity
            rows.append({"id":experiment,"asset":snapshot["asset"],"predictions":frozen["predictions"],
                         "actual":score["actual"]})
        if len({row["asset"] for row in rows})<2:
            return None
        return {"day":day,"topic_id":topic,"title":config["title"],"benchmark":signature[0],
                "benchmark_type":signature[1],"entry":signature[3],"exit":signature[4],"rows":rows}

    def latest(self):
        if not self.path.is_file():
            return {"items":[]}
        snapshots = {item["id"]:item for item in self.replay.listing()["snapshots"]}
        items = []
        at = self.now()
        with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            visible_ids = [id for id,item in snapshots.items() if not item.get("detail_only")]
            placeholders = ",".join("?" for _ in visible_ids)
            records = db.execute(
                f"SELECT experiment,topic,day,payload,hash FROM events WHERE kind='freeze' "
                f"AND experiment IN ({placeholders}) ORDER BY seq DESC LIMIT 80",visible_ids,
            ).fetchall() if visible_ids else []
            seen = set()
            for experiment,topic,day,raw,proof in records:
                snapshot = snapshots.get(experiment)
                if snapshot is None or sha256(raw.encode()).hexdigest()!=proof:
                    continue
                frozen = json.loads(raw)
                if frozen["kind"]!="prospective" or instant(frozen["at"])>at:
                    continue
                key = (snapshot["asset"],snapshot["benchmark"],snapshot.get("benchmark_type","etf"),topic)
                if key in seen:
                    continue
                title = next((t["title"] for t in snapshot["topics"] if t["id"]==topic),None)
                if title is None:
                    continue
                seen.add(key)
                score = self._saved_score(db,experiment,topic,day,proof,at)
                maturity = moment(frozen["exit"],15)
                items.append({"id":experiment,"topic_id":topic,"title":title,"day":day,"asset":snapshot["asset"],
                    "benchmark":snapshot["benchmark"],"benchmark_type":snapshot.get("benchmark_type","etf"),
                    "entry":frozen["entry"],"exit":frozen["exit"],
                    "status":"settled" if score else "pending" if at<maturity else "awaiting_score",
                    "model_labels":frozen["model_labels"],"predictions":frozen["predictions"],
                    "actual":score["actual"] if score else None})
                if len(items)==4:
                    break
            comparison = self._comparison(db,snapshots,at)
        return {"items":items,**({"comparison":comparison} if comparison else {})}

    @staticmethod
    def _put(snapshot,cells):
        for cell in cells:
            bar = snapshot["bars"].setdefault(cell["day"],[None]*4)
            if bar[cell["index"]] is None:
                bar[cell["index"]] = cell["value"]

    def _working(self, db, id, snapshot, cutoff, live_day=None):
        """Only receipts actually present at the specified cutoff modify the working input."""
        snapshot["as_of"] = cutoff.isoformat()
        patches = self._read(db,id,"prices")
        self._put(snapshot,[cell for p in patches if instant(p["at"])<=cutoff for cell in p["filled"]])
        for topic in snapshot["topics"]:
            topic_id = topic["id"]
            topic["documents"] = [d for d in topic["documents"] if d["day"]!=live_day]
            if live_day:
                topic.get("coverage",{}).pop(live_day,None)
            known = {d["id"] for d in topic["documents"]}
            collection = self._read(db,id,"collection",topic_id)
            candidates = {c["id"]:c for p in collection if instant(p["at"])<=cutoff for c in p["candidates"]}
            reviews = {r["candidate"]:r for r in self._read(db,id,"review",topic_id) if instant(r["at"])<cutoff}
            for review in reviews.values():
                candidate = candidates.get(review["candidate"])
                if not candidate or candidate["lane"]!="prospective" or review["decision"]=="exclude" or candidate["id"] in known:
                    continue
                topic["documents"].append({"id":candidate["id"],"day":candidate["day"],"visible_by":candidate["visible_by"],
                    "reviewed_at":review["at"],"status":"included","target":review["decision"]=="target",
                    "pool":"base","url":candidate["url"],"title":candidate["title"],"publisher":candidate["publisher"],
                    "reason":review["reason"],"original_key":candidate["body_hash"],"tags":review["tags"]})
            for receipt in self._read(db,id,"coverage",topic_id):
                if instant(receipt["recorded_at"])<cutoff:
                    topic.setdefault("coverage",{})[receipt["day"]] = receipt
        return snapshot

    def _configured_before(self,db,id,topic,freeze):
        if not topic.get("source_config"):
            return True
        return any(instant(r["at"])<freeze and r["config"]==topic["source_config"]
                   for r in self._read(db,id,"source_config",topic["id"]))

    def record_missed_freeze(self,id,topic_id,day):
        _,topic,(_,freeze,entry,_) = self._base(id,topic_id,day)
        deadline = prospective_deadline(topic,freeze,entry)
        with self.db(write=True) as db:
            at = self.now()
            if not topic.get("source_config") or at<deadline:
                raise ValueError("仅能在已配置实验的前瞻保存时段结束后登记错过冻结")
            locked = self._read(db,id,"freeze",topic_id,day)
            if any(r["kind"]=="prospective" for r in locked):
                return None
            old = self._read(db,id,"missed_freeze",topic_id,day)
            if old:
                return old[0]
            return self._write(db,id,topic_id,day,"missed_freeze",{
                "at":at.isoformat(),"freeze_at":freeze.isoformat(),"deadline":deadline.isoformat(),
                "reason":"当日 21:00 的执行分钟内没有保存前瞻预测，仅允许历史回补。",
            })

    def inspect(self,id,topic_id,day,scope=None):
        base,topic,(previous,freeze,entry,exit_day) = self._base(id,topic_id,day)
        if scope is None:
            scope = STANDARD_SETTINGS["scope"] if base.get("standard_replay") else "common"
        if scope not in ("common","selected"):
            raise ValueError("请选择配对范围")
        at = self.now()
        with self.db() as db:
            patches = self._read(db,id,"prices")
            self._put(base,[cell for p in patches for cell in p["filled"]])
            receipts = self._read(db,id,"collection",topic_id,day)
            candidates = {c["id"]:c for p in receipts for c in p["candidates"]}
            before_reviews = {r["candidate"]:r for r in self._read(db,id,"review",topic_id,day)}
            reviews = {**before_reviews,**{r["candidate"]:r for r in self._read(db,id,"history_review",topic_id,day)}}
            locked = self._read(db,id,"freeze",topic_id,day)
            missed = self._read(db,id,"missed_freeze",topic_id,day)
            timely_config = self._configured_before(db,id,topic,freeze)
            settled = self._read(db,id,"settle",topic_id,day)
            confirmed = self._read(db,id,"coverage",topic_id,day)
            sample_gaps = []
            for other in base["topics"]:
                if scope=="selected" and other["id"]!=topic_id:
                    continue
                key = other["id"]
                reviewed = {r["candidate"]:r for r in self._read(db,id,"review",key,day) if instant(r["at"])<freeze}
                covered = any(instant(r["recorded_at"])<freeze for r in self._read(db,id,"coverage",key,day))
                missing = (["冻结前覆盖未确认"] if not covered else [])+(
                    ["无冻结前复核纳入正文"] if not any(r["decision"]!="exclude" for r in reviewed.values()) else [])
                if missing:
                    sample_gaps.append({"title":other["title"],"reasons":missing})
        sample = [d for d in topic["documents"] if d["day"]==day]
        reasons = Counter(d["status"] for d in sample)
        late = {d["id"] for d in sample if d["status"]=="included" and
            (instant(d["visible_by"])>=freeze or (base["timing"]=="recorded_review" and instant(d["reviewed_at"])>=freeze))}
        reasons["late"] = len(late)
        past_due = at>=freeze
        deadline = prospective_deadline(topic,freeze,entry)
        strict = bool(topic.get("source_config"))
        freeze_missed = strict and not any(f["kind"]=="prospective" for f in locked) and (bool(missed) or at>=deadline)
        # Keep the actual admission decision if a later review records a
        # separate historical interpretation of the same candidate.
        admitted = sum(r["decision"]!="exclude" for r in before_reviews.values())
        has_verified = any(f["kind"] in VERIFIED_FEATURES for f in topic.get("features",{}).values())
        return {"id":id,"topic_id":topic_id,"day":day,"now":at.isoformat(),"freeze_at":freeze.isoformat(),"entry":entry,
                "exit":exit_day,"maturity":moment(exit_day,15).isoformat(),"mode":base["timing"],"price_basis":base["price_basis"],
                "asset":base["asset"],"benchmark":base["benchmark"],"benchmark_type":base.get("benchmark_type"),
                "can_freeze_prospective":past_due and at<deadline and instant(base["as_of"])<=freeze and timely_config and not missed,
                "strict_freeze":strict,"prospective_deadline":deadline.isoformat(),"freeze_missed":freeze_missed,
                "missed_receipt":missed[0] if missed else None,
                "source_config_before_freeze":timely_config,
                "can_confirm_coverage":at.date().isoformat()>day and not past_due,
                "can_collect":moment(day,0)<=at,"offset":base["days"].index(day)%5,
                "prospective_admitted":admitted,"prospective_coverage":bool(confirmed),"has_verified":has_verified,
                "prospective_gaps":sample_gaps,
                "sampling_rule":topic["sampling_rule"],"review_rule":topic["review_rule"],
                "coverage":confirmed[-1] if confirmed else topic.get("coverage",{}).get(day),
                "sample_counts":dict(reasons),"snapshot_reasons":[{"title":d["title"],
                    "reason":"正文或实际复核未赶上冻结点" if d["id"] in late else d["reason"],"status":d["status"]}
                    for d in sample if d["status"]!="included" or d["id"] in late][:24],
                "candidates":[{**c,"review":reviews.get(c["id"]),"lane":
                    "historical" if past_due and c["id"] not in before_reviews else c["lane"],
                    "review_lane":"historical" if past_due else c["lane"]} for c in candidates.values()],
                "tags":sorted({tag for model in topic.get("features",{}).values() for column in model.get("columns",[]) for tag in column}),
                "attempts":[{k:v for k,v in p.items() if k!="candidates"} for p in receipts],
                "market_missing":missing_quotes(base,day,at),
                "outcome_missing":missing_quotes(base,day,at,outcome=True),
                "price_attempts":[p for p in patches if any(c["day"] in (previous,day,entry,exit_day)
                                  for c in p.get("requested",[]))][-5:],"frozen":locked[-1] if locked else None,
                "settled":settled[-1] if settled else None}

    def _claim(self,key):
        with self.lock:
            if key in self.jobs:
                raise ValueError("此操作正在进行，请稍后查看回执")
            self.jobs.add(key)

    def collect(self,id,topic_id,day,request_id,article_urls=None):
        _,topic,(_,freeze,_,_) = self._base(id,topic_id,day)
        label(request_id,80)
        started = self.now()
        if moment(day,0)>started:
            raise ValueError("该归组日尚未开始")
        key = (id,topic_id,day,"collect")
        self._claim(key)
        try:
            with self.db() as db:
                old = self._read(db,id,"collection",topic_id,day)
                if any(r["request_id"]==request_id for r in old):
                    return {"reused":True}
                after_freeze = started>=freeze or bool(self._read(db,id,"freeze",topic_id,day))
                lane_count = sum((r["lane"]=="historical")==after_freeze for r in old)
                if lane_count>=8:
                    raise ValueError("本日该阶段已达到补采次数上限，请检查已有回执")
            urls = [] if article_urls is None else article_urls
            if urls or not isinstance(urls,list):
                config = topic.get("source_config")
                if not after_freeze or not config:
                    raise ValueError("单条补录链接仅用于已配置来源的历史回补")
                validate_source_config({**config,"article_urls":urls})
                if any((ident := article_identity(u)) is None or (ident[1] is not None and ident[1] != day) for u in urls):
                    raise ValueError("补录链接须属于当前归组日")
            try:
                if after_freeze and hasattr(self.collector,"collect_after_freeze"):
                    docs,reports = self.collector.collect_after_freeze(topic,day,started,urls)
                else:
                    docs,reports = self.collector(topic,day,started)
            except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as exc:
                docs,reports = [],[{"source":"本日补采","status":"request_failed","error_type":type(exc).__name__}]
            finished = self.now()
            with self.db(write=True) as db:
                sealed = bool(self._read(db,id,"freeze",topic_id,day))
                lane = "prospective" if finished<freeze and not sealed else "historical"
                previous = {d["id"] for r in self._read(db,id,"collection",topic_id,day) for d in r["candidates"]}
                accepted, unverified, duplicates, omitted = [], 0, 0, 0
                for doc in docs:
                    try:
                        published = instant(doc["published_at"])
                        url = source_url(doc["url"])
                        body = doc["body"]
                        body_hash = doc["body_hash"]
                        if (doc.get("publication_precision") in {"day","date","date_only","unknown"}
                            or doc.get("publication_time_conflict")
                            or published.date().isoformat()!=day or published>finished or not isinstance(body,str)
                            or not 0<len(body)<=250_000 or sha256(body.encode()).hexdigest()!=body_hash):
                            raise ValueError("Invalid body")
                        if (instant(doc["available_at"])>finished or
                            instant(doc.get("source_version_at",doc["published_at"]))>finished):
                            raise ValueError("Availability in the future")
                        visible = finished
                    except (KeyError,ValueError,TypeError):
                        unverified += 1
                        continue
                    identity = "candidate-"+digest([url,body_hash])[:24]
                    if identity in previous:
                        duplicates += 1
                        continue
                    previous.add(identity)
                    if len(accepted)>=24:
                        omitted += 1
                        continue
                    candidate = {"id":identity,"day":day,"url":url,"title":(doc.get("title") or "未标标题")[:450],
                        "publisher":(doc.get("source_name") or "发布方待核")[:150],"published_at":published.isoformat(),
                        "visible_by":visible.isoformat(),"body_hash":body_hash,"complete":doc.get("body_complete") is True,
                        "source_proof":doc.get("raw_sha256"),"lane":lane}
                    if doc.get("source_version_at"):
                        candidate["source_version_at"] = doc["source_version_at"]
                    if doc.get("daily_columns"):
                        candidate["daily_columns"] = doc["daily_columns"]
                    accepted.append(candidate)
                    self._write(db,id,topic_id,day,"body",{"id":identity,"body":body,"hash":body_hash})
                self._write(db,id,topic_id,day,"collection",{"request_id":request_id,"at":finished.isoformat(),
                    "started_at":started.isoformat(),"lane":lane,"candidates":accepted,"sources":reports,"unverified":unverified,
                    "duplicates":duplicates,"omitted":omitted})
        finally:
            with self.lock:
                self.jobs.discard(key)
        return {"reused":False}

    def document(self,id,topic_id,day,candidate):
        self._base(id,topic_id,day)
        with self.db() as db:
            found = next((r for r in self._read(db,id,"body",topic_id,day) if r["id"]==candidate),None)
        if not found or sha256(found["body"].encode()).hexdigest()!=found["hash"]:
            raise ValueError("补采正文不可回读")
        return found

    def review(self,id,topic_id,day,candidate,decision,reason,complete=False,tags=None):
        _,topic,(_,freeze,_,_) = self._base(id,topic_id,day)
        label(reason,500)
        if decision not in ("target","adjacent","exclude") or type(complete) is not bool:
            raise ValueError("请选择复核结论")
        tags = [] if tags is None else tags
        allowed = {tag for f in topic.get("features",{}).values() for column in f.get("columns",[]) for tag in column}
        if not isinstance(tags,list) or any(not isinstance(t,str) or t not in allowed for t in tags) or len(set(tags))!=len(tags):
            raise ValueError("请使用这条叙事已登记的特征标签")
        if decision!="exclude" and not complete:
            raise ValueError("请确认已核到完整正文")
        with self.db(write=True) as db:
            c = next((c for r in self._read(db,id,"collection",topic_id,day) for c in r["candidates"] if c["id"]==candidate),None)
            if c is None:
                raise ValueError("请选择本日候选正文")
            at = self.now()
            if instant(c["visible_by"])>at:
                raise ValueError("正文尚不可复核")
            sealed = bool(self._read(db,id,"freeze",topic_id,day))
            lane = "historical" if sealed or at>=freeze or c["lane"]=="historical" else "prospective"
            record = {"candidate":candidate,"decision":decision,"reason":reason,"at":at.isoformat(),
                      "lane":lane,"complete":complete,"tags":tags}
            return self._write(db,id,topic_id,day,"review" if lane=="prospective" else "history_review",record)

    def coverage(self,id,topic_id,day,receipt):
        _,_,(_,freeze,_,_) = self._base(id,topic_id,day)
        label(receipt,500)
        with self.db(write=True) as db:
            at = self.now()
            if at>=freeze or self._read(db,id,"freeze",topic_id,day):
                raise ValueError("本日已过冻结，只能另记历史回补")
            if at.date().isoformat()<=day:
                raise ValueError("归组日结束后才能确认全天采集覆盖")
            value = {"day":day,"status":"complete","receipt":receipt,"recorded_at":at.isoformat(),
                     "basis":"manual_coverage_attestation"}
            return self._write(db,id,topic_id,day,"coverage",value)

    def configure_sources(self,id,topic_id,sources,queries,article_urls=None):
        config = validate_source_config({"sources":sources,"queries":queries,
                                        "article_urls":[] if article_urls is None else article_urls})
        base = self.replay.export(id)
        at = self.now()
        if not base.get("standard_replay") or instant(base["as_of"])>at:
            raise ValueError("请选择当前可用的标准五日实验")
        topic = next((t for t in base["topics"] if t["id"]==topic_id),None)
        if topic is None:
            raise ValueError("请选择快照内的叙事")
        if base.get("detail_only") and topic.get("source_config")==config:
            with self.db(write=True) as db:
                if not self._read(db,id,"source_config",topic_id):
                    self._write(db,id,topic_id,"","source_config",{"at":at.isoformat(),"parent":id,"config":config})
            return {"snapshot":self.replay._summary(id,self._dated_snapshot(id,at))}
        # Configuration is immutable. Keep the historical training material and its original clock.
        with self.db() as db:
            working = self._working(db,id,self._dated_snapshot(id,at),at)
        chosen = next(t for t in working["topics"] if t["id"]==topic_id)
        stamps = [instant(base["as_of"])]
        stamps.extend(instant(d["reviewed_at"]) for d in chosen["documents"] if d.get("reviewed_at"))
        stamps.extend(instant(r["recorded_at"]) for r in chosen.get("coverage",{}).values())
        last_available = max(stamps)
        working["as_of"] = last_available.isoformat()
        working["days"] = [d for d in working["days"] if d<=last_available.date().isoformat()]
        working["bars"] = base["bars"]
        working["topics"] = [chosen]
        chosen["source_config"] = config
        chosen["search_queries"] = config["queries"]
        working["rolling_calendar"] = True
        working["detail_only"] = True
        extend_2026_calendar(working)
        working["title"] = f"{base.get('asset_name') or base['asset']} · {chosen['title']} · 前瞻采集"[:200]
        working["collection"] = ("历史训练保留原快照的采样与复核口径。新归组日从已登记的检索面板或以下来源采集："
                                 +"、".join(FORECAST_SOURCE_LABELS[s] for s in sources)
                                 +"。检索词："+"；".join(queries)+"。复核完成后方可确认本轮有限范围内的覆盖。")
        item = self.replay.import_snapshot(working)
        with self.db(write=True) as db:
            if not self._read(db,item["id"],"source_config",topic_id):
                self._write(db,item["id"],topic_id,"","source_config",
                            {"at":at.isoformat(),"parent":id,"config":config})
        return {"snapshot":self._reuse_prices(id,item,base,at)}

    def prepare(self,id,asset,topic_id,name):
        base = self.replay.export(id)
        at = self.now()
        if base["price_basis"]!="unadjusted_price":
            raise ValueError("请先选择使用不复权行情的实验")
        if instant(base["as_of"])>at:
            raise ValueError("所选实验的资料时点晚于当前时间")
        if asset==CSI300:
            raise ValueError("请填写目标 ETF 的代码")
        if not any(topic["id"]==topic_id for topic in base["topics"]):
            raise ValueError("请选择快照内的叙事")
        if base.get("standard_replay") and asset==base["asset"]:
            item = self.replay._summary(id,base)
        else:
            with self.db() as db:
                working = self._working(db,id,self._dated_snapshot(id,at),at)
            if working["topics"] == base["topics"]:
                working["as_of"] = base["as_of"]
                working["days"] = base["days"]
                working["bars"] = base["bars"]
            else:
                # Copy news admitted by the original review clock. Price receipts
                # are carried separately so only an identical instrument is reused.
                working["bars"] = base["bars"]
                stamps = [instant(base["as_of"])]
                for topic in working["topics"]:
                    stamps.extend(instant(d["reviewed_at"]) for d in topic["documents"] if d.get("reviewed_at"))
                    stamps.extend(instant(r["recorded_at"]) for r in topic.get("coverage",{}).values())
                last_available = max(stamps)
                working["as_of"] = last_available.isoformat()
                working["days"] = [day for day in working["days"] if day <= last_available.date().isoformat()]
            item = self.replay.retarget(id,asset,topic_id,name,snapshot=working)
        item = self._reuse_prices(id,item,base,at)
        return {"snapshot":item,**self.refresh_prices(item["id"],topic_id)}

    def start_topic(self,id,watch):
        base = self.replay.export(id)
        at = self.now()
        if base["price_basis"]!="unadjusted_price" or instant(base["as_of"])>at:
            raise ValueError("请选择已可用的不复权行情实验")
        item = self.replay.start_topic(id,watch)
        return self._reuse_prices(id,item,base,at)

    def _reuse_prices(self,id,item,base,at):
        target = self._dated_snapshot(item["id"],at)
        with self.db() as db:
            original_patches = self._read(db,id,"prices") if item["id"]!=id else []
        # Carry only prices for a leg whose instrument stays the same.
        reused = {i for i in range(4) if
                  (base["asset"]==target["asset"] if i<2 else base["benchmark"]==CSI300 and base.get("benchmark_type")=="index")}
        seed = [cell for patch in original_patches if instant(patch["at"])<=at
                for cell in patch["filled"] if cell["index"] in reused]
        if seed:
            with self.db(write=True) as db:
                patches = self._read(db,item["id"],"prices")
                self._put(target,[cell for p in patches for cell in p["filled"]])
                seed = [cell for cell in seed if cell["day"] in target["calendar"]
                        and target["bars"].get(cell["day"],[None]*4)[cell["index"]] is None]
                if seed:
                    self._write(db,item["id"],"","","prices",{"at":at.isoformat(),"requested":seed,"filled":seed,
                                "sources":[{"source":"沿用原实验相同标的的行情回执","status":"ok"}],"conflicts":[]})
                    self._put(target,seed)
        return self.replay._summary(item["id"],target)

    def refresh_prices(self,id,topic_id):
        at = self.now()
        snapshot = self._dated_snapshot(id,at)
        if not any(t["id"]==topic_id for t in snapshot["topics"]):
            raise ValueError("请选择快照内的叙事")
        if snapshot["price_basis"]!="unadjusted_price":
            raise ValueError("现有日线来源只提供不复权报价，请按原复权规则另导新版快照")
        with self.db() as db:
            self._put(snapshot,[cell for p in self._read(db,id,"prices") for cell in p["filled"] if instant(p["at"])<=at])
        missing = {}
        for day in snapshot["days"]:
            for cell in missing_quotes(snapshot,day,at)+missing_quotes(snapshot,day,at,outcome=True):
                if cell["ready"]:
                    missing[cell["day"],cell["index"]] = cell
        receipt = self._fill_prices(id,"",snapshot,list(missing.values()),at) if missing else None
        return {"filled":len(receipt["filled"]) if receipt else 0,
                "missing":len(missing)-len(receipt["filled"]) if receipt else 0}

    def run(self,id,topic_id,**settings):
        at = self.now()
        snapshot = self._dated_snapshot(id,at)
        summary = self.replay._summary(id,snapshot)
        if instant(snapshot["as_of"])>at:
            raise ValueError("所选实验的资料时点晚于当前时间")
        with self.db() as db:
            working = self._working(db,id,snapshot,at)
        options = replay_options(snapshot,settings)
        return {"snapshot":summary,**replay(working,topic_id,**options)}

    def export(self,id):
        at = self.now()
        snapshot = self._dated_snapshot(id,at)
        if not snapshot.get("rolling_calendar"):
            return snapshot
        with self.db() as db:
            return self._working(db,id,snapshot,at)

    def prices(self,id,topic_id,day):
        snapshot,_,_ = self._base(id,topic_id,day)
        at = self.now()
        with self.db() as db:
            patches = self._read(db,id,"prices")
            self._put(snapshot,[cell for p in patches for cell in p["filled"]])
        missing = [c for c in missing_quotes(snapshot,day,at)+missing_quotes(snapshot,day,at,outcome=True) if c["ready"]]
        if not missing:
            raise ValueError("当前没有已到时点的缺失行情")
        if snapshot["price_basis"]!="unadjusted_price":
            raise ValueError("现有日线来源只提供不复权报价，请按原复权规则另导新版快照")
        return self._fill_prices(id,day,snapshot,missing,at)

    def _fill_prices(self,id,day,snapshot,missing,at):
        key = (id,"prices")
        self._claim(key)
        try:
            quotes,reports = self.price_source(missing,at)
            with self.db(write=True) as db:
                finished = self.now()
                self._put(snapshot,[cell for p in self._read(db,id,"prices") for cell in p["filled"]])
                filled, conflicts = [], []
                for cell in missing:
                    d,j = cell["day"],cell["index"]
                    bar = snapshot["bars"].get(d,[None]*4)
                    if bar[j] is not None:
                        continue
                    row = quotes.get((cell["symbol"],d))
                    if not row or row.get("basis")!=snapshot["price_basis"] or instant(row.get("source_at"))>finished:
                        continue
                    opposite = j^1
                    supplied = row.get(FIELDS[opposite])
                    if bar[opposite] is not None and (type(supplied) not in (float,int) or
                            not math.isclose(bar[opposite],supplied,rel_tol=0,abs_tol=1e-8)):
                        conflicts.append(cell)
                        continue
                    value = row[cell["field"]]
                    if type(value) not in (float,int) or not math.isfinite(value) or value<=0 or not row.get("proof"):
                        continue
                    filled.append({**cell,"value":value,"source":row["source"],"source_at":row["source_at"],"proof":row["proof"]})
                return self._write(db,id,"",day,"prices",{"at":finished.isoformat(),"requested":missing,
                                  "filled":filled,"sources":reports,"conflicts":conflicts})
        finally:
            with self.lock:
                self.jobs.discard(key)

    def price_entry(self,id,topic_id,day,price_day,symbol,field,value,companion,url):
        snapshot,_,_ = self._base(id,topic_id,day)
        url = source_url(url)
        if snapshot["price_basis"]!="unadjusted_price":
            raise ValueError("复权价格须按快照原复权规则另导新版")
        if any(type(v) not in (int,float) or not math.isfinite(v) or v<=0
               for v in [value]+([] if companion is None else [companion])):
            raise ValueError("请输入大于零的日线价格")
        with self.db(write=True) as db:
            at = self.now()
            self._put(snapshot,[c for p in self._read(db,id,"prices") for c in p["filled"]])
            cell = next((c for c in missing_quotes(snapshot,day,at)+missing_quotes(snapshot,day,at,outcome=True)
                         if c["ready"] and (c["day"],c["symbol"],c["field"])==(price_day,symbol,field)),None)
            if cell is None:
                raise ValueError("请选一个已到时点、仍缺失的原始日线价格")
            existing = snapshot["bars"].get(price_day,[None]*4)[cell["index"]^1]
            if existing is not None and (companion is None or not math.isclose(existing,companion,rel_tol=0,abs_tol=1e-8)):
                raise ValueError("同一来源的另一价格必须与已存日线一致，请核对是否为不复权报价")
            source = "人工核对 · 指数点位" if cell.get("instrument")=="index" else "人工核对 · 不复权日线"
            record = {**cell,"value":value,"source":source,"source_at":at.isoformat(),
                      "url":url,"companion":companion,"proof":digest([url,symbol,price_day,field,value,companion,at.isoformat()])}
            return self._write(db,id,"",day,"prices",{"at":at.isoformat(),"requested":[cell],"filled":[record],
                "sources":[{"source":record["source"],"status":"manual_verified"}],"conflicts":[]})

    def freeze(self,id,topic_id,day,historical=False,**settings):
        base,topic,(_,freeze,entry,exit_day) = self._base(id,topic_id,day)
        if set(settings)-SETTINGS or type(historical) is not bool:
            raise ValueError("回放设置不合法")
        with self.db(write=True) as db:
            at = self.now()
            if at<freeze:
                raise ValueError("尚未到北京时间 21:00 的冻结点")
            old = self._read(db,id,"freeze",topic_id,day)
            if old:
                return old[0]
            strict = bool(topic.get("source_config"))
            deadline = prospective_deadline(topic,freeze,entry)
            if strict and (at>=deadline or self._read(db,id,"missed_freeze",topic_id,day)):
                raise ValueError("本日已错过前瞻冻结，仅允许历史回补")
            if strict and historical:
                raise ValueError("此实验按时保存前瞻预测，错过冻结只记历史回补")
            offset = base["days"].index(day)%5
            if settings.get("offset",offset)!=offset:
                raise ValueError("所选归组日不在当前不重叠评分起点，请切换起点")
            defaults = STANDARD_SETTINGS if base.get("standard_replay") else {"scope":"common","layout":"score_only","penalty":1}
            options = {**defaults,**settings,"offset":offset}
            if base.get("standard_replay"):
                replay_options(base,{**options,"offset":STANDARD_SETTINGS["offset"]})
            prospective = not historical
            if prospective and not self._configured_before(db,id,topic,freeze):
                raise ValueError("这份来源配置未在冻结前登记，可单独保存历史回放预测")
            if prospective and (at>=deadline or instant(base["as_of"])>freeze):
                raise ValueError("本日已错过前瞻留存时段，可单独保存历史回放预测")
            # A historical run never masquerades as an as-of forecast. It can
            # use the original dated replay material, but cannot overwrite it.
            cutoff = freeze if prospective else at
            working = self._working(db,id,base,cutoff,live_day=day if prospective else None)
            if prospective:
                ids = [t["id"] for t in working["topics"]] if options["scope"]=="common" else [topic_id]
                for key in ids:
                    receipts = self._read(db,id,"coverage",key,day)
                    if not any(instant(r["recorded_at"])<freeze for r in receipts):
                        raise ValueError("所选配对范围内有叙事未在冻结前确认采集覆盖")
                # Reuse the common replay engine for its historical training
                # dates. Current membership still requires server-timed review.
            withheld = {}
            if prospective:
                topic = next(t for t in working["topics"] if t["id"]==topic_id)
                for key,feature in list(topic.get("features",{}).items()):
                    if feature["kind"] in VERIFIED_FEATURES:
                        withheld[key] = {"label":feature["title"],"reason":"本日尚无可用的逐条经营证据核验流程"}
                        del topic["features"][key]
                    elif feature["kind"] == "quote_changes":
                        withheld[key] = {"label":feature["title"],"reason":"价格报价来自历史快照"}
                        del topic["features"][key]
            result = replay(working,topic_id,**options)
            row = next(r for r in result["rows"] if r["day"]==day)
            fold = next(f for f in result["folds"] if f["day"]==day)
            if not fold["predictions"]:
                if row["missing_topics"]:
                    raise ValueError("冻结口径下仍缺合格正文，无法保存预测")
                if row["market"] is None:
                    raise ValueError("冻结口径下缺行情特征，无法保存预测")
                raise ValueError("冻结时不足 6 个已经结算的训练样本")
            inputs = [{"day":r["day"],"data":r["data"],"actual":r["actual"] if r["day"]!=day else None}
                      for r in result["rows"] if r["day"] in fold["training"] or r["day"]==day]
            included = set(row["sample"]["included"])
            topic = next(t for t in working["topics"] if t["id"]==topic_id)
            value = {"at":at.isoformat(),"freeze_at":freeze.isoformat(),"entry":entry,"exit":exit_day,
                "kind":"prospective" if prospective else "historical_replay","snapshot_id":id,"settings":options,
                "input_sha256":digest(inputs),"sample":row["sample"],"training":fold["training"],
                "input_rows":inputs,
                "documents":[d for d in topic["documents"] if d["id"] in included],
                "model_labels":result["model_labels"],"predictions":fold["predictions"],"withheld":withheld,
                "price_basis":working["price_basis"],"asset":working["asset"],"benchmark":working["benchmark"],
                "benchmark_type":working.get("benchmark_type","etf")}
            if strict:
                saved_at = self.now()
                if not freeze<=saved_at<deadline:
                    raise ValueError("前瞻预测未在 21:00 的执行分钟内保存，仅允许历史回补")
                value["at"] = saved_at.isoformat()
            return self._write(db,id,topic_id,day,"freeze",value)

    def settle(self,id,topic_id,day):
        snapshot,topic,(_,freeze,entry,exit_day) = self._base(id,topic_id,day)
        with self.db(write=True) as db:
            old = self._read(db,id,"settle",topic_id,day)
            if old:
                return old[0]
            at = self.now()
            locked = self._read(db,id,"freeze",topic_id,day)
            if topic.get("source_config") and (not locked or locked[0]["kind"]!="prospective") and at>=prospective_deadline(topic,freeze,entry):
                raise ValueError("该日无按时保存的前瞻预测，仅允许历史回补，不产生评分")
            if not locked:
                raise ValueError("请先留存本日预测")
            if at<moment(exit_day,15):
                raise ValueError("五日窗口尚未到期")
            patches = self._read(db,id,"prices")
            self._put(snapshot,[cell for p in patches if instant(p["at"])<=at for cell in p["filled"]])
            if missing_quotes(snapshot,day,at,outcome=True):
                raise ValueError("已到期，仍缺入场开盘价或第五日收盘价")
            actual,values = price_result(snapshot,entry,exit_day,start_field=0)
            frozen = locked[0]
            errors = {key:{"absolute":abs(y-actual),"signed":y-actual,
                          "direction_hit":(y>0)-(y<0)==(actual>0)-(actual<0)}
                      for key,y in frozen["predictions"].items()}
            return self._write(db,id,topic_id,day,"settle",{"at":at.isoformat(),"actual":actual,"errors":errors,
                "kind":frozen["kind"],"prediction_sha256":digest(frozen),"price_basis":snapshot["price_basis"],
                "prices":{"entry":entry,"exit":exit_day,"values":values,
                          "patches":[c for p in patches for c in p["filled"] if c["day"] in (entry,exit_day)]}})
