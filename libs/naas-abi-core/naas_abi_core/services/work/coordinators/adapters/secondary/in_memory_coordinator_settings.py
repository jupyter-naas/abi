from dataclasses import replace

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorConfig,
    CoordinatorKey,
    CoordinatorSettings,
    SettingsChanged,
)


class InMemoryCoordinatorSettings:
    def __init__(
        self, settings: CoordinatorSettings | None = None, *configs: CoordinatorConfig
    ) -> None:
        # What it is given counts as stored once (version 1).
        self._settings = (
            replace(settings, version=1)
            if settings is not None
            else CoordinatorSettings()
        )
        self._configs = {c.key: replace(c, version=1) for c in configs}

    async def settings(self) -> CoordinatorSettings:
        return self._settings

    async def save_settings(
        self, settings: CoordinatorSettings, if_version: int | None = None
    ) -> None:
        _check(self._settings.version, if_version)
        self._settings = replace(settings, version=self._settings.version + 1)

    async def config(self, key: CoordinatorKey) -> CoordinatorConfig:
        return self._configs.get(key) or CoordinatorConfig(key)

    async def configs(self) -> list[CoordinatorConfig]:
        return [self._configs[key] for key in sorted(self._configs)]

    async def save_config(
        self, config: CoordinatorConfig, if_version: int | None = None
    ) -> None:
        stored = await self.config(config.key)
        _check(stored.version, if_version)
        self._configs[config.key] = replace(config, version=stored.version + 1)


def _check(stored: int, if_version: int | None) -> None:
    if if_version is not None and if_version != stored:
        raise SettingsChanged(
            "The coordinators' settings changed since they were read: read them again."
        )
