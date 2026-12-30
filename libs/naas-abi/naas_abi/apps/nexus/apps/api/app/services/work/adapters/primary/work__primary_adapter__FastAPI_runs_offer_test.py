"""A run's agent session through the routes with Nexus's own offer check
(``WorkspaceOfferCheck``): the session starts in the task's project container,
inside the workspace, and the workspace's offer applies; the caller's own use of
the feature (``nexus:UseFeature`` on ``agent_session``) is checked too, for a run
started by hand and for one a move starts.

``ws-1`` is made as Nexus makes it (``grouped_iam``): "<W> access" offers every
feature and every model, and its people hold their levels through its groups. The
levels do not bring ``agent_session`` (it ships off): a policy gives it to ``max``,
as an offer of it does. Each test changes "<W> access" as Access › Features and the
offer's sections save it.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.offer_check import (
    FEATURE,
    WorkspaceOfferCheck,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import Served, build_service
from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels, authz
from naas_abi.apps.nexus.apps.api.app.services.iam.level_upgrade import upgrade_levels
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer, with_offer
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__FastAPI_runs_test import (  # noqa: E501
    _served_work,
    build_app,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    PREFIX,
    Grouped,
    activity,
    document_root,
    grouped_iam,
    wait_for,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.AgentSessionService import (
    FEATURE_NOT_USABLE,
    AgentSessionService,
)
from naas_abi_core.services.work.WorkService import WorkService

OTHER_MODEL = "other-model"


@dataclass
class World:
    grouped: Grouped
    work: WorkService
    agent: AgentSessionService
    served: Served
    project_id: int

    def client(self, name: str) -> Any:
        return self.served.client(name)

    def change_access(self, change: Any) -> None:
        """Writes "<W> access" as ``change`` gives it from the stored document."""
        iam = self.grouped.nexus.iam
        with as_service_account("api"):
            access = iam.get_policy(self.grouped.access_policy_id)
            iam.update_policy(
                access.id, expected_revision=access.revision, document=change(access.document)
            )
        authz.AUTHZ.forget_offers()

    def task(self, title: str) -> int:
        created = self.client("ada").post(
            f"{PREFIX}/projects/{self.project_id}/tasks", json={"title": title, "stage": "ready"}
        )
        assert created.status_code == 201, created.text
        return int(created.json()["id"])

    def build_run(self, task_id: int) -> dict[str, Any]:
        """The build's run once its start ended: with a session, or failed."""

        def ended() -> dict[str, Any] | None:
            runs = self.client("ada").get(f"{PREFIX}/tasks/{task_id}/runs").json()["items"]
            run = next((r for r in runs if r["agent"] == "build"), None)
            if run is not None and (run["session_id"] or run["status"] == "failed"):
                return run
            return None

        return wait_for(ended, what="the build's start")


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    """Nexus's loop, in a thread of its own: the offer check reads the offers there."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)
    loop.close()


@pytest.fixture
def world(tmp_path, loop) -> Iterator[World]:
    with grouped_iam() as grouped, document_root(tmp_path) as root, activity():
        nexus = grouped.nexus
        nexus.give_features(nexus.principal("max"), [FEATURE], workspace_container("org-1", "ws-1"))
        agent = build_service(tmp_path, nexus, root, offers=WorkspaceOfferCheck(loop))
        agent.start_runner("engine-1")
        work = _served_work(nexus, root, tmp_path, agent)
        try:
            with Served(build_app(nexus, work, agent)) as served:
                project = served.client("ada").post(
                    f"{PREFIX}/workspaces/ws-1/projects", json={"name": "web"}
                )
                assert project.status_code == 201, project.text
                yield World(grouped, work, agent, served, int(project.json()["id"]))
        finally:
            work.host.stop()
            agent.stop_runner()
            authz.AUTHZ.forget_offers()


def _moved_by_max(world: World, title: str) -> tuple[int, dict[str, Any]]:
    task_id = world.task(title)
    moved = world.client("max").post(
        f"{PREFIX}/tasks/{task_id}/move", json={"stage": "in_progress"}
    )
    assert moved.status_code == 200, moved.text
    return task_id, world.build_run(task_id)


def _started_by_max(world: World, title: str) -> dict[str, Any]:
    task_id = world.task(title)
    started = world.client("max").post(f"{PREFIX}/tasks/{task_id}/runs", json={"agent": "build"})
    assert started.status_code == 201, started.text
    return world.build_run(task_id)


def test_a_workspace_that_offers_the_feature_and_the_model_starts_the_run_s_session(world):
    _, run = _moved_by_max(world, "Fix the login")
    assert run["status"] != "failed", run["error"]
    session = world.agent.store.get_session(run["session_id"])
    # Under the task's project, in the workspace: the workspace's offer was read.
    assert session.container is not None and session.container.endswith(
        f"/work:project/{world.project_id}"
    )
    assert _started_by_max(world, "Fix the logout")["session_id"]


def test_a_level_that_keeps_members_from_agent_sessions_refuses_their_runs(world):
    """``feature:agent_session`` at none in "<W> access" (Access › Features): a run's
    start, by hand or by a move, starts no session; the board reads still work."""
    world.change_access(
        lambda document: access_levels.with_levels(document, "cap", {f"feature:{FEATURE}": "none"})
    )
    task_id, moved = _moved_by_max(world, "Fix the login")
    assert moved["status"] == "failed" and moved["session_id"] is None, moved
    assert FEATURE_NOT_USABLE in (moved["error"] or ""), moved
    started = _started_by_max(world, "Fix the logout")
    assert started["status"] == "failed" and started["session_id"] is None, started
    assert FEATURE_NOT_USABLE in (started["error"] or ""), started
    assert world.agent.store.list_sessions().items == []
    max_ = world.client("max")
    assert max_.get(f"{PREFIX}/workspaces/ws-1/board").status_code == 200
    assert max_.get(f"{PREFIX}/tasks/{task_id}").status_code == 200
    assert max_.get(f"{PREFIX}/tasks/{task_id}/runs").status_code == 200


def test_a_workspace_that_does_not_offer_the_feature_refuses_a_run_s_session(world):
    without = [k for k in KNOWN_FEATURE_KEYS if k != FEATURE]
    world.change_access(lambda document: with_offer(document, Offer.of(features=without)))
    _, run = _moved_by_max(world, "Fix the login")
    assert run["status"] == "failed" and run["session_id"] is None, run
    assert world.agent.store.list_sessions().items == []


def test_a_workspace_that_does_not_offer_the_model_refuses_a_run_s_session(world):
    everything = list(KNOWN_FEATURE_KEYS)
    world.change_access(
        lambda document: with_offer(
            document,
            Offer.of(features=everything, models=[OTHER_MODEL], default_model=OTHER_MODEL),
        )
    )
    _, run = _moved_by_max(world, "Fix the login")
    assert run["status"] == "failed" and run["session_id"] is None, run
    assert "model" in (run["error"] or "").lower(), run
    assert world.agent.store.list_sessions().items == []


def _limited_to_read(document: Any) -> dict[str, Any]:
    """The limit ``read`` on the agent sessions, as Access › Services saves it."""
    return access_levels.with_levels(document, "cap", {f"service:{FEATURE}": "read"})


def _limited_before(document: Any) -> dict[str, Any]:
    """The same limit as it was saved before: it named the workspace's own sessions alone."""
    limited = _limited_to_read(document)
    for statement in limited["statements"]:
        statement["resources"] = [r for r in statement["resources"] if "work:project" not in r]
    return limited


