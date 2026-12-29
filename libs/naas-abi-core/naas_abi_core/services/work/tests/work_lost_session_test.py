"""A lost sandbox or a lost conversation on real services (the world of `work_coordinators_test.py`: the work service
with a real IAM, the `agent_session` service with the fake ACP agent), for each work agent that resumes: a project
coordinator, a thread's agent and a person's own Master.

Its idle agent is stopped by the service. Then its sandbox is removed behind the service, or only its conversation is
gone from the sandbox. Mia writes to it (or presses Start): the resume says that the conversation is lost, one fresh
session starts by itself, and she is told what was lost. A session whose sandbox may still hold files is not closed."""

from __future__ import annotations

import dataclasses
import json
import time
from typing import Any

import pytest

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentValue,
    EventKind,
    ModelNotOfferedError,
    SessionState,
)
from naas_abi_core.services.agent_session.McpKeyPorts import (
    COORDINATOR,
    MASTER,
    session_tools,
)
from naas_abi_core.services.agent_session.tests import own_logins
from naas_abi_core.services.agent_session.tests.support import Sandboxes, program_of
from naas_abi_core.services.work.coordinators.domain import coordinators as domain
from naas_abi_core.services.work.coordinators.domain.models import (
    Opener,
    project_key,
)
from naas_abi_core.services.work.master.domain import agent as master_domain
from naas_abi_core.services.work.master.domain.models import MasterSettings
from naas_abi_core.services.work.tests import work_coordinators_test as coordinators
from naas_abi_core.services.work.tests.work_coordinators_test import (
    ORG,
    WS,
    World,
    wait_for,
)
from naas_abi_core.services.work.tests.work_needs_you_test import _project
from naas_abi_core.services.work.WorkPorts import CoordinatorRecipe

QUIET_WORK_AGENTS = True
world = coordinators.world  # the fixture
LATER = "2026-12-28T11:00:00+00:00"
TOOLS = {"claudeCode": {"options": {"allowedTools": ["mcp__abi__coordinator_status"]}}}


