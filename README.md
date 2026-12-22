<p align="center">
  <img src="assets/icon.svg" width="64" height="64" alt="Colab Pilot">
</p>

<h1 align="center">Colab Pilot</h1>

<p align="center">
  自托管的 Google Colab GPU 调度、实例管理、止损保护与 Telegram 远程控制面板
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License: Apache 2.0"></a>
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB.svg" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/React-19-61DAFB.svg" alt="React 19">
  <img src="https://img.shields.io/badge/Contract-v0.9.0-2563EB.svg" alt="API Contract v0.9.0">
</p>

---

> **合规与免责声明**
>
> 本项目是独立的开源自托管工具，**与 Google 或 Google Colab 无任何官方关联或背书**。
> 使用前请务必遵守 [Google Colab 服务条款](https://research.google.com/colaboratory/tos_v6.html) 与 [FAQ](https://research.google.com/colaboratory/faq.html)。本项目**不支持也不鼓励**绕过配额限制、脚本保活、多账号轮换或向公网提供公共服务。付费订阅不保证特定 GPU 型号容量，产生的 Compute Units（CU）费用与使用风险由操作者自行承担。

---

## 核心特性

- **多卡顺位与定时时间窗自动调度**：支持 `T4 / L4 / G4 / A100 / H100` 单卡或拖拽多卡优先级轮询、并发写入单槽保护、分配后实际显存核验（A100 默认 `80000 MiB` 门槛，Telegram `/a100` 同步继承）、退避抖动与账号限流冷却（尊重服务端 `Retry-After` 并在缺失时兜底冷却）、暂停/恢复/取消、超时与取消状态核对（reconciling）、持久化释放重试与重启恢复；内置可选「每日定时时间窗自动抢卡」（默认关闭，支持 IANA 时区、跨零点窗口、按星期筛选、DST 夏令时安全折算与每窗口幂等去重）。
- **Telegram 私聊远程操控**：严格绑定单个白名单私聊用户 ID，支持查看状态与余额、发起全系 GPU 抢卡（`/t4` `/l4` `/g4` `/h100` `/a100` `/auto`，支持如 `/a100 6h`、`/auto 08:00`）、配置每日定时时间窗（`/daily`）、动态调整排队截止时间（`/wait`）、实时进度卡片、一键接管（Claim）、延长时长、停止实例及 12 项细粒度事件与看门狗异常通知。
- **多重止损、计费保护与所有权隔离**：严格区分 Pilot 自有实例（`ownership=pilot`）与外部实例（只读不误停）；SQLite `SAVEPOINT` 隔离自动部署异常防回滚已付费归属；延长运行（`extend`）采用单调余额差 + 费率积分双口径核算；支持无人认领自动释放、最长运行时间、余额保护阈值、部署失败释放、持久化释放重试，以及带文件锁防重与每 15s 自动重试的 Watchdog 尽力保护。
- **现代化 Web 管理面板（10 个页面）**：React 19 + TypeScript + Tailwind CSS v4，支持深浅双主题、iOS/移动端 PWA 适配、WebSocket 实时事件同步、全屏登录门禁（Operator Token、HttpOnly 会话 Cookie 与强制 UV / 防重放的 WebAuthn Passkey，含登录限流与非 Bearer 写请求 `Origin`/`Sec-Fetch-Site` 校验）。
- **7×24 成功率热力图与数据分析**：按单次尝试（成功 vs `capacity_exhausted`）统计各时段各型号 GPU 抢卡成功率，排除网络/限流/授权噪音，自动匹配浏览器 IANA 时区，支持按 GPU 筛选与多色分档显示。
- **模板化部署计划**：内置 `clean / jupyter / comfyui / llama_cpp` 模板与 JSON Schema 表单、7 阶段部署进度与重部署路径，未信任第三方插件默认锁定为只读草稿。
- **安全优先的三模式隔离**：默认 `disabled` 模式；`mock` 模式提供完整前后端仿真（零真实计费）；`colab` 模式默认只读，需显式设置 `PILOT_COLAB_ALLOW_ALLOCATE=true` 才开放真实申请。

---

## 界面预览（Mock 模式截图）

| 概览仪表盘 | 多卡顺位 GPU 调度 |
| :---: | :---: |
| ![概览仪表盘](assets/screenshots/dashboard.png) | ![GPU 调度](assets/screenshots/scheduler.png) |

<p align="center">
  <strong>7×24 小时各时段申请成功率多色热力图与 GPU 统计</strong><br/>
  <img src="assets/screenshots/analytics-heatmap.png" alt="7×24 申请成功率热力图" width="100%">
</p>

---

## 系统架构

```mermaid
flowchart LR
    Web["Browser / PWA<br/>(React 19 + Vite)"] -->|HTTPS| Proxy["Reverse Proxy /<br/>Cloudflare Tunnel"]
    TG["Telegram Private Chat<br/>(Single Allowlisted User)"] <-->|Long Polling| Backend
    Proxy --> Nginx["Web Container<br/>(Nginx 127.0.0.1:18766)"]
    Nginx -->|/api/v1 & /api/v1/ws| Backend["Backend Container<br/>(FastAPI + AsyncIO 127.0.0.1:18765)"]
    Backend --> DB[("SQLite WAL<br/>(/data/*.sqlite)")]
    Backend --> Secrets[("Read-Only Secrets<br/>(/run/pilot/*.key)")]
    Backend <-->|google-colab-cli 0.8.1| Colab["Google Colab API"]
```

---

## 技术栈

| 模块 | 主要技术 |
| --- | --- |
| 后端 | Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, SQLite (WAL), AsyncIO, aiogram 3, WebSockets, cryptography (Fernet), py_webauthn, `google-colab-cli==0.8.1` |
| 前端 | React 19, TypeScript 6, Vite 8, Tailwind CSS v4, Radix UI, TanStack Query v5, React Router v7, Zustand v5, Recharts v3, Vitest, ESLint 10 |
| 部署 | Docker Compose v2, Nginx unprivileged, 只读根文件系统 + `cap_drop: [ALL]` + UID `10001` |

---

## 快速开始（本地 Mock 模式，零真实费用）

推荐先用 `mock` 模式体验完整界面与调度流程，不会连接 Google 或产生任何费用。

### 1. 启动后端

**Windows (PowerShell)**：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r backend/requirements-dev.txt
$env:PILOT_PROVIDER = "mock"
$env:PILOT_ORIGIN = "http://localhost:5173"
$env:PILOT_TOKEN = .\.venv\Scripts\python -c "import secrets; print(secrets.token_hex(32))"
Write-Host "Operator Token: $env:PILOT_TOKEN"
.\.venv\Scripts\python -m uvicorn main:create_app --factory --app-dir backend --host 127.0.0.1 --port 8000 --no-access-log
```

**Linux / macOS**：

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt
export PILOT_PROVIDER=mock
export PILOT_ORIGIN=http://localhost:5173
export PILOT_TOKEN=$(.venv/bin/python -c "import secrets; print(secrets.token_hex(32))")
echo "Operator Token: $PILOT_TOKEN"
.venv/bin/python -m uvicorn main:create_app --factory --app-dir backend --host 127.0.0.1 --port 8000 --no-access-log
```

### 2. 启动前端（需要 Node.js >= 20）

```bash
cd frontend
npm ci
# 联调本地后端（Vite 已内置 /api/v1 与 /api/v1/ws 代理到 localhost:8000）
VITE_USE_MOCK=false npm run dev
```

打开 `http://localhost:5173`，输入终端打印的 `Operator Token` 即可登录。  
若只想纯前端离线预览（无需启动后端），直接运行 `npm run dev`（默认使用 `frontend/.env.development` 中的 `VITE_USE_MOCK=true`）。

---

## 生产部署（VPS + Docker Compose + HTTPS）

> 生产环境**必须**通过 HTTPS 域名访问，以启用 HttpOnly Secure 会话 Cookie、WebSocket 精确 Origin 校验与 WebAuthn Passkey。后端与 Web 容器均默认仅绑定 `127.0.0.1`。

### 方式一：让 AI 助手一键替你部署（最省事）

如果你正在使用 Claude Code、Codex、Cursor、Windsurf、Antigravity / T3 Code 等带终端能力的 AI 助手，直接把下面的提示词复制给它即可自动完成环境检查、密钥权限配置、容器构建、HTTPS 反代和定时备份（完整 AI 执行手册见 [docs/ai-deploy.md](docs/ai-deploy.md)）：

```text
请帮我部署开源项目 Colab Pilot（https://github.com/Trovoy/colab-pilot.git），先完整阅读 docs/ai-deploy.md 并严格按其中的「AI Agent 标准执行手册」和「安全红线」执行。
目标机器：<本机 / ssh user@your-vps-ip>，安装目录：/opt/colab-pilot，
访问域名：https://<你的域名>，HTTPS 方案：<Caddy / Cloudflare Tunnel / Nginx>，
Telegram：<暂不启用 / 启用，数字 User ID 为 ...>，先用只读模式验证并配置每日备份。
全程不要打印或索要任何 Token、密钥或 OAuth 授权码。
```

### 方式二：Linux 一键安装脚本（3 步手动部署）

```bash
git clone https://github.com/Trovoy/colab-pilot.git /opt/colab-pilot
cd /opt/colab-pilot
./deploy/install.sh
```

脚本会自动引导填写域名与可选 Telegram ID，生成高强度 `PILOT_TOKEN` 与 `secrets/colab.key`，自动设置容器 UID/GID `10001` 权限，在 `.env` 中写入 `COMPOSE_FILE`（之后直接 `docker compose up -d` / `docker compose logs` 即可，不用再手写多个 `-f`），执行预检并启动后端与前端容器。

> 默认 `PILOT_COLAB_ALLOW_ALLOCATE=false`（只读模式）。建议先离线备份 `secrets/colab.key`，登录后在只读模式下完成 Google OAuth 并核对余额，确认无误后再将 `.env` 中 `PILOT_COLAB_ALLOW_ALLOCATE` 改为 `true` 并执行 `docker compose up -d`。

### 配置 HTTPS 入口（三选一）

将你的 HTTPS 域名反代到 `http://127.0.0.1:18766`（Nginx Web 容器会自动将 `/api/v1` 和 `/api/v1/ws` 转发至后端）：

- **Caddy（最简，3 行自动申请 HTTPS 证书）**：参考 [deploy/Caddyfile.example](deploy/Caddyfile.example)
- **Cloudflare Tunnel（无需开放公网 80/443 端口）**：在 VPS 安装 `cloudflared` 指向 `http://127.0.0.1:18766`，见 [docs/operations.md](docs/operations.md)
- **Nginx + TLS / mTLS**：参考 [deploy/nginx.conf.example](deploy/nginx.conf.example) 与 [docs/operations.md](docs/operations.md)

### 每日定时备份

仓库提供基于 SQLite 在线备份 API 的 [deploy/backup-daily.sh](deploy/backup-daily.sh)（自动识别所在仓库目录）和 [backend/backup.py](backend/backup.py)，可通过 crontab 每日定时执行备份并校验完整性，详见 [docs/operations.md](docs/operations.md)。

---

## Telegram Bot 配置与常用指令（可选）

Bot 仅响应绑定的**单个私聊用户 ID**，无需配置 Webhook（内置长轮询）。

1. **创建专属 Bot**：在 Telegram 找 `@BotFather` 发送 `/newbot`，获取 Bot Token（切勿与其他服务共用同一个 Token）。
2. **获取数字 User ID**：给 `@userinfobot` 或 `@raw_data_bot` 发消息，记录自己的纯数字 `id`。
3. **写入配置**：运行 `./deploy/install.sh` 时按提示填入 User ID 与隐藏输入 Token（或写入 `.env` 的 `PILOT_TELEGRAM_USER_ID` 与 `secrets/telegram.key`），可按需在 `.env` 中通过 `PILOT_TIMEZONE` 设置时区（默认 `Asia/Taipei`）。
4. **启用轮询**：登录 Web 后台进入 **Telegram** 页，手动打开总开关并点击 **发送测试消息** 验证（关闭状态不会轮询）。

| 指令 | 说明 |
| --- | --- |
| `/status` · `/balance` | 查看余额、当前速率、排队任务与运行实例状态 |
| `/auto` · `/t4` · `/l4` · `/g4` · `/h100` · `/a100` | 按默认顺位或指定型号发起自动抢卡 |
| `/a100 6h` · `/auto 08:00` | 指定单次任务的排队时长或截止时刻（支持 `PILOT_TIMEZONE`） |
| `/daily` · `/daily 01:00-07:00 a100` · `/daily on/off` | 查看、设置或开关每日定时时间窗自动抢卡（支持跨零点窗口与内联开关按钮） |
| `/wait 3h` · `/wait 21:30` | 在排队中动态延长或修改截止时间（也可直接点进度卡片按钮） |
| `/cancel` | 取消当前排队中的申请任务 |
| `/extend 10` · `/stop` | 延长 Pilot 自有实例运行时长（分钟）或立即释放停机 |
| 卡片内联按钮 | 抢卡成功后直接点击 **接管（Claim）**、**延时** 或 **停止** |

> 注：只读模式（`PILOT_COLAB_ALLOW_ALLOCATE=false`）仅开放 `/help`、`/status`、`/balance` 及 `/daily`（仅查看与 `/daily off`）；`/deploy` 指令目前仅在 `mock` 模式可用。

---

## 开发与测试

```bash
# 后端：校验 OpenAPI 契约、运行全部测试与代码检查
.venv/bin/python backend/contract.py
.venv/bin/python -m pytest backend -q
.venv/bin/python -m ruff check backend

# 前端：类型检查、ESLint、单元测试与生产构建
cd frontend
npm run typecheck
npm run lint
npm run test
npm run build
```

---

## 已知限制与边界

- **单进程单节点**：SQLite 仅支持单进程、单副本访问，切勿让多个 Worker 同时挂载同一个数据库或使用同一个 Telegram Bot Token 轮询。
- **GPU 与显存选择**：受上游 Colab API 限制，分配前无法直接指定 A100 显存规格；若配置了最低显存阈值（如 A100 `80000 MiB`，Telegram `/a100` 默认继承），Pilot 会在分配后探测实际显存，不达标时自动释放并重试（探测前已分配实例可能产生少量 CU 消耗；目前自动化校验覆盖 127 项后端测试与 11 项前端测试，收费 A100 真实分配仍需操作者自行实测）。
- **每日定时时间窗入口**：每日定时抢卡（`v0.9.0`）目前可通过 Telegram `/daily` 指令或 HTTP API（`GET/PUT /api/v1/scheduler/schedule`）配置，Web 界面表单待前端后续集成。
- **看门狗与释放保护**：看门狗续期、超期释放与释放重试属于尽力保护（依赖运行时内核与远端管理 API），不能替代操作者对账单和在线实例的直接监控。
- **账单与指标**：CU 消耗与速率为估算/采集值，**不构成精确账单**；探针硬件指标在未配置 opt-in SSH 采集时为不可用。
- **Telegram 真实模式能力**：真实 `colab` 模式下支持查状态/余额、发起排队、`/wait`、认领、延时、停止与取消；`/deploy` 命令目前仅在 `mock` 模式开放。
- **应用部署模板**：ComfyUI / llama.cpp / Jupyter 模板需要预先准备模型文件，第三方未信任插件（如 MiniMax H3）默认禁止直接执行；切勿将 Jupyter、SSH 或模型端口直接暴露到公网。
- **跨端接管**：通过 Pilot 认领实例仅表示由操作者确认保留该运行实例，不等于自动在桌面端 Playground 中复用连接状态。

---

## 文档索引

- [项目更新记录（Changelog）](CHANGELOG.md)
- [让 AI 助手一键部署指南（含提示词与 Runbook）](docs/ai-deploy.md)
- [架构与设计边界](docs/architecture.md)
- [Google OAuth、Telegram 与部署模式说明](docs/integrations.md)
- [私有访问、生产部署、HTTPS 与备份运维](docs/operations.md)
- [前端集成与交互规范](docs/frontend-integration.md)
- [OpenAPI 契约](contracts/openapi.json) · [WebSocket 协议](contracts/websocket.md) · [契约变更日志](contracts/CHANGELOG.md)

---

## 第三方组件与许可证

本项目采用 **[Apache License 2.0](LICENSE)** 开源。

核心上游依赖及参考：
- [google-colab-cli](https://github.com/googlecolab/google-colab-cli) — Apache-2.0
- [FastAPI](https://github.com/fastapi/fastapi) / [React](https://github.com/facebook/react) / [aiogram](https://github.com/aiogram/aiogram) 等详见 [backend/requirements.txt](backend/requirements.txt) 与 [frontend/package.json](frontend/package.json)

---

## Star History

<a href="https://www.star-history.com/#Trovoy/colab-pilot&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=Trovoy/colab-pilot&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=Trovoy/colab-pilot&type=Date" />
   <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=Trovoy/colab-pilot&type=Date" />
 </picture>
</a>
