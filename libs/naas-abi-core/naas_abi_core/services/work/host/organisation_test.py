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
    OrganisationWork,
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
from naas_abi_core.services.work.tests.unswept_host import start_unswept
from naas_abi_core.services.work.WorkPorts import NewProject, NewTask
from naas_abi_core.services.work.WorkService import WorkService

# Long enough for a loaded test machine (CI): a lease that runs out fences a host in the middle of a test. A host
# tries for the lease each LEASE / 6 seconds.
LEASE = 5.0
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


def wait_for(condition: Callable[[], Any], seconds: float = 60.0) -> None:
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
        # person: why they may no longer have a coordinator act for them
        self.lost: dict[str, str] = {}
        # Each host's compositions, by owner: what runs of them is read from their domains.
        self.composed: dict[str, list[OrganisationContext]] = {}


def binding(
    service: Service,
    host_of: Callable[[], WorkHost],
    owner: str = "",
    timings: OrganisationTimings = TIMINGS,
) -> OrganisationBinding:
    async def rights(key: CoordinatorKey) -> str | None:
        return service.lost.get(key.person)

    def api(ctx: OrganisationContext) -> WorkApiDispatcher:
        return WorkApiDispatcher(
            WorkService(host_of()), ctx.organisation, ctx.scope.composed
        )

    def launcher(ctx: OrganisationContext) -> Any:
        service.composed.setdefault(owner, []).append(ctx)
        return service.coordinators

    return OrganisationBinding(
        coordinator_launcher=launcher,
        agent_launcher=lambda ctx: service.masters,
        coordinator_models=lambda ctx: InMemoryCoordinatorModels(),
        master_models=lambda ctx: InMemoryMasterModels(),
        api=api,
        secrets=lambda ctx: InMemoryCoordinatorSecrets(),
        secret_rights=lambda ctx: AllowEverySecretRight(),
        task_sessions=AgentSessionsBinding(service.runs),
        rights=lambda ctx: rights,
        timings=timings,
    )


def new_host(
    document_root,
    object_storage,
    service: Service,
    owner: str,
    timings: OrganisationTimings = TIMINGS,
    **options: Any,
) -> WorkHost:
    store = WorkStore(document_root.for_namespace(NAMESPACE), OutboxChangeEvents())
    host: WorkHost | None = None
    host = WorkHost(
        store,
        object_storage,
        sessions=service.runs,
        owner=owner,
        lease_seconds=LEASE,
        organisations=binding(service, lambda: host, owner, timings),  # type: ignore[arg-type,return-value]
        **options,
    )
    return host


@pytest.fixture
def service() -> Service:
    return Service()


# Host b checks the rights each hour: only its adoption checks them.
SLOW_RIGHTS = OrganisationTimings(
    coordinators_every=0.2,
    requests_every=0.2,
    proposals_every=0.2,
    masters_every=0.2,
    expire_every=0.2,
    rights_every=3600.0,
)


