import json
from pathlib import Path

from pydantic import TypeAdapter

import models as m
import web_auth as w
from plugin_schemas import catalog

ROOT = Path(__file__).resolve().parents[1] / "contracts"
VERSION = "0.9.0"

schemas = {}
paths = {}
examples = {}


def ref(t):
    if isinstance(t, str):
        return {"$ref": "#/components/schemas/" + t}
    schema = TypeAdapter(t).json_schema(ref_template="#/components/schemas/{model}")
    schemas.update(schema.pop("$defs", {}))
    if "$ref" in schema:
        return schema
    schemas[t.__name__] = schema
    return ref(t.__name__)


def sample(s):
    if s.get("$ref") == "#/components/schemas/Rate":
        return {"source": "unavailable", "cu_per_hour": None, "observed_at": None}
    if "default" in s:
        return s["default"]
    if "$ref" in s:
        return sample(schemas[s["$ref"].split("/")[-1]])
    if "anyOf" in s:
        return None if {"type": "null"} in s["anyOf"] else sample(s["anyOf"][0])
    if "const" in s:
        return s["const"]
    if "enum" in s:
        return s["enum"][0]
    if s.get("format") == "date-time":
        return "2026-01-01T00:00:00Z"
    if s.get("format") == "uri":
        return "https://example.invalid/authorize"
    if s["type"] == "object":
        return {k: sample(v) for k, v in s.get("properties", {}).items()}
    if s["type"] == "array":
        return [sample(s["items"])]
    return {"integer": 1, "number": 1, "boolean": False, "string": "demo"}[s["type"]]


def media(s, value):
    return {"application/json": {"schema": s, "example": value}}


def param(name, s, where="query"):
    return {"name": name, "in": where, "required": where != "query", "schema": s}