@pytest.fixture
def reporting(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The world's work agents have the tools of their kind, which their program allows, and report their effort as
    Claude Code does."""
    quiet = coordinators.QUIET
    group = MASTER if kind == "master" else COORDINATOR
    monkeypatch.setattr(
        coordinators,
        "QUIET",
        dataclasses.replace(
            quiet, tools=(group,), env={**quiet.env, "FAKE_ACP_AS": "claude-code"}
        ),
    )
    monkeypatch.setattr(
        own_logins,
        "program_of",
        lambda profile, **changes: program_of(profile, tools_meta=TOOLS, **changes),
    )


class Agent:
    """Mia's work agent of one kind, with what she does to start it and what she then reads."""

    def __init__(self, world: World, kind: str, effort: str | None = None) -> None:
        self.world, self.kind = world, kind
        project = _project(world)
        self.mia = world.people["mia"].id
        self.key = project_key(project.id, self.mia)
        self.name = f"project:{project.id}"
        self.org = world.on_loop(lambda: world.host.organisation(ORG))
        self.thread: int | None = None
        if kind == "master":

            async def home() -> Any:
                return await self.org.master_agent.configure(
                    MasterSettings(project.id, effort=effort)
                )

            world.on_loop(home)
            return
        with world.as_("mia"):
            recipe = CoordinatorRecipe("claude", effort=effort)
            assert world.work.configure_coordinator(self.name, True, recipe).enabled
        if kind == "thread":

            async def opened() -> Any:
                return await self.org.threads.open(
                    self.key, "The login", "Fix it.", Opener("Mia", self.mia)
                )

            opened_thread = world.on_loop(opened)
            self.thread = getattr(opened_thread, "thread", opened_thread).id

    def acts(self, text: str) -> None:
        """Mia's own act: her message, or Start in her Master's panel."""
        with self.world.as_("mia"):
            if self.kind == "master":
                self.world.work.start_master(WS)
            else:
                self.world.work.talk_to_coordinator(
                    self.name, text, thread_id=self.thread
                )

    def session(self) -> str | None:
        """Its live agent session."""
        if self.kind == "master":
            with self.world.as_("mia"):
                state = self.world.work.get_master(WS)
            return state.session_id if state.live else None
        return next(
            (
                sid
                for sid, s in self.org.coordinators.live_sessions().items()
                if s.key == self.key and s.thread_id == self.thread
            ),
            None,
        )

    def idle(self, session_id: str) -> None:
        wait_for(
            lambda: (
                self.world.agent.store.get_session(session_id).state
                is SessionState.IDLE
            ),
            what=f"{session_id} idle",
        )

    def settled(self, session_id: str) -> None:
        """Idle, and what Mia wrote went in: a message that still waits starts a turn of its own, or starts the agent
        again at once after an idle stop."""

        async def read() -> bool:
            reasons = self.org.coordinators._reasons
            return not await reasons.pending(self.key, self.thread)

        def went_in() -> bool:
            self.look()
            return bool(self.world.on_loop(read))

        if self.kind != "master":
            wait_for(went_in, what="her message gone in")
        self.idle(session_id)

    def idle_stop(self, session_id: str) -> None:
        """The service stops the idle agent."""
        self.settled(session_id)
        clock: Any = self.world.agent.runner.clock
        clock.advance(601)
        wait_for(
            lambda: (
                self.world.agent.runner.check_idle() is not None
                and self.world.agent.store.get_session(session_id).state
                is SessionState.STOPPED
            ),
            what="the idle stop",
        )
        wait_for(lambda: self.session() is None, what="its session ended")

    def errors(self, session_id: str) -> list[str]:
        return [
            e.data["code"]
            for e in self.world.agent.store.read_events(session_id, limit=1000)
            if e.kind is EventKind.ERROR
        ]

    def told(self) -> list[tuple[str, dict[str, Any]]]:
        """What it was told of a loss: each line, with the session kept, if any."""
        with self.world.as_("mia"):
            if self.kind == "master":
                state = self.world.work.get_master(WS)
                if state.notice is None:
                    return []
                return [
                    (state.notice, {"kept": next(iter(state.kept_session_ids), None)})
                ]
            log = self.world.work.read_coordinator_log(self.name, thread_id=self.thread)
        return [
            (
                e.text,
                {
                    "kept": None
                    if e.details["lost"]["replaced"]
                    else e.details["lost"]["session_id"]
                },
            )
            for e in log.entries
            if e.kind == "lost"
        ]

    def look(self) -> None:
        """The looks of the host's loops, now."""
        self.world.on_loop(self.org.coordinators.tick)
        self.world.on_loop(self.org.master_agent.tick)


@pytest.mark.parametrize("lost", ["replaced", "kept"])
@pytest.mark.parametrize("kind", ["coordinator", "thread", "master"])
def test_a_lost_session_gives_one_fresh_session_and_says_what_was_lost(
    world, tmp_path, monkeypatch, kind, lost
):
    for module in (domain, master_domain):
        monkeypatch.setattr(module, "RETRY_FIRST", 0.5)
    sandboxes = Sandboxes()
    world.agent.sandboxes = world.agent.runner.sandboxes = sandboxes
    agent = Agent(world, kind)
    agent.acts("Look at the board")
    old = wait_for(agent.session, what="its first session")
    agent.idle(old)
    wait_for(lambda: agent.told() == [])

    agent.idle_stop(old)
    record = world.agent.store.get_session(old)
    if lost == "replaced":
        sandboxes.lose(record, LATER)
    (
        tmp_path
        / "agents"
        / record.owner
        / old
        / "sessions"
        / f"{record.acp_session_id}.jsonl"
    ).unlink()

    agent.acts("Are you there?")

    def fresh() -> str | None:
        agent.look()
        return None if (sid := agent.session()) == old else sid

    new = wait_for(fresh, what="a fresh session")
    agent.idle(new)
    errors = [
        e.data
        for e in world.agent.store.read_events(old, limit=1000)
        if e.kind is EventKind.ERROR
    ]
    assert [(e["code"], e["sandbox"]) for e in errors] == [("conversation_lost", lost)]
    # Only a sandbox known to be another one goes: the other stays, with its files, for its person to close.
    after = world.agent.store.get_session(old)
    assert after.state is (
        SessionState.CLOSED if lost == "replaced" else SessionState.STOPPED
    )
    assert sandboxes.deleted == ([old] if lost == "replaced" else [])
    [(line, detail)] = wait_for(agent.told, what="the line that says it")
    assert detail == {"kept": None if lost == "replaced" else old}
    assert "lost its conversation" in line

    # One fresh session, and what Mia wrote goes in to it.
    time.sleep(1.0)
    agent.look()
    assert agent.session() == new and len(agent.told()) == 1
    others = [
        s.id
        for s in world.agent.store.list_sessions(limit=200).items
        if s.id not in (old, new) and s.started_by == record.started_by
    ]
    assert others == []
    if kind != "master":
        wait_for(
            lambda: any(
                "Are you there?" in str(e.data)
                for e in world.agent.store.read_events(new, limit=1000)
                if e.kind is EventKind.USER_MESSAGE
            ),
            what="her message in the fresh session",
        )


@pytest.mark.parametrize("kind", ["coordinator", "thread", "master"])
def test_a_fresh_session_after_a_loss_starts_with_the_effort_and_the_tools_of_a_first_start(
    kind, reporting, world, tmp_path, monkeypatch
):
    for module in (domain, master_domain):
        monkeypatch.setattr(module, "RETRY_FIRST", 0.5)
    agent = Agent(world, kind, effort="max")

    def given(session_id: str) -> tuple[Any, ...]:
        """What the session's agent works with, and what its program got: as the service keeps it, and as it says."""
        agent.settled(session_id)
        with world.as_("mia"):
            world.agent.prompt(session_id, "meta")

        def said() -> Any:
            return next(
                (
                    json.loads(e.data["text"])["meta"]
                    for e in world.agent.store.read_events(session_id, limit=1000)
                    if e.kind is EventKind.TEXT and '{"meta"' in e.data["text"]
                ),
                None,
            )

        meta = wait_for(said, what="what its program got")
        agent.idle(session_id)
        session = world.agent.store.get_session(session_id)
        assert session.agent_settings and session.profile
        return (
            session.agent_settings.effort,
            session_tools(session, session.profile),
            session.profile.own_effort,
            meta,
        )

    agent.acts("Look at the board")
    old = wait_for(agent.session, what="its first session")
    first = given(old)
    assert first[0] == AgentValue("max", used="max", option="max")
    assert first[1] == (MASTER if kind == "master" else COORDINATOR,)
    assert "mcp__abi__coordinator_status" in json.dumps(first[-1])

    agent.idle_stop(old)
    record = world.agent.store.get_session(old)
    folder = tmp_path / "agents" / record.owner / old / "sessions"
    (folder / f"{record.acp_session_id}.jsonl").unlink()
    agent.acts("Are you there?")

    def fresh() -> str | None:
        agent.look()
        return None if (sid := agent.session()) == old else sid

    new = wait_for(fresh, what="a fresh session")
    assert agent.errors(old) == ["conversation_lost"]
    assert given(new) == first


def test_a_master_whose_resume_the_offer_refuses_does_not_stay_live(world):
    """The service writes the refusal and no status: no report comes, and the first look reads the session as starting."""
    agent = Agent(world, "master")
    agent.acts("")
    old = wait_for(agent.session, what="its first session")
    agent.idle(old)
    agent.idle_stop(old)

    def refuses(container: str, model: str) -> Exception:
        time.sleep(0.5)  # after the first look at the resumed session
        return ModelNotOfferedError("its model")

    world.agent.runner.offer_refusal = refuses
    agent.acts("")

    def why() -> str | None:
        agent.look()
        with world.as_("mia"):
            state = world.work.get_master(WS)
        return None if state.live or state.starting else state.error

    assert "not offered" in wait_for(why, what="why it stopped")
    assert agent.errors(old) == ["offer_refused"]


def test_an_idle_stop_after_a_refused_prompt_is_no_stop_on_an_error(world):
    agent = Agent(world, "coordinator")
    agent.acts("Look at the board")
    old = wait_for(agent.session, what="its first session")
    agent.idle(old)
    world.agent.runner.offer_refusal = lambda container, model: ModelNotOfferedError(
        "its model"
    )
    wait_for(
        lambda: agent.acts("Are you there?") or agent.look() or agent.errors(old),
        what="the refused prompt",
    )
    assert world.agent.store.get_session(old).state is SessionState.IDLE
    world.agent.runner.offer_refusal = None

    async def hold() -> None:  # nothing waits for it, so that it sleeps on
        await agent.org.coordinators._reasons.clear(agent.key)

    world.on_loop(hold)
    agent.idle_stop(old)
    agent.look()

    state = world.on_loop(lambda: agent.org.coordinators.state(agent.key))
    assert (state.live, state.error, state.failed_to_start) == (False, None, False)
    assert agent.told() == []


@pytest.mark.parametrize("kind", ["coordinator", "thread"])
def test_an_agent_that_exits_goes_on_with_the_message_it_did_not_answer(
    world, monkeypatch, kind
):
    """Mia's message went in, and its agent exits before it replied: it starts again by itself, on the same
    conversation, and is told what it still holds."""
    monkeypatch.setattr(domain, "RETRY_FIRST", 0.5)
    agent = Agent(world, kind)
    agent.acts("Look at the board")
    session = wait_for(agent.session, what="its first session")

    def prompted(text: str) -> bool:
        return any(
            text in str(e.data)
            for e in world.agent.store.read_events(session, limit=1000)
            if e.kind is EventKind.USER_MESSAGE
        )

    wait_for(lambda: agent.look() or prompted("Look at the board"), what="her message")
    agent.idle(session)
    runner = world.agent.runner
    connection: Any = runner._lives[session].connection
    runner._loop.call_soon_threadsafe(connection.task.cancel)
    wait_for(lambda: agent.errors(session), what="the exit of its agent")

    wait_for(lambda: agent.look() or prompted("You still hold "), what="go on")
    assert agent.session() == session and agent.told() == []
    assert agent.errors(session) == ["agent_exit"]
