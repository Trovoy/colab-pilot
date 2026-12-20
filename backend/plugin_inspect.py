"""Offline Playground API 1 inventory. Never import the worker or resolve its inputs."""

import argparse
import hashlib
import json
import re
import tomllib
from pathlib import Path


def read_local(root, name, limit):
    path = root / name
    if path.is_symlink() or not path.is_file() or path.resolve().parent != root:
        raise ValueError("Expected a regular plugin file")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Plugin file exceeds inspection limit")
    return raw


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,96}", value):
        raise ValueError("Invalid identifier")
    return value


def inspect_plugin(path):
    root = Path(path).resolve(strict=True)
    manifest = read_local(root, "plugin.toml", 256 * 1024)
    data = tomllib.loads(manifest.decode("utf-8-sig"))
    if (
        type(data.get("api")) is not int
        or data["api"] != 1
        or data.get("run", {}).get("script") != "worker.py"
    ):
        raise ValueError("Expected API 1 and worker.py")
    worker = read_local(root, "worker.py", 2 * 1024 * 1024)
    inputs = {}
    for item in data.get("inputs", []):
        key = identifier(item["id"])
        if key in inputs:
            raise ValueError("Duplicate input")
        inputs[key] = item
    endpoints = {}
    for ep in data.get("endpoints", []):
        key = identifier(ep["id"])
        field = inputs.get(ep.get("port_input"), {})
        port = field.get("default", ep.get("port"))
        if key in endpoints or type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Invalid endpoint")
        endpoints[key] = port
    needs = data.get("needs", [])
    if not isinstance(needs, list):
        raise ValueError("Invalid needs")
    return {
        "api": 1,
        "id": identifier(data["id"]),
        "version": identifier(data["version"]),
        "source": str(root),
        "trusted": False,
        "executable": False,
        "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
        "worker_sha256": hashlib.sha256(worker).hexdigest(),
        "needs": [identifier(n) for n in needs],
        "inputs": {key: identifier(item["type"]) for key, item in inputs.items()},
        "stages": [identifier(stage["id"]) for stage in data.get("stages", [])],
        "ports": endpoints,
        "contains_wildcard_address": b"0.0.0.0" in worker or b'"::"' in worker,
        "permissions": [
            "arbitrary_python",
            "runtime_files",
            "network",
            "process_execution",
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    try:
        report = inspect_plugin(parser.parse_args().directory)
    except (ValueError, TypeError, AttributeError, KeyError, OSError, RecursionError):
        parser.error("Cannot inspect plugin safely")
    print(json.dumps(report, indent=2))
