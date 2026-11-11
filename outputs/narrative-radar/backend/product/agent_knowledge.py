"""Bounded host-dispatched knowledge operations for an explicit chat request.

The model does not write the library. The caller supplies the current object's
identity; KnowledgeBase resolves and verifies its saved version again. Returned
cards intentionally omit full bodies and provenance, including opted-out text.
"""
from copy import deepcopy
import re
import sqlite3


_SOURCE_KEYS = {
    "subscription": {"kind", "id", "version_id"},
    "evidence": {"kind", "id"},
    "tracking": {"kind", "id", "evidence_id", "scan_id"},
    "note": {"kind", "id"},
}
_CARD_KEYS = (
    "id", "version_id", "title", "kind", "source_kind", "body_kind",
    "quote_kind", "source_name", "url", "saved_at", "captured_at",
    "published_at", "published_date", "time_precision", "edited_at",
    "tags", "active", "use_agent", "settings_revision",
)


def _result(status, message, **values):
    return {"status": status, "message": message, **values}


def _text(value, label, maximum, minimum=1):
    if (not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum
            or any(ord(char) < 32 for char in value)):
        raise ValueError(label + "需要明确、有界的文字。")
    return value.strip()


def _tags(value):
    if not isinstance(value, list) or len(value) > 10:
        raise ValueError("请提供最多10个标签。")
    return [_text(tag, "标签", 40) for tag in value]


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"kb-[a-f0-9]{24}", value):
        raise ValueError("请先明确要操作的知识库资料。")
    return value


def _source_selection(value):
    if not isinstance(value, dict) or not isinstance(value.get("kind"), str):
        raise ValueError("请先打开一份已收录的原文或明确的线索。")
    if value["kind"] not in _SOURCE_KEYS or set(value) != _SOURCE_KEYS[value["kind"]]:
        raise ValueError("来源对象或版本不完整，请重新打开这份资料。")
    for key, identifier in value.items():
        _text(identifier, "来源身份", 300)
        if identifier != identifier.strip():
            raise ValueError("来源身份需要准确匹配已保存的版本。")
    return deepcopy(value)


def _content_label(item):
    kind = item.get("body_kind")
    if kind == "description_not_transcript" or item.get("kind") == "podcast":
        return "播客节目介绍（非逐字稿）"
    if kind == "user_hearing_paraphrase":
        return "播客随记（我的转述）"
    if kind == "saved_text_exact_excerpt":
        return "原文摘录"
    if kind == "user_pasted_unverified":
        return "粘贴片段（原文待核）"
    if kind == "user_idea":
        return "我的想法"
    if item.get("source_kind") == "note" or item.get("kind") == "note":
        return "个人随记"
    return "文章 / 社交正文"


def _card(item):
    card = {key: deepcopy(item[key]) for key in _CARD_KEYS if key in item}
    # KnowledgeBase produces preview from its immutable saved body. Neither a
    # source-selection token nor user command content is treated as body text.
    card["preview"] = str(item.get("preview", ""))[:240]
    card["content_label"] = _content_label(item)
    card["agent_can_reference"] = item.get("active") is True and item.get("use_agent") is True
    return card


def _scope_receipt(item):
    if item.get("active") is not True:
        return "这份资料仍已归档，助手不会检索；原有引用开关保留。"
    if item.get("use_agent") is True:
        return "这份资料在库，允许助手检索和引用。"
    return "这份资料在库，仅供你阅读，助手不会检索和引用。"


