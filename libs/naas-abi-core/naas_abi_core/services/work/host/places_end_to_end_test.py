"""The live agents an engine may run, and the starts that wait for one of their places, from end to end: the work host
with IAM and the `agent_session` service with the fake ACP agent (`tests/landing_world.py`)."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    current_call_context,
    inside,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.nats_auth import API_KEY_AUDIENCE
from naas_abi_core.services.agent_session.AgentSessionPorts import EventKind
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import (
    FEATURE_NOT_USABLE,
)
from naas_abi_core.services.agent_session.LoginPorts import ORGANISATION, LoginState
from naas_abi_core.services.agent_session.SessionCredentials import LOGIN_GONE
from naas_abi_core.services.agent_session.tests.own_logins import add_login
from naas_abi_core.services.agent_session.tests.support import FAKE
from naas_abi_core.services.iam import agent_accounts
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.work.host.agent_accounts import AgentAccounts
from naas_abi_core.services.work.host.clearance import NO_FEATURE_TO_START
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    MAY_NOT_START,
    MAY_NOT_START_IT,
    NO_RIGHT,
    NO_RIGHT_OF_AN_ACCOUNT,
    NO_RIGHT_OF_THE_KEY,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_run_repository import (
    RUNS,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.domain.service import (
    CALLER_NOT_READ,
    NO_WAIT_FOR_A_KEY,
)
from naas_abi_core.services.work.store.documents import Partition
from naas_abi_core.services.work.tests.landing_world import (
    WS,
    InMemoryForge,
    WorkspaceOffers,
    World,
    landing_world,
    project_on,
    uses_the_features,
)
from naas_abi_core.services.work.WorkPorts import NewProject, NewTask, Run

REPOSITORY = "acme/web"
LIVE = ("running", "needs_you")


@pytest.fixture
def engine(work_store, object_storage, tmp_path):
    """`with engine(places) as world`: an engine that runs `places` agents at most, each idle one for 15 minutes."""

    @contextlib.contextmanager
    def made(places: int, logins: bool = False, **options: Any) -> Iterator[World]:
        forges = SourceControlWorld()
        with landing_world(
            work_store,
            object_storage,
            tmp_path,
            forges.source_control,
            InMemoryForge(forges),
            settings=RunnerSettings(max_live_agents=places, idle_stop_seconds=900),
            logins=logins,
            **options,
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
        uses_the_features(world.h, ada, other)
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


def on_a_login(world: World) -> str:
    with world.as_ada():
        return str(add_login(world.agent).id)


def building(world: World) -> tuple[int, Run]:
    task_id = task(world, project_on(world, REPOSITORY), "One")
    world.move(task_id, "in_progress")
    return task_id, running(world, task_id, "build")


def another_waits(world: World, task_id: int) -> int:
    """A second task of the project, whose Scoping agent waits for the only place."""
    with world.as_ada():
        project_id = world.work.get_task(task_id).task.project_id
    other = task(world, project_id, "Two")
    world.move(other, "scoping")
    waits(world, other, "scoping", ahead=0)
    return other


def moves_and_waits(world: World, task_id: int, build: Run) -> Run:
    """The build's agent moves its task on; the review waits behind another task, whose agent runs (given)."""
    other = another_waits(world, task_id)
    world.agent_calls(build.session_id or "", "move", stage="review")
    holder = running(world, other, "scoping")
    waits(world, task_id, "review", ahead=0)
    world.host.run_settled()
    return holder


def test_the_agents_of_a_chain_run_on_the_login_of_the_person_who_started_it(engine):
    """Each agent moves its task on: the next one is a new session, then a second round of the first."""
    with engine(4, logins=True) as world:
        login = on_a_login(world)
        task_id, build = building(world)
        assert build.session_id and credential_of(world, build) == login

        world.agent_calls(build.session_id, "move", stage="review")
        review = running(world, task_id, "review")
        assert review.session_id and credential_of(world, review) == login

        # What the first one did is over; the reviewer sends the task back.
        world.wait(lambda: world.state(build.session_id) == "stopped", "its stop")
        world.agent_calls(review.session_id, "note", body="The form has no label.")
        world.agent_calls(review.session_id, "move", stage="in_progress")
        again = running(world, task_id, "build")
        assert (again.session_id, credential_of(world, again)) == (
            build.session_id,
            login,
        )
        owners = {s.owner for s in sessions(world)}
        assert owners == {world.people["ada"].id}


