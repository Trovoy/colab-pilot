#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${PILOT_ROOT:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
BACKUP_DIR="${ROOT}/backups"
CONTAINER="${PILOT_BACKEND_CONTAINER:-colab-pilot-backend-1}"
DB_NAME="${PILOT_DB_NAME:-colab.sqlite}"
TMP_IN_CONTAINER="/data/.backup-tmp.sqlite"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
DEST="${BACKUP_DIR}/${DB_NAME%.sqlite}-${STAMP}.sqlite"

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

cleanup() {
  docker exec "${CONTAINER}" rm -f "${TMP_IN_CONTAINER}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker exec "${CONTAINER}" rm -f "${TMP_IN_CONTAINER}"
docker exec "${CONTAINER}" python /app/backup.py "/data/${DB_NAME}" "${TMP_IN_CONTAINER}"
docker cp "${CONTAINER}:${TMP_IN_CONTAINER}" "${DEST}"
chmod 600 "${DEST}"

# Verify integrity on host using stdlib sqlite3
python3 -c '
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
conn.close()
' "${DEST}"

# Keep only the newest 7 snapshots
ls -1t "${BACKUP_DIR}"/"${DB_NAME%.sqlite}"-*.sqlite 2>/dev/null | tail -n +8 | xargs -r rm -f

echo "$(date -u +%FT%TZ) backup ok: ${DEST}"
