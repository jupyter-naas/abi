"""Generic tests every TaskMarks adapter must pass. Provide a `marks` fixture, empty."""

import dataclasses
from datetime import UTC, datetime, timedelta, timezone

from naas_abi_core.services.work.coordinators.domain.models import TaskMark

T0 = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)


def mark(thread_id: int = 7, task_id: int = 44, **changes) -> TaskMark:
    return dataclasses.replace(TaskMark(thread_id, task_id, "review"), **changes)


class TaskMarksContract:
    async def test_there_are_none_at_first(self, marks):
        assert await marks.all() == []

    async def test_each_is_kept_whole_by_thread_then_task(self, marks):
        landed = mark(
            8,
            44,
            stage="done",
            landing="landed",
            landing_at=T0,
            held=True,
            project_id=3,
        )
        await marks.save(landed)
        await marks.save(mark(7, 45))
        await marks.save(mark(7, 44))

        assert await marks.all() == [mark(7, 44), mark(7, 45), landed]

    async def test_saving_one_again_replaces_it(self, marks):
        await marks.save(mark())
        moved = mark(stage="security", landing="failed", landing_at=T0, held=True)
        await marks.save(moved)

        assert await marks.all() == [moved]

    async def test_a_landing_s_time_comes_back_aware_in_utc(self, marks):
        paris = T0.astimezone(timezone(timedelta(hours=1)))
        await marks.save(mark(landing="landing", landing_at=paris))

        [back] = await marks.all()
        assert back.landing_at == T0 and back.landing_at.utcoffset() == timedelta(0)

    async def test_removed_ones_are_gone_and_gone_already_is_fine(self, marks):
        await marks.save(mark(7, 44))
        await marks.save(mark(7, 45))
        await marks.save(mark(8, 44))

        await marks.remove([(7, 44), (9, 99)])
        await marks.remove([])

        assert [(m.thread_id, m.task_id) for m in await marks.all()] == [
            (7, 45),
            (8, 44),
        ]
