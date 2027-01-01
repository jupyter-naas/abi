"""What is asked again right before an act that waited (`IAMClearance`), from end to end: a start from the queue, a
schedule and a merge, after the person lost the right to Work, and after a platform administrator stopped all agents."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import AgentsStoppedError
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.roles import PLATFORM_ADMIN
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.work.host import (
    landing_host_test,
    places_end_to_end_test,
)
from naas_abi_core.services.work.host.clearance import (
    NO_FEATURE_TO_LAND,
    NO_FEATURE_TO_START,
    NO_RIGHT_TO_LAND,
    NO_RIGHT_TO_START,
    NOT_READ,
    STOP_NOT_READ,
    STOPPED,
    IAMClearance,
)
from naas_abi_core.services.work.host.landing_host_test import (
    WS as LANDING_WS,
)
from naas_abi_core.services.work.host.landing_host_test import (
    CheckState,
    PullCheck,
    wait_for,
)
from naas_abi_core.services.work.host.landing_host_test import (
    project_on as landing_project,
)
from naas_abi_core.services.work.host.places_end_to_end_test import (
    REPOSITORY,
    failed,
    running,
    sessions,
    stops,
    task,
    waits,
)
from naas_abi_core.services.work.runs.domain.models import CLEAR, Cleared
from naas_abi_core.services.work.tests.caps import cap_statements
from naas_abi_core.services.work.tests.landing_world import WS, World, project_on
from naas_abi_core.services.work.WorkPorts import NewSchedule, NewTask

REPO = "acme/web"
# The fixtures: the host with agent sessions, and the one with a forge alone.
engine = places_end_to_end_test.engine
world = landing_host_test.world


# The person's limits: a cap of the service, and a feature denied


def capped(h: Any, person: str, workspace: str) -> None:
    """`service:work` at `read`, as Access > Services writes it."""
    with as_service_account("engine"):
        cap = h.iam.create_policy(
            f"cap-{person}",
            {"version": "2026-10-13", "statements": cap_statements("read")},
        )
        h.iam.attach_policy(cap.id, person, workspace)


def no_work(h: Any, person: str, workspace: str) -> None:
    """The `work` feature, denied to the person."""
    switch = ["${scope}/nexus:feature/work"]
    h.grant(person, statement("Deny", ["nexus:UseFeature"], switch), scope=workspace)


LIMITS = [
    pytest.param(capped, NO_RIGHT_TO_START, NO_RIGHT_TO_LAND, id="capped"),
    pytest.param(no_work, NO_FEATURE_TO_START, NO_FEATURE_TO_LAND, id="no-feature"),
]


def limit(world: World, how: Any) -> None:
    """Takes it away. A try of the queue that asked before has ended then: it found no free place."""
    how(world.h, world.people["ada"].id, world.h.register(WS))
    world.host.run_settled()


def unread(world: World, name: str = "check") -> Any:
    """IAM does not answer, until the block ends."""

    @contextlib.contextmanager
    def block() -> Any:
        authorizer = world.h.iam.authorizer

        def fails(*_: Any, **__: Any) -> Any:
            raise RuntimeError("the store is down")

        setattr(authorizer, name, fails)
        try:
            yield
        finally:
            delattr(authorizer, name)

    return block()


def admin_of_the_platform(world: Any) -> Any:
    root = world.h.user("root")
    world.h.attach(PLATFORM_ADMIN, root.id)
    return lambda: use_call_context(
        CallContext(principal=service_account("api"), on_behalf_of=user(root.id))
    )


def ticks(world: World) -> Any:
    at = datetime.now(UTC) + timedelta(minutes=2)
    ticked = world.host.run_tick(at)
    world.host.run_settled()
    return ticked


def titles(world: World, project_id: int) -> list[tuple[str, str]]:
    async def board(work: Any) -> list[tuple[str, str]]:
        tasks = await work.board.tasks(project_id)
        return sorted((t.title, t.stage) for t in tasks)

    return world.work._in(WS, board)


# A start that waited


@pytest.mark.parametrize("again", [False, True], ids=["start", "resume"])
@pytest.mark.parametrize("how,reason,_land", LIMITS)
def test_a_start_that_waited_asks_for_the_limits_again(
    engine, how, reason, _land, again
):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        second = task(world, project_id, "Two")
        if again:
            world.move(second, "scoping")
            before = running(world, second, "scoping")
            world.move(second, "ready")
            world.wait(lambda: world.state(before.session_id) == "stopped", "its stop")
        first = task(world, project_id, "One")
        world.move(first, "scoping")
        holder = running(world, first, "scoping")
        world.move(second, "scoping")
        waits(world, second, "scoping", ahead=0)
        made = len(sessions(world))

        limit(world, how)
        with as_service_account("engine"):
            world.agent.stop(holder.session_id)

        async def of_second(work: Any) -> Any:
            return (await work.runs._runs.of_task(second))[-1]

        over = world.wait(
            lambda: (
                (run := world.work._in(WS, of_second)).status
                not in ("waiting", "starting")
                and run
            ),
            "the end of its wait",
        )
        assert reason in (over.error or "")
        assert over.status == ("stopped" if again else "failed")
        if not again:
            assert over.session_id is None
        assert world.agent.runner.live_count() == 0
        assert len(list(world.agent.store.list_sessions().items)) == made


def test_a_start_by_hand_that_waited_needs_the_feature_too(engine):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        first, second = task(world, project_id, "One"), task(world, project_id, "Two")
        world.move(first, "scoping")
        holder = running(world, first, "scoping")
        with world.as_ada():
            world.work.start_run(second, "build")
        waits(world, second, "build", ahead=0)
        limit(world, no_work)
        stops(world, holder)
        assert failed(world, second, "build").error == NO_FEATURE_TO_START


def test_a_start_whose_limits_are_not_read_keeps_its_place_in_the_queue(engine):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        first, second = task(world, project_id, "One"), task(world, project_id, "Two")
        world.move(first, "scoping")
        holder = running(world, first, "scoping")
        world.move(second, "scoping")
        waiting = waits(world, second, "scoping", ahead=0)
        with unread(world):
            with as_service_account("engine"):
                world.agent.runner.stop_agent(
                    world.agent.store.get_session(holder.session_id), "ada"
                )
            for _ in range(3):
                world.host.place_free()
                world.host.run_settled()

            async def of_second(work: Any) -> Any:
                return (await work.runs._runs.of_task(second))[-1]

            assert world.work._in(WS, of_second).status == "waiting"
            assert world.agent.runner.live_count() == 0
        world.host.place_free()
        assert running(world, second, "scoping").id == waiting.id


# A schedule


def scheduled(world: World, project_id: int) -> int:
    world.host.bind_access(world.work.owner_access(), world.work._revision())
    with world.as_ada():
        return world.work.create_schedule(
            project_id, NewSchedule("Nightly", "* * * * *", "UTC", stage="in_progress")
        ).id


@pytest.mark.parametrize("how,_start,_land", LIMITS)
def test_a_schedule_of_a_person_who_may_not_use_work_makes_no_task(
    engine, how, _start, _land
):
    with engine(1) as world:
        # Before the workspace is composed, as `WorkService._build_host` binds it.
        world.host.bind_access(world.work.owner_access(), world.work._revision())
        project_id = project_on(world, REPOSITORY)
        schedule = scheduled(world, project_id)
        limit(world, how)
        with world.as_ada(), pytest.raises(PermissionDeniedError):
            if how is no_work:
                world.work._require_work_feature(WS)
            world.work.create_task(project_id, NewTask("by hand"))

        ticks(world)

        assert titles(world, project_id) == []
        assert world.agent.runner.live_count() == 0

        async def stored(work: Any) -> Any:
            return await work.schedules.schedule(schedule)

        assert world.work._in(WS, stored).paused


def test_a_schedule_whose_owner_is_not_read_fires_later(engine):
    with engine(1) as world:
        world.host.bind_access(world.work.owner_access(), world.work._revision())
        project_id = project_on(world, REPOSITORY)
        schedule = scheduled(world, project_id)
        with unread(world):
            # The stop of all agents is read through IAM too: nothing is tried.
            assert ticks(world).held
        check = world.host._clearance.agents
        world.host._clearance.agents = clear  # the switch is read, its owner is not
        with unread(world):
            assert ticks(world).failed == 1
        world.host._clearance.agents = check
        assert titles(world, project_id) == []

        async def stored(work: Any) -> Any:
            return await work.schedules.schedule(schedule)

        assert not world.work._in(WS, stored).paused
        later = datetime.now(UTC) + timedelta(minutes=5)
        assert world.host.run_tick(later).fired == 1
        world.host.run_settled()
        [(title, stage)] = titles(world, project_id)
        assert title.startswith("Nightly") and stage == "in_progress"


async def clear() -> Cleared:
    return CLEAR


# The stop of all agents


def test_a_stop_of_all_agents_holds_the_queue_and_the_schedules(engine):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        scheduled(world, project_id)
        first, second = task(world, project_id, "One"), task(world, project_id, "Two")
        world.move(first, "in_progress")
        session = world.working(first)  # in a long turn
        world.move(second, "scoping")
        waiting = waits(world, second, "scoping", ahead=0)
        root = admin_of_the_platform(world)
        before = titles(world, project_id)

        with root():
            assert world.agent.stop_all_agents("A leaked key").ended == 1

        def nothing_goes_on() -> None:
            for _ in range(3):
                world.host.place_free()
                assert ticks(world).held
                world.agent.runner.check_standing()
            assert world.agent.runner.live_count() == 0
            assert world.state(session) == "stopped"
            assert waits(world, second, "scoping", ahead=0).id == waiting.id
            assert titles(world, project_id) == before

        nothing_goes_on()
        ended = world.run_of(first, "build")
        assert ended.status != "running"
        # A prompt by hand says why it does not take place.
        with world.as_ada(), pytest.raises(AgentsStoppedError):
            world.agent.prompt(session, "text")

        # A restart of both services: it still holds.
        world.host.stop()
        world.agent.stop_runner()
        world.agent.start_runner("engine-2")
        world.host.start()
        world.wait(lambda: world.host.serving, "the work lease")
        nothing_goes_on()

        with root():
            world.agent.allow_agents_again()
        world.host.place_free()
        assert running(world, second, "scoping").id == waiting.id
        assert world.state(session) == "stopped"  # not by itself
        assert ticks(world).fired == 1


def test_a_stop_that_is_not_read_holds_them_too(engine):
    with engine(1) as world:
        project_id = project_on(world, REPOSITORY)
        scheduled(world, project_id)
        store = world.agent.store

        def fails() -> Any:
            raise RuntimeError("the store is down")

        store.get_agents_stop = fails  # type: ignore[method-assign]
        assert ticks(world).held
        assert titles(world, project_id) == []
        del store.get_agents_stop
        assert ticks(world).fired == 1


# A landing that waits for its checks


def waiting_for_checks(world: Any) -> tuple[int, int]:
    """A task in Done, whose pull request waits for a check: its id, and the pull request's number."""
    project_id = landing_project(world, REPO)
    card = world.built_task(project_id, REPO)
    admin = world.people["admin"]
    with world.h.as_(admin):
        world.work.move_task(card.id, "qa")
    none = SimpleNamespace(number=None, waiting=None)
    wait_for(lambda: (world.landing(card.id).pull_request or none).number is not None)
    number = world.landing(card.id).pull_request.number
    checks(world, number, CheckState.PENDING)
    with world.h.as_(admin):
        world.work.move_task(card.id, "done")
    wait_for(lambda: (world.landing(card.id).landing or none).waiting is not None)
    return card.id, number


