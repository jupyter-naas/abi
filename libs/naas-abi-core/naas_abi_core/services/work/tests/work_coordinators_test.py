"""Coordinators in the work host on real services: the work service with a real IAM, the `agent_session` service with
the fake ACP agent (in process), a bus in this process between them. On the SQLite and the PostgreSQL document
adapters.

In workspace `ws-1` of organisation `org-1`: `mia` and `max` are members. Mia switches her coordinator of a project on,
in her own call: its account is made, with her consent. Her task's build asks her a permission: the wait on her is
routed to her project coordinator, whose agent session starts as its account on her behalf (hers, started by the
account), in the project. Max's chain takes nothing of it.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherBusAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
)
from naas_abi_core.services.agent_session.iam_catalog import (
    CATALOG as AGENT_SESSION_CATALOG,
)
from naas_abi_core.services.agent_session.tests.support import FAKE, build
from naas_abi_core.services.iam import agent_accounts
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    project_key,
)
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    AgentSessionRunEvents,
    AgentSessionRuns,
)
from naas_abi_core.services.work.WorkPorts import NewProject, NewTask
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"
ORG = "org-1"
# The fake agent's word in the build's first prompt: it asks its person a permission.
ASKS = "permission"


def wait_for(check: Callable[[], Any], seconds: float = 30.0, what: str = "") -> Any:
    end = time.monotonic() + seconds
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError(f"Timed out waiting for {what or check}")
        time.sleep(0.05)


class LocalBus:
    """The bus's publish and subscribe in this process."""

    def __init__(self) -> None:
        self._subscribers: list[tuple[str, Callable[[bytes], None]]] = []
        self._lock = threading.Lock()

    def publish(self, topic: str, routing_key: str, payload: bytes) -> None:
        with self._lock:
            subscribers = [cb for t, cb in self._subscribers if t == topic]
        for callback in subscribers:
            callback(payload)

    def subscribe(
        self, topic: str, routing_key: str, callback: Callable[[bytes], None]
    ) -> None:
        with self._lock:
            self._subscribers.append((topic, callback))


@dataclasses.dataclass
class World:
    h: IAMHarness
    work: WorkService
    agent: AgentSessionService
    history: InMemoryHistory
    people: dict[str, Any]

    @property
    def host(self) -> WorkHost:
        return self.work.host

    def as_(self, name: str):
        return self.h.as_(self.people[name])

    def on_loop(self, operation: Callable[[], Any], who: str | None = None) -> Any:
        if who is None:
            with as_service_account("engine"):
                return self.host.run(operation)
        with self.as_(who):
            return self.host.run(operation)


def _asking(work: WorkService) -> None:
    """The build agent's recipe says `permission`: its first turn asks its person."""
    with as_service_account("engine"):
        standard = next(w for w in work.list_workflows(WS) if w.default)
        definition = dict(standard.definition)
        columns = [dict(c) for c in definition["columns"]]
        for column in columns:
            for agent in column.get("agents", []):
                if agent["id"] == "build":
                    agent["recipe"] = {**agent["recipe"], "prompt": ASKS}
        definition["columns"] = columns
        work.update_workflow(WS, standard.id, definition, standard.version)


@pytest.fixture
def world(work_store, object_storage, tmp_path) -> Iterator[World]:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    for catalog in (NEXUS, CATALOG, AGENT_SESSION_CATALOG):
        iam._register_catalog(catalog)
    h = IAMHarness(iam)
    workspace = h.register(WS, ORG)
    people = {name: h.user(name) for name in ("mia", "max", "ada")}
    for name in ("mia", "max"):
        h.attach("builtin.member", people[name].id, workspace)
    h.attach("builtin.admin", people["ada"].id, workspace)

    bus = LocalBus()
    agent = build(
        tmp_path,
        offers=OfferCheckStaticAdapter(),
        publisher=LivePublisherBusAdapter(bus),
        profiles=(FAKE,),
        clock=FakeClock(datetime.now(UTC)),
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=600),
    )
    agent.set_services(IEngine.Services(iam=iam))
    agent.start_runner("engine-1")

    holder: list[WorkService] = []
    profiles = {"claude": FAKE.id}
    runs = AgentSessionRuns(
        agent, lambda w, p: holder[0]._project_container(w, p), profiles
    )
    host = WorkHost(
        work_store,
        object_storage,
        sessions=runs,
        lease_seconds=1.0,
        organisation_of=lambda w: holder[0].organisation_of(w),
    )
    history = InMemoryHistory()
    work = WorkService(host, history, profiles=profiles)
    holder.append(work)
    work.set_services(IEngine.Services(iam=iam))
    host.bind_organisations(work.organisation_binding(agent, runs))
    AgentSessionRunEvents(bus).follow(host.session_reported)
    host.start()
    wait_for(lambda: host.serving, what="the work lease")
    try:
        yield World(h, work, agent, history, people)
    finally:
        host.stop()
        agent.stop_runner()


