"""Generic tests every LandingBranchRepository adapter must pass. Subclass and provide a `records` fixture."""

import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.protection.domain.models import (
    LandingBranch,
    LandingBranchChanged,
)

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
DEFAULT = LandingBranch(1, "acme/web")
RELEASE = LandingBranch(
    1, "acme/web", "release/1", "release/1", T0, T0, "the forge is down"
)


class LandingBranchesContract:
    async def test_a_record_keeps_every_field(self, records):
        await records.save(RELEASE)
        await records.save(DEFAULT)
        await records.save(LandingBranch(2, "github:acme/api", "main", "main"))

        assert await records.of_project(1) == [DEFAULT, RELEASE]
        assert [r.project_id for r in await records.all()] == [1, 1, 2]
        assert await records.of_project(3) == []

    async def test_a_record_is_saved_on_the_version_it_was_read_at(self, records):
        saved = await records.save(DEFAULT)
        with pytest.raises(LandingBranchChanged):
            await records.save(DEFAULT)
        named = await records.save(dataclasses.replace(saved, branch="main"))
        with pytest.raises(LandingBranchChanged):
            await records.save(dataclasses.replace(saved, error="late"))
        assert await records.all() == [named]

    async def test_a_deleted_record_is_gone_and_can_be_made_again(self, records):
        saved = await records.save(DEFAULT)
        await records.delete(saved)
        await records.delete(saved)
        assert await records.all() == []
        await records.save(DEFAULT)
        assert await records.all() == [DEFAULT]
