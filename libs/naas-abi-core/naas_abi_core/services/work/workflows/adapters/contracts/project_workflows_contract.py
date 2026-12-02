"""Generic tests every ProjectWorkflows adapter must pass. Subclass and provide a `projects` fixture: an async function
that adds two projects following no workflow yet and returns the adapter and their ids."""

import pytest


class ProjectWorkflowsContract:
    async def test_projects_follow_no_workflow_until_one_is_assigned(self, projects):
        adapter, (web, api) = await projects()

        assert await adapter.workflow_ids() == {web: None, api: None}

        await adapter.assign(web, 1)
        await adapter.assign(api, 1)
        await adapter.assign(api, 3)

        assert await adapter.workflow_ids() == {web: 1, api: 3}

    async def test_assigning_to_an_unknown_project_is_refused(self, projects):
        adapter, _ = await projects()

        with pytest.raises(LookupError):
            await adapter.assign(9999, 1)
