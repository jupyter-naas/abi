import pytest

from naas_abi_core.services.work.board.adapters.contracts.project_labels_contract import (
    ProjectLabelsContract,
)
from naas_abi_core.services.work.board.adapters.secondary.catalog_project_labels import (
    CatalogProjectLabels,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_project_repository import (
    InMemoryProjectRepository,
    InMemoryProjectStorage,
)
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog

pytestmark = pytest.mark.anyio


class TestCatalogProjectLabels(ProjectLabelsContract):
    @pytest.fixture
    async def labels(self):
        storage = InMemoryProjectStorage()  # project ids are unique on the platform
        acme = ProjectCatalog(InMemoryProjectRepository("acme", storage=storage))
        demo = ProjectCatalog(InMemoryProjectRepository("demo", storage=storage))
        ids = {
            name: (await catalog.add_project(name)).id
            for catalog, name in [(acme, "web"), (acme, "api"), (demo, "docs")]
        }
        return CatalogProjectLabels({"acme": acme, "demo": demo}), ids
