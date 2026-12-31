"""The work agents' tools in the work service, on real services (the world of `work_coordinators_test.py`): the work
service with a real IAM, the `agent_session` service with the fake ACP agent, on the SQLite and the PostgreSQL document
adapters.

Mia's project coordinator gets the `coordinator_*` tools for its own agent session, called as Mia (its session's
owner): each call runs as its account on her behalf. Max gets no tool for her session, and his own coordinator refuses
her task. A thread's agent gets a thread's tools, and Mia's own Master the `master_*` tools. A run's session gets none.
IAM checks the caller's own right on the agent first, with the call's context, in process and over NATS: a narrowed
call of Mia's, a module's delegation for her or a work agent's own account gets no tool.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.nats_auth import AGENT_AUDIENCE, RenewingTokenSource
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.agent_session.AgentSessionPorts import Answer
from naas_abi_core.services.agent_session.McpKeyPorts import (
    WORK_ACTIONS,
    work_resources,
)
from naas_abi_core.services.iam import agent_accounts
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.iam.tests.iam_harness import workspace as workspace_scope
from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.adapters.secondary.WorkSecondaryAdapterNATSClient import (
    WorkSecondaryAdapterNATSClient,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.board_task_agents import (
    BoardTaskAgents,
)
from naas_abi_core.services.work.coordinators.domain import ops
from naas_abi_core.services.work.coordinators.domain.models import (
    organisation_key,
    project_key,
)
from naas_abi_core.services.work.host.agent_tools import NOT_ONE, tools_of
from naas_abi_core.services.work.master.domain.models import MasterSettings
from naas_abi_core.services.work.runs.domain.agent_tools import (
    COORDINATOR,
    MASTER,
    group_tools,
)
from naas_abi_core.services.work.tests import work_coordinators_test as coordinators
from naas_abi_core.services.work.tests.nats_support import Served
from naas_abi_core.services.work.tests.work_coordinators_test import (
    ORG,
    WS,
    World,
    _asking,
    _coordinator_sessions,
    _switch_on,
    wait_for,
)
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    WorkInvalid,
    WorkNotFound,
)

# The coordinators and the Masters echo their briefs: only the test's calls act.
QUIET_WORK_AGENTS = True
world = coordinators.world  # the fixture
COORDINATOR_TOOLS = {t.name for t in group_tools(COORDINATOR)}
THREAD_ONLY = {"coordinator_follow", "coordinator_unfollow", "coordinator_wrap_up"}


def _coordinator(
    world: World, who: str = "mia", project: Any = None
) -> tuple[Any, Any, str]:
    """`who`'s coordinator of `project` (a new one by default), switched on and woken: the project, its key and its
    live session."""
    if project is None:
        with world.as_("ada"):
            project = world.work.create_project(WS, NewProject(f"web-{who}"))
    person = world.people[who].id
    key = project_key(project.id, person)
    _switch_on(world, key, who)
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def wake() -> Any:
        return await org.coordinators.wake(key, "Look at the board")

    world.on_loop(wake)
    session = wait_for(
        lambda: next(
            (
                sid
                for sid, s in org.coordinators.live_sessions().items()
                if s.key == key and s.thread_id is None
            ),
            None,
        ),
        what="the coordinator's live session",
    )
    return project, key, session


def _tool(world: World, who: str, session_id: str, tool: str, **arguments: Any) -> Any:
    with world.as_(who):
        return world.work.agent_operation(session_id, tool, arguments)


def _called(world: World, tool: str) -> list[dict[str, Any]]:
    return [
        attrs
        for _, action, attrs in world.history.records
        if action == "agent_tool_called" and attrs.get("tool") == tool
    ]


def test_a_coordinator_gets_its_tools_and_calls_them_as_its_account(world):
    project, _key, session = _coordinator(world)
    with world.as_("mia"):
        tools = set(world.work.agent_tools(session))
    assert tools == COORDINATOR_TOOLS - THREAD_ONLY

    with world.as_("mia"):
        task = world.work.create_task(
            project.id, NewTask("Fix the login", stage="ready")
        )
    status = _tool(world, "mia", session, "coordinator_status")
    assert task.id in {t["id"] for t in status["tasks"]}
    shown = _tool(world, "mia", session, "coordinator_show", task=task.id)
    assert shown["task"]["task"]["id"] == task.id

    noted = _tool(
        world,
        "mia",
        session,
        "coordinator_note",
        task=task.id,
        text="Checked the logs.",
    )
    assert noted["done"].startswith(f"Noted on #{task.id}")
    with world.as_("mia"):
        notes = world.work.get_task(task.id).notes
    assert any("Checked the logs." in n.body for n in notes)
    # The write is recorded with its account and its person; the reads are not.
    [recorded] = _called(world, "coordinator_note")
    account = agent_accounts.coordinator_account_name(
        ORG, world.people["mia"].id, f"project:{project.id}"
    )
    assert recorded["person"] == world.people["mia"].id
    assert account in (recorded["account"], recorded["account_id"]) or recorded[
        "account_id"
    ].startswith("sa_")
    assert recorded["session_id"] == session
    assert _called(world, "coordinator_status") == []
    # Its audit event: the tool's name and the session, never its text; none for a read.
    calls = [e for e in world.audit if getattr(e, "operation", None) == "call_tool"]
    assert [(e.user, e.tool, e.session_id) for e in calls] == [
        (world.people["mia"].id, "coordinator_note", session)
    ]
    # The note itself, as the coordinator's write for its person.
    [note] = [
        e for e in world.audit if getattr(e, "operation", None) == "coordinator_note"
    ]
    assert (note.user, note.task_id) == (world.people["mia"].id, str(task.id))
    assert "Checked the logs" not in repr(world.audit)


def test_a_coordinator_escalates_the_wait_it_holds(world):
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    _asking(world.work)
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    _switch_on(world, key, "mia")
    with world.as_("mia"):
        task = world.work.create_task(
            project.id, NewTask("Fix the login", stage="ready")
        )
        world.work.move_task(task.id, "in_progress")
    org = world.on_loop(lambda: world.host.organisation(ORG))
    wait_for(
        lambda: org.routing.held().get(key) == 1, what="the wait at Mia's coordinator"
    )
    session = wait_for(
        lambda: _coordinator_sessions(world, project.id),
        what="the coordinator's session",
    )[0].id
    wait_for(
        lambda: world.on_loop(lambda: org.coordinators.state(key)).live, what="live"
    )

    read = _tool(world, "mia", session, "coordinator_session", task=task.id)
    assert read["session_id"] and "Read the agent session" in read["entry"]["text"]
    escalated = _tool(
        world, "mia", session, "coordinator_escalate", task=task.id, why="It needs Mia."
    )
    assert escalated["waits"] == 1
    assert org.routing.held().get(key) is None
    assert _called(world, "coordinator_escalate")


def test_a_coordinator_answers_only_the_request_it_read(world, tmp_path):
    """The coordinator reads the run's request A, by its id. Mia answers A herself, and the agent asks B: the
    coordinator's answer to A is refused, and B stays open for an answer that names it."""
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    _asking(world.work, "pair")
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    _switch_on(world, key, "mia")
    with world.as_("mia"):
        task = world.work.create_task(
            project.id, NewTask("Fix the login", stage="ready")
        )
        world.work.move_task(task.id, "in_progress")
        run = wait_for(
            lambda: next(
                (r.session_id for r in world.work.get_task(task.id).runs), None
            ),
            what="the build's session",
        )

    def open_requests(count: int) -> list[str]:
        def found() -> list[str] | None:
            ids = list(world.agent.store.get_session(run).open_request_ids)
            return ids if len(ids) == count else None

        return wait_for(found, what=f"{count} open request(s)")

    [first] = open_requests(1)
    org = world.on_loop(lambda: world.host.organisation(ORG))
    wait_for(
        lambda: org.routing.held().get(key) == 1, what="the wait at Mia's coordinator"
    )
    session = wait_for(
        lambda: _coordinator_sessions(world, project.id),
        what="the coordinator's session",
    )[0].id
    wait_for(
        lambda: world.on_loop(lambda: org.coordinators.state(key)).live, what="live"
    )
    read = _tool(world, "mia", session, "coordinator_session", task=task.id)
    assert f"request {first}" in read["text"]

    [state] = [p for p in tmp_path.rglob(run) if p.is_dir()]
    (state / "pair").write_text("")  # the agent asks again
    [_, second] = open_requests(2)
    with world.as_("mia"):
        world.agent.answer(run, first, Answer(option_id="allow"))
    assert open_requests(1) == [second]

    with pytest.raises(WorkInvalid, match=f"Request {first} is not open any more"):
        _tool(
            world,
            "mia",
            session,
            "coordinator_answer",
            task=task.id,
            request=first,
            answer="1",
        )
    assert open_requests(1) == [second]
    with pytest.raises(WorkInvalid, match="Missing: request"):
        _tool(world, "mia", session, "coordinator_answer", task=task.id, answer="1")

    answered = _tool(
        world,
        "mia",
        session,
        "coordinator_answer",
        task=task.id,
        request=second,
        answer="1",
    )
    assert answered["done"].startswith(f"Answered request {second} of #{task.id}'s")
    wait_for(
        lambda: not world.agent.store.get_session(run).open_request_ids,
        what="the second request to close",
    )


