"""Tests of the agent session routes: a real IAM, the core ``agent_session`` service
with the fake ACP agent (in-memory transport) and its events in the document store
(SQLite, or PostgreSQL with ``DOCUMENT_TEST_POSTGRES_DSN``), and the routes served by ``uvicorn`` on a free local port, so that an
event stream arrives event by event and a client can go away during a turn.

Workspaces ``ws-1`` and ``ws-2`` of ``org-1``. ``alice`` and ``bob`` are members of
``ws-1``, ``carol`` a member of ``ws-2``, ``dave`` a member of ``ws-1`` whose level
does not use the feature, ``ada`` an admin of ``ws-1``, ``root`` a platform admin.
The header ``X-Test-User``
names who signs in; on the terminal's WebSocket, the cookie ``test_session``
(``CookieNameSignIn``), from the page origin ``ORIGIN``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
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
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__FastAPI_stop as stop_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__terminal as terminal_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    get_iam,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import principal_of
from naas_abi.apps.nexus.apps.api.app.services.iam.names import SERVICE, WORKSPACE
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.work.coordinator_labels import get_workspace_names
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
# The same agent with its own TUI (the fake agent's ``--tui`` mode): a session of the
# built-in profile ``fake-tui`` may be taken over.
FAKE_TUI_PROGRAM = replace(
    FAKE_PROGRAM,
    id="fake-tui",
    name="Fake TUI",
    terminal=("fake-acp-agent", "--tui", "{session_id}"),
)
FAKE_TUI_SPEC = ProfileSpec(name="Fake TUI", program="fake-tui", model=FAKE_MODEL, mode="default")


def fake_profiles() -> ProfileCatalog:
    """The fake programs (with and without a TUI), and the built-in profiles ``fake``
    and ``fake-tui``; workspace profiles in the document store."""
    return ProfileCatalog(
        programs=[FAKE_PROGRAM, FAKE_TUI_PROGRAM],
        builtins=[("fake", FAKE_SPEC), ("fake-tui", FAKE_TUI_SPEC)],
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
    identity middleware does). ``groups``: the identity provider's groups of a
    user, by name (the token's ``grp``). The call names the user by their IAM
    principal, as an invited user's does; ``by_nexus_id``: by their Nexus id, as the
    call of a user of the old Nexus login does (``IAMService.user_name``)."""

    def __init__(
        self,
        app: Any,
        nexus: NexusIam,
        groups: dict[str, frozenset[str]] | None = None,
        by_nexus_id: bool = False,
    ) -> None:
        self.app, self.nexus, self.by_nexus_id = app, nexus, by_nexus_id
        self.groups = groups if groups is not None else {}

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
            on_behalf_of=replace(
                user(name if self.by_nexus_id else principal_of(self.nexus, name)),
                groups=self.groups.get(name, frozenset()),
            ),
            container=self.nexus.iam.container(SERVICE, WORKSPACE, workspace)
            if workspace
            else None,
        )
        with use_call_context(context):
            await self.app(scope, receive, send)


# The web app's origin: the one CORS origin of the test app.
ORIGIN = "https://nexus.example.test"
SESSION_COOKIE = "test_session"


class CookieNameSignIn(terminal_routes.TerminalSignIn):
    """The terminal's sign-in in tests: the cookie ``test_session`` names the user.
    A name in ``views`` runs a view (403); one in ``signed_out`` has no live
    session (401 at the handshake, and the re-check fails); ``failing`` makes
    the re-check raise (IAM or the database not there). ``groups``: the
    identity provider's groups of a user, by name, as the cookie session has
    them now (a refresh writes new ones)."""

    def __init__(self, nexus: NexusIam) -> None:
        self.nexus = nexus
        self.groups: dict[str, frozenset[str]] = {}
        self.views: set[str] = set()
        self.signed_out: set[str] = set()
        self.failing = False

    async def sign_in(self, headers: Any) -> terminal_routes.TerminalCaller:
        cookies = dict(
            part.strip().split("=", 1)
            for part in headers.get("cookie", "").split(";")
            if "=" in part
        )
        name = cookies.get(SESSION_COOKIE)
        if not name or name in self.signed_out:
            raise terminal_routes.SignInRefused(401, terminal_routes.SIGN_IN)
        if name in self.views:
            raise terminal_routes.SignInRefused(403, terminal_routes.NO_VIEW)
        return self._caller(name)

    def _caller(self, name: str) -> terminal_routes.TerminalCaller:
        return terminal_routes.TerminalCaller(
            user_id=principal_of(self.nexus, name),
            groups=self.groups.get(name, frozenset()),
            session_id=name,
            secret=name,
        )

    async def still_signed_in(
        self, caller: terminal_routes.TerminalCaller
    ) -> terminal_routes.TerminalCaller | None:
        if self.failing:
            raise RuntimeError("the session store is not there")
        if caller.secret in self.signed_out or caller.secret in self.views:
            return None
        return self._caller(caller.secret)


