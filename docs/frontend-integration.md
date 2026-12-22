# Frontend integration · 0.9.0

The target API is contracts/openapi.json. Generate types from components.schemas. Match examples/http.json by operationId. All examples are synthetic. contracts/websocket.md defines the event transport. A schema entry does not imply the feature is live. Treat 501 unsupported as disabled and never substitute sample data in production.

## Changes for the frontend in v0.9.0

- `GET /api/v1/scheduler/schedule` returns `AutoSchedule`; `PUT /api/v1/scheduler/schedule` accepts `AutoScheduleInput` (requires `Idempotency-Key`) and stays editable while a task or session is active. Default `enabled` is `false`.
- Default the timezone picker to the browser's local IANA timezone (e.g. `Intl.DateTimeFormat().resolvedOptions().timeZone` or `Asia/Taipei`). Support overnight windows where `end_time < start_time` (reject `start_time == end_time`).
- Show ISO weekday chips (`1` Monday through `7` Sunday, at least one selected, no duplicates).
- Allow either inheriting saved `Settings.policy` (`policy: null`) or specifying a custom `policy` override. Note clearly in the UI that the created task's `deadline` is governed by the daily window's `end_time` rather than `policy.max_wait_seconds`.
- Display `active_now`, `current_window_start`/`end`, `next_window_start`/`end`, `last_outcome`, `last_error`, `last_task_id`, and `last_triggered_at` using server-provided UTC timestamps localized for display.
- In read-only Colab mode, `PUT` with `enabled: true` returns `501 unsupported`; treat enabling as disabled while still allowing inspection and `enabled: false`.
- Subscribe to WebSocket event `auto_schedule.updated` (`resource_id: null`) to invalidate `GET /api/v1/scheduler/schedule`.

## Changes for the frontend in v0.6.0–v0.8.0

- `v0.8.0`: Documents all 9 operator session cookie and WebAuthn Passkey routes in `contracts/openapi.json` (no `Idempotency-Key` required on auth routes; public routes declare `security: []`). Non-Bearer browser writes must match `PILOT_ORIGIN` (`Origin` / `Sec-Fetch-Site`). Passkeys require user verification (`UV`) and login throttling returns `429` with `Retry-After`. `GET /api/v1/analytics` returns `null` for unknown CU estimates; live `POST /api/v1/sessions/{id}/extend` may return `409` (`rate_unknown` / `low_balance`); read-only external sessions return `200 []` on `GET /api/v1/sessions/{id}/logs`.
- `v0.7.0`: `GET /api/v1/analytics` adds optional `metric` (`tasks` | `attempts`), `timezone` (any valid IANA timezone, default `UTC`), and `gpu`. The 7×24 heatmap queries `group_by=weekday_hour&metric=attempts&limit=168` using the browser's local IANA timezone.
- `v0.6.0`: Adds operator session cookie (`HttpOnly; Secure; SameSite=Strict`) and WebAuthn Passkey login/registration endpoints alongside existing Bearer token headers. WebSocket `/api/v1/ws` first-frame auth supports `{"type":"authenticate","use_cookie":true,"after"?:number}` in addition to `token`.

## Changes for the frontend in v0.5.0

POST /api/v1/scheduler/preflight accepts exactly the proposed Schedule. Use a separate Idempotency-Key from task submission. This read-only calculation does not create a task, reserve a GPU or guarantee future availability. Recheck after changes. The check may reuse a 15-second account snapshot. Use allowed and blockers, and inspect candidates in preference order. In colab mode unsupported always blocks scheduling. A current account-wide CU/h rate is never a per-GPU quote. Use null for unavailable estimates and do not infer free usage. budget_cu is the lesser of the session cap and balance above reserve, floored at zero. affordable_seconds is the budget horizon. projected_cu assumes the shorter of that horizon and the configured run time, with timely claim. Display retry_at as the earliest time to recheck after a throttle. Respect Retry-After and never auto-submit after a failed check.

GET /api/v1/scheduler/tasks/{id}/attempts accepts limit and offset. Refresh after task.*. Each record is one dispatch with one-based number and status at completion or the current requesting state. finished_at marks the end of a dispatch even if its result was reconciling or waiting. observed_count is an inventory size after uncertainty, never proof of ownership. Actual GPU and VRAM may be null. IDs are opaque. Do not derive an endpoint from them. Attempts before this version are unavailable.

PUT settings in colab mode changes local policy and the low-balance alert threshold only. Existing Google sessions stay read-only.

## Changes for the frontend in v0.4.0

