# Contract changes

## 0.9.0 - 2026-12-22

Adds opt-in daily scheduled time-window GPU auto-grab (default `enabled: false`). Existing routes and the 12 Telegram notification keys remain unchanged.

- `GET /api/v1/scheduler/schedule` returns `AutoSchedule` (configuration plus server-computed `active_now`, `current_window_start`/`end`, `next_window_start`/`end`, and last trigger/skip audit fields).
- `PUT /api/v1/scheduler/schedule` accepts `AutoScheduleInput` (`enabled`, IANA `timezone`, `start_time` / `end_time` as `HH:MM`, `weekdays` ISO `1..7`, optional `policy` override, optional `template_id`) and returns `AutoSchedule`. Editable even while a task or session is active; requires `Idempotency-Key`.
- Adds `AutoScheduleOutcome` enum (`triggered`, `skipped_busy`, `skipped_readonly`, `skipped_no_account`, `skipped_blocked`, `skipped_error`) and WebSocket `EventType` value `auto_schedule.updated` (`resource_id: null`).
- Overnight windows (`end_time < start_time`) span into the next local calendar day keyed to `start_time`'s weekday and handle DST transitions. `start_time == end_time` and duplicate weekdays return `422 invalid_request`.
- Each window triggers at most once (persisted across cancels, releases, toggles, and restarts) and caps the created task's `deadline` to `window_end`. Active manual tasks, owned sessions, or external Colab sessions mark `skipped_busy` without double-allocating.
- In read-only Colab mode (`PILOT_COLAB_ALLOW_ALLOCATE=false`), `GET` and `PUT` with `enabled: false` succeed; `PUT` with `enabled: true` returns `501 unsupported`.

## 0.8.0 - 2026-12-21

Document the nine existing session and WebAuthn routes and the pilot_session cookie. These routes do not require Idempotency-Key. Public operations declare security: []. Send browser writes from PILOT_ORIGIN. Passkeys require user verification. Login throttling returns 429 with Retry-After. Analytics returns null for an unknown CU estimate. A live extension can return 409 rate_unknown or low_balance. Cancellation during allocation retains the slot until reconciliation or release finishes.

## 0.7.0 - 2026-12-20

GET /analytics adds optional metric (tasks by default), timezone (any valid IANA timezone, UTC by default) and gpu. For the heatmap use `?group_by=weekday_hour&metric=attempts&timezone=<IANA>&limit=168`. Each completed successful or capacity-exhausted attempt counts once in its local start hour, including retries on active tasks. Other outcomes are excluded. Average wait measures successful attempt duration in this mode. GPU filters use requested GPU for attempts, first priority for tasks and actual GPU for session usage.

## 0.6.0 - 2026-12-20

Backward-compatible operator session cookie and WebAuthn Passkey authentication. Existing Bearer Token headers remain supported.

- Public auth endpoints (exempt from Bearer/Cookie check):
  - `GET /api/v1/auth/session` -> `{authenticated, method, passkey_registered, passkey_supported, rp_id}`
  - `POST /api/v1/auth/session/login` (`{token}`) -> sets 7-day `HttpOnly; Secure; SameSite=Strict` `pilot_session` cookie (Path `/api/v1`)
  - `POST /api/v1/auth/session/logout` -> revokes cookie session
  - `POST /api/v1/auth/passkey/login/options` -> WebAuthn `PublicKeyCredentialRequestOptions` JSON
  - `POST /api/v1/auth/passkey/login/verify` (`{credential}`) -> verifies assertion and sets `pilot_session` cookie
- Authenticated Passkey management endpoints:
  - `POST /api/v1/auth/passkey/register/options` -> WebAuthn `PublicKeyCredentialCreationOptions` JSON
  - `POST /api/v1/auth/passkey/register/verify` (`{credential, label}`) -> registers Passkey
  - `GET /api/v1/auth/passkeys` -> `{total, items: [{id, label, created_at, last_used_at}]}`
  - `DELETE /api/v1/auth/passkeys/{id}` -> removes Passkey
- WebSocket `/api/v1/ws` first frame now accepts `{"type":"authenticate","use_cookie":true,"after"?:number}` in addition to `token`.


## 0.5.0 - 2026-12-20

49 HTTP operations. Existing paths and WebSocket events are unchanged.

- POST /api/v1/scheduler/preflight takes Schedule and returns a non-binding Preflight. Mock and read-only Colab modes support this check. Colab always reports allowed=false.
- GET /api/v1/scheduler/tasks/{id}/attempts returns AttemptRecordPage, newest first. Older tasks may have incomplete attempt history.
- PUT /api/v1/settings also persists local configuration in Colab mode. No setting enables real allocation. Reporting 429 now includes retry_after_seconds and Retry-After.


## 0.4.0 - 2026-12-20

Metrics.source is an optional response field with unavailable, mock and operator_ssh values. Strict clients must regenerate response models. A missing source is unknown. Use health.provider to identify legacy mock snapshots. Percentages are constrained to 0 through 100 and VRAM uses MiB. Existing routes and WebSocket events are unchanged. No SSH credentials, hostnames or port controls are accepted through the HTTP API.


## 0.3.0 - 2026-12-20

47 HTTP operations. Existing request bodies and paths are unchanged. Extend strict WebSocket decoders before rollout.

- GET /api/v1/templates/{id}/plan returns DeploymentPlan for a saved mock template. The preview is descriptive only.
- POST /api/v1/deployments/{id}/cancel cancels a running simulation. A cancelled deployment leaves its session active or unclaimed. Use a separate explicit stop to release it.
- EventType adds deployment.updated and deployment.cancelled. Refresh detail and dashboard snapshots. Telegram Notification keys remain unchanged.
- Mock now advertises deployable for clean, comfyui, llama_cpp and jupyter. Three application simulations return running and advance in the background. MiniMax H3 remains blocked.


## 0.2.0 - 2026-12-20

45 HTTP operations. Existing paths and request formats remain valid. Regenerate strict response types before rollout. Clients rejecting extra response properties must allow Deployment.stages and Telegram.events, including nested deployments. Older stored deployment snapshots have an empty stage list. WebSocket frames and event names are unchanged.

- GET /api/v1/analytics accepts group_by=weekday_hour. Pass limit=168 for all UTC cells in one request. Other list endpoints keep their original limits.
- GET /api/v1/plugins/schemas returns paged Pilot form definitions. Optional kind filter. Mock can save all five built-in templates. Only clean is deployable in simulation.
- Deployment.stages adds ordered stage snapshots. A skipped stage has no execution times.
- GET and PUT /api/v1/telegram include a notification preference map. PUT still requires enabled. Missing event keys keep their previous settings.
- POST /api/v1/telegram/test sends one fixed message to the configured recipient only. Requires an enabled bot and Idempotency-Key. In mock mode the Telegram transport can still be real.


## 0.1.0 · 2026-12-20

Initial target contract for the Web UI frontend. 43 HTTP operations, authenticated WebSocket event stream, enums and synthetic examples. Regenerate and validate all artifacts with every change. Record affected operations and migration guidance here before handoff.
