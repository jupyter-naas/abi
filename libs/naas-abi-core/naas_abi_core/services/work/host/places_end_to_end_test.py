"""The live agents an engine may run, and the starts that wait for one of their places, from end to end: the work host
with IAM and the `agent_session` service with the fake ACP agent (`tests/landing_world.py`)."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    inside,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import EventKind
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.LoginPorts import ORGANISATION
from naas_abi_core.services.agent_session.SessionCredentials import LOGIN_GONE
from naas_abi_core.services.agent_session.tests.own_logins import add_login
from naas_abi_core.services.agent_session.tests.support import FAKE
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.tests.landing_world import (
    WS,
    InMemoryForge,
    World,
    landing_world,
    project_on,
)
from naas_abi_core.services.work.WorkPorts import NewProject, NewTask, Run

REPOSITORY = "acme/web"
LIVE = ("running", "needs_you")


@pytest.fixture
def engine(work_store, object_storage, tmp_path):
    """`with engine(places) as world`: an engine that runs `places` agents at most, each idle one for 15 minutes."""

    @contextlib.contextmanager
    def made(places: int, logins: bool = False) -> Iterator[World]:
        forges = SourceControlWorld()
        with landing_world(
            work_store,
            object_storage,
            tmp_path,
            forges.source_control,
            InMemoryForge(forges),
            settings=RunnerSettings(max_live_agents=places, idle_stop_seconds=900),
            logins=logins,
        ) as world:
            yield world

    return made


def task(world: World, project_id: int, title: str, stage: str = "ready") -> int:
    with world.as_ada():
        return world.work.create_task(project_id, NewTask(title, stage=stage)).id


def running(world: World, task_id: int, agent: str) -> Run:
    """The task's agent, once its session took its brief (a word of it may have the fake agent ask something)."""

    def found() -> Run | None:
        run = world.run_of(task_id, agent)
        if run is not None:
            assert run.status != "failed", run.error
        return run if run is not None and run.status in LIVE else None

    try:
        return world.wait(found, f"the {agent} agent of #{task_id}")
    except AssertionError as timeout:
        seen = [(r.agent, r.status, r.error) for r in runs(world, task_id)]
        raise AssertionError(
            f"{timeout}; it is in {world.stage(task_id)}; the runs are {seen}"
        ) from None


def waits(world: World, task_id: int, agent: str, ahead: int) -> Run:
    def found() -> Run | None:
        run = world.run_of(task_id, agent)
        return run if run is not None and run.status == "waiting" else None

    run = world.wait(found, f"the {agent} agent of #{task_id} to wait")
    world.wait(
        lambda: (now := world.run_of(task_id, agent)) and now.ahead == ahead,
        f"{ahead} starts ahead of #{task_id}",
    )
    return run


def runs(world: World, task_id: int) -> list[Run]:
    with world.as_ada():
        return list(world.work.get_task(task_id).runs)


def stops(world: World, run: Run) -> None:
    with world.as_ada():
        world.work.stop_run(run.task_id, run.id)


def sessions(world: World) -> list[Any]:
    with world.as_ada():
        return list(world.agent.list(workspace_id=WS).items)


def test_a_task_goes_through_its_columns_with_four_places_and_no_failed_start(engine):
    """Each agent moves its task on and stays idle: with 15 minutes of idle time for each, a fifth one had no place."""
    with engine(4) as world:
        project_id = project_on(world, REPOSITORY)
        task_id = task(world, project_id, "Fix login", stage="incoming")
        world.move(task_id, "scoping")
        journey = [
            ("scoping", "ready"),
            ("build", "review"),
            ("review", "security"),
            ("security", "qa"),
        ]
        met: list[str] = []
        for agent, onward in journey:
            if agent == "build":
                world.move(task_id, "in_progress")
            run = running(world, task_id, agent)
            assert run.session_id is not None
            met.append(run.session_id)
            if agent == "build":
                with world.as_ada():
                    branch = world.work.get_changes(task_id).branch
                world.push(REPOSITORY, branch, "x = 1\n", "Build")
            world.agent_moves(run.session_id, onward)
            world.release(run.session_id)
        met.append(running(world, task_id, "qa").session_id or "")

        # Each agent whose run ended gave its place back at once: no idle time passed.
        world.wait(
            lambda: [world.state(s) for s in met[:-1]] == ["stopped"] * 4,
            "the agents of the columns the task left to stop",
        )
        last, *before = runs(world, task_id)
        assert last.status in LIVE and [r.status for r in before] == ["stopped"] * 4
        assert world.agent.runner.live_count() == 1
        assert set(met) <= set(world.sandboxes.clones)  # each sandbox stays


