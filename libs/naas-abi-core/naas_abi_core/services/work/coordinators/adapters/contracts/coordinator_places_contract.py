"""Generic tests every CoordinatorPlaces adapter must pass.

Provide a `places` fixture for organisation `o1`, holding workspace `w1` "acme" (instructions "Be brief."), with project
3 "web" (instructions "Run the suites.") and project 4 "api"; and workspace `w2` "globex", with no project; and the
organisation coordinator's over them all. Nothing has instructions for the whole organisation."""

import pytest

from naas_abi_core.services.work.coordinators.domain.models import (
    ScopeProject,
    ScopeWorkspace,
    organisation_key,
    project_key,
    workspace_key,
)

ORG = organisation_key("o1")
WEB = ScopeProject(3, "web", "acme", "w1")
API = ScopeProject(4, "api", "acme", "w1")


class CoordinatorPlacesContract:
    async def test_the_places_are_of_one_organisation(self, places):
        assert places.organisation == ORG

    async def test_a_project_s_coordinator_covers_its_project(self, places):
        place = await places.place(project_key(3))

        assert (place.workspace_id, place.workspace, place.project, place.projects) == (
            "w1",
            "acme",
            "web",
            (WEB,),
        )
        assert place.label == "Coordinator · acme/web"
        assert (
            "Be brief." in place.instructions
            and "Run the suites." in place.instructions
        )

    async def test_a_workspace_s_coordinator_covers_every_project_of_the_workspace(
        self, places
    ):
        place = await places.place(workspace_key("w1"))

        assert (place.workspace_id, place.workspace, place.project, place.projects) == (
            "w1",
            "acme",
            None,
            (WEB, API),
        )
        assert place.label == "Coordinator · acme"
        assert (
            "Be brief." in place.instructions
            and "Run the suites." not in place.instructions
        )

    async def test_a_workspace_with_no_project_covers_none(self, places):
        place = await places.place(workspace_key("w2"))

        assert (place.projects, place.instructions) == ((), "")

    async def test_the_organisation_coordinator_covers_every_project_of_every_workspace(
        self, places
    ):
        place = await places.place(ORG)

        assert (place.workspace_id, place.workspace, place.project, place.projects) == (
            None,
            "",
            None,
            (WEB, API),
        )
        assert place.workspaces == (
            ScopeWorkspace("w1", "acme"),
            ScopeWorkspace("w2", "globex"),
        )
        assert place.label == "Organisation coordinator"
        assert (
            "Be brief." in place.instructions
            and "Run the suites." not in place.instructions
        )

    @pytest.mark.parametrize(
        "key", [project_key(9), workspace_key("w9"), organisation_key("o2")]
    )
    async def test_an_unknown_one_is_looked_up_in_vain(self, places, key):
        with pytest.raises(LookupError):
            await places.place(key)

    async def test_every_place_is_listed_the_organisation_first_then_workspaces(
        self, places
    ):
        assert [p.key for p in await places.places()] == [
            ORG,
            workspace_key("w1"),
            workspace_key("w2"),
            project_key(3),
            project_key(4),
        ]

    async def test_the_list_leaves_the_organisation_s_instructions_to_its_own_place(
        self, places
    ):
        """Every board build lists the places; only a start reads the organisation's instructions."""
        [listed] = [p for p in await places.places() if p.key == ORG]
        place = await places.place(ORG)

        assert (listed.projects, listed.workspaces) == (
            place.projects,
            place.workspaces,
        )
        assert listed.instructions == "" and "Be brief." in place.instructions
