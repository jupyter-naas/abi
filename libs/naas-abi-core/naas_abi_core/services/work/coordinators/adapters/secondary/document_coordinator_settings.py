"""Settings -> Coordinators and each coordinator's own, in the work service's documents:
`coordinator_settings/<organisation>`, one document per organisation in its partition, and
`coordinator_configs/<key>`, one per coordinator anything was chosen for (its key holds its person, as
`project:3:<person>`), in the coordinator's partition, with its person's consent while it is on. A save
replaces the document, or, with `if_version`, only that version (CAS); a read gives the version it read
(`version`)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from naas_abi_core.services.document.DocumentPort import Value, VersionConflict
from naas_abi_core.services.work.coordinators.adapters.secondary.document_keys import (
    KEY,
    ORGANISATION,
    OrganisationDocuments,
    partition_of,
    person_of,
    utc,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    Consent,
    CoordinatorConfig,
    CoordinatorKey,
    CoordinatorSettings,
    Recipe,
    SettingsChanged,
    key_of,
    key_text,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    WorkStore,
)

SETTINGS = Collection("coordinator_settings", "organisation")
CONFIGS = Collection("coordinator_configs", None, (ORGANISATION, KEY), person=person_of)


def _recipe_data(recipe: Recipe | None) -> Value:
    if recipe is None:
        return None
    return {"provider": recipe.provider, "model": recipe.model, "effort": recipe.effort}


def _recipe(data: Any) -> Recipe | None:
    if data is None:
        return None
    return Recipe(data["provider"], data["model"], data["effort"])


def _consent(data: dict[str, Any]) -> Consent | None:
    by, at = data.get("consent_by"), data.get("consent_at")
    if not isinstance(by, str) or not isinstance(at, datetime):
        return None
    return Consent(by, utc(at))  # type: ignore[arg-type]


def _config(
    key: CoordinatorKey, data: dict[str, Any], version: int
) -> CoordinatorConfig:
    return CoordinatorConfig(
        key,
        data["enabled"],
        _recipe(data["recipe"]),
        _consent(data),
        version=version,
    )


class DocumentCoordinatorSettings:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._documents = OrganisationDocuments(store, organisation_id)

    async def settings(self) -> CoordinatorSettings:
        organisation = self._documents.organisation
        stored = await self._documents.get(SETTINGS, organisation)
        if stored is None:
            return CoordinatorSettings()
        data: dict[str, Any] = stored.data
        defaults = CoordinatorSettings()
        return CoordinatorSettings(
            _recipe(data["project_recipe"]) or defaults.project_recipe,
            _recipe(data["workspace_recipe"]) or defaults.workspace_recipe,
            data["wait_timeout_minutes"],
            data["idle_stop_minutes"],
            _recipe(data["organisation_recipe"]) or defaults.organisation_recipe,
            data["max_open_threads"],
            data["quiet_minutes"],
            data.get("home_project"),
            version=stored.version,
        )

    async def save_settings(
        self, settings: CoordinatorSettings, if_version: int | None = None
    ) -> None:
        organisation = self._documents.organisation
        await self._put(
            SETTINGS,
            organisation,
            Partition.organisation(organisation),
            {
                "project_recipe": _recipe_data(settings.project_recipe),
                "workspace_recipe": _recipe_data(settings.workspace_recipe),
                "wait_timeout_minutes": settings.wait_timeout_minutes,
                "idle_stop_minutes": settings.idle_stop_minutes,
                "organisation_recipe": _recipe_data(settings.organisation_recipe),
                "max_open_threads": settings.max_open_threads,
                "quiet_minutes": settings.quiet_minutes,
                "home_project": settings.home_project,
            },
            if_version,
        )

    async def config(self, key: CoordinatorKey) -> CoordinatorConfig:
        stored = await self._documents.get(CONFIGS, key_text(key))
        if stored is None:
            return CoordinatorConfig(key)
        return _config(key, stored.data, stored.version)

    async def configs(self) -> list[CoordinatorConfig]:
        configs = [
            _config(key_of(stored.data["key"]), stored.data, stored.version)
            for stored in await self._documents.all(CONFIGS)
        ]
        return sorted(configs, key=lambda c: c.key.order)

    async def save_config(
        self, config: CoordinatorConfig, if_version: int | None = None
    ) -> None:
        await self._put(
            CONFIGS,
            key_text(config.key),
            partition_of(config.key),
            {
                "key": key_text(config.key),
                "enabled": config.enabled,
                "recipe": _recipe_data(config.recipe),
                "consent_by": config.consent.by if config.consent else None,
                "consent_at": config.consent.at if config.consent else None,
            },
            if_version,
        )

    async def _put(
        self,
        collection: Collection,
        document_id: str,
        partition: Partition,
        data: dict[str, Value],
        if_version: int | None,
    ) -> None:
        try:
            await self._documents.put(
                collection, document_id, partition, data, if_version=if_version
            )
        except VersionConflict:
            raise SettingsChanged(
                "The coordinators' settings changed since they were read: read them again."
            ) from None
