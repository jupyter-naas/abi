"""Access requests through ``AgentSessionService``, with a real IAM: a draft
chunk of a session's sandbox becomes one record and one event; the floor
refuses at once; approvals for the sandbox, the workspace or the project;
rejections; who may answer; the closes; the watchers (a dropped watch); the
activity log."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
)
from naas_abi_core.services.activity_log.ActivityLogService import (
    ActivityLogService,
)
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSqliteAdapter import (
    ActivityLogSqliteAdapter,
)
from naas_abi_core.services.agent_session.access_requests import (
    AccessRequestService as access_request_service,
)
from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    APPROVED,
    CLOSED,
    PENDING,
    REFUSED,
    REJECTED,
)
from naas_abi_core.services.agent_session.access_requests.AccessRequestService import (
    APPROVED_EVENT,
    REFUSED_EVENT,
    REJECTED_EVENT,
)
from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestInboxAdapters import (
    AccessRequestInboxRecordingAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestStoreInMemoryAdapter import (
    AccessRequestStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreInMemoryAdapter import (
    SandboxPolicyStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterInMemoryAdapter import (
    SandboxPolicyWriterInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AccessRequestNotOpenError,
    EventKind,
    InvalidContentError,
    Session,
    SessionState,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AccessRequestAnswered,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    SOURCE_GRANT,
    AllowedHost,
    HostPattern,
    Placement,
    SandboxPolicyDocument,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyService import (
    UPDATED_EVENT,
)
from naas_abi_core.services.agent_session.tests.machine_support import RecordedEvents
from naas_abi_core.services.agent_session.tests.nats_support import Served
from naas_abi_core.services.agent_session.tests.support import build, of_kind, wait_for
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.roles import ADMIN, MEMBER
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    nats_server,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import (
    NEXUS,
    IAMHarness,
    below,
    org,
    statement,
)

T0 = datetime(2026, 12, 1, tzinfo=UTC)
WS_1 = Placement("org-1", "ws-1")


class World:
    def __init__(
        self,
        tmp_path: Path,
        *,
        watchers: bool = False,
        poll_seconds: float = 3600.0,
        **build_args: Any,
    ) -> None:
        """``poll_seconds``: the watchers' poll (none in the time of a test,
        unless given). ``build_args``: more of the service's (``support.build``)."""
        self.iam = contract_iam()
        self.h = IAMHarness(self.iam)
        self.iam._register_catalog(NEXUS)
        self.ws_1 = self.h.register("ws-1")
        self.ws_2 = self.h.register("ws-2")
        self.org = org("org-1")
        self.org_scope = below("org-1")
        with as_service_account("engine"):
            self.project = self.iam.register_container(
                "work", "project", "p-1", parent=self.ws_1
            ).name
        self.writer = SandboxPolicyWriterInMemoryAdapter()
        self.policies = SandboxPolicyStoreInMemoryAdapter()
        self.requests = AccessRequestStoreInMemoryAdapter()
        self.inbox = AccessRequestInboxRecordingAdapter()
        self.log = ActivityLogService(ActivityLogSqliteAdapter(str(tmp_path / "log")))
        wire(self.log, self.iam)
        self.audit = RecordedEvents()
        self.service = wire(
            build(
                tmp_path,
                sandbox_policies=self.policies,
                sandbox_policy_writer=self.writer,
                access_requests=self.requests,
                access_request_inbox=self.inbox,
                access_request_scan_seconds=0.05,
                access_request_poll_seconds=poll_seconds,
                access_request_watchers=watchers,
                **build_args,
            ),
            self.iam,
            activity_log=self.log,
            events=self.audit,
        )
        self.service.access_watchers.backoff = (0.02, 0.1)
        self.service.start_runner("engine-1")
        self.owner = self.h.user("owen")
        self.h.attach(MEMBER, self.owner.id, scope=self.ws_1)
        self.h.attach(MEMBER, self.owner.id, scope=self.ws_2)
        self.admin = self.h.user("ada")
        self.h.attach(ADMIN, self.admin.id, scope=self.ws_1)

    def close(self) -> None:
        self.service.stop_runner()

    def call(self, who: Any, container: str | None = None):
        """A call of Nexus (``api``) for ``who``."""
        return use_call_context(
            CallContext(
                principal=service_account("api"),
                on_behalf_of=self.h.context(who).principal,
                container=container or self.ws_1,
            )
        )

    def session(
        self,
        sandbox_id: str,
        placement: Placement = WS_1,
        *,
        state: SessionState = SessionState.IDLE,
    ) -> Session:
        """A live session of ``owen`` with its sandbox, written directly (no
        agent)."""
        self.writer.add(sandbox_id, placement, owner=self.owner.id)
        # Placed in IAM as a start places it: its owner acts on it.
        with self.call(self.owner, placement.container()):
            self.service._guard.place_new(
                "session", [self.owner.id, f"s-{sandbox_id}"], action="StartSession"
            )
        return self.service.store.create_session(
            Session(
                id=f"s-{sandbox_id}",
                owner=self.owner.id,
                workspace_id=placement.workspace,
                profile_id="fake",
                state=state,
                created_at=T0,
                updated_at=T0,
                last_activity_at=T0,
                container=placement.container(),
                environment_id=sandbox_id,
            )
        )

    def drain(self, session: Session) -> int:
        with as_service_account("engine"):
            return self.service.access_watchers.drain(
                session.environment_id or "", session.id
            )

    def ask(self, session: Session, host: str, **options: Any) -> Any:
        """The sandbox denies ``host``: one chunk, read by the watchers. The
        request of it."""
        chunk = self.writer.propose(session.environment_id or "", host, **options)
        self.drain(session)
        return self.request_of(session, chunk.id)

    def request_of(self, session: Session, chunk_id: str) -> Any:
        from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
            request_id,
        )

        return self.requests.get(request_id(session.environment_id or "", chunk_id))

    def events(self, session: Session, kind: EventKind) -> list[Any]:
        return of_kind(self.service, session.id, kind)

    def entries(self, actor_id: str, event_type: str) -> list[Any]:
        with as_service_account("engine"):
            return [e for e in self.log.query(actor_id) if e.event_type == event_type]

    def save(self, container: str, document: SandboxPolicyDocument) -> None:
        with as_service_account("engine"):
            current = self.policies.get(container)
            self.policies.put(
                document.but(
                    container=container,
                    version=current.version if current is not None else 0,
                )
            )


@pytest.fixture
def world(tmp_path: Path):
    world = World(tmp_path)
    yield world
    world.close()


def grant_hosts(world: World, sandbox_id: str) -> set[str]:
    policy = world.writer.policies.get(sandbox_id)
    if policy is None:
        return set()
    return {r.host for r in policy.rules if r.source == SOURCE_GRANT}


def hosts(world: World, sandbox_id: str) -> set[str]:
    policy = world.writer.policies.get(sandbox_id)
    return {r.host for r in policy.rules} if policy is not None else set()


# -- a chunk ----------------------------------------------------------------------------


