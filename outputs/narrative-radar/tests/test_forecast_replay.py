from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from backend.product.forecast_replay import ForecastReplay
from guest_share_server import POST_API
from radar_server import create_radar

ROOT = Path(__file__).resolve().parents[1]


class ForecastReplayTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.private = Path(temporary.name)
        self.service = ForecastReplay(ROOT,self.private/"forecast.sqlite")
        self.item = self.service.listing()["snapshots"][0]
        self.input = self.service.export(self.item["id"])

    def test_replays_both_real_narratives_with_shared_labels(self):
        expected = {
            "ai-work": (7.091113104177139,6.928292958660188),
            "memory-supply": (7.389290839466617,8.057768678616549),
        }
        for topic,(tn,chain) in expected.items():
            result = self.service.run(self.item["id"],topic)
            self.assertEqual([f["day"] for f in result["folds"] if f["state"]=="scored"],
                ["2026-09-29","2026-10-13","2026-10-20","2026-10-27","2026-11-03"])
            self.assertAlmostEqual(result["metrics"]["zero"]["rmse"],5.1656219325048385)
            self.assertAlmostEqual(result["metrics"]["market"]["rmse"],7.141030471357804)
            self.assertAlmostEqual(result["metrics"]["tn"]["rmse"],tn)
            self.assertAlmostEqual(result["metrics"]["chain"]["rmse"],chain)
        for penalty,rmse in [(1,7.309553897650816),(3,7.208226329)]:
            result=self.service.run(self.item["id"],"memory-supply",penalty=penalty)
            self.assertAlmostEqual(result["metrics"]["verified"]["rmse"],rmse,places=4)
            self.assertEqual([r["day"] for r in result["rows"] if r["sample"]["event_matches"]["verified"]],
                             ["2026-09-18","2026-09-22","2026-10-29"])

    def test_import_new_narrative_and_keep_freeze_gates(self):
        original_count = len(self.service.listing()["snapshots"])
        snapshot=deepcopy(self.input)
        topic=snapshot["topics"][0]
        topic["id"],topic["title"]="third-narrative","第三叙事实验"
        snapshot["topics"]=[topic]
        snapshot["timing"]="recorded_review"
        topic["coverage"]={}
        day="2026-09-14"
        topic["coverage"][day]={"status":"complete","recorded_at":"2026-09-15T20:30:00+08:00","receipt":"测试回执"}
        for d in topic["documents"]:
            d["reviewed_at"]=d["visible_by"]
        docs=[d for d in topic["documents"] if d["day"]==day]
        docs[0]["reviewed_at"]="2026-09-15T21:01:00+08:00"
        imported=self.service.import_snapshot(snapshot)
        self.assertEqual(self.service.import_snapshot(snapshot)["id"],imported["id"])
        self.assertEqual(len(self.service.listing()["snapshots"]),original_count+1)
        self.assertEqual(self.service.export(imported["id"]),snapshot)
        result=self.service.run(imported["id"],"third-narrative")
        self.assertEqual(result["rows"][0]["sample"]["late"],1)
        self.assertEqual(result["rows"][0]["sample"]["n"],1)
        self.assertEqual(result["rows"][1]["state"],"sample_missing")
        self.assertIsNone(result["metrics"]["tn"])

    def test_signed_company_evidence_respects_first_eligible_report_and_freeze(self):
        topic = next(t for t in self.input["topics"] if t["id"] == "memory-supply")
        topic["features"]["signed"] = {"kind":"verified_direction","pool":"all","title":"带方向的证据"}
        for key, event in self.input["events"].items():
            event["direction"] = {"channel":"orders" if key=="MC" else "capacity",
                                  "sign":-1 if key=="MC" else 1,"reason":"测试方向"}
        item = self.service.import_snapshot(self.input)
        rows = {r["day"]:r for r in self.service.run(item["id"],"memory-supply")["rows"]}
        self.assertEqual(rows["2026-10-29"]["data"]["signed"],[-0.5,0,0,0])
        self.assertEqual(rows["2026-11-04"]["sample"]["event_matches"]["signed"],[])
        self.input["events"]["MC"]["visible_by"] = "2026-10-30T21:00:00+08:00"
        late = self.service.import_snapshot(self.input)
        rows = {r["day"]:r for r in self.service.run(late["id"],"memory-supply")["rows"]}
        self.assertEqual(rows["2026-10-29"]["data"]["signed"],[0,0,0,0])
        self.assertEqual(rows["2026-11-04"]["sample"]["event_matches"]["signed"],[{"id":"S09","events":["MC"]}])

    def test_no_shared_session_between_training_and_prediction(self):
        for offset in range(5):
            result=self.service.run(self.item["id"],"ai-work",layout="both",offset=offset)
            rows={r["day"]:r for r in result["rows"]}
            for f in result["folds"]:
                training=[rows[d] for d in f["training"]]
                row=rows[f["day"]]
                self.assertTrue(all(set(t["window"]).isdisjoint(row["window"]) for t in training))
                self.assertTrue(all(set(a["window"]).isdisjoint(b["window"]) for a,b in zip(training,training[1:])))
                self.assertTrue(all(t["exit"]<=row["freeze"][:10] for t in training))
        result=self.service.run(self.item["id"],"ai-work",offset=0)
        last=result["folds"][-1]
        self.assertEqual(last["state"],"pending_maturity")
        self.assertIsNotNone(last["predictions"])

    def test_quote_changes_use_only_prices_published_before_each_freeze(self):
        topic = next(t for t in self.input["topics"] if t["id"] == "memory-supply")
        def quote(day, stamp, price):
            return {"day":day,"visible_by":stamp,"price":price,"url":"https://example.com/quote"}
        contract = [
            quote("2026-08-01","2026-08-01T17:00:00+08:00",20),
            quote("2026-09-01","2026-09-01T17:00:00+08:00",22),
            quote("2026-10-30","2026-10-30T21:00:00+08:00",44),
        ]
        spot = [
            quote("2026-09-01","2026-09-01T17:00:00+08:00",30),
            quote("2026-09-11","2026-09-11T17:00:00+08:00",31),
            quote("2026-10-30","2026-10-30T20:59:00+08:00",33),
        ]
        topic["features"]["prices"] = {"kind":"quote_changes","title":"独立报价","series":[
            {"label":"合约","lookback":1,"quotes":contract},
            {"label":"现货","lookback":1,"quotes":spot},
        ]}
        item = self.service.import_snapshot(self.input)
        rows = {r["day"]:r for r in self.service.run(item["id"],"memory-supply")["rows"]}
        before = rows["2026-10-29"]["sample"]["quote_inputs"]["prices"]
        self.assertEqual([i["latest"] for i in before],[contract[1],spot[2]])
        self.assertAlmostEqual(before[0]["change"],10)
        self.assertAlmostEqual(before[1]["change"],100*(33/31-1))
        later = rows["2026-11-04"]["sample"]["quote_inputs"]["prices"]
        self.assertEqual(later[0]["latest"],contract[2])
        contract[0]["visible_by"] = "2026-10-30T00:00:00+08:00"
        with self.assertRaises(ValueError):
            self.service.import_snapshot(self.input)

    def test_malformed_input_keeps_store_empty(self):
        self.input["topics"][0]["documents"][0]["visible_by"]="2026-10-14T11:00:00"
        with self.assertRaises(ValueError):
            self.service.import_snapshot(self.input)
        self.assertFalse(self.service.path.exists())

    def test_another_etf_uses_the_same_benchmark_without_copying_target_data(self):
        source = self.input
        draft = self.service.benchmark_template(self.item["id"],"512480.SH","memory-supply")
        self.assertEqual(draft["asset"],"512480.SH")
        self.assertEqual(draft["benchmark"],source["benchmark"])
        self.assertEqual(draft["calendar"],source["calendar"])
        self.assertEqual(draft["bars"],{day:[None,None,*bar[2:]] for day,bar in source["bars"].items()})
        self.assertEqual(draft["topics"][0]["documents"],[])
        self.assertEqual(draft["events"],{})
        self.assertNotIn("verified",draft["topics"][0]["features"])
        self.assertFalse(self.service.path.exists())
        self.assertEqual(self.service.export(self.item["id"]),source)

    def test_owner_handler_import_run_export(self):
        saved=ROOT/".private-social/daily-development-20261014-v01"
        if not (saved/"documents.jsonl").is_file():
            self.skipTest("本地旧工作台原文快照缺失")
        server=create_radar(ROOT,paths=(self.private/"catalog.sqlite",saved/"documents.jsonl",saved/"scope.json",
                              saved/"knowledge.sqlite"),subscription_path=self.private/"feeds.sqlite",
                            startup_jobs=False,seed_enabled=False)
        self.addCleanup(server.server_close)

        def post(action, fields, authorized=True, *, section="forecast-replay"):
            route="/api/etf/"+section+"/"+action
            origin=f"127.0.0.1:{server.server_port}"
            body=json.dumps(fields).encode()
            headers=[f"POST {route} HTTP/1.1",f"Host: {origin}",f"Origin: http://{origin}",
                     "Content-Type: application/json",f"Content-Length: {len(body)}","Connection: close"]
            if authorized:
                headers.append("X-Narrative-CSRF: "+server.review_token)
            handler=server.RequestHandlerClass.__new__(server.RequestHandlerClass)
            handler.server=server
            handler.client_address=("127.0.0.1",0)
            handler.connection=Mock()
            handler.rfile=BytesIO(("\r\n".join(headers)+"\r\n\r\n").encode()+body)
            handler.wfile=BytesIO()
            handler.handle_one_request()
            raw,payload=handler.wfile.getvalue().split(b"\r\n\r\n",1)
            return int(raw.split(b" ",2)[1]),json.loads(payload)

        self.assertEqual(post("list",{}),(200,{"snapshots":[]}))
        self.assertEqual(post("import",self.input,False)[0],403)
        status,payload=post("import",self.input)
        self.assertEqual(status,200)
        id=payload["snapshot"]["id"]
        self.assertEqual(post("export",{"id":id}),(200,self.input))
        self.assertEqual(post("latest",{}),(200,{"items":[]}))
        self.assertEqual(post("benchmark-template",{"id":id,"asset":"512480.SH","topic_id":"ai-work"})[0],200)
        status,payload=post("run",{"id":id,"topic_id":"memory-supply","penalty":3})
        self.assertEqual(status,200)
        self.assertIn("verified",payload["metrics"])
        status,payload=post("watches",{})
        self.assertEqual(status,200)
        self.assertIn("items",payload)
        status,payload=post("draft",{"id":id,"watch_id":"topic-"+"0"*24})
        self.assertEqual(status,400)
        self.assertIn("观察",payload["error"])
        watch = server.narrative_tracking.create(
            title="新主题",proposition="扩产压低价格",term_groups=[["扩产"],["价格","报价"]],
            cause="扩产",effect="价格变化",symbols=[],reason="测试主题复用")["watch"]
        args = {"id":id,"watch_id":watch["id"]}
        self.assertEqual(post("start-topic",args,False)[0],403)
        status,payload=post("start-topic",args)
        self.assertEqual(status,200)
        new_id=payload["snapshot"]["id"]
        status,payload=post("run",{"id":new_id,"topic_id":watch["id"]})
        self.assertEqual(status,200)
        self.assertEqual(set(payload["model_labels"]),{"zero","market","tn"})
        self.assertIsNone(payload["metrics"]["tn"])
        self.assertEqual(post("run",{"id":id,"topic_id":"ai-work","offset":7})[0],400)
        standard = self.service.export(self.service.listing()["standard_id"])
        standard_id = post("import", standard)[1]["snapshot"]["id"]
        status, configured = post("configure-sources", {"id": standard_id, "topic_id": "ai-work",
            "sources": ["weixin_opencli", "zhihu_opencli", "xueqiu_opencli"], "queries": ["人工智能就业"],
            "article_urls": ["https://mp.weixin.qq.com/s/offlineForecast"]})
        self.assertEqual(status, 200, configured)
        self.assertTrue(configured["snapshot"]["detail_only"])
        for action in ("import","run","list","export","draft","watches","latest","benchmark-template","start-topic","configure-sources"):
            self.assertNotIn("/api/etf/forecast-replay/"+action,POST_API)
        fields={"id":id,"topic_id":"ai-work","day":"2026-11-03"}
        def operation(action, args=fields, authorized=True):
            return post(action,args,authorized,section="forecast-operations")
        self.assertEqual(operation("inspect",authorized=False)[0],403)
        self.assertEqual(operation("inspect",{"id":id})[0],400)
        self.assertEqual(operation("inspect")[1]["day"],fields["day"])
        self.assertEqual(operation("freeze",{**fields,"historical":True})[1]["kind"],"historical_replay")
        self.assertAlmostEqual(operation("settle")[1]["actual"],6.585444930323425)
        self.assertEqual(post("latest",{}),(200,{"items":[]}))
        for action in ("inspect","collect","document","review","coverage","prices","price-entry","freeze","settle"):
            self.assertNotIn("/api/etf/forecast-operations/"+action,POST_API)

    def test_tracking_draft_preserves_timestamp_and_does_not_promote_candidate(self):
        watch={"title":"新叙事","id":"new-watch","proposition":"产业扩产压低价格","revision":2}
        evidence={"id":"original-1","title":"来源正文","source_name":"发布机构","url":"https://example.com/article",
            "body_hash":"a"*64,"published_at":"2026-09-13T18:00:00-04:00","available_at":"2026-09-14T12:00:00+08:00"}
        result=self.service.draft(self.item["id"],watch,"scan-1",[evidence,{**evidence,"url":None}])
        self.assertEqual((result["candidates"],result["omitted"]),(1,1))
        doc=result["snapshot"]["topics"][0]["documents"][0]
        self.assertEqual(doc["day"],"2026-09-14")
        self.assertEqual(doc["visible_by"],"2026-09-14T12:00:00+08:00")
        self.assertEqual(doc["status"],"pending")
        imported=self.service.import_snapshot(result["snapshot"])
        result=self.service.run(imported["id"],"new-watch")
        self.assertEqual(result["rows"][0]["state"],"sample_missing")
