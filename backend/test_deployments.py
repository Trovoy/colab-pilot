from datetime import timedelta

import pytest

from launch_plan import service
from models import Session, TemplateInput
from storage import now
from test_contract import check
from test_runtime import TASK, client, send, tick

BASE = "/api/v1/deployments"
TEMPLATES = "/api/v1/templates"


def setup_run(c, kind="comfyui", params=None):
    template = send(
        c, TEMPLATES, {"name": "app", "kind": kind, "parameters": params or {}}
    )
    send(c, TASK, {"account_id": "mock", "template_id": template["id"]})
    tick(c)
    item = c.get(BASE + "/last").json()
    check({"$ref": "#/components/schemas/Deployment"}, item)
    return item


@pytest.mark.parametrize(
    ("kind", "params", "port"),
    [
        ("comfyui", {"precision": "bf16", "low_vram": True}, 8188),
        ("llama_cpp", {"model_file": "demo.gguf", "gpu_layers": 8}, 8080),
        ("jupyter", {"interface": "notebook"}, 8888),
    ],
)
def test_resume(tmp_path, kind, params, port):
    with client(tmp_path) as c:
        item = setup_run(c, kind, params)
        assert item["status"] == "running"
        target = service(TemplateInput.model_validate(item["configuration"]))
        assert target.port == port and "127.0.0.1" in " ".join(target.argv)
        if kind == "comfyui":
            assert "--bf16-unet" in target.argv and "--lowvram" in target.argv
        if kind == "llama_cpp":
            assert "/content/models/demo.gguf" in target.argv
        if kind == "jupyter":
            assert "--ServerApp.terminals_enabled=False" in target.argv
        path = TEMPLATES + "/" + item["template_id"]
        plan = c.get(path + "/plan").json()
        check({"$ref": "#/components/schemas/DeploymentPlan"}, plan)
        assert plan["simulation_only"] and plan["services"] == [f"127.0.0.1:{port}"]
        send(c, "/api/v1/sessions/" + item["session_id"] + "/claim")
        send(c, BASE + "/" + item["id"] + "/redeploy", status=409)
        tick(c)
        running = c.get(BASE + "/last").json()
        assert running["stages"][1]["status"] == "running"
        send(c, path, method="DELETE")
    with client(tmp_path) as c:
        for _ in range(5):
            tick(c)
        completed = c.get(BASE + "/last").json()
        assert completed["status"] == "succeeded"
        assert completed["stages"][0] == running["stages"][0]
        assert completed["stages"][3]["status"] == "skipped"
        assert completed["configuration"] == item["configuration"]
        assert c.get(BASE + "/" + item["id"] + "/logs").json()["total"] == 7
        replay = send(c, BASE + "/" + item["id"] + "/redeploy")
        assert replay["configuration"] == item["configuration"]


def test_cancel_and_stop(tmp_path):
    with client(tmp_path) as c:
        item = setup_run(c)
        url = BASE + "/" + item["id"]
        key = "cancel-deployment-01"
        first = send(c, url + "/cancel", key=key)
        assert send(c, url + "/cancel", key=key) == first
        assert first["status"] == "cancelled"
        tick(c)
        assert c.get(url).json() == first
        session = "/api/v1/sessions/" + item["session_id"]
        send(c, session + "/claim")
        send(c, url + "/redeploy")
        send(c, session + "/stop")
        assert c.get(BASE + "/last").json()["status"] == "cancelled"


@pytest.mark.parametrize("release", [False, True])
def test_failure_policy(tmp_path, release):
    with client(tmp_path) as c:
        send(
            c, "/api/v1/settings", {"release_on_deploy_failure": release}, method="PUT"
        )
        setup_run(c)
        tick(c)
        with c.app.state.db.transaction(True) as store:
            session = store.active(Session)
            session.metrics.vram_total_mib = None
            store.save(session, True)
        tick(c)
        result = c.get("/api/v1/dashboard").json()
        assert (result["session"] is None) == release
        failed = result["last_deployment"]
        assert failed["status"] == "failed" and failed["error"] == "hardware_mismatch"
        assert failed["stages"][1]["status"] == "failed"
        assert failed["stages"][-1]["status"] == "cancelled"


def test_deadline_preempts_deployment(tmp_path):
    with client(tmp_path) as c:
        setup_run(c)
        with c.app.state.db.transaction(True) as store:
            session = store.active(Session)
            session.claim_by = now() - timedelta(seconds=1)
            store.save(session, True)
        tick(c)
        assert c.get(BASE + "/last").json()["status"] == "cancelled"
        assert c.get("/api/v1/dashboard").json()["session"] is None


def test_worker_untrusted(tmp_path):
    with client(tmp_path) as c:
        t = send(c, TEMPLATES, {"name": "H3", "kind": "minimax_h3"})
        plan = c.get(TEMPLATES + "/" + t["id"] + "/plan").json()
        assert not plan["deployable"] and plan["blockers"] == ["plugin_untrusted"]
        send(c, TASK, {"account_id": "mock", "template_id": t["id"]}, status=501)
        assert c.get(TASK).json()["total"] == 0


def test_inspector_never_runs_worker(tmp_path):
    from plugin_inspect import inspect_plugin

    manifest = tmp_path / "plugin.toml"
    worker = tmp_path / "worker.py"
    marker = tmp_path / "unexpected"
    manifest.write_text(
        'api=1\nid="test"\nversion="1.0"\nneeds=["hf_token"]\n[run]\nscript="worker.py"\n[[inputs]]\nid="port"\ntype="number"\ndefault=8188\n[[endpoints]]\nid="ui"\nport_input="port"'
    )
    worker.write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).touch()\nHOST='0.0.0.0'"
    )
    report = inspect_plugin(tmp_path)
    assert report["ports"] == {"ui": 8188}
    assert report["contains_wildcard_address"]
    assert not report["trusted"] and not report["executable"]
    assert not marker.exists()
    manifest.write_text(manifest.read_text().replace("worker.py", "../worker.py"))
    with pytest.raises(ValueError):
        inspect_plugin(tmp_path)
