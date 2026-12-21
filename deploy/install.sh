#!/usr/bin/env bash
set -euo pipefail

# Colab Pilot one-click Linux deployment script.
# Supports both interactive setup and non-interactive flags for automation / AI agents.
# Never prints PILOT_TOKEN, colab.key, or telegram.key to stdout/stderr.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT}"

PROVIDER="colab"
ORIGIN=""
PORT="18765"
WEB_PORT="18766"
TELEGRAM_USER_ID=""
TELEGRAM_TOKEN_FILE=""
ALLOW_ALLOCATE="false"
TELEMETRY="false"
NON_INTERACTIVE="false"
SKIP_START="false"

usage() {
  cat <<'EOF'
Usage: ./deploy/install.sh [options]

Options:
  --origin URL                Exact browser origin (e.g. https://pilot.example.com)
  --provider MODE             colab (default) | mock | disabled
  --allow-allocate            Set PILOT_COLAB_ALLOW_ALLOCATE=true (only for colab mode)
  --port PORT                 Loopback backend port (default: 18765)
  --web-port PORT             Loopback web UI port (default: 18766)
  --telegram-user-id ID       Optional single numeric Telegram user ID
  --telegram-token-file PATH  Optional file containing BotFather token (copied to secrets/telegram.key)
  --telemetry                 Enable optional SSH probe directory mount
  --non-interactive           Fail instead of prompting for missing inputs
  --skip-start                Run bootstrap, permissions and preflight only (do not run docker compose up)
  -h, --help                  Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --origin) ORIGIN="${2:?missing value for --origin}"; shift 2 ;;
    --provider) PROVIDER="${2:?missing value for --provider}"; shift 2 ;;
    --allow-allocate) ALLOW_ALLOCATE="true"; shift ;;
    --port) PORT="${2:?missing value for --port}"; shift 2 ;;
    --web-port) WEB_PORT="${2:?missing value for --web-port}"; shift 2 ;;
    --telegram-user-id) TELEGRAM_USER_ID="${2:?missing value for --telegram-user-id}"; shift 2 ;;
    --telegram-token-file) TELEGRAM_TOKEN_FILE="${2:?missing value for --telegram-token-file}"; shift 2 ;;
    --telemetry) TELEMETRY="true"; shift ;;
    --non-interactive) NON_INTERACTIVE="true"; shift ;;
    --skip-start) SKIP_START="true"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "Error: required command '$1' is not installed." >&2
    exit 1
  fi
}

require_cmd python3
require_cmd docker
if ! docker compose version >/dev/null 2>&1; then
  echo "Error: Docker Compose v2 ('docker compose') is required." >&2
  exit 1
fi

echo "==> Colab Pilot Linux Installer (${ROOT})"

if [[ -f "${ROOT}/.env" ]]; then
  echo "Note: .env already exists; keeping existing configuration and secrets."
else
  if [[ -z "${ORIGIN}" && "${PROVIDER}" != "disabled" ]]; then
    if [[ "${NON_INTERACTIVE}" == "true" ]]; then
      echo "Error: --origin is required in non-interactive mode (e.g. https://pilot.example.com)." >&2
      exit 1
    fi
    read -r -p "Enter your exact HTTPS origin (e.g. https://pilot.example.com): " ORIGIN
  fi

  if [[ -z "${TELEGRAM_USER_ID}" && "${NON_INTERACTIVE}" != "true" ]]; then
    read -r -p "Optional Telegram numeric user ID (leave empty to skip): " TELEGRAM_USER_ID
  fi

  BOOTSTRAP_ARGS=(
    python3 deploy/bootstrap.py
    --provider "${PROVIDER}"
    --origin "${ORIGIN}"
    --port "${PORT}"
    --web-port "${WEB_PORT}"
    --web
  )
  if [[ "${ALLOW_ALLOCATE}" == "true" ]]; then
    BOOTSTRAP_ARGS+=(--allow-allocate)
  fi
  if [[ -n "${TELEGRAM_USER_ID}" ]]; then
    BOOTSTRAP_ARGS+=(--telegram-user-id "${TELEGRAM_USER_ID}")
  fi
  if [[ "${TELEMETRY}" == "true" ]]; then
    BOOTSTRAP_ARGS+=(--telemetry)
  fi

  "${BOOTSTRAP_ARGS[@]}"
fi

# Populate optional Telegram token securely without echoing it
if [[ -n "${TELEGRAM_TOKEN_FILE}" ]]; then
  if [[ ! -f "${TELEGRAM_TOKEN_FILE}" ]]; then
    echo "Error: --telegram-token-file not found: ${TELEGRAM_TOKEN_FILE}" >&2
    exit 1
  fi
  mkdir -p "${ROOT}/secrets"
  tr -d '\r\n' < "${TELEGRAM_TOKEN_FILE}" > "${ROOT}/secrets/telegram.key"
  printf '\n' >> "${ROOT}/secrets/telegram.key"
  chmod 600 "${ROOT}/secrets/telegram.key"
elif [[ -n "${TELEGRAM_USER_ID}" && ! -s "${ROOT}/secrets/telegram.key" ]]; then
  if [[ "${NON_INTERACTIVE}" == "true" ]]; then
    echo "Error: --telegram-user-id was set, but secrets/telegram.key is missing. Pass --telegram-token-file or create secrets/telegram.key first." >&2
    exit 1
  fi
  read -r -s -p "Enter Telegram BotFather token (hidden input): " TG_TOKEN
  echo ""
  if [[ -z "${TG_TOKEN}" ]]; then
    echo "Error: empty Telegram token." >&2
    exit 1
  fi
  printf '%s\n' "${TG_TOKEN}" > "${ROOT}/secrets/telegram.key"
  unset TG_TOKEN
  chmod 600 "${ROOT}/secrets/telegram.key"
