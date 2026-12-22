# Changelog

All notable changes to Colab Pilot are documented in this file.
For HTTP/WebSocket API contract changes, see [contracts/CHANGELOG.md](contracts/CHANGELOG.md).

## v0.9.0 (2026-12-22)

### Added ([PR #3](https://github.com/Trovoy/colab-pilot/pull/3))

- **Opt-in daily scheduled time-window auto-grab** (default `enabled: false`):
  - Supports IANA timezones, overnight windows (`end_time < start_time`), ISO weekday filtering (`1..7`), and DST-safe local-to-UTC window resolution.
  - Enforces per-window idempotent deduplication persisted across cancellations, releases, restarts, and in-window schedule edits; aligns created task deadlines to `window_end`; handles smooth handoff when an expiring task/session completes; auto-disables on dangling deleted templates; backs off 60s on `429` throttling; and deduplicates low-balance alerts.
- **Schedule API & WebSocket event (`v0.9.0`)**: Added `GET /api/v1/scheduler/schedule`, `PUT /api/v1/scheduler/schedule` (editable while a task or session is active; requires `Idempotency-Key`), `AutoScheduleOutcome` enum, and WebSocket event `auto_schedule.updated` (`resource_id: null`). Enabling in read-only Colab mode (`PILOT_COLAB_ALLOW_ALLOCATE=false`) returns `501 unsupported`.
- **Telegram `/daily` controls**: Added `/daily`, `/daily HH:MM-HH:MM [auto|t4|l4|g4|h100|a100]`, `/daily on`, `/daily off`, inline toggle buttons, and `/status` schedule summary. Read-only mode permits inspecting status and turning daily scheduling off.
- **Contracts & frontend integration docs**: Updated `contracts/` and `docs/frontend-integration.md` to `v0.9.0` (`frontend/` UI remains unchanged in this PR).

> **Verification**: 127 backend automated tests pass (`-W error`) and Ruff checks pass locally.

## v0.8.0 (2026-12-21)

### Security, Billing Protection & Deployment Hardening ([PR #2](https://github.com/Trovoy/colab-pilot/pull/2))

- **API contract `v0.8.0`**: Added OpenAPI definitions and examples for all 9 operator session cookie and WebAuthn Passkey endpoints (`contracts/openapi.json`, `contracts/enums.json`, `contracts/examples/http.json`) plus WebSocket cookie authentication specs (`contracts/websocket.md`).
- **Ownership & auto-deploy fault isolation**: Validates deployment templates up front and isolates automatic deployment execution inside a SQLite `SAVEPOINT` so an invalid or failing template never rolls back ownership of an already-allocated paid runtime.
- **Watchdog persistence & lock protection**: Persists watchdog sync state with automatic 15-second retries, guards the runtime watchdog with an exclusive `/tmp/pilot-lease.lock` to prevent duplicate processes, and advances the hard stop alongside explicit extensions.
- **Concurrency & reconciliation guards**: Prevents concurrent scheduling and single-slot write races, supports cancellation intent during `requesting` with slot cleanup after reconciliation/release, fixes reconciliation deadlocks when unrelated external sessions exist, and enforces cooldown fallback on `429` responses without `Retry-After`.
- **Billing, idempotency & analytics safety**:
  - Hardens live `extend` with single-session ownership verification, known-rate enforcement, dual budget accounting (monotonic balance delta + rate integral to prevent mid-session top-ups from bypassing per-session CU caps), and upfront idempotency replay/conflict checks before hitting external read caches.
  - Moves idempotency validation up front for `stop` and Google OAuth flows to prevent duplicate or conflicting keys from triggering remote side effects.
  - Handles unknown rates safely as `null` in analytics and heatmap aggregation; returns `200 []` for `/sessions/{id}/logs` on read-only external sessions; cleans up temporary kernels and in-flight deployments on finish or failure.
