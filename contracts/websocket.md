# Event stream v0.9.0

With a valid HttpOnly pilot_session cookie, send {"type":"authenticate","use_cookie":true,"after":0} instead of the token frame. The same Origin and cursor rules apply.

Connect to wss://<management-host>/api/v1/ws from the HTTPS management origin. The server checks Origin against its exact allowlist. Within five seconds send one JSON text frame {"type":"authenticate","token":"<management bearer>","after":0}. Never put the token in the URL or protocol list. No further client messages. Protocol ping/pong handles liveness. Close 4401 on authentication failure, 4403 on origin denial, 4400 on malformed input.

On success receive {"type":"ready","latest":42}. Sequence numbers are persisted globally. Omit after on first connection, buffer subsequent events while loading REST snapshots. On reconnect pass the last processed sequence. Replay newer retained events in order, ignore duplicates. If history has expired, a gap appears, or the cursor exceeds latest, reload all snapshots and reset to latest. Reconnect with jittered backoff from 1 to 30 seconds. Do not retry authentication failures automatically.

All subsequent frames conform to OpenAPI Event. See examples/event.json and enums.json EventType. A null request_id indicates background work. Events invalidate cached data. Never derive billing or final state from event counts.

| Prefix | resource_id and action |
| --- | --- |
| task.* | Task ID, reload scheduler/tasks/{id} and dashboard |
| session.* | Session ID, reload sessions/{id}, dashboard and history |
| deployment.* | Deployment ID, reload deployments/{id} and deployments/last |
| account.* | Account ID, refresh accounts and dashboard |
| template.updated | Template ID, refresh list including after deletion |
| settings.updated | null, refresh settings |
| auto_schedule.updated | null, refresh scheduler/schedule |
| log.created | Parent ID, append embedded Log once by log.id |
| resync_required | null, reload all snapshots |

No OAuth codes, tunnel credentials, raw worker output or provider tokens in frames.

Deployment events include deployment.started, deployment.updated, deployment.cancelled, deployment.succeeded and deployment.failed. Each carries the deployment ID. Fetch the authoritative stage array from GET /api/v1/deployments/{id}. A log.created frame can follow the invalidation. Re-fetch the session on release even if a deployment was in progress.