@pytest.mark.parametrize("when", ["before the check", "during the check"])
def test_a_check_never_suspends_the_account_of_a_coordinator_switched_on_again(
    world, monkeypatch, when
):
    """IAM fails at Mia's switch-off, so the account waits to be suspended. She switches her coordinator on again,
    before the next check of the rights or while it is on that account: the account stays active, and her coordinator
    works."""
    project, key, _session = _coordinator(world)
    account = agent_accounts.coordinator_account_name(
        ORG, world.people["mia"].id, f"project:{project.id}"
    )
    org = world.on_loop(lambda: world.host.organisation(ORG))
    switch_off = org.accounts.switch_off

    def failing(name: str) -> Any:
        raise RuntimeError("IAM is away")

    def status() -> str:
        with as_service_account("engine"):
            return world.h.iam.find_service_account(account).status

    async def switch(on: bool) -> Any:
        reach = [world.h.iam.container("work", "project", str(project.id))]
        return await org.switch(key, on, by=key.person, reach=reach)

    monkeypatch.setattr(org.accounts, "switch_off", failing)
    world.on_loop(lambda: switch(False), "mia")
    monkeypatch.setattr(org.accounts, "switch_off", switch_off)

    if when == "before the check":
        world.on_loop(lambda: switch(True), "mia")
        world.on_loop(org.check_rights)
    else:
        suspending, go_on = threading.Event(), threading.Event()

        def slow(name: str) -> Any:
            suspending.set()
            assert go_on.wait(10)
            return switch_off(name)

        monkeypatch.setattr(org.accounts, "switch_off", slow)
        check = threading.Thread(target=lambda: world.on_loop(org.check_rights))
        on = threading.Thread(target=lambda: world.on_loop(lambda: switch(True), "mia"))
        check.start()
        assert suspending.wait(10)
        on.start()
        time.sleep(0.2)  # her switch-on waits for the suspension under way
        go_on.set()
        check.join(20)
        on.join(20)

    assert status() == "active"
    world.on_loop(org.check_rights)
    assert status() == "active"
    assert org.coordinators.halted(key) is None


