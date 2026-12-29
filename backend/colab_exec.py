"""Official Colab runtime proxy execution: region parsing, in-runtime watchdog, and staged app deployment."""

import json
import logging
import re
from datetime import UTC
from pathlib import Path
from urllib.parse import urlsplit

from colab_cli.runtime import ColabRuntime as CliRuntime
from pydantic import ValidationError

import launch_plan
from models import Kind, Metrics, StageName

_TOKEN_RE = re.compile(
    r"(colab-runtime-proxy-token=|[?&]token=|X-Colab-Runtime-Proxy-Token\s*:\s*)[^&\s\"'\r\n]+",
    re.I,
)


class _RedactProxyTokenFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        if _TOKEN_RE.search(msg):
            record.msg = _TOKEN_RE.sub(r"\1[REDACTED]", msg)
            record.args = ()
        return True


for _sdk_logger_name in ("jupyter_kernel_client", "websocket", "colab_cli"):
    _sdk_logger = logging.getLogger(_sdk_logger_name)
    _sdk_logger.addFilter(_RedactProxyTokenFilter())
    if _sdk_logger_name == "jupyter_kernel_client":
        _sdk_logger.setLevel(logging.CRITICAL)

REGION_RE = re.compile(
    r"\b((?:us|europe|asia|australia|northamerica|southamerica|me|africa)-[a-z]+[0-9]+)\b"
)
WATCHDOG_SRC = (Path(__file__).resolve().parent / "watchdog.py").read_text(
    encoding="utf8"
)
PROBE_SRC = (Path(__file__).resolve().parent / "runtime_probe.py").read_text(
    encoding="utf8"
)
WATCHDOG_SCRIPT = "/tmp/pilot-watchdog.py"
WATCHDOG_LEASE = "/tmp/pilot-lease.json"


def parse_region(proxy_url: str | None) -> str | None:
    if not proxy_url:
        return None
    host = urlsplit(proxy_url).hostname or ""
    match = REGION_RE.search(host.lower())
    return match.group(1) if match else None


class RuntimeExecutor:
    """Thin wrapper around colab_cli.runtime.ColabRuntime for code execution."""

    def __init__(self, proxy_url: str, proxy_token: str):
        self.proxy_url = proxy_url
        self.proxy_token = proxy_token

    def run_python(self, code: str, *, timeout: float = 120.0) -> tuple[bool, str]:
        rt = CliRuntime(url=self.proxy_url, token=self.proxy_token)
        try:
            outputs = rt.execute_code(code, allow_stdin=False, timeout=timeout)
        finally:
            try:
                rt.stop(shutdown_kernel=True)
            except Exception:  # noqa: BLE001 - transport may already be closed
                pass
        lines = []
        ok = True
        for item in outputs or []:
            otype = item.get("output_type")
            if otype == "stream":
                lines.append(item.get("text", ""))
            elif otype == "error":
                ok = False
                ename = item.get("ename", "Error")
                evalue = item.get("evalue", "")
                lines.append(f"{ename}: {evalue}")
            elif otype == "execute_result":
                text = item.get("data", {}).get("text/plain")
                if text:
                    lines.append(text)
        return ok, "".join(lines).strip()


def arm_watchdog(
    executor: RuntimeExecutor,
    session_id: str,
    expires_epoch: float,
    hard_stop_epoch: float,
) -> tuple[bool, str]:
    payload = {"owner": session_id, "expires": float(expires_epoch)}
    if expires_epoch == hard_stop_epoch:
        payload["extend_to"] = float(expires_epoch)
    lease = json.dumps(payload)
    code = f"""
import fcntl, json, os, subprocess, sys, time
from pathlib import Path

script = Path({WATCHDOG_SCRIPT!r})
script.write_text({WATCHDOG_SRC!r}, encoding="utf8")
os.chmod(script, 0o600)

lease = Path({WATCHDOG_LEASE!r})
with lease.with_suffix(".lock").open("a") as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        running = False
    except BlockingIOError:
        running = True
        previous = json.loads(lease.read_text(encoding="utf8"))
        if previous["owner"] != {session_id!r} or previous["expires"] <= time.time():
            raise RuntimeError("Lease expired or owner changed")
    tmp = lease.with_suffix(".tmp")
    tmp.write_text({lease!r}, encoding="utf8")
    os.chmod(tmp, 0o600)
    tmp.replace(lease)

if not running:
    proc = subprocess.Popen(
        [sys.executable, str(script), str(lease), {session_id!r}, str({float(hard_stop_epoch)!r})],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    time.sleep(0.5)
    if proc.poll() is not None:
        raise RuntimeError(f"watchdog exited early: {{proc.returncode}}")
print("WATCHDOG_ARMED")
"""
    ok, out = executor.run_python(code, timeout=30.0)
    return ok and "WATCHDOG_ARMED" in out, out


