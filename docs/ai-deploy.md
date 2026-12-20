# 让 AI 助手替你一键部署 Colab Pilot

你可以直接把本仓库交给任意支持终端/SSH 操作的 AI 编程助手（如 Claude Code、Codex、Cursor、Windsurf、Antigravity / T3 Code 等），让它严格按下方手册完成全部 VPS 部署、HTTPS 接入和定时备份配置。

---

## 一、复制给你的 AI 助手（一键部署提示词）

把下面这段话复制到你的 AI 助手里，只替换 `<>` 里的内容即可：

```text
请帮我部署开源项目 Colab Pilot（仓库地址：https://github.com/Trovoy/colab-pilot.git）。
先完整阅读仓库中的 docs/ai-deploy.md，并严格按其中的「AI Agent 标准执行手册」和「安全红线」执行。

我的部署信息：
- 目标机器：<本机 / ssh user@your-vps-ip>
- 安装目录：/opt/colab-pilot（如目录已存在先检查，切勿覆盖已有数据和 .env）
- 访问域名：https://<你的域名>
- HTTPS 方案：<Caddy 自动证书（域名 A 记录已指向 VPS） / Cloudflare Tunnel / 已有 Nginx>
- 是否启用 Telegram 控制：<否 / 是，我的数字 User ID 是 123456789（Bot Token 请等脚本准备好后指导我自己写入 secrets/telegram.key，不要在聊天里索要）>
- 是否先用只读模式验证：<是（推荐，PILOT_COLAB_ALLOW_ALLOCATE=false）>
- 是否配置每日定时备份：<是，每天 04:00>

执行要求：
1. 每一步先检查端口、已有 Docker 项目和现有反代配置，不要影响我 VPS 上已运行的其他服务。
2. 全程禁止打印或回显 PILOT_TOKEN、secrets/colab.key、secrets/telegram.key 或任何 OAuth 授权码。
3. 完成后给我一份精简验收清单，以及我自己查看登录 Token、备份密钥和开启抢卡开关的命令。
```

---

## 二、AI Agent 标准执行手册（Runbook）

> **致 AI Agent**：执行任何命令前，请先阅读并遵守下方 **安全红线**，不要跳过预检，也不要覆盖目标主机已有的业务容器或反代配置。

### 安全红线（必须遵守）

1. **绝不回显密钥**：不要 `cat .env`、`cat secrets/*.key`、或在回复/日志中输出 `PILOT_TOKEN`、Fernet Key、Telegram Bot Token、Cloudflare Tunnel Token 或 Google OAuth 授权码。
2. **绝不公网暴露管理端口**：后端（默认 `127.0.0.1:18765`）与 Web 容器（默认 `127.0.0.1:18766`）必须仅监听回环地址 `127.0.0.1`，只能通过 HTTPS 反向代理或 Cloudflare Tunnel 访问。
3. **绝不覆盖现有服务**：部署前检查目标目录、端口占用、已有 `colab-pilot` 容器/卷和已有反代配置；若端口冲突，通过 `--port` / `--web-port` 改用空闲高位端口（1024–65535）。
4. **单进程单副本**：不要修改 Compose 副本数，不要让多个进程共享同一个 SQLite 数据库或 Telegram Bot Token。
5. **不代用户粘贴 OAuth 授权码**：Google 两步 OAuth 必须由用户自己在浏览器访问 HTTPS 后台完成，不要要求用户在聊天中发送授权码。

---

### Step 0：环境与冲突检查

在目标 Linux 主机确认依赖和端口：

```bash
uname -a
python3 --version          # 需要 Python 3.12+（仅运行 bootstrap/preflight 时 Python 3.10+ 亦可）
docker --version
docker compose version     # 需要 Docker Compose v2
ss -ltn '( sport = :18765 or sport = :18766 )'
docker ps -a --filter label=com.docker.compose.project=colab-pilot
```

若缺少 Docker / Docker Compose v2，先按官方文档安装并确保当前用户有 Docker 执行权限后再继续。

---

### Step 1：拉取仓库并运行非交互式一键脚本

```bash
git clone https://github.com/Trovoy/colab-pilot.git /opt/colab-pilot
cd /opt/colab-pilot
chmod +x deploy/install.sh deploy/backup-daily.sh
```

**情况 A：暂不配 Telegram（最简路径）**

```bash
./deploy/install.sh \
  --non-interactive \
  --provider colab \
  --origin https://<你的域名>
```

**情况 B：启用 Telegram 通知与控制**

先只初始化配置和密钥（跳过启动），让用户自行把 BotFather Token 写入 `secrets/telegram.key`（不要在聊天中传递 Token）：

```bash
./deploy/install.sh \
  --non-interactive \
  --skip-start \
  --provider colab \
  --origin https://<你的域名> \
  --telegram-user-id <数字ID>
```