def test_the_starts_that_find_no_place_begin_in_their_order(engine):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        first, second, third = (
            task(world, project_id, title) for title in ("One", "Two", "Three")
        )
        world.move(first, "scoping")
        holder = running(world, first, "scoping")
        world.wait(lambda: world.state(holder.session_id) == "idle", "its turn's end")

        world.move(second, "scoping")
        waits(world, second, "scoping", ahead=0)
        world.move(third, "scoping")
        waits(world, third, "scoping", ahead=1)
        world.host.run_settled()
        # An idle agent keeps its place, and a start that waits makes no session.
        assert world.state(holder.session_id) == "idle"
        assert len(sessions(world)) == 1

        stops(world, holder)
        begun = running(world, second, "scoping")
        waits(world, third, "scoping", ahead=0)
        assert world.state(holder.session_id) == "stopped"
        stops(world, begun)
        running(world, third, "scoping")
        assert len(sessions(world)) == 3


def test_the_starts_of_two_workspaces_wait_in_one_queue(engine):
    with engine(1) as world:
        ada = world.people["ada"].id
        other = world.h.register("ws-2")
        world.h.attach("builtin.admin", ada, other)
        feature = statement(
            "Allow", ["nexus:UseFeature"], ["${scope}/nexus:feature/work"]
        )
        world.h.grant(ada, feature, scope=other)
        here = project_on(world, REPOSITORY)
        with world.as_ada():
            there = world.work.create_project("ws-2", NewProject("app")).id
        first, second, third = (
            task(world, project_id, title)
            for project_id, title in ((here, "One"), (there, "Two"), (here, "Three"))
        )
        world.move(first, "scoping")
        holder = running(world, first, "scoping")
        for ahead, waiting in enumerate((second, third)):
            world.move(waiting, "scoping")
            waits(world, waiting, "scoping", ahead)

        stops(world, holder)

        begun = running(world, second, "scoping")
        waits(world, third, "scoping", ahead=0)
        stops(world, begun)
        running(world, third, "scoping")


def test_a_second_round_that_finds_no_place_resumes_its_session_later(engine):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        task_id = task(world, project_id, "Fix login")
        other = task(world, project_id, "Another")
        world.move(task_id, "scoping")
        before = running(world, task_id, "scoping")
        world.move(task_id, "ready")
        world.wait(lambda: world.state(before.session_id) == "stopped", "its stop")
        world.move(other, "scoping")
        holder = running(world, other, "scoping")

        world.move(task_id, "scoping")
        waiting = waits(world, task_id, "scoping", ahead=0)
        assert (waiting.id, waiting.session_id) == (before.id, before.session_id)
        world.host.run_settled()  # no try is in progress: it hears what is written before its next one
        with world.as_ada():
            world.work.add_note(task_id, "Written while it waited.")
        prompts = world.told(before.session_id)
        stops(world, holder)

        again = running(world, task_id, "scoping")
        assert (again.id, again.session_id) == (before.id, before.session_id)
        told = world.wait(
            lambda: world.told(before.session_id).removeprefix(prompts),
            "its new prompt",
        )
        assert "Written while it waited." in told
        assert [r.id for r in runs(world, task_id)] == [before.id]


def test_a_start_and_a_resume_by_hand_from_ready_wait_in_the_next_column(engine):
    """The task moves at once, and its build waits there: the move does not end the wait that it began."""
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        first, second = task(world, project_id, "One"), task(world, project_id, "Two")
        world.move(second, "scoping")
        holder = running(world, second, "scoping")

        with world.as_ada():
            world.work.start_run(first, "build")
        waits(world, first, "build", ahead=0)
        assert world.stage(first) == "in_progress"
        world.host.run_settled()
        stops(world, holder)
        begun = running(world, first, "build")

        world.move(first, "ready")
        world.wait(lambda: world.state(begun.session_id) == "stopped", "its stop")
        world.move(second, "ready")
        world.move(second, "scoping")
        holder = running(world, second, "scoping")

        async def resumes() -> Any:
            return await (await world.host.workspace(WS)).runs.resume(begun.id)

        with world.as_ada():
            world.host.run(resumes)
        waits(world, first, "build", ahead=0)
        assert world.stage(first) == "in_progress"
        world.host.run_settled()
        stops(world, holder)

        again = running(world, first, "build")
        assert (again.id, again.session_id) == (begun.id, begun.session_id)