def test_an_account_a_switch_off_did_not_suspend_is_suspended_at_the_next_check(
    world, monkeypatch, caplog
):
    """IAM fails at Mia's switch-off: the failure is logged, the account stays active (its revoked consent already
    stops its delegations), and the next check of the rights suspends it."""
    project, key, _session = _coordinator(world)
    account = agent_accounts.coordinator_account_name(
        ORG, world.people["mia"].id, f"project:{project.id}"
    )
    org = world.on_loop(lambda: world.host.organisation(ORG))
    assert org.accounts is not None
    switch_off = org.accounts.switch_off

    def failing(name: str) -> Any:
        raise RuntimeError("IAM is away")

    def status() -> str:
        with as_service_account("engine"):
            return world.h.iam.find_service_account(account).status

    monkeypatch.setattr(org.accounts, "switch_off", failing)

    async def off() -> Any:
        return await org.switch(key, False, by=key.person)

    with caplog.at_level("WARNING"):
        world.on_loop(off)
    assert any("was not suspended" in r.getMessage() for r in caplog.records)
    assert status() == "active"

    monkeypatch.setattr(org.accounts, "switch_off", switch_off)

    async def check() -> None:
        await org.check_rights()

    world.on_loop(check)
    assert status() == "suspended"


def test_an_organisation_coordinator_stops_once_its_person_has_no_role_left_in_the_organisation(
    world,
):
    """IAM's personal grant reaches a person's organisation coordinator anywhere: the check of the rights stops it once
    its person has no role left in the organisation (here, the projects of her workspace hidden from her)."""
    mia = world.people["mia"].id
    key = organisation_key(ORG, mia)
    org_container = world.h.iam.container("nexus", "organization", ORG)
    assert org_container is not None
    _switch_on(world, key, "mia", reach=[org_container])
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def check() -> None:
        await org.check_rights()

    world.on_loop(check)
    assert org.coordinators.halted(key) is None
    world.h.grant(mia, statement("Deny", ["work:ListProjects"], ["*"]))
    world.on_loop(check)
    assert org.coordinators.halted(key) is not None


def test_a_master_stops_once_its_person_has_no_role_left_in_the_organisation(world):
    """A person's own Master is theirs while they have a role in the organisation: the check of the rights ends a live
    one once its person has none left (here, the projects of her workspace hidden from her)."""
    mia = world.people["mia"].id
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("home"))
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def start() -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    async def check() -> None:
        await org.check_rights()

    def live() -> bool:
        return world.on_loop(lambda: org.master_agent.state(mia)).live

    world.on_loop(start, "mia")
    wait_for(live, what="Mia's Master")
    world.on_loop(check)
    assert live()
    session_id = world.on_loop(lambda: org.master_agent.state(mia)).session_id
    world.h.grant(mia, statement("Deny", ["work:ListProjects"], ["*"]))
    world.on_loop(check)
    assert not live()
    # Its agent session closes too, not only the record: its agent and its sandbox stop, and it never resumes.
    with as_service_account("engine"):
        assert world.agent.get(session_id).state.value == "closed"


def test_a_master_ended_is_neither_read_nor_closed_again_and_a_new_start_is_checked(
    world, monkeypatch
):
    """Once a Master of a person who left has ended, the next checks neither read its person's role for it nor close
    it again. A new start of it (a new session) is checked again."""
    mia = world.people["mia"].id
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("home"))
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def start() -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    async def check() -> None:
        await org.check_rights()

    def live() -> bool:
        return world.on_loop(lambda: org.master_agent.state(mia)).live

    ends: list[Any] = []
    reads: list[str] = []
    end, role_gone = org.master_agent.end, org._role_gone

    async def counted_end(key: Any) -> bool:
        ends.append(key)
        return await end(key)

    async def counted_role_gone(person: str) -> str | None:
        reads.append(person)
        return await role_gone(person)

    gone = {"on": False}
    member = org.member

    def role(person: str, workspace: str | None) -> bool:
        return not gone["on"] and member(person, workspace)

    monkeypatch.setattr(org.master_agent, "end", counted_end)
    monkeypatch.setattr(org, "_role_gone", counted_role_gone)
    monkeypatch.setattr(org, "member", role)
    world.on_loop(start, "mia")
    wait_for(live, what="Mia's Master")
    first = world.on_loop(lambda: org.master_agent.state(mia)).session_id
    gone["on"] = True
    for _ in range(3):
        world.on_loop(check)
    assert not live()
    assert (len(ends), reads.count(mia)) == (1, 1)
    with as_service_account("engine"):
        assert world.agent.get(first).state.value == "closed"

    gone["on"] = False  # she has a role again, and starts a new Master
    world.on_loop(start, "mia")
    wait_for(live, what="Mia's new Master")
    second = world.on_loop(lambda: org.master_agent.state(mia)).session_id
    assert second != first
    gone["on"] = True
    world.on_loop(check)
    assert not live()
    assert len(ends) == 2
    with as_service_account("engine"):
        assert world.agent.get(second).state.value == "closed"


