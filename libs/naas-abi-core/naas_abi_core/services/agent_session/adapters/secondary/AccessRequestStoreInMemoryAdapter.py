"""Access requests in this process's memory (tests, development)."""

from __future__ import annotations

import builtins
import threading
from collections.abc import Iterator
from datetime import UTC, datetime

from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    APPROVED,
    PENDING,
    SCOPE_SANDBOX,
    AccessRequest,
    AccessRequestPage,
    AccessRequestStore,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    InvalidContentError,
    StoreConflict,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    Placement,
)

_EPOCH = datetime.min.replace(tzinfo=UTC)


def _within(placement: Placement, where: Placement) -> bool:
    if where.organization != placement.organization:
        return False
    if where.workspace and where.workspace != placement.workspace:
        return False
    return not where.project or where.project == placement.project


class AccessRequestStoreInMemoryAdapter(AccessRequestStore):
    def __init__(self) -> None:
        self._requests: dict[str, AccessRequest] = {}
        self._lock = threading.Lock()

    def create(self, request: AccessRequest) -> AccessRequest:
        with self._lock:
            if request.id in self._requests:
                raise StoreConflict(f"Access request {request.id} exists")
            stored = request.but(version=1)
            self._requests[request.id] = stored
            return stored

    def get(self, request_id: str) -> AccessRequest | None:
        with self._lock:
            return self._requests.get(request_id)

    def put(self, request: AccessRequest) -> AccessRequest:
        with self._lock:
            current = self._requests.get(request.id)
            if current is None or current.version != request.version:
                raise StoreConflict(
                    f"Access request {request.id} is at another version"
                )
            stored = request.but(version=request.version + 1)
            self._requests[request.id] = stored
            return stored

    def list(
        self,
        *,
        placement: Placement,
        state: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> AccessRequestPage:
        try:
            start = int(cursor) if cursor else 0
        except ValueError:
            raise InvalidContentError("Not a cursor of this list") from None
        with self._lock:
            found = [
                r
                for r in self._requests.values()
                if _within(r.placement, placement)
                and (state is None or r.state == state)
            ]
        found.sort(key=lambda r: (r.created_at or _EPOCH, r.id), reverse=True)
        items = found[start : start + limit]
        more = start + limit < len(found)
        return AccessRequestPage(
            items=items, cursor=str(start + limit) if more else None
        )

    def pending(self, session_id: str | None = None) -> Iterator[AccessRequest]:
        with self._lock:
            found = [
                r
                for r in self._requests.values()
                if r.state == PENDING
                and (session_id is None or r.session_id == session_id)
            ]
        yield from found

    def grants(self, sandbox_id: str) -> builtins.list[AccessRequest]:
        with self._lock:
            found = [
                r
                for r in self._requests.values()
                if r.sandbox_id == sandbox_id
                and r.state == APPROVED
                and r.scope == SCOPE_SANDBOX
            ]
        return sorted(found, key=lambda r: (r.decided_at or _EPOCH, r.id))
