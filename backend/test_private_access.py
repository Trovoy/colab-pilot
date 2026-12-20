import asyncio
import json
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import asyncssh
import pytest

import private_access as access
import runtime_probe as probe
from models import Metrics


def test_sampler(monkeypatch):
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(stdout="GPU, 8192, 100, [N/A]"),
    )
    gpu = probe.gpu_snapshot()
    assert gpu["gpu_percent"] is None and gpu["vram_total_mib"] == 8192
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(stdout="GPU, 10, 5, 5\nGPU, 10, 4, 2"),
    )
    assert not any(v is not None for v in probe.gpu_snapshot().values())
    ticks = iter([(100, 50), (140, 60)])
    monkeypatch.setattr(probe, "cpu_ticks", lambda: next(ticks))
    monkeypatch.setattr(probe.time, "sleep", lambda _: None)
    assert probe.cpu() == 75
    assert probe.percent(2, 0) is None


def test_probe_script():
    raw = subprocess.check_output([sys.executable, "-I", probe.__file__], timeout=10)
    assert Metrics.model_validate_json(raw, strict=True).sampled_at


@pytest.mark.parametrize(
    "value", ["-oProxyCommand=test", "a b", "name@host", "localhost:22", "a\nb"]
)
def test_host_restriction(value):
    with pytest.raises(ValueError):
        access.host_name(value)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not shutil.which("ssh"), reason="OpenSSH unavailable")
def test_private_access(tmp_path):
    asyncio.run(asyncio.wait_for(exercise(tmp_path), 20))


async def exercise(tmp_path):
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    user_key = asyncssh.generate_private_key("ssh-ed25519")
    key = tmp_path / "client.key"
    key.write_bytes(user_key.export_private_key())
    key.chmod(0o600)
    if sys.platform == "win32":
        import csv

        row = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"]).decode(
            "ascii", "replace"
        )
        sid = next(csv.reader([row.strip()]))[1]
        subprocess.run(
            ["icacls", str(key), "/inheritance:r", "/grant:r", f"*{sid}:F"],
            check=True,
            capture_output=True,
        )
    pins = tmp_path / "test hosts"
    calls = []

    class Server(asyncssh.SSHServer):
        def public_key_auth_supported(self):
            return True

        def validate_public_key(self, user, key):
            return user == "pilot" and key == user_key.convert_to_public()

        def connection_requested(self, dest_host, dest_port, *_):
            if (dest_host, dest_port) != ("127.0.0.1", 18765):
                return False
            calls.append("forward")

            async def respond(reader, writer):
                if await reader.readexactly(4) == b"ping":
                    writer.write(b"pong")
                writer.close()

            return respond

    async def run(process):
        if (
            process.command != "python3 -I -"
            or await process.stdin.read() != Path(probe.__file__).read_bytes().decode()
        ):
            process.exit(1)
            return
        calls.append("probe")
        result = await asyncio.to_thread(probe.collect)
        process.stdout.write(json.dumps(result))
        process.exit(0)

    async with await asyncssh.create_server(
        Server, "127.0.0.1", 0, server_host_keys=[host_key], process_factory=run
    ) as server:
        port = server.get_port()

        def pin(key):
            pins.write_bytes(f"[127.0.0.1]:{port} ".encode() + key.export_public_key())

        pin(user_key)
        base = access.arguments("127.0.0.1", "pilot", key, pins, port)
        with pytest.raises(subprocess.CalledProcessError):
            await asyncio.to_thread(access.sample, base)
        assert not calls
        pin(host_key)
        try:
            metrics = await asyncio.to_thread(access.sample, base)
            assert metrics.source == "operator_ssh" and metrics.sampled_at
        except subprocess.CalledProcessError as exc:
            pytest.fail(exc.stderr.decode())
        local = free_port()
        proc = await asyncio.create_subprocess_exec(
            *access.forward_args(base, "pilot", local), stderr=asyncio.subprocess.PIPE
        )
        try:
            for _ in range(50):
                if proc.returncode is not None:
                    pytest.fail((await proc.stderr.read()).decode())
                try:
                    reader, writer = await asyncio.open_connection("127.0.0.1", local)
                    break
                except ConnectionRefusedError:
                    await asyncio.sleep(0.1)
            else:
                pytest.fail("No loopback listener")
            writer.write(b"ping")
            assert await reader.readexactly(4) == b"pong"
            writer.close()
            await writer.wait_closed()
            assert calls == ["probe", "forward"]
        finally:
            if proc.returncode is None:
                proc.terminate()
            await proc.wait()