def renew_watchdog(
    executor: RuntimeExecutor,
    session_id: str,
    expires_epoch: float,
    *,
    extend: bool = False,
) -> tuple[bool, str]:
    payload = {"owner": session_id, "expires": float(expires_epoch)}
    if extend:
        payload["extend_to"] = float(expires_epoch)
    lease = json.dumps(payload)
    code = f"""
import json, os, time
from pathlib import Path

lease = Path({WATCHDOG_LEASE!r})
previous = json.loads(lease.read_text(encoding="utf8"))
if previous["owner"] != {session_id!r} or previous["expires"] <= time.time():
    raise RuntimeError("Lease expired or owner changed")
tmp = lease.with_suffix(".tmp")
tmp.write_text({lease!r}, encoding="utf8")
os.chmod(tmp, 0o600)
tmp.replace(lease)
print("WATCHDOG_RENEWED")
"""
    ok, out = executor.run_python(code, timeout=20.0)
    return ok and "WATCHDOG_RENEWED" in out, out


def _hardware_code() -> str:
    return """
import subprocess
out = subprocess.check_output(
    ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
    text=True,
    timeout=15,
).strip()
print(out)
"""


def probe_vram(executor: RuntimeExecutor, gpu: str) -> int | None:
    ok, output = executor.run_python(_hardware_code(), timeout=20.0)
    if not ok:
        return None
    match = re.fullmatch(r"([^,\n]+),\s*(\d+)\s*MiB", output.strip())
    pattern = (
        r"\b(?:G4|RTX PRO 6000 Blackwell)\b"
        if gpu == "G4"
        else rf"\b{re.escape(gpu)}\b"
    )
    if not match or not re.search(pattern, match[1], re.I):
        return None
    return int(match[2]) or None


def _metrics_code() -> str:
    return (
        PROBE_SRC
        + "\nif __name__ != '__main__':\n"
        + "    print(json.dumps(collect(), allow_nan=False))\n"
    )


def parse_metrics_output(output: str) -> Metrics | None:
    lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
    if not lines:
        return None
    try:
        raw = json.loads(lines[-1])
    except (ValueError, RecursionError):
        return None
    if not isinstance(raw, dict):
        return None
    try:
        metrics = Metrics.model_validate({**raw, "source": "operator_ssh"})
    except ValidationError:
        return None
    if (
        metrics.vram_total_mib is not None
        and metrics.vram_used_mib is not None
        and metrics.vram_used_mib > metrics.vram_total_mib
    ):
        return None
    if metrics.sampled_at is not None:
        try:
            metrics.sampled_at = metrics.sampled_at.astimezone(UTC)
        except (OverflowError, ValueError):
            return None
    return metrics


def probe_metrics(executor: RuntimeExecutor) -> tuple[bool, Metrics | None]:
    """Run a lightweight runtime probe over the official Jupyter proxy.

    Executing a one-shot probe refreshes Colab's headless inactivity timer
    without using /colab/ssh and collects live GPU/CPU/RAM/disk metrics.
    """
    ok, output = executor.run_python(_metrics_code(), timeout=20.0)
    if not ok:
        return False, None
    parsed = parse_metrics_output(output)
    return (parsed is not None), parsed


def _install_code(kind: Kind) -> str | None:
    if kind == Kind.CLEAN:
        return None
    if kind == Kind.JUPYTER:
        return """
import shutil, subprocess, sys
if not shutil.which("jupyter"):
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "jupyterlab"], timeout=300)
print("JUPYTER_READY")
"""
    if kind == Kind.COMFYUI:
        return """
import os, subprocess, sys
from pathlib import Path
root = Path("/content/ComfyUI")
if not root.exists():
    subprocess.check_call(["git", "clone", "--depth", "1", "https://github.com/Comfy-Org/ComfyUI.git", str(root)], timeout=180)
req = root / "requirements.txt"
if req.exists():
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "-r", str(req)], timeout=600)
print("COMFYUI_READY")
"""
    if kind == Kind.LLAMA_CPP:
        return """
import shutil
if not shutil.which("llama-server") and not shutil.which("/content/llama.cpp/build/bin/llama-server"):
    raise RuntimeError("llama-server binary not found in runtime")
print("LLAMA_CPP_READY")
"""
    raise ValueError(f"Unsupported kind: {kind}")


def _model_check_code(kind: Kind, required_files: list[str]) -> str | None:
    if kind in (Kind.CLEAN, Kind.JUPYTER) or not required_files:
        return None
    return f"""
from pathlib import Path
missing = [p for p in {required_files!r} if not Path(p).exists()]
if missing:
    raise RuntimeError("Missing required model/files: " + ", ".join(missing))
print("MODELS_READY")
"""


