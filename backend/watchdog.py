"""Runtime-local lease monitor for Pilot-owned sessions.

Only deploy inside an independently verified Pilot-owned Colab runtime.
The owner writes a private lease file atomically before starting the monitor.
"""

import json
import math
import time
from pathlib import Path


def read_lease(path: Path, owner: str, hard_stop: float):
    payload = json.loads(path.read_text(encoding="utf8"))
    if not owner or payload["owner"] != owner:
        raise ValueError("Wrong runtime")
    expires = float(payload["expires"])
    if not math.isfinite(expires):
        raise ValueError("Invalid deadline")
    # An ordinary claim/heartbeat cannot move the cap. Explicit extensions
    # replace both limits atomically and must agree to the second.
    if "extend_to" in payload:
        if float(payload["extend_to"]) != expires:
            raise ValueError("Inconsistent extension")
        hard_stop = max(hard_stop, expires)
    return min(hard_stop, expires), hard_stop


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
    expires, hard_stop = read_lease(path, owner, hard_stop)
    start = clock()
    base = wall()
    while True:
        current = max(wall(), base + clock() - start)
        try:
            expires, hard_stop = read_lease(path, owner, hard_stop)
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            # A corrupted or missing renewal never extends the previous lease.
            pass
        if current >= expires:
            break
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
    import fcntl

    from google.colab import runtime

    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("owner")
    parser.add_argument("hard_stop", type=float)
    args = parser.parse_args()
    lock = args.path.with_suffix(".lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    monitor(args.path, args.owner, args.hard_stop, runtime.unassign)