def test_a_draft_makes_one_event_and_one_record(world):
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com", binary="/usr/bin/python3")
    assert request.state == PENDING and request.announced
    assert (request.host, request.port, request.binary) == (
        "api.example.com",
        443,
        "/usr/bin/python3",
    )
    assert request.container == world.ws_1
    (event,) = world.events(session, EventKind.ACCESS_REQUEST)
    assert event.data["request_id"] == request.id
    assert event.data["host"] == "api.example.com"
    assert event.data["rule"]["host"] == "api.example.com"
    assert event.data["container"] == world.ws_1
    assert world.inbox.history == [("open", request.id)]
    # The same chunk read again (a second notification): nothing new.
    world.writer.notify_update("w1.a")
    world.drain(session)
    world.drain(session)
    assert len(world.events(session, EventKind.ACCESS_REQUEST)) == 1
    assert len(world.requests.list(placement=WS_1).items) == 1
    assert world.inbox.history == [("open", request.id)]
    # The review token is never in the event nor the record.
    token = world.writer.chunk("w1.a", request.chunk_id).review_token
    assert token not in repr(event.data) and token not in repr(request)


def test_a_host_name_is_kept_in_lower_case(world):
    session = world.session("w1.a")
    request = world.ask(session, "API.Example.COM")
    assert request.host == "api.example.com"


# -- the floor --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("floor", "host", "why"),
    [
        (
            SandboxPolicyDocument(
                container="", blocked=(HostPattern("*.bad.example"),)
            ),
            "x.bad.example",
            "Blocked by the organization",
        ),
        (
            SandboxPolicyDocument(
                container="", may_allow=(HostPattern("*.example.com"),)
            ),
            "pypi.org",
            "Outside the organization's boundary",
        ),
        (
            SandboxPolicyDocument(container="", access_requests=False),
            "pypi.org",
            "does not take access requests",
        ),
    ],
)
def test_the_floor_refuses_at_once(world, floor, host, why):
    world.save(world.org, floor)
    session = world.session("w1.a")
    request = world.ask(session, host)
    assert request.state == REFUSED
    assert why in request.reason
    assert request.decided_by == "engine"
    assert world.writer.answers == [("reject", "w1.a", request.chunk_id)]
    assert world.events(session, EventKind.ACCESS_REQUEST) == []
    assert world.inbox.history == []
    (entry,) = world.entries("engine", REFUSED_EVENT)
    assert entry.attributes["host"] == host
    assert why in entry.attributes["reason"]
    # Read again: still one record, one entry, one rejection.
    world.writer.notify_update("w1.a")
    world.drain(session)
    assert len(world.entries("engine", REFUSED_EVENT)) == 1
    assert len(world.writer.answers) == 1


def test_a_block_of_the_workspace_refuses_too(world):
    world.save(
        world.ws_1,
        SandboxPolicyDocument(container="", blocked=(HostPattern("x.test"),)),
    )
    session = world.session("w1.a")
    request = world.ask(session, "x.test")
    assert request.state == REFUSED
    assert "Blocked by the workspace" in request.reason


def test_the_floor_is_checked_again_before_a_late_announce(world):
    """The floor's documents did not read at the first read of the chunk: the
    request stays to show. The next read checks the floor first: a host the
    organisation blocks is refused, with no event and no inbox item."""
    session = world.session("w1.a")
    world.save(
        world.org,
        SandboxPolicyDocument(container="", blocked=(HostPattern("api.example.com"),)),
    )
    real = world.policies.get
    failed: list[str] = []

    def once(container: str) -> Any:
        if not failed:
            failed.append(container)
            raise RuntimeError("the store is not there")
        return real(container)

    world.policies.get = once
    request = world.ask(session, "api.example.com")
    assert failed and (request.state, request.announced) == (PENDING, False)
    assert world.writer.answers == []
    world.drain(session)
    held = world.requests.get(request.id)
    assert held.state == REFUSED and "Blocked by the organization" in held.reason
    assert world.events(session, EventKind.ACCESS_REQUEST) == []
    assert world.inbox.history == []
    assert world.writer.answers == [("reject", "w1.a", request.chunk_id)]
    assert len(world.entries("engine", REFUSED_EVENT)) == 1


def test_a_long_binary_path_is_kept_for_the_rule(world):
    """An event shows the start of a long path; the rule names all of it."""
    session = world.session("w1.a")
    binary = "/opt/" + "b" * 400
    request = world.ask(session, "api.example.com", binary=binary)
    assert request.binary == binary
    (event,) = world.events(session, EventKind.ACCESS_REQUEST)
    assert binary.startswith(event.data["binary"]) and len(event.data["binary"]) < 400
    with world.call(world.admin):
        world.service.answer_access(
            session.id, request.id, approve=True, scope="workspace"
        )
    assert world.policies.get(world.ws_1).allowed[0].binaries == (binary,)


