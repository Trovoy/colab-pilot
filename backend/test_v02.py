import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from jsonschema import Draft202012Validator

from models import Session, StageName, Task
from test_contract import check
from test_runtime import TASK, client, send, tick


def test_weekday_hour(tmp_path):
    with client(tmp_path) as c:
        task = send(c, TASK, {"account_id": "mock"})
        tick(c)
        with c.app.state.db.transaction(True) as store:
            t = store.get(Task, task["id"])
            t.created_at = datetime(2026, 1, 5, 14, tzinfo=UTC)
            t.finished_at = t.created_at + timedelta(seconds=30)
            store.save(t)
            session = store.active(Session)
            session.started_at = datetime(2026, 1, 11, 23, 30, tzinfo=UTC)
            session.ended_at = session.started_at + timedelta(hours=1)
            session.status = "released"
            store.save(session)
        url = "/api/v1/analytics?group_by=weekday_hour"
        result = c.get(url + "&limit=168").json()
        assert result["total"] == len(result["items"]) == 168
        cells = {item["key"]: item for item in result["items"]}
        assert list(cells) == [
            f"{day}-{hour:02d}" for day in range(1, 8) for hour in range(24)
        ]
        assert cells["1-14"]["average_wait_seconds"] == 30
        assert cells["1-14"]["success_ratio"] == 1
        assert cells["1-15"]["success_ratio"] is None
        assert cells["7-23"]["estimated_cu"] == cells["1-00"]["estimated_cu"] == 5
        assert c.get(url + "&offset=167").json()["items"] == [cells["7-23"]]
        assert c.get(url + "&limit=169").status_code == 422


def test_forms(tmp_path):
    with client(tmp_path) as c:
        url = "/api/v1/plugins/schemas"
        catalog = c.get(url).json()
        check({"$ref": "#/components/schemas/PluginSchemaPage"}, catalog)
        assert catalog["total"] == 5
        for item in catalog["items"]:
            schema = item["parameters_schema"]
            Draft202012Validator.check_schema(schema)
            kind = item["kind"]
            assert item["deployable"] == (kind != "minimax_h3")
            assert c.get(url + "?kind=" + kind).json()["items"] == [item]
            params = {"model_file": "example.gguf"} if kind == "llama_cpp" else {}
            Draft202012Validator(schema).validate(params)
            data = {"name": "demo", "kind": kind, "parameters": params}
            template = send(c, "/api/v1/templates", data)
            assert template["parameters"] == {
                k: v.get("default", params.get(k))
                for k, v in schema["properties"].items()
            }
            send(
                c,
                "/api/v1/templates",
                dict(data, parameters={"token": "blocked"}),
                status=422,
            )
            if kind == "minimax_h3":
                send(
                    c,
                    TASK,
                    {"account_id": "mock", "template_id": template["id"]},
                    status=501,
                )
        send(
            c,
            "/api/v1/templates",
            {
                "name": "bad",
                "kind": "llama_cpp",
                "parameters": {"model_file": "../bad.gguf"},
            },
            status=422,
        )


def test_stages(tmp_path):
    with client(tmp_path) as c:
        template = send(c, "/api/v1/templates", {"name": "demo", "kind": "clean"})
        send(c, TASK, {"account_id": "mock", "template_id": template["id"]})
        tick(c)
        item = c.get("/api/v1/deployments/last").json()
        check({"$ref": "#/components/schemas/Deployment"}, item)
        assert [s["name"] for s in item["stages"]] == list(StageName)
        assert [s["status"] for s in item["stages"]] == ["succeeded"] * 2 + [
            "skipped"
        ] * 4 + ["succeeded"]
        assert item == c.get("/api/v1/dashboard").json()["last_deployment"]


def test_telegram_controls(tmp_path, monkeypatch):
    monkeypatch.delenv("PILOT_BOT_TOKEN_FILE", raising=False)
    monkeypatch.setenv("PILOT_BOT_TOKEN", "123:test")
    monkeypatch.setenv("PILOT_TELEGRAM_USER_ID", "123")
    url = "/api/v1/telegram"
    with client(tmp_path) as c:
        bot = c.app.state.bot
        bot.send_test = AsyncMock()
        send(c, url + "/test", status=409)
        send(c, url, {"enabled": True, "events": {"task.started": False}}, method="PUT")
        send(
            c, url, {"enabled": True, "events": {"bad": True}}, method="PUT", status=422
        )
        send(c, url, {"enabled": True}, method="PUT")
        key = "demo-idempotency-key"
        ack = send(c, url + "/test", key=key)
        assert ack["ok"] and send(c, url + "/test", key=key) == ack
        bot.send_test.assert_awaited_once()
        bot.send_test.side_effect = TimeoutError()
        send(c, url + "/test", key=key + "2", status=503)
        send(c, url + "/test", key=key + "2", status=409)
        assert bot.send_test.await_count == 2
        send(c, TASK, {"account_id": "mock"})
        tick(c)
        fake = AsyncMock()
        asyncio.run(bot.notify(fake))
        fake.send_message.assert_awaited_once()
        assert "GPU 申请成功" in fake.send_message.await_args.args[1]
    with client(tmp_path) as c:
        events = c.get(url).json()["events"]
        assert events["task.succeeded"] and not events["task.started"]


def test_attempt_heatmap(tmp_path):
    from models import AttemptRecord

    with client(tmp_path) as c:
        task = send(c, TASK, {"account_id": "mock"})
        start = datetime(2026, 1, 11, 16, tzinfo=UTC)
        with c.app.state.db.transaction(True) as store:
            for index, error in enumerate(
                [
                    None,
                    "capacity_exhausted",
                    "network_error",
                    "rate_limited",
                    "auth_expired",
                    "allocation_uncertain",
                    "capacity_exhausted",
                ],
                1,
            ):
                store.save(
                    AttemptRecord(
                        id=f"sample{index}",
                        task_id=task["id"],
                        number=index,
                        gpu="G4" if index == 7 else "A100",
                        started_at=start,
                        finished_at=start + timedelta(seconds=4),
                        status="waiting" if error else "succeeded",
                        error=error,
                    )
                )
        url = "/api/v1/analytics?group_by=weekday_hour&limit=168&metric=attempts"

        def cells(query):
            return {x["key"]: x for x in c.get(url + query).json()["items"]}

        assert cells("")["7-16"]["requests"] == 3
        local = cells("&timezone=Asia%2FTaipei&gpu=A100")
        assert len(local) == 168
        assert local["1-00"]["requests"] == 2
        assert local["1-00"]["success_ratio"] == 0.5
        assert local["1-00"]["average_wait_seconds"] == 4
        assert local["7-16"]["success_ratio"] is None
        assert cells("&gpu=G4")["7-16"]["success_ratio"] == 0
        ny = cells("&timezone=America%2FNew_York&gpu=A100")
        assert ny["7-11"]["requests"] == 2
        assert ny["7-11"]["success_ratio"] == 0.5
        assert c.get(url + "&timezone=unknown").status_code == 422
