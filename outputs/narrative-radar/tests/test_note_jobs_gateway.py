"""Durable request HTTP/restart checks, fully isolated and mocked providers."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from radar_server import create_radar

ROOT = Path(__file__).resolve().parents[1]


class NoteJobsGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.private = Path(self.tmp.name)
        self.paths = (self.private / "catalog.sqlite", ROOT / "data/text/documents.jsonl",
                      ROOT / "config/retrieval_scope.json", ROOT / "data/retrieval/knowledge.sqlite")
        self.instances = []
        self.start_server()
        self.note = self.post("/api/notes/create", {"kind": "idea", "text": "AI可能改变岗位需求。", "comment": "隔离夹具",
            "selection": None, "source_start": None, "source_end": None, "playback_seconds": None})["note"]

    def start_server(self):
        self.server = create_radar(ROOT, paths=self.paths, subscription_path=self.private / "feeds.sqlite")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.instances.append((self.server, self.thread))
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        for server, thread in self.instances:
            server.shutdown()
            server.server_close()
            thread.join()
        self.tmp.cleanup()

    def post(self, path, args, headers=None):
        actual = {"Content-Type": "application/json", "Origin": self.origin,
                  "X-Narrative-CSRF": self.server.review_token}
        actual.update(headers or {})
        with urlopen(Request(self.origin + path, data=json.dumps(args, ensure_ascii=False).encode("utf8"), headers=actual), timeout=6) as response:
            return json.loads(response.read())

    def answer(self, note):
        return {"note_id": note["id"], "note_hash": note["note_hash"], "candidates": [], "limitations": ["开发夹具，无真实经济判断"]}

    def settled(self, job_id):
        for _ in range(100):
            result = self.post("/api/notes/job", {"job_id": job_id})
            if result["status"] != "running":
                return result
            time.sleep(.01)
        self.fail("Fixture worker did not settle")

    def run_result(self, note):
        return Path("mock-note-" + uuid4().hex[:12]), {"runtime_process_reaped": True}, self.answer(note)

    def test_refresh_restart_and_duplicate_request_restore_same_saved_result(self):
        args = {"note_id": self.note["id"], "request_id": "request-stable-1"}
        with patch("harness.run_note.run", side_effect=self.run_result) as model:
            first = self.post("/api/notes/extract", args)
            done = self.settled(first["job_id"])
            self.assertEqual(done["status"], "completed")
            self.assertEqual(self.post("/api/notes/extract", args)["job_id"], first["job_id"])
            self.start_server()
            restored = self.post("/api/notes/get", {"id": self.note["id"]})
            self.assertEqual(restored["latest_job"]["extraction_id"], done["extraction_id"])
            self.assertEqual(self.post("/api/notes/job", args)["job_id"], first["job_id"])
            self.assertEqual(self.post("/api/notes/extract", {"note_id": self.note["id"]})["job_id"], first["job_id"])
            with urlopen(self.origin + "/api/notes/list", timeout=6) as response:
                listing = json.loads(response.read())
            self.assertEqual(listing["items"][0]["latest_job"]["status"], "completed")
            model.assert_called_once()

    def test_restart_while_old_coordinator_is_live_is_uncertain_and_never_resubmits(self):
        started, release = threading.Event(), threading.Event()
        original = self.server
        def delayed(note):
            started.set()
            release.wait(8)
            return self.run_result(note)
        with patch("harness.run_note.run", side_effect=delayed) as model:
            try:
                args = {"note_id": self.note["id"], "request_id": "request-stable-1"}
                first = self.post("/api/notes/extract", args)
                self.assertTrue(started.wait(2))
                self.assertEqual(self.post("/api/notes/extract", args)["job_id"], first["job_id"])
                self.start_server()  # same OS PID, different owner; no false death
                self.assertEqual(self.post("/api/notes/job", args)["status"], "uncertain")
                self.assertEqual(self.post("/api/notes/extract", args)["status"], "uncertain")
                with self.assertRaises(HTTPError):
                    self.post("/api/notes/extract", {**args, "request_id": "request-second-2"})
                model.assert_called_once()
            finally:
                release.set()
                for _ in range(100):
                    if not original.research_lock.locked():
                        break
                    time.sleep(.01)
            self.assertEqual(self.post("/api/notes/job", args)["status"], "completed")
            model.assert_called_once()

    def test_saved_extraction_is_reconciled_if_terminal_receipt_was_not_written(self):
        receipt = self.server.note_jobs.start(self.note["id"], "request-stable-1")["job"]
        self.server.note_jobs.bind_run(receipt["job_id"], "mock-saved-run", True)
        saved = self.server.narrative_notes.add_extraction(self.note["id"], self.answer(self.note), "mock-saved-run")["extraction"]
        with patch("harness.run_note.run") as model:
            self.start_server()
            result = self.post("/api/notes/job", {"note_id": self.note["id"]})
            self.assertEqual(result["extraction_id"], saved["id"])
            self.assertTrue(result["recovered_saved_extraction"])
            self.assertEqual(self.post("/api/notes/extract", {"note_id": self.note["id"], "request_id": "request-stable-1"})["status"], "completed")
            model.assert_not_called()

    def test_explicit_new_request_after_known_clean_failure_calls_once_per_request(self):
        args = {"note_id": self.note["id"], "request_id": "request-first-1"}
        with patch("harness.run_note.run", return_value=(Path("mock-failure"), {"error": {"type": "ValueError"}, "runtime_process_reaped": True}, None)) as failed:
            first = self.post("/api/notes/extract", args)
            self.assertEqual(self.settled(first["job_id"])["status"], "failed")
            self.assertEqual(self.post("/api/notes/extract", args)["job_id"], first["job_id"])
            failed.assert_called_once()
        with patch("harness.run_note.run", side_effect=self.run_result) as second:
            following = self.post("/api/notes/extract", {**args, "request_id": "request-second-2"})
            self.assertNotEqual(following["job_id"], first["job_id"])
            self.assertEqual(self.settled(following["job_id"])["status"], "completed")
            second.assert_called_once()

    def test_strict_fields_and_origin_csrf_guards_do_not_call_provider(self):
        args = {"note_id": self.note["id"], "request_id": "request-first-1"}
        with patch("harness.run_note.run") as model:
            for bad in ({**args, "retry": True}, {**args, "request_id": None}, {**args, "request_id": "short"}, {**args, "note_hash": self.note["note_hash"]}):
                with self.assertRaises(HTTPError):
                    self.post("/api/notes/extract", bad)
            for headers in ({"X-Narrative-CSRF": "bad"}, {"Origin": "https://example.org"}, {"Host": "example.org"}):
                with self.assertRaises(HTTPError) as raised:
                    self.post("/api/notes/extract", args, headers)
                self.assertEqual(raised.exception.code, 403)
            with self.assertRaises(HTTPError):
                self.post("/api/notes/job", {**args, "job_id": "note-job-" + "a" * 24})
            self.assertEqual(self.post("/api/notes/job", args)["status"], "not_started")
            model.assert_not_called()


if __name__ == "__main__":
    unittest.main()
