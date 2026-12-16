"""A task's changes and review rounds through the routes: the work service with agent
sessions held in memory and in-memory forges (``source_control``), called in the
process that serves it and from a client engine over a local ``nats-server`` (skipped
without one). The people and workspaces are those of ``services/work/testing.py``."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    WITHOUT_FEATURE,
    Clients,
    activity,
    build_app,
    document_root,
    served_work,
    wait_for,
    work_iam,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.source_control.SourceControlService import repo_key
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import InMemoryRuns
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.domain.models import SessionState
from naas_abi_core.services.work.tests.nats_support import Served
from naas_abi_core.services.work.WorkService import WorkService

REPOSITORY = "github:acme/web"


@dataclass
class World:
    nexus: NexusIam
    work: WorkService
    runs: InMemoryRuns
    forges: SourceControlWorld
    as_: Clients

    def agents(self, task_id: int) -> list[str]:
        return [s.agent for s in self.runs.started if s.task_id == task_id]

    def turn_ends(self, task_id: int, agent: str) -> None:
        """The turn of the task's ``agent`` ends: a session the task left stops."""
        for session_id, session in list(self.runs.sessions.items()):
            if session.spec.task_id == task_id and session.spec.agent == agent:
                self.runs.set_state(session_id, SessionState.IDLE)
                self.work.host.session_reported(session_id)
                wait_for(lambda sid=session_id: sid in self.runs.stopped, what="the session's stop")


@pytest.fixture(params=("served", "client"))
def world(request, tmp_path) -> Iterator[World]:
    forges = SourceControlWorld()
    forges.repository(REPOSITORY)
    runs = InMemoryRuns()
    with ExitStack() as stack:
        nexus = stack.enter_context(work_iam())
        root = stack.enter_context(document_root(tmp_path))
        service = stack.enter_context(
            served_work(nexus, root, tmp_path, sessions=runs, source_control=forges.source_control)
        )
        stack.enter_context(activity())
        work: Any = service
        if request.param == "client":
            remote = Served(service, stack.enter_context(nats_server()))
            stack.callback(remote.stop)
            work = remote.client("api")
        clients = Clients(build_app(nexus, work))
        stack.callback(clients.close)
        yield World(nexus, service, runs, forges, clients)


def _built(world: World) -> tuple[int, str]:
    """A project on ``REPOSITORY``, and a task Max moves into In progress: its build
    starts on a branch cut from ``main``."""
    ada, max_ = world.as_("ada"), world.as_("max")
    made = ada.post("/workspaces/ws-1/projects", json={"name": "web", "default_branch": "main"})
    assert made.status_code == 201, made.text
    pid = made.json()["id"]

    async def bind(work: Any) -> Any:
        return await work.projects.update_project(pid, repository=REPOSITORY)

    async def in_workspace() -> Any:
        return await bind(await world.work.host.workspace("ws-1"))

    with as_service_account("engine"):
        world.work.host.run(in_workspace)
        # A platform admin places the repository in ws-1: its people read it as their level says.
        canonical = world.forges.source_control._guard.canonical_id("repo", repo_key(REPOSITORY))
        container = world.nexus.iam.container("nexus", "workspace", "ws-1")
        for name in (canonical, f"{canonical}/*"):
            world.nexus.iam.put_placement("source_control", name, container)
    task = max_.post(f"/projects/{pid}/tasks", json={"title": "Fix the login", "stage": "ready"})
    task_id = task.json()["id"]
    assert max_.post(f"/tasks/{task_id}/move", json={"stage": "in_progress"}).status_code == 200
    wait_for(lambda: "build" in world.agents(task_id), what="the build")
    wait_for(
        lambda: any(r["session_id"] for r in max_.get(f"/tasks/{task_id}/runs").json()["items"]),
        what="the build's run",
    )
    spec = next(s for s in world.runs.started if s.task_id == task_id)
    assert spec.branch is not None
    return task_id, spec.branch


