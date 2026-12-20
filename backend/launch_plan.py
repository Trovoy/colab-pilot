"""Build fixed argument vectors for inspection. Never execute user-supplied text."""

from dataclasses import dataclass

from models import DeploymentPlan, Kind, TemplateInput
from plugin_schemas import SIMULATED, validate_form
from storage import Problem


@dataclass(frozen=True)
class Service:
    argv: tuple[str, ...]
    port: int
    probe: str
    files: tuple[str, ...] = ()


def service(config: TemplateInput) -> Service | None:
    validate_form(config)
    p = config.parameters
    if config.kind == Kind.CLEAN:
        return None
    if config.kind == Kind.COMFYUI:
        flags = []
        if p["precision"] != "auto":
            flags.append("--" + p["precision"] + "-unet")
        if p["low_vram"]:
            flags.append("--lowvram")
        return Service(
            (
                "python",
                "/content/ComfyUI/main.py",
                "--listen",
                "127.0.0.1",
                "--port",
                "8188",
                *flags,
            ),
            8188,
            "/system_stats",
            ("/content/ComfyUI/main.py",),
        )
    if config.kind == Kind.LLAMA_CPP:
        model = "/content/models/" + p["model_file"]
        return Service(
            (
                "llama-server",
                "--host",
                "127.0.0.1",
                "--port",
                "8080",
                "--model",
                model,
                "--ctx-size",
                str(p["context_size"]),
                "--gpu-layers",
                str(p["gpu_layers"]),
            ),
            8080,
            "/health",
            (model,),
        )
    if config.kind == Kind.JUPYTER:
        return Service(
            (
                "jupyter",
                p["interface"],
                "--no-browser",
                "--ServerApp.ip=127.0.0.1",
                "--ServerApp.port=8888",
                "--ServerApp.port_retries=0",
                "--ServerApp.allow_remote_access=False",
                "--ServerApp.terminals_enabled=False",
                "--ServerApp.root_dir=/content",
                f"--ServerApp.shutdown_no_activity_timeout={p['idle_minutes'] * 60}",
            ),
            8888,
            "/api/status",
        )
    raise Problem("unsupported", 501)


def preview(config):
    validate_form(config)
    supported = config.kind in SIMULATED
    target = service(config) if supported else None
    skipped = ["download_model"]
    if config.kind == Kind.CLEAN:
        skipped += ["install_dependencies", "start_service", "health_check"]
    return DeploymentPlan(
        kind=config.kind,
        deployable=supported,
        required_files=list(target.files) if target else [],
        services=[f"127.0.0.1:{target.port}"] if target else [],
        skipped_stages=skipped if supported else [],
        blockers=[] if supported else ["plugin_untrusted"],
    )