Display Metrics.source and sampled_at with measurements. Mock values are synthetic. operator_ssh is a manually mapped SSH sample and does not establish session ownership. An unavailable or missing source is unknown. Never label a local sample as Google data or grant controls based on metrics. Refresh GET /api/v1/sessions/{id}/metrics on demand or while visible every 15 seconds. There is no WebSocket event for a sidecar file change. When a read expires or fails, clear stale values or label them as historical. Keep null distinct from zero.

## Changes for the frontend in v0.3.0

GET /api/v1/templates/{id}/plan previews the saved mock template without allocating or running anything. Display simulation_only prominently. required_files lists expected paths, not detected files. services are loopback targets only. Do not create clickable links. Honor deployable and blockers. MiniMax H3 is blocked by plugin_untrusted. The plan does not download models. GGUF references a pre-staged filename.

Mock application deployments return running. Re-fetch stages for deployment.updated and deployment.cancelled as well as existing events. POST /api/v1/deployments/{id}/cancel takes no body and requires Idempotency-Key. Disable cancel after terminal status. A competing deployment or cancellation of completed work returns 409. Cancelling deployment leaves the runtime timer running. Stopping the session cancels its deployment. On failure refresh session state because release_on_deploy_failure defaults to true. On reconnect, GET deployments/last rather than estimating progress locally.

## Existing integration notes

Regenerate types from openapi.json and enums.json. Existing write payloads remain valid. Accept new properties on Telegram and Deployment, including dashboard.last_deployment. No new WebSocket handler is required.

### Weekly heatmap

GET /api/v1/analytics?group_by=weekday_hour&limit=168 returns 168 UTC buckets in ascending ISO weekday and hour order. Keys range from 1-00 (Monday midnight) to 7-23 (Sunday 23:00). A Monday at 14:00 UTC maps to 1-14. Omitting limit still selects 20. Use from and to to filter the half-open UTC interval before grouping. Successes and waits are grouped by task creation. Runtime and estimated charges split at hour boundaries. Empty cells have zero requests and null success_ratio and average_wait_seconds. Display these as no samples. The existing hour mode is unchanged.

### Built-in forms

GET /api/v1/plugins/schemas accepts optional kind, limit and offset. Render parameters_schema as JSON Schema 2020-12 using properties, required, enum, default, pattern and numeric bounds. The validated object belongs under TemplateInput.parameters. Do not include secrets or unknown keys. needs lists credential names only. Source pilot denotes a local form definition. It does not mean any third-party worker has been reviewed. Use can_save and deployable separately. The generic plugin kind returns an empty list. The backend rejects untrusted imports with 403 and unimplemented application runs with 501. A template saved as a draft can be edited or exported.

### Deployment progress

Read stages in returned order. StageName maps to acquire runtime, check hardware, install dependencies, download model, start service, health check and complete. Stage.status distinguishes skipped and cancelled from succeeded. Use the overall status as authoritative. A missing or empty list means legacy data. Refresh deployment details on deployment.* events. Clean mock runs are synchronous and provide a final snapshot. Do not animate fictitious execution between stages.

### Telegram preferences and test

Read Telegram.events as a map keyed by Notification. All 12 notifications default to true, independently of the master enabled switch. PUT /api/v1/telegram accepts {"enabled":true,"events":{"task.started":false,"task.succeeded":true}}. Always send the current desired enabled value. Omitted keys are preserved. Unknown keys return 422. Preferences do not suppress WebSocket traffic or bot command replies.

Only on explicit operator action, POST /api/v1/telegram/test without a body and with a fresh Idempotency-Key. It sends a fixed message to the configured private recipient, even in mock mode. Never call automatically on page load. The API accepts no destination, token or custom text. Success returns Ack after Telegram accepts the send. A repeat with the same key returns the prior success. HTTP 409 means disabled or unresolved delivery. HTTP 503 means unavailable or uncertain delivery. On 429 respect Retry-After. Never automatically retry with a new key.

## Local integration status

Set PILOT_PROVIDER=mock and PILOT_ORIGIN to the exact management origin. Proxy /api/v1 including WebSocket upgrades through the same origin. No wildcard CORS. The default disabled mode has only the four read endpoints described in README.

Mock mode supports 46 of 49 HTTP operations, plus the event stream. Google start, complete and account logout remain unsupported in mock mode. Telegram PUT requires server-side configuration to enable polling. Use account_id mock for scheduling. The single synthetic account starts at 1000 CU, with a flat synthetic 10 CU/h and simulated GPU capacities. The worker typically runs the first attempt within one second. Unknown metrics stay null. Clean, ComfyUI, llama.cpp and Jupyter can run in simulation. MiniMax H3 remains draft-only. Untrusted plugins return 403. A deployment of a clean template records a simulation only.