fi

# Ensure container UID/GID 10001 can read secrets/ while keeping world bits = 0
if [[ -d "${ROOT}/secrets" ]]; then
  CURRENT_UID="$(id -u)"
  if [[ "${CURRENT_UID}" -eq 0 ]]; then
    chown -R 0:10001 "${ROOT}/secrets"
  elif command -v sudo >/dev/null 2>&1; then
    sudo chown -R "${CURRENT_UID}:10001" "${ROOT}/secrets"
  else
    echo "Warning: unable to set group 10001 on secrets/ automatically (not root and no sudo)." >&2
    echo "Run as root: chown -R ${CURRENT_UID}:10001 ${ROOT}/secrets" >&2
  fi
  chmod 750 "${ROOT}/secrets"
  find "${ROOT}/secrets" -maxdepth 1 -type f -name '*.key' -exec chmod 640 {} +
fi

if [[ "${TELEMETRY}" == "true" && ! -e "${ROOT}/probes" ]]; then
  mkdir -p "${ROOT}/probes"
fi

if [[ -d "${ROOT}/probes" ]]; then
  if [[ -L "${ROOT}/probes" ]]; then
    echo "Refusing a symlinked probe directory" >&2
    exit 1
  fi
  CURRENT_UID="$(id -u)"
  if [[ "${CURRENT_UID}" -eq 0 ]]; then
    chown 0:10001 "${ROOT}/probes"
    chmod 2750 "${ROOT}/probes"
  elif command -v sudo >/dev/null 2>&1; then
    sudo chown "${CURRENT_UID}:10001" "${ROOT}/probes"
    sudo chmod 2750 "${ROOT}/probes"
  else
    echo "Error: unable to set group 10001 and mode 2750 on probes/ automatically (not root and no sudo)." >&2
    echo "Run as root: chown ${CURRENT_UID}:10001 ${ROOT}/probes && chmod 2750 ${ROOT}/probes" >&2
    exit 1
  fi
fi

chmod 600 "${ROOT}/.env"

# Determine preflight flags from .env
PREFLIGHT_ARGS=(python3 deploy/preflight.py --web)
if [[ -d "${ROOT}/secrets" ]]; then
  PREFLIGHT_ARGS+=(--integrations)
fi
if grep -q '^PILOT_PROBE_DIR=' "${ROOT}/.env" || [[ "${TELEMETRY}" == "true" ]]; then
  PREFLIGHT_ARGS+=(--telemetry)
fi

echo "==> Running preflight checks..."
"${PREFLIGHT_ARGS[@]}"

if [[ "${SKIP_START}" == "true" ]]; then
  echo "==> Preflight passed (--skip-start specified). Start later with: docker compose up -d --build"
  exit 0
fi

echo "==> Building and starting containers (using COMPOSE_FILE from .env)..."
docker compose up -d --build
docker compose ps

# Wait for authenticated health check without echoing PILOT_TOKEN
echo "==> Waiting for backend health check..."
HEALTH_OK="false"
for _ in $(seq 1 30); do
  if python3 - "${ROOT}/.env" <<'PY'
import json, sys, urllib.request
env = {}
for line in open(sys.argv[1], encoding="ascii"):
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        env[k] = v
port = env.get("PILOT_PORT", "18765")
token = env.get("PILOT_TOKEN", "")
req = urllib.request.Request(
    f"http://127.0.0.1:{port}/api/v1/system/health",
    headers={"Authorization": f"Bearer {token}"},
)
with urllib.request.urlopen(req, timeout=3) as resp:
    data = json.load(resp)
assert data.get("status") == "ok"
PY
  then
    HEALTH_OK="true"
    break
  fi
  sleep 2
done

if [[ "${HEALTH_OK}" != "true" ]]; then
  echo "Warning: backend did not report healthy within 60s. Inspect logs with: docker compose logs --tail=50" >&2
  exit 1
fi

FINAL_WEB_PORT="$(grep '^PILOT_WEB_PORT=' "${ROOT}/.env" | cut -d= -f2- || echo 18766)"
FINAL_ORIGIN="$(grep '^PILOT_ORIGIN=' "${ROOT}/.env" | cut -d= -f2- || true)"

cat <<EOF

====================================================================
Colab Pilot is up and healthy!

  Web UI (loopback):  http://127.0.0.1:${FINAL_WEB_PORT}
  Configured Origin:  ${FINAL_ORIGIN}

Next steps:
  1. Point your HTTPS reverse proxy (Caddy / Cloudflare Tunnel / Nginx)
     to http://127.0.0.1:${FINAL_WEB_PORT}
     - Caddy example: see deploy/Caddyfile.example
     - Cloudflare Tunnel / Nginx: see docs/operations.md
  2. Back up secrets/colab.key offline BEFORE linking your Google account.
  3. Read your Operator Token locally (never paste it into public chats):
       grep '^PILOT_TOKEN=' .env
  4. Open ${FINAL_ORIGIN} in your browser, sign in, bind a Passkey,
     and complete Google OAuth in Account settings.
  5. After verifying balance & sessions in read-only mode, enable live
     allocation when ready by setting PILOT_COLAB_ALLOW_ALLOCATE=true
     in .env and running: docker compose up -d
====================================================================
EOF
