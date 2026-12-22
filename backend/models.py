from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    NonNegativeFloat,
    PositiveInt,
)


class Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, validate_assignment=True
    )


def choices(name, values):
    return StrEnum(name, {v.upper(): v for v in values.split()})


Gpu = choices("Gpu", "T4 L4 G4 A100 H100")
TaskState = choices(
    "TaskState",
    "queued requesting waiting paused reconciling succeeded failed timed_out cancelled",
)
SessionState = choices(
    "SessionState", "verifying unclaimed active releasing released disconnected unknown"
)
DeploymentState = choices(
    "DeploymentState", "pending running succeeded failed cancelled"
)
Kind = choices("Kind", "clean comfyui minimax_h3 llama_cpp jupyter plugin")
ErrorCode = choices(
    "ErrorCode",
    "unauthorized forbidden invalid_request not_found conflict idempotency_conflict capacity_exhausted quota_exceeded permission_denied network_error auth_expired rate_limited low_balance rate_unknown rate_exceeded hardware_mismatch ownership_unknown allocation_uncertain plugin_untrusted deployment_failed unsupported timeout provider_unavailable internal_error",
)
EventType = choices(
    "EventType",
    "task.started task.updated task.succeeded task.timed_out task.failed deployment.started deployment.updated deployment.cancelled deployment.succeeded deployment.failed account.low_balance account.auth_expired session.updated session.stopping session.disconnected session.released log.created settings.updated auto_schedule.updated template.updated resync_required",
)
Id = Annotated[str, Field(min_length=1, max_length=128)]
Time = AwareDatetime


class Error(Model):
    code: ErrorCode
    message: str
    request_id: Id
    retry_after_seconds: int | None = None


class Health(Model):
    status: Literal["ok", "degraded"]
    version: str
    provider: Literal["disabled", "mock", "colab"]


class OAuth(Model):
    flow_id: Id
    authorization_url: HttpUrl
    expires_at: Time


class Exchange(Model):
    flow_id: Id
    code: Annotated[
        str, Field(min_length=1, max_length=4096, json_schema_extra={"writeOnly": True})
    ]


class Rate(Model):
    source: Literal["estimated", "measured", "provider_reported", "unavailable"]
    cu_per_hour: NonNegativeFloat | None
    observed_at: Time | None


class Account(Model):
    id: Id
    email: str | None
    status: Literal["connected", "expired", "unavailable"]
    balance_cu: NonNegativeFloat | None
    rate: Rate
    assignment_count: int | None
    sampled_at: Time | None


class Hardware(Model):
    gpu: Gpu
    selectable: bool
    vram_options_mib: list[PositiveInt]
    rate: Rate


class Retry(Model):
    initial_seconds: PositiveInt = 60
    cap_seconds: PositiveInt = 180
    multiplier: float = Field(2, ge=1, le=10)
    jitter_fraction: float = Field(0.2, ge=0, le=1)


class Candidate(Model):
    gpu: Gpu
    min_vram_mib: int = Field(0, ge=0)


class Policy(Model):
    priority: list[Candidate] = Field(
        [
            Candidate(gpu="G4"),
            Candidate(gpu="H100"),
            Candidate(gpu="A100", min_vram_mib=80000),
        ],
        min_length=1,
        max_length=5,
    )
    min_vram_mib: int = Field(0, ge=0)
    max_cu_per_hour: float | None = Field(None, gt=0)
    max_wait_seconds: PositiveInt = 7200
    retry: Retry = Retry()


class Settings(Model):
    policy: Policy = Policy()
    max_concurrent_requests: Literal[1] = 1
    max_sessions: Literal[1] = 1
    run_minutes: PositiveInt = 120
    max_session_cu: float = Field(30, gt=0)
    reserve_cu: NonNegativeFloat = 50
    claim_minutes: PositiveInt = 15
    release_on_deploy_failure: bool = True


class Schedule(Model):
    account_id: Id
    policy: Policy | None = None
    template_id: Id | None = None


AutoScheduleOutcome = choices(
    "AutoScheduleOutcome",
    "triggered skipped_busy skipped_readonly skipped_no_account skipped_blocked skipped_error",
)


class AutoScheduleInput(Model):
    enabled: bool = False
    timezone: Annotated[str, Field(min_length=1, max_length=64)] = "UTC"
    start_time: Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")] = "02:00"
    end_time: Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")] = "08:00"
    weekdays: list[Annotated[int, Field(ge=1, le=7)]] = Field(
        [1, 2, 3, 4, 5, 6, 7], min_length=1, max_length=7
    )
    policy: Policy | None = None
    template_id: Id | None = None


class AutoSchedule(AutoScheduleInput):
    active_now: bool = False
    current_window_start: Time | None = None
    current_window_end: Time | None = None
    next_window_start: Time | None = None
    next_window_end: Time | None = None
    last_window_key: str | None = None
    last_triggered_at: Time | None = None
    last_task_id: Id | None = None
    last_checked_at: Time | None = None
    last_outcome: AutoScheduleOutcome | None = None
    last_error: ErrorCode | None = None
    updated_at: Time | None = None


class CandidateCheck(Model):
    gpu: Gpu
    min_vram_mib: int
    rate: Rate
    affordable_seconds: int | None
    projected_cu: NonNegativeFloat | None
    blockers: list[ErrorCode]


