import pytest

from naas_abi_core.services.work.board.adapters.secondary.catalog_project_directory import (
    CatalogProjectDirectory,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_project_repository import (
    InMemoryProjectRepository,
    InMemoryProjectStorage,
)
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog

pytestmark = pytest.mark.anyio


@pytest.fixture
async def catalogs():
    storage = InMemoryProjectStorage()
    acme = ProjectCatalog(InMemoryProjectRepository("acme", storage=storage))
    demo = ProjectCatalog(InMemoryProjectRepository("demo", storage=storage))
    return acme, demo


async def test_the_board_s_projects_are_its_workspace_s(catalogs):
    acme, demo = catalogs
    web, api = await acme.add_project("web"), await acme.add_project("api")
    docs = await demo.add_project("docs")
    directory = CatalogProjectDirectory(acme)

    assert await directory.ids() == [web.id, api.id]
    assert await directory.exists(web.id)
    assert not await directory.exists(docs.id)
    assert not await directory.exists(999)


@pytest.mark.parametrize("is_git", [True, False])
async def test_what_holds_the_repository_says_whether_it_is_a_git_repository(
    catalogs, is_git
):
    acme, _ = catalogs
    web = await acme.add_project("web")
    asked = []

    async def check(project_id: int) -> bool:
        asked.append(project_id)
        return is_git

    directory = CatalogProjectDirectory(acme, check)

    assert await directory.is_git(web.id) is is_git
    assert await directory.is_git(999) is False
    assert asked == [web.id]


async def test_without_a_check_every_project_is_a_git_repository(catalogs):
    acme, _ = catalogs
    web = await acme.add_project("web")

    assert await CatalogProjectDirectory(acme).is_git(web.id)


async def test_a_check_that_gets_no_answer_says_so(catalogs):
    acme, _ = catalogs
    web = await acme.add_project("web")

    async def check(project_id: int) -> bool:
        raise ConnectionError("The repository's host did not answer.")

    with pytest.raises(ConnectionError, match="did not answer"):
        await CatalogProjectDirectory(acme, check).is_git(web.id)