@pytest.fixture
def hosts(
    document_root, object_storage, service
) -> Iterator[tuple[WorkHost, WorkHost]]:
    made = [
        new_host(document_root, object_storage, service, "a"),
        new_host(document_root, object_storage, service, "b", SLOW_RIGHTS),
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
    start_unswept(a)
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
    start_unswept(a)
    wait_for(lambda: a.serving)
    project_id, _, session_id = mias_run(a, service)
    key = project_key(project_id, MIA)
    switch_on(a, key)
    asks(a, service, session_id)
    wait_for(lambda: held(a).get(key) == 1)
    wait_for(lambda: len(coordinator_launches(service, key)) == 1)
    a.run_settled()
    briefs = list(service.coordinators.briefs)

    start_unswept(b)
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
    start_unswept(a)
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


def running(service: Service, owner: str) -> bool:
    """Whether a composition of the host runs now: its coordinators' loop, which only its close ends (after the loop
    task ended)."""
    return any(
        ctx.coordinators is not None and ctx.coordinators._loop is not None
        for ctx in list(service.composed.get(owner, ()))
    )


def test_in_a_handover_two_hosts_never_run_the_coordinators_at_once(hosts, service):
    a, b = hosts
    both: list[float] = []
    seen = {"a": False, "b": False}
    watching = threading.Event()
    watching.set()

    def watch() -> None:
        while watching.is_set():
            in_a, in_b = running(service, "a"), running(service, "b")
            seen["a"] |= in_a
            seen["b"] |= in_b
            if in_a and in_b:
                both.append(time.monotonic())
            time.sleep(0.002)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        start_unswept(a)
        wait_for(lambda: a.serving)
        project_id, _, _ = mias_run(a, service)
        switch_on(a, project_key(project_id, MIA))
        wait_for(lambda: running(service, "a"))
        start_unswept(b)
        time.sleep(LEASE / 2)  # b tries for the lease, held by a, three times
        assert not running(service, "b")
        a.stop()
        assert not running(service, "a")  # stopped before its lease went
        wait_for(lambda: b.serving and running(service, "b"))
    finally:
        watching.clear()
        watcher.join(5)
    assert seen == {"a": True, "b": True}
    assert both == []


def test_a_coordinator_whose_person_lost_the_right_stops_with_the_reason(
    hosts, service
):
    a, _ = hosts
    start_unswept(a)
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
    # Its state gives the reason once its agent stopped: a moment after it is no longer live.
    wait_for(lambda: on_loop(a, org.coordinators.state(key)).error is not None)
    state = on_loop(a, org.coordinators.state(key))
    assert not state.live
    assert state.error is not None
    assert "Mia is no longer a member of the workspace" in state.error
    assert live.session_id in service.coordinators.stops
    assert started.place.key == key

    # Nothing wakes it again while the reason stands.
    with pytest.raises(StartRefused, match="no longer a member"):
        on_loop(a, org.coordinators.wake(key, "Something to look at"))


def test_a_halted_coordinator_stays_halted_after_a_restart(hosts, service):
    a, b = hosts
    start_unswept(a)
    wait_for(lambda: a.serving)
    project_id, _, session_id = mias_run(a, service)
    key = project_key(project_id, MIA)
    switch_on(a, key)
    asks(a, service, session_id)
    wait_for(lambda: len(coordinator_launches(service, key)) == 1)
    a.run_settled()
    service.lost[MIA] = "Mia is no longer a member of the workspace"
    wait_for(lambda: a.organisations[WORKSPACE].coordinators.halted(key) is not None)
    a.run_settled()

    # b checks the rights each hour: its adoption alone keeps it halted, and what woke it (kept) starts nothing.
    start_unswept(b)
    a.stop()
    wait_for(lambda: b.serving)
    org = b.organisations[WORKSPACE]
    assert org.coordinators.halted(key) is not None
    time.sleep(1.0)  # many looks of b's coordinators
    b.run_settled()
    assert len(coordinator_launches(service, key)) == 1
    state = on_loop(b, org.coordinators.state(key))
    assert not state.live
    assert state.error is not None and "no longer a member" in state.error


def test_an_organisation_whose_start_fails_neither_stops_the_host_nor_stays_unstarted(
    document_root, object_storage, service, monkeypatch
):
    start = OrganisationWork.start
    failures = [RuntimeError("the requests' store does not answer")]

    async def failing_once(self: OrganisationWork) -> None:
        if failures:
            raise failures.pop()
        await start(self)

    monkeypatch.setattr(OrganisationWork, "start", failing_once)
    a = new_host(document_root, object_storage, service, "a", sweep_seconds=0.3)
    try:
        a.start()
        wait_for(lambda: a.serving)
        mias_run(a, service)  # composes the organisation: its start fails once
        # The host serves, and a later sweep starts it.
        org = a.organisations[WORKSPACE]
        wait_for(lambda: org.started)
        assert failures == []
        assert org.coordinators._loop is not None
    finally:
        a.stop()


def test_an_organisation_whose_composition_fails_is_composed_at_a_later_sweep(
    document_root, object_storage, service, monkeypatch
):
    adopt = OrganisationWork.adopt
    failures = [RuntimeError("the coordinators' store does not answer")]

    async def failing_once(self: OrganisationWork) -> None:
        if failures:
            raise failures.pop()
        await adopt(self)

    monkeypatch.setattr(OrganisationWork, "adopt", failing_once)
    a = new_host(document_root, object_storage, service, "a", sweep_seconds=0.3)
    try:
        a.start()
        wait_for(lambda: a.serving)
        mias_run(a, service)  # composes the organisation: its adoption fails once
        # No call of `organisation()` composes it: a later sweep does, and starts it.
        wait_for(lambda: WORKSPACE in a.organisations)
        org = a.organisations[WORKSPACE]
        wait_for(lambda: org.started)
        assert failures == []
    finally:
        a.stop()


def test_a_run_session_the_waits_cannot_read_still_reaches_its_run(hosts, service):
    a, _ = hosts
    start_unswept(a)
    wait_for(lambda: a.serving)
    _, _, session_id = mias_run(a, service)
    reports: list[str] = []

    async def unreadable(session_id: str, task_id: int) -> None:
        raise RuntimeError("the task does not read")

    work = a._workspaces[WORKSPACE]
    report = work.runs.report

    async def reported(task: int, session: str) -> Any:
        reports.append(session)
        return await report(task, session)

    a._read_run = unreadable  # type: ignore[method-assign]
    work.runs.report = reported  # type: ignore[method-assign]
    asks(a, service, session_id)
    wait_for(lambda: session_id in reports)