提示用户在终端私下执行：

```bash
# 用户自行在 VPS 终端执行（不要发给 AI）
umask 077 && read -rs -p "Bot Token: " T && printf '%s\n' "$T" > /opt/colab-pilot/secrets/telegram.key && unset T && echo ""
```

用户写完后，由 AI 再次运行 `./deploy/install.sh --non-interactive`（会自动修正 `secrets/` 的 UID/GID `10001` 权限、跑完 `preflight.py`、构建并启动容器、校验健康接口）。

> 说明：`deploy/install.sh` 会在 `.env` 中写入 `COMPOSE_FILE=docker-compose.yml:deploy/integrations.yml:deploy/web.yml`，后续所有运维只需在仓库根目录直接执行 `docker compose up -d` / `docker compose ps` / `docker compose logs`，无需手写多个 `-f`。

---

### Step 2：配置 HTTPS 入口（三选一）

将 `https://<你的域名>` 转发至 `http://127.0.0.1:18766`（如果改了 `--web-port`，替换为对应端口）：

#### 方案 A：Caddy（推荐，最省事，自动 HTTPS 证书）

适合域名 A/AAAA 记录已指向该 VPS 且 80/443 端口空闲的场景：

1. 安装 Caddy（参考 [Caddy 官方文档](https://caddyserver.com/docs/install)）。
2. 参考 [deploy/Caddyfile.example](../deploy/Caddyfile.example)，在 `/etc/caddy/Caddyfile` 中添加站点块（切勿覆盖已有站点）：
   ```caddyfile
   <你的域名> {
       reverse_proxy 127.0.0.1:18766
   }
   ```
3. 执行 `caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy`。

#### 方案 B：Cloudflare Tunnel（无需开放 VPS 公网 80/443 端口）

适合不想暴露 VPS 公网 IP 或防火墙全关的场景：

1. 用户在 Cloudflare Zero Trust 控制台创建 Tunnel，配置 Public Hostname `<你的域名>` → `http://127.0.0.1:18766`。
2. 在 VPS 上安装 `cloudflared`，由用户私下运行 `sudo cloudflared service install <TUNNEL_TOKEN>`（不要在聊天中粘贴 Token）。
3. 确认 `systemctl status cloudflared` 为 `active (running)`。

#### 方案 C：已有 Nginx

参考 [deploy/nginx.conf.example](../deploy/nginx.conf.example)，新增独立站点配置反代 `http://127.0.0.1:18766`（注意开启 WebSocket 升级头 `Upgrade` / `Connection`），执行 `sudo nginx -t && sudo systemctl reload nginx`。

---

### Step 3：配置每日定时备份（可选，推荐）

确认备份脚本可执行并试跑一次：

```bash
/opt/colab-pilot/deploy/backup-daily.sh
```

如试跑输出 `backup ok`，写入用户 crontab（每天 04:00 自动执行，保留最近 7 份完整性已校验的 SQLite 快照）：

```bash
(crontab -l 2>/dev/null | grep -v 'colab-pilot/deploy/backup-daily.sh'; echo "0 4 * * * /opt/colab-pilot/deploy/backup-daily.sh >> /opt/colab-pilot/backups/cron.log 2>&1") | crontab -
```

---

### Step 4：验收与移交给用户

AI 只需做以下无密钥验收检查：

1. `docker compose ps`：`backend`（`healthy`）与 `web` 均为 `Up`。
2. `curl -I https://<你的域名>` 返回 `200`（HTTPS 证书有效、页面可打开）。
3. `curl -sS https://<你的域名>/api/v1/auth/session` 返回合法 JSON（`"authenticated": false`）。

完成后把以下操作清单交给用户本人：

1. **先离线备份 `secrets/colab.key`**（丢了它无法解密已保存的 Google OAuth 凭证）。
2. **获取登录 Token**（在 VPS 本地终端查看）：
   ```bash
   grep '^PILOT_TOKEN=' /opt/colab-pilot/.env
   ```
3. 打开 `https://<你的域名>`，用 Operator Token 登录；建议立刻在「系统设置」绑定 Passkey（如 1Password / Touch ID / Face ID）。
4. 在「账号管理」完成两步 Google OAuth 授权，先在默认只读模式下核对余额与现有实例列表。
5. 确认只读模式正常后，再按需开启真实抢卡开关：
   ```bash
   sed -i 's/^PILOT_COLAB_ALLOW_ALLOCATE=false$/PILOT_COLAB_ALLOW_ALLOCATE=true/' /opt/colab-pilot/.env
   cd /opt/colab-pilot && docker compose up -d
   ```
6. 如启用了 Telegram，在 Web 后台「Telegram」页开启开关并点击「发送测试消息」验证。