def test_a_start_that_waited_after_an_agent_s_move_runs_on_its_login(engine):
    with engine(1, logins=True) as world:
        login = on_a_login(world)
        task_id, build = building(world)
        holder = moves_and_waits(world, task_id, build)

        stops(world, holder)

        assert credential_of(world, running(world, task_id, "review")) == login


def test_a_login_gone_while_the_start_after_an_agent_s_move_waits_gives_no_other_key(
    engine,
):
    with engine(1, logins=True) as world:
        login = on_a_login(world)
        task_id, build = building(world)
        moves_and_waits(world, task_id, build)

        with world.as_ada():  # the agent that holds the place runs on it too: it stops
            world.agent.logins.remove_login(login)

        run = failed(world, task_id, "review")
        assert run.error == LOGIN_GONE
        assert credential_of(world, run) is None


def test_a_login_that_cannot_run_at_an_agent_s_move_gives_no_other_key(engine):
    with engine(4, logins=True) as world:
        login = on_a_login(world)
        task_id, build = building(world)
        store = world.agent.logins.store
        store.put_login(store.get_login(login).but(state=LoginState.REJECTED))

        world.agent_calls(build.session_id or "", "move", stage="review")

        run = failed(world, task_id, "review")
        assert "paste a token again in Account › Logins" in (run.error or "")
        assert credential_of(world, run) is None


def test_the_move_of_an_agent_on_the_organisation_s_key_opens_no_login(engine):
    with engine(4, logins=True) as world:
        task_id, build = building(world)
        assert build.session_id and credential_of(world, build) == ORGANISATION
        on_a_login(world)  # added since: nobody asked for a start on it

        world.agent_calls(build.session_id, "move", stage="review")

        review = running(world, task_id, "review")
        assert credential_of(world, review) == ORGANISATION


def test_a_person_s_own_move_runs_on_their_own_login_and_not_on_the_agent_s(engine):
    with engine(4, logins=True) as world:
        hers = on_a_login(world)
        task_id, build = building(world)
        assert credential_of(world, build) == hers
        ben = world.h.user("ben")
        workspace = world.h.register(WS)
        world.h.attach("builtin.admin", ben.id, workspace)
        uses_the_features(world.h, ben.id, workspace)
        with world.h.as_(ben):
            his = add_login(world.agent).id
            world.work.move_task(task_id, "review")

        review = running(world, task_id, "review")
        assert credential_of(world, review) == his != hers
        assert world.agent.store.get_session(review.session_id).owner == ben.id


@pytest.mark.parametrize("right", ["work:StartRun", "agent_session:StartSession"])
def test_a_person_who_lost_the_right_to_start_agents_gets_no_start_in_their_name(
    engine, right
):
    with engine(4, logins=True) as world:
        on_a_login(world)
        task_id, build = building(world)
        world.h.grant(world.people["ada"].id, statement("Deny", [right], ["*"]))

        moved = world.agent_calls(build.session_id or "", "move", stage="review")

        assert moved["moved"] and world.stage(task_id) == "review"
        run = failed(world, task_id, "review")
        assert run.error == (MAY_NOT_START if right == "work:StartRun" else NO_RIGHT)
        assert run.session_id is None and len(sessions(world)) == 1


def test_a_person_who_lost_the_right_while_the_start_waited_gets_none(engine):
    with engine(1, logins=True) as world:
        on_a_login(world)
        task_id, build = building(world)
        holder = moves_and_waits(world, task_id, build)
        lost = statement("Deny", ["work:StartRun"], ["*"])
        world.h.grant(world.people["ada"].id, lost)

        stops(world, holder)

        assert failed(world, task_id, "review").error == MAY_NOT_START
        assert len(sessions(world)) == 2


def loses_the_right(world: World) -> None:
    lost = statement("Deny", ["work:StartRun"], ["*"])
    world.h.grant(world.people["ada"].id, lost)


