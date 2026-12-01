# Narrative Radar × OpenCLI 集成规格书（前后端契约 v1.0）

> **协作分工**：
> - **后端负责人**：GPT 6.2 Sol（负责 `backend/adapters/opencli_sources.py`、各业务模块接入、`radar_server.py` 路由及后端单测）
> - **前端负责人**：Antigravity（负责 `frontend/*.js` / `dsh-plugin/src/client/*` 交互展示及前端单测、联调验收）
> - **基线提交**：`36a04c4`（`master`，工作区已保持干净）

---

## 1. 目标与不可突破红线（对齐 `AGENTS.md`）

1. **只读范围限定（7 个已核实平台）**：仅纳入以下 7 个 OpenCLI 平台的**只读（`access: "read"`）**检索与正文读取能力，**严禁接入任何写操作**（如 `weixin create-draft`、`zhihu answer`、`weibo post`、`xiaohongshu publish`、`twitter post` 等）：
   - 微信公众号（`weixin_opencli`）
   - 微博（`weibo_opencli`）
   - 小红书（`xiaohongshu_opencli`）
   - 雪球（`xueqiu_opencli`）
   - X / Twitter（`twitter_opencli`）
   - 知乎（`zhihu_opencli`）
   - 知识星球（`zsxq_opencli`）
2. **显式手动触发**：所有 OpenCLI 调用仅由用户显式点击或发送指令触发；页面加载、状态查询（`GET /api/opencli/status`）、配置读取绝不启动浏览器或发起外网请求；不新增定时任务 / cron。
3. **不绕过登录与验证码**：
   - `weixin download` 必须固定传 `--verification-timeout 0 --download-images false`。
   - `zhihu download` 必须固定传 `--download-images false`。
   - 严禁调用 `xiaohongshu download`（该命令仅下载图片/视频）。
   - 遇到登录要求、安全验证/验证码、访问拒绝或限流（`auth_required` / `access_denied` / `rate_limited` / `opencli_browser_unavailable`），**立即停止本轮批次、不自动重试**，并在 `PublicSources` 中保留既有拒访暂停账本。
4. **原文可回溯与时间轴严格分离**：
   - 每次 OpenCLI 调用的原始 stdout JSON 与导出的 Markdown 文件字节必须完整落盘至 `.private-social/...` 私有目录，并记录 `raw_sha256`、`body_hash`。
   - 仅将明确的北京时间日期时间（含时分/秒）解析为带 `+08:00` 的 `published_at`；仅日精度写入 `published_date` 且 `published_at=None`；相对时间（如“2小时前”“昨天”）保持 `published_at=None`、`published_date=None` 并保留 `published_at_reported`。绝不补午夜 `00:00:00` 或用采集时间冒充发表时间。
   - 正文标记 `body_complete=False`、`metric_eligible=False`、`research_denominator_eligible=False`、`media_processing_status="excluded_images_and_audio"`、`model_calls=0`。
5. **共享资料复用与访客隔离**：
   - 所有保存后的 OpenCLI 采集结果自动同步进 `backend/product/news_materials.py`，供日报线索、叙事跟踪扫描、预测实验已存正文检索共同复用。
   - **访客隔离**：`guest_share_server.py` 严禁暴露 `/api/opencli/*` 或触发本机 OpenCLI 执行。
6. **Windows 参数安全**：
   - 解析 `opencli.cmd` 时优先定位其同级 `node_modules/@jackwener/opencli/dist/src/main.js` 并以 `[node_exe, main_js, *args]` 直接拉起进程（`CREATE_NO_WINDOW`，绝不使用 `shell=True`），防止微信/小红书 URL 中的 `&`、`?`、`=` 或中文检索词被 `cmd.exe` 截断或注入。

---

## 2. 已核实的 7 平台 OpenCLI 命令契约（OpenCLI 2.0.3）

