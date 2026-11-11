"""HTTP routing/security for the explicitly manual baseline extension.

The service is mocked; writable application stores live in a temporary directory.
Real saved-source integrity and collector behavior are tested separately.
"""
import json
from http.client import HTTPConnection
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from radar_server import create_radar
from backend.product.ai_labor_baseline import AILaborRuntimeError

ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / ".private-social/daily-development-20261014-v01"
WATCH = "topic-1e09ffafc0fe4b71b98fda9b"
PREFIX = "/api/tracking/ai-labor/"


@unittest.skipUnless(all((SAVED / f).is_file() for f in ("documents.jsonl", "scope.json", "knowledge.sqlite")),
                     "Requires existing development snapshot")
class AILaborGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        private = Path(self.tmp.name)
        self.service = Mock()
        self.service.view.return_value = {"watch_id": WATCH, "baseline": {"domain_eligible_N": 24, "target_discussion_T": 11}}
        self.service.document.return_value = {"document": {"id": "em:123", "body_text": "已存原文"}}
        self.service.start.return_value = {"job": {"id": "job-test", "status": "running"}}
        self.service.job.return_value = {"job": {"id": "job-test", "status": "completed"}}
        paths = (private / "catalog.sqlite", SAVED / "documents.jsonl", SAVED / "scope.json", SAVED / "knowledge.sqlite")
        with patch("radar_server.AILaborBaseline", return_value=self.service):
            self.server = create_radar(ROOT, paths=paths, subscription_path=private / "subscriptions.sqlite")
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def request(self, route, fields=None, *, csrf=True, origin=None):
        headers = {"Origin": origin or self.origin}
        if csrf:
            headers["X-Narrative-CSRF"] = self.server.review_token
        if fields is not None:
            headers["Content-Type"] = "application/json"
        data = json.dumps(fields).encode() if fields is not None else None
        request = Request(self.origin + PREFIX + route, data=data, headers=headers)
        try:
            with urlopen(request, timeout=8) as response:
                return response.status, json.loads(response.read())
        except HTTPError as error:
            try:
                return error.code, json.loads(error.read())
            finally:
                error.close()

    def test_routes_dispatch_exact_fields_and_do_not_collect_on_view_or_document(self):
        code, result = self.request("view", {"id": WATCH})
        self.assertEqual(code, 200)
        self.assertEqual(result["baseline"]["domain_eligible_N"], 24)
        self.service.view.assert_called_once_with(id=WATCH)
        self.assertEqual(self.request("document", {"id": WATCH, "document_id": "em:123"})[0], 200)
        self.service.document.assert_called_once_with(id=WATCH, document_id="em:123")
        self.service.start.assert_not_called()
        self.assertEqual(self.request("daily/start", {"id": WATCH, "target_date": "2026-10-15"})[0], 200)
        self.service.start.assert_called_once_with(id=WATCH, target_date="2026-10-15")
        self.assertEqual(self.request("daily/job", {"id": WATCH, "job_id": "job-test"})[0], 200)
        self.service.job.assert_called_once_with(id=WATCH, job_id="job-test")

    def test_get_and_unknown_fields_cannot_start_or_expand_collection(self):
        self.assertEqual(self.request("daily/start")[0], 404)
        for route, fields in [
            ("view", {"id": WATCH, "refresh": True}),
            ("document", {"id": WATCH, "document_id": "em:123", "path": "config/.env"}),
            ("daily/start", {"id": WATCH, "target_date": "2026-10-15", "off_target": True}),
            ("daily/start", {"target_date": "2026-10-15"}),
            ("daily/job", {"id": WATCH, "job_id": "job-test", "retry": True}),
        ]:
            self.assertEqual(self.request(route, fields)[0], 400)
        self.assertEqual(self.service.mock_calls, [])

    def test_csrf_and_foreign_origin_reject_before_any_service_action(self):
        for route, fields in [("view", {"id": WATCH}), ("daily/start", {"id": WATCH, "target_date": "2026-10-15"})]:
            for kwargs in ({"csrf": False}, {"origin": "https://example.invalid"}):
                try:
                    code, _ = self.request(route, fields, **kwargs)
                except ConnectionError:
                    continue
                self.assertEqual(code, 403)
        self.assertEqual(self.service.mock_calls, [])

    def test_missing_runtime_is_a_visible_zero_request_configuration_error(self):
        self.service.start.side_effect = AILaborRuntimeError("正文解析组件未就绪，未占用日级采集名额。")
        code, result = self.request("daily/start", {"id": WATCH, "target_date": "2026-10-15"})
        self.assertEqual(code, 400)
        self.assertEqual(result["error_type"], "CollectionRuntimeUnavailable")
        self.assertEqual(result["network_requests"], 0)
        self.assertIs(result["daily_slot_reserved"], False)
        self.assertIn("正文解析组件未就绪", result["error"])

    def test_daily_review_routes_are_explicit_and_do_not_start_collection(self):
        review = self.service.daily_review
        review.view.return_value = {"run_id": "saved-day", "revision": 0, "can_release": False}
        review.document.return_value = {"document": {"id": "em:123", "body": "已存原文"}}
        review.save.return_value = {"revision": 1, "can_release": False}
        review.release.return_value = {"revision": 1, "released": True}
        base = {"id": WATCH, "run_id": "saved-day"}
        self.assertEqual(self.request("daily/review/view", base)[0], 200)
        review.view.assert_called_once_with(**base)
        fields = {**base, "document_id": "em:123"}
        self.assertEqual(self.request("daily/review/document", fields)[0], 200)
        review.document.assert_called_once_with(**fields)
        fields = {**fields, "review": {"membership": "unknown"}, "expected_revision": 0}
        self.assertEqual(self.request("daily/review/save", fields)[0], 200)
        review.save.assert_called_once_with(**fields)
        fields = {**base, "expected_revision": 1}
        self.assertEqual(self.request("daily/review/release", fields)[0], 200)
        review.release.assert_called_once_with(**fields)
        self.service.start.assert_not_called()

    def test_review_mutations_reject_get_foreign_origin_missing_csrf_and_extra_fields(self):
        base = {"id": WATCH, "run_id": "saved-day"}
        operations = [
            ("view", base),
            ("document", {**base, "document_id": "em:123"}),
            ("save", {**base, "document_id": "em:123", "review": {}, "expected_revision": 0}),
            ("release", {**base, "expected_revision": 0}),
        ]
        for operation, fields in operations:
            route = "daily/review/" + operation
            self.assertEqual(self.request(route)[0], 404)
            # Windows may reset a connection rejected before reading its body.
            # Either an explicit 403 or the closed transport must invoke nothing.
            for kwargs in ({"csrf": False}, {"origin": "https://example.invalid"}):
                try:
                    code, _ = self.request(route, fields, **kwargs)
                except ConnectionError:
                    continue
                self.assertEqual(code, 403)
            self.assertEqual(self.request(route, {**fields, "force": True})[0], 400)
            self.assertEqual(self.request(route, {k: v for k, v in fields.items() if k != "run_id"})[0], 400)
        self.assertEqual(self.service.mock_calls, [])

    def test_daily_review_save_has_room_for_exact_unicode_quotes_and_stays_bounded(self):
        self.service.daily_review.save.return_value = {"revision": 1}
        fields = {"id": WATCH, "run_id": "saved-day", "document_id": "em:123", "expected_revision": 0,
                  "review": {"quotes": [{"text": "原文" * 4000}]}}
        self.assertEqual(self.request("daily/review/save", fields)[0], 200)
        self.service.daily_review.save.assert_called_once_with(**fields)
        self.service.daily_review.save.reset_mock()
        # Send an oversized Content-Length without a body: rejection must occur
        # from the bound, before trying to read attacker-supplied large input.
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=8)
        try:
            connection.putrequest("POST", PREFIX + "daily/review/save")
            connection.putheader("Origin", self.origin)
            connection.putheader("X-Narrative-CSRF", self.server.review_token)
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", "800001")
            connection.endheaders()
            response = connection.getresponse()
            self.assertEqual(response.status, 400)
            response.read()
        finally:
            connection.close()
        self.service.daily_review.save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
