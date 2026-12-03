"""Generic tests every ProjectLabels adapter must pass. Subclass and provide `labels`: the adapter, with workspace
"acme" holding projects "web" and "api", and workspace "demo" holding "docs", and each project's id by name."""


class ProjectLabelsContract:
    async def test_each_project_is_named_with_its_workspace(self, labels):
        adapter, ids = labels

        assert await adapter.labels() == {
            ids["web"]: "acme / web",
            ids["api"]: "acme / api",
            ids["docs"]: "demo / docs",
        }
