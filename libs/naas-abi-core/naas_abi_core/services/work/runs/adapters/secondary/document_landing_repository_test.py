from types import SimpleNamespace
from typing import Any, cast

import pytest

from naas_abi_core.services.work.runs.adapters.contracts.landing_repository_contract import (
    LANDED,
    LandingRepositoryContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_landing_repository import (
    LANDINGS,
    DocumentLandingRepository,
    landing_data,
    landing_of,
)

pytestmark = pytest.mark.anyio


class TestDocumentLandingRepository(LandingRepositoryContract):
    @pytest.fixture
    def repository(self, work_store):
        return DocumentLandingRepository(work_store)


async def test_a_landing_lives_in_its_task_s_project(work_store):
    await DocumentLandingRepository(work_store).save(LANDED)

    stored = work_store.documents.get(LANDINGS.name, "12")
    assert (stored.data["_partition"], stored.data["project"]) == ("project:1", 1)
    assert stored.data["_schema"] == 1


async def test_a_landing_stored_before_the_reason_was_recorded_has_none(work_store):
    saved = await DocumentLandingRepository(work_store).save(LANDED)
    old = {**landing_data(saved), "project": saved.project_id}
    del old["nothing"]

    read = landing_of(cast(Any, SimpleNamespace(id="12", data=old, version=1)))

    assert read.nothing is None and read == LANDED
