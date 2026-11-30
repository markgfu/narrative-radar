"""Read-only, local suggestions from a saved reader version and eligible knowledge."""
from hashlib import sha256

from backend.domain.schemas import parse_aware
from backend.product.knowledge_base import _tokens, search_snapshot


IGNORED_TERMS = set(_tokens("关于 以及 一个 可以 进行 相关 新闻 报道 表示 认为 信息 数据 内容 "
                            "文章 节目 的是 这是 这个 那个 这些 AI artificial intelligence 人工智能 "
                            "the and for of to from is are with that this in by on as"))
MAX_RELATED = 4


def find_related_knowledge(knowledge, doc, selection):
    snapshot = knowledge.snapshot(enabled=True)
    snapshot["items"] = [
        item for item in snapshot["items"]
        if item["id"] != selection.get("id") and item["body_hash"] != doc["body_hash"]
        and item["source_selection"] != selection
    ]
    title = (doc.get("title") or "").strip()
    query = (title[:250] + "\n" + doc["body"][:360]).strip()
    terms = set(_tokens(query)) - IGNORED_TERMS
    title_terms = set(_tokens(title)) - IGNORED_TERMS
    items = {item["id"]: item for item in snapshot["items"]}
    linked_notes = {
        item["id"]: item for item in items.values()
        if item["body_kind"] == "user_hearing_paraphrase"
        and (item["provenance"].get("note_source") or {}).get("selection") == selection
    }
    matches = [
        related_card(item, item["body"][:160], "同一期播客随记")
        for item in linked_notes.values()
    ]
    ranked = []
    if len(terms) >= 2 and len(matches) < MAX_RELATED:
        for match in search_snapshot(snapshot, query, limit=12)["matches"]:
            if match["item_id"] in linked_notes or match["metadata_only_match"]:
                continue
            item = items[match["item_id"]]
            quote = match["quote"]
            overlap = terms.intersection(_tokens(quote))
            title_overlap = title_terms.intersection(_tokens(item["title"]))
            if len(overlap) < (2 if title_overlap else 4):
                continue
            excerpt = max((quote[i:i + 160] for i in range(0, len(quote), 80)),
                          key=lambda text: len(terms.intersection(_tokens(text))))
            basis = "标题与正文词语匹配" if title_overlap else "正文词语匹配"
            ranked.append((len(title_overlap) * 2 + len(overlap), related_card(item, excerpt, basis)))
    ranked.sort(key=lambda match: match[0], reverse=True)
    matches.extend(card for _, card in ranked)
    return matches[:MAX_RELATED]


def related_card(item, excerpt, basis):
    return {
        "id": item["id"], "title": item["title"], "excerpt": excerpt,
        "body_kind": item["body_kind"], "basis": basis,
        "playback_seconds": item["provenance"].get("playback_seconds"),
    }


def reader_associations(selection, use_knowledge, resolve_source, knowledge, sector_news):
    if not isinstance(selection, dict) or type(use_knowledge) is not bool:
        raise ValueError("需要明确的阅读版本和知识库范围")
    kind = selection.get("kind")
    if kind == "knowledge" and set(selection) == {"kind", "id"}:
        doc = knowledge.document(selection["id"])["item"]
        if not use_knowledge or not doc["active"] or not doc["use_agent"]:
            raise ValueError("这份资料尚未允许助手检索")
    elif kind == "sector_news" and set(selection) == {"kind", "run_id", "document_id"}:
        doc = sector_news.document(selection["run_id"], selection["document_id"])
    else:
        doc = resolve_source(selection)
    body = doc.get("body")
    if not isinstance(body, str) or sha256(body.encode("utf8")).hexdigest() != doc.get("body_hash"):
        raise ValueError("当前材料暂无可核对的已保存文字")
    cutoff = parse_aware(knowledge.now())
    for field in ("captured_at", "available_at", "saved_at"):
        if doc.get(field) and parse_aware(doc[field]) > cutoff:
            raise ValueError("当前文字版本尚不可用")
    podcast = doc.get("feed_kind") == "podcast" or doc.get("body_kind") == "description_not_transcript"
    body_kind = doc.get("body_kind")
    if body_kind != "user_hearing_paraphrase" and podcast:
        body_kind = "description_not_transcript"
    return {
        "selection": selection, "title": doc.get("title") or "当前材料",
        "body_kind": body_kind, "text": body[:16000],
        "matches": find_related_knowledge(knowledge, doc, selection) if use_knowledge else [],
    }
