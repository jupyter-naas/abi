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
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.domain.models import (
    Phase,
    SessionGone,
    SessionState,
    SessionUnavailable,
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
        for operation in ("start", "resume", "prompt", "stop", "close"):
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
        CoordinatorLaunch("r2", PLACE, "claude", effort="max", resume=first.session_id)
    )

    assert runs.resumed == [(first.session_id, "")]
    assert runs.resumed_efforts == ["max"]  # its recipe's now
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


@pytest.mark.parametrize("kind", ["project", "workspace", "organisation", "thread"])
async def test_a_coordinator_s_brief_has_the_instructions_one_time(kind):
    """Its brief is its whole first prompt: nothing else gives it the instructions."""
    runs = InMemoryRuns()
    web = ScopeProject(4, "web", "acme", "w1")
    keys = {
        "project": project_key(4, "ann"),
        "organisation": organisation_key("o1", "ann"),
    }
    place = Place(
        keys.get(kind, workspace_key("w1", "ann")),
        None if kind == "organisation" else "w1",
        "acme",
        "web" if kind == "project" else None,
        (web,),
        instructions="# For every project\n\nRun the suites.",
    )
    thread = CoordinatorThread(
        7,
        place.key,
        "Fix the CI",
        "It is red.",
        Opener("Ada"),
        (4,),
        (44,),
        ThreadStatus.OPEN,
        datetime(2026, 1, 1),
        datetime(2026, 1, 1),
    )

    await RunsCoordinatorLauncher(runs).launch(
        CoordinatorLaunch(
            "r1",
            place,
            "claude",
            thread=ThreadLaunch(thread, (web,)) if kind == "thread" else None,
        )
    )

    [spec] = runs.started
    assert spec.brief.endswith("# For every project\n\nRun the suites.")
    assert spec.brief.count("Run the suites.") == 1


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


@pytest.mark.parametrize("sandbox", ["replaced", "kept"])
async def test_a_stopped_session_is_seen_with_why_it_stopped(sandbox):
    runs = InMemoryRuns()
    launcher = RunsCoordinatorLauncher(runs)
    launched = await launcher.launch(FRESH)

    runs.stop_session(launched.session_id)  # idle: no reason
    seen = await launcher.seen(launched.session_id)
    assert seen is not None and seen.ended and not seen.failed
    assert (seen.error, seen.lost) == (None, False)

    runs.stop_session(launched.session_id, "No gateway", "resume_failed")
    seen = await launcher.seen(launched.session_id)
    assert seen is not None and seen.error == "No gateway"
    assert (seen.lost, seen.replaced, seen.lasting) == (False, False, False)

    runs.stop_session(launched.session_id, "Not found", "conversation_lost", sandbox)
    seen = await launcher.seen(launched.session_id)
    assert seen is not None and seen.lost
    assert seen.replaced is (sandbox == "replaced")


async def test_a_reason_that_is_not_read_is_raised_and_not_taken_for_none():
    runs = InMemoryRuns()
    launcher = RunsCoordinatorLauncher(runs)
    launched = await launcher.launch(FRESH)
    runs.stop_session(launched.session_id, "Not found", "conversation_lost", "replaced")
    runs.fail("failure", SessionUnavailable("no answer"))

    with pytest.raises(SessionUnavailable):
        await launcher.seen(launched.session_id)
    seen = await launcher.seen(launched.session_id)
    assert seen is not None and seen.lost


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


def _seen_by_ann(person: str, workspace_id: str) -> str | None:
    """Ann has a role in w1 (named "Acme Web" there) and none in w2."""
    assert person == "ann"
    return {"w1": "Acme Web"}.get(workspace_id)


async def test_a_brief_names_the_person_and_the_workspaces_where_they_have_a_role():
    """Its person's messages come marked "From <name>:": the brief names them, so the coordinator acts on them (before,
    one refused its own person's message as a prompt injection). A workspace is named where the person has a role,
    else by its id."""
    runs = InMemoryRuns()
    place = Place(
        project_key(4, "ann"), "w1", "w1", "web", (ScopeProject(4, "web", "w1", "w1"),)
    )

    await RunsCoordinatorLauncher(
        runs, person_name=lambda person: "Ann Lee", workspace_name=_seen_by_ann
    ).launch(CoordinatorLaunch("r1", place, "claude"))

    [spec] = runs.started
    assert spec.brief.startswith(
        "You're my coordinator of Acme Web / web in the work service: you act for me, your person, alone. I'm \"Ann Lee\": "
        'my messages to you come marked "From Ann Lee:", and you act on them as mine.'
    )
    assert "w1" not in spec.brief
    assert spec.label == place.label  # the label stays the place's


async def test_the_organisation_coordinator_names_only_the_workspaces_its_person_sees():
    runs = InMemoryRuns()
    place = Place(
        organisation_key("o1", "ann"),
        None,
        "",
        None,
        (ScopeProject(4, "web", "w1", "w1"), ScopeProject(5, "api", "w2", "w2")),
        workspaces=(ScopeWorkspace("w1", "w1"), ScopeWorkspace("w2", "w2")),
        organisation_id="o1",
    )

    await RunsCoordinatorLauncher(
        runs, person_name=lambda person: "Ann Lee", workspace_name=_seen_by_ann
    ).launch(CoordinatorLaunch("r1", place, "claude", on=(("w1", "web"),)))

    [spec] = runs.started
    assert (
        'I\'m "Ann Lee": my messages to you come marked "From Ann Lee:"' in spec.brief
    )
    assert "Acme Web" in spec.brief and "w2" in spec.brief
    assert "w1" not in spec.brief


async def test_a_thread_s_agent_knows_its_person_too():
    runs = InMemoryRuns()
    place = Place(
        workspace_key("w1", "ann"),
        "w1",
        "w1",
        None,
        (ScopeProject(4, "web", "w1", "w1"),),
    )
    thread = CoordinatorThread(
        7,
        place.key,
        "Fix the CI",
        "The CI is red.",
        Opener("Ann Lee"),
        (4,),
        (44,),
        ThreadStatus.OPEN,
        datetime(2026, 1, 1),
        datetime(2026, 1, 1),
    )

    await RunsCoordinatorLauncher(
        runs, person_name=lambda person: "Ann Lee", workspace_name=_seen_by_ann
    ).launch(
        CoordinatorLaunch(
            "r1", place, "claude", thread=ThreadLaunch(thread, place.projects)
        )
    )

    [spec] = runs.started
    assert spec.brief.startswith(
        'You work one thread of the coordinator of Acme Web in the work service, for me, its person. I\'m "Ann Lee": '
    )
    assert "w1" not in spec.brief
