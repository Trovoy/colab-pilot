from types import SimpleNamespace

from fastapi.testclient import TestClient

import web_auth
from main import create_app
from test_runtime import TOKEN


def test_httponly_cookie_login_api_ws_and_logout(tmp_path, monkeypatch):
    origin = "https://pilot.example.invalid"
    monkeypatch.setenv("PILOT_ORIGIN", origin)
    with TestClient(
        create_app(TOKEN, mode="mock", data_dir=tmp_path, run_worker=False),
        base_url=origin,
    ) as c:
        # Unauthenticated status check is public and reveals no private data.
        st = c.get("/api/v1/auth/session")
        assert st.status_code == 200
        body = st.json()
        assert body["authenticated"] is False
        assert body["passkey_registered"] is False
        assert body["passkey_supported"] is True
        assert body["rp_id"] == "pilot.example.invalid"

        # Protected endpoints still reject unauthenticated requests.
        assert c.get("/api/v1/system/health").status_code == 401

        # Wrong token rejected.
        assert (
            c.post("/api/v1/auth/session/login", json={"token": "wrong"}).status_code
            == 401
        )

        # Valid token sets HttpOnly Secure SameSite=Strict cookie.
        res = c.post("/api/v1/auth/session/login", json={"token": TOKEN})
        assert res.status_code == 200
        assert res.json()["authenticated"] is True
        set_cookie = res.headers.get("set-cookie", "")
        assert "pilot_session=" in set_cookie
        assert "HttpOnly" in set_cookie
        assert "Secure" in set_cookie
        assert (
            "SameSite=strict" in set_cookie.lower()
            or "samesite=strict" in set_cookie.lower()
        )

        # Subsequent API calls work via cookie alone (no Bearer header).
        assert c.get("/api/v1/system/health").status_code == 200
        assert c.get("/api/v1/auth/session").json()["method"] == "cookie"

        # WebSocket accepts cookie auth with exact Origin.
        cookie_hdr = f"pilot_session={c.cookies['pilot_session']}"
        with c.websocket_connect(
            "/api/v1/ws", headers={"origin": origin, "cookie": cookie_hdr}
        ) as ws:
            ws.send_json({"type": "authenticate", "use_cookie": True})
            frame = ws.receive_json()
            assert frame["type"] == "ready"

        # Logout revokes cookie immediately.
        assert c.post("/api/v1/auth/session/logout").status_code == 200
        assert c.get("/api/v1/system/health").status_code == 401


def credential(options, identifier):
    import json

    raw = json.dumps({"challenge": options.json()["challenge"]}).encode()
    return {
        "id": identifier,
        "response": {"clientDataJSON": web_auth.bytes_to_base64url(raw)},
    }


def test_passkey_registration_and_login_flow(tmp_path, monkeypatch):
    origin = "https://pilot.example.invalid"
    monkeypatch.setenv("PILOT_ORIGIN", origin)
    monkeypatch.setattr(
        web_auth,
        "verify_registration_response",
        lambda **kwargs: SimpleNamespace(
            credential_id=b"cred-1234",
            credential_public_key=b"pubkey-5678",
            sign_count=1,
        ),
    )
    monkeypatch.setattr(
        web_auth,
        "verify_authentication_response",
        lambda **kwargs: SimpleNamespace(new_sign_count=2),
    )
    with TestClient(
        create_app(TOKEN, mode="mock", data_dir=tmp_path, run_worker=False),
        base_url=origin,
    ) as c:
        # Login with token first.
        assert (
            c.post("/api/v1/auth/session/login", json={"token": TOKEN}).status_code
            == 200
        )

        # Request registration options & verify.
        opts = c.post("/api/v1/auth/passkey/register/options")
        assert opts.status_code == 200
        assert opts.json()["rp"]["id"] == "pilot.example.invalid"

        reg = c.post(
            "/api/v1/auth/passkey/register/verify",
            json={"credential": credential(opts, "Y3JlZC0xMjM0"), "label": "1Password"},
        )
        assert reg.status_code == 200
        cred_id = reg.json()["id"]
        assert reg.json()["label"] == "1Password"
        assert c.get("/api/v1/auth/passkeys").json()["total"] == 1

        # Logout, then login with Passkey!
        assert c.post("/api/v1/auth/session/logout").status_code == 200
        assert c.get("/api/v1/auth/session").json()["passkey_registered"] is True
        assert c.get("/api/v1/system/health").status_code == 401

        login_opts = c.post("/api/v1/auth/passkey/login/options")
        assert login_opts.status_code == 200
        assert c.post("/api/v1/auth/passkey/login/options").status_code == 200
        assert login_opts.json()["rpId"] == "pilot.example.invalid"

        logged = c.post(
            "/api/v1/auth/passkey/login/verify",
            json={"credential": credential(login_opts, cred_id)},
        )
        assert logged.status_code == 200
        assert logged.json()["authenticated"] is True
        assert c.get("/api/v1/system/health").status_code == 200

        # Delete passkey cleanly.
        assert c.delete(f"/api/v1/auth/passkeys/{cred_id}").status_code == 200
        assert c.get("/api/v1/auth/passkeys").json()["total"] == 0


def test_cookie_origin_and_login_limit(tmp_path, monkeypatch):
    origin = "https://pilot.example.invalid"
    monkeypatch.setenv("PILOT_ORIGIN", origin)
    with TestClient(
        create_app(TOKEN, mode="mock", data_dir=tmp_path, run_worker=False),
        base_url=origin,
    ) as c:
        url = "/api/v1/auth/session/login"
        assert (
            c.post(url, json={"token": TOKEN}, headers={"Origin": origin}).status_code
            == 200
        )
        assert (
            c.post(
                "/api/v1/auth/session/logout", headers={"Origin": "https://bad.invalid"}
            ).status_code
            == 403
        )
        assert c.get("/api/v1/system/health").status_code == 200
        for _ in range(29):
            assert c.post(url, json={"token": "wrong"}).status_code == 401
        response = c.post(url, json={"token": "wrong"})
        assert response.status_code == 429 and response.headers["Retry-After"] == "60"


def test_auth_contract_covers_all_routes():
    from contract import paths

    for route in web_auth.router(None).routes:
        for method in route.methods:
            operation = paths[route.path][method.lower()]
            assert (operation.get("security") == []) == (
                route.path in web_auth.PUBLIC_AUTH_PATHS
            )
            assert not any(
                p["name"] == "Idempotency-Key" for p in operation["parameters"]
            )
