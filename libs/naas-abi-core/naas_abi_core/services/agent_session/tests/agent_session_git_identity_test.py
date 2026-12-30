"""The commits of an agent name the person who runs it: the author and the
committer, at each start of the agent (a start, a resume, a takeover), and never
another name because IAM was not read."""

from __future__ import annotations

import asyncio
import dataclasses
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    GitIdentityNotReadError,
    NoGitIdentityError,
    SessionClosedError,
    SessionState,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.git_identity import (
    NO_EMAIL,
    NO_PERSON,
    NOT_READ,
    GitIdentity,
    git_identity,
    identity_in_iam,
    read_git_identity,
)
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    FAKE_TUI,
    Sandboxes,
    build,
    of_kind,
    wait_for,
    wait_state,
    wait_turn_end,
)
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness

ADA = GitIdentity("Ada Lovelace", "ada@example.com")
AS_ADA = {
    "GIT_AUTHOR_NAME": "Ada Lovelace",
    "GIT_AUTHOR_EMAIL": "ada@example.com",
    "GIT_COMMITTER_NAME": "Ada Lovelace",
    "GIT_COMMITTER_EMAIL": "ada@example.com",
}


def git_part(env: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in env.items() if k.startswith("GIT_")}


# -- the identity of a person -------------------------------------------------------


@pytest.mark.parametrize(
    "display_name, email, name",
    [
        ("Ada Lovelace", "ada@example.com", "Ada Lovelace"),
        ("  Ada \t Lovelace ", " ada@example.com ", "Ada Lovelace"),
        (None, "ada@example.com", "ada"),
        ("", "ada@example.com", "ada"),
        ("   ", "ada@example.com", "ada"),
        ("...", "ada@example.com", "ada"),  # git refuses a name of these only
        ("Ada\nInjected: line", "ada@example.com", "Ada Injected: line"),
        ("Ada Lovelace (ada@example.com)", "ada@example.com", "Ada Lovelace"),
        ("Ada <root@example.com>", "ada@example.com", "Ada"),
        ("root@example.com", "ada@example.com", "ada"),
        ("Ada <of> London", "ada@example.com", "Ada of London"),
        ("Ada\ud800", "ada@example.com", "Ada"),
    ],
)
def test_the_name_of_a_person_or_the_first_part_of_their_email(
    display_name: str | None, email: str, name: str
):
    assert git_identity(display_name, email) == GitIdentity(name, "ada@example.com")


@pytest.mark.parametrize("email", [None, "", "  ", "\n", "@example.com"])
def test_with_no_email_there_is_no_identity(email: str | None):
    with pytest.raises(NoGitIdentityError) as refused:
        git_identity("Ada Lovelace", email)
    assert str(refused.value) == NO_EMAIL