Settings are locked during active reservations. Pause and cancel are available while queued or waiting, cancellation also while paused. In-flight mutations return 409. A task interrupted during allocation stays reconciling until explicitly cancelled in mock mode. Claim before manual deployment or extension. Re-fetch the dashboard after an event and poll session details for elapsed usage. On a reset to an empty event store reconnect without a cursor and reload snapshots.

In colab mode, sign in through auth/google/start and auth/google/complete. The latest five-minute login flow supersedes any older one. A server restart invalidates pending flows. Reload accounts after completing login to populate identity and usage. Only one account is supported. Dashboard session remains null because all discovered assignments are external. List sessions explicitly. Local templates CRUD (`can_save=true`, `deployable=false`) and read-only task, deployment, history and analytics lists are available in `colab.sqlite`. GPU requests, template deployment plans and all runtime or deployment mutations stay disabled (`501 unsupported`). Telegram configuration is independent per mode. See integrations.md.

## Authentication and writes

Use same-origin HTTPS with Authorization: Bearer <operator token> on every HTTP request, including health. Keep the operator token in memory. Google OAuth is separate. POST auth/google/start, open authorization_url in a separate tab, submit the returned code and flow_id once to auth/google/complete before expires_at. Never log codes or persist them in URLs. Logout disconnects Google and must be refused while owned resources or unresolved allocations remain.

All paths below are relative to /api/v1. Send application/json when a body is defined. For every write generate an Idempotency-Key UUID. Reuse it only for retries of the same intent and payload within 24 hours. A changed payload conflicts. Preserve X-Request-ID for support. An accepted operation returns 200 with a snapshot. Confirm completion by reading status. Never resubmit an uncertain allocation with a new key.

## Screen behavior

1. Load system/health and dashboard. Display provider mode prominently. disabled and mock cannot allocate Google resources. List accounts and gpus. A selectable GPU is a request option with no inventory guarantee.
2. POST scheduler/tasks starts the runtime workflow. Omitted or null policy uses saved settings. A single priority entry means single GPU. Global and candidate VRAM floors combine by maximum. A100 is one option. The default 80000 MiB threshold is a post-allocation filter for the 80 GB class. No template means no automatic deployment.
3. Task progression is queued → requesting → waiting → requesting or succeeded, failed, timed_out, cancelled. Pause retains the absolute deadline. In-flight mutations may enter reconciling. Disable new requests until resolved. Display next_attempt_at from the server.
4. For ownership pilot only, claim acknowledges an unclaimed session and clears claim_by. Extend requests additional minutes subject to CU and balance limits. Stop enters releasing until remote absence is confirmed. External and unknown sessions are read-only. Never render an arbitrary port link. private_tunnel means operator-managed forwarding only.
5. Read metrics as a snapshot. Null means unavailable, including unknown region, cost and uptime. Show each rate source explicitly. Account rates cover all assignments. Use UTC for wire timestamps, localize only for display. Count down to the earliest non-null claim_by or stop_at.
6. Template PUT replaces the configuration. Import/export use TemplateInput without IDs, defaults, secrets or trust. Parameters are non-secret scalar values. clean requires none. Use the plugin schema catalog for other built-in templates. Display source, revision, permissions and needs before plugin use. Redeploy uses the recorded configuration on the same active session. Last returns 404 when empty.
7. Lists use limit and offset, newest first with ID tie-break. Periods are UTC [from,to). Analytics key is GPU, UTC hour 00–23, YYYY-MM-DD or YYYY-MM. Success ratio uses succeeded / (succeeded + failed + timed_out) grouped by initial preference and request creation time. Exclude cancellations and unfinished tasks. Average wait uses successes. Runtime groups use actual hardware and split intervals at UTC boundaries. Never sum unknown costs as zero.
8. Telegram settings expose connectivity and enablement only. Bot token and allowed numeric user ID stay server-side.

## Failures

Error contains code, message and request_id. Use enums.json for exhaustive codes. 401 clears operator state. Google auth_expired requires account reauthorization. 403 denies access, 404 means missing, 409 requires refreshing state, 400/422 mean invalid input. Honor Retry-After on 429. On 500/503 preserve the request ID and reconcile before retrying. capacity_exhausted is distinct from permission_denied and quota_exceeded. allocation_uncertain and ownership_unknown block destructive controls. Never auto-retry a blocked policy.