def test_a_start_by_hand_that_waited_needs_the_right_to_start_agents_still(engine):
    """With no login too. The start that a person's own move caused needs only the right to move, as with no wait."""
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        first, second, third = (
            task(world, project_id, title) for title in ("One", "Two", "Three")
        )
        world.move(first, "scoping")
        holder = running(world, first, "scoping")
        with world.as_ada():
            world.work.start_run(second, "build")
        waits(world, second, "build", ahead=0)
        world.move(third, "scoping")
        waits(world, third, "scoping", ahead=1)
        loses_the_right(world)

        stops(world, holder)

        refused = failed(world, second, "build")
        assert refused.error == MAY_NOT_START_IT and refused.session_id is None
        running(world, third, "scoping")


def not_resumed(world: World, task_id: int, agent: str, session_id: str | None) -> Run:
    """The agent's run that ended with a reason, on its session, and that no other run took the place of."""

    def found() -> Run | None:
        run = world.run_of(task_id, agent)
        return run if run is not None and run.status == "exited" else None

    run = world.wait(found, f"the {agent} agent of #{task_id} that ended")
    assert run.session_id == session_id
    return run


def test_a_second_round_that_waited_for_a_login_that_is_gone_says_so(engine):
    with engine(1, logins=True) as world:
        project_id = project_on(world, REPOSITORY)
        with world.as_ada():
            login = add_login(world.agent)
        first, second = task(world, project_id, "One"), task(world, project_id, "Two")
        world.move(second, "scoping")
        begun = running(world, second, "scoping")
        world.move(second, "ready")
        world.wait(lambda: world.state(begun.session_id) == "stopped", "its stop")
        world.move(first, "scoping")
        running(world, first, "scoping")
        world.move(second, "scoping")
        waits(world, second, "scoping", ahead=0)

        with world.as_ada():  # the agent that holds the place runs on it too: it stops
            world.agent.logins.remove_login(login.id)

        run = not_resumed(world, second, "scoping", begun.session_id)
        assert (
            run.error == f"Couldn't resume it: {LOGIN_GONE[0].lower()}{LOGIN_GONE[1:]}"
        )
        assert credential_of(world, run) == login.id  # on no other key


def test_a_second_round_after_an_agent_s_move_says_that_its_login_can_not_run(engine):
    with engine(4, logins=True) as world:
        login = on_a_login(world)
        task_id, build = building(world)
        world.agent_calls(build.session_id or "", "move", stage="review")
        review = running(world, task_id, "review")
        world.wait(lambda: world.state(build.session_id) == "stopped", "its stop")
        store = world.agent.logins.store
        store.put_login(store.get_login(login).but(state=LoginState.REJECTED))

        world.agent_calls(review.session_id or "", "note", body="Fix the check.")
        world.agent_calls(review.session_id or "", "move", stage="in_progress")

        run = not_resumed(world, task_id, "build", build.session_id)
        assert (run.error or "").startswith("Couldn't resume it: ")
        assert "paste a token again in Account › Logins" in (run.error or "")
        assert credential_of(world, run) == login


def test_a_start_that_waited_after_a_move_of_the_service_uses_no_login(engine):
    """As one that found a place at once: such a move is not its person's own call, and no agent's."""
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


# A key that allows some actions only, and a coordinator: a wait gives a start no more rights than its own call had

WORK_ONLY = ("work:*", "nexus:UseFeature")
MOVES_ONLY = ("work:MoveTask", "work:GetTask")
STARTS = (*WORK_ONLY, "agent_session:*")
TEAM_KEY = "TEAM_KEY"
GIVEN = {TEAM_KEY: "team-" + "value-123456"}


def with_a_key(world: World, *actions: str) -> contextlib.AbstractContextManager[Any]:
    """Calls with a personal API key of Ada's that allows `actions` only."""
    return use_call_context(
        CallContext(
            principal=service_account("api"),
            on_behalf_of=user(world.people["ada"].id),
            audience=API_KEY_AUDIENCE,
            scope=({"effect": "Allow", "actions": list(actions), "resources": ["*"]},),
        )
    )


def in_the_engine(
    world: World, situation: str, project_id: int | None = None
) -> tuple[int, list[tuple[int, Run]]]:
    """A task in Ready, in an engine that has free places, is `full`, or has a start that `waits` too; with the runs
    to stop for the task's turn to come."""
    project_id = project_id or project_on(world, REPOSITORY)
    holding, behind, asked = (task(world, project_id, t) for t in ("H", "W", "One"))
    if situation == "free":
        return asked, []
    world.move(holding, "scoping")
    ahead = [(holding, running(world, holding, "scoping"))]
    if situation == "waits":
        world.move(behind, "scoping")
        ahead.append((behind, waits(world, behind, "scoping", ahead=0)))
    return asked, ahead