def checks(world: Any, number: int, state: CheckState) -> None:
    world.forge.set_checks(REPO, number, [PullCheck("ci", state, None)])


def landing_of(world: Any, task_id: int) -> Any:
    async def read(work: Any) -> Any:
        return await work.landing.landing(task_id)

    return world.work._in(LANDING_WS, read)


def ends(world: Any, task_id: int) -> Any:
    wait_for(lambda: landing_of(world, task_id).status in ("landed", "failed"))
    return landing_of(world, task_id)


@pytest.mark.parametrize("restart", [False, True], ids=["", "restart"])
@pytest.mark.parametrize("how,_start,reason", LIMITS)
def test_a_landing_that_waits_for_its_checks_asks_for_the_limits_again(
    world, how, _start, reason, restart
):
    task_id, number = waiting_for_checks(world)
    how(world.h, world.people["admin"].id, world.workspace)
    if restart:
        world.restart()
    checks(world, number, CheckState.PASSING)

    ended = ends(world, task_id)

    assert (ended.status, ended.error) == ("failed", reason)
    assert world.forge.proposal(REPO, number).state == "open"


def test_a_landing_whose_limits_are_not_read_waits_and_then_lands(world):
    task_id, number = waiting_for_checks(world)
    with unread(world):
        checks(world, number, CheckState.PASSING)
        wait_for(lambda: landing_of(world, task_id).waiting == NOT_READ)
        assert world.forge.proposal(REPO, number).state == "open"
    assert ends(world, task_id).status == "landed"
    assert world.forge.proposal(REPO, number).state == "merged"