| 平台标识（`method_id` / `provider`） | 中文展示名 | 映射 `platform` | 检索命令（只读） | 正文/详情命令（只读，有界） | 预算上限（每轮） | 热度门槛策略 |
| --- | --- | --- | --- | --- | --- | --- |
| `weixin_opencli` | 微信公众号（OpenCLI） | `wechat` | `weixin search <query> --limit 5 --page 1 -f json` | `weixin download --url <url> --output <dir> --download-images false --verification-timeout 0 -f json` | 最多 2 词 / 3 篇正文 | 不套用社交热度门槛 |
| `weibo_opencli` | 微博（OpenCLI） | `weibo` | `weibo search <keyword> --limit 8 -f json` | 可选 `weibo comments <id> --limit 10 -f json`（前 2 篇） | 最多 2 词 / 8 条 + 2 评论 | 保留原生计数，不跨平台继承 |
| `xiaohongshu_opencli` | 小红书（OpenCLI） | `xiaohongshu` | `xiaohongshu search <query> --limit 8 --publish-time <day\|week\|anytime> -f json` | `xiaohongshu note <url_with_xsec_token> -f json` | 最多 2 词 / 3 篇详情 | 保留原生计数，不跨平台继承 |
| `xueqiu_opencli` | 雪球（OpenCLI） | `xueqiu` | `xueqiu comments <symbol> --limit 15 -f json`（无标的时 `xueqiu hot --limit 15 -f json`） | 列表即含完整 `text` 与互动数 | 最多 2 标的或 1 次热帖快照 | 日报渠道沿用 `xueqiu` 原生门槛（`comments>=10\|likes>=20\|reposts>=10`），缺失不补 0 |
| `twitter_opencli` | X / Twitter（OpenCLI） | `x` | `twitter search <query> --limit 10 --product live -f json` | 含长文时 `twitter article <id> -f json`；按需 `twitter thread <id> --limit 20 -f json` | 最多 2 词 / 10 条 | 日报渠道沿用 `x` 原生门槛（`comments>=10\|likes>=100\|reposts>=20`），缺失不补 0 |
| `zhihu_opencli` | 知乎（OpenCLI） | `zhihu` | `zhihu search <query> --limit 8 --type all -f json` | 回答用 `zhihu answer-detail <url_or_id> -f json`；专栏用 `zhihu download --url <url> --output <dir> --download-images false -f json` | 最多 2 词 / 3 篇详情 | 保留原生计数（`votes`/`comments`），不跨平台继承 |
| `zsxq_opencli` | 知识星球（OpenCLI） | `zsxq` | `zsxq search <keyword> --limit 10 [--group_id <gid>] -f json` | `zsxq topic <id> [--group_id <gid>] --comment_limit 10 -f json` | 最多 2 词 / 3 篇详情 | 保留原生计数（`comments`/`likes`），不跨平台继承 |

> **关键核验记录**（已核对本机 `node_modules/@jackwener/opencli/clis/` 源码）：
> - `zhihu answer` 是 **write** 命令，读取回答必须使用 `zhihu answer-detail` 或 `zhihu download`。
> - `xueqiu search` 搜的是股票代码而非帖子；讨论正文须通过 `xueqiu comments <SHxxxxxx|SZxxxxxx>` 或 `xueqiu hot` 获取。
> - `xiaohongshu note` 必须传入 `xiaohongshu search` 返回的带 `xsec_token` 的完整链接。

---

## 3. 统一错误码与状态码契约（前后端共享）

```text
ok                            -> 本次读取成功
verified_empty                -> 本次检索成功但返回空结果（不等于全平台无讨论）
opencli_unavailable           -> 本机未检测到 OpenCLI 可执行文件
opencli_browser_unavailable   -> OpenCLI 守护进程或 Chrome 扩展未连接
auth_required                 -> 目标平台要求登录，本轮已停止，未重试
access_denied                 -> 触发验证码/环境验证或平台拒绝访问，本轮已停止，未重试
rate_limited                  -> 平台限流，本轮已停止，未重试
timeout                       -> OpenCLI 调用超时，未自动重试
response_too_large            -> 输出或文件超过 2MB 上限
schema_error                  -> OpenCLI 输出结构与预期不符
opencli_error                 -> 其他执行失败，未自动重试
skipped_after_previous_refusal-> 同轮前序请求已拒访/限流，后续查询跳过
```

---

## 4. 后端交付契约（GPT 6.2 Sol 负责）

