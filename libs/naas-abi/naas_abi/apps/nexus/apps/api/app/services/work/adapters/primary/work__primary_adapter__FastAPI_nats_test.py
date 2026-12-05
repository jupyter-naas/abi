"""The work routes of a client engine: the ``Work`` they call is the work service's NATS
client, and the serving engine's service answers on a local ``nats-server`` (skipped
without one). The answers are those of the routes in the serving process."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    Clients,
    activity,
    build_app,
    document_root,
    served_work,
    work_iam,
)
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.work.tests.nats_support import Served


@pytest.fixture
def as_(tmp_path) -> Iterator[Clients]:
    with (
        work_iam() as nexus,
        document_root(tmp_path) as root,
        served_work(nexus, root, tmp_path) as service,
        activity(),
        nats_server() as url,
    ):
        remote = Served(service, url)
        clients = Clients(build_app(nexus, remote.client("api")))
        try:
            yield clients
        finally:
            clients.close()
            remote.stop()


def test_the_routes_of_a_client_engine_call_the_service_over_nats(as_):
    ada, max_, carol = as_("ada"), as_("max"), as_("carol")
    project = ada.post("/workspaces/ws-1/projects", json={"name": "web"})
    assert project.status_code == 201, project.text
    pid = project.json()["id"]

    made = max_.post(f"/projects/{pid}/tasks", json={"title": "Fix the login", "stage": "qa"})
    assert made.status_code == 201, made.text
    task = made.json()
    assert (task["workspace_id"], task["project_id"]) == ("ws-1", pid)
    assert [t["id"] for t in max_.get("/workspaces/ws-1/board").json()["tasks"]] == [task["id"]]

    added = max_.post(
        f"/tasks/{task['id']}/files",
        params={"name": "spec.md"},
        content=b"# Spec",
        headers={"Content-Type": "text/markdown"},
    )
    assert added.status_code == 201, added.text
    read = max_.get(f"/tasks/{task['id']}/files/{added.json()['id']}")
    assert read.status_code == 200 and read.content == b"# Spec"

    # The caller's rights go with the call: a Member approves no stage, a stranger sees nothing.
    assert max_.post(f"/tasks/{task['id']}/approve").status_code == 403
    assert carol.get(f"/tasks/{task['id']}").status_code == 404
    assert carol.get(f"/projects/{pid}").status_code == 404
    assert ada.post(f"/tasks/{task['id']}/approve").json()["stage"] == "done"

    # A conflict keeps the stored version.
    standard = next(
        w for w in ada.get("/workspaces/ws-1/workflows").json()["items"] if w["default"]
    )
    copy = ada.post(
        "/workspaces/ws-1/workflows", json={"name": "Light", "copy_of": standard["id"]}
    ).json()
    body = {"definition": {**copy["definition"], "name": "Lighter"}, "version": copy["version"]}
    changed = ada.put(f"/workspaces/ws-1/workflows/{copy['id']}", json=body)
    assert changed.status_code == 200, changed.text
    stale = ada.put(f"/workspaces/ws-1/workflows/{copy['id']}", json=body)
    assert stale.status_code == 409
    assert stale.json()["detail"]["version"] == changed.json()["version"]
    assert ada.get("/workspaces/nowhere/projects").status_code == 404