class FixedWorkspaceNames:
    """Nexus's workspace names, by id: ``workspaces``."""

    def __init__(self, workspaces: dict[str, str]) -> None:
        self.workspaces = workspaces

    async def __call__(self, ids: Any) -> dict[str, str]:
        return {one: self.workspaces[one] for one in ids if one in self.workspaces}


def build_app(
    nexus: NexusIam,
    service: AgentSessionService | None,
    *,
    source_control: Any = None,
    sign_in: CookieNameSignIn | None = None,
    workspace_names: dict[str, str] | None = None,
) -> FastAPI:
    """``source_control``: the service a start with a repository ensures the
    caller's forge user with (none: the deployment has no source control).
    ``workspace_names``: Nexus's names of workspaces, by id (none by default).
    ``sign_in``: the terminal socket's (a ``CookieNameSignIn`` of its own when
    not given; ``app.state.terminal_sign_in``)."""
    app = FastAPI()
    app.include_router(profile_routes.router, prefix="/api/agent-sessions")
    app.include_router(sandbox_policy_routes.router, prefix="/api/agent-sessions")
    app.include_router(stop_routes.router, prefix="/api/agent-sessions")
    app.include_router(routes.router, prefix="/api/agent-sessions")
    app.include_router(terminal_routes.router, prefix="/api/agent-sessions")
    terminal_sign_in = sign_in or CookieNameSignIn(nexus)
    # One set of groups for both: the HTTP routes and the terminal see the same.
    app.add_middleware(AsHeaderUser, nexus=nexus, groups=terminal_sign_in.groups)
    app.state.abi_cors_origins = [ORIGIN]
    app.state.terminal_sign_in = terminal_sign_in
    app.dependency_overrides[terminal_routes.get_terminal_sign_in] = lambda: (
        app.state.terminal_sign_in
    )

    def signed_in(request: Request) -> User:
        name = request.headers.get("x-test-user", "alice")
        return User.model_construct(id=name, email=f"{name}@example.com", name=name.title())

    app.dependency_overrides[get_current_user_required] = signed_in
    app.dependency_overrides[routes.get_agent_session_service] = lambda: service
    app.dependency_overrides[routes._get_source_control_service] = lambda: source_control
    app.dependency_overrides[get_iam] = lambda: nexus.iam
    named = FixedWorkspaceNames(dict(workspace_names or {}))
    app.dependency_overrides[get_workspace_names] = lambda: named
    return app