def route(method, path, out, body=None, page=False, filters=None):
    method = method.lower()
    op = (
        method
        + "_"
        + path.replace("/{id}", "_by_id").replace("/", "_").replace("-", "_")
    )
    params = []
    if "{id}" in path:
        params.append(param("id", {"type": "string", "minLength": 1}, "path"))
    if method != "get" and not path.startswith(("auth/session", "auth/passkey")):
        params.append(
            param(
                "Idempotency-Key",
                {"type": "string", "minLength": 16, "maxLength": 128},
                "header",
            )
        )
    response = ref(out)
    if page:
        params.extend(
            [
                param(
                    "limit",
                    {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 168 if path == "analytics" else 100,
                        "default": 20,
                    },
                ),
                param("offset", {"type": "integer", "minimum": 0, "default": 0}),
            ]
        )
        name = out.__name__ + "Page"
        schemas[name] = {
            "type": "object",
            "required": ["items", "total"],
            "properties": {
                "items": {"type": "array", "items": response},
                "total": {"type": "integer", "minimum": 0},
            },
        }
        response = ref(name)
    for key, value in (filters or {}).items():
        params.append(param(key, value if isinstance(value, dict) else ref(value)))
    example = sample(response)
    if out == m.Task and not page:
        example.update(
            attempts=0,
            deadline="2026-01-01T02:00:00Z",
            status={"pause": "paused", "cancel": "cancelled"}.get(
                path.split("/")[-1], "queued"
            ),
        )
    if out == m.Preflight:
        example.update(
            provider="mock",
            account_id="mock",
            allowed=True,
            balance_cu=1000,
            reserve_cu=50,
            budget_cu=30,
            run_minutes=120,
            claim_minutes=15,
            blockers=[],
            candidates=[
                dict(
                    gpu=c.gpu.value,
                    min_vram_mib=c.min_vram_mib,
                    rate={
                        "source": "estimated",
                        "cu_per_hour": 10,
                        "observed_at": example["checked_at"],
                    },
                    affordable_seconds=10800,
                    projected_cu=20,
                    blockers=[],
                )
                for c in m.Policy().priority
            ],
        )
    if out == m.Health:
        example["version"] = VERSION
    if out == m.Session and not page:
        example.update(
            status={"claim": "active", "stop": "releasing", "extend": "active"}.get(
                path.split("/")[-1], "verifying"
            )
        )
    if out == m.Dashboard:
        example["health"]["version"] = VERSION
    if page:
        example = {"items": [], "total": 0}
    if out == m.Bucket:
        example = {
            "total": 168,
            "items": [
                {
                    "key": "1-14",
                    "requests": 4,
                    "successes": 3,
                    "success_ratio": 0.75,
                    "average_wait_seconds": 75,
                    "runtime_seconds": 360,
                    "estimated_cu": 1,
                    "measured_cu": None,
                }
            ],
        }
    if out == m.PluginSchema:
        items = [item.model_dump(mode="json") for item in catalog("mock")]
        example = {"items": items, "total": len(items)}
    if out == m.DeploymentPlan:
        example = m.DeploymentPlan(
            kind="llama_cpp",
            deployable=True,
            required_files=["/content/models/demo.gguf"],
            services=["127.0.0.1:8080"],
            skipped_stages=["download_model"],
            blockers=[],
        ).model_dump(mode="json")
    if out == m.Telegram:
        example["events"] = m.notifications()
    if out == m.AutoSchedule:
        example.update(
            enabled=method == "put",
            timezone="Asia/Taipei" if method == "put" else "UTC",
            start_time="02:00",
            end_time="08:00",
            weekdays=[1, 2, 3, 4, 5, 6, 7],
            policy=None,
            template_id=None,
            active_now=False,
            current_window_start=None,
            current_window_end=None,
            next_window_start=None,
            next_window_end=None,
            last_window_key=None,
            last_triggered_at=None,
            last_task_id=None,
            last_checked_at=None,
            last_outcome=None,
            last_error=None,
            updated_at="2026-01-01T00:00:00Z" if method == "put" else None,
        )
    if out == m.Deployment and not page:
        example["stages"] = [
            {"name": name.value, "status": "pending"} for name in m.StageName
        ]
    if path == "deployments/{id}/cancel":
        example["status"] = "cancelled"
        example["finished_at"] = example["created_at"]
        for stage in example["stages"]:
            stage["status"] = "cancelled"
    headers = {"X-Request-ID": {"schema": {"type": "string"}}}
    responses = {
        "200": {
            "description": "Snapshot after acceptance",
            "headers": headers,
            "content": media(response, example),
        }
    }
    for status, code in [
        (400, "invalid_request"),
        (401, "unauthorized"),
        (403, "forbidden"),
        (404, "not_found"),
        (409, "conflict"),
        (422, "invalid_request"),
        (429, "rate_limited"),
        (500, "internal_error"),
        (501, "unsupported"),
        (503, "provider_unavailable"),
    ]:
        responses[str(status)] = {"$ref": "#/components/responses/" + str(status)}
        errors[str(status)] = {
            "description": code,
            "headers": {
                **headers,
                **(
                    {"Retry-After": {"schema": {"type": "string"}}}
                    if status == 429
                    else {}
                ),
            },
            "content": media(
                ref(m.Error), {"code": code, "request_id": "req_demo", "message": code}
            ),
        }
    entry = {
        "operationId": op,
        "tags": [path.split("/")[0]],
        "parameters": params,
        "responses": responses,
    }
    if "/api/v1/" + path in w.PUBLIC_AUTH_PATHS:
        entry["security"] = []
    examples[op] = {"response": example}
    if body:
        s = ref(body)
        request = sample(s)
        if body == m.Toggle:
            request["events"] = {"task.started": False, "task.succeeded": True}
        if body == m.Schedule:
            request["policy"] = m.Policy().model_dump(mode="json")
            request["account_id"] = "mock"
        if body == m.AutoScheduleInput:
            request.update(
                enabled=True,
                timezone="Asia/Taipei",
                start_time="02:00",
                end_time="08:00",
                weekdays=[1, 2, 3, 4, 5, 6, 7],
                policy=None,
                template_id=None,
            )
        entry["requestBody"] = {"required": True, "content": media(s, request)}
        examples[op]["request"] = request
    paths.setdefault("/api/v1/" + path, {})[method] = entry


errors = {}
ref(m.Event)
date = {"type": "string", "format": "date-time"}
period = {"from": date, "to": date}
string = {"type": "string"}
for path, out in [
    ("system/health", m.Health),
    ("dashboard", m.Dashboard),
    ("settings", m.Settings),
    ("telegram", m.Telegram),
    ("accounts/{id}", m.Account),
    ("sessions/{id}/metrics", m.Metrics),
    ("templates/{id}/export", m.TemplateInput),
    ("deployments/last", m.Deployment),
]:
    route("get", path, out)
