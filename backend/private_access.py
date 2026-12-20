"""Operator CLI for an existing SSH endpoint. No Colab or shell auto-creation."""

import argparse
import ipaddress
import re
import shutil
import subprocess
from pathlib import Path

from models import Metrics
from telemetry import publish

PORTS = {"pilot": 18765, "comfyui": 8188, "llama_cpp": 8080, "jupyter": 8888}


def port(value):
    n = int(value)
    if not 1 <= n <= 65535:
        raise ValueError("Invalid port")
    return n


def host_name(value):
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        if len(value) > 253 or not all(
            re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", s)
            for s in value.split(".")
        ):
            raise ValueError("Invalid host") from None
        return value


def arguments(host, user, identity, known_hosts, ssh_port=22):
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.-]{0,63}", user):
        raise ValueError("Invalid SSH username")
    ssh = shutil.which("ssh")
    if not ssh:
        raise ValueError("OpenSSH client required")
    key = Path(identity).resolve(strict=True)
    pins = Path(known_hosts).resolve(strict=True)
    if (
        not key.is_file()
        or not pins.is_file()
        or any(c in str(pins) for c in '"%$\r\n')
    ):
        raise ValueError("Invalid SSH file")
    args = [
        ssh,
        "-F",
        "none",
        "-T",
        "-i",
        str(key),
        "-p",
        str(port(ssh_port)),
        "-l",
        user,
    ]
    for setting in (
        "BatchMode=yes",
        "IdentitiesOnly=yes",
        "IdentityAgent=none",
        "ForwardAgent=no",
        "ForwardX11=no",
        "StrictHostKeyChecking=yes",
        f'UserKnownHostsFile="{pins.as_posix()}"',
        "GlobalKnownHostsFile=none",
        "UpdateHostKeys=no",
        "ExitOnForwardFailure=yes",
        "ConnectTimeout=10",
        "ServerAliveInterval=15",
        "ServerAliveCountMax=3",
    ):
        args.extend(["-o", setting])
    return args + [host_name(host)]


def forward_args(base, service, local_port=None):
    remote = PORTS[service]
    local = port(local_port if local_port is not None else remote)
    if local < 1024:
        raise ValueError("Use an unprivileged local port")
    return [*base[:-1], "-N", "-L", f"127.0.0.1:{local}:127.0.0.1:{remote}", base[-1]]


def sample(base):
    source = Path(__file__).with_name("runtime_probe.py").read_bytes()
    result = subprocess.run(
        [*base, "python3 -I -"],
        input=source,
        capture_output=True,
        timeout=25,
        check=True,
    )
    if len(result.stdout) > 4096:
        raise ValueError("Unexpected probe response")
    metrics = Metrics.model_validate_json(result.stdout, strict=True)
    if not metrics.sampled_at:
        raise ValueError("Missing sample timestamp")
    metrics.source = "operator_ssh"
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=[*PORTS, "metrics"])
    parser.add_argument("--host", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--identity", required=True, type=Path)
    parser.add_argument("--known-hosts", required=True, type=Path)
    parser.add_argument("--ssh-port", type=port, default=22)
    parser.add_argument("--local-port", type=port)
    parser.add_argument("--publish-dir", type=Path)
    parser.add_argument("--session-id")
    args = parser.parse_args()
    if bool(args.publish_dir) != bool(args.session_id) or (
        args.publish_dir and args.action != "metrics"
    ):
        parser.error("Use --publish-dir and --session-id together for metrics only")
    try:
        base = arguments(
            args.host, args.user, args.identity, args.known_hosts, args.ssh_port
        )
        if args.action == "metrics":
            if args.local_port:
                parser.error("metrics does not bind a local port")
            metrics = sample(base)
            if args.publish_dir:
                publish(args.publish_dir, args.session_id, metrics)
            else:
                print(metrics.model_dump_json())
        else:
            subprocess.run(forward_args(base, args.action, args.local_port), check=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        parser.exit(
            1, "SSH operation failed. Check host pin, identity, service and port.\n"
        )
    except KeyboardInterrupt:
        parser.exit(130)


if __name__ == "__main__":
    main()