### 4.1 统一适配器：`backend/adapters/opencli_sources.py`
- `OPENCLI_PLATFORMS`: 7 平台元数据字典（含 `id`, `label`, `platform`, `parameter_label`, `parameter_placeholder`, `default_parameter`, `note`, `supports_daily_channel`, `supports_public_source`, `supports_forecast`）。
- `resolve_opencli_command() -> list[str] | None`：纯本地查找，零子进程/零网络。
- `opencli_local_status() -> dict`：返回：
  ```json
  {
    "available": true,
    "command_mode": "node_entry",
    "platforms": [
      {"id": "weixin_opencli", "label": "微信公众号（OpenCLI）", "platform": "wechat", "available": true, "note": "..."}
    ],
    "browser_checked": false,
    "external_requests": 0
  }
  ```
- `opencli_doctor(runner=None) -> dict`：显式调用 `opencli doctor -f json`（超时 15s），仅返回结构化连接摘要（绝不返回本机路径/Cookie/凭据）：
  ```json
  {
    "status": "ok",
    "cli_version": "2.0.3",
    "daemon_running": true,
    "extension_connected": true,
    "connectivity_ok": true,
    "checked_at": "2026-11-30T14:40:00+08:00",
    "error_code": null,
    "message": "OpenCLI 守护进程与 Chrome 扩展均已连接。"
  }
  ```
- `parse_beijing_time(raw_value) -> dict`：返回 `{published_at, published_date, publication_precision, publication_basis}`。
- `collect_platform(platform_id, queries, private_dir, *, symbol=None, target_day=None, group_id=None, max_queries=2, max_details=3, runner=None, clock=None) -> dict`：
  - 返回与 `SectorNewsChannels` / `ETFOnboarding._raw_proofs` 兼容的结构：`{sources, records, requests, _private_raw_base, model_calls: 0, channel_receipts}`。
  - 每条 `record` 含：`id, platform, source_kind, source_name, publisher_reported, original_publisher, title, url, body, body_hash, body_complete, quote_eligible, published_at, published_date, published_at_reported, publication_basis, edited_at, captured_at, available_at, engagement, query, search_excerpt, provider_rank, raw_sha256, body_fetch_status`。
- 支持 `runner` 依赖注入，保证全部单测可完全离线运行。

### 4.2 工作台状态与诊断 API（`radar_server.py`，仅所有者工作台，**严禁加入访客白名单**）
- `GET /api/opencli/status` -> 返回 `opencli_local_status()`（零子进程、零外网）。
- `POST /api/opencli/doctor`（需同源 + CSRF，空 JSON 对象 `{}`）-> 返回 `opencli_doctor()`。

### 4.3 接入点 A：ETF 日报多路补充采集与共享资料库
- `backend/product/sector_news_channels.py`：
  - `METHODS` 追加 7 项：`("authority", "xueqiu", "x", "weibo", "xiaohongshu", "subscriptions", "weixin_opencli", "weibo_opencli", "xiaohongshu_opencli", "xueqiu_opencli", "twitter_opencli", "zhihu_opencli", "zsxq_opencli")`。
  - 保留原有 6 项 `LABELS` / `DESCRIPTIONS` / `LEGACY_DESCRIPTIONS` 一字不改，确保已保存的历史冻结配置与旧测试 100% 兼容。
  - `plan()` 中 7 项 OpenCLI 方法：`automatic=True`、`status="available_not_tested" if available else "opencli_unavailable"`、`default_selected`：仅 `weixin_opencli` 在 `available=True` 时默认勾选（或全部 OpenCLI 默认不强选、由用户在设置中按需勾选？**约定：`weixin_opencli` 在 `available=True` 时 `default_selected=True`，其余 6 项社交 OpenCLI `default_selected=False` 以避免单次日报打开过多浏览器标签，用户可自由勾选保存**）。
  - `public_result()` 放宽 `len(value["methods"]) <= len(METHODS)`；保持原有 `heat_policy` 仅对 `{"xueqiu", "x", "xueqiu_opencli", "twitter_opencli"}` 生效，其余 OpenCLI 平台保留原生 `engagement` 不套用跨平台阈值。
  - `_execute()` 中所有 `*_opencli` 方法使用 `Path(sys.executable)` 启动 `sector_news_channels_worker`，超时 180s。
- `backend/product/sector_news_channels_worker.py`：
  - 接收 7 个 `*_opencli` `--method`，按冻结中文（`twitter_opencli` 支持中英）检索词与 ETF 代码（`xueqiu_opencli` 转换 `159995.SZ -> SZ159995`）调用 `collect_platform()`。
