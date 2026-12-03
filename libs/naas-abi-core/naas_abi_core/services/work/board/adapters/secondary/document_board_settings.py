"""The board settings of a workspace, in the work service's documents: `board_settings/<workspace>`, in the workspace's
partition, saved by CAS. A workspace without its own reads the platform's defaults, `board_settings/platform`, then the
built-in defaults."""

from __future__ import annotations

import dataclasses

from naas_abi_core.services.document.DocumentPort import Value, VersionConflict
from naas_abi_core.services.work.board.domain.models import (
    SettingsChanged,
    WorkflowSettings,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

SETTINGS = Collection("board_settings", None)
PLATFORM = "platform"


def _data(settings: WorkflowSettings) -> dict[str, Value]:
    return {
        "archive_after_days": settings.archive_after_days,
        "usage_threshold": settings.usage_threshold,
        "send_back_limit": settings.send_back_limit,
    }


def _settings(stored: Stored, version: int) -> WorkflowSettings:
    return WorkflowSettings(
        stored.data["archive_after_days"],
        stored.data["usage_threshold"],
        stored.data["send_back_limit"],
        version=version,
    )


class DocumentBoardSettings:
    """One workspace's board settings."""

    def __init__(self, store: WorkStore, workspace: str) -> None:
        if workspace == PLATFORM:
            raise ValueError(
                f"{PLATFORM!r} names the platform's defaults, not a workspace."
            )
        self._store = store
        self._workspace = workspace

    async def load(self) -> WorkflowSettings:
        if (own := await self._store.get(SETTINGS, self._workspace)) is not None:
            return _settings(own, own.version)
        if (defaults := await self._store.get(SETTINGS, PLATFORM)) is not None:
            return _settings(defaults, 0)
        return WorkflowSettings()

    async def save(self, settings: WorkflowSettings) -> WorkflowSettings:
        if settings.version:
            expected: int | None = settings.version
        else:
            own = await self._store.get(SETTINGS, self._workspace)
            expected = own.version if own is not None else 0
        try:
            version = await self._store.put(
                SETTINGS,
                self._workspace,
                Partition.workspace(self._workspace),
                _data(settings),
                if_version=expected,
            )
        except VersionConflict as conflict:
            raise SettingsChanged(
                "The board's settings were saved by someone else since you read them: read them again."
            ) from conflict
        return dataclasses.replace(settings, version=version)

    async def save_defaults(self, settings: WorkflowSettings) -> None:
        await self._store.put(SETTINGS, PLATFORM, Partition.platform(), _data(settings))