def test_a_restart_keeps_a_wait_and_its_person(engine):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        first, second = task(world, project_id, "One"), task(world, project_id, "Two")
        world.move(first, "scoping")
        holder = running(world, first, "scoping")
        world.move(second, "scoping")
        waiting = waits(world, second, "scoping", ahead=0)

        world.host.stop()
        world.host.start()
        world.wait(lambda: world.host.serving, "the work lease")

        assert waits(world, second, "scoping", ahead=0).id == waiting.id
        stops(world, holder)
        begun = running(world, second, "scoping")
        assert begun.id == waiting.id
        owner = world.agent.store.get_session(begun.session_id).owner
        assert owner == world.people["ada"].id


def failed(world: World, task_id: int, agent: str) -> Run:
    def found() -> Run | None:
        run = world.run_of(task_id, agent)
        return run if run is not None and run.status == "failed" else None

    return world.wait(found, f"the failed {agent} agent of #{task_id}")


def credential_of(world: World, run: Run) -> str | None:
    assert run.session_id is not None
    return world.agent.store.get_session(run.session_id).credential


def test_a_start_that_waited_runs_on_the_login_of_who_asked_for_it(engine):
    with engine(1, logins=True) as world:
        project_id = project_on(world, REPOSITORY)
        with world.as_ada():
            login = add_login(world.agent)
        first, second = task(world, project_id, "One"), task(world, project_id, "Two")
        world.move(first, "scoping")
        holder = running(world, first, "scoping")
        assert credential_of(world, holder) == login.id
        world.move(second, "scoping")
        waits(world, second, "scoping", ahead=0)

        stops(world, holder)

        assert credential_of(world, running(world, second, "scoping")) == login.id


def test_a_start_that_waited_for_a_login_that_is_gone_fails_and_says_so(engine):
    with engine(1, logins=True) as world:
        project_id = project_on(world, REPOSITORY)
        with world.as_ada():
            login = add_login(world.agent)
        first, second = task(world, project_id, "One"), task(world, project_id, "Two")
        world.move(first, "scoping")
        running(world, first, "scoping")
        world.move(second, "scoping")
        waits(world, second, "scoping", ahead=0)

        with world.as_ada():  # its agent stops too: the place is free
            world.agent.logins.remove_login(login.id)

        run = failed(world, second, "scoping")
        assert run.error == LOGIN_GONE
        assert credential_of(world, run) is None  # on no other key


def test_a_start_that_waited_after_an_agent_s_move_uses_no_login(engine):
    """As one that found a place at once: an agent's move is not its person's own call."""
    with engine(1, logins=True) as world:
        project_id = project_on(world, REPOSITORY)
        with world.as_ada():
            add_login(world.agent)
        first, second = task(world, project_id, "One"), task(world, project_id, "Two")
        world.move(first, "scoping")
        holder = running(world, first, "scoping")
        for_ada = CallContext(
            principal=service_account("engine"),
            on_behalf_of=user(world.people["ada"].id),
        )
        with use_call_context(for_ada):
            world.work.move_task(second, "scoping")
        waits(world, second, "scoping", ahead=0)

        stops(world, holder)

        begun = running(world, second, "scoping")
        assert credential_of(world, begun) == ORGANISATION


def test_a_place_that_an_agent_of_no_task_gives_back_starts_the_next_one(engine):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        task_id = task(world, project_id, "Fix login")
        with world.as_ada(), inside(world.h.register(WS)):
            own = world.agent.start(workspace_id=WS, profile_id=FAKE.id, prompt="hello")
        world.move(task_id, "scoping")
        waits(world, task_id, "scoping", ahead=0)

        with world.as_ada():
            world.agent.close(own.id)

        running(world, task_id, "scoping")


def test_leaving_the_column_ends_the_wait_and_leaves_no_run(engine):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        first, second = task(world, project_id, "One"), task(world, project_id, "Two")
        world.move(first, "scoping")
        holder = running(world, first, "scoping")
        world.move(second, "scoping")
        waits(world, second, "scoping", ahead=0)

        world.move(second, "ready")
        world.wait(lambda: runs(world, second) == [], "the end of the wait")
        stops(world, holder)
        world.host.run_settled()

        assert runs(world, second) == [] and len(sessions(world)) == 1


def test_an_agent_that_never_starts_fails_its_run_with_the_reason_of_its_session(
    engine,
):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        task_id = task(world, project_id, "Fix login")

        def no_sandbox(session: Any) -> Any:
            raise RuntimeError("the gateway did not answer")

        world.sandboxes.ensure = no_sandbox  # type: ignore[method-assign]
        world.move(task_id, "scoping")

        run = failed(world, task_id, "scoping")
        said = [
            event.data["message"]
            for event in world.agent.store.read_events(run.session_id, limit=100)
            if event.kind is EventKind.ERROR
        ]
        assert run.error == said[-1]
