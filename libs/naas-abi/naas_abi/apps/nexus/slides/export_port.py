"""The export of a deck, as its callers see it: one port, wired by the export service.

    path = deck_exporter().export(DeckRef(workspace_id, slug), "pptx")
    # "operations/slides/<deck>/<deck>.pptx", in the workspace drive

The agent's ``export_deck`` tool and the API call this port; the export service
(#2208: HTML, native PPTX, PDF, stored under ``operations/slides/<deck>/``) implements
it and registers itself with ``set_deck_exporter`` when the API starts. Until then
every export raises ``ExportUnavailable``, which the tool reports as such.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal, get_args

ExportFormat = Literal["html", "pptx", "pdf"]
EXPORT_FORMATS: tuple[str, ...] = get_args(ExportFormat)


@dataclass(frozen=True)
class DeckRef:
    """The deck to export, as saved: its workspace, its slug and, optionally, the
    commit to export (its head when None). ``actor`` is the user the export runs for,
    whatever object the implementation authorizes with (the API passes its ``User``)."""

    workspace_id: str
    slug: str
    commit: str | None = None
    actor: object | None = None


class ExportUnavailable(RuntimeError):
    """No export service is wired in this process."""


class DeckExportPort(ABC):
    @abstractmethod
    def export(self, deck: DeckRef, format: ExportFormat) -> str:
        """Export the deck, store the file in the workspace drive and return its drive
        path (``operations/slides/<deck>/...``)."""


class NotImplementedExporter(DeckExportPort):
    def export(self, deck: DeckRef, format: ExportFormat) -> str:
        raise ExportUnavailable(
            "Exports are not available on this server yet: the export service is not "
            "wired (#2208)."
        )


_LOCK = threading.Lock()
_EXPORTER: DeckExportPort = NotImplementedExporter()


def deck_exporter() -> DeckExportPort:
    with _LOCK:
        return _EXPORTER


def set_deck_exporter(exporter: DeckExportPort | None) -> None:
    """Register the export service (None restores the default, which refuses)."""
    global _EXPORTER
    with _LOCK:
        _EXPORTER = exporter if exporter is not None else NotImplementedExporter()


__all__ = [
    "EXPORT_FORMATS",
    "DeckExportPort",
    "DeckRef",
    "ExportFormat",
    "ExportUnavailable",
    "NotImplementedExporter",
    "deck_exporter",
    "set_deck_exporter",
]