def _switch_on(world: World, key: CoordinatorKey, who: str) -> None:
    """`who` switches their own coordinator on, in their own call: reach, its project."""
    reach = world.h.iam.container("work", "project", str(key.id))
    assert reach is not None

    async def switch() -> Any:
        org = await world.host.organisation(ORG)
        return await org.switch(key, True, by=key.person, reach=[reach])

    world.on_loop(switch, who)


def _coordinator_sessions(world: World, project_id: int) -> list[Any]:
    """The agent sessions of the project that are no run's: the coordinators'."""
    with as_service_account("engine"):
        runs = {
            r.session_id
            for task in world.work.board(WS).tasks
            for r in world.work.get_task(task.id).runs
        }
    return [
        s
        for s in world.agent.store.list_sessions(limit=200).items
        if s.id not in runs
        and s.container is not None
        and s.container.endswith(f"/work:project/{project_id}")
    ]


def test_a_wait_on_a_persons_run_starts_their_coordinator_as_its_account(world):
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    _asking(world.work)
    mia, max_ = world.people["mia"].id, world.people["max"].id
    key = project_key(project.id, mia)
    _switch_on(world, key, "mia")
    account = agent_accounts.coordinator_account_name(ORG, mia, f"project:{project.id}")
    made = [
        attrs
        for _, action, attrs in world.history.records
        if action == "agent_account_created" and attrs.get("account") == account
    ]
    assert len(made) == 1
    account_id = made[0]["account_id"]
    assert any(
        action == "coordinator_consent_given" and attrs.get("person") == mia
        for _, action, attrs in world.history.records
    )

    with world.as_("mia"):
        task = world.work.create_task(
            project.id, NewTask("Fix the login", stage="ready")
        )
        world.work.move_task(task.id, "in_progress")

    org = world.on_loop(lambda: world.host.organisation(ORG))
    wait_for(
        lambda: org.routing.held().get(key) == 1,
        what="the wait to reach Mia's coordinator",
    )
    sessions = wait_for(
        lambda: _coordinator_sessions(world, project.id),
        what="the coordinator's session",
    )
    session = sessions[0]
    # Mia's session, started by her coordinator's account, in her project.
    assert session.owner == mia
    assert session.started_by == account_id
    # Routed to Mia's chain alone.
    assert all(k.person == mia for k in org.routing.held())
    assert not any(k.person == max_ for k in org.routing.held())
    # Its start is recorded with its account and its person.
    starts = [
        attrs
        for _, action, attrs in world.history.records
        if action == "coordinator_started"
    ]
    assert starts and starts[0]["person"] == mia
    assert account in (starts[0]["account"], starts[0]["account_id"]) or (
        starts[0]["account_id"] == account_id
    )


def test_a_coordinator_whose_person_left_the_workspace_stops_with_the_reason(world):
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    _switch_on(world, key, "mia")
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def wake() -> Any:
        return await org.coordinators.wake(key, "Look at the board")

    world.on_loop(wake)
    wait_for(
        lambda: _coordinator_sessions(world, project.id),
        what="the coordinator's session",
    )
    wait_for(lambda: world.on_loop(lambda: org.coordinators.state(key)).live)
    world.on_loop(org.check_rights)
    assert org.coordinators.halted(key) is None  # she still may

    workspace = world.h.iam.container("nexus", "workspace", WS)
    with as_service_account("engine"):
        world.h.iam.detach_policy("builtin.member", mia, workspace)
    world.on_loop(org.check_rights)

    state = world.on_loop(lambda: org.coordinators.state(key))
    assert not state.live
    assert state.error is not None and "ConfigureCoordinator" in state.error