class AgentKnowledge:
    """Execute one operation against existing services, never guess a target.

    context.reader_selection is the exact saved source identity, knowledge_id
    the exact selected library item, and last_note_id the last confirmed note
    receipt. The gateway owns these context fields. The optional resolver is
    retained for composition compatibility; KnowledgeBase's resolver remains
    authoritative so that no extra URL fetch or duplicate resolution occurs.
    """

    def __init__(self, knowledge, notes, resolver=None):
        self.knowledge = knowledge
        self.notes = notes
        self.resolver = resolver

    def execute(self, action, args, context):
        if not isinstance(args, dict) or not isinstance(context, dict):
            return _result("needs_input", "请明确这次操作和要处理的资料。")
        try:
            if action == "knowledge_save":
                return self._save(args, context)
            if action == "knowledge_search":
                return self._search(args)
            if action == "knowledge_update":
                return self._update(args, context)
            return _result("needs_input", "请选择收藏资料、查找知识库或修改当前资料的范围。")
        except ValueError as error:
            if str(error) == "知识库已变化，请刷新后再修改":
                return _result("conflict", "知识库刚刚发生变化，本次没有覆盖设置。请核对后重新发送。")
            # Existing service validation messages describe a bounded user
            # action, never attach bodies, paths or exception reprs to a card.
            return _result("needs_input", str(error))
        except (OSError, sqlite3.Error):
            return _result("partial", "未能确认本次操作是否完成。请先回读知识库核对，系统不会自动重复保存。")

    def _saved_result(self, result):
        item = result["item"]
        duplicate = result.get("already_saved") is True
        message = ("这份文字版本已在知识库，保留原有标签和设置。" if duplicate
                   else "已收藏这份已保存的文字版本到知识库。") + _scope_receipt(item)
        pending = result.get("wiki_sync_status") == "pending"
        if pending:
            message += "正文记录已保存，知识库索引文件同步待完成；请勿重复创建线索。"
        return _result("partial" if pending else "completed", message,
                       item=_card(item), state=result["state"], already_saved=duplicate,
                       **({"wiki_sync_status": result["wiki_sync_status"]}
                          if "wiki_sync_status" in result else {}))

    def _save(self, args, context):
        if not set(args) <= {"target", "tags", "use_agent"} or "target" not in args:
            raise ValueError("请明确收藏当前资料，或刚刚记录的线索。")
        tags = _tags(args.get("tags", []))
        use_agent = args.get("use_agent", True)
        if type(use_agent) is not bool:
            raise ValueError("是否允许助手引用需要明确选择。")
        target = args["target"]
        if target == "last_note":
            identifier = context.get("last_note_id")
            if not isinstance(identifier, str) or not re.fullmatch(r"note-[a-f0-9]{24}", identifier):
                return _result("needs_input", "当前没有刚刚成功记录的线索。请先记录，或打开要收藏的线索。")
            # Re-read the exact receipt, not a sorted list or an arbitrary note.
            self.notes.get(identifier)
            selection = {"kind": "note", "id": identifier}
        elif target == "current":
            selected = context.get("reader_selection")
            if selected is not None:
                selection = _source_selection(selected)
            elif context.get("knowledge_id") is not None:
                current = self.knowledge.document(_identifier(context["knowledge_id"]))
                return self._saved_result({**current, "already_saved": True})
            else:
                return _result("needs_input", "请先打开要收藏的原文；若要收藏刚记录的线索，请说明“收藏刚才的线索”。")
        else:
            raise ValueError("收藏对象只支持当前资料或刚刚记录的线索。")
        return self._saved_result(self.knowledge.save(selection=selection, tags=tags, use_agent=use_agent))

    def _search(self, args):
        if not set(args) <= {"query", "kind"} or "query" not in args:
            raise ValueError("请说明要在知识库查找什么。")
        query = _text(args["query"], "检索词", 200)
        kind = args.get("kind", "all")
        if not isinstance(kind, str) or kind not in {"all", "article", "podcast", "note", "archived"}:
            raise ValueError("请选择全部、文章、播客、随记或已归档资料。")
        result = self.knowledge.listing(query=query, kind=kind)
        items = [_card(item) for item in result["items"][:8]]
        message = ("找到" + str(result["count"]) + "份个人收藏资料，本次展示前" + str(len(items)) + "份。"
                   if items else "知识库中没有找到相关资料。")
        message += "这是你保存的资料查找，未启用或已归档资料不会因此交给模型引用。"
        return _result("completed", message, items=items, count=result["count"], state=result["state"])

    def _update(self, args, context):
        if set(args) != {"changes"} or not isinstance(args["changes"], dict):
            raise ValueError("请明确要修改当前资料的标签、引用开关或归档状态。")
        changes = deepcopy(args["changes"])
        if not changes or not set(changes) <= {"tags", "use_agent", "active"}:
            raise ValueError("只能修改当前资料的标签、引用开关或归档状态。")
        for key in ("active", "use_agent"):
            if key in changes and type(changes[key]) is not bool:
                raise ValueError("资料开关需要明确选择。")
        if "tags" in changes:
            changes["tags"] = _tags(changes["tags"])
        if context.get("knowledge_id") is None:
            return _result("needs_input", "请先打开明确的一份知识库资料；我不会批量修改其他资料。")
        identifier = _identifier(context["knowledge_id"])
        current = self.knowledge.document(identifier)
        item = current["item"]
        if item["active"] is False and changes.get("use_agent") is True and changes.get("active") is not True:
            return _result("needs_input", "这份资料已归档。请先明确恢复它，再启用助手引用；本次未改变设置。",
                           item=_card(item), state=current["state"])
        result = self.knowledge.update(identifier, changes, expected_revision=current["state"]["revision"])
        pending = result.get("wiki_sync_status") == "pending"
        message = ("这份资料的设置已经符合要求。" if result.get("unchanged") else "已更新当前这份资料的设置。")
        message += _scope_receipt(result["item"])
        if pending:
            message += "设置已保存，知识库索引文件同步待完成。"
        return _result("partial" if pending else "completed", message,
                       item=_card(result["item"]), state=result["state"], unchanged=result.get("unchanged", False),
                       **({"wiki_sync_status": result["wiki_sync_status"]}
                          if "wiki_sync_status" in result else {}))
