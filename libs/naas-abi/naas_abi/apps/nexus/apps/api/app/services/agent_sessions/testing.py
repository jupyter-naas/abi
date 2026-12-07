"""Tests of the agent session routes: a real IAM, the core ``agent_session`` service
with the fake ACP agent (in-memory transport) and its events in the document store
(SQLite, or PostgreSQL with ``DOCUMENT_TEST_POSTGRES_DSN``), and the routes served by ``uvicorn`` on a free local port, so that an
event stream arrives event by event and a client can go away during a turn.

Workspaces ``ws-1`` and ``ws-2`` of ``org-1``. ``alice`` and ``bob`` are members of
``ws-1``, ``carol`` a member of ``ws-2``, ``dave`` a member of ``ws-1`` whose level
does not use the feature, ``ada`` an admin of ``ws-1``, ``root`` a platform admin.
The header ``X-Test-User``
names who signs in.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User, get_current_user_required
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__FastAPI_profiles as profile_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__FastAPI_sandbox_policy as sandbox_policy_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import principal_of
from naas_abi.apps.nexus.apps.api.app.services.iam.names import SERVICE, WORKSPACE
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (  # noqa: E501
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportMachineAdapter import (  # noqa: E501
    AgentTransportMachineAdapter,
    AgentTransportRoutingAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.ProfileStoreDocumentAdapter import (  # noqa: E501
    ProfileStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (  # noqa: E501
    SessionStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    OfferCheckStaticAdapter,
    WaitNotifierNoopAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import Session, SessionState
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import AgentSessionService
from naas_abi_core.services.agent_session.ProfilePorts import ProfileSpec, Program
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import Placement
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (  # noqa: E501
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService

# The fake ACP agent as a program, which runs one model; the built-in profile ``fake``.
FAKE_MODEL = "fake-model"
OTHER_MODEL = "other-model"
FAKE_PROGRAM = Program(
    id="fake",
    command="fake-acp-agent",
    mode="default",
    model_env="FAKE_MODEL",
    models={FAKE_MODEL: "fake-own-model", OTHER_MODEL: "other-own-model"},
    name="Fake",
)
FAKE_SPEC = ProfileSpec(name="Fake", program="fake", model=FAKE_MODEL, mode="default")


def fake_profiles() -> ProfileCatalog:
    """The fake program, and the built-in profile ``fake``; workspace profiles in the
    document store."""
    return ProfileCatalog(
        programs=[FAKE_PROGRAM],
        builtins=[("fake", FAKE_SPEC)],
        store=ProfileStoreDocumentAdapter(),
    )


ROLES = ("owner", "admin", "member", "viewer")
WITHOUT_FEATURE = "dave"


def wait_for(check: Callable[[], Any], timeout: float = 15.0, what: str = "") -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {what or check}")
        time.sleep(0.02)


def flags(*, offered: bool = True) -> FeatureFlagsConfig:
    """Every feature on for every level; ``agent_session`` only when ``offered``."""
    everything = [k for k in KNOWN_FEATURE_KEYS if offered or k != "agent_session"]
    return FeatureFlagsConfig(
        enabled_features=everything, role_baseline=dict.fromkeys(ROLES, everything)
    )


@contextmanager
def sessions_iam(*, offered: bool = True) -> Iterator[NexusIam]:
    nexus = NexusIam(flags(offered=offered))
    one = nexus.workspace("org-1", "ws-1")
    two = nexus.workspace("org-1", "ws-2")
    for name in ("alice", "bob"):
        nexus.grant(name, "member", one)
    nexus.grant("carol", "member", two)
    nexus.grant("ada", "admin", one)
    nexus.features_with_roles = False
    nexus.grant(WITHOUT_FEATURE, "member", one)
    nexus.give_features(
        nexus.principal(WITHOUT_FEATURE),
        [k for k in KNOWN_FEATURE_KEYS if k != "agent_session"],
        one,
    )
    nexus.features_with_roles = True
    nexus.platform_admin("root")
    with nexus.installed():
        yield nexus


@contextmanager
def document_root(tmp_path: Path, kind: str = "sqlite") -> Iterator[DocumentService]:
    """The engine's document root: SQLite, or PostgreSQL (a schema of its own) with
    ``DOCUMENT_TEST_POSTGRES_DSN``."""
    if kind == "sqlite":
        adapter: Any = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    else:
        dsn = os.environ.get("DOCUMENT_TEST_POSTGRES_DSN")
        if not dsn:
            pytest.skip("Set DOCUMENT_TEST_POSTGRES_DSN to run on PostgreSQL documents")
        from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterPostgreSQL import (  # noqa: E501
            DocumentSecondaryAdapterPostgreSQL,
        )

        adapter = DocumentSecondaryAdapterPostgreSQL(
            dsn=dsn, schema="agent_sessions_routes_test_" + uuid4().hex
        )
    try:
        yield DocumentService._for_engine(adapter)
    finally:
        adapter.close()


def build_service(
    tmp_path: Path,
    nexus: NexusIam,
    root: DocumentService,
    *,
    machines: bool = False,
    offers: OfferCheckStaticAdapter | None = None,
    profiles: ProfileCatalog | None = None,
    **mcp: Any,
) -> AgentSessionService:
    """The core service on the document store ``root``, wired with the test's IAM.
    ``machines``: sessions may run on enrolled machines (no node: their agents do
    not start). ``offers``: every workspace offers every model unless given.
    ``mcp``: ``credentials``, ``mcp_keys``, ``mcp_url``, ``clock``, ``settings``
    for ABI's MCP tools."""
    transport: Any = AgentTransportInMemoryAdapter(
        state_root=str(tmp_path / "agents"), files_root=str(tmp_path / "files")
    )
    if machines:
        transport = AgentTransportRoutingAdapter(transport, AgentTransportMachineAdapter())
    service = AgentSessionService(
        store=SessionStoreDocumentAdapter(),
        transport=transport,
        publisher=LivePublisherInMemoryAdapter(),
        waits=WaitNotifierNoopAdapter(),
        profiles=profiles or fake_profiles(),
        settings=mcp.pop("settings", None) or RunnerSettings(idle_check_seconds=0),
        stream_poll_seconds=0.5,
        offers=offers if offers is not None else OfferCheckStaticAdapter(),
        **mcp,
    )
    service.set_services(IEngine.Services(iam=nexus.iam, document=root))
    return service