class Preflight(Model):
    retry_at: Time | None = None
    provider: Literal["mock", "colab"]
    account_id: Id
    checked_at: Time
    allowed: bool
    balance_cu: NonNegativeFloat | None
    reserve_cu: NonNegativeFloat
    budget_cu: NonNegativeFloat | None
    run_minutes: PositiveInt
    claim_minutes: PositiveInt
    blockers: list[ErrorCode]
    candidates: list[CandidateCheck]


class AttemptRecord(Model):
    id: Id
    task_id: Id
    number: PositiveInt
    gpu: Gpu
    status: TaskState
    started_at: Time
    finished_at: Time | None = None
    error: ErrorCode | None = None
    next_attempt_at: Time | None = None
    observed_count: int | None = None
    allocated_gpu: Gpu | None = None
    vram_mib: int | None = None


class Task(Model):
    id: Id
    account_id: Id
    policy: Policy
    template_id: Id | None
    status: TaskState
    created_at: Time
    deadline: Time
    next_attempt_at: Time | None
    attempts: int
    current_gpu: Gpu | None
    session_id: Id | None
    error: ErrorCode | None
    finished_at: Time | None


class Metrics(Model):
    source: Literal["unavailable", "mock", "operator_ssh"] = "unavailable"
    sampled_at: Time | None
    gpu_name: str | None = Field(max_length=160)
    vram_total_mib: int | None = Field(gt=0)
    vram_used_mib: int | None = Field(ge=0)
    gpu_percent: float | None = Field(ge=0, le=100)
    cpu_percent: float | None = Field(ge=0, le=100)
    memory_percent: float | None = Field(ge=0, le=100)
    disk_percent: float | None = Field(ge=0, le=100)


class Session(Model):
    id: Id
    account_id: Id
    task_id: Id | None
    ownership: Literal["pilot", "external", "unknown"]
    status: SessionState
    gpu: Gpu | None
    region: str | None
    metrics: Metrics
    rate: Rate
    estimated_cu: NonNegativeFloat | None
    started_at: Time | None
    uptime_seconds: int | None
    claim_by: Time | None
    stop_at: Time | None
    ended_at: Time | None
    watchdog: Literal["unavailable", "armed", "failed"]
    access: Literal["unavailable", "private_tunnel"]


class Extend(Model):
    minutes: PositiveInt


class Plugin(Model):
    source: HttpUrl
    revision: Id
    permissions: list[str]
    needs: list[str]
    trusted: Literal[False] = False


class TemplateInput(Model):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    kind: Kind
    parameters: dict[str, str | int | float | bool] = Field(
        default_factory=dict,
        description="Non-secret scalar inputs only. No commands, credentials or environment variables.",
    )
    plugin: Plugin | None = None


class Template(TemplateInput):
    id: Id
    is_default: bool
    updated_at: Time


class Deploy(Model):
    session_id: Id
    template_id: Id


StageName = choices(
    "StageName",
    "acquire_runtime check_hardware install_dependencies download_model start_service health_check complete",
)


class DeploymentPlan(Model):
    kind: Kind
    simulation_only: Literal[True] = True
    deployable: bool
    required_files: list[str]
    services: list[str]
    skipped_stages: list[StageName]
    blockers: list[ErrorCode]


class Stage(Model):
    name: StageName
    status: Literal["pending", "running", "succeeded", "failed", "skipped", "cancelled"]
    started_at: Time | None = None
    finished_at: Time | None = None
    error: ErrorCode | None = None


class PluginSchema(Model):
    kind: Kind
    source: Literal["pilot"]
    can_save: bool
    deployable: bool
    needs: list[str]
    parameters_schema: dict[str, object]


class Deployment(Deploy):
    stages: list[Stage] = Field(default_factory=list)
    id: Id
    configuration: TemplateInput
    status: DeploymentState
    created_at: Time
    finished_at: Time | None
    error: ErrorCode | None


class History(Model):
    task: Task
    session: Session | None
    wait_seconds: int
    measured_cu: NonNegativeFloat | None


class Bucket(Model):
    key: str
    requests: int
    successes: int
    success_ratio: float | None
    average_wait_seconds: float | None
    runtime_seconds: int | None
    estimated_cu: NonNegativeFloat | None
    measured_cu: NonNegativeFloat | None


class Log(Model):
    id: Id
    resource_id: Id
    at: Time
    level: Literal["info", "warning", "error"]
    message: str
    gpu: Gpu | None
    code: ErrorCode | None


Notification = choices(
    "Notification",
    "task.started task.succeeded task.timed_out task.failed deployment.started deployment.succeeded deployment.failed account.low_balance account.auth_expired session.stopping session.disconnected session.released",
)


def notifications():
    return {name: True for name in Notification}


class Telegram(Model):
    events: dict[Notification, bool] = Field(default_factory=notifications)
    configured: bool
    enabled: bool
    connected: bool


class Toggle(Model):
    events: dict[Notification, bool] = Field(default_factory=dict)
    enabled: bool


class Dashboard(Model):
    health: Health
    account: Account | None
    task: Task | None
    session: Session | None
    last_deployment: Deployment | None


class Event(Model):
    sequence: PositiveInt
    type: EventType
    at: Time
    resource_id: Id | None
    request_id: Id | None
    log: Log | None = None


class Ack(Model):
    id: Id
    ok: Literal[True]
