"""OpenCLI 2.0.3 response fixtures. No CLI process or browser runs."""
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from backend.adapters import opencli_sources as cli
from radar_server import create_radar


PLATFORMS = ("weixin_opencli", "weibo_opencli", "xiaohongshu_opencli", "xueqiu_opencli",
             "twitter_opencli", "zhihu_opencli", "zsxq_opencli")
AT = datetime(2026, 11, 30, 14, 0, tzinfo=cli.CN)
WX_URL = "https://mp.weixin.qq.com/s/offlineArticle"


def envelope(data=None, *, error=None, code=0):
    value = {"ok": False, "error": error} if error else {"ok": True, "data": data}
    return subprocess.CompletedProcess([], code, json.dumps(value, ensure_ascii=False).encode(), b"")


def markdown_reply(command, *, title="芯片报道", published="发布于 2026-11-30 10:15", body="芯片行业正文。"):
    path = Path(command[command.index("--output") + 1]) / title / (title + ".md")
    path.parent.mkdir()
    path.write_bytes(f"# {title}\n> 来源: 示例作者\n\n---\n\n{body}".encode())
    return envelope([{"title": title, "author": "示例作者", "publish_time": published,
                      "status": "success", "saved": str(path)}])


class OpenCLIAdapterTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.original_resolve = cli.resolve_opencli_command
        resolve = patch.object(cli, "resolve_opencli_command", return_value=["mock-opencli"])
        self.resolve = resolve.start()
        self.addCleanup(resolve.stop)
        no_process = patch.object(cli.subprocess, "Popen", side_effect=AssertionError("No subprocess allowed"))
        no_process.start()
        self.addCleanup(no_process.stop)

    def collect(self, platform, replies, queries=("芯片",), **kwargs):
        calls = []
        scripted = iter(replies)

        def runner(command, *, timeout, cwd):
            self.assertEqual(command[:2], ["mock-opencli", platform.removesuffix("_opencli")])
            self.assertEqual(command[-2:], ["-f", "json"])
            self.assertEqual(timeout, 30)
            self.assertEqual(cwd, self.path)
            calls.append(command[2:-2])
            reply = next(scripted)
            return reply(command) if callable(reply) else reply

        result = cli.collect_platform(platform, queries, self.path, runner=runner, clock=lambda: AT, **kwargs)
        self.assertIsNone(next(scripted, None), "All mocked commands must be consumed")
        return result, calls

    def test_platform_metadata_and_schema(self):
        self.assertEqual(tuple(cli.OPENCLI_PLATFORMS), PLATFORMS)
        for key, platform in zip(PLATFORMS, ("wechat", "weibo", "xiaohongshu", "xueqiu", "x", "zhihu", "zsxq")):
            row = cli.OPENCLI_PLATFORMS[key]
            self.assertEqual((row["id"], row["platform"]), (key, platform))
            self.assertIn("（OpenCLI）", row["label"])
            self.assertTrue(row["supports_public_source"] and row["supports_daily_channel"])
            self.assertEqual(row["supports_forecast"], platform in {"wechat", "xueqiu", "zhihu"})
            self.assertEqual(set(row), {"id", "label", "platform", "parameter_label", "parameter_placeholder",
                                        "default_parameter", "note", "supports_daily_channel",
                                        "supports_public_source", "supports_forecast"})
        self.assertEqual(len(cli.ERROR_CODES), 12)

    def test_local_command_resolution_and_safe_status(self):
        entry = self.path / "node_modules/@jackwener/opencli/dist/src/main.js"
        entry.parent.mkdir(parents=True)
        entry.touch()
        node = self.path / "node.exe"
        node.touch()
        if cli.os.name == "nt":
            with patch.object(cli.shutil, "which", side_effect={"opencli.cmd": str(self.path / "opencli.cmd")}.get):
                self.assertEqual(self.original_resolve(), [str(node), str(entry)])
        else:
            with patch.object(cli.shutil, "which", return_value="/usr/bin/opencli"):
                self.assertEqual(self.original_resolve(), ["/usr/bin/opencli"])
        with patch.object(cli.shutil, "which", return_value="unsafe.bat"):
            self.assertIsNone(self.original_resolve())
        self.resolve.return_value = [str(node), str(entry)]
        status = cli.opencli_local_status()
        self.assertEqual((status["command_mode"], status["browser_checked"], status["external_requests"]), ("node_entry", False, 0))
        self.assertNotIn(str(self.path), str(status))
        self.resolve.return_value = None
        self.assertFalse(cli.opencli_local_status()["available"])

    def test_doctor_uses_builtin_json_and_only_projects_connection_flags(self):
        data = {"cliVersion": "2.0.3", "daemonRunning": True, "extensionConnected": True,
                "connectivity": {"ok": True}, "profiles": [{"path": str(self.path), "cookie": "private-fixture"}],
                "adapterShadows": ["private-fixture"]}
        runner = Mock(return_value=envelope(data))
        result = cli.opencli_doctor(runner)
        runner.assert_called_once_with(["mock-opencli", "doctor"], timeout=15, cwd=None)
        self.assertEqual(set(result), {"status", "cli_version", "daemon_running", "extension_connected",
                                       "connectivity_ok", "checked_at", "error_code", "message"})
        self.assertEqual((result["status"], result["cli_version"], result["error_code"]), ("ok", "2.0.3", None))
        self.assertNotIn("private-fixture", str(result))
        for field in ("daemonRunning", "extensionConnected", "connectivity"):
            runner.return_value = envelope({**data, field: {"ok": False} if field == "connectivity" else False})
            self.assertEqual(cli.opencli_doctor(runner)["error_code"], "opencli_browser_unavailable")
        runner.return_value = envelope(error={"code": "BROWSER_CONNECT", "message": "private-fixture"}, code=1)
        self.assertEqual(cli.opencli_doctor(runner)["status"], "opencli_browser_unavailable")
        runner.side_effect = subprocess.TimeoutExpired("doctor", 15)
        self.assertEqual(cli.opencli_doctor(runner)["error_code"], "timeout")
        self.resolve.return_value = None
        runner.reset_mock()
        self.assertEqual(cli.opencli_doctor(runner)["status"], "opencli_unavailable")
        runner.assert_not_called()

    def test_publication_times(self):
        for value in ("2026-11-30T02:15:00Z", "2026-11-30T10:15:00+0800", "2026-11-30T10:15:00+08:00",
                      "Mon Nov 30 02:15:00 +0000 2026", "2026-11-30 10:15:00", "发布于 2026年11月30日 10:15",
                      "发表于 2026-11-30 10:15"):
            with self.subTest(value=value):
                result = cli.parse_beijing_time(value)
                self.assertEqual(result["published_at"], "2026-11-30T10:15:00+08:00")
                self.assertEqual(result["publication_precision"], "exact_datetime")
        for value in ("2026-11-30", "2026/11/30", "2026年11月30日"):
            self.assertEqual(cli.parse_beijing_time(value), {"published_at": None, "published_date": "2026-11-30",
                "publication_precision": "day", "publication_basis": "opencli_date_only_no_midnight_backfill"})
        for value in ("编辑于 2026-11-30 10:15", "2小时前", "昨天", "刚刚", "今天 10:20", "11-30", "", "2026-02-30"):
            result = cli.parse_beijing_time(value)
            self.assertIsNone(result["published_at"])
            self.assertIsNone(result["published_date"])
            self.assertEqual(result["publication_precision"], "relative_or_unknown")

    def test_non_ascii_digits_in_date_symbol_and_version_are_rejected(self):
        for value in ("２０２６-１１-３０", "2026年11月30日 １２:１５", "Mon Nov 30 ０２:15:00 +0000 2026"):
            with self.subTest(value=value):
                result = cli.parse_beijing_time(value)
                self.assertIsNone(result["published_at"])
                self.assertIsNone(result["published_date"])
                self.assertEqual(result["publication_precision"], "relative_or_unknown")
        self.assertIsNone(cli.normalize_symbol("１５９９９５.SZ"))
        self.assertIsNone(cli.normalize_symbol("SZ１５９９９５"))
        runner = Mock(return_value=envelope({"cliVersion": "２.0.3", "daemonRunning": True,
                                            "extensionConnected": True, "connectivity": {"ok": True}}))
        self.assertIsNone(cli.opencli_doctor(runner)["cli_version"])

    def test_weixin_search_download_and_raw_provenance(self):
        result, calls = self.collect("weixin_opencli", [envelope([{"rank": 1, "title": "索引",
            "summary": "摘要", "url": WX_URL + "?signature=private"}]), markdown_reply])
        self.assertEqual(calls[0], ["search", "芯片", "--limit", "5", "--page", "1"])
        self.assertEqual(calls[1][:3], ["download", "--url", WX_URL])
        self.assertEqual(calls[1][-4:], ["--download-images", "false", "--verification-timeout", "0"])
        row = result["records"][0]
        self.assertEqual((row["url"], row["body"], row["search_excerpt"]), (WX_URL, "芯片行业正文。", "摘要"))
        self.assertEqual(row["captured_at"], AT.isoformat())
        self.assertEqual(row["raw_sha256"], row["markdown_sha256"])
        self.assertEqual(row["body_hash"], sha256(row["body"].encode()).hexdigest())
        self.assertTrue(row["quote_eligible"])
        self.assertFalse(row["body_complete"] or row["metric_eligible"] or row["research_denominator_eligible"])
        proof = result["requests"][1]
        for file_key, hash_key in (("markdown_file", "markdown_sha256"), ("private_response_file", "response_sha256")):
            name = proof[file_key]
            self.assertRegex(name, r"^raw/[A-Za-z0-9_.-]{1,80}\.(json|md)$")
            self.assertEqual(sha256((self.path / name).read_bytes()).hexdigest(), proof[hash_key])

    def test_weixin_crlf_markdown_normalizes_body_and_preserves_original(self):
        original = "# 芯片报道\r\n\r\n---\r\n\r\n第一段\r\n第二段\r第三段".encode("utf8")
        replies = []

        def download(command):
            path = Path(command[command.index("--output") + 1]) / "article.md"
            path.write_bytes(original)
            reply = envelope([{"title": "芯片报道", "status": "success", "saved": str(path)}])
            replies.append(reply)
            return reply

        result, _ = self.collect("weixin_opencli", [download], queries=[], explicit_urls=[WX_URL])
        row, = result["records"]
        proof, = result["requests"]
        self.assertEqual(row["body"], "第一段\n第二段\n第三段")
        self.assertEqual(row["body_hash"], sha256(row["body"].encode()).hexdigest())
        self.assertEqual((self.path / proof["markdown_file"]).read_bytes(), original)
        self.assertEqual(proof["markdown_sha256"], sha256(original).hexdigest())
        self.assertEqual(row["raw_sha256"], proof["markdown_sha256"])
        self.assertEqual((self.path / proof["private_response_file"]).read_bytes(), replies[0].stdout)
        self.assertEqual(proof["response_sha256"], sha256(replies[0].stdout).hexdigest())

    def test_weixin_exit_zero_captcha_stops_remaining_items_and_queries(self):
        hits = [{"title": str(n), "url": WX_URL + str(n)} for n in range(3)]
        captcha = envelope([{"title": "Error", "author": "-", "publish_time": "-", "size": "-", "saved": "-",
                             "status": "failed — WeChat verification did not clear within 0s"}])
        result, calls = self.collect("weixin_opencli", [envelope(hits), captcha], queries=("芯片", "就业"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["requests"][-1]["status"], "access_denied")
        self.assertEqual(result["records"][0]["body"], "")
        self.assertEqual(sum(r["status"] == "skipped_after_previous_refusal" for r in result["sources"]), 3)
        result, calls = self.collect("weixin_opencli", [markdown_reply], queries=[], explicit_urls=[WX_URL])
        self.assertEqual([call[0] for call in calls], ["download"])
        self.assertEqual(result["records"][0]["publication_precision"], "exact_datetime")

    def test_weixin_null_byte_saved_path_returns_schema_error(self):
        reply = envelope([{"title": "t", "status": "success", "saved": "art\x00.md"}])
        result, _ = self.collect("weixin_opencli", [reply], queries=[], explicit_urls=[WX_URL])
        self.assertEqual(result["sources"][0]["status"], "schema_error")
        self.assertEqual(result["requests"][0]["status"], "schema_error")
        self.assertEqual(result["records"], [])

    def test_weixin_saved_path_filesystem_errors_return_schema_error(self):
        title = "Unreadable article"
        for method, error in (("resolve", ValueError), ("is_file", OSError), ("open", PermissionError)):
            with self.subTest(method=method):
                original = getattr(Path, method)

                def fail_on_article(path, *args, **kwargs):
                    if path.name == title + ".md" and (method != "open" or args == ("rb",)):
                        raise error("fixture path failure")
                    return original(path, *args, **kwargs)

                with patch.object(Path, method, autospec=True, side_effect=fail_on_article):
                    result, _ = self.collect("weixin_opencli", [lambda cmd: markdown_reply(cmd, title=title)],
                                             queries=[], explicit_urls=[WX_URL])
                self.assertEqual(result["sources"][0]["status"], "schema_error")
                self.assertEqual(result["requests"][0]["status"], "schema_error")
                self.assertEqual(result["records"], [])

    def test_xiaohongshu_key_value_detail_and_public_url(self):
        public_url = "https://www.xiaohongshu.com/explore/674acbd11234567890123456"
        signed_url = public_url + "?xsec_token=fixture&xsec_source=pc_search"
        fields = [{"field": k, "value": v} for k, v in
                  {"title": "芯片配置", "author": "用户", "content": "笔记正文", "likes": "1.2万", "comments": "0"}.items()]
        result, calls = self.collect("xiaohongshu_opencli", [
            envelope([{"rank": 1, "title": "芯片", "author": "用户", "published_at": "2026-11-30", "url": signed_url}]),
            envelope(fields)], target_day="2026-11-30")
        self.assertEqual(calls, [["search", "芯片", "--limit", "8", "--publish-time", "day"], ["note", signed_url]])
        row = result["records"][0]
        self.assertEqual((row["url"], row["body"], row["published_at"], row["published_date"]),
                         (public_url, "笔记正文", None, "2026-11-30"))
        self.assertEqual(row["engagement"], {"comments": 0, "likes": None, "reposts": None, "views": None})

    def test_xueqiu_symbol_and_hot_list(self):
        post = {"author": "用户", "text": "芯片讨论正文", "likes": 20, "replies": 0, "retweets": "100+",
                "created_at": "2026-11-30 10:15:00", "url": "https://xueqiu.com/12/34"}
        for symbol, expected, queries in (("159995.SZ", "SZ159995", ("芯片",)),
                                          (None, "SH512480", ("512480.SH",)), (None, None, ("芯片", "就业"))):
            result, calls = self.collect("xueqiu_opencli", [envelope([post])], queries=queries, symbol=symbol)
            self.assertEqual(calls, [["comments", expected, "--limit", "15"]] if expected else [["hot", "--limit", "15"]])
            self.assertEqual(result["records"][0]["engagement"], {"comments": 0, "likes": 20, "reposts": None, "views": None})

    def test_twitter_rfc_2822_article_thread_and_login_wall(self):
        first = {"id": "123", "author": "person", "text": "AI", "created_at": "Mon Nov 30 02:15:00 +0000 2026",
                 "url": "https://x.com/person/status/123", "article": {"title": "AI research"}}
        second = {**first, "id": "456", "url": "https://x.com/person/status/456", "article": None, "is_thread": True}
        result, calls = self.collect("twitter_opencli", [envelope([first, second]), envelope([{"content": "Long text"}]),
            envelope([{**second, "text": "Thread root"}]), envelope(error={"code": "LOGIN_WALL"}, code=1)],
            queries=("AI", "chip"))
        self.assertEqual(calls, [["search", "AI", "--limit", "10", "--product", "live"], ["article", "123"],
                                 ["thread", "456", "--limit", "20"], ["search", "chip", "--limit", "10", "--product", "live"]])
        self.assertEqual(result["records"][0]["published_at"], "2026-11-30T10:15:00+08:00")
        self.assertEqual([row["body"] for row in result["records"]], ["Long text", "Thread root"])
        self.assertEqual(result["sources"][-1]["status"], "auth_required")

    def test_zhihu_answer_seconds_and_column_edit_time(self):
        answer = "https://www.zhihu.com/question/123/answer/456"
        column = "https://zhuanlan.zhihu.com/p/789"
        result, calls = self.collect("zhihu_opencli", [envelope([{"type": "answer", "votes": "12", "url": answer},
            {"type": "article", "url": column}]), envelope([{"id": "456", "content": "回答正文", "comments": 1,
                "created_at": int(AT.timestamp()) - 7200, "updated_at": int(AT.timestamp()) - 3600}]),
            lambda cmd: markdown_reply(cmd, published="编辑于 2026-11-30 10:15")])
        self.assertEqual(calls[0], ["search", "芯片", "--limit", "8", "--type", "all"])
        self.assertEqual(calls[1], ["answer-detail", answer])
        self.assertEqual(calls[2][:3], ["download", "--url", column])
        self.assertEqual(calls[2][-2:], ["--download-images", "false"])
        rows = result["records"]
        self.assertEqual(rows[0]["published_at"], "2026-11-30T12:00:00+08:00")
        self.assertIsNone(rows[1]["published_at"])
        self.assertEqual(rows[1]["edited_at"], "2026-11-30T10:15:00+08:00")

    def test_weibo_comments_and_zsxq_topic(self):
        rows = [{"id": f"Mid{i}", "title": f"微博预览{i}", "url": f"https://weibo.com/123/Mid{i}"} for i in range(1, 4)]
        comments = envelope([{"rank": 1, "author": "用户", "text": "评论", "likes": 0, "replies": 0, "time": "刚刚"}])
        result, calls = self.collect("weibo_opencli", [envelope(rows), comments, comments])
        self.assertEqual(calls, [["search", "芯片", "--limit", "8"],
                                 ["comments", "Mid1", "--limit", "10"], ["comments", "Mid2", "--limit", "10"]])
        self.assertEqual(len(result["records"]), 5)
        bodies = [row for row in result["records"] if row["body"]]
        self.assertEqual([row["body"] for row in bodies], ["评论", "评论"])
        self.assertTrue(all(row["source_kind"] == "opencli_weibo_comment_text" and not row["quote_eligible"] for row in bodies))
        topic = {"topic_id": "321", "group": "读书", "title": "显示标题", "time": "2026-11-30T10:15:00+0800",
                 "url": "https://wx.zsxq.com/dweb2/index/topic_detail/321", "comments": 1, "likes": 2}
        result, calls = self.collect("zsxq_opencli", [envelope([topic]), envelope([{**topic, "content": "话题正文",
            "comment_preview": "评论预览"}])], group_id="123")
        self.assertEqual(calls, [["search", "芯片", "--limit", "10", "--group_id", "123"],
                                 ["topic", "321", "--group_id", "123", "--comment_limit", "10"]])
        self.assertEqual(result["records"][0]["body"], "话题正文")

    def test_bounds_and_argument_safety(self):
        with patch.object(cli.subprocess, "run") as run:
            cli._run(["mock-opencli", "doctor"], timeout=15, cwd=self.path)
            self.assertIs(run.call_args.kwargs["shell"], False)
            self.assertTrue(run.call_args.kwargs["capture_output"])
        for queries in (["芯片\n"], ["--help"], ["https://example.org"], ["\x7f"]):
            with self.assertRaises(ValueError):
                self.collect("weixin_opencli", [], queries=queries)
        result, _ = self.collect("weixin_opencli", [subprocess.CompletedProcess([], 0, b"x" * (cli.MAX_OUTPUT_BYTES + 1), b"")])
        self.assertEqual(result["sources"][0]["status"], "response_too_large")
        result, _ = self.collect("weixin_opencli", [lambda cmd: markdown_reply(cmd, body="x" * cli.MAX_OUTPUT_BYTES)],
                                 queries=[], explicit_urls=[WX_URL])
        self.assertEqual(result["sources"][0]["status"], "response_too_large")
        self.assertFalse(result["records"])

    def test_zsxq_non_ascii_group_id_is_rejected_before_runner(self):
        for group_id in ("１２３", "١٢٣", "佟佗伲"):
            with self.subTest(group_id=group_id):
                with self.assertRaisesRegex(ValueError, "知识星球编号无效"):
                    self.collect("zsxq_opencli", [], group_id=group_id)
                parameter = f"{group_id}:芯片"
                self.assertEqual(cli.platform_parameter("zsxq_opencli", parameter), (parameter, None))
        self.assertEqual(cli.platform_parameter("zsxq_opencli", "123:芯片"), ("芯片", "123"))


class OpenCLIOwnerRoutesTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        saved = root / ".private-social/daily-development-20261014-v01"
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        private = Path(temporary.name)
        paths = (private / "catalog.sqlite", saved / "documents.jsonl", saved / "scope.json", saved / "knowledge.sqlite")
        self.server = create_radar(root, paths=paths, subscription_path=private / "feeds.sqlite", startup_jobs=False)
        self.addCleanup(self.server.server_close)
        self.host = f"127.0.0.1:{self.server.server_port}"

    def request(self, path, value=None, *, host=None, origin=None, csrf=True):
        body = b"" if value is None else json.dumps(value).encode()
        headers = [f"{'GET' if value is None else 'POST'} {path} HTTP/1.1", f"Host: {host or self.host}",
                   f"Origin: {origin or 'http://' + self.host}", "Content-Type: application/json", f"Content-Length: {len(body)}"]
        if csrf:
            headers.append("X-Narrative-CSRF: " + self.server.review_token)
        handler = self.server.RequestHandlerClass.__new__(self.server.RequestHandlerClass)
        handler.server, handler.client_address, handler.connection = self.server, ("127.0.0.1", 0), Mock()
        handler.rfile = BytesIO(("\r\n".join(headers) + "\r\n\r\n").encode() + body)
        handler.wfile = BytesIO()
        handler.handle_one_request()
        head, payload = handler.wfile.getvalue().split(b"\r\n\r\n", 1)
        return int(head.split()[1]), json.loads(payload)

    def test_status_has_loopback_gate_and_uses_only_local_lookup(self):
        with (patch.object(cli, "resolve_opencli_command", return_value=["node", "private-path"]) as resolve,
              patch.object(cli.subprocess, "run", side_effect=AssertionError("Subprocess from status")),
              patch("socket.getaddrinfo", side_effect=AssertionError("DNS from status"))):
            self.assertEqual(self.request("/api/opencli/status", host="example.invalid")[0], 403)
            resolve.assert_not_called()
            status, payload = self.request("/api/opencli/status")
            self.assertEqual(status, 200)
            resolve.assert_called_once_with()
            self.assertTrue(payload["available"])
            self.assertNotIn("private-path", str(payload))
            self.assertEqual(payload["external_requests"], 0)

    def test_doctor_requires_host_origin_csrf_and_empty_object(self):
        with patch("radar_server.opencli_doctor", return_value={"status": "ok"}) as doctor:
            for kwargs in ({"host": "example.invalid"}, {"origin": "https://example.invalid"}, {"csrf": False}):
                self.assertEqual(self.request("/api/opencli/doctor", {}, **kwargs)[0], 403)
            self.assertEqual(self.request("/api/opencli/doctor", {"force": True})[0], 400)
            self.assertEqual(self.request("/api/opencli/doctor", [])[0], 400)
            doctor.assert_not_called()
            self.assertEqual(self.request("/api/opencli/doctor", {}), (200, {"status": "ok"}))
            doctor.assert_called_once_with()

    def test_isolated_radar_agent_opencli_never_invokes_collector(self):
        with patch.object(self.server.agent_actions, "opencli_collector") as collect:
            code, body = self.request("/api/agent/act", {"request_id": "isolated-opencli-test", "message": "/wx 半导体", "context": {}})
            self.assertEqual((code, body["status"]), (200, "disabled"))
            collect.assert_not_called()