- **WebAuthn, CSRF & Telegram hardening**: Upgrades WebAuthn with 64-slot concurrent challenges, login rate limiting (`429` + `Retry-After`), mandatory User Verification (UV), `sign_count` anti-replay protection, and `Origin`/`Sec-Fetch-Site` validation on non-Bearer writes. Telegram `/a100` now inherits the default `80000 MiB` VRAM floor.
- **Linux deployment & operational hardening**: Adds `/tmp` `tmpfs` in `docker-compose.yml`, forwards `X-Forwarded-Proto`/`X-Forwarded-For` in `deploy/nginx-web.conf`, updates `deploy/install.sh` to apply `chown :10001` and `chmod 2750` on `probes/` under privilege (preventing Linux kernel `S_ISGID` stripping) with `sudo` fallback, adds UID/GID `10001` readability and `probes/` setgid checks to `deploy/preflight.py`, and trims persisted logs to the latest 10,000 entries.

> **Verification**: 118 backend automated tests pass (`-W error`), Ruff lint/format checks pass, and Linux permission/deploy script checks pass.

## 2026-12-21 ([PR #1](https://github.com/Trovoy/colab-pilot/pull/1))

### Fixed & Improved

- **Post-allocation A100 VRAM verification**: Because Colab assignment responses omit VRAM capacity, the live scheduler now persists the pending endpoint, arms a short provisional runtime lease, probes actual hardware VRAM, and renews the lease before admitting the session—preventing qualifying A100 allocations from being rejected as unknown/0 MiB while releasing proven under-spec allocations.
- **Ambiguous allocation timeout & cancellation reconciliation**: Reconciles uncertain POST outcomes by matching the original notebook hash against fresh inventory without adopting unrelated endpoints; retains pending cancellation intent until late allocations are accounted for, requires repeated empty checks plus a matching challenge after at least 60 seconds before backing off, and rechecks expiry under the database write lock so stale polls cannot undo a claim.
- **Persistent release retries & rate-limit protection**: Persists release intent across transient errors and process restarts, requires release acknowledgment, keeps the scheduler alive during cleanup retries, and respects account cooldowns and server `Retry-After` headers.
- **Watchdog lease renewal & alerts**: Explicit session extensions now update both the runtime deadline and the watchdog lease (without letting ordinary renewals bypass the hard stop); watchdog failures are surfaced via Telegram alerts. Watchdog remains best-effort and depends on the runtime kernel and provider APIs.
- **Full Telegram GPU command support**: Derives Telegram scheduling commands dynamically from the supported GPU enum, adding `/t4` and `/l4` alongside `/g4`, `/h100`, `/a100`, and `/auto` (including duration/clock-time overrides such as `/l4 4h` or `/t4 08:00`).

> **Verification boundary**: 106 backend unit/contract tests and Ruff checks passed locally; no paid live A100 allocation was run during automated testing.

## Initial Open-Source Release (2026-12-20)

- FastAPI + AsyncIO + SQLite (WAL) single-process backend implementing `disabled`, `mock`, and `colab` modes (contract `v0.7.0`) with explicit `PILOT_COLAB_ALLOW_ALLOCATE` safety gate.
- React 19 + TypeScript + Tailwind CSS v4 Web UI with 10 pages, dark/light themes, PWA/mobile layout, HttpOnly session cookie + WebAuthn Passkey login gate, WebSocket live updates, and 7×24 multi-color attempt heatmap using the browser's IANA timezone.
- Private single-user Telegram Bot control with `PILOT_TIMEZONE` support, `/wait` queue adjustment, progress cards, and 12 granular notification toggles.
- Docker Compose deployment (`docker-compose.yml` + `deploy/integrations.yml` + `deploy/web.yml`), one-click installer (`deploy/install.sh`), preflight checks (`deploy/preflight.py`), Caddy/Cloudflare Tunnel/Nginx HTTPS guides, online SQLite backup (`deploy/backup-daily.sh`), and AI-assisted deployment runbook (`docs/ai-deploy.md`).
