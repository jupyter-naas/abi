"""A world for the login tests: the service wired with a real IAM, an activity
log that keeps its entries, recorded audit events, two people and a platform
admin; a fake clock and a fake usage reader."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from naas_abi_core import logger
from naas_abi_core.services.activity_log.ActivityLogPort import (
    ActivityEvent,
    ActivityLogQuery,
    IActivityLogAdapter,
)
from naas_abi_core.services.activity_log.ActivityLogService import ActivityLogService
from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
    LoginSealerAesGcmAdapter,
    SealingKeyInMemory,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreInMemoryAdapter import (
    LoginStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginUsageReaderAdapters import (
    LoginUsageReaderStaticAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    ACKNOWLEDGEMENT_VERSION,
    CLAUDE_CODE_TOKEN,
    Login,
    LoginToken,
)
from naas_abi_core.services.agent_session.tests.machine_support import (
    RecordedEvents,
    as_user,
)
from naas_abi_core.services.agent_session.tests.support import build
from naas_abi_core.services.iam.IAMPorts import PrincipalRecord
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.roles import PLATFORM_ADMIN
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness

T0 = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def fake_token(fill: str = "x") -> str:
    """A token-like value made at run time: none sits in the source."""
    return "sk-ant-" + "oat01-" + fill * 40


class MemoryActivity(IActivityLogAdapter):
    def __init__(self) -> None:
        self.events: list[ActivityEvent] = []

    def record(self, event: ActivityEvent) -> None:
        self.events.append(event)

    def record_many(self, events: list[ActivityEvent]) -> None:
        self.events.extend(events)

    def query(
        self, actor_id: str, query: ActivityLogQuery | None = None
    ) -> list[ActivityEvent]:
        return [e for e in self.events if e.actor_id == actor_id]

    def list_actors(self) -> list[str]:
        return sorted({e.actor_id for e in self.events})

    def shutdown(self) -> None:
        pass


@dataclass
class LoginWorld:
    service: AgentSessionService
    iam: IAMService
    h: IAMHarness
    events: RecordedEvents
    activity: MemoryActivity
    usage: LoginUsageReaderStaticAdapter
    offers: OfferCheckStaticAdapter
    clock: FakeClock
    alice: PrincipalRecord
    bob: PrincipalRecord
    admin: PrincipalRecord

    def add(
        self, user: PrincipalRecord, name: str = "Mine", token: str | None = None
    ) -> Login:
        with as_user(user):
            return self.service.logins.add_login(
                CLAUDE_CODE_TOKEN,
                name,
                token or fake_token(),
                acknowledged=ACKNOWLEDGEMENT_VERSION,
            )

    def token_of(self, user: PrincipalRecord, login_id: str) -> LoginToken:
        return self.service.logins.open_login(login_id, session_owner=user.id)


def login_world(
    tmp_path: Path, *, services: dict[str, Any] | None = None, **build_args: Any
) -> LoginWorld:
    """``services``: more of the engine's services to wire (``document``)."""
    iam = contract_iam()
    events = RecordedEvents()
    activity = MemoryActivity()
    activity_log = wire(ActivityLogService(activity), iam)
    clock = FakeClock(T0)
    usage = LoginUsageReaderStaticAdapter(clock=clock.now)
    offers = OfferCheckStaticAdapter()
    args: dict[str, Any] = {
        "clock": clock,
        "offers": offers,
        "login_store": LoginStoreInMemoryAdapter(),
        "login_sealer": LoginSealerAesGcmAdapter(SealingKeyInMemory()),
        "login_usage": usage,
        **build_args,
    }
    service = wire(
        build(tmp_path, **args),
        iam,
        events=events,
        activity_log=activity_log,
        **(services or {}),
    )
    h = IAMHarness(iam)
    alice, bob, admin = h.user("alice"), h.user("bob"), h.user("root")
    h.attach(PLATFORM_ADMIN, admin.id)
    return LoginWorld(
        service, iam, h, events, activity, usage, offers, clock, alice, bob, admin
    )


@contextmanager
def captured_logs() -> Iterator[list[str]]:
    """Every log line written in the block, at every level, with tracebacks."""
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level=0)
    try:
        yield lines
    finally:
        logger.remove(sink)
