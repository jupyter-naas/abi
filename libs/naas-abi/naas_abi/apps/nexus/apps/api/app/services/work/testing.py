"""Tests of the work routes: a real IAM (the kernel catalogs, the ``work`` one among
them), the core ``work`` service on the document store (SQLite, or PostgreSQL with
``DOCUMENT_TEST_POSTGRES_DSN``) and object storage in a temporary folder, the
workspace activity in memory, and the routes through FastAPI's test client.

Workspaces ``ws-1`` and ``ws-2`` of ``org-1``. In ``ws-1``: ``vera`` a viewer,
``max`` and ``mia`` members, ``ada`` an admin, and ``dave`` a member whose level
does not use the feature ``work``. ``carol`` is an admin of ``ws-2``. The header
``X-Test-User`` names who signs in.

``grouped`` builds the world as Nexus builds it: the workspace's "<W> access"
policy (where Access › Services writes its levels) and its people in groups.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User, get_current_user_required
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import AsHeaderUser
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__FastAPI as routes,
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
        yield Grouped(nexus, record.access_policy_id)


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
def served_work(nexus: NexusIam, root: DocumentService, tmp_path: Path) -> Iterator[WorkService]:
    """The core service, serving (it holds the work lease), wired with the test's IAM."""
    store = WorkStore(root.for_namespace(NAMESPACE), OutboxChangeEvents())
    objects = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "objects")))
    host = WorkHost(store, objects, lease_seconds=1.0)
    service = WorkService(host, InMemoryHistory())
    service.set_services(IEngine.Services(iam=nexus.iam))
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


def build_app(nexus: NexusIam, service: Any) -> FastAPI:
    app = FastAPI()
    app.include_router(routes.router, prefix=PREFIX)
    app.add_middleware(AsHeaderUser, nexus=nexus)

    def signed_in(request: Request) -> User:
        name = request.headers.get("x-test-user", "ada")
        return User.model_construct(id=name, email=f"{name}@example.com", name=name.title())

    app.dependency_overrides[get_current_user_required] = signed_in
    app.dependency_overrides[routes.get_work_service] = lambda: service
    return app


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
