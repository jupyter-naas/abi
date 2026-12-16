from datetime import datetime

import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_launcher_contract import (
    FRESH,
    PLACE,
    CoordinatorLauncherContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.runs_coordinator_launcher import (
    RunsCoordinatorLauncher,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorLaunch,
    CoordinatorThread,
    NotDelivered,
    Opener,
    Place,
    ResumeRefused,
    ScopeProject,
    ScopeWorkspace,
    StartRefused,
    ThreadLaunch,
    ThreadStatus,
    organisation_key,
    workspace_key,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.domain.models import (
    Phase,
    SessionGone,
    SessionState,
)

pytestmark = pytest.mark.anyio


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class Unanswered(InMemoryRuns):
    def __init__(self) -> None:
        super().__init__()
        for operation in ("start", "resume", "prompt", "stop"):
            self.fail(operation, "the agent session service did not answer")


class TestRunsCoordinatorLauncher(CoordinatorLauncherContract):
    @pytest.fixture
    def make(self):
        return lambda answers=True: RunsCoordinatorLauncher(
            InMemoryRuns() if answers else Unanswered()
        )


async def test_a_coordinator_is_an_agent_session_on_no_task_with_its_brief():
    runs = InMemoryRuns()

    await RunsCoordinatorLauncher(runs).launch(FRESH)

    [spec] = runs.started
    assert (
        spec.run_id,
        spec.task_id,
        spec.project_id,
        spec.workspace_id,
        spec.phase,
        spec.agent,
    ) == (
        "r1",
        None,
        4,
        "w1",
        Phase.COORDINATOR,
        "coordinator",
    )
    assert (spec.preset.provider, spec.preset.model, spec.preset.effort) == (
        "claude",
        "opus",
        "high",
    )
    assert spec.label == "Coordinator · acme/web"
    assert "my coordinator of acme / web" in spec.brief


async def test_a_resumed_coordinator_gets_no_brief():
    runs = InMemoryRuns()
    launcher = RunsCoordinatorLauncher(runs)
    first = await launcher.launch(FRESH)

    await launcher.launch(
        CoordinatorLaunch("r2", PLACE, "claude", resume=first.session_id)
    )

    assert runs.resumed == [(first.session_id, "")]
    assert len(runs.started) == 1


async def test_the_organisation_coordinator_s_brief_names_its_workspaces_and_the_coordinators_on():
    runs = InMemoryRuns()
    place = Place(
        organisation_key("o1", "ann"),
        None,
        "",
        None,
        (ScopeProject(4, "web", "acme", "w1"),),
        workspaces=(ScopeWorkspace("w1", "acme"), ScopeWorkspace("w2", "globex")),
        organisation_id="o1",
    )

    await RunsCoordinatorLauncher(runs).launch(
        CoordinatorLaunch("r1", place, "claude", on=(("acme", "web"),))
    )

    [spec] = runs.started
    assert (spec.workspace_id, spec.project_id, spec.organisation_id) == (
        None,
        None,
        "o1",
    )
    assert spec.label == "Organisation coordinator"
    assert "acme" in spec.brief and "globex" in spec.brief


async def test_a_thread_s_agent_gets_the_thread_s_brief():
    runs = InMemoryRuns()
    place = Place(
        workspace_key("w1", "ann"),
        "w1",
        "acme",
        None,
        (ScopeProject(4, "web", "acme", "w1"),),
    )
    thread = CoordinatorThread(
        7,
        place.key,
        "Fix the CI",
        "The CI is red since this morning.",
        Opener("Ada"),
        (4,),
        (44,),
        ThreadStatus.OPEN,
        datetime(2026, 1, 1),
        datetime(2026, 1, 1),
    )

    await RunsCoordinatorLauncher(runs).launch(
        CoordinatorLaunch(
            "r1", place, "claude", thread=ThreadLaunch(thread, place.projects)
        )
    )

    [spec] = runs.started
    assert spec.label == "Thread · Fix the CI"
    assert (
        "Fix the CI" in spec.brief and "The CI is red since this morning." in spec.brief
    )


async def test_a_prompt_to_a_session_waiting_at_a_request_takes_nothing():
    runs = InMemoryRuns()
    launcher = RunsCoordinatorLauncher(runs)
    launched = await launcher.launch(FRESH)
    runs.set_state(launched.session_id, SessionState.WAITING)

    assert await launcher.brief(launched.session_id, "Task 44 is blocked") is False
    assert (await launcher.seen(launched.session_id)).blocked


async def test_a_state_keeps_the_time_it_was_first_seen_and_a_prompt_starts_a_turn():
    runs, clock = InMemoryRuns(), Clock()
    launcher = RunsCoordinatorLauncher(runs, clock)
    launched = await launcher.launch(FRESH)
    runs.set_state(launched.session_id, SessionState.IDLE)
    clock.now = 110.0
    assert (await launcher.seen(launched.session_id)).since == 110.0
    clock.now = 120.0
    assert (await launcher.seen(launched.session_id)).since == 110.0

    await launcher.brief(launched.session_id, "Task 44 is blocked")
    clock.now = 130.0
    runs.set_state(launched.session_id, SessionState.IDLE)

    seen = await launcher.seen(launched.session_id)
    assert (seen.state, seen.since) == (SessionState.IDLE, 130.0)


async def test_a_failure_of_the_service_says_why():
    runs = InMemoryRuns()
    runs.fail("start", "no sandbox is free")

    with pytest.raises(StartRefused, match="no sandbox is free"):
        await RunsCoordinatorLauncher(runs).launch(FRESH)
    launcher = RunsCoordinatorLauncher(runs)
    launched = await launcher.launch(FRESH)
    runs.fail("prompt", "the session is gone")
    with pytest.raises(NotDelivered, match="the session is gone"):
        await launcher.brief(launched.session_id, "hello")


async def test_a_resume_of_a_session_that_is_gone_is_refused_as_such():
    """Closed or failed: its conversation can't be resumed (`ResumeRefused`), and the coordinator starts a new one."""
    runs = InMemoryRuns()
    launcher = RunsCoordinatorLauncher(runs)
    first = await launcher.launch(FRESH)
    runs.fail("resume", SessionGone(f"Session {first.session_id} is failed"))

    with pytest.raises(ResumeRefused, match="is failed"):
        await launcher.launch(
            CoordinatorLaunch("r2", PLACE, "claude", resume=first.session_id)
        )


async def test_a_failed_session_is_seen_with_why_it_failed():
    """Its agent never started (no login of its person can run it): the coordinator's state says why."""
    runs = InMemoryRuns()
    launcher = RunsCoordinatorLauncher(runs)
    launched = await launcher.launch(FRESH)
    runs.fail_session(
        launched.session_id, "No login of yours can run this profile", "no_credential"
    )

    seen = await launcher.seen(launched.session_id)

    assert seen is not None and seen.failed and seen.lasting
    assert seen.error == "No login of yours can run this profile"