def place_session(
    nexus: NexusIam,
    service: AgentSessionService,
    sandbox_id: str,
    *,
    owner: str = "alice",
    workspace: str = "ws-1",
    org: str = "org-1",
) -> Session:
    """A live session of ``owner`` with its sandbox ``sandbox_id`` in the service's
    in-memory sandbox policy writer, written directly (no agent), and placed in IAM
    as a start places it."""
    container = nexus.iam.container(SERVICE, WORKSPACE, workspace)
    owner_id = principal_of(nexus, owner)
    service.policy_ops.writer.add(  # type: ignore[attr-defined]
        sandbox_id, Placement(organization=org, workspace=workspace), owner=owner_id
    )
    session_id = f"s-{sandbox_id}"
    context = CallContext(
        principal=service_account("api"), on_behalf_of=user(owner_id), container=container
    )
    with use_call_context(context):
        service._guard.place_new("session", [owner_id, session_id], action="StartSession")
    at = datetime(2026, 12, 1, tzinfo=UTC)
    return service.store.create_session(
        Session(
            id=session_id,
            owner=owner_id,
            workspace_id=workspace,
            profile_id="fake",
            state=SessionState.IDLE,
            created_at=at,
            updated_at=at,
            last_activity_at=at,
            container=container,
            environment_id=sandbox_id,
        )
    )


def ask_access(service: AgentSessionService, session: Session, host: str, **options: Any) -> str:
    """The session's sandbox denies ``host``: its pending access request (the
    watchers' read, done here). Its id."""
    sandbox = session.environment_id or ""
    service.policy_ops.writer.propose(sandbox, host, **options)  # type: ignore[attr-defined]
    with as_service_account("engine"):
        service.access_watchers.drain(sandbox, session.id)
    pending = [r for r in service.access_ops.store.pending(session_id=session.id) if r.host == host]
    assert len(pending) == 1, pending
    return pending[0].id


class AsHeaderUser:
    """ASGI middleware: each request runs as ``api`` on behalf of the user its
    ``X-Test-User`` header names, in the workspace its query names (as Nexus's
    identity middleware does)."""

    def __init__(self, app: Any, nexus: NexusIam) -> None:
        self.app, self.nexus = app, nexus

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        name = headers.get(b"x-test-user", b"alice").decode()
        query = parse_qs(scope.get("query_string", b"").decode())
        workspace = (query.get("workspace_id") or [None])[0]
        context = CallContext(
            principal=service_account("api"),
            on_behalf_of=user(principal_of(self.nexus, name)),
            container=self.nexus.iam.container(SERVICE, WORKSPACE, workspace)
            if workspace
            else None,
        )
        with use_call_context(context):
            await self.app(scope, receive, send)


