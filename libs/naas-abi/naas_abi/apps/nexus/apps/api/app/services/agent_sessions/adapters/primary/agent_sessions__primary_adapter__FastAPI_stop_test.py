"""The routes of the stop of all agents and of a workspace's live agents, through the
real router, a real IAM and the core service with the fake agent.

``root`` is a platform admin, ``olga`` an owner of ``org-1``, ``ada`` an admin of
``ws-1``, ``alice`` and ``bob`` its members, ``carol`` a member of ``ws-2``."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__FastAPI_stop as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    build_app,
    build_service,
    document_root,
    sessions_iam,
    wait_for,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.engine.call_context import (
    CallContext,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StartedFor
from naas_abi_core.services.agent_session.AgentSessionService import AgentSessionService

pytestmark = pytest.mark.usefixtures("engine_iam")

PREFIX = "/api/agent-sessions"
STOP = f"{PREFIX}/agents-stop"
LIVE = f"{PREFIX}/live"


@dataclass
class World:
    nexus: NexusIam
    service: AgentSessionService
    client: TestClient

    def call(self, who: str, method: str, url: str, body: Any = None, ws: str = "") -> Any:
        params = {"workspace_id": ws} if ws else None
        return self.client.request(
            method, url, json=body, params=params, headers={"X-Test-User": who}
        )

    def started(self, who: str = "alice", ws: str = "ws-1", prompt: str = "wait") -> str:
        body = {"workspace_id": ws, "profile_id": "fake", "title": "Secret plan", "prompt": prompt}
        answer = self.call(who, "POST", PREFIX, body, ws)
        assert answer.status_code == 201, answer.text
        session_id = answer.json()["id"]
        wait_for(lambda: self.state(session_id) == "running", what="its turn")
        return session_id

    def state(self, session_id: str) -> str:
        return self.service.store.get_session(session_id).state.value


@pytest.fixture
def world(tmp_path) -> Iterator[World]:
    with sessions_iam() as nexus, document_root(tmp_path) as documents:
        nexus.grant("olga", "owner", nexus.org("org-1"))
        service = build_service(tmp_path, nexus, documents)
        service.start_runner("engine-1")
        try:
            yield World(nexus, service, TestClient(build_app(nexus, service)))
        finally:
            service.stop_runner()


def test_a_platform_admin_stops_all_agents_and_lets_them_start_again(world):
    one, two = world.started(), world.started("carol", "ws-2")
    assert world.call("root", "GET", STOP).json()["stopped"] is False

    stopped = world.call("root", "PUT", STOP, {"stopped": True, "reason": "A leaked key"})

    assert stopped.status_code == 200, stopped.text
    body = stopped.json()
    assert (body["stopped"], body["reason"], body["ended"]) == (True, "A leaked key", 2)
    assert body["by"] == world.nexus.principal("root")
    assert (world.state(one), world.state(two)) == ("stopped", "stopped")
    assert world.call("root", "GET", STOP).json() == body
    for refused in (
        world.call("alice", "POST", f"{PREFIX}/{one}/prompt", {"content": "text"}, "ws-1"),
        world.call("alice", "POST", f"{PREFIX}/{one}/resume", None, "ws-1"),
        world.call("alice", "POST", PREFIX, {"workspace_id": "ws-1", "profile_id": "fake"}, "ws-1"),
    ):
        assert refused.status_code == 503, refused.text
        assert refused.json()["detail"]["code"] == "AGENTS_STOPPED"

    again = world.call("root", "PUT", STOP, {"stopped": False})
    assert again.json()["stopped"] is False
    assert world.state(one) == "stopped"  # nothing by itself
    prompt = world.call("alice", "POST", f"{PREFIX}/{one}/prompt", {"content": "text"}, "ws-1")
    assert prompt.status_code == 202, prompt.text


def test_a_person_has_a_name_by_each_of_their_ids(world, monkeypatch):
    """A call of the old Nexus login names its person by the Nexus id."""
    record = world.nexus.iam.resolve_user("root")
    assert record.id == world.nexus.principal("root") != "root"
    named = replace(record, display_name="Root")
    monkeypatch.setattr(
        world.nexus.iam, "resolve_user", lambda user: named if user in ("root", record.id) else None
    )

    names = asyncio.run(routes._names({"root", record.id, "gone"}))

    assert names == {"root": "Root", record.id: "Root"}


@pytest.mark.parametrize("who", ["olga", "ada", "alice"])
def test_no_one_else_reads_or_changes_the_stop(world, who):
    session_id = world.started()
    assert world.call(who, "GET", STOP).status_code in (403, 404)
    refused = world.call(who, "PUT", STOP, {"stopped": True})
    assert refused.status_code in (403, 404)
    assert world.state(session_id) == "running"


def test_a_workspace_admin_lists_and_ends_the_live_agents_of_its_people(world):
    session_id = world.started()
    other = world.started("carol", "ws-2")

    listed = world.call("ada", "GET", LIVE, ws="ws-1")

    assert listed.status_code == 200, listed.text
    [row] = listed.json()["items"]
    assert (row["id"], row["state"], row["profile_id"]) == (session_id, "running", "fake")
    assert set(row) == {
        "id", "owner", "owner_name", "workspace_id", "profile_id", "state",
        "created_at", "last_activity_at", "task_id",
    }  # fmt: skip
    assert "Secret plan" not in listed.text
    stopped = world.call("ada", "POST", f"{LIVE}/{session_id}/stop", ws="ws-1")
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["state"] == world.state(session_id) == "stopped"
    assert "Secret plan" not in stopped.text
    # And reads nothing of it.
    for url in (f"{PREFIX}/{session_id}", f"{PREFIX}/{session_id}/events"):
        assert world.call("ada", "GET", url, ws="ws-1").status_code == 404
    # Not the one of a workspace that is not theirs.
    for ws in ("ws-1", "ws-2"):
        assert world.call("ada", "POST", f"{LIVE}/{other}/stop", ws=ws).status_code == 404
    assert world.call("ada", "GET", LIVE, ws="ws-2").json() == {"items": []}
    assert world.state(other) == "running"


def test_the_list_gives_the_number_of_a_run_s_task(world):
    """Started for a task by another service, as the work service starts a run."""
    container = world.nexus.workspace("org-1", "ws-1")
    alice = CallContext(
        principal=service_account("api"),
        on_behalf_of=user(world.nexus.principal("alice")),
        container=container,
    )
    with use_call_context(alice):
        run = world.service.start(
            workspace_id="ws-1",
            profile_id="fake",
            prompt="wait",
            started_for=StartedFor(42, stage="Secret stage", agent="Secret agent"),
        )
    wait_for(lambda: world.state(run.id) == "running", what="its turn")
    direct = world.started()

    answer = world.call("ada", "GET", LIVE, ws="ws-1")

    tasks = {row["id"]: row["task_id"] for row in answer.json()["items"]}
    assert tasks == {run.id: 42, direct: None}
    assert "Secret" not in answer.text


@pytest.mark.parametrize("who", ["bob", "carol"])
def test_a_member_lists_and_ends_no_agent_of_another_person(world, who):
    session_id = world.started()
    assert world.call(who, "GET", LIVE, ws="ws-1").json() == {"items": []}
    assert world.call(who, "POST", f"{LIVE}/{session_id}/stop", ws="ws-1").status_code == 404
    assert world.state(session_id) == "running"


@contextmanager
def withdrawn() -> Iterator[None]:
    """No one may use the feature, as the routes ask it."""

    async def no(*_: Any, **__: Any) -> bool:
        return False

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(authz.AUTHZ, "allowed", no)
        yield


def test_an_admin_ends_an_agent_after_the_feature_is_withdrawn(world):
    """The routes do not ask for the feature: what runs is still there to end."""
    session_id = world.started()
    with withdrawn():
        assert world.call("alice", "GET", f"{PREFIX}/{session_id}", ws="ws-1").status_code == 404
        [row] = world.call("ada", "GET", LIVE, ws="ws-1").json()["items"]
        assert world.call("ada", "POST", f"{LIVE}/{row['id']}/stop", ws="ws-1").status_code == 200
    assert world.state(session_id) == "stopped"


def test_a_view_ends_nothing(world, monkeypatch):
    session_id = world.started()
    monkeypatch.setattr(routes, "viewing", lambda: True)
    assert world.call("root", "PUT", STOP, {"stopped": True}).status_code == 403
    assert world.call("ada", "POST", f"{LIVE}/{session_id}/stop", ws="ws-1").status_code == 403
    assert world.state(session_id) == "running"


def test_a_body_of_another_shape_is_refused(world):
    for body in ({}, {"stopped": True, "who": "x"}, {"stopped": True, "reason": "x" * 501}):
        assert world.call("root", "PUT", STOP, body).status_code == 422
    assert world.call("root", "GET", STOP).json()["stopped"] is False


def test_an_engine_with_no_agent_sessions_has_none_of_it(world):
    client = TestClient(build_app(world.nexus, None))
    for method, url in (("GET", STOP), ("GET", f"{LIVE}?workspace_id=ws-1")):
        answer = client.request(method, url, headers={"X-Test-User": "root"})
        assert answer.status_code == 404