def test_a_master_whose_account_may_no_longer_act_is_closed_by_the_work_service(
    world, monkeypatch
):
    """The account of a person who left may no longer act for them (its delegation is refused): the work service's own
    account closes the Master's session (`CloseSession` for the owner, on a work project's sessions only)."""
    mia = world.people["mia"].id
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("home"))
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def start() -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    def state() -> Any:
        return world.on_loop(lambda: org.master_agent.state(mia))

    world.on_loop(start, "mia")
    wait_for(lambda: state().live, what="Mia's Master")
    session_id = state().session_id
    acting = org.master_agent._launcher._acting

    async def refused(*args: Any, **kwargs: Any) -> Any:
        raise PermissionDeniedError("work:ActAs", "mia", message="Mia left")

    monkeypatch.setattr(acting, "master", refused)
    world.h.grant(mia, statement("Deny", ["work:ListProjects"], ["*"]))

    async def check() -> None:
        await org.check_rights()

    world.on_loop(check)
    assert not state().live
    with as_service_account("engine"):
        assert world.agent.get(session_id).state.value == "closed"


def test_a_master_stopped_before_its_person_left_has_its_open_session_closed(world):
    """A Master its person stopped waits idle for a resume: once they have no role left, its session closes too."""
    mia = world.people["mia"].id
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("home"))
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def start() -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    async def check() -> None:
        await org.check_rights()

    def state() -> Any:
        return world.on_loop(lambda: org.master_agent.state(mia))

    world.on_loop(start, "mia")
    wait_for(lambda: state().live, what="Mia's Master")
    session_id = state().session_id
    world.on_loop(lambda: org.master_agent.stop(mia), "mia")
    with as_service_account("engine"):
        assert (
            world.agent.get(session_id).state.value != "closed"
        )  # it waits for a resume
    world.h.grant(mia, statement("Deny", ["work:ListProjects"], ["*"]))
    world.on_loop(check)
    with as_service_account("engine"):
        assert world.agent.get(session_id).state.value == "closed"


def test_a_master_the_service_stopped_when_idle_is_closed_once_its_person_left(world):
    """The agent session service stops an idle agent (`stopped`): the work service reads that as ended, but the session
    keeps its sandbox for a resume. Once its person has no role left, it closes too, so that its sandbox goes."""
    mia = world.people["mia"].id
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("home"))
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def start() -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    async def check() -> None:
        await org.check_rights()

    def agent_state() -> str:
        with as_service_account("engine"):
            return world.agent.get(session_id).state.value

    world.on_loop(start, "mia")
    wait_for(
        lambda: world.on_loop(lambda: org.master_agent.state(mia)).live,
        what="Mia's Master",
    )
    session_id = world.on_loop(lambda: org.master_agent.state(mia)).session_id
    wait_for(lambda: agent_state() == "idle", what="Mia's Master idle")
    runner = world.agent.runner
    runner.settings = dataclasses.replace(runner.settings, idle_stop_seconds=0)
    runner._call(runner._stop_idle())
    wait_for(lambda: agent_state() == "stopped", what="the idle stop")
    world.h.grant(mia, statement("Deny", ["work:ListProjects"], ["*"]))
    world.on_loop(check)
    assert agent_state() == "closed"


def _remove_from_workspace(world: World, who: str) -> None:
    """As a workspace admin removes a member: their role there is detached. No Deny, no stand-in: their agents'
    accounts stay and can still be minted, but those accounts may no longer read their sessions."""
    with world.as_("ada"):
        assert world.h.iam.detach_policy(
            "builtin.member", world.people[who].id, workspace_scope(WS, ORG)
        )


def _agent_state(world: World, session_id: str) -> str:
    with as_service_account("engine"):
        return world.agent.get(session_id).state.value


def test_a_master_of_a_person_removed_from_the_workspace_is_closed_once(
    world, monkeypatch
):
    """Mia is removed from her only workspace: her live Master's agent session closes (its sandbox goes) at the next
    check, though her Master's account may no longer read it (the work service closes it). Later checks do not close
    it again."""
    mia = world.people["mia"].id
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("home"))
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def start() -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    async def check() -> None:
        await org.check_rights()

    ends: list[bool] = []
    end = org.master_agent.end

    async def counted_end(key: Any) -> bool:
        ends.append(await end(key))
        return ends[-1]

    monkeypatch.setattr(org.master_agent, "end", counted_end)
    world.on_loop(start, "mia")
    wait_for(
        lambda: world.on_loop(lambda: org.master_agent.state(mia)).live,
        what="Mia's Master",
    )
    session_id = world.on_loop(lambda: org.master_agent.state(mia)).session_id
    _remove_from_workspace(world, "mia")
    world.on_loop(check)
    assert _agent_state(world, session_id) == "closed"
    assert ends == [True]
    world.on_loop(check)
    assert ends == [True]


def test_a_master_stopped_when_idle_of_a_person_removed_from_the_workspace_is_closed(
    world,
):
    """The service stopped Mia's idle Master (its sandbox kept for a resume); then she is removed from her only
    workspace: the next check closes its session."""
    mia = world.people["mia"].id
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("home"))
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def start() -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    async def check() -> None:
        await org.check_rights()

    world.on_loop(start, "mia")
    wait_for(
        lambda: world.on_loop(lambda: org.master_agent.state(mia)).live,
        what="Mia's Master",
    )
    session_id = world.on_loop(lambda: org.master_agent.state(mia)).session_id
    wait_for(lambda: _agent_state(world, session_id) == "idle", what="idle")
    runner = world.agent.runner
    runner.settings = dataclasses.replace(runner.settings, idle_stop_seconds=0)
    runner._call(runner._stop_idle())
    wait_for(lambda: _agent_state(world, session_id) == "stopped", what="the idle stop")
    _remove_from_workspace(world, "mia")
    world.on_loop(check)
    assert _agent_state(world, session_id) == "closed"


