"""Owner-issued workspace actions shared by the chat orchestrator and UI.

Research prompts and retrieved prose do not grant write access. Only the user's
submitted message is dispatched here; the research Harness keeps its frozen,
read-only tool inventory. Action receipts contain IDs/results, not input URLs.
"""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time
from urllib.parse import urlsplit

from backend.adapters.opencli_sources import (
    MESSAGES, OPENCLI_PLATFORMS, collect_platform, platform_parameter, wechat_article_url,
)


CONTEXT_KEYS = {"reader_selection", "last_note_id", "knowledge_id", "last_knowledge_id", "sector_id", "etf_symbol"}
CAPABILITIES = [
    {"name": "opencli_collect", "label": "通过 OpenCLI 检索公众号与社交内容", "example": "/wx 半导体设备 / /opencli zhihu AI就业", "writes": True},
    {"name": "xiaohongshu_collect", "label": "采集小红书文字讨论", "example": "/xhs 半导体ETF", "writes": True},
    {"name": "sector_news_generate", "label": "搜索ETF板块资讯并生成日报", "example": "搜索半导体今天的政策、产业链和持仓公司资讯并生成日报", "writes": True},
    {"name": "subscribe_rss", "label": "添加RSS / 播客订阅", "example": "直接发送RSS链接", "writes": True},
    {"name": "save_link", "label": "记录公众号文章链接", "example": "直接发送公众号文章链接", "writes": True},
    {"name": "search_wechat", "label": "查找并添加公众号", "example": "订阅公众号：经济观察报", "writes": False},
    {"name": "subscribe_wechat", "label": "添加明确选择的公众号", "example": "在助手返回的搜索结果中选择一个公众号", "writes": True},
    {"name": "save_link_to_knowledge", "label": "收藏阅读链接到知识库", "example": "把这个公众号文章链接收藏到知识库（正文待取得）", "writes": True},
    {"name": "knowledge_save", "label": "收藏当前资料或刚才线索", "example": "把这篇收藏到知识库 / 把刚才的线索存进知识库", "writes": True},
    {"name": "knowledge_search", "label": "查找个人知识库", "example": "在知识库找 AI 就业", "writes": False},
    {"name": "knowledge_update", "label": "调整单份资料的引用或归档状态", "example": "这份资料不要再引用了 / 把这份归档", "writes": True},
    {"name": "record", "label": "记录原文或个人线索", "example": "/record 线索内容", "writes": True, "adapter": "exact_source_notes"},
]


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


_OPENCLI_ALIASES = {alias.casefold(): key for key, row in OPENCLI_PLATFORMS.items()
                    for alias in (key, key.removesuffix("_opencli"), row["platform"], row["label"].split("（")[0])}
_OPENCLI_ALIASES.update(wx="weixin_opencli", xhs="xiaohongshu_opencli", 公众号="weixin_opencli")


def _opencli_intent(platform, argument):
    if platform in OPENCLI_PLATFORMS:
        if platform == "weixin_opencli" and (url := wechat_article_url(argument)):
            return {"action": "opencli_collect", "args": {"platform": platform, "query_or_url": url}}
        try:
            query, group = platform_parameter(platform, argument)
        except ValueError:
            pass
        else:
            key = "query_or_url" if platform == "weixin_opencli" else "query"
            return {"action": "opencli_collect", "args": {"platform": platform, key: f"{group}:{query}" if group else query}}
    return {"action": "clarify", "args": {"message": "请指定 OpenCLI 来源和检索词，例如 /opencli zhihu AI就业 或 /wx 半导体设备。"}}


def _explicit_opencli(text):
    match = re.fullmatch(r"/wx(?:\s+(.+))?", text, re.I)
    if match:
        return _opencli_intent("weixin_opencli", match[1] or "")
    match = re.fullmatch(r"/opencli(?:\s+(\S+)(?:\s+(.+))?)?", text, re.I)
    if match:
        return _opencli_intent(_OPENCLI_ALIASES.get((match[1] or "").casefold()), match[2] or "")
    request = re.sub(r"^(?:(?:请|麻烦|帮我|替我)\s*)+", "", text)
    wording = re.sub(r"https?://[^\s<>\"]+", "", request, flags=re.I)
    if re.search(r"不要|别|不必|不用|禁止|停止|取消|如何|怎么|为什么|是否|能否|能不能|可不可以|可以吗|[？?]|吗[。！!]?$", wording):
        return None
    match = re.fullmatch(r"用\s*opencli\s*(?:搜索|检索|读取|采集|搜)\s*(?:在|从)?\s*(.+)", request, re.I)
    if match:
        content = match[1].strip(" 。！!")
        for alias in sorted(_OPENCLI_ALIASES, key=len, reverse=True):
            part = re.match(re.escape(alias) + (r"(?=$|[\s:：])" if alias.isascii() else ""), content, re.I)
            if part:
                return _opencli_intent(_OPENCLI_ALIASES[alias], content[part.end():].lstrip(" 的中里：:"))
        return {"action": "clarify", "args": {"message": "请指定 OpenCLI 来源，例如“用 OpenCLI 搜索公众号 半导体设备”。"}}
    match = re.fullmatch(r"(?:读取|抓取|获取|下载)\s*[^。！？<>]{0,40}公众号\s*(?:文章|正文)\s*[:：]?\s*(https://\S+)", request)
    if match and not re.search(r"收藏|保存|记录|存到|存进|放到|放进|知识库", wording):
        return _opencli_intent("weixin_opencli", match[1].rstrip("。！!）)"))
    return None


