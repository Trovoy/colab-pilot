# Google and Telegram integration

## Operating modes

- disabled is the default. No database, OAuth or bot polling.
- mock uses mock.sqlite. Only synthetic resources can be managed.
- colab uses colab.sqlite and imports the pinned `google-colab-cli==0.8.1` Python package. By default (`PILOT_COLAB_ALLOW_ALLOCATE=false`), it runs read-only: only Google profile, usage and inventory reads are permitted, and discovered assignments remain external/read-only. Setting `PILOT_COLAB_ALLOW_ALLOCATE=true` explicitly enables live Pilot-managed GPU allocation, claim/extend/stop lifecycle controls, watchdog protection and deployment paths for Pilot-owned sessions. External sessions always remain strictly read-only.

One process and one replica per database. Never point multiple polling processes at a bot. Use an HTTPS origin behind a trusted reverse proxy or local loopback. Disable request body, query, authorization and debug logging. Set PILOT_ORIGIN to the exact browser origin for WebSocket access. Require a unique operator token. Never reuse it as a Google encryption key.

## Deployment inputs

Use the root Compose file plus deploy/integrations.yml for file secrets. Compose resolves ./secrets relative to the root Compose file. Create a dedicated directory with no unrelated credentials. Grant only the operator and container UID 10001 read access. Use a private volume for /data. Put a fresh Fernet key in secrets/colab.key for colab mode. The following command creates a new file only, from the repository root after installing dependencies.

```sh
python -c "from pathlib import Path; from cryptography.fernet import Fernet; p=Path('secrets'); p.mkdir(exist_ok=True,mode=0o700); f=(p/'colab.key').open('xb'); f.write(Fernet.generate_key()); f.close()"
```

Keep this key separate from snapshots. Back it up securely before login. A lost or incorrect key makes persisted credentials unreadable. Never replace the key while an account is connected. Use PILOT_KEY_FILE=/run/pilot/colab.key inside Compose. For a host process pass an absolute host path instead.

Optional Telegram credentials go in secrets/telegram.key as one line. Set PILOT_BOT_TOKEN_FILE=/run/pilot/telegram.key and PILOT_TELEGRAM_USER_ID to one positive numeric user ID. Leave both unset to disable. The bot file takes precedence over the host-only PILOT_BOT_TOKEN environment fallback. Restrict permissions on .env and all secret files. Run `docker compose -f docker-compose.yml -f deploy/integrations.yml config --quiet` (or `python3 deploy/preflight.py --integrations --web`) before starting. The secrets mount is read-only.

## Google login

With PILOT_PROVIDER=colab, use a fresh Idempotency-Key for each POST and the management Bearer token for all requests. POST /api/v1/auth/google/start. Open authorization_url in the operator's browser, check the scopes, then submit the single-use code and flow_id to POST /api/v1/auth/google/complete over HTTPS. Do not paste codes into chat. Each new start supersedes the current pending flow. Pending PKCE verifiers live in memory for five minutes. After a restart or failed exchange start a new flow. Only one account can be linked. Reauthorize the same account to replace expired credentials.

