# Colab Pilot · Architecture and Design Notes

> **Current status (Contract v0.9.0)**: The backend implements `disabled`, `mock`, and `colab` modes, importing the pinned `google-colab-cli==0.8.1` Python library directly in-process, with live allocation gated behind `PILOT_COLAB_ALLOW_ALLOCATE=true` and opt-in daily scheduled time-window auto-grab (`enabled: false` by default). Web authentication supports Bearer tokens, HttpOnly session cookies, and WebAuthn Passkeys (with required user verification, anti-replay `sign_count`, login rate limiting, and `Origin`/`Sec-Fetch-Site` checks on non-Bearer writes). The notes below preserve the original design constraints and verification boundaries.

## Evidence and limits

Source review on 2026-12-20, pinned for reproducibility.

| Repository | Revision | License | Decision |
| --- | --- | --- | --- |
| [Google CLI](https://github.com/googlecolab/google-colab-cli/tree/8ba63ff1702dc15a7ac47bf68d187ca826f1d9b7) | 8ba63ff | Apache-2.0 | Python >=3.12, Pydantic >=2.12.5. Use a pinned isolated CLI process. |
| [Playground](https://github.com/scarletkc/colab-playground/tree/fbb0032955ad3ba5fe1ae4526f33037b355631e3) | fbb0032 | MIT | Rust desktop client. Study behavior and manifest format. |
| [H3 Studio](https://github.com/vecyang1/colab-plugin-minimax-h3-studio/tree/90be3bdf5ddbacc04fd150c5f0d78d4d2dc55b5b) | 90be3bd | MIT | Untrusted example only. |

No upstream code vendored. Keep applicable attribution, license and NOTICE files when redistributing. Model weights, downloads and other dependencies need independent review. Follow [Colab terms](https://research.google.com/colaboratory/tos_v6.html) and [FAQ](https://research.google.com/colaboratory/faq.html). Restrict workloads to permitted interactive compute. No public service hosting, anti-idle activity, proxy workarounds, account rotation or bypassing limits. Paid membership does not guarantee capacity or authorize every workload. Automated scheduling remains disabled pending policy and live capability checks.

### Official client observations

- src/colab_cli/auth.py implements a remote browser code exchange and credential refresh. Use isolated HOME and verified protected keyring per account. Fail closed on unavailable keyring. Test persistence on headless Linux before enabling. Never expose Google tokens to the browser or frontend. Keep authorization URLs, codes, CLI stderr and headers out of logs.
- commands/session.py maps T4, L4, G4, A100 and H100. High RAM is machine shape. It cannot select A100 VRAM. Probe via nvidia-smi after assignment. A mismatch can already incur charges. Stop only a proven owned mismatch and reconcile before proceeding.
- consumption.py exposes balance, aggregate hourly rate and assignment count. Store provider_reported separately from sampled balance deltas and estimates. No attribution from aggregate rate when multiple runtimes exist. Unknown is null. No guaranteed instantaneous budget cutoff.
- state.py persists local names and endpoints under ~/.config/colab-cli/sessions.json. common.py sync_sessions reconciles by endpoint. Server-only entries can appear as [?]. Playground crates/core/src/cli.rs parses such entries with no local name. Seeing a session does not recreate its local connection state.
- Playground crates/core/src/backend.rs consumes provisioning hints. H3 plugin.toml API 1 declares hf_token, localized metadata, inputs and L4 preference. worker.py starts listeners on all interfaces (lines 1929 and 2038). Treat worker code as arbitrary execution with network, disk, runtime and possible secret access. Validate TOML without importing Python. Reject executable imports, unknown fields, mutable revisions and secrets. Require independent review, pinned artifacts and loopback binding before execution.

### Verification matrix

Verified locally with mocked client only, 9 passed on Windows Python 3.12 using the pinned CLI source on PYTHONPATH. Ran pytest tests/test_resolution_logic.py tests/test_cli.py::test_cli_sessions_orphaned_assignment_marked tests/test_cli.py::test_cli_stop_orphaned_session_by_endpoint. This includes a dangerous upstream capability to stop by endpoint. Never expose it directly.

Unverified on live devices. With explicit approval and a dedicated runtime, record baseline assignments on both hosts, create once on VPS, write a random sentinel to /content, then discover on Windows with the same account. Only use a documented attach operation that cannot auto-create. Verify identical endpoint and sentinel, stable assignment count and continued VPS control. Release via owner and verify absence. Never copy credentials or session state. Native Playground takeover remains unsupported in Pilot until proven. Fallback candidate is an authenticated private connection to the VPS controlling an existing named CLI session, with loopback-only forwarding where permitted. Never invoke auto-creating ssh on an unresolved name.

## Planned service boundaries

One FastAPI process, one AsyncIO scheduler, aiogram long polling with private chat and numeric sender allowlist on commands and callbacks. Both adapters call the same service layer. Persist accounts, settings, tasks, attempts, owned sessions, deployments, templates, samples, idempotency records and event outbox via SQLAlchemy 2, SQLite WAL, foreign keys, busy timeout and Alembic. Use short transactions. Never hold locks during network I/O. SQLite is local to a single host. Mock and live providers have separate stores.

1. Atomically reserve the single allocation slot and persist account, intent, unique CLI name, preflight assignments and policy. Enforce uniqueness for active reservations. Block on unknown inventory, active assignments, insufficient balance, invalid auth or missing rate evidence for a configured cap. Persist a keyed request digest and sanitized result for 24 hours. No raw OAuth payloads.
2. Attempt one candidate per retry in priority order. Exponential delay starts at 60 seconds, caps at 180 with bounded jitter. Server Retry-After is a lower bound even above the cap. If CLI output lacks headers, suspend on throttling until safe. Stop at the absolute two-hour deadline. Only explicit capacity failures advance candidates. No retries on permission or auth failures.
3. Before dispatch persist requesting. On ambiguous results, cancellation during dispatch or restart, enter reconciling. Require matching account, unique local CLI record and confirmed remote endpoint. A new remote entry alone is insufficient. Retain the slot on ambiguity. Never use stop-all. Persist successful ownership before notifying or deploying. Reconcile releases until absence is confirmed.
4. Start a 15-minute claim deadline and 120-minute run deadline from allocation. Enforce 30 CU per session and 50 CU reserve with conservative sampling and early release. Reject extensions beyond cost limits. Release on deployment failure. Alert on disconnection and unknown cost. Remote watchdog feasibility requires testing a supported runtime disconnect operation in a process independent of the notebook kernel, with a renewable deadline and remote absence plus billing verification. Kernel shutdown alone is insufficient. Until proven, watchdog is unavailable and VPS outages may incur charges.
5. Persist sanitized events transactionally. Deliver through WebSocket and Telegram with deduplication. Map /start /help /status /balance /t4 /l4 /g4 /h100 /a100 /auto /cancel /stop /extend /deploy /logs to the same authenticated operations. Bind inline callbacks to user, resource and expiration. Reject stale actions.

## Deployment gates

Bind management to loopback behind HTTPS, enforce exact origin and bearer authentication, disable access logs containing secrets, rotate container logs, mount protected persistent storage and separate secret files. Before deploying inspect VPS ports, volumes and existing projects. Use a unique Compose project. Back up SQLite via online backup, include migrations and protected credential store separately, rehearse restoration offline with provider disabled, then reconcile all live assignments before resuming. Docker and real VPS deployment are unverified.

## Admission and retry behavior in 0.5.0

The mock scheduler now exercises the pinned CLI client's GET challenge and single POST implementation through a local synthetic transport. This path has no OAuth session. The read-only Google adapter's URL allowlist continues to exclude assignment. No live allocation method is registered. Explicit approval and integration work are still required before any paid trial.

The scheduler persists an attempt record with a deterministic UUID per task and attempt number before dispatch. It bounds the dispatch by the task deadline, checks the challenge against that UUID and requested GPU, and performs at most one POST. It avoids Client.assign because that wrapper can retry internally. HTTP 412 indicates a concurrent assignment limit. A timeout or gateway failure after POST enters reconciliation. The worker looks up the original notebook hash and refreshes inventory. A matching endpoint can resume verification. Other endpoints are never adopted or stopped. Automatic backoff requires repeated empty inventories, zero reported assignments, a valid new challenge for the original hash and at least 60 seconds since the uncertain result. Ambiguous failures are not counted as confirmed GPU scarcity.

When a VRAM minimum applies, the worker persists the endpoint and attempts to arm a short runtime lease before measuring hardware. A successful probe must also renew that lease before admission. On expiry, cleanup is recorded even during account cooldown. Remote calls respect Retry-After. A local watchdog is best effort and requires a functioning kernel and runtime management API. The worker retries persisted release requests after restarts. Explicit extensions update both the lease and the runtime deadline. Ordinary renewals cannot increase the hard stop.

Account throttles persist across restarts independently of the task deadline. Preflight and mock execution recheck policy separately. The per-session budget uses the configured reserve and runtime rate. Aggregate account usage is never a GPU price. Hard billing enforcement on live runtimes remains unverified.

The optional integration test bundles the TypeScript client in memory with the frontend simulator disabled and uses a temporary Uvicorn backend on loopback. It requires Node and the installed frontend dependencies. It does not test rendered pages, paid resources, external messages or live OAuth.
