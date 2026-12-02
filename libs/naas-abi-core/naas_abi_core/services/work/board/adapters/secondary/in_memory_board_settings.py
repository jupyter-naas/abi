import dataclasses

from naas_abi_core.services.work.board.domain.models import (
    SettingsChanged,
    WorkflowSettings,
)


class InMemoryBoardSettings:
    """One workspace's board settings, and the platform's defaults, in memory."""

    def __init__(self) -> None:
        self._settings: WorkflowSettings | None = None
        self._defaults = WorkflowSettings()

    async def load(self) -> WorkflowSettings:
        return self._settings or self._defaults

    async def save(self, settings: WorkflowSettings) -> WorkflowSettings:
        version = self._settings.version if self._settings is not None else 0
        if settings.version and settings.version != version:
            raise SettingsChanged(
                "The board's settings were saved by someone else since you read them: read them again."
            )
        self._settings = dataclasses.replace(settings, version=version + 1)
        return self._settings

    async def save_defaults(self, settings: WorkflowSettings) -> None:
        self._defaults = dataclasses.replace(settings, version=0)
