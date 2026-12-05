"""Recording a workspace's changes and reading them back, filtered by access."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import (
    ACTIONS,
    RESOURCE_TYPES,
    ActivityEntry,
    ActivityPage,
    ActivityStorePort,
    InvalidActivityQuery,
    ReadAccessPort,
)

logger = logging.getLogger(__name__)

# Saves of one resource by one person this close together are one change: an editor's
# autosave does not fill the panel.
COALESCE_WINDOW = timedelta(minutes=10)
MAX_LIMIT = 100
# How many store pages one read scans for rows the reader may see.
MAX_SCANS = 5
SUMMARY_MAX = 500
LABEL_MAX = 255


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def encode_cursor(cursor: tuple[datetime, str]) -> str:
    at, entry_id = cursor
    return f"{at.isoformat()}|{entry_id}"


def decode_cursor(value: str) -> tuple[datetime, str]:
    at, sep, entry_id = value.partition("|")
    if not sep or not entry_id:
        raise InvalidActivityQuery("Invalid cursor")
    try:
        return datetime.fromisoformat(at).replace(tzinfo=None), entry_id
    except ValueError as exc:
        raise InvalidActivityQuery("Invalid cursor") from exc


class WorkspaceActivityService:
    def __init__(
        self,
        store: ActivityStorePort,
        access: ReadAccessPort,
        *,
        now: Callable[[], datetime] = _now,
    ) -> None:
        self._store = store
        self._access = access
        self._now = now

    async def record(
        self,
        workspace_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        summary: str = "",
        *,
        label: str = "",
        actor_id: str | None = None,
        once: bool = False,
    ) -> None:
        """Keep one change. Never raises: a change that was made stays made.

        ``label`` names the resource (a task's title); a change that names none takes
        the label of the resource's latest change, so a deletion still says what went.
        ``once``: keep nothing when the resource has a change already (a repeated create
        gives back what the first one made). Two such calls at the same time can both
        keep theirs."""
        try:
            if action not in ACTIONS or resource_type not in RESOURCE_TYPES:
                raise InvalidActivityQuery(f"Unknown activity {action} on {resource_type}")
            if not workspace_id or not resource_id:
                return
            summary = (summary or "").strip()[:SUMMARY_MAX]
            label = (label or "").strip()[:LABEL_MAX]
            at = self._now()
            last = (
                await self._store.latest(workspace_id, resource_type, resource_id)
                if action == "updated" or not label or once
                else None
            )
            if once and last is not None:
                return
            label = label or (last.label if last is not None else "")
            if action == "updated":
                if (
                    last is not None
                    and last.action == "updated"
                    and last.actor_id == actor_id
                    and at - last.created_at < COALESCE_WINDOW
                ):
                    await self._store.touch(
                        last.id, summary=summary or last.summary, label=label, at=at
                    )
                    return
            await self._store.append(
                ActivityEntry(
                    id=uuid4().hex,
                    workspace_id=workspace_id,
                    actor_id=actor_id,
                    action=action,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    summary=summary,
                    created_at=at,
                    label=label,
                )
            )
        except Exception:  # noqa: BLE001 - recording must never break a write
            logger.warning(
                "workspace activity not recorded: %s %s %s/%s",
                workspace_id,
                action,
                resource_type,
                resource_id,
                exc_info=True,
            )

    async def page(
        self,
        user: Any,
        workspace_id: str,
        *,
        resource_type: str | None = None,
        resource_id: str | None = None,
        limit: int = 50,
        before: str | None = None,
    ) -> ActivityPage:
        """The workspace's changes the user may read, newest first; ``next_before``
        reads the next page."""
        if resource_type is not None and resource_type not in RESOURCE_TYPES:
            raise InvalidActivityQuery(f"Unknown resource type {resource_type}")
        if resource_id is not None and resource_type is None:
            raise InvalidActivityQuery("resource_id needs resource_type")
        limit = max(1, min(limit, MAX_LIMIT))
        cursor = decode_cursor(before) if before else None
        kept: list[ActivityEntry] = []
        next_cursor: tuple[datetime, str] | None = None
        for _ in range(MAX_SCANS):
            rows = await self._store.page(
                workspace_id,
                resource_type=resource_type,
                resource_id=resource_id,
                before=cursor,
                limit=limit,
            )
            readable = await self._readable(user, workspace_id, rows)
            for row in rows:
                cursor = row.cursor
                if (row.resource_type, row.resource_id) in readable:
                    kept.append(row)
                    if len(kept) == limit:
                        break
            if len(rows) < limit and len(kept) < limit:
                next_cursor = None  # the store has nothing older
                break
            next_cursor = cursor
            if len(kept) == limit:
                break
        return ActivityPage(
            entries=kept, next_before=encode_cursor(next_cursor) if next_cursor else None
        )

    async def _readable(
        self, user: Any, workspace_id: str, rows: list[ActivityEntry]
    ) -> set[tuple[str, str]]:
        by_type: dict[str, set[str]] = defaultdict(set)
        for row in rows:
            by_type[row.resource_type].add(row.resource_id)
        allowed: set[tuple[str, str]] = set()
        for resource_type, ids in by_type.items():
            if resource_type not in RESOURCE_TYPES:
                continue
            found = await self._access.readable(user, workspace_id, resource_type, ids)
            allowed |= {(resource_type, one) for one in found & ids}
        return allowed