def test_a_coordinator_of_a_person_removed_from_the_workspace_has_its_session_closed(
    world,
):
    """Mia is removed from her only workspace: her coordinator halts, and its agent session closes too (its sandbox
    goes), though its account may no longer read it. Its saved session is dropped: a later start is a fresh one."""
    _project, key, session_id = _coordinator(world)
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def check() -> None:
        await org.check_rights()

    _remove_from_workspace(world, "mia")
    world.on_loop(check)
    assert org.coordinators.halted(key) is not None
    assert _agent_state(world, session_id) == "closed"
    assert not [s for s in org.coordinators.saved() if s.key == key and s.session_id]
    closes = [
        attrs
        for _, action, attrs in world.history.records
        if action == "coordinator_closed"
    ]
    assert [(c["coordinator"], c["session_id"]) for c in closes] == [
        (str(key), session_id)
    ]
    world.on_loop(check)  # nothing left to close
    assert (
        len([a for _, a, _ in world.history.records if a == "coordinator_closed"]) == 1
    )


def test_the_threads_of_a_person_who_left_are_recorded_as_closed(world, monkeypatch):
    """Mia leaves: her coordinator's threads end with it, and their records say so. Those of a person who left before
    the records said it are repaired at the next check, with no session left to close."""
    _project, key, session = _coordinator(world)
    org = world.on_loop(lambda: world.host.organisation(ORG))
    opened = [
        _tool(
            world,
            "mia",
            session,
            "coordinator_thread_open",
            title=title,
            text="Look.",
        )["thread"]["id"]
        for title in ("One", "Two")
    ]

    async def check() -> None:
        await org.check_rights()

    async def records() -> dict[int, str]:
        return {i: (await org.threads.get(i)).status.value for i in opened}

    async def nothing(key: Any) -> int:
        return 0

    world.on_loop(check)
    assert set(world.on_loop(records).values()) == {"open"}
    _remove_from_workspace(world, "mia")
    with monkeypatch.context() as before:  # as the service was
        before.setattr(org.threads, "person_gone", nothing)
        world.on_loop(check)
    assert not [s for s in org.coordinators.saved() if s.key == key and s.session_id]
    assert "closed" not in world.on_loop(records).values()
    world.on_loop(check)
    assert set(world.on_loop(records).values()) == {"closed"}


def test_a_coordinator_switched_off_keeps_its_session_while_its_person_has_a_role(
    world,
):
    """A switch-off of a person who keeps a role only stops their coordinator: its session stays, and a check of the
    rights closes nothing."""
    _project, key, session_id = _coordinator(world)
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def check() -> None:
        await org.check_rights()

    _switch_off(world, key)
    world.on_loop(check)
    assert _agent_state(world, session_id) != "closed"
    assert [s for s in org.coordinators.saved() if s.key == key and s.session_id]


def _switch_off(world: World, key: Any) -> None:
    """Its person switches their coordinator off, in their own call."""

    async def switch() -> Any:
        org = await world.host.organisation(ORG)
        return await org.switch(key, False, by=key.person)

    world.on_loop(switch, "mia")


def _idle_stop(
    world: World, session_id: str, until: Callable[[], bool] = lambda: True
) -> None:
    """The agent session service stops the idle agent (`stopped`): its sandbox stays for a resume. Until `until` holds
    too: a coordinator with a reason waiting sends it, and that prompt resumes its session; the next sweep stops it."""
    runner = world.agent.runner
    runner.settings = dataclasses.replace(runner.settings, idle_stop_seconds=0)

    def stopped() -> bool:
        # Its agent may take a turn between two looks (its coordinator's brief): the service's next sweep stops it.
        if _agent_state(world, session_id) == "idle":
            runner._call(runner._stop_idle())
        return _agent_state(world, session_id) == "stopped" and until()

    wait_for(stopped, what="the idle stop")


def _tools(world: World, session_id: str, who: str = "mia") -> list[str]:
    return tools_of(world.host.organisations.values(), session_id, world.people[who].id)


def test_a_master_resumed_from_outside_after_an_idle_stop_gets_its_work_tools(world):
    """Mia's Master stopped when idle; she then prompts its session on the agent sessions page: the service resumes
    it, and it is her Master again, with its work tools, without a Start."""
    mia = world.people["mia"].id
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("home"))
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def start() -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    def live() -> bool:
        return world.on_loop(lambda: org.master_agent.state(mia)).live

    world.on_loop(start, "mia")
    wait_for(live, what="Mia's Master")
    session_id = world.on_loop(lambda: org.master_agent.state(mia)).session_id
    assert any(name.startswith("master_") for name in _tools(world, session_id))
    _idle_stop(world, session_id, until=lambda: not live())
    assert _tools(world, session_id) == []
    with world.as_("mia"):
        world.agent.prompt(session_id, "Read the board")
    wait_for(live, what="the Master live again")
    assert world.on_loop(lambda: org.master_agent.state(mia)).session_id == session_id
    assert any(name.startswith("master_") for name in _tools(world, session_id))


def test_new_closes_the_earlier_conversation_of_a_master(world):
    """Mia stops her Master (its session waits for a resume), then asks for a new one: the earlier session closes, so
    its sandbox goes, and the new one runs."""
    mia = world.people["mia"].id
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("home"))
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def start() -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    def state() -> Any:
        return world.on_loop(lambda: org.master_agent.state(mia))

    world.on_loop(start, "mia")
    wait_for(lambda: state().live, what="Mia's Master")
    first = state().session_id
    world.on_loop(lambda: org.master_agent.stop(mia), "mia")
    assert _agent_state(world, first) != "closed"
    world.on_loop(lambda: org.master_agent.new(Actor(mia, "Mia")), "mia")
    wait_for(
        lambda: state().live and state().session_id != first, what="the new Master"
    )
    assert _agent_state(world, first) == "closed"


