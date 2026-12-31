"""Tests of the work routes: a real IAM (the kernel catalogs, the ``work`` one among
them), the core ``work`` service on the document store (SQLite, or PostgreSQL with
``DOCUMENT_TEST_POSTGRES_DSN``) and object storage in a temporary folder, the
workspace activity in memory, and the routes through FastAPI's test client.

Workspaces ``ws-1`` and ``ws-2`` of ``org-1``. In ``ws-1``: ``vera`` a viewer,
``max`` and ``mia`` members, ``ada`` an admin, and ``dave`` a member whose level
does not use the feature ``work``. ``carol`` is an admin of ``ws-2``. The header
``X-Test-User`` names who signs in.

Nexus's users are ``directory``: each person is named as their id, title-cased
("Ada"), and keeps their email; a test renames one there.

``grouped`` builds the world as Nexus builds it: the workspace's "<W> access"
policy (where Access › Services writes its levels) and its people in groups.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User, get_current_user_required
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    AsHeaderUser,
    FixedWorkspaceNames,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__coordinators as coordinator_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__repositories as repository_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__review as review_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__schedules as schedule_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__people import (  # noqa: E501
    PeopleNames,
    Person,
    get_people_names,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.iam_read_access import (  # noqa: E501
    IamReadAccess,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.memory import (  # noqa: E501
    InMemoryActivityStore,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    use_activity_service,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.service import (
    WorkspaceActivityService,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.service import WorkspaceService
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (  # noqa: E501
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore
from naas_abi_core.services.work.WorkService import WorkService

PREFIX = "/api/work"
# The work lease of the hosts these tests serve (seconds).
TEST_LEASE_SECONDS = 10.0
ROLES = ("owner", "admin", "member", "viewer")
WITHOUT_FEATURE = "dave"
PEOPLE = {"vera": "viewer", "max": "member", "mia": "member", "ada": "admin"}


def wait_for(check: Callable[[], Any], timeout: float = 20.0, what: str = "") -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {what or check}")
        time.sleep(0.02)


def flags() -> FeatureFlagsConfig:
    """Every feature, ``work`` included, on for every level."""
    everything: Any = list(KNOWN_FEATURE_KEYS)  # the FeatureKey literals, as a list
    return FeatureFlagsConfig(
        enabled_features=everything, role_baseline=dict.fromkeys(ROLES, everything)
    )


@contextmanager
def work_iam() -> Iterator[NexusIam]:
    """The people of the module's docstring, with their roles attached at the workspaces."""
    nexus = NexusIam(flags())
    one = nexus.workspace("org-1", "ws-1")
    two = nexus.workspace("org-1", "ws-2")
    for name, role in PEOPLE.items():
        nexus.grant(name, role, one)
    nexus.grant("carol", "admin", two)
    nexus.features_with_roles = False
    nexus.grant(WITHOUT_FEATURE, "member", one)
    nexus.give_features(
        nexus.principal(WITHOUT_FEATURE), [k for k in KNOWN_FEATURE_KEYS if k != "work"], one
    )
    nexus.features_with_roles = True
    with nexus.installed():
        yield nexus


@dataclass
class Grouped:
    nexus: NexusIam
    access_policy_id: str
    org_access_policy_id: str = ""  # "<O> access" of ``org-1``


