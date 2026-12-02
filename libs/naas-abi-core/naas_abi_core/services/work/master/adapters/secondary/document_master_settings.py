"""What Settings chose for the Masters of one organisation, in the work service's documents: `master_settings/<org>`,
in the organisation's partition. They are per organisation, not for the platform: each organisation's Masters run in a
project of their own, and with a recipe its workspaces offer. Only the organisation's admins save them, one at a time:
a save replaces the document as it is."""

from __future__ import annotations

from naas_abi_core.services.work.master.domain.models import MasterSettings
from naas_abi_core.services.work.store.documents import Collection, Partition, WorkStore

SETTINGS = Collection("master_settings", "organisation")


class DocumentMasterSettings:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._store = store
        self._organisation = organisation_id

    async def get(self) -> MasterSettings:
        stored = await self._store.get(SETTINGS, self._organisation)
        if stored is None:
            return MasterSettings()
        data = stored.data
        return MasterSettings(
            data.get("project_id"),
            data["provider"],
            data.get("model"),
            data.get("effort"),
        )

    async def save(self, settings: MasterSettings) -> None:
        await self._store.put(
            SETTINGS,
            self._organisation,
            Partition.organisation(self._organisation),
            {
                "project_id": settings.project_id,
                "provider": settings.provider,
                "model": settings.model,
                "effort": settings.effort,
            },
        )
