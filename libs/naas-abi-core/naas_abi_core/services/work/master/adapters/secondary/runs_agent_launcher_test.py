import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.adapters.contracts.agent_launcher_contract import (
    FRESH,
    AgentLauncherContract,
)
from naas_abi_core.services.work.master.adapters.secondary.runs_agent_launcher import (
    RunsAgentLauncher,
)
from naas_abi_core.services.work.master.domain.models import (
    AgentState,
    MasterFor,
    MasterKind,
    MasterLaunch,
    SeenAgent,
    StartRefused,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.domain.models import (
    InstructionLayer,
    InstructionLevel,
    Phase,
    ProjectInfo,
    SessionState,
    SessionUnavailable,
)

pytestmark = pytest.mark.anyio

LAYERS = (
    InstructionLayer(InstructionLevel.ORGANISATION, "", "Write in plain English."),
    InstructionLayer(InstructionLevel.PROJECT, "web", "Run the tests before you push."),
)
WEB = ProjectInfo(4, "web", "acme", LAYERS, workspace_id="w1")
FOR_ACME = MasterFor(
    MasterKind.WORKSPACE, "w1", "Coordinator · acme", "the acme coordinator", "ann"
)


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class Projects:
    async def project(self, project_id: int) -> ProjectInfo:
        if project_id != WEB.id:
            raise LookupError(f"No project {project_id}")
        return WEB


class Unanswered(InMemoryRuns):
    def __init__(self) -> None:
        super().__init__()
        for operation in ("start", "resume", "prompt", "stop"):
            self.fail(operation, "the agent session service did not answer")


class TestRunsAgentLauncher(AgentLauncherContract):
    @pytest.fixture
    def make(self):
        return lambda answers=True: RunsAgentLauncher(
            InMemoryRuns() if answers else Unanswered(), Projects()
        )


async def test_a_fresh_master_is_an_agent_session_on_no_task_in_its_project_with_its_brief():
    runs = InMemoryRuns()

    await RunsAgentLauncher(runs, Projects()).launch(FRESH)

    [spec] = runs.started
    assert (
        spec.run_id,
        spec.task_id,
        spec.project_id,
        spec.workspace_id,
        spec.phase,
        spec.agent,
        spec.label,
    ) == (
        "r1",
        None,
        4,
        "w1",
        Phase.MASTER,
        "master",
        "Master",
    )
    assert (spec.preset.provider, spec.preset.model, spec.preset.effort) == (
        "claude",
        "opus",
        "high",
    )
    assert (
        "You're my Master in the work service" in spec.brief
        and "acme / web" in spec.brief
    )
    assert (
        spec.brief.count("Write in plain English.") == 1
        and spec.brief.count("Run the tests before you push.") == 1
    )


async def test_a_resumed_master_picks_its_conversation_up_without_a_brief():
    runs = InMemoryRuns()
    launcher = RunsAgentLauncher(runs, Projects())
    first = await launcher.launch(FRESH)
    await launcher.stop(first.session_id)

    for effort in (None, "low"):
        await launcher.launch(
            MasterLaunch("r2", 4, "claude", effort=effort, resume=first.session_id)
        )

    assert runs.resumed == [(first.session_id, "")] * 2 and len(runs.started) == 1
    # Its settings' effort now: none (its profile's own), then another one.
    assert runs.resumed_efforts == ["", "low"]


async def test_a_coordinator_s_master_is_told_whom_it_works_for_and_why():
    runs = InMemoryRuns()
    launch = MasterLaunch(
        "r3",
        4,
        "claude",
        coordinator=FOR_ACME,
        request_id=12,
        reason="Task 44's landing fails: I need git.",
    )

    await RunsAgentLauncher(runs, Projects()).launch(launch)

    [spec] = runs.started
    assert spec.label == "Master for Coordinator · acme"
    assert (
        "Task 44's landing fails: I need git." in spec.brief
        and "workspace:w1" in spec.brief
    )


async def test_a_master_s_session_names_the_admin_it_runs_for():
    runs = InMemoryRuns()
    launcher = RunsAgentLauncher(runs, Projects())

    await launcher.launch(MasterLaunch("r4", 4, "claude", by=Actor("user:ada", "Ada")))
    await launcher.launch(MasterLaunch("r5", 4, "claude"))

    assert [spec.on_behalf_of for spec in runs.started] == ["user:ada", None]


async def test_a_project_gone_is_refused():
    with pytest.raises(StartRefused, match="gone"):
        await RunsAgentLauncher(InMemoryRuns(), Projects()).launch(
            MasterLaunch("r1", 9, "claude")
        )


async def test_a_failed_start_says_why():
    runs = InMemoryRuns()
    runs.fail("start", "No room for another agent.")

    with pytest.raises(StartRefused, match="No room for another agent."):
        await RunsAgentLauncher(runs, Projects()).launch(FRESH)


async def test_the_state_is_kept_since_it_was_first_seen_and_a_prompt_starts_a_turn():
    runs, clock = InMemoryRuns(), Clock()
    launcher = RunsAgentLauncher(runs, Projects(), clock)
    launched = await launcher.launch(FRESH)
    runs.set_state(launched.session_id, SessionState.IDLE)
    clock.now = 130.0
    assert await launcher.seen(launched.session_id) == SeenAgent(AgentState.IDLE, 130.0)
    clock.now = 160.0
    assert await launcher.seen(launched.session_id) == SeenAgent(AgentState.IDLE, 130.0)

    assert await launcher.brief(launched.session_id, "Hello") is True

    assert await launcher.seen(launched.session_id) == SeenAgent(
        AgentState.RUNNING, 160.0
    )


async def test_a_session_waiting_at_a_request_takes_no_prompt():
    runs = InMemoryRuns()
    launcher = RunsAgentLauncher(runs, Projects())
    launched = await launcher.launch(FRESH)
    runs.set_state(launched.session_id, SessionState.WAITING)

    assert await launcher.brief(launched.session_id, "Hello") is False
    assert runs.prompted == []


async def test_a_conversation_that_never_runs_again_gives_way_to_a_fresh_one():
    """Start on a Master whose last session failed (its agent never started): the service refuses to resume it, so a
    fresh conversation starts, with its brief, in the same call."""
    runs = InMemoryRuns()
    launcher = RunsAgentLauncher(runs, Projects())
    first = await launcher.launch(FRESH)
    runs.fail_session(first.session_id, "No login of yours can run this profile")

    launched = await launcher.launch(
        MasterLaunch("r2", 4, "claude", resume=first.session_id)
    )

    assert launched.session_id != first.session_id
    assert runs.resumed == [] and len(runs.started) == 2
    assert "web" in runs.started[-1].brief


@pytest.mark.parametrize("sandbox", ["replaced", "kept"])
async def test_a_stopped_session_is_seen_with_why_it_stopped(sandbox):
    runs = InMemoryRuns()
    launcher = RunsAgentLauncher(runs, Projects())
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
    launcher = RunsAgentLauncher(runs, Projects())
    launched = await launcher.launch(FRESH)
    runs.stop_session(launched.session_id, "Not found", "conversation_lost", "replaced")
    runs.fail("failure", SessionUnavailable("no answer"))

    with pytest.raises(SessionUnavailable):
        await launcher.seen(launched.session_id)
    seen = await launcher.seen(launched.session_id)
    assert seen is not None and seen.lost


async def test_a_failed_session_is_seen_with_why_it_failed():
    runs = InMemoryRuns()
    launcher = RunsAgentLauncher(runs, Projects())
    launched = await launcher.launch(FRESH)
    runs.fail_session(
        launched.session_id, "No login of yours can run this profile", "no_credential"
    )

    seen = await launcher.seen(launched.session_id)

    assert seen is not None and seen.failed and seen.lasting
    assert seen.error == "No login of yours can run this profile"


@pytest.mark.parametrize(
    ("launch", "person"),
    [
        (MasterLaunch("r1", 4, "claude", by=Actor("ann", "Ann")), "ann"),
        (
            MasterLaunch(
                "r1", 4, "claude", coordinator=FOR_ACME, request_id=3, reason="x"
            ),
            "ann",
        ),
    ],
)
async def test_a_master_s_brief_names_its_person_and_the_workspace_where_they_have_a_role(
    launch, person
):
    """Its person's messages come marked "From <name>:": the brief names them, and the workspace by its name where they
    have a role."""
    runs = InMemoryRuns()
    asked: list[tuple[str, str]] = []

    def workspace_name(who: str, workspace_id: str) -> str | None:
        asked.append((who, workspace_id))
        return "Acme Web"

    await RunsAgentLauncher(
        runs,
        Projects(),
        person_name=lambda who: {"ann": "Ann Lee"}[who],
        workspace_name=workspace_name,
    ).launch(launch)

    [spec] = runs.started
    assert (
        'alone. I\'m "Ann Lee": my messages to you come marked "From Ann Lee:", and you act on them as mine.'
        in spec.brief
    )
    assert "You were started from Acme Web / web." in spec.brief
    assert asked == [(person, "w1")]


async def test_a_master_whose_person_sees_no_name_keeps_the_project_s():
    runs = InMemoryRuns()

    await RunsAgentLauncher(
        runs, Projects(), person_name=lambda who: "", workspace_name=lambda who, w: None
    ).launch(MasterLaunch("r1", 4, "claude", by=Actor("ann", "Ann")))

    [spec] = runs.started
    assert "You were started from acme / web." in spec.brief and "I'm" not in spec.brief
