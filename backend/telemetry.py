"""Read opt-in, operator-mapped snapshots independently of Google inventory caching."""

import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from models import Metrics


def destination(folder, id):
    if not re.fullmatch("[0-9a-f]{32}", id):
        raise ValueError("Expected a Pilot session ID")
    return Path(folder) / (id + ".json")


def publish(folder, id, metrics):
    path = destination(folder, id)
    if not metrics.sampled_at:
        raise ValueError("Missing timestamp")
    if metrics.source != "operator_ssh":
        raise ValueError("Expected SSH sample")
    file = tempfile.NamedTemporaryFile(dir=folder, delete=False)
    tmp = Path(file.name)
    try:
        with file:
            file.write(metrics.model_dump_json().encode())
        if os.name == "posix" and tmp.stat().st_gid == 10001:
            tmp.chmod(0o640)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def enrich(session):
    folder = os.getenv("PILOT_PROBE_DIR")
    if not folder:
        return session
    try:
        path = destination(folder, session.id)
        if path.is_symlink() or not path.is_file():
            return session
        with path.open("rb") as file:
            raw = file.read(4097)
        if len(raw) > 4096:
            return session
        metrics = Metrics.model_validate_json(raw, strict=True)
        if metrics.source != "operator_ssh" or not metrics.sampled_at:
            return session
        age = (datetime.now(UTC) - metrics.sampled_at).total_seconds()
        if not -5 <= age <= 60:
            return session
        if (
            metrics.vram_total_mib is not None
            and (metrics.vram_used_mib or 0) > metrics.vram_total_mib
        ):
            return session
        metrics.sampled_at = metrics.sampled_at.astimezone(UTC)
        return session.model_copy(update={"metrics": metrics})
    except (OSError, ValueError, OverflowError):
        return session
