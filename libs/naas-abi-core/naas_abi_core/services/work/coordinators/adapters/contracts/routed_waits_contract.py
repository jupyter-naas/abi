"""Generic tests every RoutedWaits adapter must pass. Provide a `routed` fixture, empty."""

import dataclasses
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.coordinators.domain.models import (
    RoutedWait,
    project_key,
    workspace_key,
)

WEB = project_key(3, "ann")
ACME = workspace_key("w1", "ann")
T0 = datetime(2026, 11, 13, 9, 0, tzinfo=UTC)


def held(wait_id: str = "agent:s7", task_id: int = 44) -> RoutedWait:
    return RoutedWait(wait_id, task_id, "blocked", WEB, T0, T0 + timedelta(seconds=5))


class RoutedWaitsContract:
    async def test_there_are_none_at_first(self, routed):
        assert await routed.all() == []

    async def test_each_is_kept_whole_by_wait_id(self, routed):
        first = dataclasses.replace(held("task:45:held", 45), project_id=3)
        second = held()
        await routed.save(first)
        await routed.save(second)

        assert await routed.all() == [second, first]

    async def test_saving_one_again_replaces_it(self, routed):
        await routed.save(held())
        escalated = dataclasses.replace(
            held(),
            holder=ACME,
            at=T0 + timedelta(minutes=3),
            escalated_by="Coordinator · acme/web",
            why="It asks for a key only you have.",
            handed=True,
        )
        await routed.save(escalated)
        timed_out = dataclasses.replace(
            escalated, on_you=True, timed_out=True, at=T0 + timedelta(minutes=10)
        )
        await routed.save(timed_out)

        assert await routed.all() == [timed_out]

    async def test_the_thread_that_holds_one_is_kept(self, routed):
        """A wait on a task a thread follows names the thread, on it and once it reached you."""
        on_thread = dataclasses.replace(held(), thread=7, handed=True)
        await routed.save(on_thread)
        assert await routed.all() == [on_thread]

        escalated = dataclasses.replace(
            on_thread,
            on_you=True,
            escalated_by="Thread · Fix the CI",
            why="Needs a key.",
        )
        await routed.save(escalated)
        assert await routed.all() == [escalated]

    async def test_times_come_back_aware_in_utc(self, routed):
        paris = datetime(
            2026,
            11,
            13,
            10,
            0,
            tzinfo=datetime.fromisoformat("2026-11-13T10:00:00+01:00").tzinfo,
        )
        await routed.save(dataclasses.replace(held(), began=paris, at=paris))

        [back] = await routed.all()
        assert (
            back.began == T0
            and back.began.tzinfo is not None
            and back.began.utcoffset() == timedelta(0)
        )

    async def test_removed_ones_are_gone_and_gone_already_is_fine(self, routed):
        await routed.save(held())
        await routed.save(held("task:45:held", 45))

        await routed.remove(["agent:s7", "task:99:held"])
        await routed.remove([])

        assert [r.wait_id for r in await routed.all()] == ["task:45:held"]