class Served:
    """``app`` served by ``uvicorn`` in a thread, on a free local port."""

    def __init__(self, app: FastAPI, *, log_level: str = "warning") -> None:
        self.app = app
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._socket.getsockname()[1]}"
        self.server = uvicorn.Server(
            uvicorn.Config(app, log_level=log_level, lifespan="off", timeout_graceful_shutdown=2)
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


class TerminalClient:
    """A browser tab on a session's terminal WebSocket (``websockets``' sync
    client): the screen (the binary messages), the ``status``, ``ended`` and
    ``error`` control messages, and the close code. ``open`` raises
    ``websockets.exceptions.InvalidStatus`` for a refused handshake."""

    TIMEOUT = 15.0

    def __init__(self, connection: Any) -> None:
        self.connection = connection
        self.screen = bytearray()
        self.statuses: list[dict[str, Any]] = []
        self.errors: list[dict[str, Any]] = []
        self.ended: dict[str, Any] | None = None
        self.close_code: int | None = None
        self.close_reason: str = ""

    @classmethod
    def open(
        cls,
        server: Served,
        session_id: str,
        *,
        user: str | None = "alice",
        origin: str | None = ORIGIN,
        cols: int | None = None,
        rows: int | None = None,
    ) -> TerminalClient:
        from websockets.sync.client import connect

        query = "&".join(
            f"{name}={value}" for name, value in (("cols", cols), ("rows", rows)) if value
        )
        url = server.url.replace("http://", "ws://") + f"/api/agent-sessions/{session_id}/terminal"
        headers = {"Cookie": f"{SESSION_COOKIE}={user}"} if user else {}
        return cls(
            connect(
                url + (f"?{query}" if query else ""),
                origin=origin,  # type: ignore[arg-type]
                additional_headers=headers,
                proxy=None,
                max_size=None,
                open_timeout=10,
            )
        )

    def __enter__(self) -> TerminalClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.connection.close()

    def send_bytes(self, data: bytes) -> None:
        self.connection.send(data)

    def control(self, message: dict[str, Any] | str) -> None:
        self.connection.send(message if isinstance(message, str) else json.dumps(message))

    def _one(self, deadline: float) -> bool:
        """Read one message; False once the socket is closed."""
        from websockets.exceptions import ConnectionClosed

        if self.close_code is not None:
            return False
        left = deadline - time.monotonic()
        assert left > 0, f"timed out; screen: {bytes(self.screen[-400:])!r}"
        try:
            message = self.connection.recv(timeout=left)
        except TimeoutError:
            return True
        except ConnectionClosed as closed:
            self.close_code = closed.rcvd.code if closed.rcvd is not None else 1006
            self.close_reason = closed.rcvd.reason if closed.rcvd is not None else ""
            return False
        if isinstance(message, bytes):
            self.screen.extend(message)
            return True
        control = json.loads(message)
        if control["type"] == "status":
            self.statuses.append(control)
        elif control["type"] == "ended":
            self.ended = control
        elif control["type"] == "error":
            self.errors.append(control)
        return True

    def until(self, text: str) -> TerminalClient:
        deadline = time.monotonic() + self.TIMEOUT
        while text.encode() not in self.screen:
            assert self._one(deadline), f"closed ({self.close_code}) before {text!r}"
        return self

    def until_status(self, writer: bool) -> dict[str, Any]:
        deadline = time.monotonic() + self.TIMEOUT
        while not self.statuses or self.statuses[-1]["writer"] is not writer:
            assert self._one(deadline), f"closed ({self.close_code}) before the status"
        return self.statuses[-1]

    def until_error(self, count: int = 1) -> dict[str, Any]:
        deadline = time.monotonic() + self.TIMEOUT
        while len(self.errors) < count:
            assert self._one(deadline), f"closed ({self.close_code}) before an error"
        return self.errors[-1]

    def until_closed(self) -> int:
        """Read to the close: its code."""
        deadline = time.monotonic() + self.TIMEOUT
        while self._one(deadline):
            pass
        assert self.close_code is not None
        return self.close_code


def refused_status(error: BaseException) -> tuple[int, Any]:
    """The HTTP status and JSON body of a refused handshake."""
    response = getattr(error, "response", None)
    assert response is not None, f"not a refused handshake: {error!r}"
    body = bytes(response.body or b"")
    return response.status_code, json.loads(body) if body else None


class FakeClock:
    """The terminal's re-check clock: each ``tick`` lets one sleep end.
    ``woken``: the sleeps that ended (a check started after each)."""

    def __init__(self) -> None:
        self._ticks = threading.Semaphore(0)
        self.sleeping = 0
        self.woken = 0

    async def sleep(self, seconds: float) -> None:
        import asyncio

        self.sleeping += 1
        try:
            while not self._ticks.acquire(blocking=False):
                await asyncio.sleep(0.01)
            self.woken += 1
        finally:
            self.sleeping -= 1

    def tick(self) -> None:
        self._ticks.release()


# A string a test sends through a terminal, both ways: it must be in no log line.
MARKER = "zq-terminal-marker-7f3a91"


class LogCapture(logging.Handler):
    """Every record of the server's loggers, as text (with its traceback)."""

    # The test's own clients (the browser's side) log what they send: not Nexus.
    CLIENTS = ("websockets.client", "httpx", "httpcore")

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[tuple[str, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith(self.CLIENTS):
            return
        text = record.getMessage()
        if record.exc_info:
            text += "\n" + logging.Formatter().formatException(record.exc_info)
        self.lines.append((record.name, text))


@contextmanager
def captured_logs() -> Iterator[LogCapture]:
    """Capture at the debug level: the ``logging`` records (Nexus, uvicorn, the
    WebSocket library) and the core's own logger (loguru). Call it once uvicorn
    runs: its logging configuration replaces the handlers of its loggers."""
    from naas_abi_core import logger as core_logger

    capture = LogCapture()
    names = ("", "uvicorn", "uvicorn.error", "uvicorn.access", "websockets")
    loggers = [logging.getLogger(name) for name in names]
    levels = [logger.level for logger in loggers]
    for logger in loggers:
        logger.addHandler(capture)
        logger.setLevel(logging.DEBUG)
    sink = core_logger.add(
        lambda message: capture.lines.append(("naas_abi_core", str(message))), level="DEBUG"
    )
    try:
        yield capture
    finally:
        core_logger.remove(sink)
        for logger, level in zip(loggers, levels, strict=True):
            logger.removeHandler(capture)
            logger.setLevel(level)


def lines_with_marker(lines: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The lines that hold the marker: as text, or as the hex of its first
    bytes (how the WebSocket library logs a binary frame)."""
    hexed = MARKER.encode()[:8].hex(" ")
    return [(name, text) for name, text in lines if MARKER in text or hexed in text]