def parse_workspace_action(message):
    """Recognize explicit operations; ambiguous research questions stay questions."""
    text = message.strip()
    if re.match(r"^/record(?:$|\s|[：:])", text, re.I):
        return None  # Existing exact-source recording adapter.
    if re.fullmatch(r"(?:/help|/tools|你能做什么[？?]?|查看助手功能|助手功能)", text, re.I):
        return {"action": "help", "args": {}}
    if intent := _explicit_opencli(text):
        return intent
    urls = re.findall(r"https?://[^\s<>\"'，。；！？]+", text, flags=re.I)
    if urls:
        if len(urls) != 1:
            return {"action": "clarify", "args": {"message": "请一次发送一个RSS或公众号链接，以便逐项核对保存结果。"}}
        url = urls[0].rstrip(")）]】")
        prefix = text.replace(url, "", 1).strip(" ：:。.!！()（）[]【】")
        use_agent = not bool(re.search(r"仅供我|不要(?:给|让)?助手|(?:不要|不允许|不用于|不可以).*(?:引用|检索|回答|使用)", prefix))
        # A trailing personal-reference restriction is not a refusal to save.
        prefix = re.sub(r"(?:[,，;；]\s*)?(?:仅供我(?:自己)?(?:阅读|使用)|(?:不要|不允许|不用于|不可以)(?:给|让)?(?:侧边)?助手(?:再)?(?:引用|检索|回答|使用)[^,，;；]*)$", "", prefix).strip()
        if re.match(r"^(?:不要|别|不用|不必|取消)", prefix) or re.search(r"不要|别再|别把|别订阅|别添加|不用|不必|取消", prefix):
            return {"action": "clarify", "args": {"message": "没有添加或保存这个链接。"}}
        direct = not prefix or re.fullmatch(r"/subscribe", prefix, re.I) or (not re.search(r"怎么|如何|为什么|是否|是不是|会不会|是什么|可以吗|吗[？?]*$", prefix) and re.match(r"^(?:(?:请|麻烦|帮我|替我|能不能|可以|可不可以)\s*)*(?:添加|订阅|导入|接入|关注|记录|保存|收藏|把|这是(?:一个)?(?:RSS|Atom|播客|公众号)|RSS|Atom)", prefix, re.I))
        if not direct:
            return None
        host = (urlsplit(url).hostname or "").lower()
        if "知识库" in prefix and re.search(r"收藏|保存|存入|存进|存到|放进|放到|记录", prefix):
            return {"action": "save_link_to_knowledge", "args": {"url": url, "wechat": host == "mp.weixin.qq.com", "use_agent": use_agent}}
        if host == "mp.weixin.qq.com":
            return {"action": "save_link", "args": {"url": url, "wechat": True}}
        kind = "podcast" if "播客" in prefix else "newsletter" if "newsletter" in prefix.lower() else "blog" if "博客" in prefix else "wechat" if "公众号" in prefix else "auto"
        return {"action": "subscribe_rss", "args": {"url": url, "kind": kind}}
    request = re.sub(r"^(?:(?:请|麻烦|帮我|替我|能不能|可以|可不可以|能否)\s*)+", "", text)
    if re.match(r"^(?:如何|怎么|怎样|为什么|介绍|解释|什么是)", request):
        return None
    xhs_slash = re.fullmatch(r"/xhs(?:\s+(.+))?", request, re.I)
    xhs_request = re.fullmatch(r"(?:(?:采集|收集|抓取|搜索|检索|搜集|搜)(?:一下|几篇|一批)?\s*小红书(?:上|中|里|的)?\s*[：:]?\s*(.*?)|(?:在|从)小红书(?:上|中|里)?\s*(?:采集|收集|抓取|搜索|检索|搜集|搜)(?:一下|几篇|一批)?\s*(.*?))(?:的)?(?:讨论|帖子|笔记)?[。！!]*", request)
    xhs_reverse = re.fullmatch(r"(?:采集|收集|抓取|搜索|检索|搜集)(?:一下|几篇|一批)?\s*(?:关于)?\s*(.{1,80}?)的?小红书(?:讨论|帖子|笔记)[。！!]*", request)
    if "小红书" in request and re.search(r"不要|不用|不必|取消|别再|别采|别搜", request) and re.search(r"采集|收集|抓取|搜索|检索|搜集", request):
        return {"action": "clarify", "args": {"message": "没有启动小红书采集。"}}
    if xhs_slash or xhs_request or xhs_reverse:
        if re.search(r"怎么|如何|为什么|是否|是不是|会不会|收费|多少钱|费用|成本|吗[？?]*$|么[？?]*$|[？?]", request):
            return None
        if not xhs_slash and re.search(r"高热|热门|热榜|热度(?:最高|排行|门槛)", request):
            return {"action":"clarify","args":{"message":"小红书热度门槛尚未配置，不能声称采到高热讨论。可先用 /xhs 半导体ETF 采集有界文字样本，保留各项互动数。"}}
        query = ((xhs_slash[1] or "") if xhs_slash else (xhs_request[1] or xhs_request[2] or "") if xhs_request else xhs_reverse[1]).strip()
        if not xhs_slash:
            query = re.sub(r"(?:相关)?(?:的)?$", "", query).strip()
        try:
            from backend.adapters.social_browser_collector import validate_queries
            valid = validate_queries([query])
        except (ValueError, TypeError):
            return {"action": "clarify", "args": {"message": "请在 /xhs 后输入一条检索词，例如 /xhs 半导体ETF；每次最多读取3篇文字帖子。"}}
        return {"action": "xiaohongshu_collect", "args": {"query": valid[0]}}
    news_slash=re.fullmatch(r"/(?:daily-news|news)(?:\s+(.+))?",request,re.I)
    news_request=(re.search(r'日报|板块资讯|ETF资讯|ETF新闻',request,re.I)and re.search(r'生成|制作|整理|更新|搜索|检索|收集|抓取|搜|查|做',request))or(re.search(r'半导体|芯片|集成电路|\b\d{6}\b',request)and re.search(r'生成|制作|整理|搜索|检索|搜集|收集|查找|搜|查',request)and re.search(r'资讯|新闻|政策|产业链|持仓公司',request))
    if news_slash or news_request:
        if re.search(r'不要|不用|不必|取消|别再|别搜',request):
            return {"action":"clarify","args":{"message":"没有启动联网搜索或生成日报。"}}
        if re.search(r'收费|多少钱|调用费|付费|费用|成本',request)and re.search(r'吗|么|多少|需要|是否|会不会|怎么|如何|免费',request):return None
        codes=set(re.findall(r'(?<!\d)([15]\d{5})(?!\d)',request))
        if len(codes)>1:return {"action":"clarify","args":{"message":"请一次指定一只自选ETF，以便按各自持仓和板块生成日报。"}}
        if (re.search(r'(?:ETF|基金|板块)\s*(?:以及|并且|还有|加上|和|与|及|跟|、|/|，|,|；|;)\s*[^，,。；;]{1,40}?(?:ETF|基金|板块)',request,re.I)
                or re.search(r'分别|各自',request)and len(re.findall(r'ETF|基金|板块',request,re.I))>1):
            return {"action":"clarify","args":{"message":"请一次指定一只自选ETF，再分别生成各自的日报。"}}
        semi=bool(re.search(r'半导体|芯片|集成电路',request))
        target=re.search(r'(?:生成|制作|整理|搜索|更新|收集|搜)(?:一份|一下|一版)?\s*(.{1,30}?)(?:ETF|板块)',request,re.I)
        if not target:target=re.search(r'(?:生成|制作|整理)(?:一份|一下|一版)?\s*(.{0,30}?)(?:日报|新闻|资讯)',request,re.I)
        named=re.sub(r'我的|当前|今天|今日|当日|自选|关注的|这个|的|\s','',target[1])if target else ''
        if not named and news_slash:named=(news_slash[1]or'').strip()
        mixed_named=re.sub(r'半导体|芯片|集成电路|和|与|及|、|/|，|,|ETF','',named,flags=re.I)
        if named and re.search(r'和|与|及|、|/|，|,',named)and mixed_named:
            return {"action":"clarify","args":{"message":"请一次指定一只自选ETF，再分别生成各自的日报。"}}
        return {"action":"sector_news_generate","args":{"sector_id":"semiconductor"if semi else None,
            "etf_code":next(iter(codes))if codes else None,'etf_target':named or('半导体'if semi else None)}}
    slash = re.match(r"^/subscribe\s+(.+)$", request, re.I)
    wechat = re.match(r"^(?:订阅|添加|搜索|查找)(?:一下)?\s*公众号\s*[：:]?\s*(.+?)\s*$", request)
    if wechat:
        query = wechat[1].strip("‘’“”\"'。")
        if query and not re.search(r"(?:怎么|如何|为什么|是什么|会不会)", query):
            return {"action": "search_wechat", "args": {"query": query[:80]}}
    if slash:
        return {"action": "clarify", "args": {"message": "请在 /subscribe 后提供完整RSS链接，或输入“订阅公众号：名称”。"}}
    kb = re.match(r"^/kb(?:\s+(.*))?$", request, re.I)
    if kb:
        arg = (kb[1] or "").strip()
        changes = {"on": {"use_agent": True}, "off": {"use_agent": False}, "archive": {"active": False}, "restore": {"active": True}}
        if arg.lower() in changes:
            return {"action": "knowledge_update", "args": {"changes": changes[arg.lower()], "target": "current"}}
        return {"action": "knowledge_search", "args": {"query": re.sub(r"^search\s+", "", arg, flags=re.I)}}
    search = re.match(r"^(?:在|从|帮我在)?\s*(?:我的)?知识库(?:里|中)?\s*(?:搜索|查找|找找|找|搜)(?:一下)?\s*[：:]?\s*(.*)$", request)
    if not search:
        search = re.match(r"^(?:搜索|查找|找找|找|搜)(?:一下)?\s*(?:我的)?知识库(?:里|中)?(?:的)?\s*[：:]?\s*(.*)$", request)
    if search:
        return {"action": "knowledge_search", "args": {"query": search[1].strip()}}
    if re.fullmatch(r"(?:(?:收藏|收藏一下)(?:当前)?(?:这篇|这份|这个)(?:文章|资料|原文|内容)?|(?:把|将)(?:这篇|这份|这个)(?:文章|资料|原文|内容)?收藏(?:起来|一下|下来)?)[。！!]*", request):
        return {"action": "knowledge_save", "args": {"target": "current"}}
    if re.match(r"^(?:收藏|保存|记录|记到|存到|存入|存进|加入|收进|把|将|这篇|这份|刚才)", request) and "知识库" in request and re.search(r"收藏|保存|记录|记到|存到|存入|存进|加入|收进|放到|放进", request):
        if re.search(r"(?:怎么|如何|为什么|是什么|会不会|可以吗|需要吗)", request.split("：")[0].split(":")[0]):
            return None
        if re.search(r"(?:不要|别|不用|不必).*(?:收藏|保存|记录|记到|存到|存入|存进|加入|收进|放到|放进)", request):
            return {"action": "clarify", "args": {"message": "没有收藏或更改这份资料。"}}
        return {"action": "knowledge_save", "args": {"target": "last_note" if re.search(r"(?:刚才|刚刚|上一条|最近).*(?:线索|随记|记录)", request) else "current", "use_agent": not bool(re.search(r"仅供我|不要(?:给|让)?助手|(?:不要|不允许|不用于|不可以).*(?:引用|检索|回答|使用)", request))}}
    if re.fullmatch(r"/save(?:\s+(last|current))?", request, re.I):
        return {"action": "knowledge_save", "args": {"target": "last_note" if request.lower().endswith("last") else "current"}}
    # Negation is meaningful here: it disables only the explicitly selected item.
    last = bool(re.search(r"刚才|刚刚|上一份|最近收藏", request))
    reference = bool(re.search(r"这篇|这份|这个资料|当前资料|当前这|刚才|刚刚|上一份|最近收藏", request))
    if reference and not re.search(r"怎么|如何|为什么|会不会|是什么|什么意思|是否|是不是|能否|并非|不是不|(?:吗|么|了吗)[？?。!！]*$", request):
        target = "last" if last else "current"
        if re.search(r"(?:不要|别|不再|停止|禁止|不允许|不能|不可以|不准|关闭).*(?:引用|检索|使用|回答)|(?:引用|检索|使用).*(?:关掉|关闭|停用)", request):
            return {"action": "knowledge_update", "args": {"changes": {"use_agent": False}, "target": target}}
        if re.search(r"(?:允许|启用|开启|可以|继续).*(?:引用|检索|使用)|(?:引用|检索).*(?:开启|启用)", request):
            return {"action": "knowledge_update", "args": {"changes": {"use_agent": True}, "target": target}}
        if "归档" in request and not re.search(r"不要|别|不必|不用|取消|不(?:再)?归档", request):
            return {"action": "knowledge_update", "args": {"changes": {"active": False}, "target": target}}
        if re.search(r"恢复|取消归档|移回知识库", request) and not re.search(r"不要|别|不必|不用|不(?:再)?恢复", request):
            return {"action": "knowledge_update", "args": {"changes": {"active": True}, "target": target}}
    return None


