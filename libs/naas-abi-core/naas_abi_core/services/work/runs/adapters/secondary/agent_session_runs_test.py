"""`AgentSessionRuns.start` and the clone: a run on a branch starts its session with the project's repository, its
branch and where the branch is cut from, and reports the base it asked for. A project with no repository, or a run
with no branch, starts with no clone."""

import asyncio
import dataclasses
from typing import Any

import pytest

from naas_abi_core.engine.call_context import CallContext, use_call_context, user
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    AgentSessionRuns,
    cut_points,
)
from naas_abi_core.services.work.runs.domain.models import (
    Phase,
    SessionStart,
    SessionStarted,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset


class Sessions:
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
    sessions: Sessions, repository: str | None = "github:acme/app"
) -> AgentSessionRuns:
    return AgentSessionRuns(
        sessions,
        lambda workspace, project: f"c/{workspace}/{project}",
        repository_of=lambda workspace, project: repository,
    )


def test_a_build_starts_with_the_project_s_repository_on_its_branch():
    sessions = Sessions()
    started = _start(_runs(sessions), _spec(base_remote="origin"))
    (start,) = sessions.starts
    assert start["repository"] == "github:acme/app"
    assert start["branch"] == "t/44-x"
    assert start["cut_from"] == ("main",)
    assert started == SessionStarted("s1", base="main", base_remote="origin")


def test_a_subtask_s_branch_is_cut_from_its_family_branch_then_from_the_base():
    sessions = Sessions()
    started = _start(_runs(sessions), _spec(family="family/7-job"))
    assert sessions.starts[0]["cut_from"] == ("family/7-job", "main")
    # A subtask's base is its family branch's.
    assert started == SessionStarted("s1", family_base="main")


def test_a_new_branch_is_made_from_the_branch_the_task_names():
    sessions = Sessions()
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
    sessions = Sessions()
    started = _start(_runs(sessions, repository), spec)
    (start,) = sessions.starts
    assert not {"repository", "branch", "cut_from"} & set(start)
    assert started == SessionStarted("s1")


def test_a_runs_adapter_with_no_repository_reader_clones_nothing():
    sessions = Sessions()
    runs = AgentSessionRuns(sessions, lambda workspace, project: "c")
    assert _start(runs, _spec()) == SessionStarted("s1")
    assert "repository" not in sessions.starts[0]


def test_a_repeated_start_gives_the_same_report_and_starts_nothing():
    sessions = Sessions()
    runs = _runs(sessions)
    first = _start(runs, _spec())
    assert _start(runs, _spec()) == first
    assert len(sessions.starts) == 1


class Copied(Sessions):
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


class Read(Sessions):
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
