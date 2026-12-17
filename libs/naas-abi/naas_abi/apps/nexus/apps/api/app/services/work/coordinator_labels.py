"""A coordinator's label names its workspace by its name, for every route that shows one.

The work service names a coordinator by its workspace's id ("Coordinator · ws-1/web"),
in its labels and in the titles of its agent sessions: it keeps no workspace's name.
The routes that show them (the coordinators panel, the Agents page) name it as Nexus
does now, with this one rule. A name that is not read leaves the id: the names are a
hint, never a failure.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from typing import Protocol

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
    if not ids:
        return lambda text: text
    try:
        found = await names(ids)
    except Exception:  # noqa: BLE001 - the names are a hint: the read goes on without them
        logger.warning("work: the workspaces of coordinators were not named", exc_info=True)
        return lambda text: text
    return lambda text: PLACE.sub(lambda m: m.group(1) + found.get(m.group(2), m.group(2)), text)