def test_a_merge_whose_limits_alone_are_not_read_waits(world):
    task_id, number = waiting_for_checks(world)
    clearance = world.host._clearance
    place = clearance._place

    def fails(_task_id: int) -> Any:
        raise RuntimeError("the store is down")

    clearance._place = fails
    checks(world, number, CheckState.PASSING)
    wait_for(lambda: landing_of(world, task_id).waiting == NOT_READ)
    assert world.forge.proposal(REPO, number).state == "open"
    clearance._place = place
    assert ends(world, task_id).status == "landed"


@pytest.mark.parametrize("stop", ["stopped", "not read"])
def test_a_stop_of_all_agents_holds_a_merge(world, stop):
    told: list[Any] = [SimpleNamespace(stopped=True)]
    if stop == "not read":
        told = []  # the read fails

    def read() -> Any:
        return told[0]

    world.host.stop()
    clearance = world.work.clearance()
    clearance._agents_stop = read
    # (The world's service has no agent sessions: the switch is this one.)
    world.host.bind_clearance(clearance)
    world.host.start()
    wait_for(lambda: world.host.serving)
    task_id, number = waiting_for_checks(world)
    checks(world, number, CheckState.PASSING)
    why = STOPPED if stop == "stopped" else STOP_NOT_READ
    wait_for(lambda: landing_of(world, task_id).waiting == why)
    assert world.forge.proposal(REPO, number).state == "open"

    told[:] = [SimpleNamespace(stopped=False)]
    assert ends(world, task_id).status == "landed"


