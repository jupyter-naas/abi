"""What a service calls after a write: ``await record_activity(workspace, action,
resource_type, resource_id, summary, label=title)``; ``label`` names the resource
when its id does not (a task's uuid). The actor is the call's (``call_subject``),
never a request field. Never raises: a failure is logged, the write stands.

``recorded(result, ...)`` records and hands ``result`` back, for a route that
returns what its write made (``return await recorded(await run(...), ...)``).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TypeVar

from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.service import (
    WorkspaceActivityService,
)
from naas_abi_core.engine.call_context import call_subject

_T = TypeVar("_T")
_service: WorkspaceActivityService | None = None


def get_activity_service() -> WorkspaceActivityService:
    """The process's service: Nexus's database, IAM's decisions. Also the route's
    dependency."""
    global _service
    if _service is None:
        from naas_abi.apps.nexus.apps.api.app.core import database
        from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.iam_read_access import (  # noqa: E501
            IamReadAccess,
        )
        from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.sql import (  # noqa: E501
            SqlActivityStore,
        )

        # Read when called: the engine of the database in use, not the one at import.
        _service = WorkspaceActivityService(
            SqlActivityStore(lambda: database.async_engine), IamReadAccess()
        )
    return _service


@contextmanager
def use_activity_service(service: WorkspaceActivityService) -> Iterator[WorkspaceActivityService]:
    """Record into ``service`` for the duration (tests)."""
    global _service
    previous, _service = _service, service
    try:
        yield service
    finally:
        _service = previous


async def record_activity(
    workspace_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str | None,
    summary: str = "",
    *,
    label: str = "",
    actor_id: str | None = None,
    once: bool = False,
) -> None:
    """``once``: nothing is recorded for a resource that has a change already (a create
    that may be a repeat, which gives back what the first one made)."""
    if not workspace_id or not resource_id:
        return
    try:
        service = get_activity_service()
        actor = actor_id if actor_id is not None else call_subject()
    except Exception:  # noqa: BLE001 - recording must never break a write
        return
    await service.record(
        workspace_id,
        action,
        resource_type,
        resource_id,
        summary,
        label=label,
        actor_id=actor,
        once=once,
    )


async def recorded(
    result: _T,
    workspace_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str | None,
    summary: str = "",
    *,
    label: str = "",
) -> _T:
    await record_activity(workspace_id, action, resource_type, resource_id, summary, label=label)
    return result


def settings_summary(*, title: str | None = None, archived: bool | None = None) -> str:
    """What a rename or an archive did, as a change's summary."""
    if archived is not None:
        return "Archived" if archived else "Restored"
    return f"Renamed to {title}" if title else "Edited its settings"
