# Narrative Radar（叙事雷达）

> **本地 ETF 叙事金融研究工作台** —— 追踪市场叙事最早出现在哪里、后续证据如何支持或修正该解释，以及同期相关 ETF 的行情与持仓表现。所有判断均可逐字回溯至当时可见的原文、版本与哈希。

> 本仓库主体应用位于 [`outputs/narrative-radar/`](outputs/narrative-radar/) 目录（详见目录内 [README.md](outputs/narrative-radar/README.md)）。

---

## 核心特性

### 六大主工作区

| 入口 | 核心任务 | 主要产物与去向 |
| --- | --- | --- |
| **首页** | 总览上次跟踪的叙事档案、订阅更新、自选 ETF 动态与已保存的预测记录 | 直达对应档案、ETF 观察或预测日期 |
| **叙事发现** | 阅读 RSS/公众号订阅、播客节目介绍、ETF 日报与栏目日报，检索原文并记录线索 | 原文选段、听后随记、待复核叙事候选 |
| **叙事跟踪** | 维护个人观察命题、扫描共享资料库、手动补充公开/社交资料、对比跨平台立场与情绪 | 可回溯版本历史与证据快照的叙事档案 |
| **我的 ETF** | 管理自选 ETF（最多 8 只）、查看披露持仓与公司原文提及、运行五日预测实验 | 价格对照、公司提及回读、前瞻冻结与历史回放评分 |
| **知识库** | 收藏个人研究材料与链接、打标签、归档恢复，逐份控制研究助手引用权限（`use_agent`） | 权限可控的个人研究资料库 |
| **设置** | 维护订阅信源、ETF 异动阈值、日报信源清单与双语检索词、OpenCLI 连接诊断与知识库权限 | 后续采集、提醒与检索所采用的版本化配置 |

### 关键模块能力

- **统一共享资料底座（`outputs/narrative-radar/backend/product/news_materials.py`）**
  - 日报原文、多路补充渠道、RSS/Atom/WeRSS 订阅与公开来源正文统一进入派生 SQLite 索引，按正文哈希内容寻址去重，同时保留每条来源的独立 `provenance` 观测记录（发布时间、采集时间、项目可得时间）并实时执行订阅 `active` / `use_brief` / `use_narrative` 门控。
- **OpenCLI 七大平台只读检索集成（`outputs/narrative-radar/backend/adapters/opencli_sources.py`）**
  - 接入本机 OpenCLI（2.0.3+）的 **7 个只读平台**（严禁写操作）：**微信公众号**、**微博**、**小红书**、**雪球**、**X / Twitter**、**知乎**、**知识星球**。
  - 统一打通四大业务入口：**ETF 日报多路补充采集**、**叙事跟踪「补充叙事资料」**、**五日预测实验采集来源**（`weixin_opencli` / `zhihu_opencli` / `xueqiu_opencli`）、**研究助手显式指令**（`/wx`、`/opencli <platform> <query>`），并在设置页提供零副作用状态查询（`GET /api/opencli/status`）与显式连通性诊断（`POST /api/opencli/doctor`）。
- **立场、情绪与个人笔记严格分层**
  - 作者立场（支持 / 反对 / 转述 / 混合 / 无法判断）、独立 append-only 情绪复核表与个人随记互不混淆；转述不等于作者自身立场，个人收藏与未复核线索不自动进入正式研究分母（`N`）。
- **五日预测实验（`forecast_replay.py` / `forecast_operations.py`）**
  - 严格区分**历史回放**与**前瞻冻结**：归组日 `D` 后第一个交易日 **21:00 北京时间**冻结，次交易日开盘入场、持有 5 个交易日收盘，计算目标 ETF 相对沪深 300 价格指数的收益差（百分点）；冻结后迟到的正文仅进入历史回补，绝不篡改已冻结预测。
- **受控研究助手与多形态交付**
  - 模型问答与抽取统一走 `harness/` 受控只读工具链，返回原文字符偏移级引用；除独立网页工作台（`radar_server.py` + `frontend/`）外，还提供 **DeepSeek Harness 插件**（`dsh-plugin/`）、**隔离访客演示服务**（`guest_share_server.py`）与 **Ubuntu 公网限额部署方案**（`deploy/`）。

---

## 研究口径与安全红线

1. **原文可回溯与时间轴分离**：严格区分首发/可见时间（`published_at`）、采集时间（`captured_at`）、项目可得时间（`available_at`）、人工复核时间（`reviewed_at`）与预测冻结时间；日期级精度或未知时间如实保留，绝不补齐午夜时刻或以摘要冒充全文。
2. **诚实的覆盖与指标门控**：在具备固定可比信源面板与独立人工金标前，保持 A/S/G 正式生命周期指标、生产 VAD、加权业务暴露聚合与因果归因处于禁用/暂定状态；持仓公司字面提及不等同于业务暴露或收益归因。
3. **显式手动触发与防绕过**：所有外部抓取、日报生成、OpenCLI 检索均由用户显式触发（页面可见期间的自动检查仅限已授权的 `remote_https` RSS 5 分钟检查与自选 ETF 1 分钟监测）；绝不绕过登录或验证码（如 `weixin download` 固定 `--verification-timeout 0 --download-images false`），遇拒访/限流即停止且不自动重试。
4. **隐私与访客严格隔离**：本机数据与凭据保存在 `.gitignore` 忽略的 `.private-*`、`config/*.local.json`、`harness/.env.local` 中；`guest_share_server.py` 严格屏蔽全局共享资料库、私有知识库与 OpenCLI 执行接口。

---

## 快速开始

### 环境要求