class AgentActions:
    def __init__(self, path, sources, knowledge, clock=None, news=None,news_profiles=None,social=None,
                 opencli_collector=None, opencli_enabled=True, materials=None):
        self.path, self.sources, self.knowledge = Path(path), sources, knowledge
        self.news=news
        self.news_profiles=news_profiles
        self.social=social
        self.opencli_collector = opencli_collector or collect_platform
        self.opencli_enabled, self.materials = opencli_enabled, materials
        self.clock = clock or time.time
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS requests(
                id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, status TEXT NOT NULL,
                created REAL NOT NULL, result TEXT);
                CREATE TABLE IF NOT EXISTS choices(
                id TEXT PRIMARY KEY, expires REAL NOT NULL, payload TEXT NOT NULL, result TEXT);
                CREATE TABLE IF NOT EXISTS opencli_batches(
                id TEXT PRIMARY KEY, payload TEXT NOT NULL, payload_hash TEXT NOT NULL);
                CREATE TRIGGER IF NOT EXISTS opencli_batches_no_update BEFORE UPDATE ON opencli_batches
                BEGIN SELECT RAISE(ABORT,'immutable OpenCLI batch'); END;
                CREATE TRIGGER IF NOT EXISTS opencli_batches_no_delete BEFORE DELETE ON opencli_batches
                BEGIN SELECT RAISE(ABORT,'immutable OpenCLI batch'); END;""")
            if "selected_id" not in {row[1] for row in db.execute("PRAGMA table_info(choices)")}:
                db.execute("ALTER TABLE choices ADD COLUMN selected_id TEXT")

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def capabilities():
        return {"items": CAPABILITIES, "scope": "只执行当前用户提交的操作；研究问答仍通过DeepSeek Harness读取已启用资料。"}

    def _news_target(self,args,context,request='',prepare=True):
        """Resolve only the submitted ETF and current local watchlist, never a default sector."""
        items=self.news_profiles.listing()['items']
        code=args.get('etf_code');target=args.get('etf_target')
        # A single numeric code does not erase a second explicitly named ETF.
        # Alias groups can cover several same-index funds; a code within that
        # group disambiguates rather than falsely counting another target.
        named_groups={}
        for item in items:
            terms=[item.get('label',''),(item.get('classification')or{}).get('label',''),*item.get('theme_terms',[])]
            for term in terms:
                if not isinstance(term,str):continue
                term=re.sub(r'ETF|基金|板块|\s','',term,flags=re.I)
                if len(term)<2 or len(term)>40:continue
                pattern=re.escape(term)+r'\s*(?:ETF|基金|板块)'
                if re.search(pattern,request,re.I):named_groups.setdefault(term,set()).add(item['etf_tickers'][0][:6])
        groups=list(named_groups.values())+([{code}]if code else [])
        if groups and not set.intersection(*groups):
            return None,{'status':'needs_input','message':'这条请求提到了多只ETF，请一次指定一只自选ETF，再分别生成各自的日报。'}
        if code:
            matches=[p for p in items if p['etf_tickers'][0][:6]==code]
        elif target:
            normalized=re.sub(r'ETF|基金|板块|日报|新闻|资讯|今天|今日|当日|\s','',target,flags=re.I)
            if not normalized:matches=[]
            else:
                matches=[p for p in items if any(normalized in word for word in [p.get('label',''),
                    (p.get('classification')or{}).get('label',''),*p.get('theme_terms',[])]if isinstance(word,str))]
        elif context.get('etf_symbol'):
            matches=[p for p in items if p['etf_tickers']==[context['etf_symbol']]]
        elif context.get('sector_id'):
            matches=[p for p in items if p['sector_id']==context['sector_id']]
        else:matches=items if len(items)==1 else []
        if len(matches)>1 and context.get('etf_symbol'):
            current=[p for p in matches if p['etf_tickers']==[context['etf_symbol']]]
            if len(current)==1:matches=current
        if len(matches)!=1:
            return None,{'status':'needs_input','message':'请指定一只已加入自选的ETF代码；名称对应多只ETF时请用代码区分。'}
        profile=matches[0]
        if profile.get('status')not in {'ready','partial','needs_confirmation'}:
            if prepare and profile.get('status')=='needs_preparation':self.news_profiles.start(profile['etf_tickers'][0])
            return None,{'status':'needs_input','message':'这只ETF的基础资料正在准备或尚未取得。请待板块和披露资料识别完成后，再生成日报。'}
        return profile,None

    def _news_setup(self, selected):
        settings=getattr(self.news,'settings',None)
        value=settings.view(selected['sector_id']) if settings is not None else None
        if not isinstance(value,dict):return None,None
        if not value.get('configured'):
            return value,{'status':'needs_input','code':'news_setup_required',
                'message':'请先选择可复用的信源清单，再确认这只ETF的中英文检索词。保存后即可生成日报。',
                'open_news_setup':{'sector_id':selected['sector_id'],'label':selected['label']},'model_started':False}
        return value,None

    def news_preflight(self, request_id, message, context, choice=None):
        """Local no-model result or permission to reserve the guest task quota."""
        if not isinstance(request_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{12,96}',request_id):
            raise ValueError('助手请求身份不合法')
        if not isinstance(message,str) or not 1<=len(message.strip()) or len(message)>3000:
            raise ValueError('请输入不超过3000字的操作')
        intent=parse_workspace_action(message) if isinstance(message,str) else None
        if choice is not None or not intent or intent['action']!='sector_news_generate':
            raise ValueError('这不是日报生成请求')
        context=self.validate_context(context)
        fingerprint=sha256(pack({'message':message,'context':context,'choice':choice}).encode()).hexdigest()
        with self.db() as db:
            previous=db.execute('SELECT * FROM requests WHERE id=?',(request_id,)).fetchone()
            if previous:
                if previous['fingerprint']!=fingerprint:raise ValueError('同一请求不能替换内容或对象')
                result=json.loads(previous['result']) if previous['status']=='done' else {
                    'handled':True,'action':'sector_news_generate','status':'uncertain','request_id':request_id,
                    'message':'这个操作已提交，结果尚未确认；请核对已有任务，没有重复执行。'}
                return {'will_start_model':False,'result':result}
        ready=False
        if self.news_profiles is not None and self.news is not None:
            config=self.news.configuration()
            if isinstance(config,dict) and config.get('configured') is True:
                selected,problem=self._news_target(intent['args'],context,message,prepare=False)
                if not problem:
                    setup,problem=self._news_setup(selected)
                    ready=not problem
        if ready:return {'will_start_model':True}
        # The no-model flag also closes a race where settings become ready
        # between this check and recording the user's local action receipt.
        return {'will_start_model':False,'result':self.act(request_id,message,context,choice,allow_model=False)}

    @staticmethod
    def validate_context(context):
        if not isinstance(context, dict) or not set(context) <= CONTEXT_KEYS or len(pack(context).encode()) > 5000:
            raise ValueError("助手操作对象不明确")
        for key, prefix in (("last_note_id", "note"), ("knowledge_id", "kb"), ("last_knowledge_id", "kb")):
            value = context.get(key)
            if value is not None and (not isinstance(value, str) or not re.fullmatch(prefix + r"-[a-f0-9]{24}", value)):
                raise ValueError("助手操作对象身份不合法")
        if context.get('sector_id')is not None and(not isinstance(context['sector_id'],str)or not re.fullmatch(r'[a-z][a-z0-9_-]{0,49}',context['sector_id'])):
            raise ValueError('助手板块身份不合法')
        if context.get('etf_symbol')is not None and(not isinstance(context['etf_symbol'],str)or not re.fullmatch(r'(?:5\d{5}\.SH|1\d{5}\.SZ)',context['etf_symbol'])):
            raise ValueError('助手ETF身份不合法')
        selection = context.get("reader_selection")
        if selection is not None:
            if not isinstance(selection, dict):
                raise ValueError("需要明确来源身份")
            keys = {"subscription": {"kind", "id", "version_id"}, "evidence": {"kind", "id"}, "tracking": {"kind", "id", "evidence_id", "scan_id"}, "note": {"kind", "id"}}
            if selection.get("kind") not in keys or set(selection) != keys[selection["kind"]] or any(not isinstance(v, str) or not v or len(v) > 200 for v in selection.values()):
                raise ValueError("需要准确的已存来源版本")
        return json.loads(pack(context))

    def _finish(self, request_id, result):
        result = {**result, "handled": True, "request_id": request_id}
        with self.db() as db:
            db.execute("UPDATE requests SET status='done',result=? WHERE id=?", (pack(result), request_id))
        return result

    def _wechat_choices(self, result):
        rows = result.get("choices")
        if not rows or not result.get("search_id"):
            return result
        identifier = "agent-choice-" + secrets.token_hex(16)
        public, private = [], {}
        for row in rows[:5]:
            choice_id = secrets.token_hex(12)
            public.append({"id": choice_id, "name": row.get("name", "公众号"), "description": row.get("description", "")})
            private[choice_id] = {"search_id": result["search_id"], "candidate_id": row["candidate_id"]}
        with self.db() as db:
            db.execute("DELETE FROM choices WHERE expires < ?", (self.clock(),))
            db.execute("INSERT INTO choices(id,expires,payload,result) VALUES(?,?,?,NULL)", (identifier, self.clock() + 900, pack(private)))
        return {key: value for key, value in result.items() if key not in {"choices", "search_id"}} | {"choices": public, "continuation_id": identifier}

    def _choose(self, choice):
        if not isinstance(choice, dict) or set(choice) != {"continuation_id", "choice_id"} or any(not isinstance(v, str) or len(v) > 100 for v in choice.values()):
            raise ValueError("请重新选择公众号")
        with self.db() as db:
            row = db.execute("SELECT * FROM choices WHERE id=?", (choice["continuation_id"],)).fetchone()
            if not row or row["expires"] < self.clock():
                return {"status": "needs_input", "message": "选择已过期，请重新输入公众号名称搜索。"}
            args = json.loads(row["payload"]).get(choice["choice_id"])
            if not args:
                raise ValueError("选择项不属于这次搜索")
            if row["result"]:
                if row["selected_id"] != choice["choice_id"]:
                    return {"status": "needs_input", "message": "这次搜索已提交另一项选择；没有改选或添加其他公众号。请重新搜索后选择。"}
                return json.loads(row["result"])
            # Claim before upstream mutation. A crash never silently repeats it.
            pending = {"status": "uncertain", "message": "这个选择已提交。若未显示结果，请先检查已有订阅，不要重复添加。"}
            db.execute("UPDATE choices SET result=?,selected_id=? WHERE id=?", (pack(pending), choice["choice_id"], choice["continuation_id"]))
        result = self.sources.execute("subscribe_wechat", args)
        with self.db() as db:
            db.execute("UPDATE choices SET result=? WHERE id=?", (pack(result), choice["continuation_id"]))
        return result

    def _opencli_collect(self, args, request_id):
        platform = args["platform"]
        label = OPENCLI_PLATFORMS[platform]["label"]
        argument = args.get("query_or_url", args.get("query", ""))
        receipt = {"platform": platform, "platform_label": label, "query": argument, "items": [], "gaps": []}
        if not self.opencli_enabled:
            return {**receipt, "status": "disabled", "message": "当前工作区未启用 OpenCLI 读取。"}
        direct = wechat_article_url(argument) if platform == "weixin_opencli" else None
        query, group = ("", None) if direct else platform_parameter(platform, argument)
        directory = self.path.parent / "opencli-originals" / request_id
        try:
            result = self.opencli_collector(platform, [query] if query else [], directory,
                                           explicit_urls=[direct] if direct else [], group_id=group)
            records = result["records"]
            if len(records) > 30 or any(sha256(row["body"].encode()).hexdigest() != row.get("body_hash") for row in records):
                raise ValueError("OpenCLI 正文校验失败")
            statuses = dict.fromkeys(row["status"] for row in result.get("channel_receipts", result.get("sources", [])))
            gaps = [{"code": code, "message": MESSAGES[code]} for code in statuses if code in MESSAGES and code not in {"ok", "verified_empty"}]
            if records:
                payload = pack({"id": request_id, "platform": platform, "records": records, "requests": result.get("requests", []),
                                "channel_receipts": result.get("channel_receipts", [])})
                with self.db() as db:
                    db.execute("INSERT INTO opencli_batches VALUES(?,?,?)",
                               (request_id, payload, sha256(payload.encode()).hexdigest()))
                from backend.product.news_materials import sync_saved
                synced = sync_saved(self)
                if synced and (synced.get("status") == "index_unavailable" or synced.get("errors") or synced.get("remaining_batches")):
                    gaps.append({"code": "shared_index_pending", "message": "原件已保存，共享资料索引仍待核对。"})
            items = [{"title": row["title"], "author": row.get("publisher_reported"), "url": row.get("url"),
                      "published_at": row.get("published_at"), "published_date": row.get("published_date"),
                      "excerpt": row["body"][:240], "body_hash": row["body_hash"]} for row in records if row["body"].strip()]
            status = ("partial" if gaps else "completed") if items else "failed" if gaps else "verified_empty" if not records else "partial"
            message = f"已通过 OpenCLI 保存{len(items)}篇{label}文字材料。" if items else "本轮未取得可保存的正文。"
            return {**receipt, "status": status, "items": items, "gaps": gaps, "message": message}
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            return {**receipt, "status": "failed", "message": "OpenCLI 读取或保存未完成，本轮未自动重试。"}

    def act(self, request_id, message, context, choice=None,*,allow_model=True):
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{12,96}", request_id):
            raise ValueError("助手请求身份不合法")
        if not isinstance(message, str) or len(message) > 3000 or (not message.strip() and choice is None):
            raise ValueError("请输入不超过3000字的操作")
        context = self.validate_context(context)
        intent = {"action": "subscribe_wechat", "args": {}} if choice is not None else parse_workspace_action(message)
        fingerprint = sha256(pack({"message": message, "context": context, "choice": choice}).encode()).hexdigest()
        with self.db() as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            if row:
                if row["fingerprint"] != fingerprint:
                    raise ValueError("同一请求不能替换内容或对象")
                if row["status"] == "done":
                    return json.loads(row["result"])
                return {"handled": True, "status": "uncertain", "action": intent["action"] if intent else "pending", "message": "这个操作已提交，结果尚未确认；没有重复执行。请核对已有记录后再操作。", "request_id": request_id}
            if intent is None:
                return {"handled": False}
            db.execute("INSERT INTO requests VALUES(?,?, 'pending',?,NULL)", (request_id, fingerprint, self.clock()))
        action, args = intent["action"], intent["args"]
        try:
            if choice is not None:
                result = self._choose(choice)
            elif action == "help":
                result = {"status": "completed", "message": "可以搜索ETF板块资讯并生成日报、用 /xhs 半导体ETF 采集小红书文字讨论，也可以发RSS或公众号链接、收藏资料、查找知识库，或用 /record 记录线索。", "capabilities": CAPABILITIES}
            elif action == "opencli_collect":
                result = self._opencli_collect(args, request_id)
            elif action == "xiaohongshu_collect":
                if self.social is None:
                    result={"status":"needs_configuration","message":"独立小红书采集服务尚未接通，请检查本机工作台配置。"}
                else:
                    try:
                        result=self.social.start(args["query"],request_id,max_details=3)
                        if result.get("job"):
                            result={"status":result.get("status",result["job"]["status"]),"message":result.get("message",result["job"]["message"]),**result}
                    except ValueError as exc:
                        result={"status":"needs_input","message":str(exc)}
            elif action == 'sector_news_generate':
                code=args.get('etf_code');sector=args.get('sector_id')
                if self.news_profiles is not None:
                    config=self.news.configuration()if self.news is not None else {'configured':False,'missing':['online_news_service']}
                    if isinstance(config,dict)and config.get('configured')is False:
                        result={'status':'needs_configuration','missing':config.get('missing',[]),'message':'请先配置DeepSeek接口后生成ETF日报。'}
                    else:
                        selected,problem=self._news_target(args,context,message,prepare=allow_model)
                        if problem:result=problem
                        else:
                            try:
                                setup,setup_problem=self._news_setup(selected)
                                if setup_problem:result=setup_problem
                                elif not allow_model:
                                    result={'status':'needs_input','message':'采集配置已就绪，请确认信源和检索词后生成日报。',
                                        'open_news_setup':{'sector_id':selected['sector_id'],'label':selected['label']},'model_started':False}
                                else:
                                    job=self.news.start(selected['sector_id'],request_id,**({'settings_hash':setup['settings_hash']}if setup else {}))
                                    result={'status':job['status'],'job':job,'message':job['message']}
                            except ValueError as exc:result={'status':'needs_input','message':str(exc)}
                elif args.get('etf_target')and not args.get('sector_id')and not code:
                    result={'status':'needs_input','message':'请先把这只ETF加入自选并准备基础资料。'}
                elif code and code!='159995':
                    result={'status':'needs_input','message':'当前已配置半导体ETF（159995）的在线资讯范围；请先为这只ETF补充板块配置。'}
                else:
                    sector='semiconductor'if code=='159995'else sector or context.get('sector_id')
                    if not code and not args.get('sector_id')and context.get('etf_symbol')not in {None,'159995.SZ'}:sector=None
                    if sector is None and context.get('etf_symbol')=='159995.SZ':sector='semiconductor'
                    if sector!='semiconductor':result={'status':'needs_input','message':'请指定板块，例如“生成半导体ETF今天的资讯日报”。当前可用159995。'}
                    elif self.news is None:result={'status':'needs_configuration','message':'在线资讯服务尚未接通，请检查本机服务配置。'}
                    elif not allow_model:result={'status':'needs_input','message':'请先打开日报配置，确认信源和中英文检索词。','model_started':False}
                    else:
                        job=self.news.start(sector,request_id)
                        result={'status':job['status'],'job':job,'message':job['message']}
            elif action == "clarify":
                result = {"status": "needs_input", "message": args["message"]}
            elif action == "save_link_to_knowledge":
                saved = self.sources.execute("save_link", {key: args[key] for key in ("url", "wechat")})
                if saved.get("status") != "completed" or not saved.get("note", {}).get("id"):
                    result = saved
                else:
                    collected = self.knowledge.execute("knowledge_save", {"target": "last_note", "use_agent": args.get("use_agent", True)}, {"last_note_id": saved["note"]["id"]})
                    result = {**collected, "note": saved["note"], "note_saved": True,
                              "status": "completed" if collected.get("status") == "completed" else "partial",
                              "message": saved["message"] + collected["message"]}
            elif action.startswith("knowledge_"):
                selected_context = dict(context)
                if args.get("target") == "last":
                    selected_context["knowledge_id"] = context.get("last_knowledge_id")
                result = self.knowledge.execute(action, {key: value for key, value in args.items() if not (action == "knowledge_update" and key == "target")}, selected_context)
            else:
                result = self.sources.execute(action, args)
                if action == "search_wechat":
                    result = self._wechat_choices(result)
            return self._finish(request_id, {"action": action, **result})
        except Exception:
            return self._finish(request_id, {"action": action, "status": "failed", "message": "这个操作未完成。请核对来源、对象或本机服务状态；本次没有自动重试。"})
