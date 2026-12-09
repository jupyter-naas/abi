"""Access requests in the Document Service.

The namespace of the sessions (``naas_abi_core.services.agent_session``), used
as the service (``own_storage``). Collection ``access_requests``: one document
per sandbox and chunk, id the request's (``request_id``), created with
``if_version=0`` (create-only) and written with ``if_version``
(compare-and-set). Indexes: ``state``, ``sandbox_id``, ``session_id``,
``organization``, ``workspace``, ``project``, ``created_at``.
"""

from __future__ import annotations

import builtins
from collections.abc import Iterator
from typing import Any

from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    APPROVED,
    PENDING,
    SCOPE_SANDBOX,
    AccessRequest,
    AccessRequestPage,
    AccessRequestStore,
)
from naas_abi_core.services.agent_session.adapters.secondary.access_request_codec import (
    request_from_data,
    request_to_data,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    Placement,
)
from naas_abi_core.services.document.DocumentPort import (
    MAX_PAGE_SIZE,
    CollectionSpec,
    DocumentNotFound,
    FieldSpec,
    Predicate,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.enforcement import own_storage

ACCESS_REQUESTS = "access_requests"


class AccessRequestStoreDocumentAdapter(AccessRequestStore):
    def __init__(self, documents: DocumentService | None = None) -> None:
        """``documents``: bound to the sessions' namespace; the engine binds it
        through ``wire_services`` instead."""
        self._documents = documents
        self._ensured = False

    def wire_services(self, services: Any) -> None:
        self._documents = own_storage(services.document.for_namespace(NAMESPACE))
        self._ensured = False

    def _store(self) -> DocumentService:
        documents = self._documents
        if documents is None:
            raise RuntimeError(
                "The agent_session access request store is not wired to a Document Service"
            )
        if not self._ensured:
            documents.ensure_collection(
                CollectionSpec(
                    name=ACCESS_REQUESTS,
                    fields=(
                        FieldSpec(name="state", type="string", indexed=True),
                        FieldSpec(name="sandbox_id", type="string", indexed=True),
                        FieldSpec(name="session_id", type="string", indexed=True),
                        FieldSpec(name="organization", type="string", indexed=True),
                        FieldSpec(name="workspace", type="string", indexed=True),
                        FieldSpec(name="project", type="string", indexed=True),
                        FieldSpec(name="created_at", type="datetime", indexed=True),
                    ),
                )
            )
            self._ensured = True
        return documents

    def create(self, request: AccessRequest) -> AccessRequest:
        try:
            stored = self._store().put(
                ACCESS_REQUESTS, request.id, request_to_data(request), if_version=0
            )
        except VersionConflict as exc:
            raise StoreConflict(f"Access request {request.id} exists") from exc
        return request.but(version=stored.version)

    def get(self, request_id: str) -> AccessRequest | None:
        try:
            document = self._store().get(ACCESS_REQUESTS, request_id)
        except (DocumentNotFound, ValueError):
            return None
        return request_from_data(document.data, document.version)

    def put(self, request: AccessRequest) -> AccessRequest:
        if request.version < 1:
            raise StoreConflict(f"Access request {request.id} was never stored")
        try:
            stored = self._store().put(
                ACCESS_REQUESTS,
                request.id,
                request_to_data(request),
                if_version=request.version,
            )
        except (VersionConflict, DocumentNotFound) as exc:
            raise StoreConflict(
                f"Access request {request.id} is at another version"
            ) from exc
        return request.but(version=stored.version)

    def list(
        self,
        *,
        placement: Placement,
        state: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> AccessRequestPage:
        where: list[Predicate] = [("organization", "eq", placement.organization)]
        if placement.workspace:
            where.append(("workspace", "eq", placement.workspace))
        if placement.project:
            where.append(("project", "eq", placement.project))
        if state is not None:
            where.append(("state", "eq", state))
        page = self._store().find(
            ACCESS_REQUESTS,
            where=where,
            order_by=("created_at", "desc"),
            limit=max(1, min(limit, MAX_PAGE_SIZE)),
            cursor=cursor,
        )
        return AccessRequestPage(
            items=[request_from_data(d.data, d.version) for d in page.items],
            cursor=page.cursor,
        )

    def pending(self, session_id: str | None = None) -> Iterator[AccessRequest]:
        where: list[Predicate] = [("state", "eq", PENDING)]
        if session_id is not None:
            where.insert(0, ("session_id", "eq", session_id))
        for document in self._store().iterate(ACCESS_REQUESTS, where=where):
            yield request_from_data(document.data, document.version)

    def grants(self, sandbox_id: str) -> builtins.list[AccessRequest]:
        found: builtins.list[AccessRequest] = [
            request_from_data(d.data, d.version)
            for d in self._store().iterate(
                ACCESS_REQUESTS,
                where=[("sandbox_id", "eq", sandbox_id), ("state", "eq", APPROVED)],
            )
        ]
        return sorted(
            (r for r in found if r.scope == SCOPE_SANDBOX),
            key=lambda r: (r.decided_at or r.created_at, r.id),
        )
