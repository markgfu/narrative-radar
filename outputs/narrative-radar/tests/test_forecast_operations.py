from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.product.forecast_operations import ForecastOperations, digest
from backend.product.forecast_replay import ForecastReplay, STANDARD_SETTINGS

ROOT = Path(__file__).resolve().parents[1]
TOPICS = ("ai-work", "memory-supply")
DAY = "2026-11-12"


class ForecastOperationsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.replay = ForecastReplay(ROOT,self.path/"snapshots.sqlite")
        self.item = self.replay.listing()["snapshots"][0]
        self.id = self.item["id"]
        self.at = "2026-11-13T20:30:00+08:00"
        self.version = "first"
        self.companion_conflict = False
        self.service = ForecastOperations(self.replay,self.path/"events.sqlite",self.collector,self.quotes,clock=lambda:self.at)

    def collector(self,topic,day,at):
        text = "Isolated forecast test document " + topic["id"] + " " + self.version
        original = {
            "published_at":"2026-11-11T22:01:00-05:00",
            "available_at":at.isoformat(),"url":"https://example.com/"+topic["id"]+"/"+self.version,
            "title":text,"body":text,"body_hash":sha256(text.encode()).hexdigest(),"body_complete":True,
        }
        return [original,{**original,"published_at":"2026-11-12T22:01:00-05:00"},
                {**original,"available_at":"2026-12-12T12:00:00+08:00"}],[{"source":"test","status":"ok"}]

    def quotes(self,cells,at):
        data = {
            ("159995.SZ","2026-11-16"):(0.9,0.92),
            ("510300.SH","2026-11-16"):(4.0,4.02),
            ("159995.SZ","2026-11-20"):(0.94,0.99),
            ("510300.SH","2026-11-20"):(4.08,4.2),
            ("159995.SZ","2026-11-13"):(0.99 if self.companion_conflict else 0.898,0.93),
            ("510300.SH","2026-11-13"):(4.124,4.2),
        }
        return {(c["symbol"],c["day"]):{"open":data[(c["symbol"],c["day"])][0],
                    "close":data[(c["symbol"],c["day"])][1],"basis":"unadjusted_price","source":"test",
                    "source_at":at.isoformat(),"proof":"test price receipt"} for c in cells},[{"source":"test","status":"ok"}]

    def args(self,topic="ai-work",day=DAY):
        return dict(id=self.id,topic_id=topic,day=day)

    def test_detail_only_freezes_leave_home_receipts_in_place(self):
        snapshot = self.replay.export(self.replay.listing()["standard_id"])
        snapshot["detail_only"] = True
        hidden_id = self.replay.import_snapshot(snapshot)["id"]
        freeze = {"kind":"prospective","at":self.at,"entry":"2026-11-16","exit":"2026-11-20",
                  "model_labels":{},"predictions":{}}
        with self.service.db(write=True) as db:
            self.service._write(db,self.id,TOPICS[0],DAY,"freeze",freeze)
        previous = self.service.latest()
        self.assertEqual([item["id"] for item in previous["items"]],[self.id])
        with self.service.db(write=True) as db:
            for index in range(81):
                self.service._write(db,hidden_id,TOPICS[0],DAY,"freeze",freeze)
        self.assertEqual(self.service.latest(),previous)

    def test_switch_uses_shared_news_and_distinct_prices_and_scores(self):
        original = self.replay.export(self.id)

        def prices(cells,at):
            return {(c["symbol"],c["day"]):{
                "open":4000 if c.get("instrument")=="index" else 1.0,
                "close":4001 if c.get("instrument")=="index" else 1.01,"basis":"unadjusted_price",
                "source":"fixture","source_at":at.isoformat(),"proof":"fixture"}
                for c in cells if c["symbol"]=="512480.SH" or c.get("instrument")=="index"},[]

        self.service.price_source = prices
        params = {"id":self.id,"asset":"512480.SH","topic_id":"memory-supply","name":"半导体 ETF"}
        prepared = self.service.prepare(**params)
        item = prepared["snapshot"]
        self.assertEqual((item["benchmark"],item["benchmark_type"]),("000300.SH","index"))
        self.assertTrue(item["standard_replay"])
        self.assertEqual(item["replay_defaults"],STANDARD_SETTINGS)
        self.assertEqual({t["id"] for t in item["topics"]},set(TOPICS))
        self.assertEqual(item["end"],"2026-11-13")
        self.assertGreater(prepared["filled"],0)
        self.assertEqual(self.service.prepare(**params)["filled"],0)
        self.assertEqual(self.replay.export(self.id),original)
        snapshot = self.service.export(item["id"])
        self.assertEqual(snapshot["events"],{})
        for topic in snapshot["topics"]:
            self.assertFalse(topic.get("features"))
            self.assertTrue(all(not d.get("events") and not d.get("tags") for d in topic["documents"]))
        self.assertEqual(snapshot["bars"]["2026-10-12"],[1,1.01,4000,4001])
        for topic in TOPICS:
            run = self.service.run(item["id"],topic)
            self.assertEqual(set(run["model_labels"]),{"zero","market","tn"})
            self.assertIsNotNone(run["metrics"]["tn"])
            self.assertTrue(all(len(row["window"])==5 for row in run["rows"]))
        with self.assertRaisesRegex(ValueError,"固定评分"):
            self.service.run(item["id"],"memory-supply",penalty=3)
        view = self.service.inspect(item["id"],"memory-supply","2026-11-13")
        self.assertEqual((view["entry"],view["exit"]),("2026-11-17","2026-11-23"))
        self.assertIsNone(view["frozen"])
        self.assertIsNone(view["settled"])

    def test_standard_default_and_new_topic_share_model_and_report_missing_news(self):
        self.at = "2026-11-14T12:00:00+08:00"
        listing = self.service.listing()
        example_id = listing["standard_id"]
        self.assertNotEqual(example_id,listing["default_id"])
        for topic in TOPICS:
            run = self.service.run(example_id,topic)
            self.assertEqual(set(run["metrics"]),{"zero","market","tn"})
            self.assertIsNotNone(run["metrics"]["tn"])
        watch = {"id":"topic-test","title":"新主题","proposition":"测试主张","revision":1,
                 "term_groups":[["新主题"]]}
        started = self.service.start_topic(example_id,watch)
        draft = self.replay.export(started["id"])
        self.assertEqual(draft["topics"][0]["documents"],[])
        self.assertEqual(draft["topics"][0]["search_queries"],["新主题"])
        run = self.service.run(started["id"],watch["id"])
        self.assertEqual(set(run["model_labels"]),{"zero","market","tn"})
        self.assertIsNone(run["metrics"]["tn"])
        self.assertEqual(run["rows"][0]["missing_topics"],[watch["id"]])

    def review_first(self,topic,tag):
        args = self.args(topic)
        self.assertEqual(self.service.collect(**args,request_id="first"),{"reused":False})
        self.assertEqual(self.service.collect(**args,request_id="first"),{"reused":True})
        view = self.service.inspect(**args)
        self.assertEqual(view["attempts"][0]["unverified"],2)
        self.assertEqual(len(view["candidates"]),1)
        candidate = view["candidates"][0]
        self.assertEqual(candidate["published_at"][:10],DAY)
        self.assertEqual(candidate["lane"],"prospective")
        doc = self.service.document(**args,candidate=candidate["id"])
        self.assertEqual(doc["hash"],candidate["body_hash"])
        record = self.service.review(**args,candidate=candidate["id"],decision="target",reason="复核示例",complete=True,tags=[tag])
        self.assertEqual(record["lane"],"prospective")
        self.service.coverage(**args,receipt="实际执行回执的测试示例")
        return candidate["id"]

    def test_daily_column_reference_is_review_context_only(self):
        reference = {"id":"column-1","sector_id":"semiconductor","day":DAY,
                     "title":"半导体栏目日报","generated_at":"2026-11-13T20:00:00+08:00"}

        def collect(topic, day, at):
            rows, sources = self.collector(topic, day, at)
            return [{**row, "daily_columns": [reference]} for row in rows], sources

        self.service.collector = collect
        args = self.args()
        self.service.collect(**args, request_id="from-daily-column")
        view = self.service.inspect(**args)
        self.assertEqual(view["attempts"][0]["unverified"], 2)
        self.assertEqual(view["candidates"][0]["daily_columns"], [reference])
        self.assertEqual(view["prospective_admitted"], 0)

    def test_saturday_is_not_a_forecast_session(self):
        self.at = "2026-11-14T16:00:00+08:00"
        item = next(row for row in self.replay.listing()["snapshots"] if row.get("rolling_calendar"))
        with self.assertRaisesRegex(ValueError, "归组日"):
            self.service.inspect(item["id"], item["topics"][0]["id"], "2026-11-14")

    def test_configured_freeze_checks_the_actual_save_time(self):
        snapshot = self.replay.export(self.id)
        topic = next(t for t in snapshot["topics"] if t["id"]==TOPICS[0])
        config = {"sources":["saved"],"queries":["AI"],"article_urls":[]}
        topic["source_config"] = config
        self.id = self.replay.import_snapshot(snapshot)["id"]
        with self.service.db(write=True) as db:
            self.service._write(db,self.id,topic["id"],"","source_config",{"at":self.at,"config":config})
        self.review_first(topic["id"],"A")
        args = self.args()
        self.at = "2026-11-13T21:00:59+08:00"
        from backend.product.forecast_replay import replay
        def slow_fit(*args,**kwargs):
            result = replay(*args,**kwargs)
            self.at = "2026-11-13T21:01:00+08:00"
            return result
        with patch("backend.product.forecast_operations.replay",side_effect=slow_fit):
            with self.assertRaisesRegex(ValueError,"未在 21:00"):
                self.service.freeze(**args,scope="selected")
        self.assertIsNone(self.service.inspect(**args)["frozen"])
        self.at = "2026-11-13T21:00:05+08:00"
        frozen = self.service.freeze(**args,scope="selected")
        self.assertEqual((frozen["kind"],frozen["at"]),("prospective",self.at))
        self.at = "2026-11-14T10:00:00+08:00"
        self.assertIsNone(self.service.record_missed_freeze(**args))
        self.assertEqual(self.service.freeze(**args),frozen)
        self.assertFalse(self.service.inspect(**args)["freeze_missed"])

    def test_both_narratives_freeze_then_backfill_then_settle(self):
        self.assertFalse(self.service.inspect(**self.args())["can_freeze_prospective"])
        with self.assertRaisesRegex(ValueError,"冻结点"):
            self.service.freeze(**self.args())
        admitted = {TOPICS[0]:self.review_first(TOPICS[0],"A")}
        with self.assertRaisesRegex(ValueError,"尚未到期|先留存"):
            self.service.settle(**self.args())
        self.at = "2026-11-13T21:00:00+08:00"
        with self.assertRaisesRegex(ValueError,"有叙事未在冻结前"):
            self.service.freeze(**self.args())
        self.at = "2026-11-13T20:45:00+08:00"
        admitted[TOPICS[1]] = self.review_first(TOPICS[1],"C+")
        self.at = "2026-11-13T21:00:00+08:00"
        saved = {}
        for topic in TOPICS:
            args = self.args(topic)
            self.assertTrue(self.service.inspect(**args)["can_freeze_prospective"])
            with self.assertRaisesRegex(ValueError,"评分起点"):
                self.service.freeze(**args,offset=0)
            frozen = self.service.freeze(**args,offset=2)
            self.assertEqual(frozen["kind"],"prospective")
            self.assertEqual(frozen["input_sha256"],digest(frozen["input_rows"]))
            self.assertEqual(frozen["sample"]["included"],[admitted[topic]])
            self.assertGreaterEqual(len(frozen["training"]),6)
            self.assertEqual(set(frozen["predictions"]),{"zero","market","tn","chain"})
            if topic=="memory-supply":
                self.assertIn("verified",frozen["withheld"])
            saved[topic] = frozen
        self.assertEqual({item["topic_id"] for item in self.service.latest()["items"]},set(TOPICS))
        self.assertTrue(all(item["status"]=="pending" and item["actual"] is None
                            for item in self.service.latest()["items"]))
        self.at = "2026-11-13T21:01:00+08:00"
        self.version = "late"
        for topic in TOPICS:
            args = self.args(topic)
            self.service.collect(**args,request_id="late")
            row = self.service.inspect(**args)
            late = next(c for c in row["candidates"] if c["lane"]=="historical")
            self.assertEqual(row["attempts"][-1]["lane"],"historical")
            self.assertEqual(self.service.review(**args,candidate=late["id"],decision="target",reason="历史回补",
                             complete=True)["lane"],"historical")
            self.assertEqual(self.service.review(**args,candidate=admitted[topic],decision="exclude",
                             reason="冻结后新解释")["lane"],"historical")
            self.assertEqual(self.service.inspect(**args)["prospective_admitted"],1)
            self.assertEqual(self.service.freeze(**args),saved[topic])
            with self.assertRaisesRegex(ValueError,"尚未到期"):
                self.service.settle(**args)
        self.at = "2026-11-20T14:59:00+08:00"
        filled = self.service.prices(**self.args())
        self.assertEqual({c["day"] for c in filled["filled"]},{"2026-11-16"})
        self.at = "2026-11-20T15:00:00+08:00"
        with self.assertRaisesRegex(ValueError,"仍缺"):
            self.service.settle(**self.args())
        filled = self.service.prices(**self.args())
        self.assertEqual({c["day"] for c in filled["filled"]},{"2026-11-20"})
        for topic in TOPICS:
            args = self.args(topic)
            scoring = self.service.settle(**args)
            self.assertEqual(scoring,self.service.settle(**args))
            self.assertAlmostEqual(scoring["actual"],100*(0.99/0.9-4.2/4.0))
            self.assertEqual(scoring["prediction_sha256"],digest(saved[topic]))
            self.assertEqual(scoring["errors"]["zero"]["absolute"],abs(scoring["actual"]))
            self.assertEqual(self.service.inspect(**args)["frozen"],saved[topic])
        self.assertTrue(all(item["status"]=="settled" and item["actual"] is not None
                            for item in self.service.latest()["items"]))
        with self.service.db() as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute("UPDATE events SET kind='modified'")

    def test_missing_market_same_basis_does_not_replace_existing_price(self):
        # This actual snapshot has both opens but no closes for November 13.
        args = self.args(day="2026-11-05")
        self.assertEqual({(c["symbol"],c["field"]) for c in self.service.inspect(**args)["outcome_missing"]},
                         {(s,"close") for s in ("159995.SZ","510300.SH")})
        self.companion_conflict = True
        report = self.service.prices(**args)
        self.assertEqual([c["symbol"] for c in report["conflicts"]],["159995.SZ"])
        self.assertEqual([c["symbol"] for c in report["filled"]],["510300.SH"])
        kwargs = dict(price_day="2026-11-13",symbol="159995.SZ",field="close",value=0.93,
                      url="https://example.com/raw-ohlc")
        with self.assertRaisesRegex(ValueError,"已存日线一致"):
            self.service.price_entry(**args,**kwargs,companion=0.99)
        manual = self.service.price_entry(**args,**kwargs,companion=0.898)
        self.assertEqual(manual["filled"][0]["url"],kwargs["url"])
        with self.assertRaisesRegex(ValueError,"仍缺失"):
            self.service.price_entry(**args,**kwargs,companion=0.898)
        self.assertEqual(self.service.inspect(**args)["outcome_missing"],[])
        self.assertIsNone(self.replay.export(self.id)["bars"]["2026-11-13"][1])

    def test_real_saved_rows_match_original_historical_folds(self):
        for topic in TOPICS:
            args = self.args(topic,"2026-11-03")
            with self.assertRaisesRegex(ValueError,"已错过"):
                self.service.freeze(**args)
            history = self.service.freeze(**args,historical=True)
            original = self.replay.run(self.id,topic)
            expected = next(f for f in original["folds"] if f["day"]=="2026-11-03")
            self.assertEqual(history["kind"],"historical_replay")
            self.assertEqual(history["predictions"],expected["predictions"])
            self.assertAlmostEqual(self.service.settle(**args)["actual"],6.585444930323425)