@contextmanager
def grouped_iam() -> Iterator[Grouped]:
    """``ws-1`` as Nexus makes it: "<W> access" offers every feature, and its viewer,
    members and admin hold their level through its groups."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import widen_offer
    from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_container
    from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer
    from naas_abi_core.engine.call_context import as_service_account

    everything: Any = list(KNOWN_FEATURE_KEYS)  # the FeatureKey literals, as a list
    nexus = NexusIam(FeatureFlagsConfig(enabled_features=everything), features_with_roles=False)
    with nexus.installed():
        org = nexus.grouped_org("org-1", "Org")
        offer = Offer.of(features=everything)
        with as_service_account("api"):
            widen_offer(nexus.iam, org.access_policy_id, offer)
        record = nexus.grouped_workspace("org-1", "ws-1", "WS", offer=offer)
        organization = org_container("org-1")
        for person in PEOPLE:
            nexus.user(person)

        async def team() -> None:
            for person, role in PEOPLE.items():
                await MEMBERSHIPS.grant(person, role, record.container)
                # As at the organization, where a workspace admin is a Member.
                await MEMBERSHIPS.grant(
                    person, "viewer" if role == "viewer" else "member", organization
                )

        asyncio.run(team())
        # The levels do not bring ``work`` (it ships off): a policy gives it, as an offer of it does.
        for person in PEOPLE:
            nexus.give_features(nexus.principal(person), ["work"], record.container)
        yield Grouped(nexus, record.access_policy_id, org.access_policy_id)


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
            dsn=dsn, schema="work_routes_test_" + uuid4().hex
        )
    try:
        yield DocumentService._for_engine(adapter)
    finally:
        adapter.close()


@contextmanager
def served_work(
    nexus: NexusIam,
    root: DocumentService,
    tmp_path: Path,
    source_control: Any = None,
    *,
    sessions: Any = None,
    organisations: bool = False,
) -> Iterator[WorkService]:
    """The core service, serving (it holds the work lease), wired with the test's IAM.
    ``source_control``: a ``source_control`` service (in-memory forges) its tasks land
    on, with short waits, and where their changes and the heads of their review rounds
    are read; None: no task lands. ``sessions``: the agent sessions of its runs (None:
    each start is refused). ``organisations``: with each organisation's coordinators and
    Masters (no agent session service: each start is refused, saying why)."""
    store = WorkStore(root.for_namespace(NAMESPACE), OutboxChangeEvents())
    objects = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "objects")))
    landing = None
    heads = None
    if source_control is not None:
        from naas_abi_core.services.work.host.composition import LandingBinding
        from naas_abi_core.services.work.runs.adapters.secondary.call_acting import CallActing
        from naas_abi_core.services.work.runs.adapters.secondary.in_memory_secret_scan import (
            InMemorySecretScan,
        )
        from naas_abi_core.services.work.runs.adapters.secondary.source_control_heads import (  # noqa: E501
            SourceControlBranchHeads,
        )

        source_control.set_services(IEngine.Services(iam=nexus.iam))
        landing = LandingBinding(
            source_control,
            scan=lambda workspace, runs: InMemorySecretScan({}),
            acting=CallActing(),
            refresh_every=0.05,
            check_every=0.01,
            head_every=0.001,
            head_tries=3,
            checks_grace=0.003,
            stop_wait=1.0,
            poll=0.001,
        )
        heads = SourceControlBranchHeads(source_control)
    holder: list[WorkService] = []
    of: dict[str, Any] = (
        {"organisation_of": lambda workspace: holder[0].organisation_of(workspace)}
        if organisations
        else {}
    )
    # No test here waits for the lease to expire: a lease long enough that a slow renewal on a busy runner never
    # fences the host during a test.
    host = WorkHost(
        store,
        objects,
        sessions=sessions,
        lease_seconds=TEST_LEASE_SECONDS,
        landing=landing,
        heads=heads,
        **of,
    )
    service = WorkService(host, InMemoryHistory())
    holder.append(service)
    service.set_services(IEngine.Services(iam=nexus.iam, source_control=source_control))
    if organisations:
        host.bind_organisations(service.organisation_binding())
    host.start()
    wait_for(lambda: host.serving, what="the work lease")
    try:
        yield service
    finally:
        host.stop()


@contextmanager
def activity() -> Iterator[WorkspaceActivityService]:
    """The workspace activity in memory, read through each resource's own check."""
    with use_activity_service(
        WorkspaceActivityService(InMemoryActivityStore(), IamReadAccess())
    ) as service:
        yield service


@dataclass
class Directory:
    """Nexus's users (the routes' ``People``), each of the built-in login: IAM keeps
    their id as the subject of their principal. ``fail``: each read raises."""

    users: dict[str, Person] = field(default_factory=dict)
    fail: bool = False

    def add(self, user_id: str, name: str | None = None) -> None:
        self.users[user_id] = Person(
            user_id, None, name if name is not None else user_id.title(), f"{user_id}@example.com"
        )

    async def __call__(self, ids: Any) -> list[Person]:
        if self.fail:
            raise RuntimeError("the users cannot be read")
        return [p for p in self.users.values() if p.id in ids or p.principal_id in ids]


def directory() -> Directory:
    """The people of the module's docstring."""
    found = Directory()
    for name in [*PEOPLE, WITHOUT_FEATURE, "carol"]:
        found.add(name)
    return found