- `backend/product/etf_onboarding.py`：
  - `normalize_record()` 与 `_normalize_group()` 允许 7 个 `*_opencli` group 使用 flat `records`（上限 30 条）及对应 `platform` 值（`wechat`, `weibo`, `xiaohongshu`, `xueqiu`, `x`, `zhihu`, `zsxq`）。
- `backend/product/news_materials.py` & `backend/product/sector_news_jobs.py`：
  - `_channels_batch()` 按 `OPENCLI_PLATFORMS[method_id]["platform"]` 映射 `platform`。
  - `daily_context(scope)`：当 `weixin_opencli` 位于 `scope["collection_settings"]["channels"]["method_ids"]` 时，允许当日已核 `platform == "wechat"` 的渠道正文作为线索进入 `saved_material_leads`（仍不绕过主日报核验门控）。
  - `sector_news_jobs.py` 在写完 `channel-collection.json` 并追加事件后立即调用 `sync_saved(self.collector)`，使刚采得的公众号等资料当轮即可复用。

### 4.4 接入点 B：叙事跟踪「补充叙事资料」（`public_discussion.py` + `public_sources.py`）
- `backend/adapters/public_discussion.py`：
  - `PROVIDERS` 追加 7 个 `*_opencli` 来源（含中文 `label`、`parameter` 提示、`default`、`note`）。
  - `plan(provider, parameter)` 校验参数（1..80 字无控制字符；`zsxq_opencli` 支持 `关键词` 或 `group_id:关键词`；`xueqiu_opencli` 支持股票/ETF 代码或留空取热帖）。
  - `capture(provider, parameter)` 调用 `opencli_sources`，将原始 CLI 输出 + Markdown 封装为单个 UTF-8 JSON bytes 存入 `responses`，使 `parse(provider, kind, raw, captured_at, url)` 可 100% 离线复现并通过 `PublicSources.load()` 哈希重验！
  - `PublicSources.LABELS` 补充 `opencli_unavailable`、`opencli_browser_unavailable`、`opencli_error` 的清晰中文说明。

### 4.5 接入点 C：五日预测实验「采集来源」（`forecast_news.py` + `forecast_operations.py`）
- `FORECAST_SOURCE_LABELS` 追加：
  - `"weixin_opencli": "微信公众号（OpenCLI）"`
  - `"zhihu_opencli": "知乎（OpenCLI）"`
  - `"xueqiu_opencli": "雪球（OpenCLI）"`
- `article_identity(url)` 扩展支持 `https://mp.weixin.qq.com/s...`（归属 `weixin_opencli`，日期由正文页 `publish_time` 严格核验，不依赖 URL 路径日期）。
- `collect_configured_news()` 支持以上 OpenCLI 来源，**严格执行日期与可见时刻门控**：只有解析出精确北京时间 `published_at` 且 `published.date().isoformat() == day` 且 `published <= observed` 的文章才进入候选正文，日期不明或相对时间的条目一律记为 `unverified` 并记录原因。

### 4.6 接入点 D：研究助手主动指令（`agent_actions.py` + `radar_server.py`）
- 新增 `CAPABILITIES` 条目 `opencli_collect`（`label: "通过 OpenCLI 检索公众号与社交内容"`, `example: "/wx 半导体设备" / "/opencli zhihu AI就业"`）。
- `parse_workspace_action()` 支持：
  - `/wx <关键词或 mp.weixin.qq.com/s/... 链接>` -> `action: "opencli_collect", args: {platform: "weixin_opencli", query_or_url}`
  - `/opencli <weixin|weibo|xhs|xueqiu|x|zhihu|zsxq> <关键词>` -> `action: "opencli_collect", args: {platform, query}`
  - 明确自然语言触发词（如 `"用opencli搜索公众号 ..."` / `"读取这篇公众号文章 https://mp.weixin.qq.com/s/..."`），**绝不破坏现有普通粘贴 `mp.weixin.qq.com` 链接触发 `save_link`（`network_reads: 0`）和 `/xhs` 的既有测试！**
