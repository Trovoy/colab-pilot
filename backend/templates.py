from uuid import uuid4

from fastapi import Request

import deployments
from launch_plan import preview
from models import (
    Ack,
    Deploy,
    Deployment,
    DeploymentState,
    Kind,
    Task,
    Template,
    TemplateInput,
)
from plugin_schemas import validate_form
from storage import Problem, now


def mount(api, db, page_type, *, allow_deploy=True, deploy_handlers=None):
    def save(store, data, id=None):
        validate_form(data)
        old = store.get(Template, id) if id else None
        task = store.active(Task)
        if old and task and task.template_id == id:
            raise Problem()
        item = Template(
            **data.model_dump(),
            id=id or uuid4().hex,
            is_default=bool(old and old.is_default),
            updated_at=now(),
        )
        store.emit("template.updated", item.id)
        return store.save(item)

    @api.get("/templates")
    def templates(page: page_type, kind: Kind | None = None):
        with db.transaction() as store:
            return page([t for t in store.all(Template) if not kind or t.kind == kind])

    @api.get("/templates/{id}")
    def template(id: str):
        with db.transaction() as store:
            return store.get(Template, id)

    @api.get("/templates/{id}/export")
    def export(id: str):
        return deployments.configuration(template(id))

    if allow_deploy:

        @api.get("/templates/{id}/plan")
        def plan(id: str):
            return preview(deployments.configuration(template(id)))

    @api.post("/templates")
    @api.post("/templates/import")
    def create(request: Request, data: TemplateInput):
        return db.mutate(request, data, lambda s: save(s, data))

    @api.put("/templates/{id}")
    def update(request: Request, id: str, data: TemplateInput):
        return db.mutate(request, data, lambda s: save(s, data, id))

    @api.post("/templates/{id}/copy")
    def copy(request: Request, id: str):
        def duplicate(store):
            data = deployments.configuration(store.get(Template, id))
            data.name = data.name[:93] + " (copy)"
            return save(store, data)

        return db.mutate(request, None, duplicate)

    @api.post("/templates/{id}/default")
    def default(request: Request, id: str):
        def change(store):
            item = store.get(Template, id)
            for other in store.all(Template):
                if other.is_default:
                    other.is_default = False
                    store.save(other)
            item.is_default = True
            item.updated_at = now()
            store.emit("template.updated", id)
            return store.save(item)

        return db.mutate(request, None, change)

    @api.delete("/templates/{id}")
    def delete(request: Request, id: str):
        def remove(store):
            store.get(Template, id)
            task = store.active(Task)
            if task and task.template_id == id:
                raise Problem()
            store.sql("DELETE FROM records WHERE kind='Template' AND id=:id", id=id)
            store.emit("template.updated", id)
            return Ack(id=id, ok=True)

        return db.mutate(request, None, remove)

    @api.get("/deployments")
    def list_deployments(
        page: page_type,
        status: DeploymentState | None = None,
        session_id: str | None = None,
    ):
        with db.transaction() as store:
            return page(
                [
                    d
                    for d in store.all(Deployment)
                    if (not status or d.status == status)
                    and (not session_id or d.session_id == session_id)
                ]
            )

    @api.get("/deployments/last")
    def last():
        with db.transaction() as store:
            item = deployments.latest(store)
            if not item:
                raise Problem("not_found", 404)
            return item

    @api.get("/deployments/{id}")
    def deployment(id: str):
        with db.transaction() as store:
            return store.get(Deployment, id)

    if allow_deploy:
        if deploy_handlers:
            start_fn, cancel_fn, redeploy_fn = deploy_handlers

            @api.post("/deployments")
            def start(request: Request, data: Deploy):
                return start_fn(request, data)

            @api.post("/deployments/{id}/cancel")
            def cancel(request: Request, id: str):
                return cancel_fn(request, id)

            @api.post("/deployments/{id}/redeploy")
            def redeploy(request: Request, id: str):
                return redeploy_fn(request, id)
        else:

            @api.post("/deployments")
            def start(request: Request, data: Deploy):
                return db.mutate(
                    request,
                    data,
                    lambda s: deployments.deploy(s, data.session_id, data.template_id),
                )

            @api.post("/deployments/{id}/cancel")
            def cancel(request: Request, id: str):
                return db.mutate(
                    request,
                    None,
                    lambda store: deployments.cancel(store, store.get(Deployment, id)),
                )

            @api.post("/deployments/{id}/redeploy")
            def redeploy(request: Request, id: str):
                def repeat(store):
                    item = store.get(Deployment, id)
                    return deployments.deploy(
                        store, item.session_id, item.template_id, item.configuration
                    )

                return db.mutate(request, None, repeat)
