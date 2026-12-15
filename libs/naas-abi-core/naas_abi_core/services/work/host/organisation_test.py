"""The organisations' coordinators, waits routing and Masters in the work host, on its lease: a person's coordinator
switched on is woken by a wait on that person's run; a restart adopts it without a second wake and keeps the wait it
holds; a fence stops the coordinators; in a handover two hosts never run them at the same time; a coordinator whose
person lost the right stops, with the reason.

The agent session service is in memory here (`InMemoryCoordinatorLauncher`, `InMemoryRuns`), shared by the hosts as
the real one is. The test with a real agent session service and IAM is `tests/work_coordinators_test.py`."""

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.allow_every_secret_right import (
    AllowEverySecretRight,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_launcher import (
    InMemoryCoordinatorLauncher,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_models import (
    InMemoryCoordinatorModels,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_secrets import (
    InMemoryCoordinatorSecrets,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    StartRefused,
    project_key,
)
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.host.organisation import (
    OrganisationBinding,
    OrganisationContext,
    OrganisationTimings,
)
from naas_abi_core.services.work.host.organisation_adapters import (
    AgentSessionsBinding,
)
from naas_abi_core.services.work.host.work_api import WorkApiDispatcher
from naas_abi_core.services.work.master.adapters.secondary.in_memory_agent_launcher import (
    InMemoryAgentLauncher,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_models import (
    InMemoryMasterModels,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.domain.models import SessionState
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore
from naas_abi_core.services.work.WorkPorts import NewProject, NewTask
from naas_abi_core.services.work.WorkService import WorkService

LEASE = 1.0
WORKSPACE = "ws-1"  # its own organisation here: the host's default `organisation_of`
MIA = "usr_mia"
TIMINGS = OrganisationTimings(
    coordinators_every=0.2,
    requests_every=0.2,
    proposals_every=0.2,
    masters_every=0.2,
    expire_every=0.2,
    rights_every=0.2,
)


def wait_for(condition: Callable[[], Any], seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


class Service:
    """The agent session service the hosts share: run sessions and coordinators' sessions, and who may still have a
    coordinator act for them."""

    def __init__(self) -> None:
        self.runs = InMemoryRuns()
        self.coordinators = InMemoryCoordinatorLauncher()
        self.masters = InMemoryAgentLauncher()
        self.lost: dict[
            str, str
        ] = {}  # person: why they may no longer have a coordinator act for them
        self.live: dict[
            str, int
        ] = {}  # the hosts that run the organisations now, by owner


def binding(service: Service, host_of: Callable[[], WorkHost]) -> OrganisationBinding:
    async def rights(key: CoordinatorKey) -> str | None:
        return service.lost.get(key.person)

    def api(ctx: OrganisationContext) -> WorkApiDispatcher:
        return WorkApiDispatcher(
            WorkService(host_of()), ctx.organisation, ctx.scope.composed
        )

    return OrganisationBinding(
        coordinator_launcher=lambda ctx: service.coordinators,
        agent_launcher=lambda ctx: service.masters,
        coordinator_models=lambda ctx: InMemoryCoordinatorModels(),
        master_models=lambda ctx: InMemoryMasterModels(),
        api=api,
        secrets=lambda ctx: InMemoryCoordinatorSecrets(),
        secret_rights=lambda ctx: AllowEverySecretRight(),
        task_sessions=AgentSessionsBinding(service.runs),
        rights=lambda ctx: rights,
        timings=TIMINGS,
    )


def new_host(document_root, object_storage, service: Service, owner: str) -> WorkHost:
    store = WorkStore(document_root.for_namespace(NAMESPACE), OutboxChangeEvents())
    host: WorkHost | None = None
    host = WorkHost(
        store,
        object_storage,
        sessions=service.runs,
        owner=owner,
        lease_seconds=LEASE,
        organisations=binding(service, lambda: host),  # type: ignore[arg-type,return-value]
    )
    return host


@pytest.fixture
def service() -> Service:
    return Service()


@pytest.fixture
def hosts(
    document_root, object_storage, service
) -> Iterator[tuple[WorkHost, WorkHost]]:
    made = [
        new_host(document_root, object_storage, service, owner) for owner in ("a", "b")
    ]
    try:
        yield made[0], made[1]
    finally:
        for host in made:
            host.stop()


def as_mia() -> Any:
    return use_call_context(CallContext(principal=user(MIA)))


def on_loop(host: WorkHost, coroutine: Any) -> Any:
    assert host._loop is not None
    with as_service_account("engine"):
        return asyncio.run_coroutine_threadsafe(coroutine, host._loop).result(20)


def switch_on(host: WorkHost, key: CoordinatorKey) -> None:
    async def switch() -> None:
        org = await host.organisation(WORKSPACE)
        await org.switch(key, True, by=key.person)

    on_loop(host, switch())


def mias_run(host: WorkHost, service: Service) -> tuple[int, int, str]:
    """A project with a task of Mia's, whose build agent asks her something: a wait on her."""
    work = WorkService(host)
    with as_mia():
        project = work.create_project(WORKSPACE, NewProject("web"))
        task = work.create_task(project.id, NewTask("Fix the login", stage="ready"))
        work.start_run(task.id, "build")
    host.run_settled()
    session_id = next(
        s.id for s in service.runs.sessions.values() if s.spec.task_id == task.id
    )
    return project.id, task.id, session_id


def asks(host: WorkHost, service: Service, session_id: str) -> None:
    service.runs.set_state(session_id, SessionState.WAITING)
    host.session_reported(session_id)


def coordinator_launches(service: Service, key: CoordinatorKey) -> list[Any]:
    return [
        launch
        for launch in service.coordinators.launches
        if launch.place.key == key and launch.thread is None
    ]


def held(host: WorkHost) -> dict[CoordinatorKey, int]:
    org = host.organisations.get(WORKSPACE)
    return dict(org.routing.held()) if org is not None else {}


def test_a_wait_on_a_persons_run_wakes_their_coordinator(hosts, service):
    a, _ = hosts
    a.start()
    wait_for(lambda: a.serving)
    project_id, _, session_id = mias_run(a, service)
    key = project_key(project_id, MIA)
    switch_on(a, key)

    asks(a, service, session_id)

    wait_for(lambda: held(a).get(key) == 1)
    wait_for(lambda: len(coordinator_launches(service, key)) == 1)
    a.run_settled()
    launch = coordinator_launches(service, key)[0]
    assert launch.place.key.person == MIA
    assert launch.place.workspace_id == WORKSPACE
    # Routed to Mia's chain: her project coordinator holds it, nobody else's.
    assert set(held(a)) == {key}
    assert on_loop(a, a.organisations[WORKSPACE].coordinators.state(key)).live


def test_an_adoption_after_a_restart_neither_wakes_again_nor_drops_the_wait(
    hosts, service
):
    a, b = hosts
    a.start()
    wait_for(lambda: a.serving)
    project_id, _, session_id = mias_run(a, service)
    key = project_key(project_id, MIA)
    switch_on(a, key)
    asks(a, service, session_id)
    wait_for(lambda: held(a).get(key) == 1)
    wait_for(lambda: len(coordinator_launches(service, key)) == 1)
    a.run_settled()
    briefs = list(service.coordinators.briefs)

    b.start()
    a.stop()
    wait_for(lambda: b.serving)
    wait_for(lambda: held(b).get(key) == 1)
    b.run_settled()
    time.sleep(1.0)  # many looks of b's coordinators
    b.run_settled()

    # Adopted live: not started again, and nothing it was told is told again.
    assert len(coordinator_launches(service, key)) == 1
    assert service.coordinators.briefs == briefs
    # The wait it held is still its own.
    assert held(b) == {key: 1}


def test_a_fence_stops_the_coordinators(hosts, service):
    a, _ = hosts
    a.start()
    wait_for(lambda: a.serving)
    project_id, _, session_id = mias_run(a, service)
    key = project_key(project_id, MIA)
    switch_on(a, key)
    org = a.organisations[WORKSPACE]
    loop_task = org.coordinators._loop
    assert loop_task is not None and not loop_task.done()

    # Its renewals stop, as a host that lost the lease: it does not take it again and adopt again.
    assert a._loop is not None and a._main is not None
    a._loop.call_soon_threadsafe(a._main.cancel)
    a._loop.call_soon_threadsafe(a._fence, "a test fences it")
    wait_for(lambda: loop_task.done())
    assert a.organisations == {}
    assert a.waits is None
    assert not a.serving

    # A wait meanwhile wakes nobody: the fenced host runs no coordinator.
    service.runs.set_state(session_id, SessionState.WAITING)
    a.session_reported(session_id)
    time.sleep(0.5)
    assert coordinator_launches(service, key) == []


def test_in_a_handover_two_hosts_never_run_the_coordinators_at_once(hosts, service):
    a, b = hosts
    both: list[float] = []
    watching = threading.Event()
    watching.set()

    def watch() -> None:
        while watching.is_set():
            if a._organisations and b._organisations:
                both.append(time.monotonic())
            time.sleep(0.002)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        a.start()
        wait_for(lambda: a.serving)
        project_id, _, _ = mias_run(a, service)
        switch_on(a, project_key(project_id, MIA))
        b.start()
        time.sleep(3 * LEASE)  # b waits for the lease
        assert not b.organisations
        a.stop()
        wait_for(lambda: b.serving and bool(b.organisations))
        assert a.organisations == {}
    finally:
        watching.clear()
        watcher.join(5)
    assert both == []


def test_a_coordinator_whose_person_lost_the_right_stops_with_the_reason(
    hosts, service
):
    a, _ = hosts
    a.start()
    wait_for(lambda: a.serving)
    project_id, _, session_id = mias_run(a, service)
    key = project_key(project_id, MIA)
    switch_on(a, key)
    asks(a, service, session_id)
    wait_for(lambda: len(coordinator_launches(service, key)) == 1)
    started = coordinator_launches(service, key)[0]
    a.run_settled()
    org = a.organisations[WORKSPACE]
    live = on_loop(a, org.coordinators.state(key))
    assert live.live

    service.lost[MIA] = "Mia is no longer a member of the workspace"
    wait_for(lambda: org.coordinators.halted(key) is not None)
    wait_for(lambda: not on_loop(a, org.coordinators.state(key)).live)
    state = on_loop(a, org.coordinators.state(key))
    assert not state.live
    assert state.error is not None
    assert "Mia is no longer a member of the workspace" in state.error
    assert live.session_id in service.coordinators.stops
    assert started.place.key == key

    # Nothing wakes it again while the reason stands.
    with pytest.raises(StartRefused, match="no longer a member"):
        on_loop(a, org.coordinators.wake(key, "Something to look at"))