- `AgentActions` 执行后将结果落地到私有批次目录并同步 `news_materials`，返回固定结构：
  ```json
  {
    "handled": true,
    "action": "opencli_collect",
    "status": "completed",
    "platform": "weixin_opencli",
    "platform_label": "微信公众号（OpenCLI）",
    "query": "半导体设备",
    "items": [
      {
        "title": "文章标题",
        "author": "公众号名",
        "url": "https://mp.weixin.qq.com/s/...",
        "published_at": "2026-11-30T10:15:00+08:00",
        "published_date": "2026-11-30",
        "excerpt": "前 240 字摘录",
        "body_hash": "<sha256>"
      }
    ],
    "gaps": [],
    "message": "已通过 OpenCLI 检索微信公众号并保存 2 篇正文，已同步至共享资料库。"
  }
  ```

---

## 5. 前端交付契约（Antigravity 负责）

1. **视觉与交互约束**：严格沿用浅色 + 绿色主色板及现有六大主入口；不新增顶层导航；不破坏阅读器 DOM / 选中文本 / 滚动位置 / 播客播放器 / 未保存草稿；390px 窄屏无横向溢出；所有未受信任文本必须 `esc()` 转义且链接经 `safeLink` 校验。
2. **日报采集设置与补充材料阅读**（`frontend/sector-news-setup.js`、`frontend/collection-list.js`）：
   - 支持全部 7 个 `*_opencli` 渠道 ID、中文标签、预算说明与错误状态文案。
   - 在配置弹窗中将「OpenCLI 公众号与社交检索」与原有方式清晰分组呈现，标明需本机 Chrome 扩展在线、遇验证即停。
   - 补充材料弹窗新增各 OpenCLI 平台筛选标签页，完整展示正文、独立时间戳、原生互动数（缺失显示“未取得”，零显示“0”）及来源回执。
3. **叙事跟踪「补充叙事资料」**（`frontend/public-sources.js`）：
   - 下拉框加入全部 7 个 OpenCLI 来源及对应中文参数输入框提示，支持与既有 `sync` / `scan` 流程无缝联动。
4. **设置页 OpenCLI 连接诊断卡片**（`frontend/workspace-settings.js`）：
   - 在 `#settings/news` 中展示本机 OpenCLI 可用状态（仅调 `GET /api/opencli/status`，不启浏览器），并提供显式按钮「检查 OpenCLI 浏览器连接」（调用 `POST /api/opencli/doctor`）。
5. **研究助手回执展示**（`frontend/agent-actions.js` / `frontend/context-chat.js`）：
   - 美观渲染 `action === "opencli_collect"` 的返回卡片（平台标签、文章列表、发布时间、安全外链、缺口提示）。
6. **DSH 插件同步**（`dsh-plugin/src/client/components/DailyBriefModals.js`、`dsh-plugin/src/client/views/SettingsView.js`）：
   - 同步 7 个 OpenCLI 渠道的中文状态映射与 OpenCLI 状态摘要，并在修改后按需更新 `dsh-plugin/lib/`。

---

## 6. 联合验收清单与测试命令

- **后端必跑（GPT 6.2 Sol 交付前自测 + 总验收复跑）**：
  ```powershell
  & '.\.venv-harness\Scripts\python.exe' -X utf8 -B -m unittest `
    tests.test_opencli_sources `
    tests.test_sector_news_channels `
    tests.test_sector_news_channel_settings `
    tests.test_sector_news_channel_jobs `
    tests.test_public_sources `
    tests.test_public_sources_dispatch `
    tests.test_news_materials `
    tests.test_forecast_intake `
    tests.test_forecast_replay `
    tests.test_agent_actions `
    tests.test_guest_share
  ```
- **前端必跑（Antigravity 交付前自测 + 总验收复跑）**：
  ```powershell
  node --test `
    tests/test_opencli_frontend.cjs `
    tests/test_sector_news_channels_ui.cjs `
    tests/test_sector_news_setup.cjs `
    tests/test_public_sources_frontend.cjs `
    tests/test_agent_actions_frontend.cjs `
    tests/test_workspace_routes.cjs `
    tests/test_workspace_home_frontend.cjs `
    tests/test_workspace_bootstrap.cjs
  ```
- **汇报要求**：严格区分离线 mock 单测通过与真实本机 Chrome + OpenCLI 实测结果；不得伪造覆盖率或跳过访客隔离检查。