@pytest.mark.parametrize("stored_before", [False, True])
def test_a_read_limit_on_agent_sessions_refuses_a_run_s_start_and_allows_its_reads(
    world, stored_before
):
    """``service:agent_session`` at read in "<W> access" (Access › Services): the start of a run
    is a 403, for the workspace's admin too, a move starts no session, a session of a run that
    already is can be read, and not prompted."""
    first = _started_by_max(world, "Fix the login")
    session_id = first["session_id"]
    assert session_id, first
    if stored_before:
        world.change_access(_limited_before)
        with as_service_account("api"):
            assert upgrade_levels(world.grouped.nexus.iam) == 1
    else:
        world.change_access(_limited_to_read)

    task_id = world.task("Fix the logout")
    for person in ("max", "ada"):
        started = world.client(person).post(
            f"{PREFIX}/tasks/{task_id}/runs", json={"agent": "build"}
        )
        assert started.status_code == 403, (person, started.text)
    _, moved = _moved_by_max(world, "Fix the signup")
    assert moved["status"] == "failed" and moved["session_id"] is None, moved
    assert [s.id for s in world.agent.store.list_sessions().items] == [session_id]

    max_ = world.client("max")
    assert max_.get(f"/api/agent-sessions/{session_id}").status_code == 200
    prompted = max_.post(f"/api/agent-sessions/{session_id}/prompt", json={"content": "Go on"})
    assert prompted.status_code == 403, prompted.text
    assert max_.get(f"{PREFIX}/tasks/{task_id}/runs").status_code == 200