def test_a_coordinator_resumed_from_outside_after_an_idle_stop_gets_its_work_tools(
    world,
):
    """Mia's coordinator stopped when idle; she then prompts its session on the agent sessions page: it is her
    coordinator again, with its work tools."""
    _project, _key, session_id = _coordinator(world)
    org = world.on_loop(lambda: world.host.organisation(ORG))

    def live() -> bool:
        return session_id in org.coordinators.live_sessions()

    assert any(name.startswith("coordinator_") for name in _tools(world, session_id))
    _idle_stop(world, session_id, until=lambda: not live())
    with world.as_("mia"):
        world.agent.prompt(session_id, "Look at the board")
    wait_for(live, what="the coordinator live again")
    assert any(name.startswith("coordinator_") for name in _tools(world, session_id))


def test_a_coordinator_switched_off_never_comes_back_by_a_prompt_from_outside(world):
    """Mia switches her coordinator off; a prompt to its session on the agent sessions page runs, but it is not her
    coordinator again, and gets no work tools. (Her own Stop alone does not keep it out: her prompt makes it hers
    again, as a wake does.)"""
    _project, key, session_id = _coordinator(world)
    org = world.on_loop(lambda: world.host.organisation(ORG))
    _switch_off(world, key)
    _idle_stop(world, session_id)
    with world.as_("mia"):
        world.agent.prompt(session_id, "Look at the board")
    wait_for(
        lambda: _agent_state(world, session_id) in ("running", "idle"),
        what="the prompt's turn",
    )
    world.on_loop(lambda: org.coordinators.settled())
    assert session_id not in org.coordinators.live_sessions()
    assert _tools(world, session_id) == []


def _live_master(world: World, start: Any, read: Any) -> tuple[Any, Any, Any]:
    """`start` run as Mia (a Master), waited until live: the organisation, a check of the rights, and whether `read`
    still gives a live Master."""
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def check() -> None:
        await org.check_rights()

    def live() -> bool:
        state = world.on_loop(lambda: read(org))
        return state is not None and state.live

    world.on_loop(lambda: start(org), "mia")
    wait_for(live, what="Mia's Master")
    return org, check, live


def test_a_master_stops_once_its_person_s_role_is_not_read_at_several_checks_in_a_row(
    world, monkeypatch
):
    """A lasting failure to read a person's role (a principal deleted) never keeps their Master live on their login:
    it stops at the `ROLE_UNREAD_CHECKS`-th check in a row that fails, not before. A read that works again resets it.
    A read error ends nothing for good: the Master only stops, its session is never closed, and it resumes."""
    from naas_abi_core.services.work.host import organisation as host_organisation

    mia = world.people["mia"].id
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("home"))

    async def start(org: Any) -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    org, check, live = _live_master(
        world, start, lambda org: org.master_agent.state(mia)
    )
    member = org.member
    failing = {"on": True}

    def unread(person: str, workspace: str | None) -> bool:
        if failing["on"]:
            raise RuntimeError("no such principal")
        return member(person, workspace)

    monkeypatch.setattr(org, "member", unread)
    for _ in range(host_organisation.ROLE_UNREAD_CHECKS - 1):
        world.on_loop(check)
    failing["on"] = False
    world.on_loop(check)  # read again: the count starts over
    failing["on"] = True
    for _ in range(host_organisation.ROLE_UNREAD_CHECKS - 1):
        world.on_loop(check)
    assert live()
    session_id = world.on_loop(lambda: org.master_agent.state(mia)).session_id
    world.on_loop(check)
    assert not live()
    # A read error ends nothing for good: only a stop, which can be started again. Its session stays open (its
    # sandbox stays), also at more checks that fail and after a read that works again.
    for _ in range(host_organisation.ROLE_UNREAD_CHECKS):
        world.on_loop(check)
    failing["on"] = False
    world.on_loop(check)
    with as_service_account("engine"):
        assert world.agent.get(session_id).state.value != "closed"
    world.on_loop(lambda: start(org), "mia")
    wait_for(live, what="Mia's Master again")
    assert world.on_loop(lambda: org.master_agent.state(mia)).session_id == session_id


def test_a_coordinator_s_master_stops_with_its_coordinator(world):
    """A coordinator halted at the check of the rights (its person no longer holds ConfigureCoordinator on it) takes
    its Master with it, at the same check."""
    from naas_abi_core.services.work.master.domain.models import (
        MasterFor,
        MasterKey,
        MasterKind,
    )

    mia = world.people["mia"].id
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    key = project_key(project.id, mia)
    _switch_on(world, key, "mia")
    master = MasterKey(MasterKind.PROJECT, project.id, mia)

    async def start(org: Any) -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start_for(
            MasterFor(
                MasterKind.PROJECT, project.id, "Coordinator", "the coordinator", mia
            ),
            None,
            "Help with the board.",
        )

    org, check, live = _live_master(
        world, start, lambda org: org.master_agent.coordinator(master)
    )
    world.on_loop(check)
    assert org.coordinators.halted(key) is None and live()
    world.h.grant(mia, statement("Deny", ["work:ConfigureCoordinator"], ["*"]))
    world.on_loop(check)
    assert org.coordinators.halted(key) is not None
    assert not live()


