"""The names of the workspaces collections are placed in, for Platform Settings › Data ›
Vector store (its Placement property): one read of the Nexus database."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable

from naas_abi_core import logger

# ``{workspace id: name}`` of the workspaces given (those it knows).
WorkspaceNames = Callable[[Iterable[str]], Awaitable[dict[str, str]]]


async def workspace_names_from_database(workspace_ids: Iterable[str]) -> dict[str, str]:
    """``{workspace id: name}``; none when the database is out (names are a nicety)."""
    wanted = sorted({workspace_id for workspace_id in workspace_ids if workspace_id})
    if not wanted:
        return {}
    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
    from sqlalchemy import select

    try:
        async with database.AsyncSessionLocal() as db:
            found = await db.execute(
                select(WorkspaceModel.id, WorkspaceModel.name).where(WorkspaceModel.id.in_(wanted))
            )
            return {str(workspace_id): str(name) for workspace_id, name in found.all()}
    except Exception as exc:  # noqa: BLE001 - the list still answers, with ids
        logger.warning(f"Vector collections: no workspace names ({type(exc).__name__})")
        return {}


__all__ = ["WorkspaceNames", "workspace_names_from_database"]
