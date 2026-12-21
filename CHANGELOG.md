# Changelog

All notable changes to Colab Pilot are documented in this file.
For HTTP/WebSocket API contract changes, see [contracts/CHANGELOG.md](contracts/CHANGELOG.md).

## Unreleased (2026-12-21)

### Fixed & Improved ([PR #1](https://github.com/Trovoy/colab-pilot/pull/1))

- **Post-allocation A100 VRAM verification**: Because Colab assignment responses omit VRAM capacity, the live scheduler now persists the pending endpoint, arms a short provisional runtime lease, probes actual hardware VRAM, and renews the lease before admitting the session—preventing qualifying A100 allocations from being rejected as unknown/0 MiB while releasing proven under-spec allocations.
- **Ambiguous allocation timeout & cancellation reconciliation**: Reconciles uncertain POST outcomes by matching the original notebook hash against fresh inventory without adopting unrelated endpoints; retains pending cancellation intent until late allocations are accounted for, requires repeated empty checks plus a matching challenge after at least 60 seconds before backing off, and rechecks expiry under the database write lock so stale polls cannot undo a claim.
- **Persistent release retries & rate-limit protection**: Persists release intent across transient errors and process restarts, requires release acknowledgment, keeps the scheduler alive during cleanup retries, and respects account cooldowns and server `Retry-After` headers.
- **Watchdog lease renewal & alerts**: Explicit session extensions now update both the runtime deadline and the watchdog lease (without letting ordinary renewals bypass the hard stop); watchdog failures are surfaced via Telegram alerts. Watchdog remains best-effort and depends on the runtime kernel and provider APIs.
- **Full Telegram GPU command support**: Derives Telegram scheduling commands dynamically from the supported GPU enum, adding `/t4` and `/l4` alongside `/g4`, `/h100`, `/a100`, and `/auto` (including duration/clock-time overrides such as `/l4 4h` or `/t4 08:00`).

> **Verification boundary**: 106 backend unit/contract tests and Ruff checks pass locally; no paid live A100 allocation was run during automated testing.

## Initial Open-Source Release (2026-12-20)

- FastAPI + AsyncIO + SQLite (WAL) single-process backend implementing `disabled`, `mock`, and `colab` modes (contract `v0.7.0`) with explicit `PILOT_COLAB_ALLOW_ALLOCATE` safety gate.
- React 19 + TypeScript + Tailwind CSS v4 Web UI with 10 pages, dark/light themes, PWA/mobile layout, HttpOnly session cookie + WebAuthn Passkey login gate, WebSocket live updates, and 7×24 multi-color attempt heatmap using the browser's IANA timezone.
- Private single-user Telegram Bot control with `PILOT_TIMEZONE` support, `/wait` queue adjustment, progress cards, and 12 granular notification toggles.
- Docker Compose deployment (`docker-compose.yml` + `deploy/integrations.yml` + `deploy/web.yml`), one-click installer (`deploy/install.sh`), preflight checks (`deploy/preflight.py`), Caddy/Cloudflare Tunnel/Nginx HTTPS guides, online SQLite backup (`deploy/backup-daily.sh`), and AI-assisted deployment runbook (`docs/ai-deploy.md`).
