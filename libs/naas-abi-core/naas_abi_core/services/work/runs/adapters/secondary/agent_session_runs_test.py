"""`AgentSessionRuns.taken`: what the agent sessions recorded with each open request of a session, read from their
store (the same on every engine, and after a restart). `AgentSessionRunEvents`: the events that report a change.

`AgentSessionRuns.start` and the clone: a run on a branch starts its session with the project's repository, its
branch and where the branch is cut from, and reports the base it asked for. A project with no repository, or a run
with no branch, starts with no clone."""

import asyncio
import dataclasses
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

from naas_abi_core.engine.call_context import (
    ANONYMOUS_PRINCIPAL,
    CallContext,
    current_call_context,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    encode_event,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    CapacityError,
    EventKind,
    ServiceNotRunningError,
    Session,
    SessionClosedError,
    SessionEvent,
    SessionNotFoundError,
    SessionState,
)
from naas_abi_core.services.work.runs.adapters.contracts.runs_contract import (
    StartContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    AgentSessionRunEvents,
    AgentSessionRuns,
    cut_points,
)
from naas_abi_core.services.work.runs.domain.models import (
    Phase,
    Recipient,
    SessionFailed,
    SessionGone,
    SessionStart,
    SessionStarted,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

NOW = datetime(2026, 12, 1, tzinfo=UTC)


class Sessions:
    def __init__(self, *sessions: Session) -> None:
        self.sessions = {session.id: session for session in sessions}

    def get(self, session_id: str) -> Session:
        try:
            return self.sessions[session_id]
        except KeyError:
            raise SessionNotFoundError(session_id) from None


def a_session(**values) -> Session:
    return Session(
        id="s1",
        owner="usr_mia",
        workspace_id="ws-1",
        profile_id="fake",
        state=SessionState.WAITING,
        created_at=NOW,
        updated_at=NOW,
        last_activity_at=NOW,
        **values,
    )


def runs(*sessions: Session) -> AgentSessionRuns:
    return AgentSessionRuns(Sessions(*sessions), lambda w, p: f"{w}/{p}")


@pytest.mark.anyio
async def test_a_session_is_taken_when_each_of_its_open_requests_is():
    one = a_session(open_requests=(("r1", "permission"),), taken_requests=("r1",))

    assert await runs(one).taken("s1")


@pytest.mark.anyio
async def test_a_request_that_was_not_taken_keeps_the_session_the_agent_sessions():
    """The work service did not take the first request (no coordinator on then), then took the second: the first
    one's item is the agent sessions', so the session's wait is no item of the work service's."""
    two = a_session(
        open_requests=(("r1", "permission"), ("r2", "permission")),
        taken_requests=("r2",),
    )

    assert not await runs(two).taken("s1")
    # Its first request answered: the wait is the second one's, which the work service took.
    answered = replace(two, open_requests=(("r2", "permission"),))
    assert await runs(answered).taken("s1")


@pytest.mark.anyio
async def test_no_open_request_or_no_session_is_not_taken():
    assert not await runs(a_session()).taken("s1")
    assert not await runs().taken("s1")


class Bus:
    def __init__(self) -> None:
        self.handler: Any = None

    def subscribe(self, topic: str, key: str, handler: Any) -> None:
        self.handler = handler


@pytest.mark.parametrize(
    ("kind", "reported"),
    [
        (EventKind.STATUS, True),
        # A request that opens or is answered changes the open requests, and which of them were taken, also when the
        # session's state stays `waiting`.
        (EventKind.PERMISSION, True),
        (EventKind.QUESTION, True),
        (EventKind.PERMISSION_ANSWER, True),
        (EventKind.QUESTION_ANSWER, True),
        (EventKind.TEXT, False),
        (EventKind.TOOL_CALL, False),
    ],
)
def test_the_events_that_report_a_change_of_a_session(kind, reported):
    bus = Bus()
    heard: list[str] = []
    AgentSessionRunEvents(bus).follow(heard.append)

    bus.handler(encode_event(SessionEvent("s1", 3, NOW, kind, {"request_id": "r1"})))

    assert heard == (["s1"] if reported else [])


class StartedSessions:
    """The `agent_session` service: what each start was given."""

    def __init__(self) -> None:
        self.starts: list[dict[str, Any]] = []

    def start(self, **kwargs: Any) -> Any:
        self.starts.append(kwargs)
        return type("S", (), {"id": f"s{len(self.starts)}"})()


def _spec(**changes: Any) -> SessionStart:
    spec = SessionStart(
        "r1",
        "ws-1",
        3,
        44,
        "build",
        Phase.BUILD,
        AgentPreset("claude"),
        "Builder",
        "brief",
        branch="t/44-x",
        base="main",
    )
    return dataclasses.replace(spec, **changes)


def _start(runs: AgentSessionRuns, spec: SessionStart) -> SessionStarted:
    with use_call_context(CallContext(principal=user("u-1"))):
        return asyncio.run(runs.start(spec))


def _runs(
    sessions: StartedSessions, repository: str | None = "github:acme/app"
) -> AgentSessionRuns:
    return AgentSessionRuns(
        sessions,
        lambda workspace, project: f"c/{workspace}/{project}",
        repository_of=lambda workspace, project: repository,
    )


@pytest.mark.anyio
class TestAgentSessionRunsStart(StartContract):
    @pytest.fixture(autouse=True)
    def called(self):
        with use_call_context(CallContext(principal=user("u-1"))):
            yield

    @pytest.fixture
    def runs(self):
        return _runs(StartedSessions())

    @pytest.fixture
    def without_repository(self):
        return _runs(StartedSessions(), None)


def test_a_build_starts_with_the_project_s_repository_on_its_branch():
    sessions = StartedSessions()
    started = _start(_runs(sessions), _spec(base_remote="origin"))
    (start,) = sessions.starts
    assert start["repository"] == "github:acme/app"
    assert start["branch"] == "t/44-x"
    assert start["cut_from"] == ("main",)
    assert started == SessionStarted(
        "s1", base="main", base_remote="origin", cloned=True
    )


def test_a_subtask_s_branch_is_cut_from_its_family_branch_then_from_the_base():
    sessions = StartedSessions()
    started = _start(_runs(sessions), _spec(family="family/7-job"))
    assert sessions.starts[0]["cut_from"] == ("family/7-job", "main")
    assert started == SessionStarted(
        "s1", base="family/7-job", family_base="main", cloned=True
    )


def test_a_new_branch_is_made_from_the_branch_the_task_names():
    sessions = StartedSessions()
    started = _start(_runs(sessions), _spec(new_branch=True, new_from="develop"))
    assert sessions.starts[0]["cut_from"] == ("develop",)
    assert started.made_from == "develop" and started.base == "main"


def test_with_no_base_the_remote_s_default_branch_is_cut_from():
    assert cut_points(_spec(base=None)) == ()
    assert cut_points(_spec(base="main", family="main")) == ("main",)


@pytest.mark.parametrize(
    "repository, spec",
    [(None, _spec()), ("github:acme/app", _spec(branch=None, base=None))],
    ids=["no repository", "no branch"],
)
def test_without_a_repository_or_a_branch_nothing_is_cloned(repository, spec):
    sessions = StartedSessions()
    started = _start(_runs(sessions, repository), spec)
    (start,) = sessions.starts
    assert not {"repository", "branch", "cut_from"} & set(start)
    assert started == SessionStarted("s1")


def test_a_build_that_clones_makes_its_person_s_forge_user_first():
    """The clone's git token is the person's forge user's: it is made, with its access to the repository, before their
    run's session starts, and only for a session that clones."""
    made: list[tuple[str, str]] = []
    sessions = StartedSessions()
    runs = AgentSessionRuns(
        sessions,
        lambda workspace, project: "c",
        repository_of=lambda workspace, project: "github:acme/app",
        forge_user=lambda person, repository: made.append((person, repository)),
    )
    _start(runs, _spec())
    _start(runs, _spec(run_id="r2", branch=None, base=None))
    assert made == [("u-1", "github:acme/app")]
    assert len(sessions.starts) == 2


def test_a_runs_adapter_with_no_repository_reader_clones_nothing():
    sessions = StartedSessions()
    runs = AgentSessionRuns(sessions, lambda workspace, project: "c")
    assert _start(runs, _spec()) == SessionStarted("s1")
    assert "repository" not in sessions.starts[0]


def test_a_repeated_start_gives_the_same_report_and_starts_nothing():
    sessions = StartedSessions()
    runs = _runs(sessions)
    first = _start(runs, _spec())
    assert _start(runs, _spec()) == first
    assert len(sessions.starts) == 1


def test_a_run_starts_with_its_recipe_s_effort():
    sessions = StartedSessions()
    _start(_runs(sessions), _spec(preset=AgentPreset("claude", effort="high")))
    _start(_runs(sessions), _spec(run_id="r2", preset=AgentPreset("claude")))

    assert [s["effort"] for s in sessions.starts] == ["high", None]


@pytest.mark.anyio
async def test_a_resume_gives_the_effort_only_when_it_names_one():
    class Resuming:
        given: ClassVar[list[dict[str, Any]]] = []

        def resume(self, session_id: str, **options: Any) -> SessionState:
            self.given.append(options)
            return SessionState.STARTING

    adapter = AgentSessionRuns(Resuming(), lambda w, p: f"{w}/{p}")
    with use_call_context(CallContext(principal=user("usr_mia"))):
        for effort in (None, "", "low"):
            await adapter.resume("s1", "", effort=effort)
    assert Resuming.given == [{}, {"effort": ""}, {"effort": "low"}]


class Refusing:
    """An agent session service whose `resume` refuses as it is told; a read (the account's) gives `read`, or raises
    it when it is an error."""

    def __init__(self, error: Exception, read: Any = None) -> None:
        self.error = error
        self.read = read
        self.reads: list[str] = []

    def resume(self, session_id: str, *, effort: str | None = None) -> None:
        raise self.error

    def get(self, session_id: str) -> Any:
        self.reads.append(session_id)
        if isinstance(self.read, Exception):
            raise self.read
        if self.read is None:
            raise AttributeError("no read")
        return self.read


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error", "gone"),
    [
        (SessionClosedError("Session s1 is failed"), True),
        (SessionClosedError("Session s1 is closed"), True),
        # Not found is also what IAM says to a caller who may not read it: never "gone".
        (SessionNotFoundError("s1"), False),
        (ServiceNotRunningError("not here"), False),
    ],
)
async def test_a_resume_of_a_session_that_is_closed_or_failed_says_so(error, gone):
    """The service answered: this session never runs again (`SessionGone`), and a new one starts. Any other refusal
    stays a plain failure."""
    adapter = AgentSessionRuns(Refusing(error), lambda w, p: f"{w}/{p}")

    with (
        use_call_context(CallContext(principal=user("usr_mia"))),
        pytest.raises(SessionFailed) as refused,
    ):
        await adapter.resume("s1", "")
    assert isinstance(refused.value, SessionGone) is gone


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("read", "gone"),
    [
        (SessionNotFoundError("s1"), True),  # the account finds none either: gone
        ("a session", False),  # the account reads it: the caller may not
        (ServiceNotRunningError("not here"), False),  # no telling
    ],
)
async def test_a_session_not_found_is_gone_only_when_the_account_finds_none_either(
    read, gone
):
    """Not found alone is no proof (IAM says so to a caller who may not read it). The work account reads every
    session under a project: when it finds none either, the session is gone (a store reset), and a new one starts."""
    service = Refusing(SessionNotFoundError("s1"), read)
    adapter = AgentSessionRuns(service, lambda w, p: f"{w}/{p}")

    with (
        use_call_context(CallContext(principal=user("usr_mia"))),
        pytest.raises(SessionFailed) as refused,
    ):
        await adapter.resume("s1", "")
    assert isinstance(refused.value, SessionGone) is gone
    assert service.reads == ["s1"]


