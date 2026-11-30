# 叙事雷达 · Antigravity 开发交接

更新于 2026 年 11 月 23 日。叙事雷达是「叙事金融」项目里的本地 ETF 研究工作台，用于从新闻、订阅和公开资料中跟踪叙事变化，并对照 ETF 表现。请以本机工作目录里的文件为准。

## 在这台电脑上接手

在 Antigravity IDE 打开下面的文件夹。如果使用 Antigravity 的项目管理界面，将同一个文件夹添加到项目，选择 **Local**。终端从这个目录运行。

```text
C:\Users\duoran\Documents\ChatGPT\叙事金融\outputs\narrative-radar
```

Git 根目录在上两级的 `叙事金融`。交接时分支为 `master`，最近一次提交是 `75de313`（11 月 11 日），本地仓库未配置远端。预测实验后端、部分前端脚本和测试仍是未跟踪文件，另有已跟踪文件的未提交修改。查看时同时运行 `git status --short -- .` 和 `git diff --stat -- .`，前者也能看到新增文件。直接使用现有目录即可延续这些工作。

## 启动研究工作台

先查看本机 [工作台首页](http://127.0.0.1:8792/#overview)。若服务尚未运行，在 IDE 的 PowerShell 终端执行以下命令。看到服务输出本地地址后刷新页面，结束本次服务可按 `Ctrl+C`。

```powershell
& '.\.venv-harness\Scripts\python.exe' -X utf8 radar_server.py --port 8792 --no-startup-jobs
```

`--no-startup-jobs` 跳过启动时为自选 ETF 初始化资料的步骤。`启动叙事雷达.ps1` 是另一个启动入口，默认端口为 8773，启动时采用常规初始化设置。

## 继续开发时先看哪里

| 工作内容 | 主要入口 | 已确定的口径 |
| --- | --- | --- |
| 日报与新闻采集 | `新闻采集统一说明.txt`、`backend/product/news_materials.py` | 日报、订阅和公开媒体复用同一份已保存正文，保留各自出处、首发时间、采集时间和版本。日报沿用既有信源与审核口径。 |
| 叙事跟踪与证据 | `backend/product/narrative_tracking.py`、`backend/product/narrative_comparison.py`、`frontend/narrative-tracking.js` | 立场和情绪判断可回到原文核对。已有样本的覆盖范围决定结论能解释什么。界面沿用现有浅色、绿色配色和导航框架。 |
| ETF 与预测实验 | `预测实验与样本复现.md`、`backend/product/forecast_replay.py`、`backend/product/forecast_operations.py` | 历史回放和前瞻冻结分别留痕。先核对资料可得时间、复核时间、预测冻结时间，再判断某天的资料能否计入评分。 |
| 首页与页面路由 | `radar_server.py`、`frontend/radar.html`、`frontend/radar.js` | 后端由 Python 提供 API 和前端静态资源。首页、叙事研究、ETF 观察等页面从同一服务进入。 |

项目目录的 `AGENTS.md` 记录历次决策、研究约束和阶段验收。定位具体功能时按模块名或文件名检索，再核对当前源码与测试。`.private-*`、`config/*.local.json`、`harness/.env.local` 涉及本机数据、会话或凭据，留在原位置即可接续使用。

## 本次移交的验证基线

在上述应用目录运行了以下两组测试。预测回放与共享新闻资料共 **25 项通过**，首页、路由和前端初始化共 **31 项通过**。项目虚拟环境能够加载 `radar_server.py --help`。这组检查覆盖本地开发入口；真实新闻源、模型调用与常驻网页服务需要分别验收。

```powershell
& '.\.venv-harness\Scripts\python.exe' -X utf8 -B -m unittest tests.test_forecast_replay tests.test_news_materials
node --test tests/test_workspace_routes.cjs tests/test_workspace_home_frontend.cjs tests/test_workspace_bootstrap.cjs
```