def broken(work_store: Any, run: Run, stored: Any) -> None:
    """The limits that the run's wait keeps are `stored` now ("missing": not there)."""

    async def write() -> None:
        found = await work_store.get(RUNS, run.id)
        wait = {k: v for k, v in found.data["wait"].items() if k != "caller"}
        if stored != "missing":
            wait["caller"] = stored
        partition = Partition.project(found.data["project"])
        await work_store.put(RUNS, run.id, partition, {**found.data, "wait": wait})

    asyncio.run(write())


def its_turn(world: World, ahead: list[tuple[int, Run]]) -> None:
    """Each place that the task may wait for gets free."""
    for task_id, _ in ahead:
        stops(world, running(world, task_id, "scoping"))
    world.host.run_settled()


def begun(world: World, task_id: int) -> Run:
    """Its Scoping agent, once its start is decided."""

    def found() -> Run | None:
        run = world.run_of(task_id, "scoping")
        return run if run and run.status not in ("starting", "waiting") else None

    return world.wait(found, f"the start of #{task_id} to end")


def no_secret_in_the_way(world: World) -> None:
    """Ada may use the secret of the agents' profile herself."""
    world.h.grant(
        world.people["ada"].id,
        statement("Allow", ["secret:Use"], [f"abi:secret:secret/{TEAM_KEY}"]),
    )


@pytest.mark.parametrize("situation", ["free", "full", "waits"])
@pytest.mark.parametrize("actions", [WORK_ONLY, MOVES_ONLY])
def test_a_key_that_may_start_no_agent_starts_none_after_a_wait_either(
    engine, actions, situation
):
    with engine(4 if situation == "free" else 1) as world:
        asked, ahead = in_the_engine(world, situation)

        with with_a_key(world, *actions):
            if actions == MOVES_ONLY:
                with pytest.raises(PermissionDeniedError):
                    world.work.start_run(asked, "scoping")
            world.work.move_task(asked, "scoping")

        run = failed(world, asked, "scoping")
        assert run.error == NO_RIGHT_OF_THE_KEY
        before = len(sessions(world))
        its_turn(world, ahead)
        assert (run.session_id, len(sessions(world))) == (None, before + len(ahead[1:]))
        assert [r.status for r in runs(world, asked)] == ["failed"]


@pytest.mark.parametrize("situation", ["full", "waits"])
def test_a_key_that_may_start_agents_and_use_no_secret_does_not_wait(engine, situation):
    """Its start made later would have its person's right to use the profile's secrets."""
    with engine(1, given=GIVEN) as world:
        no_secret_in_the_way(world)
        asked, ahead = in_the_engine(world, situation)

        with with_a_key(world, *STARTS):
            world.work.move_task(asked, "scoping")

        assert failed(world, asked, "scoping").error == NO_WAIT_FOR_A_KEY
        its_turn(world, ahead)
        [run] = runs(world, asked)
        assert (run.status, run.session_id) == ("failed", None)
        assert len(sessions(world)) == len(ahead)

        # Their own sign-in starts it.
        with world.as_ada():
            world.work.start_run(asked, "scoping")
        running(world, asked, "scoping")


@pytest.mark.parametrize("situation", ["full", "waits"])
def test_a_second_round_that_a_limited_key_asks_for_does_not_wait(engine, situation):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        asked = task(world, project_id, "Two rounds")
        world.move(asked, "scoping")
        before = running(world, asked, "scoping")
        world.move(asked, "ready")
        world.wait(lambda: world.state(before.session_id) == "stopped", "its stop")
        world.host.run_settled()
        _, ahead = in_the_engine(world, situation, project_id)
        prompts = world.told(before.session_id)

        async def resumes() -> Any:
            return await (await world.host.workspace(WS)).runs.resume(before.id)

        with with_a_key(world, *STARTS):
            world.host.run(resumes)
        run = world.wait(
            lambda: (now := world.run_of(asked, "scoping")) and now.error and now,
            "the reason",
        )

        assert (run.id, run.status) == (before.id, "stopped")
        assert "limited key" in run.error
        assert run.error.startswith("Couldn't resume it: there is no free place")
        its_turn(world, ahead)
        assert world.state(before.session_id) == "stopped"
        assert world.told(before.session_id) == prompts


