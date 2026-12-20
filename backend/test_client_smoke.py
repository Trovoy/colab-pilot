import asyncio
import json
import os
import secrets
import shutil
import socket
from pathlib import Path

import pytest
import uvicorn
import websockets
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from main import create_app
from test_integrations import authorize, fake_google

ROOT = Path(__file__).resolve().parent

FRONTEND_READY = (
    bool(shutil.which("node"))
    and (ROOT.parent / "frontend/node_modules/rolldown").is_dir()
)


@pytest.mark.skipif(not FRONTEND_READY, reason="Frontend dependencies not installed")
def test_frontend_client(tmp_path, monkeypatch):
    for key in ("PILOT_BOT_TOKEN", "PILOT_BOT_TOKEN_FILE", "PILOT_TELEGRAM_USER_ID"):
        monkeypatch.delenv(key, raising=False)
    asyncio.run(smoke(tmp_path, mode="mock", monkeypatch=monkeypatch))


@pytest.mark.skipif(not FRONTEND_READY, reason="Frontend dependencies not installed")
def test_frontend_client_colab(tmp_path, monkeypatch):
    for key in ("PILOT_BOT_TOKEN", "PILOT_BOT_TOKEN_FILE", "PILOT_TELEGRAM_USER_ID"):
        monkeypatch.delenv(key, raising=False)
    key = tmp_path / "colab.key"
    key.write_bytes(Fernet.generate_key())
    monkeypatch.setenv("PILOT_KEY_FILE", str(key))
    seen = fake_google(monkeypatch)
    token = secrets.token_hex(32)
    with TestClient(
        create_app(token, mode="colab", data_dir=tmp_path, run_worker=False),
        headers={"Authorization": "Bearer " + token},
    ) as client:
        authorize(client)
    asyncio.run(smoke(tmp_path, mode="colab", monkeypatch=monkeypatch, token=token))
    assert len(seen) >= 3


async def smoke(tmp_path, *, mode, monkeypatch, token=None):
    token = token or secrets.token_hex(32)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        monkeypatch.setenv("PILOT_ORIGIN", origin)
        app = create_app(token, mode=mode, data_dir=tmp_path)
        server = uvicorn.Server(
            uvicorn.Config(
                app, log_level="error", access_log=False, ws="websockets-sansio"
            )
        )
        url = f"{origin}/api/v1"
        ws_url = f"ws://127.0.0.1:{port}/api/v1/ws"
        worker = asyncio.create_task(server.serve(sockets=[sock]))
        process = None
        received_events = []

        async def listen_ws():
            async with websockets.connect(ws_url, origin=origin, open_timeout=5) as ws:
                await ws.send(json.dumps({"type": "authenticate", "token": token}))
                ready = json.loads(await asyncio.wait_for(ws.recv(), 5))
                assert ready["type"] == "ready"
                while True:
                    raw = await ws.recv()
                    received_events.append(json.loads(raw)["type"])

        ws_task = None
        try:
            async with asyncio.timeout(25):
                while not server.started:
                    if worker.done():
                        raise RuntimeError("Server startup failed")
                    await asyncio.sleep(0.02)
                ws_task = asyncio.create_task(listen_ws())
                await asyncio.sleep(0.1)
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if k.upper()
                    in {
                        "PATH",
                        "SYSTEMROOT",
                        "TEMP",
                        "TMP",
                        "HOME",
                        "USERPROFILE",
                        "LOCALAPPDATA",
                    }
                }
                process = await asyncio.create_subprocess_exec(
                    "node",
                    str(ROOT / "client_smoke.mjs"),
                    env={
                        **env,
                        "SMOKE_URL": url,
                        "SMOKE_TOKEN": token,
                        "SMOKE_MODE": mode,
                    },
                    stderr=asyncio.subprocess.PIPE,
                )
                _, err = await process.communicate()
                assert process.returncode == 0, err.decode(errors="replace")[-1600:]
                await asyncio.sleep(0.6)
        finally:
            if ws_task:
                ws_task.cancel()
                try:
                    await ws_task
                except asyncio.CancelledError:
                    pass
            if process and process.returncode is None:
                process.kill()
                await process.wait()
            server.should_exit = True
            await worker
    assert "settings.updated" in received_events
    assert "template.updated" in received_events
    if mode == "mock":
        assert "task.started" in received_events
        assert "session.released" in received_events
