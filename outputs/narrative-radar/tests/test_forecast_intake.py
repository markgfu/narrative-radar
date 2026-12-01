from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.adapters.forecast_news import CN, article_identity, collect_configured_news, parse_body, validate_source_config
from backend.adapters.opencli_sources import collect_platform
from tests.test_opencli_sources import WX_URL, envelope, markdown_reply
from backend.adapters.forecast_panel import load_panel, register_panel
from backend.product.forecast_operations import ForecastCollection, ForecastOperations
from backend.product.forecast_replay import ForecastReplay

ROOT = Path(__file__).resolve().parents[1]
DAY = "2026-11-20"
TOPIC = "ai-work"
QUERY = "多晶硅 供需 库存 价格"
CONFIG = {"sources":["sina"],"queries":[QUERY],"article_urls":[]}


def link(number):
    return "https://finance.sina.com.cn/money/future/2026-11-20/doc-test"+str(number)+".shtml"


def article(stamp="2026-11-20T07:58:00+08:00"):
    return (f'<meta property="bytedance:published_time" content="{stamp}">'
            '<h1>多晶硅价格</h1><div id="artibody"><p>供应与价格分析</p></div>').encode()


class ForecastIntakeTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.replay = ForecastReplay(ROOT,self.path/"replay.sqlite")
        self.collector = ForecastCollection(ROOT,self.path,None,online=True)
        self.at = "2026-11-22T12:00:00+08:00"
        self.ops = ForecastOperations(self.replay,self.path/"ops.sqlite",self.collector,None,clock=lambda:self.at)
        self.base = self.replay.listing()["standard_id"]

    def configure(self):
        return self.ops.configure_sources(self.base,TOPIC,CONFIG["sources"],CONFIG["queries"])["snapshot"]

    def test_immutable_recipe_and_real_registration_clock(self):
        original = self.replay.export(self.base)
        self.at = "2026-11-23T21:00:00+08:00"
        item = self.configure()
        repeated = self.configure()
        self.assertEqual(item["id"],repeated["id"])
        self.assertEqual(item["topics"][0]["source_config"],CONFIG)
        self.assertTrue(item["detail_only"])
        self.assertEqual(self.replay.export(self.base),original)
        inspect = self.ops.inspect(item["id"],TOPIC,DAY)
        self.assertFalse(inspect["can_freeze_prospective"])
        with self.assertRaisesRegex(ValueError,"配置未在冻结前"):
            self.ops.freeze(item["id"],TOPIC,DAY)

    def test_missed_configured_freeze_is_history_only_and_idempotent(self):
        item = self.configure()
        args = (item["id"],TOPIC,DAY)
        with self.assertRaisesRegex(ValueError,"时段结束后"):
            self.ops.record_missed_freeze(*args)
        self.at = "2026-11-23T21:00:59.999999+08:00"
        self.assertTrue(self.ops.inspect(*args)["can_freeze_prospective"])
        self.at = "2026-11-23T21:01:00+08:00"
        view = self.ops.inspect(*args)
        self.assertTrue(view["freeze_missed"])
        self.assertIsNone(view["missed_receipt"])
        self.assertFalse(view["can_freeze_prospective"])
        self.assertEqual(view["prospective_deadline"],self.at)
        for historical in (False,True):
            with self.assertRaisesRegex(ValueError,"仅允许历史回补"):
                self.ops.freeze(*args,historical=historical)
        self.at = "2026-11-24T08:00:00+08:00"
        missed = self.ops.record_missed_freeze(*args)
        self.assertEqual(missed["at"],self.at)
        self.assertEqual(missed["freeze_at"],"2026-11-23T21:00:00+08:00")
        self.assertEqual(missed["deadline"],view["prospective_deadline"])
        self.at = "2026-11-30T15:15:00+08:00"
        self.assertEqual(self.ops.record_missed_freeze(*args),missed)
        with self.assertRaisesRegex(ValueError,"不产生评分"):
            self.ops.settle(*args)
        view = self.ops.inspect(*args)
        self.assertEqual(view["missed_receipt"],missed)
        self.assertIsNone(view["frozen"])
        self.assertIsNone(view["settled"])
        with self.ops.db() as db:
            self.assertEqual(self.ops._read(db,args[0],"missed_freeze",TOPIC,DAY),[missed])

    def test_fixed_public_source_page_rank_and_missing_terms(self):
        pages = {"https://finance.sina.com.cn/roll/":"".join(
            f'<a href="{link(i)}">多晶硅库存变化 {i}</a>' for i in range(1,7)).encode()}
        pages.update({link(i):article() for i in range(1,7)})
        def fetch(url,_):
            return pages[url],sha256(pages[url]).hexdigest()
        config = {**CONFIG,"article_urls":[link(6)]}
        docs, receipts = collect_configured_news(config,DAY,self.path,fetch,clock=lambda:datetime(2026,11,22,tzinfo=CN))
        self.assertEqual([d["url"] for d in docs],[link(i) for i in range(1,5)])
        self.assertEqual(receipts[1]["unmatched_hints"],[link(6)])
        self.assertEqual(receipts[1]["queries"][0]["eligible"],6)
        self.assertEqual(collect_configured_news({**CONFIG,"queries":["光伏建设"]},DAY,self.path,fetch)[0],[])
        with self.assertRaises(ValueError):
            validate_source_config({**config,"article_urls":[link(2).replace("finance.sina.com.cn","127.0.0.1")]})
        with self.assertRaisesRegex(ValueError,"日期错配"):
            parse_body("sina",DAY,link(1),article("2026-11-20T22:00:00-05:00"),datetime(2026,11,22,tzinfo=CN))

    def test_opencli_exact_publication_and_capture_time_gates(self):
        observed = datetime(2026, 11, 20, 12, tzinfo=CN)
        statuses = ["2026-11-20T09:00:00+08:00", "2026-11-20", "2026-11-20T13:00:00+08:00",
                    "2026-11-19T09:00:00+08:00", "2026-11-20T10:00:00+08:00"]
        def collect(source, queries, private, **kwargs):
            self.assertEqual(kwargs["explicit_urls"], [WX_URL])
            self.assertEqual(kwargs["target_day"], DAY)
            base = {"body": "多晶硅正文", "body_hash": sha256("多晶硅正文".encode()).hexdigest(), "url": WX_URL}
            records = [{**base, "published_at": stamp, "publication_precision": "exact_datetime",
                        "captured_at": "2026-11-20T11:00:00+08:00"} for stamp in statuses]
            records[1]["publication_precision"] = "day"
            records[-1]["captured_at"] = "2026-11-20T09:00:00+08:00"
            records.append({**records[0], "captured_at": "2026-11-20T12:01:00+08:00"})
            return {"records": records, "channel_receipts": [{"status": "ok"}]}
        config = {"sources": ["weixin_opencli"], "queries": [QUERY], "article_urls": []}
        self.assertEqual(article_identity(WX_URL), ("weixin_opencli", None))
        self.assertIsNone(article_identity(WX_URL + "#section"))
        self.assertIsNone(article_identity(WX_URL + "?token=fixture"))
        self.assertIsNone(article_identity(link(1) + "?track=1"))
        docs, reports = collect_configured_news(config, DAY, self.path, history_urls=[WX_URL],
                                                clock=lambda: observed, opencli_collector=collect)
        self.assertEqual(len(docs), 1)
        self.assertFalse(docs[0]["body_complete"])
        self.assertEqual(reports[0]["status"], "partial")
        self.assertEqual([r["status"] for r in reports[0]["articles"]], ["pending_review"] + ["unverified"] * 5)
        self.assertTrue(all(r.get("reason") for r in reports[0]["articles"][1:]))

    def test_wechat_history_url_flows_through_operations_without_freeze_mutation(self):
        config = self.ops.configure_sources(self.base, TOPIC, ["weixin_opencli"], [QUERY])["snapshot"]
        self.at = "2026-11-26T12:00:00+08:00"
        calls = []
        def runner(command, **kwargs):
            calls.append(command[2])
            return markdown_reply(command, published=DAY + " 10:00") if command[2] == "download" else envelope([])
        def collect_cli(*args, **kwargs):
            return collect_platform(*args, **{**kwargs, "clock": lambda: datetime.fromisoformat(self.at)}, runner=runner)
        def configured(config, day, private, *, history_urls):
            return collect_configured_news(config, day, private, history_urls=history_urls,
                                           clock=lambda: datetime.fromisoformat(self.at), opencli_collector=collect_cli)
        with (patch("backend.adapters.opencli_sources.resolve_opencli_command", return_value=["stub"]),
              patch("backend.product.forecast_operations.collect_configured_news", side_effect=configured)):
            result = self.ops.collect(config["id"], TOPIC, DAY, "forecast-opencli-history", [WX_URL])
        self.assertFalse(result["reused"])
        with self.ops.db() as db:
            collected, = self.ops._read(db, config["id"], "collection", TOPIC, DAY)
            self.assertEqual(self.ops._read(db, config["id"], "freeze", TOPIC, DAY), [])
        self.assertEqual(collected["lane"], "historical")
        self.assertEqual(collected["candidates"][0]["url"], WX_URL)
        self.assertFalse(collected["candidates"][0]["complete"])
        self.assertEqual(calls, ["download", "search"])

    def test_archived_search_rank_and_raw_body_are_verified(self):
        record = self.path/"incoming"
        record.mkdir()
        day = "2020-11-20"
        url = link(1).replace("2026-11-20",day)
        raw = article("2020-11-20T07:58:00+08:00")
        observed = datetime(2020,11,21,12,tzinfo=CN)
        parsed = parse_body("sina",day,url,raw,observed)
        query = {"key":"query-1","q":"2020年11月20日 "+QUERY,"domains":["finance.sina.com.cn"]}
        ranked = {**query,"returned":1,"inspected":[{"url":url}],"all_urls":[url]}
        plan = {"registered_at":"2020-11-21T10:00:00+08:00","tz":"Asia/Shanghai",
                "observation_day":day,"queries":[query]}
        doc = {**parsed,"raw_path":"PV01.html","body_complete":True}
        audit = {"url":url,"path":"PV01.html","search_positions":[{"query":"query-1","rank":1}],
                 "decision":"adjacent","reason":"行业报道","raw_sha256":doc["raw_sha256"],
                 "captured_at":observed.isoformat(),"body_hash":doc["body_hash"]}
        collection = {"day":day,"reviewed_at":observed.isoformat(),"scope":"固定查询",
                      "documents":[doc],"audit":[audit]}
        (record/"PV01.html").write_bytes(raw)
        def save(name,obj):
            (record/name).write_text(json.dumps(obj),encoding="utf8")
        save("panel.json",plan)
        save("collection.json",collection)
        save("queries.json",[{**ranked,"all_urls":["https://example.org/"]}])
        with self.assertRaisesRegex(ValueError,"顺位"):
            register_panel(self.path,TOPIC,CONFIG,record)
        save("queries.json",[ranked])
        register_panel(self.path,TOPIC,CONFIG,record)
        self.assertEqual(load_panel(self.path,TOPIC,CONFIG,day)["documents"][0]["body_hash"],doc["body_hash"])
        self.assertIsNone(load_panel(self.path,TOPIC,CONFIG,"2020-11-21"))
        (record/"PV01.html").write_bytes(raw+b"<!-- changed -->")
        with self.assertRaisesRegex(ValueError,"原始页面不符"):
            register_panel(self.path,TOPIC,CONFIG,record)

    def test_new_articles_after_cutoff_do_not_enter_registered_panel(self):
        item = self.configure()
        first = parse_body("sina",DAY,link(1),article(),datetime(2026,11,22,10,tzinfo=CN))
        second = {**first,"url":link(2)}
        panel = {"documents":[first],"reports":[{"source":"本日固定检索面板","status":"ok"}]}
        with patch("backend.product.forecast_operations.load_panel",return_value=panel), \
                patch("backend.product.forecast_operations.collect_configured_news",return_value=([first,second],[])) as search:
            with self.assertRaisesRegex(ValueError,"仅用于"):
                self.ops.collect(item["id"],TOPIC,DAY,"early-link",[link(2)])
            self.ops.collect(item["id"],TOPIC,DAY,"first")
            search.assert_not_called()
            self.at = "2026-11-23T21:00:00+08:00"
            self.ops.collect(item["id"],TOPIC,DAY,"late",[link(2)])
            search.assert_called_once_with(CONFIG,DAY,self.path,history_urls=[link(2)])
        view = self.ops.inspect(item["id"],TOPIC,DAY)
        self.assertEqual([r["lane"] for r in view["attempts"]],["prospective","historical"])
        self.assertEqual(view["attempts"][1]["duplicates"],1)
        late = next(c for c in view["candidates"] if c["url"]==link(2))
        self.assertEqual(late["lane"],"historical")
        self.assertEqual(self.ops.review(item["id"],TOPIC,DAY,late["id"],"adjacent","核到独立正文",True)["lane"],"historical")
        self.assertEqual(self.ops.inspect(item["id"],TOPIC,DAY)["prospective_admitted"],0)


if __name__=="__main__":
    unittest.main()
