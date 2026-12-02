"""A world for the enrolled-machine tests: the service wired with a real IAM
(every kernel catalog), recorded audit events, two people and a platform
admin."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
)
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
)
from naas_abi_core.services.agent_session.MachinePorts import Enrolment
from naas_abi_core.services.agent_session.tests.support import build
from naas_abi_core.services.iam.IAMPorts import PrincipalRecord
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.roles import PLATFORM_ADMIN
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness


@dataclass
class RecordedEvents:
    emitted: list[Any] = field(default_factory=list)

    def emit(self, event: Any) -> None:
        self.emitted.append(event)

    def of(self, cls: type) -> list[Any]:
        return [e for e in self.emitted if isinstance(e, cls)]


@dataclass
class World:
    service: AgentSessionService
    iam: IAMService
    h: IAMHarness
    events: RecordedEvents
    alice: PrincipalRecord
    bob: PrincipalRecord
    admin: PrincipalRecord


def machine_world(tmp_path: Path, **build_args: Any) -> World:
    iam = contract_iam()
    events = RecordedEvents()
    service = wire(build(tmp_path, **build_args), iam, events=events)
    h = IAMHarness(iam)
    alice, bob, admin = h.user("alice"), h.user("bob"), h.user("root")
    h.attach(PLATFORM_ADMIN, admin.id)
    return World(service, iam, h, events, alice, bob, admin)


def for_user(user: PrincipalRecord) -> CallContext:
    """Nexus's ``api`` acting for ``user``, as on a signed-in route."""
    return CallContext(
        principal=Principal(id="api", kind="service_account", name="api"),
        on_behalf_of=Principal(id=user.id, kind="user"),
    )


@contextmanager
def as_user(user: PrincipalRecord) -> Iterator[None]:
    with use_call_context(for_user(user)):
        yield


@contextmanager
def as_api() -> Iterator[None]:
    """Nexus's ``api`` for no user: the enrol route."""
    with as_service_account("api"):
        yield


FACTS = {
    "name": "Ada's laptop",
    "os": "linux",
    "arch": "x86_64",
    "node_version": "1.0.0",
}


def enrolled(world: World, user: PrincipalRecord, **facts: str) -> Enrolment:
    """A machine of ``user``: a code, then the enrolment through ``api``."""
    with as_user(user):
        code = world.service.machines.create_enrol_code()
    with as_api():
        return world.service.machines.enrol(code.code, **{**FACTS, **facts})
