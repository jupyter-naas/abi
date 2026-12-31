"""The "Needs you" items of the work service on real services (the world of `work_coordinators_test.py`, with a real
notification service as the people's inbox): the work service with a real IAM, the `agent_session` service with the
fake ACP agent and its own items, on the SQLite and the PostgreSQL document adapters.

Mia's run asks her a permission while her coordinator of the project is on: her coordinator holds the wait, and she
has no item. It escalates the wait: one item opens for her, and her answer closes it. Up the chain, her workspace
coordinator holds the wait until the timeout. A request of her coordinator with a step she may not do (a move: she
may not move tasks here) goes to her and to the project's request approvers: Ada approves it, the step runs as Ada's,
and its item closes for both. A wait on a
task with no owner goes to the request approvers. A request that the work service did not take keeps the agent
sessions' one item (after a restart, or an answer past the time); one it took after one it did not gets its item once
the first is answered.
"""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session import (
    AgentSessionPorts as agent_session_ports,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import Answer, EventKind
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.notification.NotificationPorts import (
    NEEDS_YOU,
    Notification,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.runs.domain.models import SessionState
from naas_abi_core.services.work.tests import work_coordinators_test as coordinators
from naas_abi_core.services.work.tests.unswept_host import start_unswept
from naas_abi_core.services.work.tests.work_coordinators_test import (
    ORG,
    WS,
    World,
    _asking,
    wait_for,
)
from naas_abi_core.services.work.WorkPorts import NewProject, NewTask

# The coordinators echo their briefs: only the test's calls act. The people's inbox is a real notification service.
QUIET_WORK_AGENTS = True
NEEDS_YOU_INBOX = True
world = coordinators.world  # the fixture


def _items(world: World, who: str, bucket: str = "needs_you") -> list[Notification]:
    """`who`'s open items (`needs_you`), or every item they had, open or closed (`recent`)."""
    assert world.notifications is not None
    store = world.notifications._store
    return store.list_items(
        IAMService.user_name(world.people[who]),
        bucket,
        newest_first=False,
        limit=100,
        cursor=None,
    ).items


def _project(world: World, name: str = "web") -> Any:
    with world.as_("ada"):
        return world.work.create_project(WS, NewProject(name))


def _switch(world: World, who: str, coordinator: str) -> None:
    with world.as_(who):
        assert world.work.configure_coordinator(coordinator, True).enabled


def _live(world: World, key: Any) -> str:
    """The live session of the coordinator `key`."""
    org = world.on_loop(lambda: world.host.organisation(ORG))
    return wait_for(
        lambda: next(
            (
                sid
                for sid, s in org.coordinators.live_sessions().items()
                if s.key == key and s.thread_id is None
            ),
            None,
        ),
        what=f"the live session of {key}",
    )


def _tool(world: World, who: str, session_id: str, tool: str, **arguments: Any) -> Any:
    with world.as_(who):
        return world.work.agent_operation(session_id, tool, arguments)


def _run_asking(world: World, who: str, project: Any) -> tuple[Any, str, str]:
    """`who`'s task, moved to In progress: its build asks them a permission. The task, the run's session and the
    request's id."""
    with world.as_(who):
        task = world.work.create_task(
            project.id, NewTask("Fix the login", stage="ready")
        )
        world.work.move_task(task.id, "in_progress")
        session = wait_for(
            lambda: next(
                (r.session_id for r in world.work.get_task(task.id).runs), None
            ),
            what="the build's session",
        )
    request = wait_for(
        lambda: next(
            (
                e
                for e in world.agent.store.read_events(session, limit=1000)
                if e.kind == EventKind.PERMISSION
            ),
            None,
        ),
        what="the build's permission request",
    )
    return task, session, request.data["request_id"]


def _held_by(world: World, key: Any) -> None:
    org = world.on_loop(lambda: world.host.organisation(ORG))
    wait_for(
        lambda: org.routing.held().get(key) == 1,
        what=f"the wait to reach {key}",
    )


def _escalate(world: World, session: str, task_id: int) -> None:
    read = _tool(world, "mia", session, "coordinator_session", task=task_id)
    assert read["session_id"]
    escalated = _tool(
        world, "mia", session, "coordinator_escalate", task=task_id, why="It needs Mia."
    )
    assert escalated["waits"] == 1


def _taken(world: World, session: str, requests: tuple[str, ...]) -> None:
    """What the agent sessions recorded with the session's open requests, as each opened: the work service's
    answer (`Session.taken_requests`)."""
    wait_for(
        lambda: world.agent.store.get_session(session).taken_requests == requests,
        what=f"the requests taken: {requests}",
    )


def _taken_reads_ended(world: World) -> None:
    """Waits for the reads the host started when it took a request's wait (`WorkHost._see_taken`). `run_settled` does
    not wait for them: on a slow machine, one can come after what the test does next, and read that."""

    async def ended() -> None:
        reads = [
            call
            for call in world.host._calls
            if getattr(call.get_coro(), "__qualname__", None)
            == WorkHost._see_taken.__qualname__
        ]
        if reads:
            await asyncio.wait(reads)

    world.on_loop(ended)


def _no_work_item(world: World) -> None:
    """A sync of the organisation's items, settled: no wait of it is the work service's item."""

    async def synced() -> list[Any]:
        org = await world.host.organisation(ORG)
        await org.needs_you.sync()
        return [i for i in org.needs_you.items if i.ref.startswith("wait:")]

    assert world.on_loop(synced) == []


def _closed(world: World, who: str, key: str) -> None:
    """`who`'s item of `key` closes. Other items can open meanwhile: the run goes on after an answer, and its next
    wait (its agent ended its turn) is an item of its own."""
    wait_for(
        lambda: all(i.key != key for i in _items(world, who)),
        what=f"{who}'s item {key} to close",
    )
    [had] = [i for i in _items(world, who, "recent") if i.key == key]
    assert not had.is_open


def _answer(world: World, session: str, request_id: str) -> None:
    with world.as_("mia"):
        world.agent.answer(session, request_id, Answer(option_id="allow"))


def test_a_wait_a_coordinator_escalates_is_one_item_that_the_answer_closes(world):
    project = _project(world)
    _asking(world.work)
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    _switch(world, "mia", f"project:{project.id}")
    task, run, request_id = _run_asking(world, "mia", project)
    _held_by(world, key)
    # The agent sessions asked the work service as the request opened: the wait was the work service's.
    _taken(world, run, (request_id,))
    coordinator = _live(world, key)
    assert _items(world, "mia") == []

    _escalate(world, coordinator, task.id)
    [item] = wait_for(lambda: _items(world, "mia"), what="Mia's item")
    assert item.category == NEEDS_YOU and item.source == "engine"
    assert item.key == f"work/{ORG}/wait/1"
    assert item.title == f"Task {task.id} waits on you"
    assert item.body == (
        "web: its agent waits at an open request.\nYour coordinator escalated it to you."
    )
    assert "It needs Mia." not in item.body  # what the coordinator wrote is not in it
    assert item.link == f"/workspace/{WS}/work/tasks/{task.id}"
    with as_service_account("engine"):
        assert item.container == world.h.iam.container(
            "work", "project", str(project.id)
        )
    assert _items(world, "max") == [] and _items(world, "ada") == []

    _answer(world, run, request_id)
    wait_for(lambda: not _items(world, "mia"), what="the item to close")
    # Mia had this one item, never the agent session's own.
    [had] = _items(world, "mia", "recent")
    assert had.key == item.key and not had.is_open


def test_a_wait_whose_answer_s_report_is_lost_closes_at_the_sweep(world):
    """The bus loses the report of Mia's answer, on a session that the host read before: the sweep reads the session
    again, so the wait and its item close with no other report."""
    project = _project(world)
    _asking(world.work)
    key = project_key(project.id, world.people["mia"].id)
    _switch(world, "mia", f"project:{project.id}")
    task, run, request_id = _run_asking(world, "mia", project)
    _held_by(world, key)
    _taken(world, run, (request_id,))
    _escalate(world, _live(world, key), task.id)
    [item] = wait_for(lambda: _items(world, "mia"), what="Mia's item")

    assert world.bus is not None
    world.bus.drop_from_now()
    _taken_reads_ended(world)  # else a late one reads the answer, as a report does
    world.host.run_settled()  # the reports given before are read
    _answer(world, run, request_id)
    wait_for(
        lambda: not world.agent.store.get_session(run).open_requests,
        what="the answer to be recorded",
    )
    world.host.run_settled()
    # No report of the answer reached the host: the waits still read the session as waiting, and the item is open.
    assert world.host._run_seen[run][0] is SessionState.WAITING
    assert [i.key for i in _items(world, "mia")] == [item.key]

    async def sweep() -> None:
        host = world.host
        await host._follow_up(WS, await host.workspace(WS))

    world.on_loop(sweep)
    assert world.host._run_seen[run][0] is not SessionState.WAITING
    _closed(world, "mia", item.key)


def test_a_sweep_s_read_older_than_a_report_never_writes_over_it(world, monkeypatch):
    """A sweep reads Mia's session while it waits at her request, and is slow to end its read: meanwhile she answers,
    and the report of the answer closes the wait and its item. The sweep's read began before that report's: it
    changes nothing, so the wait does not open again on a request that is answered."""
    import threading

    from naas_abi_core.services.work.waits.domain.models import WaitKind

    project = _project(world)
    _asking(world.work)
    key = project_key(project.id, world.people["mia"].id)
    _switch(world, "mia", f"project:{project.id}")
    task, run, request_id = _run_asking(world, "mia", project)
    _held_by(world, key)
    _taken(world, run, (request_id,))
    _escalate(world, _live(world, key), task.id)
    [item] = wait_for(lambda: _items(world, "mia"), what="Mia's item")
    _taken_reads_ended(world)  # else a late one is held in place of the sweep's
    world.host.run_settled()

    # The sweep's read of whether the request was taken (it was: the request is open) ends only once told.
    sessions = world.host._sessions
    original = sessions.taken
    entered, go = threading.Event(), threading.Event()
    held = {"reads": 1}

    async def slow(session_id: str) -> bool:
        found = await original(session_id)
        if session_id == run and held["reads"]:
            held["reads"] -= 1
            entered.set()
            await asyncio.to_thread(go.wait, 20.0)
        return found

    monkeypatch.setattr(sessions, "taken", slow)

    async def sweep() -> None:
        host = world.host
        await host._follow_up(WS, await host.workspace(WS))

    sweeping = threading.Thread(target=world.on_loop, args=(sweep,))
    sweeping.start()
    try:
        assert entered.wait(20.0), "the sweep's read of the waiting session"
        _answer(world, run, request_id)
        _closed(world, "mia", item.key)  # the report of the answer closed the wait
        wait_for(
            lambda: world.host._run_seen[run][0] is not SessionState.WAITING,
            what="the report of the answer",
        )
    finally:
        go.set()
        sweeping.join(30.0)
    assert not sweeping.is_alive()
    world.host.run_settled()

    assert world.host._run_seen[run][0] is not SessionState.WAITING

    async def blocked() -> list[Any]:
        assert world.host._waits is not None
        return [
            w
            for w in world.host._waits.open()
            if w.session_id == run and w.kind is WaitKind.BLOCKED
        ]

    assert world.on_loop(blocked) == []
    assert _items(world, "mia") == []


def _escalated_with_the_agent_sessions_item(
    world: World, project: Any
) -> tuple[Any, str, str, Any]:
    """Mia's run asks her while her coordinator of the project is on, and the work service did not take the request:
    she has the agent sessions' item. Her coordinator holds the wait, then escalates it to her."""
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    _switch(world, "mia", f"project:{project.id}")
    task, run, request_id = _run_asking(world, "mia", project)
    _taken(world, run, ())
    [item] = wait_for(lambda: _items(world, "mia"), what="the agent sessions' item")
    assert item.key == f"agent_session/{run}/{request_id}"
    _held_by(world, key)
    _escalate(world, _live(world, key), task.id)
    return task, run, request_id, item


def test_a_wait_the_work_service_did_not_take_is_never_a_second_item_after_a_restart(
    world,
):
    """The hook said no (here: no work service bound when the request opened, as on an engine with no work lease): the
    agent sessions' item is the one item, also once the coordinator escalated it and after a restart of the host."""
    project = _project(world)
    _asking(world.work)
    world.agent.take_waits_with(None)
    _, run, request_id, item = _escalated_with_the_agent_sessions_item(world, project)
    _no_work_item(world)

    world.host.stop()
    start_unswept(world.host)
    wait_for(lambda: world.host.serving, what="the work lease again")
    _no_work_item(world)
    assert [i.key for i in _items(world, "mia")] == [item.key]

    _answer(world, run, request_id)
    wait_for(lambda: not _items(world, "mia"), what="the item to close")
    assert [i.key for i in _items(world, "mia", "recent")] == [item.key]


def test_an_answer_past_the_time_is_recorded_as_not_taken(world, monkeypatch):
    """The work service did not answer in time (its loop busy): the request is the agent sessions', and stays so
    even though the coordinator holds its wait."""
    monkeypatch.setattr(agent_session_ports, "TAKE_SECONDS", 0.0)
    project = _project(world)
    _asking(world.work)
    _, run, request_id, item = _escalated_with_the_agent_sessions_item(world, project)

    _no_work_item(world)
    assert [i.key for i in _items(world, "mia")] == [item.key]
    _answer(world, run, request_id)
    wait_for(lambda: not _items(world, "mia"), what="the item to close")


def _open_requests(world: World, session: str, count: int) -> list[str]:
    def found() -> list[str] | None:
        ids = list(world.agent.store.get_session(session).open_request_ids)
        return ids if len(ids) == count else None

    return wait_for(found, what=f"{count} open request(s)")


def test_a_request_taken_after_one_that_was_not_gets_its_item_once_the_first_is_answered(
    world, tmp_path
):
    """Mia's run asks her a first permission while her coordinator is off: the agent sessions' item. She switches
    her coordinator on, which then holds the wait, and the run asks a second permission with the first still open:
    the work service takes it, and it has no item of the agent sessions'. She answers the first: its item closes,
    and the session stays waiting on the second, with no change of its state. The host reads again which of its
    requests were taken, so the escalation of the wait gives her one item, the work service's."""
    project = _project(world)
    _asking(world.work, "pair")
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    task, run, first = _run_asking(world, "mia", project)
    _taken(world, run, ())
    [own] = wait_for(lambda: _items(world, "mia"), what="the agent sessions' item")
    assert own.key == f"agent_session/{run}/{first}"

    _switch(world, "mia", f"project:{project.id}")
    _held_by(world, key)
    [state] = [p for p in tmp_path.rglob(run) if p.is_dir()]
    (state / "pair").write_text("")  # the agent asks again
    [_, second] = _open_requests(world, run, 2)
    _taken(world, run, (second,))
    assert [i.key for i in _items(world, "mia")] == [own.key]

    _answer(world, run, first)
    _open_requests(world, run, 1)
    wait_for(lambda: not _items(world, "mia"), what="the first item to close")
    _escalate(world, _live(world, key), task.id)
    [item] = wait_for(lambda: _items(world, "mia"), what="Mia's item")
    assert item.key.startswith(f"work/{ORG}/wait/")
    assert item.body.endswith("Your coordinator escalated it to you.")

    _answer(world, run, second)
    wait_for(lambda: not _items(world, "mia"), what="the item to close")
    assert sorted(i.key for i in _items(world, "mia", "recent")) == sorted(
        [own.key, item.key]
    )


def test_up_the_chain_the_workspace_coordinator_holds_the_wait_until_the_timeout(world):
    project = _project(world)
    _asking(world.work)
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    up = workspace_key(WS, mia)
    _switch(world, "mia", f"project:{project.id}")
    _switch(world, "mia", f"workspace:{WS}")
    task, run, request_id = _run_asking(world, "mia", project)
    _held_by(world, key)
    _taken(world, run, (request_id,))
    _escalate(world, _live(world, key), task.id)
    _held_by(world, up)
    assert _items(world, "mia") == []

    # The wait has been open longer than the timeout: it reaches Mia.
    org = world.on_loop(lambda: world.host.organisation(ORG))
    org.routing._clock = lambda: datetime.now(UTC) + timedelta(minutes=11)

    async def look_again() -> None:
        org.routing._tell()

    world.on_loop(look_again)
    [item] = wait_for(lambda: _items(world, "mia"), what="Mia's item")
    assert item.body == (
        "web: its agent waits at an open request.\nIt waited on your coordinators for too long."
    )

    # The answer closes it. The run goes on, and its next wait (the agent ended its turn) is another wait: with the
    # clock moved on, it reaches Mia too, under a key of its own.
    _answer(world, run, request_id)
    _closed(world, "mia", item.key)


def _admins(world: World, who: str = "ada") -> None:
    """The workspace's admins, as Nexus keeps them: a membership group of the workspace. Its members are the
    project's request approvers: `ada`, or `sue`, added here, of the old Nexus login: calls, and her inbox, name her by
    her Nexus id, and the group by her principal id."""
    iam = world.h.iam
    if who == "sue":
        sue = world.people["sue"] = world.h.nexus_user("user-0123456789ab")
        assert IAMService.user_name(sue) == "user-0123456789ab" != sue.id
        world.h.attach("builtin.admin", sue.id, world.h.register(WS, ORG))
    with as_service_account("engine"):
        workspace = iam.container("nexus", "workspace", WS)
        admins = iam.create_group(
            "ws-1 admins", scope=workspace, membership_of=workspace
        )
        iam.attach_policy("builtin.admin", admins.id, workspace)
        iam.add_group_member(admins.id, world.people[who].id)


@pytest.mark.parametrize("approver", ["ada", "sue"])
def test_a_request_that_needs_an_admin_goes_to_its_person_and_the_approvers(
    world, approver
):
    _admins(world, approver)
    world.h.grant(world.people["mia"].id, statement("Deny", ["work:MoveTask"], ["*"]))
    project = _project(world)
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    _switch(world, "mia", f"project:{project.id}")
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def wake() -> Any:
        return await org.coordinators.wake(key, "Look at the board")

    world.on_loop(wake)
    coordinator = _live(world, key)
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Ship it", stage="ready"))
    asked = _tool(
        world,
        "mia",
        coordinator,
        "coordinator_ask",
        task=task.id,
        steps=["move:scoping"],
        reason="It is ready.",
    )
    request = asked["request"]["id"]

    keyed = f"work/{ORG}/request/{request}"
    for who in ("mia", approver):
        [item] = wait_for(lambda who=who: _items(world, who), what=f"{who}'s item")
        assert item.key == keyed
        assert item.title == f"Request {request} on task {task.id} waits for an answer"
        assert item.body == "web: a coordinator asks to move it to Scoping."
        assert "It is ready." not in item.body
    assert _items(world, "max") == []

    with world.as_(approver):
        settled = world.work.approve_coordinator_request(WS, request)
    by = IAMService.user_name(world.people[approver])
    assert (settled.state, settled.settled_by, settled.ran) == ("approved", by, 1)
    with world.as_(approver):
        assert world.work.get_task(task.id).task.stage == "scoping"
    # The request's item closes for both. The move ran as the approver's: the run it started in Scoping is their session, and its
    # next wait (its agent ended its turn) is an item of theirs, under a key of its own.
    for who in ("mia", approver):
        _closed(world, who, keyed)
    assert not any(i.key == keyed for i in _items(world, "max", "recent"))


@pytest.mark.parametrize("approver", ["ada", "sue"])
def test_a_wait_on_a_task_with_no_owner_goes_to_the_request_approvers(world, approver):
    _admins(world, approver)
    project = _project(world)

    async def nobodys() -> Any:
        work = await world.host.workspace(WS)
        return await work.board.create(project.id, "Nobody's", stage="ready")

    task = world.on_loop(nobodys)
    assert task.owner_id is None
    with world.as_("ada"):
        world.work.move_task(task.id, "in_progress")
        session = wait_for(
            lambda: next(
                (r.session_id for r in world.work.get_task(task.id).runs), None
            ),
            what="the build's session",
        )
        # Its session's own wait is Ada's, who started it. Once the session ended, the wait is the task's own.
        world.agent.close(session)
    org = world.on_loop(lambda: world.host.organisation(ORG))
    wait_for(
        lambda: any(w.kind == "ended" and w.person is None for w in org._open),
        what="the task's own wait",
    )
    # It is on no one: it goes to the project's request approvers.
    try:
        [item] = wait_for(lambda: _items(world, approver), what="the approvers' item")
    except AssertionError:
        raise AssertionError(f"no item; the waits: {org._open}") from None
    assert item.title == f"Task {task.id} waits on you"
    assert item.key.startswith(f"work/{ORG}/wait/")
    assert _items(world, "mia") == [] and _items(world, "max") == []


@pytest.mark.parametrize("approver", ["ada", "sue"])
def test_a_task_its_person_may_not_finish_waits_on_the_administrators_too(
    world, approver
):
    """Mia's task waits in QA, in a project with no repository: Done takes an administrator's approval. The item is
    hers and the administrator's, and not Max's, a Member as she is. The administrator's approval closes it for both."""
    _admins(world, approver)
    project = _project(world)
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Fix it", stage="ready"))
        world.work.move_task(task.id, "in_progress")
        for agent, onward in (("build", "qa"), ("qa", None)):
            session = wait_for(
                lambda agent=agent: next(
                    (
                        r.session_id
                        for r in world.work.get_task(task.id).runs
                        if r.agent == agent
                    ),
                    None,
                ),
                what=f"the session of {agent}",
            )
            if onward is not None:
                world.work.move_task(task.id, onward)
        # The fake agent holds its turn at a word of its brief: once that ends, the task waits for its approval.
        wait_for(lambda: world.agent.cancel(session), what="the end of the turn")
    said = "\nIts person may not land it: it also went to the people who may."

    def landing(who: str) -> list[Notification]:
        return [i for i in _items(world, who) if i.body.endswith(said)]

    for who in ("mia", approver):
        [item] = wait_for(lambda who=who: landing(who), what=f"{who}'s item")
        assert item.title == f"Task {task.id} waits on you"
    assert _items(world, "max") == []

    with world.as_(approver):
        world.work.approve_stage(task.id)
    for who in ("mia", approver):
        _closed(world, who, item.key)
    assert _items(world, "max", "recent") == []


def _held_follow(
    monkeypatch: Any, until: Any, reads: bool = True, then: float = 0.2
) -> None:
    """The host follows a run's session only once `until(session_id)` is true (at most 20 s), and `then` seconds
    after: its start returns late, as on a busy loop, while the session's agent goes on. `reads`: `until` reads the
    store (in a thread); else it is asked on the loop, so the start returns as soon as it is true."""
    import asyncio

    from naas_abi_core.services.work.host import host as host_module

    original = host_module._Followed.start

    async def start(self: Any, spec: Any) -> Any:
        inner = self._sessions

        class Held:
            def __getattr__(self, name: str) -> Any:
                return getattr(inner, name)

            async def start(self, spec: Any) -> Any:
                started = await inner.start(spec)
                for _ in range(2000):
                    if (
                        await asyncio.to_thread(until, started.session_id)
                        if reads
                        else until(started.session_id)
                    ):
                        break
                    await asyncio.sleep(0.01)
                await asyncio.sleep(then)
                return started

        self._sessions = Held()
        try:
            return await original(self, spec)
        finally:
            self._sessions = inner

    monkeypatch.setattr(host_module._Followed, "start", start)


def test_a_request_that_opens_before_the_host_follows_its_session_is_still_its_coordinator_s(
    world, monkeypatch
):
    """The build asks before its start returns to the host: the answer whether the work service takes the wait waits
    for that start, so the wait is the coordinator's and Mia gets no item of the session's own."""
    asked: list[str] = []
    takes = world.host.takes_session_wait

    async def recording(session_id: str, owner: str | None) -> bool:
        asked.append(session_id)
        return await takes(session_id, owner)

    monkeypatch.setattr(world.host, "takes_session_wait", recording)
    # The start returns once the work service was asked: well within the time the answer waits for it.
    _held_follow(
        monkeypatch, lambda session_id: session_id in asked, reads=False, then=0.0
    )
    project = _project(world)
    _asking(world.work)
    key = project_key(project.id, world.people["mia"].id)
    _switch(world, "mia", f"project:{project.id}")
    _task, run, request_id = _run_asking(world, "mia", project)
    _held_by(world, key)
    _taken(world, run, (request_id,))
    assert _items(world, "mia") == []


def test_a_report_that_came_before_the_host_followed_its_session_is_not_lost(
    world, monkeypatch
):
    """The build's request opened, and its report came, before the host followed its session: the host reads the
    session as it follows it, so the wait reaches the coordinator at once, not at the next sweep (300 s)."""
    asked = {"request": False}

    def requested(session_id: str) -> bool:
        asked["request"] = any(
            e.kind == EventKind.PERMISSION
            for e in world.agent.store.read_events(session_id, limit=1000)
        )
        return asked["request"]

    _held_follow(monkeypatch, requested)
    project = _project(world)
    _asking(world.work)
    key = project_key(project.id, world.people["mia"].id)
    _switch(world, "mia", f"project:{project.id}")
    _run_asking(world, "mia", project)
    assert asked["request"]
    _held_by(world, key)


def _loses_run_reports(world: World, monkeypatch: Any) -> None:
    """The bus loses every report of a run's session, not those of the coordinators' sessions."""
    from naas_abi_core.services.work.runs.adapters.secondary import agent_session_runs

    host = world.host

    def lossy(self: Any, topic: str, routing_key: str, payload: bytes) -> None:
        with self._lock:
            subscribers = [cb for t, cb in self._subscribers if t == topic]
        for callback in subscribers:
            if isinstance(
                getattr(callback, "__self__", None),
                agent_session_runs.AgentSessionRunEvents,
            ):
                session_id = agent_session_runs.decode_event(payload).session_id
                if not any(
                    org.knows(session_id) for org in list(host._organisations.values())
                ):
                    continue  # a run's report, lost on its way to the work service
            callback(payload)

    monkeypatch.setattr(coordinators.LocalBus, "publish", lossy)


def test_a_taken_wait_reaches_its_coordinator_when_the_bus_loses_the_request_s_report(
    world, monkeypatch
):
    """The work service took the wait of the build's request: the host reads the session itself until it sees it
    wait, so the coordinator is woken at once although the bus lost every report of the run's session (else: at the
    next sweep, 300 s)."""
    _loses_run_reports(world, monkeypatch)
    project = _project(world)
    _asking(world.work)
    key = project_key(project.id, world.people["mia"].id)
    _switch(world, "mia", f"project:{project.id}")
    _task, run, request_id = _run_asking(world, "mia", project)
    _held_by(world, key)
    _taken(world, run, (request_id,))
    assert _items(world, "mia") == []


def test_the_first_request_of_an_agent_that_comes_back_is_its_coordinator_s(
    world, monkeypatch
):
    """The build stopped at the idle limit and its person answers it: it asks a permission before the host heard that
    it runs again (here the bus loses every report). Its run goes on then, and the wait is the coordinator's."""
    from naas_abi_core.services.work.host import host as host_module

    project = _project(world)
    _asking(world.work)
    key = project_key(project.id, world.people["mia"].id)
    _switch(world, "mia", f"project:{project.id}")
    task, run, request_id = _run_asking(world, "mia", project)
    _held_by(world, key)
    _answer(world, run, request_id)

    def status() -> str:
        with world.as_("mia"):
            return world.work.get_task(task.id).runs[0].status

    def state() -> str:
        return world.agent.store.get_session(run).state.value

    wait_for(lambda: state() == "idle", what="the turn's end")
    runner = world.agent.runner
    limits = runner.settings
    monkeypatch.setattr(
        runner, "settings", dataclasses.replace(limits, idle_stop_seconds=0)
    )
    runner.check_idle()
    monkeypatch.setattr(runner, "settings", limits)
    wait_for(lambda: state() == "stopped" and status() == "exited", what="the end")

    async def swept() -> None:  # the host then follows the ended session no longer
        await world.host._follow_up(WS, await world.host.workspace(WS))

    def forgotten() -> bool:
        with as_service_account("engine"):
            world.on_loop(swept)
        return run not in world.host._following

    # Again when the host's own sweep ran at the same time, with a read from before the end.
    wait_for(forgotten, what="the host to follow it no longer")
    _loses_run_reports(world, monkeypatch)
    # The rule, not the speed of a loaded test machine: past these limits its person gets the wait.
    monkeypatch.setattr(host_module, "FOLLOW_SECONDS", 20.0)
    monkeypatch.setattr(agent_session_ports, "TAKE_SECONDS", 30.0)

    with world.as_("mia"):
        world.agent.prompt(run, "permission")

    wait_for(lambda: status() == "needs_you", what="the run's return, asking")
    [(asked, _kind)] = world.agent.store.get_session(run).open_requests
    _taken(world, run, (asked,))
    _held_by(world, key)


def test_a_short_turn_between_two_reads_of_the_waits_counts_as_work(world, monkeypatch):
    """The waits read the boards some seconds after a change. A turn of Mia's agent that starts and ends before that
    read is in no read: its reports say that it worked, so the quiet time of her coordinator starts again."""
    project = _project(world)
    _asking(world.work)
    _, run, _ = _run_asking(world, "mia", project)
    world.host.run_settled()
    host, waits = world.host, world.host._waits
    assert waits is not None
    spot = (project.id, world.people["mia"].id)
    monkeypatch.setattr(waits, "_after", 60.0)  # no read before the end of the test
    state = SessionState.IDLE

    async def states(session_id: str) -> SessionState:
        return state

    monkeypatch.setattr(host._sessions, "state", states)
    world.on_loop(lambda: host._reported(run))
    before = waits.last_worked_people().get(spot)

    state = SessionState.RUNNING
    world.on_loop(lambda: host._reported(run))
    began = waits.last_worked_people()[spot]
    state = SessionState.IDLE
    world.on_loop(lambda: host._reported(run))
    ended = waits.last_worked_people()[spot]
    world.on_loop(lambda: host._reported(run))  # at rest: no work

    assert before is None or before < began
    assert began < ended == waits.last_worked_people()[spot]