for path, out, filters in [
    ("accounts", m.Account, {}),
    ("gpus", m.Hardware, {"account_id": string}),
    ("scheduler/tasks", m.Task, {"status": m.TaskState}),
    ("scheduler/tasks/{id}/attempts", m.AttemptRecord, {}),
    ("sessions", m.Session, {"status": m.SessionState}),
    ("templates", m.Template, {"kind": m.Kind}),
    ("deployments", m.Deployment, {"status": m.DeploymentState, "session_id": string}),
    ("history", m.History, {**period, "gpu": m.Gpu, "status": m.TaskState}),
    (
        "analytics",
        m.Bucket,
        {
            **period,
            "gpu": m.Gpu,
            "metric": {
                "type": "string",
                "enum": ["tasks", "attempts"],
                "default": "tasks",
                "description": "Attempts count confirmed success and capacity_exhausted by attempt start time and requested GPU.",
            },
            "timezone": {
                "type": "string",
                "default": "UTC",
                "description": "IANA bucket timezone (e.g. UTC, Asia/Taipei, America/New_York). Range bounds remain absolute.",
            },
            "group_by": {
                "type": "string",
                "enum": ["gpu", "hour", "day", "month", "weekday_hour"],
                "default": "gpu",
            },
        },
    ),
]:
    route("get", path, out, page=True, filters=filters)
    if path in ["scheduler/tasks", "sessions", "templates", "deployments"]:
        route("get", path + "/{id}", out)
        if path != "templates":
            route("get", path + "/{id}/logs", m.Log, page=True, filters=period)
for path, out, body in [
    ("auth/google/start", m.OAuth, None),
    ("auth/google/complete", m.Account, m.Exchange),
    ("accounts/{id}/logout", m.Ack, None),
    ("scheduler/tasks", m.Task, m.Schedule),
    ("scheduler/preflight", m.Preflight, m.Schedule),
    ("templates", m.Template, m.TemplateInput),
    ("templates/import", m.Template, m.TemplateInput),
    ("deployments", m.Deployment, m.Deploy),
    ("deployments/{id}/redeploy", m.Deployment, None),
]:
    route("post", path, out, body)
for path, out, actions in [
    ("scheduler/tasks", m.Task, "pause resume cancel"),
    ("sessions", m.Session, "claim extend stop"),
    ("templates", m.Template, "copy default"),
]:
    for action in actions.split():
        route(
            "post",
            path + "/{id}/" + action,
            out,
            m.Extend if action == "extend" else None,
        )
route("get", "templates/{id}/plan", m.DeploymentPlan)
route("post", "deployments/{id}/cancel", m.Deployment)
route("delete", "templates/{id}", m.Ack)
route("put", "templates/{id}", m.Template, m.TemplateInput)
route("put", "settings", m.Settings, m.Settings)
route("get", "scheduler/schedule", m.AutoSchedule)
route("put", "scheduler/schedule", m.AutoSchedule, m.AutoScheduleInput)
route("put", "telegram", m.Telegram, m.Toggle)
route("get", "plugins/schemas", m.PluginSchema, page=True, filters={"kind": m.Kind})
route("post", "telegram/test", m.Ack)
route("get", "auth/session", w.AuthSessionStatus)
route("post", "auth/session/login", w.AuthSessionStatus, w.TokenLogin)
route("post", "auth/session/logout", m.Ack)
route("post", "auth/passkey/login/options", w.PasskeyOptions)
route("post", "auth/passkey/login/verify", w.AuthSessionStatus, w.PasskeyLoginVerify)
route("post", "auth/passkey/register/options", w.PasskeyOptions)
route("post", "auth/passkey/register/verify", w.PasskeySummary, w.PasskeyRegisterVerify)
route("get", "auth/passkeys", w.PasskeyList)
route("delete", "auth/passkeys/{id}", m.Ack)
spec = {
    "openapi": "3.1.0",
    "info": {
        "title": "Colab Pilot",
        "version": VERSION,
        "description": "Target contract. Example values are synthetic. See websocket.md for /api/v1/ws.",
    },
    "security": [{"Bearer": []}, {"SessionCookie": []}],
    "paths": paths,
    "components": {
        "securitySchemes": {
            "SessionCookie": {"type": "apiKey", "in": "cookie", "name": w.COOKIE_NAME},
            "Bearer": {"type": "http", "scheme": "bearer"},
        },
        "schemas": schemas,
        "responses": errors,
    },
}


def artifacts():
    return {
        "openapi.json": spec,
        "enums.json": {
            **{k: v["enum"] for k, v in schemas.items() if "enum" in v},
            **{
                f"{k}.{field}": prop["enum"]
                for k, v in schemas.items()
                for field, prop in v.get("properties", {}).items()
                if "enum" in prop
            },
            "analytics.group_by": ["gpu", "hour", "day", "month", "weekday_hour"],
            "analytics.metric": ["tasks", "attempts"],
        },
        "examples/http.json": examples,
        "examples/event.json": {**sample(ref(m.Event)), "resource_id": "demo"},
        "examples/error.json": errors["429"]["content"]["application/json"]["example"],
    }


if __name__ == "__main__":
    for name, data in artifacts().items():
        (ROOT / name).write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf8",
            newline="\n",
        )
