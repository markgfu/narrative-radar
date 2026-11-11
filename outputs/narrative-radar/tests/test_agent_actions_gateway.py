"""Same-origin agent gateway on temp stores with no remote/model calls."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from radar_server import create_radar


ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / ".private-social/daily-development-20261014-v01"
RSS = """<rss><channel><title>隔离测试信源</title><item><guid>one</guid>
<title>人工智能工作资料（合成测试）</title><description>合成正文：人工智能改变任务，净就业变化尚待核对。</description>
<pubDate>Wed, 14 Oct 2026 08:00:00 +0800</pubDate></item></channel></rss>"""


@unittest.skipUnless(all((SAVED / name).is_file() for name in ("documents.jsonl", "scope.json", "knowledge.sqlite")), "Existing development corpus required")
class AgentActionsGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        private = Path(self.tmp.name)
        paths = (private / "catalog.sqlite", SAVED / "documents.jsonl", SAVED / "scope.json", SAVED / "knowledge.sqlite")
        self.server = create_radar(ROOT, paths=paths, subscription_path=private / "subscriptions.sqlite")
        self.base = "http://127.0.0.1:" + str(self.server.server_port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.model = patch("harness.run_chat.run")
        self.remote = patch("backend.subscriptions.feeds.fetch_feed")
        self.model_mock = self.model.start()
        self.remote_mock = self.remote.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.model_mock.assert_not_called()
        self.remote_mock.assert_not_called()
        self.model.stop()
        self.remote.stop()
        self.tmp.cleanup()

    def request(self, route, fields=None, csrf=True, origin=None, host=None, content_type="application/json"):
        headers = {"Origin": self.base if origin is None else origin}
        if csrf:
            headers["X-Narrative-CSRF"] = self.server.review_token
        if host is not None:
            headers["Host"] = host
        data = None
        if fields is not None:
            headers["Content-Type"] = content_type
            data = json.dumps(fields, ensure_ascii=False).encode()
        try:
            with urlopen(Request(self.base + route, data=data, headers=headers), timeout=8) as response:
                return response.status, response.read()
        except HTTPError as error:
            try:
                return error.code, error.read()
            finally:
                error.close()

    def post(self, route, fields):
        code, raw = self.request(route, fields)
        self.assertEqual(code, 200, raw)
        return json.loads(raw)

    def fields(self, message, context=None, request_id="gateway-action-0001"):
        return {"request_id": request_id, "message": message, "context": context or {}}

    def count(self):
        with closing(sqlite3.connect(self.server.agent_actions.path)) as db:
            return db.execute("SELECT COUNT(*) FROM requests").fetchone()[0]

    def test_get_readonly_capabilities_static_assets_and_no_mutation_route(self):
        count = self.count()
        code, raw = self.request("/api/agent/capabilities")
        self.assertEqual(code, 200)
        self.assertIn("knowledge_save", [row["name"] for row in json.loads(raw)["items"]])
        self.assertEqual(self.request("/api/agent/act")[0], 404)
        code, raw = self.request("/agent-actions.js")
        self.assertEqual(code, 200)
        self.assertIn(b"tryWorkspaceAgentAction", raw)
        self.assertEqual(self.request("/backend/product/agent_actions.py")[0], 404)
        self.assertEqual(self.count(), count)
        self.assertTrue(self.server.agent_actions.path.is_relative_to(Path(self.tmp.name)))
        self.assertTrue(self.server.knowledge_base.path.is_relative_to(Path(self.tmp.name)))

    def test_host_origin_csrf_exact_fields_and_context_reject_before_executor(self):
        fields = self.fields("https://example.org/feed.xml")
        with patch.object(self.server.agent_actions.sources, "execute") as execute:
            for options in ({"csrf": False}, {"origin": "https://example.invalid"}, {"host": "example.invalid"}):
                with self.subTest(options=options):
                    self.assertEqual(self.request("/api/agent/act", fields, **options)[0], 403)
            for invalid in ({**fields, "force": True}, {"message": fields["message"], "context": {}},
                            {**fields, "context": {"headers": {"Cookie": "synthetic"}}}):
                with self.subTest(invalid=invalid):
                    self.assertEqual(self.request("/api/agent/act", invalid)[0], 400)
            self.assertEqual(self.request("/api/agent/act", fields, content_type="text/plain")[0], 400)
            execute.assert_not_called()
        self.assertEqual(self.count(), 0)

    def test_unknown_and_record_fallthrough_are_readonly_without_receipts(self):
        before = self.server.knowledge_base.state()
        for index, message in enumerate(("人工智能会替代工作吗？", "/record 我的观点")):
            result = self.post("/api/agent/act", self.fields(message, request_id="gateway-unknown-000" + str(index)))
            self.assertEqual(result, {"handled": False})
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.server.knowledge_base.state(), before)
        self.assertEqual(self.server.narrative_notes.list()["items"], [])

    def test_rss_request_once_only_and_private_address_absent_from_receipt_storage(self):
        private = "https://example.org/private/rss?token=FICTIONAL_GATEWAY_SECRET"
        args = self.fields(private)
        result = {"status": "completed", "message": "订阅已保存", "source": {"source_id": "source-synthetic"}}
        with patch.object(self.server.agent_actions.sources, "execute", return_value=result) as execute:
            first = self.post("/api/agent/act", args)
            self.assertEqual(self.post("/api/agent/act", args), first)
            execute.assert_called_once_with("subscribe_rss", {"url": private, "kind": "auto"})
            self.assertEqual(self.request("/api/agent/act", {**args, "message": "https://example.org/other.xml"})[0], 400)
        self.assertNotIn("FICTIONAL_GATEWAY_SECRET", json.dumps(first))
        with closing(sqlite3.connect(self.server.agent_actions.path)) as db:
            self.assertNotIn("FICTIONAL_GATEWAY_SECRET", "\n".join(db.iterdump()))

    def test_real_saved_subscription_version_and_duplicate_keep_reference_optout(self):
        source = self.post("/api/subscriptions/add", {"name": "合成测试信源", "kind": "blog", "url": "https://example.org/synthetic.xml", "tags": []})
        self.post("/api/subscriptions/import", {"source_id": source["source_id"], "xml": RSS})
        item = self.post("/api/subscriptions/source", {"source_id": source["source_id"]})["items"][0]
        selection = {"kind": "subscription", "id": item["item_id"], "version_id": item["version_id"]}
        saved = self.post("/api/agent/act", self.fields("把这篇收藏到知识库", {"reader_selection": selection}))
        self.assertEqual(saved["status"], "completed")
        identifier = saved["item"]["id"]
        document = self.post("/api/knowledge/document", {"id": identifier})
        self.assertEqual(document["item"]["source_selection"], selection)
        self.assertIn("合成正文：人工智能改变任务", document["item"]["body"])
        self.assertEqual(document["item"]["published_at"], "2026-10-14T08:00:00+08:00")
        self.assertNotIn("body", saved["item"])
        disabled = self.post("/api/agent/act", self.fields("这份资料不要再引用了", {"knowledge_id": identifier}, "gateway-action-0002"))
        self.assertFalse(disabled["item"]["use_agent"])
        duplicate = self.post("/api/agent/act", self.fields("把这篇收藏到知识库", {"reader_selection": selection}, "gateway-action-0003"))
        self.assertTrue(duplicate["already_saved"])
        self.assertFalse(duplicate["item"]["use_agent"])
        self.assertEqual(duplicate["state"]["count"], 1)
        self.assertEqual(duplicate["state"]["revision"], disabled["state"]["revision"])
        self.assertEqual(self.server.knowledge_base.snapshot()["items"], [])
        self.assertEqual(self.server.narrative_notes.list()["items"], [])


if __name__ == "__main__":
    unittest.main()