# The answers themselves


class Allows:
    """IAM's authorizer: it allows these actions, and records who asked."""

    def __init__(self, *actions: str) -> None:
        self.actions = actions
        self.asked: list[tuple[Any, ...]] = []

    def check(self, context: Any, action: str, resource: str) -> Any:
        self.asked.append((context.principal.id, context.on_behalf_of, action))
        return SimpleNamespace(allowed=action in self.actions)


def clearance(*actions: str) -> tuple[IAMClearance, Any]:
    iam: Any = Allows(*actions)
    return IAMClearance(lambda _id: ("task", "switch"), iam, None), iam


@pytest.mark.parametrize(
    "right", ["work:StartRun", "work:MoveTask", "work:CreateTask", "work:ApproveStage"]
)
def test_one_of_the_rights_that_start_an_agent_is_enough(right):
    asked, _iam = clearance("nexus:UseFeature", right)
    with use_call_context(CallContext(principal=user("usr_a"))):
        answer = asyncio.run(asked.start(7))
    assert (answer.refused, answer.held) == (None, None)


def test_an_account_that_acts_for_a_person_is_asked_as_that_person():
    asked, iam = clearance("nexus:UseFeature", "work:LandTask")
    context = CallContext(
        principal=service_account("work/agent"), on_behalf_of=user("usr_a")
    )
    with use_call_context(context):
        assert asyncio.run(asked.merge(7)).refused is None
    assert {(who, other) for who, other, _ in iam.asked} == {("usr_a", None)}


def test_an_account_for_no_person_needs_the_right_and_no_feature():
    asked, _iam = clearance("work:LandTask")
    with use_call_context(CallContext(principal=service_account("module/acme"))):
        assert asyncio.run(asked.merge(7)).refused is None
        assert asyncio.run(asked.start(7)).refused == NO_RIGHT_TO_START


def test_the_switch_is_read_as_the_engine():
    from naas_abi_core.engine.call_context import current_call_context

    seen: list[str] = []

    def stop() -> Any:
        seen.append(str(current_call_context().principal.name))
        return SimpleNamespace(stopped=False)

    asked = IAMClearance(lambda _id: ("task", "switch"), None, stop)
    with use_call_context(CallContext(principal=user("usr_a"))):
        assert asyncio.run(asked.agents()).held is None
        assert asyncio.run(asked.start(7)).held is None
    assert seen == ["engine", "engine"]