class Copied(StartedSessions):
    """A session service that gives each session its copy of the profile, as the in-process one does."""

    def start(self, **kwargs: Any) -> Any:
        session = super().start(**kwargs)
        session.profile = type(
            "P",
            (),
            {
                "secrets": (
                    ("ANTHROPIC_API_KEY", "anthropic", "TEAM_ANTHROPIC"),
                    ("GH_TOKEN", "github", "BOT_TOKEN"),
                    ("OTHER", "github", "BOT_TOKEN"),
                )
            },
        )()
        return session


class Read(StartedSessions):
    """A session service over NATS: no copy of the profile on the session; `get_profile` reads it, or fails."""

    def __init__(self, fails: bool = False) -> None:
        super().__init__()
        self.fails = fails
        self.read: list[tuple[str, str]] = []

    def get_profile(self, profile_id: str, *, workspace_id: str) -> Any:
        self.read.append((profile_id, workspace_id))
        if self.fails:
            raise PermissionError("not yours")
        spec = type("Spec", (), {"secrets": {"a": "TEAM_ANTHROPIC", "b": ""}})()
        return type("View", (), {"profile": type("Profile", (), {"spec": spec})()})()


def test_a_start_records_the_names_of_the_secrets_the_session_got_from_its_copy_of_the_profile():
    started = _start(_runs(Copied()), _spec())
    assert started.secret_keys == ("TEAM_ANTHROPIC", "BOT_TOKEN")


