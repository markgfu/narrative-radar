# 叙事雷达 · 阿里云 Ubuntu 24.04 公网部署手册（方案 A）

本目录提供一套**零侵入、隐私隔离、带每日 AI 配额上限**的公网在线部署方案，适配你的阿里云 **2 vCPU / 1 GiB / Ubuntu 24.04** 服务器（`47.100.253.118`）。

## 架构与安全边界

- **Nginx (`:8080`)**：对外唯一入口，开启 Gzip 压缩、隐藏文件拦截与基础 IP 限流。
- **公网网关 (`deploy/public_web_gateway.py`, `127.0.0.1:8787`)**：
  - 所有访客打开网址即可免登录浏览全站公开页面（六大主入口、叙事跟踪、跨平台对照、ETF 分析、五日预测实验等）。
  - 首次打开自动签发匿名 `HttpOnly` 会话 Cookie 与每会话 CSRF Token，严格校验精确 `Host` + `Origin` + `X-Narrative-CSRF`。
  - AI 对话/抽取按**北京时间 00:00 自动重置**：默认每人每日 **5 次**（按 IP + 会话双限）、全站每日 **30 次**。
- **隔离工作台 (`deploy/launch_public_workspace.py`, `127.0.0.1:8788`)**：
  - 仅包含白名单公开数据，完全隔离作者本机 `.private-knowledge`、个人订阅、社交浏览器登录态和真实密钥。
- **每日限额模型中继 (`deploy/public_model_relay.py`, `127.0.0.1:8789`)**：
  - 真实 `DEEPSEEK_API_KEY` 仅存在服务器 `/etc/narrative-radar/deepseek.env`（`chmod 600`），工作台目录不可见。
  - 硬性限制每日底层模型请求（默认 60 次）与网页工具请求（默认 120 次），串行加锁防 1G 内存并发 OOM。

---

## 一、在本机打包干净的公网发布包（Windows PowerShell）

在 `outputs/narrative-radar` 目录运行：

```powershell
& '.\.venv-harness\Scripts\python.exe' -X utf8 deploy/prepare_public_bundle.py --execute
```

产物位于：`.private-share\public-deploy\narrative-radar-public.tar.gz`。

## 二、上传到阿里云服务器

先在阿里云控制台完成：
1. 点击「设置密码」并重启实例。
2. 在「防火墙」放行 **TCP 8080** 端口。

然后在本机 PowerShell 上传发布包：

```powershell
scp .\.private-share\public-deploy\narrative-radar-public.tar.gz root@47.100.253.118:/root/
```

## 三、在服务器一键部署（SSH 登录后执行）

```bash
mkdir -p /opt/narrative-radar/workspace
tar -xzf /root/narrative-radar-public.tar.gz -C /opt/narrative-radar/workspace --strip-components=1
PUBLIC_ORIGIN="http://47.100.253.118:8080" bash /opt/narrative-radar/workspace/deploy/setup_ubuntu.sh
```

## 四、填入 DeepSeek API Key 并启动服务

```bash
nano /etc/narrative-radar/deepseek.env
# 把 REPLACE_WITH_YOUR_DEEPSEEK_API_KEY 替换成你的真实 DeepSeek Key，保存退出 (Ctrl+O, Enter, Ctrl+X)

systemctl restart narrative-radar-relay narrative-radar-workbench narrative-radar-gateway
systemctl status narrative-radar-relay narrative-radar-workbench narrative-radar-gateway --no-pager
```

验证本机回环健康检查：

```bash
curl -s -H "Host: 47.100.253.118:8080" http://127.0.0.1:8080/public/status
```

确认返回 `200 OK` 后，直接在浏览器打开：`http://47.100.253.118:8080` 即可！

## 常用运维命令

- 查看实时日志：
  `journalctl -u narrative-radar-gateway -u narrative-radar-workbench -u narrative-radar-relay -f`
- 调整每日 AI 额度：编辑 `/etc/systemd/system/narrative-radar-gateway.service` 与 `narrative-radar-relay.service` 中的 `--daily-*` 参数后执行 `systemctl daemon-reload && systemctl restart narrative-radar-relay narrative-radar-workbench narrative-radar-gateway`。
- 日后绑定已备案域名 + HTTPS：用 `PUBLIC_ORIGIN="https://你的域名"` 重新运行部署脚本，并在 Nginx 上用 Certbot / Caddy 签发免费 TLS 证书即可。
