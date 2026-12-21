"""Validate a first install without starting containers or printing resolved secrets."""

import argparse
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def readable_by_backend(path, directory=False):
    if not sys.platform.startswith("linux"):
        return True
    info = path.stat()
    bits = 5 if directory else 4
    shift = 6 if info.st_uid == 10001 else 3 if info.st_gid == 10001 else 0
    return (info.st_mode >> shift) & bits == bits


def inspect_config(config):
    errors = []

    def require(condition, reason):
        if not condition:
            errors.append(reason)

    require(config.get("name") == "colab-pilot", "unexpected project name")
    services = config["services"]
    require(
        set(services) <= {"backend", "web"} and "backend" in services,
        "unexpected services",
    )
    app = services["backend"]
    require(
        app.get("read_only")
        and not app.get("privileged")
        and "ALL" in app.get("cap_drop", [])
        and "no-new-privileges:true" in app.get("security_opt", []),
        "container restrictions missing",
    )
    require(
        not app.get("network_mode")
        and not app.get("devices")
        and not app.get("cap_add"),
        "unsafe container settings",
    )
    ports = app.get("ports", [])
    require(
        len(ports) == 1
        and ports[0].get("host_ip") == "127.0.0.1"
        and ports[0].get("target") == 8000,
        "management binding must be loopback only",
    )
    port = int(ports[0]["published"]) if ports else 0
    require(1024 <= port <= 65535, "invalid management port")
    if "web" in services:
        web = services["web"]
        require(
            web.get("read_only")
            and not web.get("privileged")
            and "ALL" in web.get("cap_drop", [])
            and "no-new-privileges:true" in web.get("security_opt", []),
            "web container restrictions missing",
        )
        web_ports = web.get("ports", [])
        require(
            len(web_ports) == 1
            and web_ports[0].get("host_ip") == "127.0.0.1"
            and web_ports[0].get("target") == 8080,
            "web binding must be loopback only",
        )
        web_port = int(web_ports[0]["published"]) if web_ports else 0
        require(
            1024 <= web_port <= 65535 and web_port != port,
            "invalid web port",
        )
    env = app["environment"]
    token = env.get("PILOT_TOKEN") or ""
    require(
        len(token) >= 32
        and token.isascii()
        and token.isalnum()
        and len(set(token)) >= 8,
        "operator token missing, invalid or repetitive",
    )
    mode = env.get("PILOT_PROVIDER")
    require(mode in {"disabled", "mock", "colab"}, "invalid provider")
    origin = env.get("PILOT_ORIGIN") or ""
    if origin:
        url = urlsplit(origin)
        require(
            bool(url.hostname)
            and not url.username
            and not url.password
            and not url.path
            and not url.query
            and not url.fragment
            and (
                url.scheme == "https"
                or (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"})
            ),
            "invalid exact management origin",
        )
        if url.port == 0:
            errors.append("invalid origin port")
    elif mode != "disabled":
        errors.append("PILOT_ORIGIN missing")
    mounts = {v["target"]: v for v in app.get("volumes", [])}
    require(
        set(mounts) <= {"/data", "/run/pilot", "/run/pilot-probes"}
        and mounts.get("/data", {}).get("type") == "volume",
        "unexpected mounts or missing data volume",
    )
    probe = mounts.get("/run/pilot-probes")
    if probe or env.get("PILOT_PROBE_DIR"):
        directory = ROOT / "probes"
        require(
            mode == "colab"
            and env.get("PILOT_PROBE_DIR") == "/run/pilot-probes"
            and probe
            and probe.get("type") == "bind"
            and probe.get("read_only")
            and Path(probe["source"]).resolve() == directory.resolve()
            and directory.is_dir()
            and not directory.is_symlink()
            and not directory.stat().st_mode & 0o022
            and readable_by_backend(directory, directory=True)
            and (
                not sys.platform.startswith("linux")
                or (
                    directory.stat().st_gid == 10001
                    and directory.stat().st_mode & 0o2000
                )
            ),
            "invalid or writable probe mount",
        )
    secret_mount = mounts.get("/run/pilot")
    if secret_mount:
        require(
            secret_mount.get("type") == "bind"
            and secret_mount.get("read_only")
            and Path(secret_mount["source"]).resolve() == (ROOT / "secrets").resolve(),
            "invalid private secret mount",
        )
    key = env.get("PILOT_KEY_FILE")
    bot = env.get("PILOT_BOT_TOKEN_FILE")
    user = env.get("PILOT_TELEGRAM_USER_ID") or ""
    if mode == "colab":
        require(bool(key), "missing Colab encryption key")
    if user or bot:
        require(
            bool(bot and user.isdecimal() and int(user) > 0),
            "incomplete Telegram configuration",
        )
    for value, name in ((key, "colab.key"), (bot, "telegram.key")):
        if not value:
            continue
        path = ROOT / "secrets" / name
        require(
            secret_mount and value == "/run/pilot/" + name,
            "secret path must match read-only mount",
        )
        require(
            path.is_file() and not path.is_symlink() and path.stat().st_size > 0,
            "missing or invalid " + name,
        )
        if path.is_file():
            require(
                readable_by_backend(path.parent, directory=True)
                and readable_by_backend(path),
                "container user 10001 cannot read " + name,
            )
            require(not path.stat().st_mode & 0o007, "world-accessible " + name)
    return errors, port


def command(args):
    result = subprocess.run(args, cwd=ROOT, timeout=30, capture_output=True, check=True)
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--integrations", action="store_true")
    parser.add_argument("--web", action="store_true")
    parser.add_argument("--telemetry", action="store_true")
    parser.add_argument("--config-only", action="store_true")
    parser.add_argument("--compose-bin", type=Path, help="Standalone Compose v2 binary")
    args = parser.parse_args()
    compose = (
        [str(args.compose_bin.resolve())] if args.compose_bin else ["docker", "compose"]
    )
    compose += ["-f", "docker-compose.yml"]
    if args.integrations:
        compose += ["-f", "deploy/integrations.yml"]
    if args.web:
        compose += ["-f", "deploy/web.yml"]
    if args.telemetry:
        compose += ["-f", "deploy/telemetry.yml"]
    try:
        config = json.loads(command([*compose, "config", "--format", "json"]))
        errors, port = inspect_config(config)
        web_ports = config.get("services", {}).get("web", {}).get("ports", [])
        web_port = int(web_ports[0]["published"]) if web_ports else None
        env = ROOT / ".env"
        if env.is_file() and env.stat().st_mode & 0o077:
            errors.append("restrict .env to its owner")
        if not args.config_only:
            if sys.platform != "linux":
                errors.append("first install requires a Linux host")
            if os.environ.get("DOCKER_HOST") or not command(
                [
                    "docker",
                    "context",
                    "inspect",
                    "--format",
                    "{{.Endpoints.docker.Host}}",
                ]
            ).strip().startswith(b"unix://"):
                errors.append("local Docker socket required")
            elif command(
                [
                    "docker",
                    "ps",
                    "-aq",
                    "--filter",
                    "label=com.docker.compose.project=colab-pilot",
                ]
            ).strip():
                errors.append("existing Compose project detected")
            elif command(
                [
                    "docker",
                    "volume",
                    "ls",
                    "-q",
                    "--filter",
                    "name=^colab-pilot_pilot_data$",
                ]
            ).strip():
                errors.append("existing database volume detected")
            for check_port, label in (
                (port, "management port unavailable"),
                *([(web_port, "web port unavailable")] if web_port else []),
            ):
                with socket.socket() as sock:
                    try:
                        sock.bind(("127.0.0.1", check_port))
                    except OSError:
                        errors.append(label)
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ):
        parser.exit(
            2,
            "Preflight incomplete. Check Compose, environment, Docker access and configuration.\n",
        )
    if errors:
        parser.exit(1, "\n".join(errors) + "\n")
    print("Configuration valid" if args.config_only else "First-install checks passed")


if __name__ == "__main__":
    main()
