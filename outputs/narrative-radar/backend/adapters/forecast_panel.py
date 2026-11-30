"""Bind an externally captured, ranked search panel to one topic, recipe and calendar day."""
import json
import os
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
import re
from uuid import uuid4

from backend.adapters.forecast_news import CN, _timestamp, article_identity, parse_body, validate_source_config

DOMAINS = {"sina":"finance.sina.com.cn", "solarbe":"news.solarbe.com", "ths":"10jqka.com.cn"}
PANEL_LIMIT = 4


def _digest(raw):
    return sha256(raw).hexdigest()


def _packed(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _bounded(path, n):
    with path.open("rb") as stream:
        raw = stream.read(n+1)
    if len(raw)>n:
        raise ValueError("检索证据超出大小上限")
    return raw


def _panel_path(private, topic_id, config, day):
    validate_source_config(config)
    if not isinstance(topic_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,50}",topic_id):
        raise ValueError("主题标识无效")
    if date.fromisoformat(day).isoformat()!=day:
        raise ValueError("需要有效归组日")
    return Path(private)/"registered-panels"/_digest(_packed([topic_id,config,day]))


def _publish(path, raw):
    # Publish a complete immutable file. Concurrent registrations must agree.
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary = path.with_name(uuid4().hex+".tmp")
    try:
        temporary.write_bytes(raw)
        try:
            os.link(temporary,path)
        except FileExistsError:
            if path.read_bytes()!=raw:
                raise ValueError("该归组日已登记不同的面板")
    finally:
        temporary.unlink(missing_ok=True)


def register_panel(private,topic_id,config,folder):
    """Local intake only. A browser request cannot supply a filesystem path or choose the archive root."""
    folder = Path(folder)
    plan = json.loads(_bounded(folder/"panel.json",200_000))
    queries = json.loads(_bounded(folder/"queries.json",2_000_000))
    collection = json.loads(_bounded(folder/"collection.json",4_000_000))
    day = plan["observation_day"]
    path = _panel_path(private,topic_id,config,day)
    if collection["day"]!=day or plan["tz"]!="Asia/Shanghai" or config["article_urls"]:
        raise ValueError("检索面板与归组日、时区或来源配置不一致")
    schedule = date.fromisoformat(day)
    prefix = f"{schedule.year}年{schedule.month}月{schedule.day}日 "
    expected = {(DOMAINS[s],prefix+q) for s in config["sources"] if s in DOMAINS for q in config["queries"]}
    if not expected or len(expected)!=len(config["sources"])*len(config["queries"]):
        raise ValueError("登记检索面板只支持已接入的新闻站点")
    planned = {q["key"]:q for q in plan["queries"]}
    if (len(planned)!=len(expected) or len(queries)!=len(expected) or
        {q["key"] for q in queries}!=set(planned) or
        any(len(q["domains"])!=1 for q in planned.values()) or
        {(q["domains"][0],q["q"]) for q in planned.values()}!=expected):
        raise ValueError("归组日的实际查询与登记配置不一致")
    registered = _timestamp(plan["registered_at"])
    reviewed = _timestamp(collection["reviewed_at"])
    if not registered<=reviewed<=datetime.now(CN):
        raise ValueError("面板登记或复核时间不合法")
    urls, reports = {}, []
    for query in queries:
        plan_row = planned[query["key"]]
        if query["q"]!=plan_row["q"] or query["domains"]!=plan_row["domains"]:
            raise ValueError("实际检索词或域名与登记不符")
        ranked = query["all_urls"]
        chosen = [d["url"] for d in query["inspected"]]
        if (not isinstance(ranked,list) or len(ranked)!=query["returned"] or
            chosen!=ranked[:PANEL_LIMIT] or len(set(chosen))!=len(chosen)):
            raise ValueError("实际复核页面与限额顺位不一致")
        for rank,url in enumerate(chosen,1):
            urls.setdefault(url,[]).append({"query":query["key"],"rank":rank})
        reports.append({"source":plan_row["domains"][0],"query":plan_row["q"],"status":"reviewed_bounded_search",
                        "returned":len(ranked),"inspected":len(chosen),"limit":PANEL_LIMIT,
                        "ranked_urls":ranked, "registered_at":registered.isoformat()})
    audited = {a["url"]:a for a in collection["audit"]}
    if set(audited)!=set(urls) or len(audited)!=len(collection["audit"]):
        raise ValueError("逐条复核须覆盖面板内的所有唯一页面")
    for url,row in audited.items():
        if (sorted(row["search_positions"],key=lambda r:r["query"])!=sorted(urls[url],key=lambda r:r["query"])
                or row["decision"] not in {"target","adjacent","exclude"} or not row.get("reason")):
            raise ValueError("逐条记录缺少检索顺位或复核理由")
    accepted = {url for url,row in audited.items() if row["decision"]!="exclude"}
    if accepted!={doc["url"] for doc in collection["documents"]} or len(accepted)!=len(collection["documents"]):
        raise ValueError("入池正文与审计决定不一致")
    docs, artifacts = [], []
    for doc in collection["documents"]:
        url = doc["url"]
        identity = article_identity(url)
        if not identity or identity[0] not in config["sources"] or identity[1]!=day:
            raise ValueError("入池原文不属于所选来源和日期")
        audit = audited[url]
        raw_name = doc["raw_path"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.html",raw_name) or raw_name!=audit["path"]:
            raise ValueError("原始网页凭证无效")
        raw = _bounded(folder/raw_name,2_000_000)
        captured = _timestamp(audit["captured_at"])
        body = doc["body"]
        if not isinstance(body,str) or not 0<len(body)<=250_000 or not registered<=captured<=reviewed:
            raise ValueError("正文或实际采集时刻无效")
        parsed = parse_body(identity[0],day,url,raw,captured)
        if (parsed["raw_sha256"]!=audit["raw_sha256"] or parsed["raw_sha256"]!=doc["raw_sha256"] or
            _timestamp(parsed["published_at"])!=_timestamp(doc["published_at"]) or
            _timestamp(parsed["source_version_at"])>captured or _digest(body.encode())!=doc["body_hash"] or
            doc["body_hash"]!=audit["body_hash"]):
            raise ValueError("采集正文或实际公开时点与原始页面不符")
        original = "".join(parsed["body"].split())
        position = 0
        for line in body.splitlines():
            normalized = "".join(line.split())
            if not normalized:
                continue
            start = original.find(normalized,position)
            if start<0:
                raise ValueError("已复核正文不能逐段定位到原文")
            position = start+len(normalized)
        docs.append({**parsed,"body":body,"body_hash":doc["body_hash"],"source_name":doc["source_name"],
                     "available_at":captured.isoformat(),"body_complete":doc["body_complete"] is True})
        artifacts.append((Path(private)/"configured-news"/parsed["raw_sha256"],raw))
    raw_plan = _packed(plan)
    raw_audit = _packed(collection["audit"])
    for raw in (raw_plan,raw_audit):
        artifacts.append((Path(private)/"configured-news"/_digest(raw),raw))
    reports.append({"source":"检索面板逐条复核","status":"reviewed_bounded_search","returned":len(docs),
                    "inspected":len(audited),"scope":collection["scope"],"plan_sha256":_digest(raw_plan),
                    "audit_sha256":_digest(raw_audit),"exclusions":[{"url":url,"reason":row["reason"]}
                      for url,row in audited.items() if row["decision"]=="exclude"]})
    raw_payload = _packed({"day":day,"topic_id":topic_id,"config":config,"documents":docs,"reports":reports})
    for target,raw in artifacts:
        _publish(target,raw)
    proof = _digest(raw_payload)
    _publish(path.parent/proof,raw_payload)
    _publish(path,proof.encode("ascii"))
    return {"day":day,"topic_id":topic_id,"panel_sha256":proof,"documents":len(docs),"reviewed":len(audited)}


def load_panel(private,topic_id,config,day):
    path = _panel_path(private,topic_id,config,day)
    if not path.exists():
        return None
    proof = _bounded(path,64).decode("ascii")
    if not re.fullmatch(r"[0-9a-f]{64}",proof):
        raise ValueError("检索面板回执损坏")
    raw = _bounded(path.parent/proof,6_000_000)
    if _digest(raw)!=proof:
        raise ValueError("检索面板回执校验失败")
    panel = json.loads(raw)
    if panel["day"]!=day or panel["topic_id"]!=topic_id or panel["config"]!=config:
        raise ValueError("检索面板的归组或配置不一致")
    return panel
