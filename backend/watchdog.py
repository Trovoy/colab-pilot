"""Experimental runtime-local lease monitor. Never started by the API.

Only deploy inside an independently verified Pilot-owned Colab runtime.
The owner writes a private lease file atomically before starting the monitor.
"""

import json
import math
import time
from pathlib import Path


def deadline(path: Path, owner: str):
    payload = json.loads(path.read_text(encoding="utf8"))
    if not owner or payload["owner"] != owner:
        raise ValueError("Wrong runtime")
    expires = float(payload["expires"])
    if not math.isfinite(expires):
        raise ValueError("Invalid deadline")
    return expires


def monitor(
    path,
    owner,
    hard_stop,
    release,
    *,
    wall=time.time,
    clock=time.monotonic,
    sleep=time.sleep,
):
    if not math.isfinite(hard_stop):
        raise ValueError("Invalid limit")
    expires = min(hard_stop, deadline(path, owner))
    start = clock()
    base = wall()
    while True:
        current = max(wall(), base + clock() - start)
        if current >= expires:
            break
        try:
            expires = min(hard_stop, deadline(path, owner))
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            # A corrupted or missing renewal never extends the previous lease.
            pass
        sleep(max(0, min(2, expires - current)))
    for delay in (1, 2, 4):
        try:
            release()
            return
        except Exception:  # noqa: BLE001 - runtime management can fail transiently
            sleep(delay)
    release()


if __name__ == "__main__":
    import argparse

    from google.colab import runtime

    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("owner")
    parser.add_argument("hard_stop", type=float)
    args = parser.parse_args()
    monitor(args.path, args.owner, args.hard_stop, runtime.unassign)
