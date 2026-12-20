"""Initialize .env and private secret files without overwriting existing state or echoing secrets."""

import argparse
import base64
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def valid_origin(value):
    url = urlsplit(value)
    if (
        not url.hostname
        or url.username
        or url.password
        or url.path
        or url.query
        or url.fragment
        or url.port == 0
    ):
        return False
    return url.scheme == "https" or (
        url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"}
    )


def write_private(path, data):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    if os.name == "posix":
        os.chmod(path, 0o600)


def bootstrap(
    root,
    *,
    provider="colab",
    port=18765,
    web_port=18766,
    origin="",
    telegram_user_id=None,
    telemetry=False,
    with_web=False,
    allow_allocate=False,
):
    root = Path(root)
    if provider not in {"disabled", "mock", "colab"}:
        raise ValueError("invalid provider")
    if not 1024 <= port <= 65535:
        raise ValueError("invalid port")
    if with_web and (not 1024 <= web_port <= 65535 or web_port == port):
        raise ValueError("invalid web port")
    if provider != "disabled":
        if not origin or not valid_origin(origin):
            raise ValueError("valid PILOT_ORIGIN is required")
    elif origin and not valid_origin(origin):
        raise ValueError("invalid PILOT_ORIGIN")
    if telegram_user_id is not None and (
        not str(telegram_user_id).isdecimal() or int(telegram_user_id) <= 0
    ):
        raise ValueError("invalid Telegram user ID")
    if allow_allocate and provider != "colab":
        raise ValueError("allow_allocate requires provider=colab")

    env_path = root / ".env"
    if env_path.exists():
        raise FileExistsError(".env already exists; refusing to overwrite")

    created = []
    secrets_dir = root / "secrets"
    need_secrets = provider == "colab" or telegram_user_id is not None
    if need_secrets:
        secrets_dir.mkdir(exist_ok=True, mode=0o700)
        if os.name == "posix":
            os.chmod(secrets_dir, 0o700)

    if provider == "colab":
        key_path = secrets_dir / "colab.key"
        if not key_path.exists():
            key = base64.urlsafe_b64encode(secrets.token_bytes(32))
            write_private(key_path, key + b"\n")
            created.append("secrets/colab.key")

    if telemetry:
        probes_dir = root / "probes"
        probes_dir.mkdir(exist_ok=True, mode=0o750)
        if os.name == "posix":
            os.chmod(probes_dir, 0o750)
        created.append("probes/")

    compose_files = ["docker-compose.yml"]
    if need_secrets:
        compose_files.append("deploy/integrations.yml")
    if with_web:
        compose_files.append("deploy/web.yml")
    if telemetry:
        compose_files.append("deploy/telemetry.yml")

    lines = [
        f"COMPOSE_FILE={':'.join(compose_files)}",
        f"PILOT_TOKEN={secrets.token_hex(32)}",
        f"PILOT_PORT={port}",
    ]
    if with_web:
        lines.append(f"PILOT_WEB_PORT={web_port}")
    lines.extend(
        [
            f"PILOT_PROVIDER={provider}",
            f"PILOT_COLAB_ALLOW_ALLOCATE={'true' if allow_allocate else 'false'}",
            f"PILOT_ORIGIN={origin}",
        ]
    )
    if provider == "colab":
        lines.append("PILOT_KEY_FILE=/run/pilot/colab.key")
    if telegram_user_id is not None:
        lines.append("PILOT_BOT_TOKEN_FILE=/run/pilot/telegram.key")
        lines.append(f"PILOT_TELEGRAM_USER_ID={telegram_user_id}")

    write_private(env_path, ("\n".join(lines) + "\n").encode("ascii"))
    created.append(".env")
    return created


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--provider", choices=("disabled", "mock", "colab"), default="colab"
    )
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--web-port", type=int, default=18766)
    parser.add_argument("--web", action="store_true", help="Include deploy/web.yml")
    parser.add_argument(
        "--allow-allocate",
        action="store_true",
        help="Enable live Colab GPU allocation (PILOT_COLAB_ALLOW_ALLOCATE=true)",
    )
    parser.add_argument("--origin", default="")
    parser.add_argument("--telegram-user-id", default=None)
    parser.add_argument("--telemetry", action="store_true")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        created = bootstrap(
            args.root,
            provider=args.provider,
            port=args.port,
            web_port=args.web_port,
            origin=args.origin,
            telegram_user_id=args.telegram_user_id,
            telemetry=args.telemetry,
            with_web=args.web,
            allow_allocate=args.allow_allocate,
        )
    except (ValueError, FileExistsError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print("Prepared: " + ", ".join(created))
    if args.telegram_user_id is not None:
        print(
            "Place your BotFather token on one line in secrets/telegram.key (chmod 640, group 10001)."
        )


if __name__ == "__main__":
    main()