def test_a_task_s_changes_rounds_and_send_back(world: World):
    task_id, branch = _built(world)
    vera, max_ = world.as_("vera"), world.as_("max")
    first = world.forges.push(
        REPOSITORY, branch, {"login.py": "def login():\n    return 1\n", "big.txt": "x\n" * 10}
    )

    changes = vera.get(f"/tasks/{task_id}/changes")
    assert changes.status_code == 200, changes.text
    body = changes.json()
    assert (body["branch"], body["base"], body["head"]) == (branch, "main", first)
    files = {f["path"]: f for f in body["files"]}
    assert set(files) == {"login.py", "big.txt"}
    assert "+def login():" in files["login.py"]["patch"]
    assert files["login.py"]["too_large"] is False and files["login.py"]["binary"] is False

    # To Review, then sent back with a line comment.
    assert max_.post(f"/tasks/{task_id}/move", json={"stage": "review"}).status_code == 200
    wait_for(lambda: "review" in world.agents(task_id), what="the reviewer")
    world.turn_ends(task_id, "build")
    comment = {
        "path": "login.py",
        "line": 2,
        "commit": first,
        "text": "    return 1",
        "body": "Return a bool.",
    }
    review = {"body": "One fix.", "comments": [comment], "idempotency_key": "round-1"}
    sent = max_.post(f"/tasks/{task_id}/send-back", json=review)
    assert sent.status_code == 200, sent.text
    assert sent.json()["task"]["stage"] == "in_progress"
    note = sent.json()["note"]
    assert note["by_you"] and note["comments"] == [{**comment, "side": "new", "end_line": 2}]
    again = max_.post(f"/tasks/{task_id}/send-back", json=review)
    assert again.status_code == 200 and again.json()["note"]["id"] == note["id"]
    world.turn_ends(task_id, "review")

    rounds = vera.get(f"/tasks/{task_id}/rounds")
    assert rounds.status_code == 200, rounds.text
    [round_] = rounds.json()["items"]
    assert (round_["number"], round_["source"], round_["target"]) == (1, "review", "in_progress")
    assert round_["head"] == first and round_["by_name"] == "Max" and not round_["by_you"]
    assert round_["note"]["id"] == note["id"] and round_["note"]["by_name"] == "Max"

    # Since the round: only what was pushed after its head.
    world.forges.push(REPOSITORY, branch, {"session.py": "token = None\n"})
    since = vera.get(f"/tasks/{task_id}/changes", params={"since": 1})
    assert since.status_code == 200, since.text
    assert [f["path"] for f in since.json()["files"]] == ["session.py"]
    assert since.json()["since"] == 1
    assert vera.get(f"/tasks/{task_id}/changes", params={"since": 2}).status_code == 422


def test_the_routes_check_the_caller(world: World):
    task_id, branch = _built(world)
    world.forges.push(REPOSITORY, branch)
    vera, carol, dave = world.as_("vera"), world.as_("carol"), world.as_(WITHOUT_FEATURE)

    # A viewer reads; it sends nothing back.
    assert vera.get(f"/tasks/{task_id}/changes").status_code == 200
    assert vera.get(f"/tasks/{task_id}/rounds").status_code == 200
    refused = vera.post(f"/tasks/{task_id}/send-back", json={"body": "No."})
    assert refused.status_code == 403

    # A stranger, and a member without the feature, see nothing.
    for who in (carol, dave):
        assert who.get(f"/tasks/{task_id}/changes").status_code == 404
        assert who.get(f"/tasks/{task_id}/rounds").status_code == 404

    # One who reads the task but may not read the repository's diff: 403 too.
    scope = world.nexus.workspace("org-1", "ws-1")
    world.nexus.deny("max", ["source_control:GetDiff"], [f"{scope}/*"], scope)
    assert world.as_("max").get(f"/tasks/{task_id}/rounds").status_code == 200
    assert world.as_("max").get(f"/tasks/{task_id}/changes").status_code == 403

    # One who sees the task but may not read it: 403.
    world.nexus.deny("mia", ["work:GetTask"], [f"{scope}/*"], scope)
    assert world.as_("mia").get(f"/tasks/{task_id}/changes").status_code == 403
    assert world.as_("mia").get(f"/tasks/{task_id}/rounds").status_code == 403


def test_a_body_of_the_wrong_shape_is_a_422(world: World):
    task_id, _ = _built(world)
    max_ = world.as_("max")
    for body in (
        {"body": "x", "workspace_id": "ws-2"},
        {"comments": [{"path": "a", "line": 0, "commit": "abcdef1", "text": "", "body": "b"}]},
        {
            "comments": [
                {"path": "a", "line": 1, "side": "left", "commit": "abc", "text": "", "body": "b"}
            ]
        },
    ):
        assert max_.post(f"/tasks/{task_id}/send-back", json=body).status_code == 422
    assert max_.get(f"/tasks/{task_id}/changes", params={"since": 0}).status_code == 422
