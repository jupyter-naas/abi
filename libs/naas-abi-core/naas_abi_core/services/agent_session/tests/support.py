"""Builders and waits for the agent_session tests."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
    SessionStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    OfferCheckStaticAdapter,
    WaitNotifierRecordingAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    Profile,
    Session,
    SessionEvent,
    SessionSandbox,
    SessionSandboxes,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
)
from naas_abi_core.services.agent_session.ProfilePorts import (
    ProfileSpec,
    Program,
    SecretSlot,
)
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog

T = TypeVar("T")

FAKE = Profile(id="fake", command="fake-acp-agent", mode="default", name="Fake")
FAKE_NO_MODE = Profile(id="fake-auto", command="fake-acp-agent", name="Fake (auto)")
# The fake agent with its TUI: a terminal takeover runs ``--tui <ACP session id>``.
FAKE_TUI = Profile(
    id="fake-tui",
    command="fake-acp-agent",
    mode="default",
    name="Fake TUI",
    terminal=("fake-acp-agent", "--tui", "{session_id}"),
    terminal_env={"FAKE_TUI_FIRST_RUN": "done"},
)
# Every test program runs one model, given in this environment variable.
FAKE_MODEL = "fake-model"
FAKE_MODEL_ENV = "FAKE_MODEL"


def program_of(profile: Profile, **changes: Any) -> Program:
    """A test profile as a program of its own (its id) that runs ``FAKE_MODEL``."""
    fields: dict[str, Any] = {
        "id": profile.id,
        "command": profile.command,
        "args": profile.args,
        "image": profile.placement.get("image"),
        "env": dict(profile.env),
        "model_env": FAKE_MODEL_ENV,
        "prompt_method": profile.prompt_method,
        "models": {FAKE_MODEL: "fake-own-model"},
        "secrets": tuple(
            SecretSlot(name=f"slot_{i}", env=env, provider=provider)
            for i, (env, provider, _key) in enumerate(profile.secrets)
        ),
        "name": profile.name,
        "terminal": profile.terminal,
        "terminal_env": dict(profile.terminal_env),
    }
    fields.update(changes)
    return Program(**fields)


def spec_of(profile: Profile, **changes: Any) -> ProfileSpec:
    fields: dict[str, Any] = {
        "name": profile.name or profile.id,
        "program": profile.id,
        "model": profile.model or FAKE_MODEL,
        "tools": profile.tools,
        "prompt": profile.prompt,
        "mode": profile.mode,
        "secrets": {
            f"slot_{i}": key for i, (_e, _p, key) in enumerate(profile.secrets)
        },
    }
    fields.update(changes)
    return ProfileSpec(**fields)


def catalog(*profiles: Profile, store: Any = None) -> ProfileCatalog:
    """Built-in profiles from test profiles: each its own program."""
    return ProfileCatalog(
        programs=[program_of(p) for p in profiles],
        builtins=[(p.id, spec_of(p)) for p in profiles],
        store=store,
    )


def wait_for(check: Callable[[], T], timeout: float = 15.0, what: str = "") -> T:
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {what or check}")
        time.sleep(0.02)


def build(
    tmp_path: Path,
    *,
    store: Any = None,
    transport: Any = None,
    publisher: Any = None,
    waits: Any = None,
    clock: Any = None,
    ids: Any = None,
    settings: RunnerSettings | None = None,
    profiles: tuple[Profile, ...] | ProfileCatalog = (FAKE, FAKE_NO_MODE),
    stream_poll_seconds: float = 15.0,
    offers: Any = None,
    credentials: Any = None,
    sandboxes: Any = None,
    mcp_url: str | None = None,
    mcp_keys: Any = None,
    login_store: Any = None,
    login_sealer: Any = None,
    login_usage: Any = None,
    sandbox_policies: Any = None,
    sandbox_policy_writer: Any = None,
    sandbox_policy_write_attempts: int = 3,
    sandbox_audit: Any = None,
    **options: Any,
) -> AgentSessionService:
    """``offers``: every workspace offers everything unless given;
    ``options``: the service's other arguments (the access requests')."""
    return AgentSessionService(
        store=store or SessionStoreInMemoryAdapter(),
        transport=transport
        or AgentTransportInMemoryAdapter(
            state_root=str(tmp_path / "agents"), files_root=str(tmp_path / "files")
        ),
        publisher=publisher or LivePublisherInMemoryAdapter(),
        waits=waits or WaitNotifierRecordingAdapter(),
        profiles=profiles
        if isinstance(profiles, ProfileCatalog)
        else catalog(*profiles),
        clock=clock,
        ids=ids,
        settings=settings or RunnerSettings(idle_check_seconds=0),
        stream_poll_seconds=stream_poll_seconds,
        offers=offers if offers is not None else OfferCheckStaticAdapter(),
        credentials=credentials,
        sandboxes=sandboxes,
        mcp_url=mcp_url,
        mcp_keys=mcp_keys,
        login_store=login_store,
        login_sealer=login_sealer,
        login_usage=login_usage,
        sandbox_policies=sandbox_policies,
        sandbox_policy_writer=sandbox_policy_writer,
        sandbox_policy_write_attempts=sandbox_policy_write_attempts,
        sandbox_audit=sandbox_audit,
        **options,
    )


def events(service: AgentSessionService, session_id: str) -> list[SessionEvent]:
    return service.store.read_events(session_id, limit=1000)


def kinds(service: AgentSessionService, session_id: str) -> list[str]:
    return [e.kind.value for e in events(service, session_id)]


def of_kind(
    service: AgentSessionService, session_id: str, kind: EventKind
) -> list[SessionEvent]:
    return [e for e in events(service, session_id) if e.kind == kind]


def turn_ended(
    service: AgentSessionService, session_id: str, turn_id: str
) -> SessionEvent | None:
    for event in of_kind(service, session_id, EventKind.TURN_END):
        if event.data.get("turn_id") == turn_id:
            return event
    return None


def wait_turn_end(
    service: AgentSessionService, session_id: str, turn_id: str, timeout: float = 15.0
) -> SessionEvent:
    return wait_for(  # type: ignore[return-value]
        lambda: turn_ended(service, session_id, turn_id),
        timeout,
        f"the end of turn {turn_id}",
    )


def wait_state(
    service: AgentSessionService, session_id: str, state: str, timeout: float = 15.0
) -> None:
    wait_for(
        lambda: service.store.get_session(session_id).state.value == state,
        timeout,
        f"state {state}",
    )


def wait_request(
    service: AgentSessionService,
    session_id: str,
    kind: EventKind,
    timeout: float = 15.0,
) -> SessionEvent:
    return wait_for(
        lambda: (of_kind(service, session_id, kind) or [None])[-1],  # type: ignore[list-item]
        timeout,
        kind.value,
    )


def assert_numbered(service: AgentSessionService, session_id: str) -> None:
    """Events 1..n with no gap, and the session at n (once the writes settle)."""

    def settled() -> bool:
        seqs = [e.seq for e in events(service, session_id)]
        assert seqs == list(range(1, len(seqs) + 1)), seqs
        return service.store.get_session(session_id).last_seq == len(seqs)

    wait_for(settled, what="the session's last_seq")


class Sandboxes(SessionSandboxes):
    """One sandbox a session, made at ``now``. ``lose``: it is removed behind
    the service, and the next ``ensure`` makes another, at the time given."""

    FIRST = "2026-12-28T10:00:00+00:00"

    def __init__(self) -> None:
        self.now: str | None = self.FIRST
        self.made: dict[str, SessionSandbox] = {}
        self.deleted: list[str] = []
        self.fail: Exception | None = None

    def ensure(self, session: Session) -> SessionSandbox:
        if self.fail is not None:
            raise self.fail
        if session.id not in self.made:
            self.made[session.id] = SessionSandbox(
                f"env-{session.id}-{self.now}", "/sandbox", self.now
            )
        return self.made[session.id]

    def lose(self, session: Session, now: str | None) -> None:
        del self.made[session.id]
        self.now = now

    def delete(self, session: Session) -> None:
        self.deleted.append(session.id)

    def sweep(self, keep: Any) -> list[str]:
        return []
