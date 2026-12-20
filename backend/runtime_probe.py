"""One-shot, dependency-free Linux runtime sampler. Output is a Metrics object."""

import csv
import json
import math
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path


def percent(part, total):
    if total <= 0 or not 0 <= part <= total:
        return None
    return round(part / total * 100, 2)


def number(raw, limit=math.inf):
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) and 0 <= value <= limit else None


def gpu_snapshot():
    empty = dict(
        gpu_name=None, vram_total_mib=None, vram_used_mib=None, gpu_percent=None
    )
    binary = next(
        (
            p
            for p in (
                "/usr/bin/nvidia-smi",
                "/usr/lib/wsl/lib/nvidia-smi",
                "/usr/local/nvidia/bin/nvidia-smi",
            )
            if Path(p).is_file()
        ),
        None,
    )
    if not binary:
        return empty
    try:
        result = subprocess.run(
            [
                binary,
                "--query-gpu=name,memory.total,memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            timeout=4,
            check=True,
            encoding="utf8",
        )
        rows = list(csv.reader(result.stdout.splitlines(), skipinitialspace=True))
        if len(rows) != 1 or len(rows[0]) != 4:
            return empty
        name, total, used, busy = rows[0]
        capacity = number(total)
        usage = number(used)
        return dict(
            gpu_name=name.strip() if name.strip() not in ("", "[N/A]", "N/A") else None,
            vram_total_mib=int(capacity) if capacity else None,
            vram_used_mib=int(usage)
            if usage is not None and (capacity is None or usage <= capacity)
            else None,
            gpu_percent=number(busy, 100),
        )
    except (OSError, subprocess.SubprocessError, UnicodeError, csv.Error):
        return empty


def cpu_ticks():
    fields = Path("/proc/stat").read_text().splitlines()[0].split()
    if fields[0] != "cpu" or len(fields) < 6:
        raise ValueError()
    ticks = [int(v) for v in fields[1:9]]
    return sum(ticks), ticks[3] + ticks[4]


def cpu():
    try:
        start, idle = cpu_ticks()
        time.sleep(0.25)
        end, rest = cpu_ticks()
        return percent((end - start) - (rest - idle), end - start)
    except (ValueError, IndexError, OSError):
        return None


def memory():
    try:
        data = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, raw = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                data[key] = int(raw.split()[0])
        return percent(data["MemTotal"] - data["MemAvailable"], data["MemTotal"])
    except (KeyError, ValueError, IndexError, OSError):
        return None


def collect():
    try:
        disk = shutil.disk_usage("/content" if Path("/content").is_dir() else "/")
        used = percent(disk.used, disk.total)
    except OSError:
        used = None
    return dict(
        **gpu_snapshot(),
        cpu_percent=cpu(),
        memory_percent=memory(),
        disk_percent=used,
        sampled_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    )


if __name__ == "__main__":
    print(json.dumps(collect(), allow_nan=False))
