import dataclasses

import pytest

from naas_abi_core.services.work.runs.adapters.contracts.run_repository_contract import (
    RunRepositoryContract,
    run,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_run_repository import (
    RUNS,
    DocumentRunRepository,
)

pytestmark = pytest.mark.anyio


class TestDocumentRunRepository(RunRepositoryContract):
    @pytest.fixture
    def repository(self, work_store):
        return DocumentRunRepository(work_store)


async def test_a_run_lives_in_its_task_s_project(work_store):
    repository = DocumentRunRepository(work_store)

    await repository.save(run("r1", 12, project_id=3))

    stored = work_store.documents.get(RUNS.name, "r1")
    assert (stored.data["_partition"], stored.data["project"]) == ("project:3", 3)
    assert stored.data["_schema"] == 1


@pytest.mark.parametrize("keys", [None, (), ("TEAM_ANTHROPIC", "BOT_TOKEN")])
async def test_a_run_keeps_the_names_of_its_session_s_secrets(work_store, keys):
    repository = DocumentRunRepository(work_store)

    await repository.save(dataclasses.replace(run("r1", 12), secret_keys=keys))

    assert (await repository.get("r1")).secret_keys == keys
