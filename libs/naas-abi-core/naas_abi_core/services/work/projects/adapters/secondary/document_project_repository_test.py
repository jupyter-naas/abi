import pytest

from naas_abi_core.services.work.projects.adapters.contracts.project_repository_contract import (
    ProjectRepositoryContract,
)
from naas_abi_core.services.work.projects.adapters.secondary.document_project_repository import (
    PROJECTS,
    DocumentProjectRepository,
)

pytestmark = pytest.mark.anyio


class TestDocumentProjectRepository(ProjectRepositoryContract):
    @pytest.fixture
    def repository_of(self, work_store):
        return lambda workspace, organisation="o1": DocumentProjectRepository(
            work_store, workspace, organisation
        )


async def test_each_project_is_its_own_partition(work_store):
    project = await DocumentProjectRepository(work_store, "w1", "o1").add_project("web")

    stored = work_store.documents.get(PROJECTS.name, str(project.id))

    assert (
        stored.data["_partition"],
        stored.data["project"],
        stored.data["workspace"],
    ) == (f"project:{project.id}", project.id, "w1")
