import dataclasses

import pytest

from naas_abi_core.services.work.board.adapters.contracts.workflow_source_contract import (
    WorkflowSourceContract,
)
from naas_abi_core.services.work.board.adapters.secondary.catalog_workflow_source import (
    CatalogWorkflowSource,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_project_repository import (
    InMemoryProjectRepository,
)
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog
from naas_abi_core.services.work.workflows.adapters.secondary.catalog_project_workflows import (
    CatalogProjectWorkflows,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_recipe_check import (
    InMemoryRecipeCheck,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_seed_source import (
    InMemorySeedSource,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_workflow_repository import (
    InMemoryWorkflowRepository,
)
from naas_abi_core.services.work.workflows.domain.catalog import WorkflowCatalog

pytestmark = pytest.mark.anyio


async def arranged() -> tuple[CatalogWorkflowSource, WorkflowCatalog, tuple[int, int]]:
    """Standard seeded, a copy named Perf, web on Standard and api on Perf."""
    projects = ProjectCatalog(InMemoryProjectRepository())
    web = await projects.add_project("web")
    api = await projects.add_project("api")
    catalog = WorkflowCatalog(
        InMemoryWorkflowRepository(),
        CatalogProjectWorkflows(projects),
        InMemoryRecipeCheck(),
    )
    await catalog.seed(InMemorySeedSource())
    default = await catalog.default()
    assert default is not None
    perf = await catalog.create("Perf", copy_of=default.id)
    await catalog.assign(api.id, perf.id)
    return CatalogWorkflowSource(lambda: catalog, projects), catalog, (web.id, api.id)


class TestCatalogWorkflowSource(WorkflowSourceContract):
    @pytest.fixture
    def source(self):
        async def make():
            source, _, projects = await arranged()
            return source, projects

        return make


async def test_a_renamed_standard_is_still_found_as_the_default():
    source, catalog, _ = await arranged()
    await catalog.update(dataclasses.replace(await catalog.default(), name="Ours"))

    assert (await source.standard()).name == "Ours"


async def test_an_unknown_project_follows_no_workflow():
    source, _, _ = await arranged()

    assert await source.project_workflow(999) is None


async def test_the_workflows_are_read_once_until_the_catalog_changes():
    source, catalog, _ = await arranged()
    reading = catalog.workflows
    reads = []

    async def counted():
        reads.append(1)
        return await reading()

    catalog.workflows = counted
    first = await source.workflows()
    assert (await source.workflows(), len(reads)) == (first, 1)
    assert (
        (await source.standard()).name,
        len(await source.standard_family()),
        len(reads),
    ) == ("Standard", 2, 1)

    await catalog.update(dataclasses.replace(await catalog.default(), name="Ours"))

    assert next(w.name for w in await source.workflows()) == "Ours" and len(reads) == 2


async def test_a_read_a_change_overtook_is_not_kept():
    source, catalog, _ = await arranged()
    reading = catalog.workflows

    async def overtaken():
        read = await reading()
        await catalog.update(dataclasses.replace(await catalog.default(), name="Ours"))
        return read

    catalog.workflows = overtaken
    assert next(w.name for w in await source.workflows()) == "Standard"
    catalog.workflows = reading

    assert next(w.name for w in await source.workflows()) == "Ours"
