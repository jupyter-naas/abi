"""`needs_you.ItemPlaces` on the organisation's coordinator places (the names of its projects and workspaces, which
their people wrote) and IAM's containers, read in a worker thread."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from naas_abi_core.services.work.coordinators.domain.coordinators import ANYONE
from naas_abi_core.services.work.coordinators.domain.models import (
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.ports import CoordinatorPlaces
from naas_abi_core.services.work.needs_you.domain.models import ItemPlace

log = logging.getLogger(__name__)


class CatalogItemPlaces:
    def __init__(
        self,
        places: CoordinatorPlaces,
        project_container: Callable[[int], str] | None = None,
        workspace_container: Callable[[str], str | None] | None = None,
    ) -> None:
        """`project_container`, `workspace_container`: IAM's containers (None: the items name none)."""
        self._places = places
        self._project_container = project_container
        self._workspace_container = workspace_container

    async def project(self, project_id: int) -> ItemPlace | None:
        try:
            place = await self._places.place(project_key(project_id, ANYONE))
        except LookupError:
            return None
        if place.workspace_id is None:
            return None
        container = await self._container(self._project_container, project_id)
        if container is None:
            container = await self._container(
                self._workspace_container, place.workspace_id
            )
        return ItemPlace(place.workspace_id, place.project or "", container)

    async def workspace(self, workspace_id: str) -> ItemPlace | None:
        try:
            place = await self._places.place(workspace_key(workspace_id, ANYONE))
        except LookupError:
            return None
        container = await self._container(self._workspace_container, workspace_id)
        return ItemPlace(workspace_id, place.workspace, container)

    async def first_workspace(self) -> str | None:
        ids = sorted(
            {
                place.workspace_id
                for place in await self._places.places(ANYONE)
                if place.workspace_id is not None
            }
        )
        return ids[0] if ids else None

    @staticmethod
    async def _container(
        read: Callable[..., str | None] | None, *args: object
    ) -> str | None:
        if read is None:
            return None
        try:
            return await asyncio.to_thread(read, *args)
        except Exception:  # noqa: BLE001 - the item names no container then
            log.debug("work: no container for %s", args)
            return None
