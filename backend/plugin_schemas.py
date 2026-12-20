"""Pilot-owned form definitions. No third-party worker is loaded."""

from typing import Literal

from pydantic import Field, ValidationError

from models import Kind, Model, PluginSchema
from storage import Problem


class Clean(Model):
    pass


class ComfyUI(Model):
    precision: Literal["auto", "fp16", "bf16"] = "auto"
    low_vram: bool = False


class MiniMax(Model):
    preset: Literal[
        "minimax-h3-studio",
        "minimax-h3-storyboard",
        "minimax-h3-hero-full",
        "minimax-h3-turbo",
    ] = "minimax-h3-studio"


class Llama(Model):
    model_file: str = Field(
        min_length=6, max_length=160, pattern=r"^[A-Za-z0-9_][A-Za-z0-9._-]*\.gguf$"
    )
    context_size: int = Field(4096, ge=512, le=131072)
    gpu_layers: int = Field(99, ge=0, le=999)


class Jupyter(Model):
    interface: Literal["lab", "notebook"] = "lab"
    idle_minutes: int = Field(30, ge=1, le=120)


FORMS = {
    Kind.CLEAN: Clean,
    Kind.COMFYUI: ComfyUI,
    Kind.MINIMAX_H3: MiniMax,
    Kind.LLAMA_CPP: Llama,
    Kind.JUPYTER: Jupyter,
}


SIMULATED = {Kind.CLEAN, Kind.COMFYUI, Kind.LLAMA_CPP, Kind.JUPYTER}


def catalog(mode, kind=None, *, allow_allocate=False):
    return [
        PluginSchema(
            kind=k,
            source="pilot",
            deployable=(mode == "mock" or (mode == "colab" and allow_allocate))
            and k in SIMULATED,
            can_save=mode in {"mock", "colab"},
            parameters_schema=model.model_json_schema(),
            needs=["hf_token"] if k == Kind.MINIMAX_H3 else [],
        )
        for k, model in FORMS.items()
        if kind is None or k == kind
    ]


def validate_form(data):
    if data.plugin or data.kind not in FORMS:
        raise Problem("plugin_untrusted", 403)
    if not data.name.strip():
        raise Problem("invalid_request", 422)
    try:
        data.parameters = (
            FORMS[data.kind].model_validate(data.parameters, strict=True).model_dump()
        )
    except ValidationError:
        raise Problem("invalid_request", 422) from None
