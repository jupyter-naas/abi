"""`History` adapters: who did what through the work service."""

from __future__ import annotations

from typing import Any

from naas_abi_core.engine.call_context import call_subject
from naas_abi_core.services.activity_log.ActivityLogPort import (
    ActivityEvent,
    IActivityLogDomain,
)

EVENT_PREFIX = "work."


class ActivityLogHistory:
    """Each change, to the activity log: `work.<action>` (`work.create_task`), with the ids it names. The actor is
    the caller (the activity log sets it from the call)."""

    def __init__(self, activity_log: IActivityLogDomain) -> None:
        self._log = activity_log

    def record(self, action: str, attributes: dict[str, Any]) -> None:
        self._log.record(
            ActivityEvent(
                actor_id=call_subject() or "anonymous",
                event_type=f"{EVENT_PREFIX}{action}",
                attributes=dict(attributes),
            )
        )


class InMemoryHistory:
    """What was recorded, with its caller, for tests; or nothing kept at all, for a host without an activity log."""

    def __init__(self, keep: bool = True) -> None:
        self.records: list[tuple[str | None, str, dict[str, Any]]] = []
        self._keep = keep

    def record(self, action: str, attributes: dict[str, Any]) -> None:
        if self._keep:
            self.records.append((call_subject(), action, dict(attributes)))
