"""Persistent single-session deployment state machine for the mock provider."""

from uuid import uuid4

from launch_plan import preview, service
from models import Deployment, Kind, Session, Stage, StageName, Template, TemplateInput
from storage import Problem, now


def configuration(template):
    return TemplateInput.model_validate(
        template.model_dump(include=set(TemplateInput.model_fields))
    )


def latest(store):
    raw = store.sql(
        "SELECT payload FROM records WHERE kind='Deployment' ORDER BY rowid DESC LIMIT 1"
    ).scalar()
    return Deployment.model_validate_json(raw) if raw else None


def running(store, session_id):
    item = latest(store)
    if item and item.session_id == session_id and item.status == "running":
        return item
    return None


def validate(data):
    if not preview(configuration(data)).deployable:
        raise Problem("unsupported", 501)


def deploy(store, session_id, template_id, config=None, automatic=False):
    session = store.get(Session, session_id)
    if session.ownership != "pilot" or session.account_id != "mock":
        raise Problem("ownership_unknown", 403)
    if (
        session.status != ("unclaimed" if automatic else "active")
        or session.stop_at <= now()
        or running(store, session.id)
    ):
        raise Problem()
    config = config or configuration(store.get(Template, template_id))
    plan = preview(config)
    if not plan.deployable:
        raise Problem("unsupported", 501)
    item = Deployment(
        id=uuid4().hex,
        session_id=session_id,
        template_id=template_id,
        configuration=config,
        status="running",
        created_at=now(),
        finished_at=None,
        error=None,
        stages=[
            Stage(
                name=name,
                status="skipped" if name in plan.skipped_stages else "pending",
            )
            for name in StageName
        ],
    )
    item.stages[0].status = "running"
    item.stages[0].started_at = now()
    store.transition(item, "deployment.started", False, "mock: acquire_runtime")
    if config.kind == Kind.CLEAN:
        while item.status == "running":
            advance(store, session, item, emit_progress=False)
    return item


def cancel(store, item):
    if item.status != "running":
        raise Problem()
    item.status = "cancelled"
    item.finished_at = now()
    for stage in item.stages:
        if stage.status == "running":
            stage.finished_at = item.finished_at
        if stage.status in ("running", "pending"):
            stage.status = "cancelled"
    return store.transition(item, "deployment.cancelled", False)


def check_stage(session, item, stage):
    if (
        session.ownership != "pilot"
        or session.account_id != "mock"
        or session.id != item.session_id
    ):
        raise Problem("ownership_unknown", 403)
    if session.status not in ("active", "unclaimed"):
        raise Problem("deployment_failed")
    if stage.name == "check_hardware" and (
        not session.gpu or not session.metrics.vram_total_mib
    ):
        raise Problem("hardware_mismatch")
    if stage.name in ("install_dependencies", "start_service", "health_check"):
        target = service(item.configuration)
        if not target or not target.probe.startswith("/") or not target.port:
            raise Problem("deployment_failed")


def advance(store, session, item, emit_progress=True):
    stage = next(s for s in item.stages if s.status == "running")
    try:
        check_stage(session, item, stage)
    except Problem as exc:
        stage.status = item.status = "failed"
        stage.error = item.error = exc.code
        stage.finished_at = item.finished_at = now()
        for s in item.stages:
            if s.status == "pending":
                s.status = "cancelled"
        return store.transition(
            item, "deployment.failed", False, f"mock: {stage.name} failed"
        )
    stage.status = "succeeded"
    stage.finished_at = now()
    following = next((s for s in item.stages if s.status == "pending"), None)
    if following:
        following.started_at = now()
        following.status = "running"
        if emit_progress:
            store.transition(
                item, "deployment.updated", False, f"mock: {following.name}"
            )
    else:
        item.status = "succeeded"
        item.finished_at = now()
        store.transition(item, "deployment.succeeded", False, "mock: complete")
    return item