The adapter uses [Google Colab CLI](https://github.com/googlecolab/google-colab-cli) 0.8.1, its packaged installed-app configuration, remote redirect and the openid, userinfo.email and colaboratory scopes. Google-issued permissions may be broader than the read-only operations exposed by this service. Check the consent screen before accepting. The CLI Python API is internal. Retest the adapter before changing the dependency. Upstream debug logging is suppressed. No access to the desktop CLI keyring or sessions.json is needed.

GET /api/v1/accounts and /api/v1/sessions share a 15-second snapshot. A failed query returns an error. A 429 pauses subsequent reads for Retry-After. Account rate is provider_reported. Individual rates, region and uptime remain unknown. VRAM is unavailable without [opt-in SSH sampling](operations.md). Session IDs are derived opaque identifiers. Remote connection credentials are never returned. POST /api/v1/accounts/{id}/logout removes the local encrypted credential record. It does not revoke the Google grant, wipe backups or disconnect external runtimes. Revoke the app in Google Account settings if needed.

## Telegram

Use a dedicated bot without a webhook. PUT /api/v1/telegram with {"enabled":true} explicitly starts polling when configured. The setting survives restart in the mode-specific database. Disable with {"enabled":false}. Polling accepts only the configured private chat and sender, rejects stale messages and callbacks, and stores the update offset to prevent replay. The callback target must match the current session. Notifications are best effort and may repeat after interrupted delivery.

Mock supports `/start` `/help` `/status` `/balance` `/t4` `/l4` `/g4` `/h100` `/a100` `/auto` `/daily` `/wait` `/cancel` `/stop` `/extend 10` `/deploy` `/logs` and inline claim, extend, deploy and stop. Claim before manual deployment. `/deploy` uses the default supported simulation template. Read-only Colab mode (`PILOT_COLAB_ALLOW_ALLOCATE=false`) restricts commands to help, status, balance, and read/disable-only `/daily` (`/daily` and `/daily off`). When `PILOT_COLAB_ALLOW_ALLOCATE=true`, live allocation, `/daily` (`HH:MM-HH:MM [auto|t4|l4|g4|h100|a100]`, `on`/`off`, and inline toggle), `/wait`, cancel, claim, extend and stop are enabled for Pilot-owned sessions, while `/deploy` remains disabled in live Colab mode.

In mock mode or with Colab allocation enabled, use `/t4 2h`, `/l4 4h`, `/a100 6h`, `/g4 12h`, `/h100 90m` or `/auto 08:00` to override the queue deadline for one task. Clock-time arguments (`HH:MM`) use `PILOT_TIMEZONE` (any valid IANA timezone, defaulting to `Asia/Taipei`) and roll forward to tomorrow if already reached. While queued, waiting or paused, `/wait 3h` adds three hours to the existing deadline and `/wait 08:00` replaces it. Use `/wait` for a reply prompt or the progress card for quick adjustments. Queue changes leave runtime limits unchanged. Use `/extend` for running sessions.

## Watchdog

`backend/watchdog.py` provides a best-effort runtime watchdog that monitors an owner-bound deadline on Pilot-owned sessions and invokes [google.colab.runtime.unassign](https://github.com/googlecolab/colabtools/blob/main/google/colab/runtime.py) when unclaimed or expired. When a VRAM floor applies, a short provisional lease is armed before hardware probing and renewed before session admission. Explicit extensions update both the runtime deadline and the watchdog lease, while ordinary renewals retain the prior deadline on missed updates and cannot exceed the hard stop. Watchdog failures are reported via Telegram, and persisted release requests are retried across transient errors and restarts while respecting account cooldowns and `Retry-After`. Because network partitions or upstream outages cannot be fully simulated across all failure modes, treat watchdog protection as best-effort rather than an absolute billing guarantee, and always monitor active sessions and billing directly.

## Verification boundary

Tests use local transport substitutes, isolated databases and a fake Telegram sender. No live authorizations, Google queries, Telegram messages or runtime allocations are part of the test suite. Live OAuth consent for a reduced scope set, cross-device reuse, container permissions and billing behavior all remain unverified.

## Deployment verification boundary

Mock deployments validate a configuration snapshot, build a fixed argument vector and record simulated stage transitions. No package installation, model download, subprocess, application health request or tunnel occurs. The clean template completes synchronously. Other supported simulations advance one stage per scheduler tick. The session deadline takes precedence over progress. A process restart resumes the persisted simulation only. Never apply this replay mechanism to real side effects without checking remote state.

Launch arguments follow the [ComfyUI CLI](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy/cli_args.py), [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) and [Jupyter Server configuration](https://jupyter-server.readthedocs.io/en/latest/other/full-config.html). They have not been executed on Colab. Before live deployment verify pinned application versions, authentication, protected loopback access, model availability and service-specific health probes.

Run python backend/plugin_inspect.py DIRECTORY to inventory a local Playground API 1 package. The inspection reads plugin.toml and worker.py only, with size limits. It never imports worker code or grants trust. Reported capabilities describe possible runtime access. The wildcard address heuristic alone cannot establish safety. Inspection of MiniMax H3 Studio 0.3.1 at 90be3bd found hf_token, seven inputs, five stages, ports 8189 and 8188, and a wildcard address. Keep the plugin disabled.
