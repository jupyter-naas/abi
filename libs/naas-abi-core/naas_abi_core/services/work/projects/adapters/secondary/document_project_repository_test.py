import pytest

from naas_abi_core.services.work.projects.adapters.contracts.project_repository_contract import (
    ProjectRepositoryContract,
)
from naas_abi_core.services.work.projects.adapters.secondary.document_project_repository import (
    PROJECTS,
    DocumentProjectRepository,
)
from naas_abi_core.services.work.projects.domain.models import InvalidProject

pytestmark = pytest.mark.anyio


class TestDocumentProjectRepository(ProjectRepositoryContract):
    @pytest.fixture
    def repository_of(self, work_store):
        return lambda workspace, organisation="o1": DocumentProjectRepository(
            work_store, workspace, organisation
        )


async def test_each_project_lives_in_its_workspace_s_partition(work_store):
    project = await DocumentProjectRepository(work_store, "w1", "o1").add_project("web")

    stored = work_store.documents.get(PROJECTS.name, str(project.id))

    assert (
        stored.data["_partition"],
        stored.data["project"],
        stored.data["workspace"],
    ) == ("workspace:w1", project.id, "w1")


async def test_names_are_unique_per_workspace_through_the_partition(work_store):
    """A unique key applies per partition: the projects of a workspace share one, so their names stay unique."""
    w1 = DocumentProjectRepository(work_store, "w1", "o1")
    await w1.add_project("web")

    with pytest.raises(InvalidProject):
        await w1.add_project("Web")
    assert await DocumentProjectRepository(work_store, "w2", "o1").add_project("web")


async def test_a_project_stored_with_a_forge_detected_from_its_git_remote_reads_as_one_with_no_repository(
    work_store,
):
    repository = DocumentProjectRepository(work_store, "w1", "o1")
    project = await repository.add_project("web")
    stored = dict(work_store.documents.get(PROJECTS.name, str(project.id)).data)
    stored.pop("repository")
    stored.update(
        {
            "_schema": 1,
            "forge": {
                "kind": "github",
                "host": "github.com",
                "owner": "acme",
                "repo": "web",
                "scheme": "https",
            },
            "forge_reason": None,
            "forge_detected_at": "2026-10-19T12:00:00+00:00",
            "forge_trusted": "https://github.com",
        }
    )
    work_store.documents.put(PROJECTS.name, str(project.id), stored)

    read = await repository.project(project.id)

    assert read.repository is None
    assert read == project