- **Python 3.12+**：主工作台与单测使用 `.venv-harness`（可选独立隔离环境：数据采集 `.venv-data`、社交浏览器 `.venv-social`、X 采集 `.venv-x`）
- **Node.js 20+**：用于运行前端/插件测试及构建 `dsh-plugin`
- **OpenCLI 2.0.3+（可选）**：如需启用公众号及社交平台只读检索，需在本机安装 `opencli` 并连接 Chrome 扩展

### 启动本地研究工作台（Windows PowerShell）

先进入应用目录 `outputs/narrative-radar`：

```powershell
Set-Location outputs/narrative-radar

# 推荐开发启动方式（跳过启动时自动初始化任务，默认访问 http://127.0.0.1:8792/#overview）
& '.\.venv-harness\Scripts\python.exe' -X utf8 radar_server.py --port 8792 --no-startup-jobs

# 或使用常规启动脚本（默认端口 8773）
powershell -ExecutionPolicy Bypass -File .\启动叙事雷达.ps1
```

若需启用 DeepSeek 研究问答与在线 ETF 日报，请在本机自行维护 `outputs/narrative-radar/harness/.env.local`（已被 Git 忽略，切勿提交密钥）。

### 构建 DeepSeek Harness 插件（可选）

```powershell
Set-Location outputs/narrative-radar
node dsh-plugin/scripts/build.mjs
```

### 常用本地只读 / 运维 CLI

```powershell
Set-Location outputs/narrative-radar

# 查看共享资料库状态 / 从本地原库同步索引（零外网请求、零模型调用）
& '.\.venv-harness\Scripts\python.exe' -X utf8 news_materials_cli.py status
& '.\.venv-harness\Scripts\python.exe' -X utf8 news_materials_cli.py sync --limit 200

# 预测实验到期检查
& '.\.venv-harness\Scripts\python.exe' -X utf8 forecast_due_cli.py --help
```

---

## 离线测试与验证

所有测试均支持完全离线 / Mock 运行（零外网请求、零真实浏览器触发），请在 `outputs/narrative-radar` 目录执行：

```powershell
# 后端核心与 OpenCLI 集成离线回归（11 套，147 项）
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

# 前端工作台与 DSH 插件离线回归（9 套，129 项）
node --test `
  tests/test_opencli_frontend.cjs `
  tests/test_sector_news_channels_ui.cjs `
  tests/test_sector_news_setup.cjs `
  tests/test_public_sources_frontend.cjs `
  tests/test_agent_actions_frontend.cjs `
  tests/test_workspace_routes.cjs `
  tests/test_workspace_home_frontend.cjs `
  tests/test_workspace_bootstrap.cjs `
  dsh-plugin/tests/plugin.test.mjs
```

---

## 项目目录结构

```text
outputs/narrative-radar/
├── radar_server.py                 # 本地研究工作台主服务（HTTP API + 静态资源）
├── guest_share_server.py           # 严格隔离的访客演示服务
├── backend/
│   ├── adapters/                   # 数据源适配器（opencli_sources、etf_authoritative、public_discussion、forecast_news 等）
│   ├── product/                    # 核心业务模块（news_materials、sector_news_*、narrative_tracking、forecast_*、agent_actions 等）
│   ├── subscriptions/              # RSS/Atom/WeRSS 订阅存储、解析、更新监测与公众号导入
│   ├── narratives/                 # 叙事档案库与版本/证据关联存储
│   ├── market/                     # 行情上下文与时间对齐
│   └── text/                       # 原文偏移校验、抽取契约与本地检索
├── frontend/                       # 独立网页工作台前端（浅色 + 绿色主色板，无构建直出）
├── dsh-plugin/                     # DeepSeek Harness 宿主插件源码、构建脚本与单测
├── harness/                        # 受控模型问答、抽取与在线日报 Harness 入口
├── deploy/                         # Ubuntu 公网限额部署脚本、Nginx 配置与公开打包工具
├── config/                         # 公共实验与基线配置（*.local.json 私有配置被 Git 忽略）
├── research/                       # 文献方法口径定义（如 etf_analytics_method_v1.json）
└── tests/                          # Python 后端单元测试与 Node 前端/路由测试
```

---

## 核心文档索引

| 文档 | 内容说明 |
| --- | --- |
| [AGENTS.md](outputs/narrative-radar/AGENTS.md) | 现行研发约束、研究红线、安全边界与测试纪律 |
| [叙事雷达产品文档.md](outputs/narrative-radar/叙事雷达产品文档.md) | 产品全貌、六大入口操作口径、五日预测实验与验收场景 |
| [OPENCLI_INTEGRATION_SPEC.md](outputs/narrative-radar/OPENCLI_INTEGRATION_SPEC.md) | OpenCLI 七大只读平台集成前后端接口契约与验收清单 |
| [新闻采集统一说明.txt](outputs/narrative-radar/新闻采集统一说明.txt) | 共享新闻资料底座设计、复读校验与去重口径 |
| [跨平台主张对照说明.md](outputs/narrative-radar/跨平台主张对照说明.md) | 跨平台立场与情绪分层标注口径 |
| [预测实验与样本复现.md](outputs/narrative-radar/预测实验与样本复现.md) | 五日收益差预测实验设计、时间窗与复现步骤 |
| [叙事雷达_Antigravity交接.md](outputs/narrative-radar/叙事雷达_Antigravity交接.md) | 本地开发启动、模块索引与交接基线 |
| [deploy/README_DEPLOY.md](outputs/narrative-radar/deploy/README_DEPLOY.md) | Ubuntu 公网隔离与每日限额部署手册 |
| [AGENTS_ARCHIVE.md](outputs/narrative-radar/AGENTS_ARCHIVE.md) | 早期阶段完整决策与历史验收归档（v1–v74） |