@pytest.mark.parametrize(
    "binary",
    ["/opt/" + "b" * 1100, "", "bin/curl", "/usr/bin/*", "/**"],
    ids=["too-long", "none", "relative", "glob", "any"],
)
def test_a_process_a_policy_cannot_name_is_refused(world, binary):
    """A grant must name the process that asked: a path a policy does not
    take, or none at all, would make a rule for any process (``/**``)."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com", binary=binary)
    assert request.state == REFUSED
    assert "process" in request.reason or "binary path" in request.reason
    assert world.events(session, EventKind.ACCESS_REQUEST) == []
    assert world.writer.answers == [("reject", "w1.a", request.chunk_id)]
    assert len(request.binary) <= 1025  # the record keeps no more


def test_a_rule_with_a_glob_and_no_binary_is_refused(world):
    """No binary, and the proposed rule names every binary: the floor
    refuses it (a grant would let any process through)."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    for glob in ("/**", "/usr/bin/*"):
        asked = request.but(binary="", rule={**request.rule, "binaries": [glob]})
        assert "glob" in world.service.access_ops.floor(asked)


def test_a_grant_that_names_no_process_is_left_out(world):
    """A second guard: an approved grant with no binary (an older record)
    never reaches the composer, which would give it every binary."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    held = world.requests.get(request.id)
    world.requests.put(
        held.but(state=APPROVED, scope="sandbox", binary="", rule={}, decided_at=T0)
    )
    sandbox = world.writer.sandbox("w1.a")
    assert world.service.access_ops.grants(sandbox) == []


def test_a_rule_for_more_than_one_connection_is_refused(world):
    """``ApproveDraftChunk`` adds the whole rule: a chunk whose rule names
    more than the one host, port and binary that the floor checks is
    refused at once, with no prompt."""
    session = world.session("w1.a")
    request = world.ask(
        session, "api.example.com", too_wide="The rule names more than one endpoint"
    )
    assert request.state == REFUSED
    assert request.reason == "The rule names more than one endpoint"
    assert world.writer.answers == [("reject", "w1.a", request.chunk_id)]
    assert world.events(session, EventKind.ACCESS_REQUEST) == []
    assert world.inbox.history == []
    (entry,) = world.entries("engine", REFUSED_EVENT)
    assert "more than one endpoint" in entry.attributes["reason"]


@pytest.mark.parametrize("scope", ["sandbox", "workspace"])
def test_an_approval_checks_the_rule_of_the_chunk_it_reads_again(world, scope):
    """The chunk read again at an approval asks for more than the shown
    request: refused (422), nothing approved, nothing added to a list, the
    request still pending."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    (chunk,) = world.writer.chunks["w1.a"]
    world.writer.chunks["w1.a"][0] = chunk.__class__(
        **{**chunk.__dict__, "too_wide": "The rule names addresses (allowed_ips)"}
    )
    with (
        world.call(world.admin),
        pytest.raises(InvalidContentError, match="allowed_ips"),
    ):
        world.service.answer_access(session.id, request.id, approve=True, scope=scope)
    assert world.requests.get(request.id).state == PENDING
    assert world.writer.answers == []
    assert grant_hosts(world, "w1.a") == set()
    held = world.policies.get(world.ws_1)
    assert held is None or not held.allowed


#: What the sandbox can change of a chunk that waits for its answer.
OTHER_CONNECTIONS = {
    "host": {"host": "other.example.com"},
    "port": {"port": 8443},
    "no port": {"port": 0},
    "process": {"binary": "/usr/bin/other", "binaries": ("/usr/bin/other",)},
    "rule's process": {"binaries": ("/usr/bin/other",)},
    "protocol": {"protocol": "tcp"},
    "access": {"access": "full"},
}


@pytest.mark.parametrize("scope", ["sandbox", "workspace"])
@pytest.mark.parametrize("other", list(OTHER_CONNECTIONS))
def test_an_approval_refuses_a_chunk_that_asks_for_another_connection(
    world, scope, other
):
    """The rule read again at an approval is not the one of the stored
    request: refused (422), nothing approved, nothing added to a list, the
    request still pending."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    (chunk,) = world.writer.chunks["w1.a"]
    world.writer.chunks["w1.a"][0] = replace(chunk, **OTHER_CONNECTIONS[other])
    with (
        world.call(world.admin),
        pytest.raises(InvalidContentError, match="another connection"),
    ):
        world.service.answer_access(session.id, request.id, approve=True, scope=scope)
    assert world.requests.get(request.id).state == PENDING
    assert world.writer.answers == []
    assert grant_hosts(world, "w1.a") == set()
    held = world.policies.get(world.ws_1)
    assert held is None or not held.allowed
    # The person can still reject it.
    with world.call(world.admin):
        world.service.answer_access(session.id, request.id, approve=False)
    assert world.writer.answers == [("reject", "w1.a", request.chunk_id)]


def test_an_approval_takes_the_same_connection_read_again(world):
    """The same rule with another count, token, name or letter case of its
    host is the one that the person saw."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    (chunk,) = world.writer.chunks["w1.a"]
    world.writer.chunks["w1.a"][0] = replace(
        chunk, host="API.example.com", hit_count=9, review_token="later"
    )
    with world.call(world.admin):
        answered = world.service.answer_access(session.id, request.id, approve=True)
    assert answered.state == APPROVED


@pytest.mark.parametrize(
    "change",
    [{"host": "other.example.com"}, {"too_wide": "The rule names no valid port"}],
    ids=["another host", "too wide"],
)
def test_a_chunk_changed_after_its_approval_is_not_approved_again(
    world, change, monkeypatch
):
    """The sandbox did not take an approval, and then changed the chunk: the
    next read rejects the chunk (the sandbox asks again), it never approves
    the other rule. The sandbox gets a text for it, not the approver's."""
    reasons: list[str] = []
    real_reject = world.writer.reject_draft

    def reject(sandbox_id: str, chunk_id: str, reason: str) -> None:
        reasons.append(reason)
        real_reject(sandbox_id, chunk_id, reason)

    monkeypatch.setattr(world.writer, "reject_draft", reject)
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    (chunk,) = world.writer.chunks["w1.a"]
    held = world.requests.get(request.id)
    world.requests.put(
        held.but(state=APPROVED, scope="workspace", decided_by="x", decided_at=T0)
    )
    world.writer.chunks["w1.a"][0] = replace(chunk, **change)
    world.drain(session)
    assert world.writer.answers == [("reject", "w1.a", request.chunk_id)]
    assert reasons == ["The rule changed after its approval: ask again"]
    assert world.requests.get(request.id).state == APPROVED


def test_an_address_is_refused(world):
    session = world.session("w1.a")
    request = world.ask(session, "10.0.0.7", port=5432, protocol="tcp")
    assert request.state == REFUSED
    assert "Not a host name" in request.reason


# -- the host that the sandbox runs on --------------------------------------------------


@pytest.mark.parametrize(
    "host", ["host.openshell.internal", "host.docker.internal", "localhost"]
)
def test_a_request_for_the_host_is_refused_at_once(world, host):
    """With the supervisor on the host's network, these names are the host's
    loopback (its databases, its API): no one is asked."""
    session = world.session("w1.a")
    request = world.ask(
        session, host, port=5432, protocol="tcp", binary="/usr/bin/curl"
    )
    assert request.state == REFUSED
    assert "reaches the host that the sandbox runs on" in request.reason
    assert world.writer.answers == [("reject", "w1.a", request.chunk_id)]
    assert world.events(session, EventKind.ACCESS_REQUEST) == []
    assert world.inbox.history == []


def _pending_for_the_host(world, monkeypatch, session):
    """A request for the host that is pending: asked before the floor
    refused the host."""
    monkeypatch.setattr(access_request_service, "host_refusal", lambda host: None)
    request = world.ask(
        session,
        "host.openshell.internal",
        port=5432,
        protocol="tcp",
        binary="/usr/bin/curl",
    )
    monkeypatch.undo()
    assert request.state == PENDING
    return request


@pytest.mark.parametrize("scope", ["sandbox", "workspace", "project"])
def test_an_approval_for_the_host_is_refused_at_each_scope(world, monkeypatch, scope):
    session = world.session("p1.a", Placement("org-1", "ws-1", "p-1"))
    request = _pending_for_the_host(world, monkeypatch, session)
    with (
        world.call(world.admin),
        pytest.raises(
            InvalidContentError, match="reaches the host that the sandbox runs on"
        ),
    ):
        world.service.answer_access(session.id, request.id, approve=True, scope=scope)
    assert world.requests.get(request.id).state == PENDING
    assert world.writer.answers == []
    assert grant_hosts(world, "p1.a") == set()
    assert "host.openshell.internal" not in hosts(world, "p1.a")
    for container in (world.org, world.ws_1, world.project):
        held = world.policies.get(container)
        assert held is None or not held.allowed
    # A rejection still works.
    with world.call(world.admin):
        world.service.answer_access(session.id, request.id, approve=False)
    assert world.requests.get(request.id).state == REJECTED


def test_a_save_that_allows_the_host_is_refused(world):
    with (
        world.call(world.admin),
        pytest.raises(
            InvalidContentError, match="reaches the host that the sandbox runs on"
        ),
    ):
        world.service.update_sandbox_policy(
            SandboxPolicyDocument(
                container="",
                allowed=(
                    AllowedHost(
                        "host.openshell.internal",
                        port=5432,
                        binaries=("/usr/bin/curl",),
                        protocol="tcp",
                        access="full",
                    ),
                ),
            )
        )
    assert world.policies.get(world.ws_1) is None


def test_an_entry_for_the_host_stored_before_never_reaches_a_sandbox(world):
    """Stored before ABI refused it: the sandbox does not get it, the
    effective policy says why, and a save of other changes keeps it."""
    stored = AllowedHost(
        "host.openshell.internal",
        port=5432,
        binaries=("/usr/bin/curl",),
        protocol="tcp",
        access="full",
    )
    world.save(world.ws_1, SandboxPolicyDocument(container="", allowed=(stored,)))
    session = world.session("w1.a")
    world.service.policy_ops.apply_one(world.writer.sandbox(session.environment_id))
    assert "host.openshell.internal" not in hosts(world, "w1.a")
    with world.call(world.admin):
        effective = world.service.effective_sandbox_policy()
        assert [(i.rule.host, i.reason) for i in effective.policy.inactive] == [
            ("host.openshell.internal", "host")
        ]
        world.service.update_sandbox_policy(
            SandboxPolicyDocument(
                container="", allowed=(stored, AllowedHost("api.example.com"))
            )
        )
    assert "api.example.com" in hosts(world, "w1.a")
    assert "host.openshell.internal" not in hosts(world, "w1.a")


def test_the_organisation_blocks_the_host_by_name(world):
    """The organisation may block it (a block is a pattern): its workspaces
    keep their other entries."""
    world.save(
        world.org,
        SandboxPolicyDocument(
            container="", blocked=(HostPattern("host.openshell.internal"),)
        ),
    )
    with world.call(world.admin):
        world.service.update_sandbox_policy(
            SandboxPolicyDocument(
                container="", allowed=(AllowedHost("api.example.com"),)
            )
        )
    session = world.session("w1.a")
    world.service.policy_ops.apply_one(world.writer.sandbox(session.environment_id))
    assert "api.example.com" in hosts(world, "w1.a")


def test_a_request_for_a_host_the_platform_blocks_is_refused(world, monkeypatch):
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        PolicyBase,
    )

    monkeypatch.setattr(
        world.writer, "_base", PolicyBase(blocked=(HostPattern("*.internal.test"),))
    )
    session = world.session("w1.a")
    request = world.ask(session, "db.internal.test", port=5432, protocol="tcp")
    assert request.state == REFUSED
    assert request.reason == "Blocked by the platform (*.internal.test)"
    with (
        world.call(world.admin),
        pytest.raises(InvalidContentError, match="blocked by the platform"),
    ):
        world.service.update_sandbox_policy(
            SandboxPolicyDocument(
                container="", allowed=(AllowedHost("db.internal.test", port=5432),)
            )
        )


# -- approvals --------------------------------------------------------------------------


def test_an_approval_for_the_sandbox_is_a_grant_until_a_block(world):
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    with world.call(world.admin):
        answered = world.service.answer_access(session.id, request.id, approve=True)
    assert (answered.state, answered.scope, answered.decided_by) == (
        APPROVED,
        "sandbox",
        world.admin.id,
    )
    assert world.writer.answers == [("approve", "w1.a", request.chunk_id)]
    assert grant_hosts(world, "w1.a") == {"api.example.com"}
    (answer,) = world.events(session, EventKind.ACCESS_ANSWER)
    assert answer.data == {
        "request_id": request.id,
        "outcome": APPROVED,
        "scope": "sandbox",
        "by": world.admin.id,
    }
    assert world.inbox.history == [("open", request.id), ("close", request.id)]
    (entry,) = world.entries(world.admin.id, APPROVED_EVENT)
    assert entry.attributes["scope"] == "sandbox"
    assert entry.attributes["host"] == "api.example.com"
    # A later save of the workspace writes the sandbox again: the grant stays.
    with world.call(world.admin):
        world.service.update_sandbox_policy(
            SandboxPolicyDocument(container="", allowed=(AllowedHost("b.example.com"),))
        )
    assert grant_hosts(world, "w1.a") == {"api.example.com"}
    assert "b.example.com" in hosts(world, "w1.a")
    # Another sandbox of the workspace does not get it.
    other = world.session("w1.b")
    world.service.policy_ops.apply_one(world.writer.sandbox(other.environment_id))
    assert "api.example.com" not in hosts(world, "w1.b")
    # A block removes it.
    with world.call(world.admin):
        world.service.update_sandbox_policy(
            SandboxPolicyDocument(
                container="",
                allowed=(AllowedHost("b.example.com"),),
                blocked=(HostPattern("api.example.com"),),
            )
        )
    assert grant_hosts(world, "w1.a") == set()


def test_an_approval_for_the_workspace_goes_in_its_allowed_list(world):
    first = world.session("w1.a")
    second = world.session("w1.b")
    world.session("w2.c", Placement("org-1", "ws-2"))
    request = world.ask(first, "api.example.com", binary="/usr/bin/curl")
    with world.call(world.admin):
        answered = world.service.answer_access(
            first.id, request.id, approve=True, scope="workspace"
        )
    assert (answered.state, answered.scope) == (APPROVED, "workspace")
    document = world.policies.get(world.ws_1)
    assert [e.host for e in document.allowed] == ["api.example.com"]
    assert document.allowed[0].binaries == ("/usr/bin/curl",)
    # The note is for a person: what asked and when, not the request's id.
    note = document.allowed[0].note
    assert note.startswith("Allowed from an access request by /usr/bin/curl on ")
    assert "ar_" not in note
    assert "api.example.com" in hosts(world, "w1.a")
    assert "api.example.com" in hosts(world, "w1.b")
    assert "api.example.com" not in hosts(world, "w2.c")
    assert grant_hosts(world, "w1.a") == set()  # not a grant: the list's
    assert world.writer.answers == [("approve", "w1.a", request.chunk_id)]
    assert second.id != first.id
    # Audited as a change of the policy and as an approval.
    (update,) = world.entries(world.admin.id, UPDATED_EVENT)
    assert update.attributes["container"] == world.ws_1
    assert update.attributes["access_request"] == request.id
    (entry,) = world.entries(world.admin.id, APPROVED_EVENT)
    assert entry.attributes["scope"] == "workspace"


def test_an_approval_for_the_project_goes_in_its_allowed_list(world):
    session = world.session("p1.a", Placement("org-1", "ws-1", "p-1"))
    request = world.ask(session, "api.example.com")
    with world.call(world.admin):
        world.service.answer_access(
            session.id, request.id, approve=True, scope="project"
        )
    assert [e.host for e in world.policies.get(world.project).allowed] == [
        "api.example.com"
    ]
    assert world.policies.get(world.ws_1) is None


def test_a_project_scope_needs_a_sandbox_in_a_project(world):
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    with world.call(world.admin), pytest.raises(InvalidContentError, match="project"):
        world.service.answer_access(
            session.id, request.id, approve=True, scope="project"
        )
    assert world.requests.get(request.id).state == PENDING


def test_an_approval_checks_the_floor_again(world):
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    world.save(
        world.org,
        SandboxPolicyDocument(container="", blocked=(HostPattern("api.example.com"),)),
    )
    with world.call(world.admin), pytest.raises(InvalidContentError, match="floor"):
        world.service.answer_access(session.id, request.id, approve=True)
    assert world.requests.get(request.id).state == PENDING
    assert world.writer.answers == []


def test_a_rejection_rejects_the_chunk(world):
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    with world.call(world.admin):
        answered = world.service.answer_access(session.id, request.id, approve=False)
    assert answered.state == REJECTED and answered.scope == ""
    assert world.writer.answers == [("reject", "w1.a", request.chunk_id)]
    (answer,) = world.events(session, EventKind.ACCESS_ANSWER)
    assert answer.data["outcome"] == REJECTED
    assert world.entries(world.admin.id, REJECTED_EVENT)
    assert grant_hosts(world, "w1.a") == set()


def test_an_answered_request_is_a_conflict(world):
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    with world.call(world.admin):
        world.service.answer_access(session.id, request.id, approve=False)
        with pytest.raises(AccessRequestNotOpenError) as raised:
            world.service.answer_access(session.id, request.id, approve=True)
    assert raised.value.status == 409
    assert len(world.writer.answers) == 1


def test_a_chunk_the_sandbox_dropped_closes_the_request(world):
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    world.writer.chunks["w1.a"].clear()
    with world.call(world.admin), pytest.raises(AccessRequestNotOpenError):
        world.service.answer_access(
            session.id, request.id, approve=True, scope="workspace"
        )
    closed = world.requests.get(request.id)
    assert closed.state == CLOSED
    # No one decided it: the answer that claimed it leaves no trace.
    assert (closed.decided_by, closed.decided_at, closed.scope) == ("", None, "")
    # The session's card closes: an answer event with the outcome "closed".
    (closed,) = world.events(session, EventKind.ACCESS_ANSWER)
    assert closed.data["request_id"] == request.id
    assert closed.data["outcome"] == CLOSED
    assert closed.data["by"] is None
    assert "does not hold it" in closed.data["reason"]


@pytest.mark.parametrize("approve", [True, False])
def test_a_watcher_waits_for_an_answer_in_progress(world, approve):
    """A watcher reads the chunk between the answer's claim and its call to
    the sandbox (an agent that tries again): it waits for the answer, and the
    sandbox gets one answer, the approver's."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    # The first call of the answer to the sandbox: a watcher reads meanwhile.
    method = "drafts" if approve else "reject_draft"
    real = getattr(world.writer, method)
    reader: list[threading.Thread] = []

    def meanwhile(*args: Any) -> Any:
        if not reader and threading.current_thread() is threading.main_thread():
            reader.append(threading.Thread(target=world.drain, args=(session,)))
            reader[0].start()
            reader[0].join(timeout=0.5)  # it waits for the answer
        return real(*args)

    setattr(world.writer, method, meanwhile)
    with world.call(world.admin):
        answered = world.service.answer_access(session.id, request.id, approve=approve)
    reader[0].join(timeout=5)
    assert not reader[0].is_alive()
    assert answered.state == (APPROVED if approve else REJECTED)
    assert world.requests.get(request.id).state == answered.state
    assert world.writer.answers == [
        ("approve" if approve else "reject", "w1.a", request.chunk_id)
    ]
    if approve:
        assert grant_hosts(world, "w1.a") == {"api.example.com"}


def test_a_failed_sandbox_approval_leaves_the_request_open(world):
    """Nothing changed: the request is pending again, and no grant."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    real = world.writer.approve_draft

    def unavailable(*args: Any) -> None:
        raise RuntimeError("UNAVAILABLE")

    world.writer.approve_draft = unavailable
    with world.call(world.admin), pytest.raises(RuntimeError):
        world.service.answer_access(session.id, request.id, approve=True)
    held = world.requests.get(request.id)
    assert (held.state, held.scope, held.decided_by) == (PENDING, "", "")
    assert grant_hosts(world, "w1.a") == set()
    world.writer.approve_draft = real
    with world.call(world.admin):
        world.service.answer_access(session.id, request.id, approve=True)
    assert grant_hosts(world, "w1.a") == {"api.example.com"}


def test_a_workspace_approval_stands_when_the_sandbox_fails(world):
    """The workspace's list holds the host: the request stays approved, and
    the next read of the chunk approves it in the sandbox."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    real = world.writer.approve_draft

    def unavailable(*args: Any) -> None:
        raise RuntimeError("UNAVAILABLE")

    world.writer.approve_draft = unavailable
    with world.call(world.admin):
        answered = world.service.answer_access(
            session.id, request.id, approve=True, scope="workspace"
        )
    assert (answered.state, answered.scope) == (APPROVED, "workspace")
    assert world.requests.get(request.id).state == APPROVED
    assert [e.host for e in world.policies.get(world.ws_1).allowed] == [
        "api.example.com"
    ]
    assert world.writer.answers == []
    # A rejection now is a conflict: the record and the list agree.
    with world.call(world.admin), pytest.raises(AccessRequestNotOpenError):
        world.service.answer_access(session.id, request.id, approve=False)
    world.writer.approve_draft = real
    world.drain(session)
    assert world.writer.answers == [("approve", "w1.a", request.chunk_id)]
    assert world.requests.get(request.id).state == APPROVED


@pytest.mark.parametrize("approve", [True, False])
def test_an_answer_the_sandbox_took_before_it_failed_stands(world, approve):
    """The sandbox took the answer, then the call failed (a timeout): the
    chunk is not pending any more, so the decision stands (and a sandbox
    approval's grant)."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    method = "approve_draft" if approve else "reject_draft"
    real = getattr(world.writer, method)

    def took_then_failed(*args: Any) -> None:
        real(*args)
        raise TimeoutError("the answer of the gateway did not come")

    setattr(world.writer, method, took_then_failed)
    with world.call(world.admin):
        answered = world.service.answer_access(session.id, request.id, approve=approve)
    assert answered.state == (APPROVED if approve else REJECTED)
    assert world.requests.get(request.id).state == answered.state
    if approve:
        assert grant_hosts(world, "w1.a") == {"api.example.com"}
    assert world.events(session, EventKind.ACCESS_ANSWER)


def test_an_answer_does_not_wait_for_the_inbox_of_its_request(world):
    """The event and the inbox item come after the request's lock: an answer
    meanwhile does not wait for them, and the item is closed at the end."""
    session = world.session("w1.a")
    world.writer.propose("w1.a", "api.example.com")
    opening, release = threading.Event(), threading.Event()
    real = world.inbox.open

    def slow(request: Any) -> None:
        opening.set()
        release.wait(5)
        real(request)

    world.inbox.open = slow
    reader = threading.Thread(target=world.drain, args=(session,))
    reader.start()
    try:
        assert opening.wait(5)
        request = world.request_of(session, "chunk-1")
        answered: list[Any] = []

        def answer() -> None:
            with world.call(world.admin):
                answered.append(
                    world.service.answer_access(session.id, request.id, approve=False)
                )

        answering = threading.Thread(target=answer)
        answering.start()
        answering.join(timeout=3)
        assert not answering.is_alive() and answered[0].state == REJECTED
    finally:
        release.set()
        reader.join(timeout=5)
    assert world.inbox.history[-1] == ("close", request.id)
    assert world.inbox.open_keys == set()


def test_an_event_not_written_in_time_is_not_written_later(world):
    """A watcher's event waits ``ACCESS_NOTE_SECONDS`` at most for the loop;
    one that waited too long is cancelled: the next read writes it once."""
    session = world.session("w1.a")
    runner = world.service.runner
    runner._loop.call_soon_threadsafe(time.sleep, 0.5)  # the loop is busy
    with pytest.raises(TimeoutError):
        runner.note_event(
            session.id, EventKind.ACCESS_REQUEST, {"request_id": "x"}, timeout=0.05
        )
    time.sleep(0.6)
    assert world.events(session, EventKind.ACCESS_REQUEST) == []


def test_an_announce_never_writes_a_record_an_answer_holds(world):
    """The event write of a read is slow; meanwhile an approval fails with no
    clear outcome and the chunk is still pending. The approval puts the
    request back to pending: the read's mark came before (under the lock),
    so it does not change the record under the answer."""
    session = world.session("w1.a")
    world.writer.propose("w1.a", "api.example.com")
    writing, release = threading.Event(), threading.Event()
    note = world.service.access_ops._note

    def slow_note(*args: Any) -> bool:
        writing.set()
        release.wait(5)
        return note(*args)

    world.service.access_ops._note = slow_note
    reader = threading.Thread(target=world.drain, args=(session,))
    reader.start()
    assert writing.wait(5)
    request = world.request_of(session, "chunk-1")
    assert (request.state, request.announced) == (PENDING, True)

    def unclear(*args: Any) -> None:
        release.set()
        reader.join(timeout=5)  # the read ends during the answer
        raise TimeoutError("the answer of the gateway did not come")

    world.writer.approve_draft = unclear
    with world.call(world.admin), pytest.raises(TimeoutError):
        world.service.answer_access(session.id, request.id, approve=True)
    held = world.requests.get(request.id)
    assert (held.state, held.announced, held.decided_by) == (PENDING, True, "")
    assert len(world.events(session, EventKind.ACCESS_REQUEST)) == 1
    assert world.writer.answers == []


def test_a_second_reader_writes_no_second_event(world):
    """Two reads of one chunk at once (an old follower and a new one): the
    first one's mark stops the second one's event."""
    session = world.session("w1.a")
    world.writer.propose("w1.a", "api.example.com")
    writing, release = threading.Event(), threading.Event()
    note = world.service.access_ops._note

    def slow_note(*args: Any) -> bool:
        writing.set()
        release.wait(5)
        return note(*args)

    world.service.access_ops._note = slow_note
    first = threading.Thread(target=world.drain, args=(session,))
    first.start()
    assert writing.wait(5)
    world.service.access_ops._note = note
    world.drain(session)  # the second read, while the first one writes
    release.set()
    first.join(timeout=5)
    assert len(world.events(session, EventKind.ACCESS_REQUEST)) == 1
    request = world.request_of(session, "chunk-1")
    assert world.inbox.history == [("open", request.id)]


def test_an_event_not_written_is_written_by_the_next_read(world):
    """A write that fails clears the mark; the next read writes the event."""
    session = world.session("w1.a")
    note = world.service.access_ops._note

    def failing(*args: Any) -> bool:
        raise RuntimeError("the loop is gone")

    world.service.access_ops._note = failing
    request = world.ask(session, "api.example.com")
    assert (request.state, request.announced) == (PENDING, False)
    world.service.access_ops._note = note
    world.drain(session)
    assert len(world.events(session, EventKind.ACCESS_REQUEST)) == 1
    assert world.request_of(session, request.chunk_id).announced


def test_an_unknown_scope_or_request_is_refused(world):
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    with world.call(world.admin):
        with pytest.raises(InvalidContentError, match="scope"):
            world.service.answer_access(
                session.id, request.id, approve=True, scope="organisation"
            )
        with pytest.raises(ResourceNotFoundError):
            world.service.answer_access(session.id, "ar_nothing", approve=True)
        with pytest.raises(ResourceNotFoundError):
            world.service.answer_access("s-other", request.id, approve=True)


def test_an_answer_made_in_another_container_finds_no_request(world):
    """A call made in a workspace (or a project) answers only the requests of
    its sandboxes: a caller that checked a rule of that workspace (Nexus: the
    feature) never answers one of another workspace."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    for elsewhere in (world.ws_2, world.project):
        with world.call(world.admin, elsewhere), pytest.raises(ResourceNotFoundError):
            world.service.answer_access(session.id, request.id, approve=False)
    assert world.requests.get(request.id).state == PENDING
    with world.call(world.admin, world.org):
        rejected = world.service.answer_access(session.id, request.id, approve=False)
    assert rejected.state == REJECTED


def test_a_call_container_that_does_not_parse_holds_no_request(world, monkeypatch):
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    policy = world.service.access_ops.policy
    monkeypatch.setattr(policy, "_call_container", lambda: "not a container")
    with world.call(world.admin), pytest.raises(ResourceNotFoundError):
        world.service.answer_access(session.id, request.id, approve=False)
    assert world.requests.get(request.id).state == PENDING


def test_a_call_container_of_another_kind_leaves_it_to_iam(world, monkeypatch):
    """A call made in a container that is in no organisation, workspace or
    project (the platform, a service's own): IAM decides alone. A container
    inside a workspace answers only the requests of that workspace."""
    session = world.session("w1.a")
    first = world.ask(session, "a.example.com")
    second = world.ask(session, "b.example.com")
    third = world.ask(session, "c.example.com")
    policy = world.service.access_ops.policy
    inside_ws_2 = world.ws_2 + "/files:folder/f-1"
    monkeypatch.setattr(policy, "_call_container", lambda: inside_ws_2)
    with world.call(world.admin), pytest.raises(ResourceNotFoundError):
        world.service.answer_access(session.id, first.id, approve=False)
    assert world.requests.get(first.id).state == PENDING
    inside_ws_1 = world.ws_1 + "/files:folder/f-1"
    monkeypatch.setattr(policy, "_call_container", lambda: inside_ws_1)
    with world.call(world.admin):
        answered = world.service.answer_access(session.id, first.id, approve=False)
    assert answered.state == REJECTED
    for elsewhere, request in (
        ("abi:", second),
        ("abi:files:folder/shared", third),
    ):
        monkeypatch.setattr(policy, "_call_container", lambda c=elsewhere: c)
        with world.call(world.admin):
            answered = world.service.answer_access(
                session.id, request.id, approve=False
            )
        assert answered.state == REJECTED


def test_enclosing_placement():
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        enclosing_placement,
    )

    org_1 = "abi:nexus:organization/org-1"
    ws = org_1 + "/nexus:workspace/ws-1"
    assert enclosing_placement(org_1) == Placement(organization="org-1")
    assert enclosing_placement(ws + "/work:project/p-1/files:folder/x") == Placement(
        organization="org-1", workspace="ws-1", project="p-1"
    )
    assert enclosing_placement("abi:") is None
    assert enclosing_placement("abi:files:folder/x/nexus:workspace/ws-1") is None
    for bad in ("not a container", "abi:iam:unresolved/-", "abi:work:project/p-1"):
        with pytest.raises(InvalidContentError):
            enclosing_placement(bad)


# -- who answers ------------------------------------------------------------------------


def test_the_owner_rejects_and_does_not_approve(world):
    session = world.session("w1.a")
    first = world.ask(session, "a.example.com")
    second = world.ask(session, "b.example.com")
    with world.call(world.owner):
        with pytest.raises(PermissionDeniedError):
            world.service.answer_access(session.id, first.id, approve=True)
        rejected = world.service.answer_access(session.id, second.id, approve=False)
    assert rejected.state == REJECTED and rejected.decided_by == world.owner.id
    assert world.requests.get(first.id).state == PENDING


def test_a_member_without_approve_access_is_refused(world):
    member = world.h.user("cora")
    world.h.attach(MEMBER, member.id, scope=world.ws_1)
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    with world.call(member):
        for approve in (True, False):
            with pytest.raises(PermissionDeniedError):
                world.service.answer_access(session.id, request.id, approve=approve)
        with pytest.raises(PermissionDeniedError):
            world.service.list_access_requests()
    assert world.requests.get(request.id).state == PENDING


def test_a_workspace_scope_needs_update_sandbox_policy(world):
    approver = world.h.user("val")
    world.h.grant(
        approver.id,
        statement(
            "Allow",
            ["agent_session:ApproveAccess"],
            [f"{world.ws_1}/agent_session:sandbox_policy/-"],
        ),
    )
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    with world.call(approver):
        with pytest.raises((PermissionDeniedError, ResourceNotFoundError)):
            world.service.answer_access(
                session.id, request.id, approve=True, scope="workspace"
            )
        assert world.requests.get(request.id).state == PENDING
        answered = world.service.answer_access(session.id, request.id, approve=True)
    assert answered.scope == "sandbox"
    assert world.policies.get(world.ws_1) is None


def test_an_approver_lists_the_requests_of_the_container(world):
    session = world.session("w1.a")
    other = world.session("w2.b", Placement("org-1", "ws-2"))
    first = world.ask(session, "a.example.com")
    second = world.ask(session, "b.example.com")
    world.ask(other, "c.example.com")
    with world.call(world.admin):
        world.service.answer_access(session.id, first.id, approve=False)
        listed = world.service.list_access_requests()
        assert {r.id for r in listed.items} == {first.id, second.id}
        pending = world.service.list_access_requests(state=PENDING)
        assert [r.id for r in pending.items] == [second.id]
        page = world.service.list_access_requests(limit=1)
        assert len(page.items) == 1 and page.cursor
        with pytest.raises(InvalidContentError):
            world.service.list_access_requests(state="maybe")


# -- closes -----------------------------------------------------------------------------


def test_a_pending_request_closes_with_its_session(world):
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    with world.call(world.owner):
        world.service.close(session.id)
    assert world.requests.get(request.id).state == CLOSED
    assert world.inbox.history[-1] == ("close", request.id)
    # The session's closed status closes its card: no answer event.
    assert world.events(session, EventKind.ACCESS_ANSWER) == []
    with world.call(world.admin), pytest.raises(AccessRequestNotOpenError):
        world.service.answer_access(session.id, request.id, approve=True)


def test_the_scan_closes_the_requests_of_a_gone_sandbox(world):
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    kept = world.session("w1.b")
    pending = world.ask(kept, "b.example.com")
    world.writer.remove("w1.a")
    with as_service_account("engine"):
        assert world.service.access_watchers.sweep() == 1
    assert world.requests.get(request.id).state == CLOSED
    assert world.requests.get(pending.id).state == PENDING
    (closed,) = world.events(session, EventKind.ACCESS_ANSWER)
    assert (closed.data["outcome"], closed.data["reason"]) == (
        CLOSED,
        "The sandbox is gone",
    )
    assert world.events(kept, EventKind.ACCESS_ANSWER) == []


# -- the watchers -----------------------------------------------------------------------


@pytest.fixture
def watched(tmp_path: Path):
    world = World(tmp_path, watchers=True)
    yield world
    world.close()


def test_the_watchers_follow_each_live_sandbox(watched):
    session = watched.session("w1.a")
    stopped = watched.session("w1.s", state=SessionState.STOPPED)
    wait_for(
        lambda: "w1.a" in watched.service.access_watchers.followed, 5, "a follower"
    )
    wait_for(lambda: watched.writer.watching >= 1, 5, "a watch")
    watched.writer.propose("w1.a", "api.example.com")
    wait_for(lambda: watched.events(session, EventKind.ACCESS_REQUEST), 5, "the event")
    assert "w1.s" not in watched.service.access_watchers.followed
    assert stopped.id != session.id


def test_a_dropped_watch_reconnects_and_reads_the_pending_chunks(watched):
    session = watched.session("w1.a")
    wait_for(lambda: watched.writer.watching >= 1, 5, "a watch")
    # A chunk while the watch is down, with no update on the new watch.
    watched.writer.cut_watches("w1.a")
    watched.writer.propose("w1.a", "api.example.com", update=False)
    wait_for(lambda: watched.events(session, EventKind.ACCESS_REQUEST), 5, "the event")
    # And the new watch follows the next updates.
    watched.writer.propose("w1.a", "b.example.com")
    wait_for(
        lambda: len(watched.events(session, EventKind.ACCESS_REQUEST)) == 2,
        5,
        "the second event",
    )


def test_the_poll_reads_a_chunk_that_no_update_announced(tmp_path):
    """OpenShell 0.1.10's gateway sends no draft update on the stream: a new
    chunk is found by the poll, once."""
    silent = World(tmp_path / "silent", watchers=True)
    try:
        session = silent.session("w1.a")
        wait_for(lambda: silent.writer.watching >= 1, 5, "a watch")
        silent.writer.propose("w1.a", "api.example.com", update=False)
        time.sleep(0.3)  # scans, and no poll
        assert silent.events(session, EventKind.ACCESS_REQUEST) == []
    finally:
        silent.close()
    world = World(tmp_path / "polled", watchers=True, poll_seconds=0.05)
    try:
        session = world.session("w1.a")
        wait_for(lambda: world.writer.watching >= 1, 5, "a watch")
        world.writer.propose("w1.a", "api.example.com", update=False)
        wait_for(
            lambda: world.events(session, EventKind.ACCESS_REQUEST), 5, "the event"
        )
        time.sleep(0.2)  # more polls of the same chunk
        (event,) = world.events(session, EventKind.ACCESS_REQUEST)
        assert event.data["host"] == "api.example.com"
        assert len(world.requests.list(placement=WS_1).items) == 1
    finally:
        world.close()
    assert world.service.access_watchers.followed == set()


def test_the_watchers_stop_with_the_runner(watched):
    watched.session("w1.a")
    wait_for(lambda: watched.writer.watching >= 1, 5, "a watch")
    watched.service.stop_runner()
    wait_for(lambda: watched.writer.watching == 0, 5, "no watch")
    assert watched.service.access_watchers.followed == set()


def test_a_follower_that_ended_is_started_again(watched):
    """The sandbox went for a while and came back under the same id, with its
    session still live: a scan follows it again."""
    session = watched.session("w1.a")
    wait_for(lambda: watched.writer.watching >= 1, 5, "a watch")
    watched.writer.remove("w1.a")
    wait_for(lambda: watched.writer.watching == 0, 5, "no watch")
    time.sleep(0.2)  # a few scans while it is gone
    watched.writer.add("w1.a", WS_1, owner=watched.owner.id)
    wait_for(lambda: watched.writer.watching >= 1, 5, "a watch again")
    watched.writer.propose("w1.a", "api.example.com")
    wait_for(lambda: watched.events(session, EventKind.ACCESS_REQUEST), 5, "the event")


def test_a_gone_sandbox_is_not_watched_again_until_it_is_back(watched):
    """Its session stays live, but no scan opens a new watch while the
    sandbox is gone."""
    session = watched.session("w1.a")
    wait_for(lambda: watched.writer.watching >= 1, 5, "a watch")
    opened: list[str] = []
    real = watched.writer.watch_drafts

    def counted(sandbox_id: str, after_cursor: str = "") -> Any:
        opened.append(sandbox_id)
        return real(sandbox_id, after_cursor)

    watched.writer.watch_drafts = counted
    watched.writer.remove("w1.a")
    wait_for(
        lambda: "w1.a" not in watched.service.access_watchers.followed, 5, "no follower"
    )
    time.sleep(0.3)  # six scans
    assert len(opened) <= 1
    watched.writer.add("w1.a", WS_1, owner=watched.owner.id)
    wait_for(lambda: watched.writer.watching >= 1, 5, "a watch again")
    watched.writer.propose("w1.a", "api.example.com")
    wait_for(lambda: watched.events(session, EventKind.ACCESS_REQUEST), 5, "the event")


def test_starts_and_stops_never_meet_a_thread_not_started(world):
    """A stop in the middle of a start or a scan: every thread it waits for
    is started, and none raises."""
    for name in ("w1.a", "w1.b", "w1.c"):
        world.session(name)
    watchers = world.service.access_watchers
    watchers.scan_seconds = 0.001
    for _ in range(50):
        watchers.start()
        watchers.signal()
        assert watchers.join(5)
    assert watchers.followed == set()


def test_a_scan_after_a_stop_closes_nothing(world):
    """With or without followers, a scan that the stop signal reached
    before its close of the requests closes none."""
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    world.writer.remove("w1.a")
    watchers = world.service.access_watchers
    watchers.follow = False
    watchers.signal()
    watchers.scan()
    assert world.requests.get(request.id).state == PENDING


def test_drain_counts_the_chunks_it_gave(world):
    session = world.session("w1.a")
    world.writer.propose("w1.a", "a.example.com")
    world.writer.propose("w1.a", "b.example.com")
    stopped = threading.Event()
    stopped.set()
    with as_service_account("engine"):
        watchers = world.service.access_watchers
        assert watchers.drain("w1.a", session.id, stopped) == 0
        assert watchers.drain("w1.a", session.id) == 2


def test_a_scan_in_progress_starts_no_follower_after_a_stop(world):
    """A scan that is reading the sessions when the stop comes starts no
    follower; a start after that has its own stop: the earlier scan loop does
    not go on."""
    world.session("w1.a")
    watchers = world.service.access_watchers
    real = world.service.store.sessions_in_states
    reading, release = threading.Event(), threading.Event()
    calls: list[int] = []

    def slow(states: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            reading.set()
            release.wait(5)
        return real(states)

    world.service.store.sessions_in_states = slow
    watchers.start()
    assert reading.wait(5)
    first = watchers._thread
    watchers.signal()
    watchers.start()  # before the first scan loop ended
    release.set()
    first.join(timeout=5)
    assert not first.is_alive()
    wait_for(lambda: "w1.a" in watchers.followed, 5, "the new loop's follower")
    watchers.stop()
    assert watchers.followed == set()


def test_the_runner_stops_without_waiting_for_each_watcher(watched):
    """Followers busy in a slow read: the stop waits for them
    ``stop_seconds`` in all, not each in turn."""
    for name in ("w1.a", "w1.b", "w1.c"):
        watched.session(name)
    wait_for(lambda: watched.writer.watching >= 3, 5, "three watches")
    busy, release = [], threading.Event()
    real = watched.writer.drafts

    def slow(sandbox_id: str) -> Any:
        busy.append(sandbox_id)
        release.wait(10)
        return real(sandbox_id)

    watched.writer.drafts = slow
    for name in ("w1.a", "w1.b", "w1.c"):
        watched.writer.notify_update(name)
    wait_for(lambda: len(busy) >= 3, 5, "three slow reads")
    watched.service.access_watchers.stop_seconds = 0.3
    started = time.monotonic()
    try:
        watched.service.stop_runner()
        assert time.monotonic() - started < 2.0
        assert watched.service.runner._loop is None
    finally:
        release.set()


# -- over NATS --------------------------------------------------------------------------


def test_answers_and_lists_over_nats(world):
    session = world.session("w1.a")
    first = world.ask(session, "a.example.com")
    second = world.ask(session, "b.example.com")
    member = world.h.user("cora")
    world.h.attach(MEMBER, member.id, scope=world.ws_1)
    with nats_server() as url:
        served = Served(world.service, url)
        try:
            remote = served.remote("api")
            with world.call(member):
                with pytest.raises(PermissionDeniedError):
                    remote.answer_access(session.id, first.id, approve=False)
                with pytest.raises(PermissionDeniedError):
                    remote.list_access_requests()
            with world.call(world.owner):
                with pytest.raises(PermissionDeniedError):
                    remote.answer_access(session.id, first.id, approve=True)
                rejected = remote.answer_access(session.id, first.id, approve=False)
                assert rejected.state == REJECTED
            with world.call(world.admin):
                approved = remote.answer_access(
                    session.id, second.id, approve=True, scope="workspace"
                )
                assert (approved.state, approved.scope, approved.host) == (
                    APPROVED,
                    "workspace",
                    "b.example.com",
                )
                assert approved.rule["host"] == "b.example.com"
                with pytest.raises(AccessRequestNotOpenError):
                    remote.answer_access(session.id, second.id, approve=False)
                listed = remote.list_access_requests(state=APPROVED)
                assert [r.id for r in listed.items] == [second.id]
                assert listed.items[0].placement == WS_1
        finally:
            served.stop()


def test_each_answer_is_recorded_by_its_request_and_host(world):
    session = world.session("w1.a")
    first = world.ask(session, "a.example.com")
    second = world.ask(session, "b.example.com")
    with world.call(world.admin):
        world.service.answer_access(session.id, first.id, approve=True)
    with world.call(world.owner):
        with pytest.raises(PermissionDeniedError):
            world.service.answer_access(session.id, second.id, approve=True)
        world.service.answer_access(session.id, second.id, approve=False)
    approved, rejected = world.audit.of(AccessRequestAnswered)
    assert (approved.user, approved.session_id, approved.request_id) == (
        world.admin.id,
        session.id,
        first.id,
    )
    assert (approved.outcome, approved.scope) == (APPROVED, "sandbox")
    assert (approved.host, approved.port) == ("a.example.com", 443)
    assert (rejected.user, rejected.request_id) == (world.owner.id, second.id)
    assert (rejected.outcome, rejected.scope) == (REJECTED, None)