def test_another_person_gets_no_tool_and_their_coordinator_refuses_a_task_not_theirs(
    world,
):
    project, _key, session = _coordinator(world)
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Mia's task", stage="ready"))
    # Max, on Mia's coordinator's session: nothing.
    with world.as_("max"):
        assert world.work.agent_tools(session) == []
        with pytest.raises(WorkNotFound, match="isn't a live coordinator"):
            world.work.agent_operation(session, "coordinator_status", {})
    # Max's own coordinator of the same project: Mia's task is not his, so not in its scope.
    _, _, his = _coordinator(world, "max", project)
    with pytest.raises(WorkInvalid, match="is not your person's task"):
        _tool(world, "max", his, "coordinator_show", task=task.id)
    with pytest.raises(WorkInvalid):
        _tool(world, "max", his, "coordinator_note", task=task.id, text="Mine now.")
    with world.as_("mia"):
        assert all(
            "Mine now." not in n.body for n in world.work.get_task(task.id).notes
        )


def test_a_tool_of_another_group_or_none_is_refused(world):
    _, _, session = _coordinator(world)
    with pytest.raises(WorkNotFound) as refused:
        _tool(world, "mia", session, "master_tasks")
    assert str(refused.value) == NOT_ONE
    with pytest.raises(WorkInvalid, match="No work tool"):
        _tool(world, "mia", session, "coordinator_land")
    with pytest.raises(WorkInvalid):
        _tool(world, "mia", session, "coordinator status")
    with world.as_("mia"), pytest.raises(WorkInvalid):
        world.work.agent_operation(session, "coordinator_status", ["not", "a", "dict"])  # type: ignore[arg-type]


def test_a_run_session_gets_no_tool(world):
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    with world.as_("mia"):
        task = world.work.create_task(
            project.id, NewTask("Fix the login", stage="ready")
        )
        world.work.move_task(task.id, "in_progress")
        run = wait_for(lambda: world.work.get_task(task.id).runs, what="a run")[0]
        session = wait_for(
            lambda: world.work.get_task(task.id).runs[0].session_id, what="its session"
        )
        assert run is not None
        assert world.work.agent_tools(session) == []
        with pytest.raises(WorkNotFound):
            world.work.agent_operation(session, "coordinator_status", {})


def test_a_threads_agent_gets_a_threads_tools(world):
    project, _key, session = _coordinator(world)
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Stuck", stage="ready"))
    opened = _tool(
        world,
        "mia",
        session,
        "coordinator_thread_open",
        title="Unstick it",
        text="Its build waits.",
        tasks=[task.id],
    )
    thread_id = opened["thread"]["id"]
    org = world.on_loop(lambda: world.host.organisation(ORG))
    thread_session = wait_for(
        lambda: next(
            (
                sid
                for sid, s in org.coordinators.live_sessions().items()
                if s.thread_id == thread_id
            ),
            None,
        ),
        what="the thread's agent",
    )
    with world.as_("mia"):
        tools = set(world.work.agent_tools(thread_session))
    assert THREAD_ONLY <= tools
    assert (
        "coordinator_thread_open" not in tools and "coordinator_proposals" not in tools
    )
    status = _tool(world, "mia", thread_session, "coordinator_status")
    assert status["thread"]["id"] == thread_id
    with pytest.raises(WorkInvalid, match="never opens threads"):
        _tool(
            world, "mia", thread_session, "coordinator_thread_open", title="x", text="y"
        )


def test_a_persons_own_master_gets_the_master_tools(world):
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("work"))
    mia = world.people["mia"].id
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Mine", stage="ready"))
    with world.as_("ada"):
        other = world.work.create_task(project.id, NewTask("Ada's", stage="ready"))
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def start() -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    world.on_loop(start, "mia")
    session = wait_for(
        lambda: world.on_loop(lambda: org.master_agent.state(mia)).session_id,
        what="Mia's Master",
    )
    # A person's Master is placed in the organisation: Mia reaches it as a member of it.
    organisation = world.h.iam.container("nexus", "organization", ORG)
    assert organisation is not None
    with world.as_("max"):
        assert world.work.agent_tools(session) == []
    with as_service_account("engine"):
        world.h.attach("builtin.member", mia, organisation)
    with world.as_("mia"):
        assert set(world.work.agent_tools(session)) == {
            t.name for t in group_tools(MASTER)
        }
    listed = _tool(world, "mia", session, "master_tasks")
    ids = {t["id"] for t in listed["tasks"]}
    assert task.id in ids and other.id not in ids
    with pytest.raises(WorkInvalid):
        _tool(world, "mia", session, "master_show", id=other.id)
    with pytest.raises(WorkNotFound):
        _tool(world, "mia", session, "coordinator_status")
    with world.as_("max"):
        assert world.work.agent_tools(session) == []


# IAM: the caller's own right on the agent


