import importlib.util
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]


def load_deploy_module(name):
    path = ROOT / "deploy" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"deploy_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bootstrap_mod = load_deploy_module("bootstrap")
preflight_mod = load_deploy_module("preflight")


def valid_compose(
    root, *, mode="colab", token="a1b2c3d4" * 4, origin="https://pilot.example.invalid"
):
    env = {
        "PILOT_TOKEN": token,
        "PILOT_PROVIDER": mode,
        "PILOT_DATA_DIR": "/data",
        "PILOT_ORIGIN": origin,
    }
    volumes = [{"type": "volume", "source": "pilot_data", "target": "/data"}]
    if mode == "colab":
        env["PILOT_KEY_FILE"] = "/run/pilot/colab.key"
        volumes.append(
            {
                "type": "bind",
                "source": str(root / "secrets"),
                "target": "/run/pilot",
                "read_only": True,
            }
        )
    return {
        "name": "colab-pilot",
        "services": {
            "backend": {
                "read_only": True,
                "cap_drop": ["ALL"],
                "security_opt": ["no-new-privileges:true"],
                "ports": [
                    {"host_ip": "127.0.0.1", "published": "18765", "target": 8000}
                ],
                "environment": env,
                "volumes": volumes,
            }
        },
    }


def test_bootstrap_creates_private_files_without_echoing_secrets(tmp_path, capsys):
    created = bootstrap_mod.bootstrap(
        tmp_path,
        provider="colab",
        port=18765,
        origin="https://pilot.example.invalid",
        telegram_user_id="123456",
        telemetry=True,
    )
    assert set(created) == {".env", "secrets/colab.key", "probes/"}
    env_text = (tmp_path / ".env").read_text(encoding="ascii")
    key_bytes = (tmp_path / "secrets" / "colab.key").read_bytes().strip()
    Fernet(key_bytes)
    token = [
        line.split("=", 1)[1]
        for line in env_text.splitlines()
        if line.startswith("PILOT_TOKEN=")
    ][0]
    assert len(token) == 64 and token.isalnum()
    assert "PILOT_KEY_FILE=/run/pilot/colab.key" in env_text
    assert "PILOT_BOT_TOKEN_FILE=/run/pilot/telegram.key" in env_text
    assert "PILOT_TELEGRAM_USER_ID=123456" in env_text
    captured = capsys.readouterr()
    assert token not in captured.out + captured.err
    assert key_bytes.decode() not in captured.out + captured.err
    with pytest.raises(FileExistsError):
        bootstrap_mod.bootstrap(
            tmp_path, provider="colab", origin="https://pilot.example.invalid"
        )
    assert (tmp_path / "secrets" / "colab.key").read_bytes().strip() == key_bytes


@pytest.mark.parametrize(
    "kwargs",
    [
        {"provider": "colab", "origin": ""},
        {"provider": "colab", "origin": "http://pilot.example.invalid"},
        {"provider": "colab", "origin": "https://pilot.example.invalid/path"},
        {"provider": "mock", "origin": "http://127.0.0.1:18765", "port": 80},
        {
            "provider": "mock",
            "origin": "http://127.0.0.1:18765",
            "telegram_user_id": "abc",
        },
    ],
)
def test_bootstrap_rejects_unsafe_inputs(tmp_path, kwargs):
    with pytest.raises(ValueError):
        bootstrap_mod.bootstrap(tmp_path, **kwargs)
    assert not (tmp_path / ".env").exists()


def expected_bootstrap_errors(tmp_path):
    if sys.platform.startswith("linux"):
        return ["container user 10001 cannot read colab.key"]
    if os.name == "posix":
        return []
    return ["world-accessible colab.key"]


def test_preflight_inspect_config(tmp_path, monkeypatch):
    monkeypatch.setattr(preflight_mod, "ROOT", tmp_path)
    bootstrap_mod.bootstrap(
        tmp_path, provider="colab", origin="https://pilot.example.invalid"
    )
    config = valid_compose(tmp_path)
    errors, port = preflight_mod.inspect_config(config)
    assert errors == expected_bootstrap_errors(tmp_path) and port == 18765

    # Public bind is rejected.
    bad_bind = valid_compose(tmp_path)
    bad_bind["services"]["backend"]["ports"][0]["host_ip"] = "0.0.0.0"
    assert (
        "management binding must be loopback only"
        in preflight_mod.inspect_config(bad_bind)[0]
    )

    # Repetitive token is rejected.
    weak = valid_compose(tmp_path, token="a" * 32)
    assert any("token" in e for e in preflight_mod.inspect_config(weak)[0])

    # Missing colab key is rejected.
    no_key = valid_compose(tmp_path)
    no_key["services"]["backend"]["environment"].pop("PILOT_KEY_FILE")
    assert "missing Colab encryption key" in preflight_mod.inspect_config(no_key)[0]