@pytest.mark.parametrize(
    "name",
    [
        "Zoë Ångström-Núñez",
        "Conan O'Brien",
        'Ada "the Countess" Lovelace',
        "李 小龍",
        "$(touch ran) `touch ran`; touch ran",
        "--amend -x",
        "%an $HOME \\n",
    ],
)
def test_git_commits_as_any_name_and_runs_nothing_of_it(tmp_path: Path, name: str):
    """The whole of git's own way, against a repository and a configuration
    that hold another name."""
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
    }

    def git(*argv: str, **more: str) -> str:
        return subprocess.run(
            ["git", *argv],
            cwd=tmp_path,
            env={**env, **more},
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout

    git("init", "-q")
    git("config", "user.name", "abiadmin")
    git("config", "user.email", "admin@example.com")
    person = git_identity(name, "ada@example.com").environment()
    git("commit", "-q", "--allow-empty", "-m", "work", **person)

    assert git("log", "-1", "--format=%an|%ae|%cn|%ce") == (
        f"{name}|ada@example.com|{name}|ada@example.com\n"
    )
    assert not (tmp_path / "ran").exists()


# -- read from IAM ------------------------------------------------------------------


def test_iam_names_a_person_by_either_of_their_ids_and_no_service_account():
    h = IAMHarness(contract_iam())
    ada = h.user("ada", display_name="Ada Lovelace", email="ada@example.com")
    old = h.nexus_user(display_name="Grace Hopper", email="grace@example.com")

    assert identity_in_iam(h.iam, ada.id) == ADA
    assert identity_in_iam(h.iam, str(old.subject)) == GitIdentity(
        "Grace Hopper", "grace@example.com"
    )
    assert identity_in_iam(h.iam, h.service_account("robot").id) is None
    assert identity_in_iam(None, ada.id) is None
    # No such person is an answer, as no email is: nothing to read again.
    with pytest.raises(NoGitIdentityError) as gone:
        identity_in_iam(h.iam, "usr_nobody")
    assert str(gone.value) == NO_PERSON


class Iam:
    """The reader of a runner: ``down`` reads fail, then it answers."""

    def __init__(self, answer: Any = ADA, down: float = 0) -> None:
        self.answer, self.down = answer, down
        self.asked: list[str] = []

    def __call__(self, person: str) -> GitIdentity | None:
        self.asked.append(person)
        if self.down > 0:
            self.down -= 1
            raise ConnectionError("IAM did not answer")
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_a_failed_read_is_tried_again_after_each_wait_then_refused():
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    def read(iam: Iam) -> GitIdentity | None:
        return asyncio.run(read_git_identity(iam, "usr_ada", (1, 2), sleep))

    assert read(Iam(down=2)) == ADA and slept == [1, 2]
    slept.clear()
    with pytest.raises(GitIdentityNotReadError):
        read(Iam(down=3))
    assert slept == [1, 2]
    slept.clear()
    with pytest.raises(NoGitIdentityError):  # an answer: not asked again
        read(Iam(NoGitIdentityError(NO_EMAIL)))
    assert slept == []


# -- at each start of an agent ------------------------------------------------------


@pytest.fixture
def make(tmp_path: Path):
    made = []

    def make_service(iam: Iam, **kwargs: Any):
        kwargs.setdefault(
            "settings",
            RunnerSettings(idle_check_seconds=0, git_identity_waits=(0.01, 0.01)),
        )
        service = build(tmp_path, **kwargs)
        service.runner.git_identity = iam
        service.start_runner("engine-1")
        made.append(service)
        return service

    yield make_service
    for service in made:
        service.stop_runner()


def idle(service: Any, profile: str = "fake") -> Any:
    session = service.start(workspace_id="ws-1", profile_id=profile, prompt="hello")
    [turn] = wait_for(lambda: of_kind(service, session.id, EventKind.TURN_START))
    wait_turn_end(service, session.id, turn.data["turn_id"])
    wait_state(service, session.id, "idle")
    return service.get(session.id)


class NamedSandboxes(Sandboxes):
    def __init__(self) -> None:
        super().__init__()
        self.named: list[tuple[str | None, GitIdentity]] = []

    def set_git_identity(self, session: Any, identity: GitIdentity) -> None:
        self.named.append((session.environment_id, identity))


def test_a_start_and_a_resume_name_the_owner_as_iam_knows_them_then(make):
    iam, sandboxes = Iam(), NamedSandboxes()
    service = make(iam, sandboxes=sandboxes)
    session = idle(service)
    service.stop(session.id)
    iam.answer = GitIdentity("Ada King", "ada@example.com")
    turn = service.prompt(session.id, "hello")
    wait_turn_end(service, session.id, turn)

    first, again = service.transport.opened
    assert git_part(first.env) == AS_ADA
    assert git_part(again.env) == iam.answer.environment()
    assert iam.asked == [session.owner, session.owner]
    # The sandbox that was there already gets it too.
    environment = service.get(session.id).environment_id
    assert sandboxes.named == [(environment, ADA), (environment, iam.answer)]


def test_a_takeover_names_the_owner_in_its_replay_and_its_terminal(make):
    service = make(Iam(), profiles=(FAKE, FAKE_TUI))
    session = idle(service, "fake-tui")
    service.take_over(session.id)

    _acp, replay, terminal = service.transport.opened
    assert git_part(replay.env) == git_part(terminal.env) == AS_ADA
    assert terminal.env["FAKE_TUI_FIRST_RUN"] == "done"


@pytest.mark.parametrize(
    "answer, refusal",
    [
        (ConnectionError("IAM did not answer"), GitIdentityNotReadError),
        (NoGitIdentityError(NO_EMAIL), NoGitIdentityError),
    ],
    ids=["a failed read", "no email"],
)
@pytest.mark.parametrize("in_a_turn", [False, True], ids=["idle", "in a turn"])
def test_a_takeover_with_no_name_leaves_the_agent_and_its_turn(
    make, answer: Exception, refusal: type[Exception], in_a_turn: bool
):
    iam = Iam()
    service = make(iam, profiles=(FAKE, FAKE_TUI))
    session = idle(service, "fake-tui")
    turn = service.prompt(session.id, "wait") if in_a_turn else None
    state = "running" if in_a_turn else "idle"
    wait_state(service, session.id, state)
    before = [e.seq for e in service.store.read_events(session.id, limit=1000)]

    iam.answer = answer
    with pytest.raises(refusal):
        service.take_over(session.id, cancel_turn=in_a_turn)

    # The same agent, in the same state, and nothing written of the refusal.
    after = service.get(session.id)
    assert after.state.value == state and after.current_turn_id == turn
    assert [e.seq for e in service.store.read_events(session.id, limit=1000)] == before
    assert len(service.transport.opened) == 1 and service.runner.live_count() == 1

    # The next one works, and is the first to cancel the turn.
    iam.answer = ADA
    taken = service.take_over(session.id, cancel_turn=in_a_turn)
    assert taken.state == SessionState.TAKEN_OVER
    if turn is not None:
        end = wait_turn_end(service, session.id, turn)
        assert end.data["stop_reason"] == "cancelled"


def test_a_takeover_with_no_name_leaves_a_stopped_session_as_it_is(make):
    iam = Iam()
    service = make(iam, profiles=(FAKE, FAKE_TUI))
    session = idle(service, "fake-tui")
    service.stop(session.id)
    seen = service.get(session.id)
    iam.down = 99
    with pytest.raises(GitIdentityNotReadError):
        service.take_over(session.id)
    assert service.get(session.id) == seen


def test_a_session_closed_during_the_read_is_not_taken_over(make):
    service = make(Iam(), profiles=(FAKE, FAKE_TUI))
    session = idle(service, "fake-tui")

    def closes_it(person: str) -> GitIdentity:
        service.close(session.id)
        return ADA

    service.runner.git_identity = closes_it
    with pytest.raises(SessionClosedError):
        service.take_over(session.id)
    assert len(service.transport.opened) == 1


def test_a_give_back_whose_read_fails_starts_the_agent_with_the_name_it_had(make):
    """The service stopped the terminal to start the agent: no failed read ends
    the session there. A person with no email any more is an answer."""
    iam = Iam()
    service = make(iam, profiles=(FAKE, FAKE_TUI))
    session = idle(service, "fake-tui")
    service.take_over(session.id)
    iam.down = 99
    assert service.give_back(session.id).state == SessionState.IDLE
    assert git_part(service.transport.opened[-1].env) == AS_ADA

    iam.down = 0
    service.take_over(session.id)
    iam.answer = NoGitIdentityError(NO_EMAIL)
    assert service.give_back(session.id).state == SessionState.STOPPED


def test_a_sandbox_that_does_not_take_the_name_starts_the_agent(make):
    """The launch names the owner already."""

    class Away(NamedSandboxes):
        def set_git_identity(self, session: Any, identity: GitIdentity) -> None:
            raise ConnectionError("the gateway did not answer")

    service = make(Iam(), sandboxes=Away())
    idle(service)
    [spec] = service.transport.opened
    assert git_part(spec.env) == AS_ADA


def test_no_environment_of_a_profile_replaces_the_owner(make):
    other = dataclasses.replace(FAKE, env={"GIT_AUTHOR_NAME": "abiadmin", "A": "1"})
    service = make(Iam(), profiles=(other,))
    idle(service)
    [spec] = service.transport.opened
    assert git_part(spec.env) == AS_ADA and spec.env["A"] == "1"


def test_direct_mode_keeps_the_git_settings_of_the_person_s_machine(make):
    """Jailed on the machine, its agent has no settings of theirs: it is named."""
    iam = Iam()
    service = make(iam)
    session = idle(service)
    asked = len(iam.asked)

    def identity(**changes: Any) -> GitIdentity | None:
        there = dataclasses.replace(session, machine_id="m-1", **changes)
        return asyncio.run(service.runner._git_identity_of(there))

    assert identity(direct=True) is None and len(iam.asked) == asked
    assert identity(direct=False) == ADA


def test_a_read_that_fails_at_first_delays_the_start_only(make):
    service = make(Iam(down=2))
    idle(service)
    [spec] = service.transport.opened
    assert git_part(spec.env) == AS_ADA


def test_a_read_that_keeps_failing_starts_no_agent_and_makes_no_sandbox(make):
    sandboxes = NamedSandboxes()
    service = make(Iam(down=99), sandboxes=sandboxes)
    session = service.start(workspace_id="ws-1", profile_id="fake", prompt="hello")
    wait_state(service, session.id, "failed")

    assert service.transport.opened == [] and sandboxes.made == {}
    [error] = of_kind(service, session.id, EventKind.ERROR)
    assert error.data["code"] == "start_failed"
    assert error.data["message"] == NOT_READ


def test_a_resume_whose_read_fails_starts_no_agent_and_the_next_one_works(make):
    iam = Iam()
    service = make(iam)
    session = idle(service)
    service.stop(session.id)

    iam.down = 99
    service.resume(session.id)
    [error] = wait_for(lambda: of_kind(service, session.id, EventKind.ERROR))
    assert error.data["code"] == "resume_failed"
    wait_state(service, session.id, "stopped")
    assert len(service.transport.opened) == 1

    iam.down = 0
    wait_for(lambda: service.runner.live_count() == 0)
    service.resume(session.id)
    wait_state(service, session.id, "idle")
    assert git_part(service.transport.opened[-1].env) == AS_ADA


def test_a_person_with_no_email_starts_no_agent_and_is_told_why(make):
    iam = Iam(NoGitIdentityError(NO_EMAIL))
    service = make(iam)
    session = service.start(workspace_id="ws-1", profile_id="fake", prompt="hello")
    wait_state(service, session.id, "failed")

    [error] = of_kind(service, session.id, EventKind.ERROR)
    assert error.data["message"] == NO_EMAIL
    assert service.transport.opened == [] and len(iam.asked) == 1


def test_a_close_ends_the_wait_for_the_next_try(make):
    service = make(
        Iam(down=99),
        settings=RunnerSettings(idle_check_seconds=0, git_identity_waits=(600,)),
        clock=FakeClock(),
    )
    session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_for(lambda: service.runner.git_identity.asked)
    assert service.close(session.id).state == SessionState.CLOSED
    assert service.transport.opened == []


@pytest.mark.parametrize("resumed", [False, True])
def test_a_stop_ends_the_wait_for_the_next_try(make, resumed: bool):
    """What a halt asks: the agent's place is free at once, and no agent comes
    when IAM answers again."""
    iam = Iam()
    service = make(
        iam,
        settings=RunnerSettings(idle_check_seconds=0, git_identity_waits=(600,)),
        clock=FakeClock(),
    )
    if resumed:
        session = idle(service)
        service.stop(session.id)
        iam.asked.clear()
        iam.down = 99
        service.resume(session.id)
    else:
        iam.down = 99
        session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_for(lambda: iam.asked)
    opened = len(service.transport.opened)

    stopped = service.stop(session.id)
    assert stopped.state == (SessionState.STOPPED if resumed else SessionState.FAILED)
    assert service.runner.live_count() == 0
    iam.down = 0
    assert service.runner.continue_waits() == []
    assert len(service.transport.opened) == opened
