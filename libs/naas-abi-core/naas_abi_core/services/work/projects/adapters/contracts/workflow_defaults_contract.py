"""Generic tests every WorkflowDefaults adapter must pass. Subclass and provide a `defaults` fixture: an async function
taking the default workflow's id (None: no workflow yet) and returning the adapter."""


class WorkflowDefaultsContract:
    async def test_new_projects_follow_the_default_workflow(self, defaults):
        assert await (await defaults(2)).default_workflow() == 2

    async def test_before_there_is_a_workflow_there_is_no_default(self, defaults):
        assert await (await defaults(None)).default_workflow() is None
