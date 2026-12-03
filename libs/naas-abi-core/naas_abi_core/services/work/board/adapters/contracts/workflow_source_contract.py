"""Generic tests every WorkflowSource adapter must pass. Subclass and provide a `source` fixture: an async function that
arranges Standard and Standard subtasks as seeded, Standard the default, with a send-back limit of 5; a workflow "Perf"
of its own; a project on Standard and another on Perf. It returns the adapter, and the ids of those two projects."""

from naas_abi_core.services.work.board.domain.models import By, Edge


class WorkflowSourceContract:
    async def test_every_workflow_oldest_first_with_its_columns_and_edges(self, source):
        workflows = await (await source())[0].workflows()

        assert [w.name for w in workflows] == ["Standard", "Standard subtasks", "Perf"]
        standard, subtasks, _ = workflows
        assert [c.id for c in standard.columns] == [
            "incoming",
            "scoping",
            "ready",
            "in_progress",
            "review",
            "security",
            "qa",
            "done",
        ]
        assert standard.edge("security", "qa") == Edge("security", "qa", approves=True)
        assert standard.edge("qa", "done") == Edge("qa", "done", By.YOU)
        assert (
            standard.column("in_progress").builds
            and standard.column("done").lands
            and standard.column("done").final
        )
        assert (standard.default, standard.subtasks, subtasks.first) == (
            True,
            subtasks.id,
            "ready",
        )
        assert (standard.column("incoming").incoming, standard.first) == (
            True,
            "scoping",
        )  # defaults skip Incoming

    async def test_the_workflow_each_project_follows(self, source):
        adapter, (on_standard, on_perf) = await source()
        perf = next(w for w in await adapter.workflows() if w.name == "Perf")
        standard = await adapter.standard()

        assert (
            await adapter.project_workflow(on_standard),
            await adapter.project_workflow(on_perf),
        ) == (standard.id, perf.id)
        assert await adapter.project_workflow(999) is None

    async def test_standard_with_its_send_back_limit(self, source):
        adapter, _ = await source()

        standard = await adapter.standard()

        assert (standard.name, standard.default, standard.send_back_limit) == (
            "Standard",
            True,
            5,
        )

    async def test_standard_s_family_without_the_workflows_made_after(self, source):
        adapter, _ = await source()
        ids = {w.name: w.id for w in await adapter.workflows()}

        assert await adapter.standard_family() == {
            ids["Standard"],
            ids["Standard subtasks"],
        }
