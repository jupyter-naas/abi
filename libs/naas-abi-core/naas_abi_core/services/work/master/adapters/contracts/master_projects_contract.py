"""Generic tests every MasterProjects adapter must pass. Provide a `projects` fixture holding one project, web in the
workspace acme (id w1), and a `web_id` fixture with its id."""

import pytest

from naas_abi_core.services.work.master.domain.models import MasterProject


class MasterProjectsContract:
    async def test_a_project_says_where_it_is(self, projects, web_id):
        assert await projects.project(web_id) == MasterProject(
            web_id, "web", "acme", "w1"
        )

    async def test_an_unknown_project_is_refused(self, projects, web_id):
        with pytest.raises(LookupError):
            await projects.project(web_id + 100)