def test_bootstrap_with_web_and_preflight(tmp_path, monkeypatch):
    monkeypatch.setattr(preflight_mod, "ROOT", tmp_path)
    created = bootstrap_mod.bootstrap(
        tmp_path,
        provider="colab",
        port=18765,
        web_port=18766,
        origin="https://pilot.example.invalid",
        with_web=True,
        allow_allocate=True,
    )
    assert set(created) == {".env", "secrets/colab.key"}
    env_text = (tmp_path / ".env").read_text(encoding="ascii")
    assert (
        "COMPOSE_FILE=docker-compose.yml:deploy/integrations.yml:deploy/web.yml"
        in env_text
    )
    assert "PILOT_WEB_PORT=18766" in env_text
    assert "PILOT_COLAB_ALLOW_ALLOCATE=true" in env_text

    config = valid_compose(tmp_path)
    config["services"]["web"] = {
        "read_only": True,
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "ports": [{"host_ip": "127.0.0.1", "published": "18766", "target": 8080}],
    }
    errors, port = preflight_mod.inspect_config(config)
    assert errors == expected_bootstrap_errors(tmp_path) and port == 18765

    # Public web bind is rejected.
    config["services"]["web"]["ports"][0]["host_ip"] = "0.0.0.0"
    assert (
        "web binding must be loopback only" in preflight_mod.inspect_config(config)[0]
    )


def test_linux_preflight_permissions_for_secrets_and_probes(tmp_path, monkeypatch):
    monkeypatch.setattr(preflight_mod, "ROOT", tmp_path)
    monkeypatch.setattr(preflight_mod.sys, "platform", "linux")
    bootstrap_mod.bootstrap(
        tmp_path,
        provider="colab",
        origin="https://pilot.example.invalid",
        telemetry=True,
    )

    def norm(path):
        return os.path.normcase(os.path.abspath(str(path)))

    secrets_dir = norm(tmp_path / "secrets")
    key_file = norm(tmp_path / "secrets" / "colab.key")
    probes_dir = norm(tmp_path / "probes")

    config = valid_compose(tmp_path)
    config["services"]["backend"]["environment"]["PILOT_PROBE_DIR"] = (
        "/run/pilot-probes"
    )
    config["services"]["backend"]["volumes"].append(
        {
            "type": "bind",
            "source": str(tmp_path / "probes"),
            "target": "/run/pilot-probes",
            "read_only": True,
        }
    )

    real_stat = Path.stat
    overrides = {}

    def fake_stat(self, *args, **kwargs):
        key = norm(self)
        if key in overrides:
            return overrides[key]
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", fake_stat)

    # Stage 1: freshly bootstrapped (uid=1000, gid=1000, 0700/0600) fails Linux backend readability & probe setgid checks.
    overrides[secrets_dir] = SimpleNamespace(
        st_mode=stat.S_IFDIR | 0o700, st_uid=1000, st_gid=1000, st_size=4096
    )
    overrides[key_file] = SimpleNamespace(
        st_mode=stat.S_IFREG | 0o600, st_uid=1000, st_gid=1000, st_size=45
    )
    overrides[probes_dir] = SimpleNamespace(
        st_mode=stat.S_IFDIR | 0o750, st_uid=1000, st_gid=1000, st_size=4096
    )
    errors, _ = preflight_mod.inspect_config(config)
    assert "container user 10001 cannot read colab.key" in errors
    assert "invalid or writable probe mount" in errors

    # Stage 2: gid=10001 on probes WITHOUT setgid (0750) is still rejected.
    overrides[secrets_dir] = SimpleNamespace(
        st_mode=stat.S_IFDIR | 0o750, st_uid=1000, st_gid=10001, st_size=4096
    )
    overrides[key_file] = SimpleNamespace(
        st_mode=stat.S_IFREG | 0o640, st_uid=1000, st_gid=10001, st_size=45
    )
    overrides[probes_dir] = SimpleNamespace(
        st_mode=stat.S_IFDIR | 0o750, st_uid=1000, st_gid=10001, st_size=4096
    )
    assert preflight_mod.inspect_config(config)[0] == [
        "invalid or writable probe mount"
    ]

    # Stage 3: gid=10001 + 0750/0640 on secrets and gid=10001 + 2750 on probes passes cleanly.
    overrides[probes_dir] = SimpleNamespace(
        st_mode=stat.S_IFDIR | 0o2750, st_uid=1000, st_gid=10001, st_size=4096
    )
    assert preflight_mod.inspect_config(config)[0] == []
