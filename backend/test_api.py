import pytest
from fastapi.testclient import TestClient

from contract import paths
from main import create_app
from test_contract import check
from web_auth import PUBLIC_AUTH_PATHS


def test_fail_closed():
    with pytest.raises(ValueError):
        create_app("")
    with TestClient(create_app("a" * 32, mode="disabled")) as client:
        for path in paths:
            if path in PUBLIC_AUTH_PATHS:
                continue
            res = client.get(path.replace("{id}", "demo"))
            assert res.status_code == 401
            assert res.json()["request_id"] == res.headers["X-Request-ID"]


def test_disabled_mode():
    with TestClient(
        create_app("a" * 32, mode="disabled"),
        headers={"Authorization": "Bearer " + "a" * 32},
    ) as client:
        assert client.post("/api/v1/scheduler/tasks").status_code == 400
        seen = set()
        for path, methods in paths.items():
            for method, op in methods.items():
                res = client.request(
                    method,
                    path.replace("{id}", "demo"),
                    headers={"Idempotency-Key": "x" * 16},
                )
                rid = res.headers["X-Request-ID"]
                assert rid not in seen
                seen.add(rid)
                if "requestBody" in op and path.startswith(
                    ("/api/v1/auth/passkey", "/api/v1/auth/session")
                ):
                    assert res.status_code == 422
                elif res.status_code == 200:
                    check(
                        op["responses"]["200"]["content"]["application/json"]["schema"],
                        res.json(),
                    )
                else:
                    assert (
                        res.status_code == 501 and res.json()["code"] == "unsupported"
                    )
        assert client.get("/api/v1/system/health").json()["provider"] == "disabled"