def test_a_restart_starts_nothing_for_a_limited_key(engine):
    with engine(1) as world:
        asked, ahead = in_the_engine(world, "waits")
        with with_a_key(world, *STARTS):
            world.work.move_task(asked, "scoping")
        failed(world, asked, "scoping")

        restarts(world)

        its_turn(world, ahead)
        [run] = runs(world, asked)
        assert (run.status, run.session_id) == ("failed", None)


def restarts(world: World) -> None:
    world.host.stop()
    world.host.start()
    world.wait(lambda: world.host.serving, "the work lease")


@dataclasses.dataclass
class Coordinator:
    """Ada's coordinator of a project, on its account in IAM: `acting` makes its calls, as the work host does."""

    project_id: int
    accounts: AgentAccounts
    name: str
    person: str

    def acting(self) -> contextlib.AbstractContextManager[CallContext]:
        return self.accounts.acting(self.name, SimpleNamespace(by=self.person))

    def switched_off(self) -> None:
        with as_service_account("engine"):
            self.accounts.switch_off(self.name)


def coordinator(world: World) -> Coordinator:
    project_id = project_on(world, REPOSITORY)
    ada = world.people["ada"].id
    accounts = AgentAccounts(world.work._iam())
    name = agent_accounts.coordinator_account_name(
        "org-1", ada, f"project:{project_id}"
    )
    with use_call_context(
        CallContext(principal=service_account("api"), on_behalf_of=user(ada))
    ):
        accounts.switch_on(name, [world.work._project_container(WS, project_id)])
    return Coordinator(project_id, accounts, name, ada)


def started_as(world: World, run: Run) -> tuple[str, str | None, str | None]:
    assert run.session_id is not None, run.error
    session = world.agent.store.get_session(run.session_id)
    return session.owner, session.started_by_name, session.credential


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("situation", ["free", "full", "waits"])
def test_a_coordinator_s_start_is_the_same_with_and_without_a_wait(
    engine, situation, restart
):
    with engine(4 if situation == "free" else 1, logins=True) as world:
        login = on_a_login(world)
        its = coordinator(world)
        asked, ahead = in_the_engine(world, situation, its.project_id)
        callers: list[CallContext] = []
        start = world.agent.start

        def called(**request: Any) -> Any:
            callers.append(current_call_context())
            return start(**request)

        world.agent.start = called  # type: ignore[method-assign]
        with its.acting() as call:
            world.work.move_task(asked, "scoping")
        if ahead:
            waits(world, asked, "scoping", ahead=len(ahead) - 1)
        if restart:
            restarts(world)
        its_turn(world, ahead)

        run = running(world, asked, "scoping")
        assert started_as(world, run) == (its.person, its.name, login)
        made = callers[-1]
        assert (made.principal, made.user) == (call.principal, call.user)
        assert (made.audience, made.scope) == (call.audience, None)
        assert (
            made.delegated_token
        )  # a new one: what a service in another process asks of it


def test_a_start_by_hand_of_a_coordinator_that_waited_begins(engine):
    """It asks for the right to start runs again, as the account for its person."""
    with engine(1, logins=True) as world:
        login = on_a_login(world)
        its = coordinator(world)
        asked, ahead = in_the_engine(world, "full", its.project_id)
        with its.acting():
            world.work.start_run(asked, "scoping")
        waits(world, asked, "scoping", ahead=0)

        its_turn(world, ahead)

        run = running(world, asked, "scoping")
        assert started_as(world, run) == (its.person, its.name, login)


@pytest.mark.parametrize("situation", ["free", "waits"])
def test_a_coordinator_whose_account_may_start_no_agent_starts_none(
    engine, situation, monkeypatch
):
    """Ada may start agents: what the account may never do decides, now and after a wait."""
    never = (*agent_accounts.NEVER_ACTIONS, "agent_session:StartSession")
    monkeypatch.setattr(agent_accounts, "NEVER_ACTIONS", never)
    with engine(4 if situation == "free" else 1, logins=True) as world:
        on_a_login(world)
        its = coordinator(world)
        asked, ahead = in_the_engine(world, situation, its.project_id)
        with its.acting():
            world.work.move_task(asked, "scoping")
        if ahead:
            waits(world, asked, "scoping", ahead=1)
        its_turn(world, ahead)

        assert begun(world, asked).status == "failed"
        assert len(sessions(world)) == len(ahead)


