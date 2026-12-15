"""What a page of the event log reads (#1875): the platform's whole log (Settings ›
Activity), or only some types of it (Activity's Administration filter: the administration changes).

A scope's types are the server's: every read of the scope (its events, its live stream, its
frame's figures, its types) is AND-ed with them, so no parameter a browser sends (a type
asked, a filter cleared) reads past them. The page's own filters narrow within the scope.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class EventScope:
    """A page's part of the event log: every type (``types`` None) or only ``types``, named
    by ``labels`` where the page names one its own way ("Other change")."""

    name: str
    types: tuple[str, ...] | None = None
    labels: Mapping[str, str] = field(default_factory=dict)

    def holds(self, event_type: str) -> bool:
        return self.types is None or event_type in self.types

    def narrow(self, json_filter: dict[str, Any] | None) -> dict[str, Any] | None:
        """``json_filter`` (None: every event) kept to the scope's types."""
        if self.types is None:
            return json_filter
        own: dict[str, Any] = {"$type": {"in": list(self.types)}}
        return {"$and": [json_filter, own]} if json_filter else own

    def type_rows(self, rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """The event types (``summary.type_rows``) of the scope, with its labels, by label."""
        kept = [
            {**row, "label": self.labels.get(row["uri"], row["label"])}
            for row in rows
            if self.holds(row["uri"])
        ]
        kept.sort(key=lambda row: (str(row["label"]).lower(), row["uri"]))
        return kept


PLATFORM_SCOPE = EventScope("platform")

__all__ = ["PLATFORM_SCOPE", "EventScope"]
