"""Dispatcher intent, once-only execution and choice binding with temp stubs."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from backend.adapters.opencli_sources import collect_platform
from backend.product.agent_actions import AgentActions, parse_workspace_action
from tests.test_opencli_sources import AT as OPENCLI_AT, WX_URL, envelope, markdown_reply


FEED = "https://example.org/private/rss?token=FICTIONAL_PRIVATE_FEED"


class AgentActionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sources = Mock()
        self.knowledge = Mock()
        self.sources.execute.return_value = {"status": "completed", "message": "订阅已保存", "source": {"source_id": "feed-test"}}
        self.knowledge.execute.return_value = {"status": "completed", "message": "已处理资料"}
        self.path = Path(self.tmp.name) / "actions.sqlite"
        self.agent = AgentActions(self.path, self.sources, self.knowledge)

    def tearDown(self):
        self.tmp.cleanup()

    def count(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT COUNT(*) FROM requests").fetchone()[0]

    def act(self, message=FEED, request_id="request-fixture-0001", context=None, **kwargs):
        return self.agent.act(request_id, message, {} if context is None else context, **kwargs)

    def test_opencli_intents_preserve_wechat_save_xhs_and_questions(self):
        for message in ('/wx 半导体', '/wx ' + WX_URL, '用OpenCLI搜索公众号 半导体',
                        '读取这篇公众号文章 ' + WX_URL, '获取公众号正文：' + WX_URL):
            self.assertEqual(parse_workspace_action(message)['action'], 'opencli_collect', message)
        self.assertEqual(parse_workspace_action('/opencli xueqiu 159995.SZ')['args']['query'], 'SZ159995')
        self.assertEqual(parse_workspace_action('/opencli zsxq 123:芯片')['args']['query'], '123:芯片')
        self.assertEqual(parse_workspace_action('/opencli zhihu')['action'], 'clarify')
        self.assertEqual(parse_workspace_action('/opencli unknown 芯片')['action'], 'clarify')
        self.assertEqual(parse_workspace_action(WX_URL)['action'], 'save_link')
        self.assertEqual(parse_workspace_action('把以下公众号文章收藏到知识库 ' + WX_URL)['action'], 'save_link_to_knowledge')
        self.assertEqual(parse_workspace_action('/xhs 芯片')['action'], 'xiaohongshu_collect')
        for message in ('如何用OpenCLI搜索公众号 芯片？', '用OpenCLI搜索公众号 芯片可以吗？',
                        '不要读取这篇公众号文章 ' + WX_URL, '读取这篇公众号文章到知识库 ' + WX_URL):
            self.assertNotEqual((parse_workspace_action(message) or {}).get('action'), 'opencli_collect', message)

    def test_opencli_agent_batch_is_immutable_and_reuses_receipt(self):
        runner = Mock(side_effect=lambda command, **kwargs: markdown_reply(command))
        self.agent.opencli_collector = lambda *args, **kwargs: collect_platform(
            *args, **kwargs, runner=runner, clock=lambda: OPENCLI_AT)
        with patch('backend.adapters.opencli_sources.resolve_opencli_command', return_value=['stub']):
            result = self.act('/wx ' + WX_URL + '?signature=private-fixture')
            self.assertEqual(self.act('/wx ' + WX_URL + '?signature=private-fixture'), result)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['items'][0]['excerpt'], '芯片行业正文。')
        self.assertNotIn('private-fixture', str(result))
        runner.assert_called_once()
        with closing(sqlite3.connect(self.path)) as db:
            saved, checksum = db.execute('SELECT payload,payload_hash FROM opencli_batches').fetchone()
            self.assertEqual(json.loads(saved)['records'][0]['body_hash'], result['items'][0]['body_hash'])
            self.assertEqual(len(checksum), 64)
            for operation in ('UPDATE opencli_batches SET payload = payload', 'DELETE FROM opencli_batches'):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(operation)
        self.sources.execute.assert_not_called()

    def test_opencli_disabled_and_refusal_are_explicit(self):
        runner = Mock(return_value=envelope(error={'code': 'AUTH_REQUIRED'}, code=1))
        collector = Mock(side_effect=lambda *args, **kwargs: collect_platform(*args, **kwargs, runner=runner, clock=lambda: OPENCLI_AT))
        self.agent.opencli_collector = collector
        self.agent.opencli_enabled = False
        self.assertEqual(self.act('/opencli zhihu 芯片')['status'], 'disabled')
        collector.assert_not_called()
        self.agent.opencli_enabled = True
        with patch('backend.adapters.opencli_sources.resolve_opencli_command', return_value=['stub']):
            result = self.act('/opencli zhihu 芯片', request_id='agent-opencli-refused')
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['gaps'][0]['code'], 'auth_required')
        self.assertEqual(result['items'], [])
        runner.assert_called_once()

    def test_questions_and_record_remain_legacy_without_receipt_or_side_effect(self):
        for message in ("AI会替代工作吗？", "/record", "/record 这是我的线索", "请记录线索：人工智能改变任务", "这个RSS怎么添加？ https://example.org/feed.xml"):
            with self.subTest(message=message):
                self.assertIsNone(parse_workspace_action(message))
                self.assertEqual(self.act(message), {"handled": False})
        self.assertEqual(self.count(), 0)
        self.sources.execute.assert_not_called()
        self.knowledge.execute.assert_not_called()

    def test_private_url_only_reaches_executor_and_not_receipt_or_sqlite(self):
        result = self.act()
        self.sources.execute.assert_called_once_with("subscribe_rss", {"url": FEED, "kind": "auto"})
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(FEED, serialized)
        self.assertNotIn("FICTIONAL_PRIVATE_FEED", serialized)
        with closing(sqlite3.connect(self.path)) as db:
            saved = "\n".join(db.iterdump())
        self.assertNotIn(FEED, saved)
        self.assertNotIn("FICTIONAL_PRIVATE_FEED", saved)

    def test_same_request_is_once_only_and_changed_content_or_context_is_rejected(self):
        first = self.act()
        self.assertEqual(self.act(), first)
        self.sources.execute.assert_called_once()
        for message, context in (("https://example.org/other.xml", {}),
                                 (FEED, {"last_note_id": "note-" + "a" * 24}),
                                 ("普通研究问题", {}), ("/record 我的线索", {})):
            with self.subTest(message=message, context=context), self.assertRaises(ValueError):
                self.act(message, context=context)
        self.assertEqual(self.sources.execute.call_count, 1)
        self.assertEqual(self.count(), 1)

    def test_concurrent_same_request_has_only_one_executor(self):
        entered, release = threading.Event(), threading.Event()

        def execute(action, args):
            entered.set()
            if not release.wait(4):
                raise RuntimeError("test did not release executor")
            return {"status": "completed", "message": "完成一次"}

        self.sources.execute.side_effect = execute
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.act)
            self.assertTrue(entered.wait(3))
            try:
                second = pool.submit(self.act).result(timeout=3)
                self.assertTrue(second["handled"])
                self.assertIn(second["status"], {"uncertain", "pending"})
                self.assertEqual(self.sources.execute.call_count, 1)
            finally:
                release.set()
            complete = first.result(timeout=3)
        self.assertEqual(self.act(), complete)
        self.assertEqual(self.sources.execute.call_count, 1)

    def test_source_failure_and_uncertain_are_cached_without_retry_or_secret_echo(self):
        self.sources.execute.side_effect = RuntimeError(FEED)
        failed = self.act()
        self.assertNotEqual(failed["status"], "completed")
        self.assertEqual(self.act(), failed)
        self.assertNotIn("FICTIONAL_PRIVATE_FEED", json.dumps(failed))
        self.sources.execute.side_effect = None
        self.sources.execute.return_value = {"status": "uncertain", "message": "请先核对已有订阅"}
        uncertain = self.act(request_id="request-fixture-0002")
        self.assertEqual(self.act(request_id="request-fixture-0002"), uncertain)
        self.assertEqual(self.sources.execute.call_count, 2)

    def search(self, query, request_id):
        def execute(action, args):
            if action == "search_wechat":
                return {"status": "needs_input", "message": "请选择", "search_id": "search-" + args["query"],
                        "choices": [{"candidate_id": "candidate-" + args["query"] + "-1", "name": "账号甲"},
                                    {"candidate_id": "candidate-" + args["query"] + "-2", "name": "账号乙"}]}
            return {"status": "completed", "message": "已保存所选公众号", "source": {"source_id": args["candidate_id"]}}
        self.sources.execute.side_effect = execute
        return self.act("订阅公众号：" + query, request_id=request_id)

    def test_choices_are_search_bound_and_committed_candidate_cannot_be_replaced(self):
        first = self.search("经济", "request-search-0001")
        second = self.search("产业", "request-search-0002")
        subscribe_before = sum(call.args[0] == "subscribe_wechat" for call in self.sources.execute.call_args_list)
        bad = self.act("", request_id="request-choose-0001", choice={"continuation_id": first["continuation_id"], "choice_id": second["choices"][0]["id"]})
        self.assertNotEqual(bad["status"], "completed")
        self.assertEqual(sum(call.args[0] == "subscribe_wechat" for call in self.sources.execute.call_args_list), subscribe_before)
        pick = {"continuation_id": first["continuation_id"], "choice_id": first["choices"][0]["id"]}
        result = self.act("", request_id="request-choose-0002", choice=pick)
        self.assertEqual(result["status"], "completed")
        expected = {"search_id": "search-经济", "candidate_id": "candidate-经济-1"}
        self.assertEqual(self.sources.execute.call_args.args, ("subscribe_wechat", expected))
        self.assertEqual(self.act("", request_id="request-choose-0002", choice=pick), result)
        # A different request ID must not turn a changed valid button into the
        # first button's success receipt, even after the original is complete.
        changed = self.act("", request_id="request-choose-0003", choice={"continuation_id": first["continuation_id"], "choice_id": first["choices"][1]["id"]})
        self.assertNotEqual(changed["status"], "completed")
        self.assertEqual(sum(call.args[0] == "subscribe_wechat" for call in self.sources.execute.call_args_list), subscribe_before + 1)

    def test_explicit_knowledge_targets_and_last_reference_do_not_fall_back(self):
        context = {"knowledge_id": "kb-" + "a" * 24, "last_knowledge_id": "kb-" + "b" * 24,
                   "last_note_id": "note-" + "c" * 24}
        self.act("把这篇收藏到知识库", request_id="request-kbsave-0001", context=context)
        self.assertEqual(self.knowledge.execute.call_args.args[0:2], ("knowledge_save", {"target": "current", "use_agent": True}))
        self.act("把刚才的线索存进知识库", request_id="request-kbsave-0002", context=context)
        self.assertEqual(self.knowledge.execute.call_args.args[0:2], ("knowledge_save", {"target": "last_note", "use_agent": True}))
        self.act("刚才收藏的这份不要再引用了", request_id="request-kbupdate-01", context=context)
        action, args, selected = self.knowledge.execute.call_args.args
        self.assertEqual(action, "knowledge_update")
        self.assertEqual(args, {"changes": {"use_agent": False}})
        self.assertEqual(selected["knowledge_id"], context["last_knowledge_id"])
        self.act("刚才收藏的这份不要再引用了", request_id="request-kbupdate-02", context={"knowledge_id": context["knowledge_id"]})
        self.assertIsNone(self.knowledge.execute.call_args.args[2]["knowledge_id"])

    def test_subscribe_slash_with_url_dispatches_to_feed_adapter(self):
        self.act("/subscribe " + FEED)
        self.sources.execute.assert_called_once_with("subscribe_rss", {"url": FEED, "kind": "auto"})

    def test_link_to_knowledge_uses_new_exact_note_and_caches_partial_result(self):
        link = "https://mp.weixin.qq.com/s/fictional-note"
        note_id = "note-" + "d" * 24
        self.sources.execute.return_value = {"status": "completed", "message": "仅保存链接。", "note": {"id": note_id, "body_status": "link_only_not_article_body"}}
        self.knowledge.execute.return_value = {"status": "conflict", "message": "资料未收藏。"}
        message = "把 " + link + " 收藏到知识库"
        first = self.act(message, context={"last_note_id": "note-" + "e" * 24})
        self.assertEqual(first["status"], "partial")
        self.assertTrue(first["note_saved"])
        self.knowledge.execute.assert_called_once_with("knowledge_save", {"target": "last_note", "use_agent": True}, {"last_note_id": note_id})
        self.assertEqual(self.act(message, context={"last_note_id": "note-" + "e" * 24}), first)
        self.sources.execute.assert_called_once_with("save_link", {"url": link, "wechat": True})
        self.knowledge.execute.assert_called_once()

    def test_failed_link_record_never_collects_an_unrelated_note(self):
        self.sources.execute.return_value = {"status": "failed", "message": "链接未保存"}
        result = self.act("把 https://mp.weixin.qq.com/s/fictional-note 收藏到知识库", context={"last_note_id": "note-" + "e" * 24})
        self.assertEqual(result["status"], "failed")
        self.knowledge.execute.assert_not_called()

    def test_link_collection_honors_personal_only_reference_restriction(self):
        link = "https://mp.weixin.qq.com/s/fictional-private"
        note_id = "note-" + "f" * 24
        self.sources.execute.return_value = {"status": "completed", "message": "仅保存链接。", "note": {"id": note_id}}
        for index, restriction in enumerate(("仅供我阅读", "不要让助手引用")):
            self.act("把 " + link + " 收藏到知识库，" + restriction, request_id="request-personal-only-" + str(index))
            self.assertEqual(self.knowledge.execute.call_args.args, ("knowledge_save", {"target": "last_note", "use_agent": False}, {"last_note_id": note_id}))
            self.assertEqual(self.sources.execute.call_args.args, ("save_link", {"url": link, "wechat": True}))

    def test_negative_reference_requests_never_enable_and_status_questions_never_write(self):
        context = {"knowledge_id": "kb-" + "a" * 24}
        for index, message in enumerate(("这份资料不允许检索", "这份资料不可以引用")):
            with self.subTest(message=message):
                self.act(message, context=context, request_id="request-negative-000" + str(index))
                action, args, _ = self.knowledge.execute.call_args.args
                self.assertEqual(action, "knowledge_update")
                self.assertEqual(args["changes"], {"use_agent": False})
        before = self.count()
        self.knowledge.execute.reset_mock()
        for message in ("这份资料的引用开关是否开启", "这份资料是不是归档了", "这份资料归档了吗", "这份资料现在允许引用吗"):
            with self.subTest(message=message):
                self.assertIsNone(parse_workspace_action(message))
                self.assertEqual(self.act(message, context=context, request_id="request-state-query"), {"handled": False})
        self.assertEqual(self.count(), before)
        self.knowledge.execute.assert_not_called()
        self.sources.execute.assert_not_called()

    def test_untrusted_context_fields_cannot_execute_or_create_receipt(self):
        contexts = [{"headers": {"Cookie": "synthetic"}}, {"knowledge_id": "*"},
                    {"reader_selection": {"kind": "evidence", "id": "doc", "body": "untrusted"}},
                    {"reader_selection": {"kind": "subscription", "id": "item"}}]
        for context in contexts:
            with self.subTest(context=context), self.assertRaises(ValueError):
                self.act(context=context)
        self.assertEqual(self.count(), 0)
        self.sources.execute.assert_not_called()
        self.knowledge.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
