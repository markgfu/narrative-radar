"""Isolated durable-note receipts; no provider, network, or formal-data writes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from backend.product.narrative_notes import NarrativeNotes
from backend.product.note_jobs import NoteJobs


NOW = "2026-10-18T01:00:00+08:00"


class NoteJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.notes = NarrativeNotes(self.root, lambda _: None, None, clock=lambda: NOW)
        self.note = self.make_note()
        self.jobs = self.make_jobs()

    def tearDown(self):
        self.tmp.cleanup()

    def make_note(self, text="用户构想：AI可能改变岗位需求。"):
        return self.notes.create("idea", text, "", None, None, None, None)["note"]

    def make_jobs(self, owner="owner-first", checker=None):
        return NoteJobs(self.root, self.notes, clock=lambda: NOW, owner_id=owner,
                        runtime_pid=123456, checker=checker or (lambda pid: {"pid": pid, "status": "alive", "proof": "test_alive", "checked_at": NOW}))

    def start(self, request="request-first", note=None):
        return self.jobs.start((note or self.note)["id"], request)

    def save_result(self, job, reaped=True):
        self.jobs.bind_run(job["job_id"], "run-fixture-1", reaped)
        return self.notes.add_extraction(self.note["id"], {"note_id": self.note["id"],
            "note_hash": self.note["note_hash"], "candidates": [], "limitations": ["只是开发夹具，无经济判断"]}, "run-fixture-1")["extraction"]

    def test_not_started_queries_are_read_only_and_never_infer_dispatch(self):
        got = self.jobs.get(note_id=self.note["id"], request_id="request-first")
        self.assertEqual(got["status"], "not_started")
        self.assertIsNone(got["job_id"])
        self.assertEqual(self.jobs.latest_many([self.note["id"]]), {self.note["id"]: None})
        with self.assertRaises(ValueError):
            self.jobs.get(job_id="note-job-" + "a" * 24)

    def test_same_request_reserves_once_even_concurrent_or_lost_response(self):
        with ThreadPoolExecutor(max_workers=6) as executor:
            receipts = list(executor.map(lambda _: self.start(), range(12)))
        self.assertEqual(sum(item["launch"] for item in receipts), 1)
        self.assertEqual(len({item["job"]["job_id"] for item in receipts}), 1)
        self.assertEqual(self.jobs.get(note_id=self.note["id"])["status"], "running")
        self.assertEqual(self.jobs.get(note_id=self.note["id"], request_id="request-first")["request_id"], "request-first")

    def test_new_request_does_not_bypass_running_job(self):
        self.start()
        with self.assertRaises(ValueError):
            self.start("request-second")

    def test_same_request_is_scoped_to_note(self):
        one = self.start()["job"]
        two = self.start(note=self.make_note("另一个构想。"))["job"]
        self.assertNotEqual(one["job_id"], two["job_id"])

    def test_success_requires_actual_same_note_and_run_result(self):
        job = self.start()["job"]
        with self.assertRaises(ValueError):
            self.jobs.finish(job["job_id"], extraction_id="extract-" + "a" * 24)
        saved = self.save_result(job)
        got = self.jobs.finish(job["job_id"], extraction_id=saved["id"])
        self.assertEqual(got["status"], "completed")
        self.assertEqual(got["extraction_id"], saved["id"])
        self.assertFalse(got["retry_blocked"])
        # Both stable requests and legacy clients retrieve, without new dispatch.
        self.assertFalse(self.start()["launch"])
        self.assertFalse(self.jobs.start(self.note["id"])["launch"])
        self.assertEqual(self.jobs.latest_many([self.note["id"]])[self.note["id"]]["extraction_id"], saved["id"])

    def test_new_request_is_explicit_after_certified_completion(self):
        job = self.start()["job"]
        saved = self.save_result(job)
        self.jobs.finish(job["job_id"], extraction_id=saved["id"])
        self.assertTrue(self.start("request-second")["launch"])

    def test_failure_with_cleanup_proof_allows_explicit_new_request_only(self):
        job = self.start()["job"]
        result = self.jobs.finish(job["job_id"], error_type="ValueError", runtime_process_reaped=True)
        self.assertEqual(result["status"], "failed")
        self.assertFalse(self.start()["launch"])
        self.assertTrue(self.start("request-second")["launch"])

    def test_failure_without_cleanup_proof_blocks_new_paid_request(self):
        job = self.start()["job"]
        result = self.jobs.finish(job["job_id"], error_type="TimeoutError")
        self.assertTrue(result["retry_blocked"])
        self.assertTrue(result["manual_review_required"])
        with self.assertRaises(ValueError):
            self.start("request-second")

    def test_saved_success_without_cleanup_proof_keeps_result_and_blocks_retry(self):
        job = self.start()["job"]
        saved = self.save_result(job, reaped=None)
        result = self.jobs.finish(job["job_id"], extraction_id=saved["id"])
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["retry_blocked"])
        with self.assertRaises(ValueError):
            self.start("request-second")

    def test_crash_after_saved_extraction_before_finish_recovers_actual_result(self):
        job = self.start()["job"]
        saved = self.save_result(job)
        restarted = self.make_jobs("owner-restarted")
        result = restarted.reconcile_all()
        receipt = result["items"][0]
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(receipt["extraction_id"], saved["id"])
        self.assertTrue(receipt["recovered_saved_extraction"])
        self.assertEqual(result["model_calls"], 0)
        self.assertFalse(restarted.start(self.note["id"], "request-first")["launch"])

    def test_active_owner_does_not_publish_result_before_finish(self):
        job = self.start()["job"]
        self.save_result(job)
        self.assertEqual(self.jobs.get(job_id=job["job_id"])["status"], "running")

    def test_result_commit_precedes_lost_acknowledgement_error(self):
        job = self.start()["job"]
        saved = self.save_result(job)
        result = self.jobs.finish(job["job_id"], error_type="TimeoutError")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["extraction_id"], saved["id"])
        self.assertEqual(result["completion_warning"], "TimeoutError")
        self.assertTrue(result["recovered_saved_extraction"])

    def test_dead_coordinator_is_interrupted_and_children_remain_uncertified(self):
        job = self.start()["job"]
        dead = lambda pid: {"pid": pid, "status": "dead", "proof": "test_process_not_found", "checked_at": NOW}
        restarted = self.make_jobs("owner-restarted", dead)
        result = restarted.get(job_id=job["job_id"])
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["coordinator_exit"]["pid"], 123456)
        self.assertTrue(result["retry_blocked"])
        self.assertFalse(result["model_resubmitted"])
        with self.assertRaises(ValueError):
            restarted.start(self.note["id"], "request-second")

    def test_live_reused_or_unknown_pid_is_uncertain_not_dead_or_retried(self):
        job = self.start()["job"]
        for proof in (None, {"pid": 123456, "status": "alive"},
                      {"pid": 22, "status": "dead", "proof": "wrong_pid", "checked_at": NOW},
                      {"pid": 123456, "status": "dead", "proof": "missing_clock"}):
            restarted = self.make_jobs("owner-restarted", lambda _, result=proof: result)
            got = restarted.get(job_id=job["job_id"])
            self.assertEqual(got["status"], "uncertain")
            self.assertTrue(got["retry_blocked"])
        # The still-authoritative worker can finish a receipt another instance
        # conservatively marked uncertain. The second instance cannot finish it.
        saved = self.save_result(job)
        with self.assertRaises(ValueError):
            restarted.finish(job["job_id"], extraction_id=saved["id"])
        self.assertEqual(self.jobs.finish(job["job_id"], extraction_id=saved["id"])["status"], "completed")

    def test_restart_and_poll_do_not_append_unbounded_same_uncertainty(self):
        job = self.start()["job"]
        restarted = self.make_jobs("owner-restarted")
        for _ in range(10):
            restarted.get(job_id=job["job_id"])
        with closing(sqlite3.connect(self.jobs.path)) as db, db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 2)

    def test_terminal_receipts_survive_restart_without_liveness_dependency(self):
        job = self.start()["job"]
        saved = self.save_result(job)
        self.jobs.finish(job["job_id"], extraction_id=saved["id"])
        def should_not_check(_):
            raise AssertionError("No process check needed for saved completion")
        restarted = self.make_jobs("owner-restarted", should_not_check)
        self.assertEqual(restarted.get(job_id=job["job_id"])["extraction_id"], saved["id"])

    def test_completed_receipt_never_substitutes_for_missing_saved_extraction(self):
        job = self.start()["job"]
        saved = self.save_result(job)
        self.jobs.finish(job["job_id"], extraction_id=saved["id"])
        with closing(sqlite3.connect(self.notes.path)) as db, db:
            db.execute("DROP TRIGGER extractions_no_delete")
            db.execute("DELETE FROM extractions WHERE id=?", (saved["id"],))
        with self.assertRaises(ValueError):
            self.jobs.get(job_id=job["job_id"])
        with self.assertRaises(ValueError):
            self.start()

    def test_invalid_ids_and_runtime_fields_fail_before_dispatch(self):
        for request in ("", "short", "../secret", "x" * 101, 1, None):
            if request is None:
                continue  # legacy requests are a separately bounded contract
            with self.assertRaises(ValueError):
                self.start(request)
        with self.assertRaises(ValueError):
            self.jobs.get(job_id="../secret")
        job = self.start()["job"]
        with self.assertRaises(ValueError):
            self.jobs.bind_run(job["job_id"], "..")
        with self.assertRaises(ValueError):
            self.jobs.finish(job["job_id"], error_type="raw error contains secrets")

    def test_history_is_append_only_and_hash_checked(self):
        job = self.start()["job"]
        with closing(sqlite3.connect(self.jobs.path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM events")
            db.execute("DROP TRIGGER events_no_update")
            db.execute("UPDATE events SET payload=payload||' '")
        with self.assertRaises(ValueError):
            self.jobs.get(job_id=job["job_id"])


if __name__ == "__main__":
    unittest.main()
