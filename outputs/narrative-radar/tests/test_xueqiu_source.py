import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.adapters.xueqiu_source import load_settings, normalize_post, page_post, NoRedirect, XueqiuClient
from xueqiu_cli import run_probe, unwrap

CAPTURE = "2026-10-13T11:30:00+08:00"


def post(post_id=11, author=22):
    return {"id": post_id, "user_id": author, "text": "<p>芯片ETF(SZ159995)</p><p>完整解释 &amp; 讨论。</p>",
            "description": "短摘要", "target": f"/{author}/{post_id}", "truncated": False,
            "created_at": 1791861001000, "like_count": 2, "reply_count": None}


def normalize(value):
    return normalize_post(value, CAPTURE, "https://xueqiu.com/statuses/user_timeline.json", "request-001", "author_timeline_page")


class XueqiuTests(unittest.TestCase):
    def test_full_text_and_timezone_and_na_counts(self):
        item = normalize(post())
        self.assertEqual(item["body"], "芯片ETF(SZ159995)\n完整解释 & 讨论。")
        self.assertEqual(item["published_at"], "2026-10-13T11:10:01.000+08:00")
        self.assertEqual(item["available_at"], CAPTURE)
        self.assertTrue(item["quote_eligible"])
        self.assertIsNone(item["replies"])

    def test_summary_is_never_promoted_to_body(self):
        value = post()
        value["text"] = ""
        item = normalize(value)
        self.assertEqual(item["body"], "")
        self.assertEqual(item["search_excerpt"], "短摘要")
        self.assertFalse(item["body_complete"])

    def test_truncation_and_unknown_flag_require_review(self):
        for flag in (True, None, "false", 0):
            value = post()
            value["truncated"] = flag
            self.assertFalse(normalize(value)["body_complete"])

    def test_unknown_year_or_seconds_not_guessed(self):
        for value in (None, "10-13 11:10", 1791861001, "1791861001000", True):
            candidate = post()
            candidate["created_at"] = value
            item = normalize(candidate)
            self.assertIsNone(item["published_at"])
            self.assertFalse(item["quote_eligible"])

    def test_future_publication_not_quote_eligible(self):
        item = normalize_post(post(), "2026-10-13T10:00:00+08:00", "https://xueqiu.com/22/11", "request-001", "public_post_page")
        self.assertTrue(item["future_publication"])
        self.assertFalse(item["quote_eligible"])

    def test_deleted_author_keeps_text_without_invented_identity(self):
        item = normalize(post(author=-1))
        self.assertTrue(item["body_complete"])
        self.assertIsNone(item["author_hash"])
        self.assertIsNone(item["url"])
        self.assertFalse(item["quote_eligible"])

    def test_wrong_detail_id_and_mismatched_link_rejected(self):
        with self.assertRaises(ValueError):
            normalize_post(post(), CAPTURE, "https://api.xueqiu.com/statuses/show.json?id=12", "request-001", "post_detail", "12")
        value = post()
        value["target"] = "/22/99"
        self.assertIsNone(normalize(value)["url"])

    def test_http200_page_requires_matching_embedded_post(self):
        with self.assertRaises(ValueError):
            page_post("<html>请登录</html>", "11")
        with self.assertRaises(ValueError):
            page_post("window.SNOWMAN_STATUS = " + json.dumps(post()) + ";", "99")
        self.assertEqual(page_post("window.SNOWMAN_STATUS = " + json.dumps(post()) + ";", "11")["id"], 11)

    def test_private_or_script_content_not_accepted(self):
        value = post()
        value["text"] += "<script>secret = 1</script>"
        value["is_private"] = True
        item = normalize(value)
        self.assertNotIn("secret", item["body"])
        self.assertFalse(item["body_complete"])

    def test_invalid_cookie_header_rejected_and_no_automatic_redirect(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps({"xueqiu": {"cookie": "token=abc\nInjected: value"}}), encoding="utf-8")
            with patch.dict("os.environ", {}, clear=True), self.assertRaises(ValueError):
                load_settings(path)
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.example"))

    def test_denied_host_is_not_requested_again(self):
        with tempfile.TemporaryDirectory() as directory:
            client = XueqiuClient("private-cookie", Path(directory) / "raw")
            client.denied_hosts.add("xueqiu.com")
            with patch.object(client.opener, "open") as opener:
                data, record = client.author_page("22")
            opener.assert_not_called()
            self.assertIsNone(data)
            self.assertEqual(record["status"], "skipped_host_denied")
            self.assertNotIn("private-cookie", json.dumps(record))

    def test_missing_page_list_is_not_empty_coverage(self):
        with self.assertRaises(ValueError):
            unwrap({"message": "login required"}, "list")
        self.assertEqual(unwrap({"list": []}, "list"), [])

    def test_deleted_author_does_not_abort_remaining_posts(self):
        class FakeClient:
            def __init__(self, *args, **kwargs):
                self.requests = []

            def request(self, data):
                rec = {"request_id": "request-" + str(len(self.requests) + 1), "status": "ok", "captured_at": CAPTURE,
                       "url": "https://xueqiu.com/statuses/user_timeline.json"}
                self.requests.append(rec)
                return data, rec

            def symbol_page(self):
                return self.request({"list": [post(11, -1), post(12, 22), post(13, 33)]})

            def author_page(self, author):
                return self.request({"statuses": []})

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("xueqiu_cli.ROOT", root), patch("xueqiu_cli.XueqiuClient", FakeClient), patch("builtins.print"):
                run_probe("private-cookie", [], 35)
            folder = next((root / "data" / "acquisition").iterdir())
            report = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(report["records"], 3)
            self.assertEqual(len(report["selected_author_hashes"]), 2)
            self.assertEqual(report["rejected"], [])
            self.assertNotIn("private-cookie", (folder / "manifest.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
