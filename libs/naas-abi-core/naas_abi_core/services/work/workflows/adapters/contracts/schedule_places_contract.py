"""Generic tests every SchedulePlaces adapter must pass. Subclass and provide a `places` fixture: an async function that
arranges, and returns the adapter for, these schedules: "Weekly audit" on Standard (1), starting in Review, and "Daily
check", paused, on Standard subtasks (2), starting in Ready."""

import asyncio


class SchedulePlacesContract:
    async def test_every_schedule_with_its_workflow_and_start_column_paused_ones_included(
        self, places
    ):
        schedules = await (await places()).schedules()

        assert sorted((s.title, s.workflow_id, s.column) for s in schedules) == [
            ("Daily check", 2, "ready"),
            ("Weekly audit", 1, "review"),
        ]
        assert len({s.id for s in schedules}) == 2

    async def test_changes_wait_while_schedules_are_held_still(self, places):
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
