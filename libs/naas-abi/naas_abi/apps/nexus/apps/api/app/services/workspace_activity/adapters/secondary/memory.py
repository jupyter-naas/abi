"""The workspace's changes in memory (tests, and a deployment without a database)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import (
    ActivityEntry,
    ActivityStorePort,
)


class InMemoryActivityStore(ActivityStorePort):
    def __init__(self, names: dict[str, str] | None = None) -> None:
        self.entries: list[ActivityEntry] = []
        self._names = names or {}

    def _newest_first(self) -> list[ActivityEntry]:
        return sorted(self.entries, key=lambda e: e.cursor, reverse=True)

    async def append(self, entry: ActivityEntry) -> None:
        self.entries.append(entry)

    async def latest(
        self, workspace_id: str, resource_type: str, resource_id: str
    ) -> ActivityEntry | None:
        for entry in self._newest_first():
            if (entry.workspace_id, entry.resource_type, entry.resource_id) == (
                workspace_id,
                resource_type,
                resource_id,
            ):
                return entry
        return None

    async def touch(self, entry_id: str, *, summary: str, label: str, at: datetime) -> None:
        self.entries = [
            replace(e, summary=summary, label=label, created_at=at) if e.id == entry_id else e
            for e in self.entries
        ]

    async def page(
        self,
        workspace_id: str,
        *,
        resource_type: str | None = None,
        resource_id: str | None = None,
        before: tuple[datetime, str] | None = None,
        limit: int = 50,
    ) -> list[ActivityEntry]:
        found = [
            replace(e, actor_name=self._names.get(e.actor_id or "", ""))
            for e in self._newest_first()
            if e.workspace_id == workspace_id
            and (resource_type is None or e.resource_type == resource_type)
            and (resource_id is None or e.resource_id == resource_id)
            and (before is None or e.cursor < before)
        ]
        return found[:limit]
