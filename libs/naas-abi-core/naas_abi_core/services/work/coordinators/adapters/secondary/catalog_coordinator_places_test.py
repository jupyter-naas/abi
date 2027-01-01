import itertools

import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_places_contract import (
    CoordinatorPlacesContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.catalog_coordinator_places import (
    CatalogCoordinatorPlaces,
    CatalogWorkspace,
)
from naas_abi_core.services.work.coordinators.domain.coordinators import ANYONE
from naas_abi_core.services.work.coordinators.domain.models import (
    organisation_key,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_project_repository import (
    InMemoryProjectRepository,
    InMemoryProjectStorage,
)
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog

pytestmark = pytest.mark.anyio


class Organisation:
    """Workspaces of organisation o1 in memory, each with its project catalog: project ids from 3."""

    def __init__(self) -> None:
        self.storage = InMemoryProjectStorage()
        self.storage.ids = itertools.count(3)
        self.listed: list[CatalogWorkspace] = []

    def workspace(self, workspace_id: str, name: str) -> ProjectCatalog:
        catalog = ProjectCatalog(
            InMemoryProjectRepository(workspace_id, "o1", self.storage),
            workspace_name=name,
        )
        self.listed.append(CatalogWorkspace(workspace_id, name, catalog))
        return catalog

    async def workspaces(self) -> list[CatalogWorkspace]:
        return list(reversed(self.listed))  # listed out of order: places sort them

    def places(self, member=None) -> CatalogCoordinatorPlaces:
        return CatalogCoordinatorPlaces("o1", self.workspaces, member)


async def seeded() -> Organisation:
    organisation = Organisation()
    acme = organisation.workspace("w1", "acme")
    await acme.update_workspace(instructions="Be brief.")
    await acme.add_project("web", instructions="Run the suites.")
    await acme.add_project("api")
    organisation.workspace("w2", "globex")
    return organisation


class TestCatalogCoordinatorPlaces(CoordinatorPlacesContract):
    @pytest.fixture
    async def places(self):
        return (await seeded()).places()


async def test_instructions_for_every_project_reach_both_unless_turned_off():
    organisation = await seeded()
    acme = organisation.listed[0].catalog
    globex = organisation.listed[1].catalog
    assert isinstance(acme, ProjectCatalog) and isinstance(globex, ProjectCatalog)
    await acme.set_organisation_instructions("Use uv.")
    await globex.update_workspace(instructions="Own rules.", use_organisation=False)
    await globex.add_project("docs")
    places = organisation.places()

    assert "Use uv." in (await places.place(project_key(3, "ann"))).instructions
    assert "Use uv." in (await places.place(workspace_key("w1", "ann"))).instructions
    own = await places.place(workspace_key("w2", "ann"))
    assert "Use uv." not in own.instructions and "Own rules." in own.instructions
    assert "Use uv." not in (await places.place(project_key(5, "ann"))).instructions


async def test_the_organisation_gets_the_instructions_for_every_project_once_and_every_workspace_s():
    organisation = await seeded()
    acme = organisation.listed[0].catalog
    globex = organisation.listed[1].catalog
    assert isinstance(acme, ProjectCatalog) and isinstance(globex, ProjectCatalog)
    await acme.set_organisation_instructions("Use uv.")
    await globex.update_workspace(instructions="Own rules.", use_organisation=False)
    await globex.add_project("docs")

    org = await organisation.places().place(organisation_key("o1", "ann"))

    assert [(p.workspace, p.name) for p in org.projects] == [
        ("acme", "web"),
        ("acme", "api"),
        ("globex", "docs"),
    ]
    assert org.instructions.count("Use uv.") == 1
    assert "Be brief." in org.instructions and "Own rules." in org.instructions
    assert "Run the suites." not in org.instructions
    listed = await organisation.places().places("ann")
    assert listed[0].instructions == ""  # only a start reads them


async def test_the_organisation_leaves_out_the_instructions_for_every_project_when_every_workspace_turned_them_off():
    organisation = Organisation()
    globex = organisation.workspace("w2", "globex")
    await globex.set_organisation_instructions("Use uv.")
    await globex.update_workspace(instructions="Own rules.", use_organisation=False)

    org = await organisation.places().place(organisation_key("o1", "ann"))

    assert "Use uv." not in org.instructions and "Own rules." in org.instructions
    assert (org.projects, [w.name for w in org.workspaces]) == ((), ["globex"])


async def test_another_organisation_and_an_unknown_place_are_not_found():
    places = (await seeded()).places()

    for key in (
        organisation_key("o2", "ann"),
        workspace_key("w9", "ann"),
        project_key(99, "ann"),
    ):
        with pytest.raises(LookupError):
            await places.place(key)


async def test_an_organisation_place_names_the_workspaces_of_its_person_only():
    """A project's or a workspace's name, and its instructions, tell of work that the person may not see."""
    organisation = await seeded()
    globex = organisation.listed[1].catalog
    assert isinstance(globex, ProjectCatalog)
    await globex.add_project("secret-merger")
    await globex.update_workspace(instructions="Only for globex.")
    asked = []

    async def member(person: str, workspace: str) -> bool:
        asked.append((person, workspace))
        return (person, workspace) == ("ann", "w1")

    places = organisation.places(member)
    place = await places.place(organisation_key("o1", "ann"))
    every = await places.places("ann")
    listed = every[0]
    assert [str(p.label) for p in every[1:]] == [
        "Coordinator · acme",
        "Coordinator · acme/web",
        "Coordinator · acme/api",
    ]

    for own in (place, listed):
        assert [p.name for p in own.projects] == ["web", "api"]
        assert [w.id for w in own.workspaces] == ["w1"]
    assert "Only for globex." not in place.instructions
    assert set(asked) == {("ann", "w1"), ("ann", "w2")}
    nobody = await places.place(organisation_key("o1", "bob"))
    assert (nobody.projects, nobody.workspaces) == ((), ())
    # The work service's own look at every name asks for no person.
    everyone = await places.place(organisation_key("o1", ANYONE))
    assert "secret-merger" in [p.name for p in everyone.projects]


async def test_a_role_that_is_not_read_gives_no_place():
    organisation = await seeded()

    async def unread(person: str, workspace: str) -> bool:
        raise TimeoutError("IAM did not answer")

    with pytest.raises(TimeoutError):
        await organisation.places(unread).place(organisation_key("o1", "ann"))