def test_with_no_copy_a_start_reads_the_profile_as_its_starter():
    sessions = Read()
    started = _start(_runs(sessions), _spec())
    assert started.secret_keys == ("TEAM_ANTHROPIC",)
    assert sessions.read == [("claude", "ws-1")]


def test_a_profile_a_start_can_t_read_records_no_keys_and_starts_all_the_same():
    sessions = Read(fails=True)
    started = _start(_runs(sessions), _spec())
    assert started.secret_keys is None
    assert len(sessions.starts) == 1


def _recipient(runs: AgentSessionRuns, person: str | None = "u-1") -> Recipient:
    context = CallContext(principal=user(person) if person else ANONYMOUS_PRINCIPAL)
    with use_call_context(context):
        return asyncio.run(runs.recipient(_spec()))


class Slots(Read):
    """A profile with two filled slots, read in the project's container only."""

    def get_profile(self, profile_id: str, *, workspace_id: str) -> Any:
        assert current_call_context().container == "c/ws-1/3"
        super().get_profile(profile_id, workspace_id=workspace_id)
        secrets = {"a": "ORG_KEY", "b": "", "c": "GH_TOKEN", "d": "ORG_KEY"}
        return SimpleNamespace(
            profile=SimpleNamespace(spec=SimpleNamespace(secrets=secrets))
        )


