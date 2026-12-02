"""Generic tests every ProjectPlaces adapter must pass. Subclass and provide a `places` fixture: an async function that
gives the adapter holding workspace "Acme" with projects "web" and "api", and workspace "Globex" with project "docs"."""

from naas_abi_core.services.work.waits.domain.models import ProjectPlace


class ProjectPlacesContract:
    async def test_it_names_each_project_and_its_workspace_by_id(self, places):
        found = await (await places()).projects()

        assert [(p.name, p.workspace_name) for p in found] == [
            ("web", "Acme"),
            ("api", "Acme"),
            ("docs", "Globex"),
        ]
        assert all(isinstance(p, ProjectPlace) for p in found)
        assert [p.id for p in found] == sorted(p.id for p in found)
        acme = {p.workspace_id for p in found if p.workspace_name == "Acme"}
        assert len(acme) == 1 and acme != {
            p.workspace_id for p in found if p.workspace_name == "Globex"
        }