def build_app(
    nexus: NexusIam,
    service: Any,
    hub: Any = None,
    users: Directory | None = None,
    workspace_names: dict[str, str] | None = None,
    by_nexus_id: bool = False,
    source_control: Any = None,
) -> FastAPI:
    """The work routes for ``service``; ``hub``: the process's ``ChangeHub``; ``users``:
    Nexus's users (``directory()`` when not given); ``workspace_names``: Nexus's names of
    workspaces, by id (none when not given: a label keeps the id); ``by_nexus_id``: the
    calls name each person by their Nexus id, as Nexus does (``AsHeaderUser``);
    ``source_control``: the engine's, for a project's repositories (None: it has none)."""
    app = FastAPI()
    if hub is not None:
        app.state.work_changes = hub
    app.include_router(routes.router, prefix=PREFIX)
    app.include_router(schedule_routes.router, prefix=PREFIX)
    app.include_router(review_routes.router, prefix=PREFIX)
    app.include_router(repository_routes.router, prefix=PREFIX)
    app.include_router(coordinator_routes.router, prefix=PREFIX)
    app.add_middleware(AsHeaderUser, nexus=nexus, by_nexus_id=by_nexus_id)

    def signed_in(request: Request) -> User:
        name = request.headers.get("x-test-user", "ada")
        return User.model_construct(id=name, email=f"{name}@example.com", name=name.title())

    app.dependency_overrides[get_current_user_required] = signed_in
    app.dependency_overrides[routes.get_work_service] = lambda: service
    app.dependency_overrides[repository_routes.get_source_control] = lambda: source_control
    people = users if users is not None else directory()
    # The names read only IAM's roles of the workspace's service: it reads no store.
    workspaces = WorkspaceService(adapter=None)  # type: ignore[arg-type]
    app.dependency_overrides[get_people_names] = lambda: PeopleNames(people, workspaces)
    named = FixedWorkspaceNames(dict(workspace_names or {}))
    app.dependency_overrides[coordinator_routes.get_workspace_names] = lambda: named
    return app


@dataclass
class Heard:
    """One SSE message a ``ChangeReader`` got, and when (``time.monotonic``)."""

    event: str
    data: dict[str, Any]
    at: float


@dataclass
class ChangeReader:
    """An SSE client of ``/workspaces/{id}/changes`` in a thread, as a browser: it
    reads until the server ends the stream, or until ``close``."""

    url: str
    user: str = "ada"
    heard: list[Heard] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)
    status: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    ended: bool = False
    error: BaseException | None = None

    def __post_init__(self) -> None:
        self._client = httpx.Client(timeout=httpx.Timeout(30.0))
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> ChangeReader:
        self._thread.start()
        wait_for(lambda: self.status is not None or self.error is not None, what="the stream")
        return self

    def close(self) -> None:
        self._client.close()
        self._thread.join(10)

    def _run(self) -> None:
        try:
            with self._client.stream("GET", self.url, headers={"X-Test-User": self.user}) as answer:
                self.headers = dict(answer.headers)
                self.status = answer.status_code
                if answer.status_code != 200:
                    answer.read()
                    return
                message: dict[str, str] = {}
                for line in answer.iter_lines():
                    if line.startswith(":"):
                        self.comments.append(line)
                    elif line:
                        name, _, value = line.partition(": ")
                        message[name] = value
                    elif "event" in message:
                        self.heard.append(
                            Heard(message["event"], json.loads(message["data"]), time.monotonic())
                        )
                        message = {}
                    else:
                        message = {}
                self.ended = True
        except BaseException as exc:  # noqa: BLE001 - read by the test; a closed client too
            self.error = exc

    def changes(self, project: int | None = None) -> list[dict[str, Any]]:
        return [
            h.data
            for h in list(self.heard)
            if h.event == "work.changed" and (project is None or h.data["project"] == project)
        ]

    def wait(self, check: Callable[[Heard], bool], what: str = "", timeout: float = 20.0) -> Heard:
        return wait_for(
            lambda: next((h for h in list(self.heard) if check(h)), None),
            timeout=timeout,
            what=what,
        )


def names(data: dict[str, Any], collection: str) -> set[str]:
    """The ids of ``collection`` that a change names."""
    return {d["id"] for d in data["documents"] if d["collection"] == collection}


class Clients:
    """A test client for each person, on one app."""

    def __init__(self, app: FastAPI) -> None:
        self._client = TestClient(app)

    def __call__(self, name: str) -> Any:
        return _As(self._client, name)

    def close(self) -> None:
        self._client.close()


@dataclass
class _As:
    client: TestClient
    name: str

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = {"X-Test-User": self.name, **kwargs.pop("headers", {})}
        return self.client.request(method, PREFIX + path, headers=headers, **kwargs)

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> Any:
        return self.request("POST", path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> Any:
        return self.request("PATCH", path, **kwargs)

    def put(self, path: str, **kwargs: Any) -> Any:
        return self.request("PUT", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> Any:
        return self.request("DELETE", path, **kwargs)