def build_app(
    nexus: NexusIam, service: AgentSessionService | None, *, source_control: Any = None
) -> FastAPI:
    """``source_control``: the service a start with a repository ensures the
    caller's forge user with (none: the deployment has no source control)."""
    app = FastAPI()
    app.include_router(profile_routes.router, prefix="/api/agent-sessions")
    app.include_router(sandbox_policy_routes.router, prefix="/api/agent-sessions")
    app.include_router(routes.router, prefix="/api/agent-sessions")
    app.add_middleware(AsHeaderUser, nexus=nexus)

    def signed_in(request: Request) -> User:
        name = request.headers.get("x-test-user", "alice")
        return User.model_construct(id=name, email=f"{name}@example.com", name=name.title())

    app.dependency_overrides[get_current_user_required] = signed_in
    app.dependency_overrides[routes.get_agent_session_service] = lambda: service
    app.dependency_overrides[routes._get_source_control_service] = lambda: source_control
    return app


class Served:
    """``app`` served by ``uvicorn`` in a thread, on a free local port."""

    def __init__(self, app: FastAPI) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._socket.getsockname()[1]}"
        self.server = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", lifespan="off", timeout_graceful_shutdown=2)
        )
        self._thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [self._socket]}, daemon=True
        )

    def __enter__(self) -> Served:
        self._thread.start()
        wait_for(lambda: self.server.started, what="the server")
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.should_exit = True
        self._thread.join(10)
        self._socket.close()

    def client(self, name: str = "alice") -> httpx.Client:
        return httpx.Client(base_url=self.url, headers={"X-Test-User": name}, timeout=30)


@dataclass
class SseEvent:
    id: int
    event: str
    data: dict[str, Any]


@dataclass
class SseReader:
    """An SSE client in a thread. ``stop_when`` closes the connection as soon as an
    event matches it (a browser that goes away); else it reads until the server
    ends the stream (``ended``)."""

    url: str
    user: str = "alice"
    headers: dict[str, str] = field(default_factory=dict)
    stop_when: Callable[[SseEvent], bool] | None = None
    events: list[SseEvent] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)
    # The messages with no ``id`` (a run stream's ``end``), as (event, data).
    without_id: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    status: int | None = None
    response_headers: dict[str, str] = field(default_factory=dict)
    ended: bool = False
    stopped: bool = False
    error: BaseException | None = None

    def __post_init__(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> SseReader:
        self._thread.start()
        return self

    def join(self, timeout: float = 15.0) -> SseReader:
        self._thread.join(timeout)
        assert not self._thread.is_alive(), "the stream did not end"
        if self.error is not None:
            raise self.error
        return self

    def _run(self) -> None:
        try:
            headers = {"X-Test-User": self.user, **self.headers}
            with (
                httpx.Client(timeout=httpx.Timeout(30.0)) as client,
                client.stream("GET", self.url, headers=headers) as response,
            ):
                self.status = response.status_code
                self.response_headers = dict(response.headers)
                if response.status_code != 200:
                    response.read()
                    return
                message: dict[str, str] = {}
                for line in response.iter_lines():
                    if line.startswith(":"):
                        self.comments.append(line)
                        continue
                    if line:
                        name, _, value = line.partition(": ")
                        message[name] = value
                        continue
                    if not message:
                        continue
                    if "id" not in message:
                        self.without_id.append((message["event"], json.loads(message["data"])))
                        message = {}
                        continue
                    event = SseEvent(
                        id=int(message["id"]),
                        event=message["event"],
                        data=json.loads(message["data"]),
                    )
                    message = {}
                    self.events.append(event)
                    if self.stop_when is not None and self.stop_when(event):
                        self.stopped = True
                        return
                self.ended = True
        except BaseException as exc:  # noqa: BLE001 - the test reads it in join()
            self.error = exc

    def wait(self, check: Callable[[SseEvent], bool], what: str = "") -> SseEvent:
        return wait_for(lambda: next((e for e in list(self.events) if check(e)), None), what=what)
