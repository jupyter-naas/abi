"""Generic tests every TaskPlaces adapter must pass. Subclass and provide a `places` fixture: an async function that
arranges, and returns the adapter for, these tasks on Standard (1): "Fix login" in Review and "Old", archived in Done, of
project 3; "Split" in Scoping, of project 4, with its subtask "Part" in Ready on Standard subtasks (2). Both workflows have their
seeded columns."""

import asyncio


class TaskPlacesContract:
    async def test_every_task_with_its_workflow_and_column_archived_ones_included(
        self, places
    ):
        tasks = await (await places()).tasks()

        assert sorted((t.title, t.workflow_id, t.column) for t in tasks) == [
            ("Fix login", 1, "review"),
            ("Old", 1, "done"),
            ("Part", 2, "ready"),
            ("Split", 1, "scoping"),
        ]
        assert len({t.id for t in tasks}) == 4

    async def test_each_task_says_its_project_and_parent(self, places):
        tasks = {t.title: t for t in await (await places()).tasks()}

        assert {title: t.project_id for title, t in tasks.items()} == {
            "Fix login": 3,
            "Old": 3,
            "Split": 4,
            "Part": 4,
        }
        assert (tasks["Part"].parent_id, tasks["Split"].parent_id) == (
            tasks["Split"].id,
            None,
        )

    async def test_changes_wait_while_tasks_are_held_still(self, places):
        adapter = await places()
        entered = []

        async def change():
            async with adapter.still():
                entered.append(True)

        async with adapter.still():
            changing = asyncio.create_task(change())
            await asyncio.sleep(0.01)
            assert entered == []

        await changing
        assert entered == [True]