def test_a_call_for_its_person_without_the_right_on_the_agent_gets_no_tool(world):
    """A narrowed call of Mia's (a personal key, a job's delegation) without `GetCoordinator` and `TalkToCoordinator`
    on her coordinator gets no tool and each call is refused; the session key's own statement is enough. A work
    agent's own account, which acts for Mia too, is refused: a coordinator's account never drives her Master."""
    project, _key, session = _coordinator(world)
    mia = world.people["mia"]
    # A call's scope, as its token's `abi_scope` gives it.
    narrow = (
        {
            "effect": "Allow",
            "actions": ["work:GetTask", "work:ListTasks"],
            "resources": ["*"],
        },
    )
    with world.h.as_(mia, scope=narrow):
        assert world.work.agent_tools(session) == []
        with pytest.raises((WorkNotFound, PermissionDeniedError)):
            world.work.agent_operation(session, "coordinator_status", {})
    keys = (
        {
            "effect": "Allow",
            "actions": list(WORK_ACTIONS),
            "resources": work_resources(mia.id, [COORDINATOR]),
        },
    )
    with world.h.as_(mia, scope=keys):
        assert "coordinator_status" in world.work.agent_tools(session)
        assert "tasks" in world.work.agent_operation(session, "coordinator_status", {})

    account = agent_accounts.coordinator_account_name(
        ORG, mia.id, f"project:{project.id}"
    )
    with world.h.as_(actor=account, on_behalf_of=mia):
        assert world.work.agent_tools(session) == []
        with pytest.raises(PermissionDeniedError, match="work agent's account"):
            world.work.agent_operation(session, "coordinator_status", {})
    # Named by its id only, as a token can name it: its name is IAM's, and it is refused the same. So is an account
    # acting for her whose name cannot be found.
    with as_service_account("engine"):
        record = world.h.iam.find_service_account(account)
    for actor_id in (record.id, "sa_nobody_knows"):
        by_id = Principal(id=actor_id, kind="service_account")
        with use_call_context(CallContext(principal=by_id, on_behalf_of=user(mia.id))):
            assert world.work.agent_tools(session) == []
            with pytest.raises(PermissionDeniedError, match="work agent's account"):
                world.work.agent_operation(session, "coordinator_status", {})
    assert _called(world, "coordinator_status") == []  # a read: none recorded anyway


@pytest.fixture
def nats_url():
    with nats_server() as url:
        yield url


def test_over_nats_a_delegation_for_its_person_without_the_right_is_refused(
    world, nats_url
):
    """Over NATS, the API's call for Mia reaches her coordinator's tools; a module's delegation for her, narrowed to the
    tasks, gets none."""
    _project, _key, session = _coordinator(world)
    mia = world.people["mia"]
    served = Served(world.work, nats_url)
    try:
        api = served.client("api")
        with world.as_("mia"):
            assert "coordinator_status" in api.agent_tools(session)
            noted = api.agent_operation(session, "coordinator_status", {})
            assert "tasks" in noted

        def delegation() -> Any:
            return TEST_TOKENS.issue(
                mia.id,
                kind="user",
                audience=AGENT_AUDIENCE,
                actor="jobs",
                actor_name="jobs",
                scope=[
                    {"effect": "Allow", "actions": ["work:GetTask"], "resources": ["*"]}
                ],
            )

        module = WorkSecondaryAdapterNATSClient(
            nats_url, RenewingTokenSource("jobs", delegation), timeout_seconds=20.0
        )
        served.clients.append(module)
        with world.as_("mia"):
            assert module.agent_tools(session) == []
            with pytest.raises((WorkNotFound, PermissionDeniedError)):
                module.agent_operation(session, "coordinator_status", {})
    finally:
        served.stop()


@pytest.mark.parametrize(
    ("tool", "denied"),
    [
        ("coordinator_move", "work:MoveTask"),
        ("coordinator_new", "work:CreateTask"),
        ("coordinator_add_subtask", "work:CreateTask"),
        ("coordinator_note", "work:AddNote"),
    ],
)
def test_a_coordinator_may_not_do_what_its_person_may_not(world, tool, denied):
    """Mia may not do one action herself (a Deny): her coordinator, acting for her, may not either. Its account's
    narrow policy allows it, but the op is checked as her own action would be, and nothing changes."""
    project, _key, session = _coordinator(world)
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Plan it", stage="scoping"))
    world.h.grant(world.people["mia"].id, statement("Deny", [denied], ["*"]))
    arguments: dict[str, Any] = {
        "coordinator_move": {"task": task.id, "column": "ready"},
        "coordinator_new": {"title": "Another"},
        "coordinator_add_subtask": {"task": task.id, "title": "A part"},
        "coordinator_note": {"task": task.id, "text": "Checked."},
    }[tool]

    with pytest.raises(WorkInvalid, match=denied):
        _tool(world, "mia", session, tool, **arguments)

    with world.as_("ada"):
        shown = world.work.get_task(task.id)
        titles = {t.title for t in world.work.board(WS, project_id=project.id).tasks}
    assert shown.task.stage == "scoping"
    assert not any("Checked." in n.body for n in shown.notes)
    assert titles == {"Plan it"}


@pytest.mark.parametrize(
    ("tool", "verb"),
    [
        ("coordinator_retry_landing", "retry_landing"),
        ("coordinator_reopen_pr", "reopen_pull"),
    ],
)
def test_an_admin_s_coordinator_lands_nothing_itself(world, monkeypatch, tool, verb):
    """Ada may land her task herself, but her coordinator may not: its account never holds `work:LandTask`, whoever its
    person is. Its retry of a landing, or its reopen of a pull request, is refused, says to ask a request with a `land`
    step, and reaches no landing."""
    reached: list[int] = []

    async def landing(self: Any, task_id: int) -> Any:
        reached.append(task_id)

    monkeypatch.setattr(BoardTaskAgents, verb, landing)
    # As if its landing had failed (no forge here): the op's own check of the landing lets it through.
    monkeypatch.setattr(ops, "_check_retry", lambda task: None)
    project, _key, session = _coordinator(world, "ada")
    with world.as_("ada"):
        task = world.work.create_task(project.id, NewTask("Ship it", stage="done"))

    with pytest.raises(WorkInvalid, match="a request that has a `land` step"):
        _tool(world, "ada", session, tool, task=task.id)
    assert reached == []