def _start_service_code(kind: Kind, argv: list[str], port: int) -> str:
    cwd = "/content/ComfyUI" if kind == Kind.COMFYUI else "/content"
    cmd = list(argv)
    if kind == Kind.COMFYUI:
        cmd = ["python3", "main.py", *argv[2:]]
    elif kind == Kind.JUPYTER:
        cmd = [*argv, "--allow-root"]
    return f"""
import socket, subprocess, time
with socket.socket() as probe:
    probe.bind(("127.0.0.1",{port}))
log = open("/tmp/pilot-app.log", "ab")
proc = subprocess.Popen(
    {cmd!r},
    cwd={cwd!r},
    stdin=subprocess.DEVNULL,
    stdout=log,
    stderr=subprocess.STDOUT,
    start_new_session=True,
)
time.sleep(2.0)
if proc.poll() is not None:
    raise RuntimeError(f"service exited ({{proc.returncode}})")
print(f"SERVICE_STARTED pid={{proc.pid}} port={port}")
"""


def _health_check_code(port: int) -> str:
    return f"""
import socket, time
deadline = time.time() + 45
while time.time() < deadline:
    try:
        with socket.create_connection(("127.0.0.1", {port}), timeout=2):
            print("HEALTH_OK")
            raise SystemExit(0)
    except OSError:
        time.sleep(1.5)
raise RuntimeError("Loopback service port {port} did not become ready in time")
"""


def run_deployment_stages(executor: RuntimeExecutor, config, on_stage):
    """Execute the 7 deployment stages on a Pilot-owned Colab runtime.

    on_stage(stage_name: StageName, status: str, detail: str | None) -> bool
    Returning False from on_stage indicates cancellation.
    """
    plan = launch_plan.preview(config)
    if not plan.deployable:
        raise RuntimeError("Template is not deployable: " + ",".join(plan.blockers))

    # 1. acquire_runtime
    if not on_stage(
        StageName.ACQUIRE_RUNTIME, "running", "Connecting to Colab runtime"
    ):
        return False
    ok, out = executor.run_python("print('RUNTIME_OK')", timeout=30.0)
    if not ok or "RUNTIME_OK" not in out:
        on_stage(StageName.ACQUIRE_RUNTIME, "failed", out or "Runtime unreachable")
        return False
    on_stage(StageName.ACQUIRE_RUNTIME, "succeeded", "Connected")

    # 2. check_hardware
    if not on_stage(StageName.CHECK_HARDWARE, "running", "Querying GPU hardware"):
        return False
    ok, hw = executor.run_python(_hardware_code(), timeout=20.0)
    if not ok:
        on_stage(StageName.CHECK_HARDWARE, "failed", hw or "nvidia-smi failed")
        return False
    on_stage(StageName.CHECK_HARDWARE, "succeeded", hw[:200] if hw else "OK")

    # 3. install_dependencies
    install_snippet = _install_code(config.kind)
    if install_snippet is None:
        on_stage(StageName.INSTALL_DEPENDENCIES, "skipped", None)
    else:
        if not on_stage(StageName.INSTALL_DEPENDENCIES, "running", "Installing"):
            return False
        ok, out = executor.run_python(install_snippet, timeout=600.0)
        if not ok:
            on_stage(StageName.INSTALL_DEPENDENCIES, "failed", out[-300:])
            return False
        on_stage(StageName.INSTALL_DEPENDENCIES, "succeeded", "Ready")

    # 4. download_model
    model_snippet = _model_check_code(config.kind, plan.required_files)
    if model_snippet is None:
        on_stage(StageName.DOWNLOAD_MODEL, "skipped", None)
    else:
        if not on_stage(StageName.DOWNLOAD_MODEL, "running", "Checking models"):
            return False
        ok, out = executor.run_python(model_snippet, timeout=60.0)
        if not ok:
            on_stage(StageName.DOWNLOAD_MODEL, "failed", out[-300:])
            return False
        on_stage(StageName.DOWNLOAD_MODEL, "succeeded", "Models verified")

    # 5 & 6. start_service + health_check
    svc = launch_plan.service(config)
    if config.kind == Kind.CLEAN or not svc:
        on_stage(StageName.START_SERVICE, "skipped", None)
        on_stage(StageName.HEALTH_CHECK, "skipped", None)
    else:
        port = svc.port
        if not on_stage(
            StageName.START_SERVICE, "running", f"Starting on 127.0.0.1:{port}"
        ):
            return False
        ok, out = executor.run_python(
            _start_service_code(config.kind, list(svc.argv), port), timeout=60.0
        )
        if not ok:
            on_stage(StageName.START_SERVICE, "failed", out[-300:])
            return False
        on_stage(StageName.START_SERVICE, "succeeded", out[-200:])

        if not on_stage(
            StageName.HEALTH_CHECK, "running", f"Checking 127.0.0.1:{port}"
        ):
            return False
        ok, out = executor.run_python(_health_check_code(port), timeout=60.0)
        if not ok:
            on_stage(StageName.HEALTH_CHECK, "failed", out[-300:])
            return False
        on_stage(StageName.HEALTH_CHECK, "succeeded", f"127.0.0.1:{port} ready")

    # 7. complete
    on_stage(StageName.COMPLETE, "succeeded", "Deployment complete")
    return True