def _checked(sessions: Any, usable: Any = None) -> AgentSessionRuns:
    return AgentSessionRuns(
        sessions, lambda workspace, project: f"c/{workspace}/{project}", usable=usable
    )


def test_the_recipient_of_a_start_is_its_caller_with_the_keys_they_may_use_in_the_project():
    asked: list[tuple[str, str, tuple[str, ...]]] = []

    def usable(person: str, container: str, keys: Any) -> tuple[str, ...]:
        asked.append((person, container, tuple(keys)))
        return ("GH_TOKEN",)

    sessions = Slots()
    assert _recipient(_checked(sessions, usable)) == Recipient("u-1", ("GH_TOKEN",))
    assert asked == [("u-1", "c/ws-1/3", ("ORG_KEY", "GH_TOKEN"))]
    assert sessions.starts == []


def test_with_nothing_to_check_the_keys_each_filled_slot_counts():
    assert _recipient(_checked(Slots())) == Recipient("u-1", ("ORG_KEY", "GH_TOKEN"))


def test_keys_that_can_t_be_read_or_checked_are_not_known_and_the_person_is():
    def fails(*asked: Any) -> Any:
        raise TimeoutError("no answer")

    assert _recipient(_checked(Read(fails=True))) == Recipient("u-1", None)
    assert _recipient(_checked(Slots(), fails)) == Recipient("u-1", None)


def test_a_repository_that_can_t_be_read_counts_as_one_the_start_clones():
    """The landing never takes work that may be on a branch for work that is nowhere else."""

    def fails(workspace: str, project: int) -> str | None:
        raise TimeoutError("no answer")

    runs = AgentSessionRuns(Slots(), lambda w, p: f"c/{w}/{p}", repository_of=fails)
    assert _recipient(runs) == Recipient("u-1", ("ORG_KEY", "GH_TOKEN"), clones=True)


def test_a_call_for_no_person_has_no_recipient():
    assert _recipient(_checked(Slots()), person=None) == Recipient(None, None)


def test_only_a_refusal_of_the_service_says_that_no_agent_was_started():
    """`SessionFailed` records that no key was given: no other error of a start may come out as one."""
    for error, refused in (
        (CapacityError("4 live agents already"), True),
        (ServiceNotRunningError("not started"), True),
        (TimeoutError("no answer"), False),
        (RuntimeError("agent_session NATS RPC failed (INTERNAL)"), False),
    ):

        class Failing(StartedSessions):
            def start(self, _error: Exception = error, **asked: Any) -> Any:
                raise _error

        with pytest.raises(Exception) as raised:
            _start(_runs(Failing()), _spec())
        assert isinstance(raised.value, SessionFailed) is refused, error
