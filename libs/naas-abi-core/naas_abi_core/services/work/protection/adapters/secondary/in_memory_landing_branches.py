"""`LandingBranchRepository` in memory, for tests."""

from __future__ import annotations

import dataclasses

from naas_abi_core.services.work.protection.domain.models import (
    LandingBranch,
    LandingBranchChanged,
)


class InMemoryLandingBranches:
    def __init__(self) -> None:
        self._records: dict[tuple[int, str, str | None], LandingBranch] = {}

    @staticmethod
    def _key(record: LandingBranch) -> tuple[int, str, str | None]:
        return (record.project_id, record.repository.lower(), record.chosen)

    async def all(self) -> list[LandingBranch]:
        return sorted(
            self._records.values(), key=lambda r: (r.project_id, r.chosen or "")
        )

    async def of_project(self, project_id: int) -> list[LandingBranch]:
        return [r for r in await self.all() if r.project_id == project_id]

    async def save(self, record: LandingBranch) -> LandingBranch:
        key = self._key(record)
        stored = self._records.get(key)
        if (stored.version if stored is not None else 0) != record.version:
            raise LandingBranchChanged(str(key))
        saved = dataclasses.replace(record, version=record.version + 1)
        self._records[key] = saved
        return saved

    async def delete(self, record: LandingBranch) -> None:
        self._records.pop(self._key(record), None)