def test_a_coordinator_switched_off_while_its_start_waits_starts_nothing(engine):
    with engine(1, logins=True) as world:
        on_a_login(world)
        its = coordinator(world)
        asked, ahead = in_the_engine(world, "waits", its.project_id)
        with its.acting():
            world.work.move_task(asked, "scoping")
        waits(world, asked, "scoping", ahead=1)

        its.switched_off()
        its_turn(world, ahead)

        run = begun(world, asked)
        assert (run.status, run.error) == ("failed", NO_RIGHT_OF_AN_ACCOUNT)
        assert len(sessions(world)) == len(ahead)


@pytest.mark.parametrize("stored", ["missing", None, {}, {"account": 7, "name": None}])
def test_a_wait_whose_limits_can_not_be_read_starts_nothing(engine, work_store, stored):
    with engine(1) as world:
        asked, ahead = in_the_engine(world, "full")
        world.move(asked, "scoping")
        waiting = waits(world, asked, "scoping", ahead=0)
        world.host.stop()
        broken(work_store, waiting, stored)
        world.host.start()
        world.wait(lambda: world.host.serving, "the work lease")

        its_turn(world, ahead)

        run = begun(world, asked)
        assert (run.id, run.status, run.session_id) == (waiting.id, "failed", None)
        assert run.error == CALLER_NOT_READ
        assert len(sessions(world)) == len(ahead)


# The feature `agent_session`: a real server checks at each start that its person may use it, and it knows the
# workspaces' offers only some seconds after it serves


@pytest.mark.parametrize(
    ("lost", "of", "why"),
    [
        ("nexus:UseFeature", "abi:*/nexus:feature/agent_session", FEATURE_NOT_USABLE),
        ("nexus:UseFeature", "*", NO_FEATURE_TO_START),
        ("agent_session:StartSession", "*", NO_RIGHT),
    ],
)
def test_a_person_who_may_no_longer_start_agents_gets_no_start_after_a_wait(
    engine, lost, of, why
):
    with engine(1) as world:
        asked, ahead = in_the_engine(world, "full")
        world.move(asked, "scoping")
        waits(world, asked, "scoping", ahead=0)

        world.host.run_settled()  # no try is in progress: the next one asks after the change
        world.h.grant(world.people["ada"].id, statement("Deny", [lost], [of]))
        its_turn(world, ahead)

        run = failed(world, asked, "scoping")
        assert (run.error, run.session_id) == (why, None)
        assert len(world.agent.store.list_sessions().items) == len(ahead)


class OffersAreAway(WorkspaceOffers):
    """What can't be read: the workspaces' offers (`offer`), or whether a person may use the feature (`use`). `only`:
    in the workspaces whose name holds it."""

    def __init__(self, iam: Any, what: str = "offer", only: str = "") -> None:
        super().__init__(iam)
        self.what, self.only = what, only
        self.failed = 0  # not `asked`: the base class has it

    def _read(self, what: str, container: str | None) -> None:
        if what == self.what and self.only in (container or ""):
            self.failed += 1
            raise TimeoutError("the offers did not answer")

    def feature_offered(self, container: str | None) -> bool:
        self._read("offer", container)
        return super().feature_offered(container)

    def caller_may_use(self, container: str | None) -> bool:
        self._read("use", container)
        return super().caller_may_use(container)


