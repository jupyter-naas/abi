"""A coordinator's label names its workspace by its name, for every route that shows one.

The work service names a coordinator by its workspace's id ("Coordinator · ws-1/web"),
in its labels and in the titles of its agent sessions: it keeps no workspace's name.
The routes that show them (the coordinators panel, the Agents page) name it as Nexus
does now, with this one rule. A name that is not read leaves the id: the names are a
hint, never a failure.

The briefs of a person's coordinators and Masters name each workspace where the person has
a role by its name: Nexus gives the work service its names at start
(``install_workspace_names``).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import Any, Protocol

from fastapi import Depends
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

PLACE = re.compile(r"(Coordinator · )([^/\s·]+)")


class WorkspaceNames(Protocol):
    async def __call__(self, ids: Iterable[str]) -> dict[str, str]: ...


class SqlWorkspaceNames:
    """The names of workspaces, by id, from Nexus's workspaces."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def __call__(self, ids: Iterable[str]) -> dict[str, str]:
        from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel

        wanted = sorted(set(ids))
        if not wanted:
            return {}
        rows = await self._db.execute(
            select(WorkspaceModel.id, WorkspaceModel.name).where(WorkspaceModel.id.in_(wanted))
        )
        return {str(row[0]): str(row[1]) for row in rows.all() if row[1]}


def get_workspace_names(db: AsyncSession = Depends(get_db)) -> WorkspaceNames:
    return SqlWorkspaceNames(db)


async def namer(names: WorkspaceNames, texts: Iterable[str | None]) -> Callable[[str], str]:
    """How to name the workspaces of the coordinators ``texts`` show: one read of
    their names, then a function that names each text."""
    ids = {m.group(2) for text in texts if isinstance(text, str) for m in PLACE.finditer(text)}
    found = await _read(names, ids)
    return lambda text: PLACE.sub(lambda m: m.group(1) + found.get(m.group(2), m.group(2)), text)


async def name_own(names: WorkspaceNames, titles: Sequence[tuple[str, str]]) -> list[str]:
    """Each ``(title, workspace)`` with the coordinator's workspace named in it only
    when it is ``workspace``, the one its session runs in (a session's owner chooses
    its title, so a title names no other workspace): one read of the names."""
    ids = {
        workspace
        for title, workspace in titles
        if any(m.group(2) == workspace for m in PLACE.finditer(title))
    }
    found = await _read(names, ids)
    return [
        PLACE.sub(
            lambda m, own=workspace: (
                m.group(1)
                + (found.get(m.group(2), m.group(2)) if m.group(2) == own else m.group(2))
            ),
            title,
        )
        for title, workspace in titles
    ]


async def _read(names: WorkspaceNames, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    try:
        return await names(ids)
    except Exception:  # noqa: BLE001 - the names are a hint: the read goes on without them
        logger.warning("work: the workspaces of coordinators were not named", exc_info=True)
        return {}


# How long the work service waits for a workspace's name before it names it by its id.
READ_SECONDS = 5.0


def workspace_namer(
    loop: Any, read: Callable[[str], Awaitable[str | None]] | None = None
) -> Callable[[str], str | None]:
    """The names of workspaces for the work service's agents (``WorkService.use_workspace_names``):
    read in Nexus's database, on ``loop``, where its sessions live, from the service's worker
    thread, which waits. On the loop's own thread a wait would block it: None then, as for a
    name not read, and the work service names the workspace by its id. ``read``: how one
    name is read (Nexus's database by default)."""
    import asyncio

    async def from_database(workspace_id: str) -> str | None:
        from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            return (await SqlWorkspaceNames(db)([workspace_id])).get(workspace_id)

    reader = read or from_database

    def name(workspace_id: str) -> str | None:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            return None
        return asyncio.run_coroutine_threadsafe(reader(workspace_id), loop).result(READ_SECONDS)

    return name


def install_workspace_names(service: Any, loop: Any) -> None:
    """Give the work service the workspaces' names, for its coordinators' and Masters' briefs."""
    use = getattr(service, "use_workspace_names", None)
    if callable(use):
        use(workspace_namer(loop))