@pytest.mark.parametrize("away", ["not registered", "offer", "use"])
def test_a_restart_keeps_every_wait_until_the_offers_are_known(engine, away):
    """The queue opens before the host of the engine registers its offers. A check that is not there yet, or that can't
    be made, says no to nobody: each start, and a second round, keeps its position."""
    with engine(1, logins=True) as world:
        login = on_a_login(world)
        project_id = project_on(world, REPOSITORY)
        again = task(world, project_id, "Again")
        first_round = second_round(world, again)
        ahead = holds_the_place(world, project_id)
        queue = [again, *(task(world, project_id, title) for title in ("Two", "Three"))]
        kept = []
        for position, task_id in enumerate(queue):
            world.move(task_id, "scoping")
            kept.append(waits(world, task_id, "scoping", position).id)
        assert kept[0] == first_round.id
        offers = world.agent.offers
        world.host.stop()
        world.agent.offers = (
            None if away == "not registered" else OffersAreAway(world.h.iam, away)
        )
        tries = tried(world)
        world.host.start()
        world.wait(lambda: world.host.serving, "the work lease")
        its_turn(world, ahead)
        world.wait(lambda: tries, "a try of the queue")
        world.host.run_settled()
        for position, task_id in enumerate(queue):
            assert waits(world, task_id, "scoping", position).id == kept[position]

        world.agent.register_offer_check(offers)
        world.host.place_free()  # or its next look for a place, after 30 seconds at most

        for task_id, run_id in zip(queue, kept, strict=True):
            begins = running(world, task_id, "scoping")
            assert (begins.id, credential_of(world, begins)) == (run_id, login)
            assert (begins.session_id == first_round.session_id) is (task_id == again)
            stops(world, begins)


def second_round(world: World, task_id: int) -> Run:
    """The first round of the scoping agent, ended: the next one resumes its session."""
    world.move(task_id, "scoping")
    first = running(world, task_id, "scoping")
    session_id = first.session_id
    assert session_id is not None
    world.move(task_id, "ready")
    world.wait(lambda: world.state(session_id) == "stopped", "the first round")
    return first


def holds_the_place(world: World, project_id: int) -> list[tuple[int, Run]]:
    task_id = task(world, project_id, "Before")
    world.move(task_id, "scoping")
    return [(task_id, running(world, task_id, "scoping"))]


def tried(world: World) -> list[str]:
    """The starts and the resumes that the agent session service is asked for from now on."""
    asked: list[str] = []
    start, resume, prompt = world.agent.start, world.agent.resume, world.agent.prompt

    def counted(name: str, call: Any) -> Any:
        def do(*args: Any, **options: Any) -> Any:
            asked.append(name)
            return call(*args, **options)

        return do

    world.agent.start = counted("start", start)  # type: ignore[method-assign]
    world.agent.resume = counted("resume", resume)  # type: ignore[method-assign]
    world.agent.prompt = counted("prompt", prompt)  # type: ignore[method-assign]
    return asked


@pytest.mark.parametrize("away", ["offer", "use"])
def test_a_workspace_whose_offer_can_not_be_read_stops_no_other(engine, away):
    with engine(1) as world:
        ada = world.people["ada"]
        other = world.h.register("ws-2")
        world.h.attach("builtin.admin", ada.id, other)
        uses_the_features(world.h, ada.id, other)
        here = project_on(world, REPOSITORY)
        with world.as_ada():
            there = world.work.create_project("ws-2", NewProject("app")).id
        ahead = holds_the_place(world, here)
        first, next_one = task(world, there, "Two"), task(world, here, "Three")
        kept = []
        for position, task_id in enumerate((first, next_one)):
            world.move(task_id, "scoping")
            kept.append(waits(world, task_id, "scoping", position).id)
        offers = world.agent.offers
        world.agent.offers = OffersAreAway(world.h.iam, away, only="workspace/ws-2")

        its_turn(world, ahead)

        begins = running(world, next_one, "scoping")
        assert begins.id == kept[1]
        assert waits(world, first, "scoping", ahead=0).id == kept[0]

        world.agent.register_offer_check(offers)
        stops(world, begins)
        assert running(world, first, "scoping").id == kept[0]


@pytest.mark.parametrize("away", ["offer", "use"])
def test_a_second_round_that_waits_outlives_an_offer_that_can_not_be_read(engine, away):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        asked = task(world, project_id, "Again")
        first = second_round(world, asked)
        ahead = holds_the_place(world, project_id)
        world.move(asked, "scoping")
        waits(world, asked, "scoping", ahead=0)
        offers = world.agent.offers
        world.agent.offers = not_read = OffersAreAway(world.h.iam, away)

        its_turn(world, ahead)
        world.wait(lambda: not_read.failed, "a read of the offer")
        world.host.run_settled()
        assert waits(world, asked, "scoping", ahead=0).id == first.id

        world.agent.register_offer_check(offers)
        world.host.place_free()
        begins = running(world, asked, "scoping")
        assert (begins.id, begins.session_id) == (first.id, first.session_id)
