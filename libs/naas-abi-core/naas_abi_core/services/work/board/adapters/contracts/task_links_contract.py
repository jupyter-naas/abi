"""Generic tests every TaskLinks adapter must pass. Subclass and provide a `links` fixture. Tasks 41 to 57 are in project
1, but task 43, which is in project 2."""

from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.board.domain.models import (
    AfterKind,
    InvalidTask,
    TaskLink,
)

T0 = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
PROJECTS = {43: 2}  # the others are in project 1


async def put(links, made: TaskLink) -> TaskLink:
    return await links.put(
        made, PROJECTS.get(made.task_id, 1), PROJECTS.get(made.other_id, 1)
    )


def link(
    task_id: int, other_id: int, kind: AfterKind = AfterKind.STARTS, **fields
) -> TaskLink:
    return TaskLink(task_id, other_id, kind, fields.pop("created_at", T0), **fields)


class TaskLinksContract:
    async def test_a_link_keeps_every_field(self, links):
        made = link(
            55,
            41,
            AfterKind.LANDS,
            by="The organisation coordinator",
            landed_at=T0 + timedelta(hours=1),
        )

        assert await put(links, made) == made
        assert await links.of_project(1) == [made]
        assert await links.of_task(55) == [made]
        assert await links.to_task(41) == [made]
        assert (await links.of_task(41), await links.to_task(55)) == ([], [])

    async def test_links_come_by_task_then_by_the_task_it_comes_after(self, links):
        for task_id, other_id in [(56, 41), (55, 43), (55, 41), (57, 41)]:
            await put(links, link(task_id, other_id))

        assert [(x.task_id, x.other_id) for x in await links.of_project(1)] == [
            (55, 41),
            (55, 43),
            (56, 41),
            (57, 41),
        ]
        assert [x.other_id for x in await links.of_task(55)] == [41, 43]
        assert [x.task_id for x in await links.to_task(41)] == [55, 56, 57]

    async def test_a_task_s_links_either_way_come_in_order(self, links):
        for task_id, other_id in [(56, 55), (55, 43), (57, 41), (55, 41)]:
            await put(links, link(task_id, other_id))

        assert [(x.task_id, x.other_id) for x in await links.touching(55)] == [
            (55, 41),
            (55, 43),
            (56, 55),
        ]
        assert await links.touching(99) == []

    async def test_putting_a_link_between_the_same_tasks_replaces_it(self, links):
        await put(links, link(55, 41))
        changed = link(
            55,
            41,
            AfterKind.LANDS,
            created_at=T0 + timedelta(minutes=5),
            by="The web coordinator",
        )

        await put(links, changed)

        assert await links.of_project(1) == [changed]

    async def test_removing_a_link_returns_it_once(self, links):
        made = await put(links, link(55, 41))
        kept = await put(links, link(55, 43))

        assert await links.remove(55, 41) == made
        assert await links.remove(55, 41) is None
        assert await links.of_project(1) == [kept]

    async def test_marking_a_task_landed_returns_only_the_links_that_did_not_know(
        self, links
    ):
        await put(links, link(55, 41))
        knew = await put(links, link(56, 41, landed_at=T0))
        other = await put(links, link(55, 43))
        at = T0 + timedelta(hours=2)

        marked = await links.mark_landed(41, at)

        assert marked == [link(55, 41, landed_at=at)]
        assert await links.mark_landed(41, at + timedelta(hours=1)) == []
        assert await links.of_project(1) == [link(55, 41, landed_at=at), other, knew]

    async def test_cutting_a_task_removes_every_link_to_it(self, links):
        first = await put(links, link(55, 41))
        second = await put(links, link(56, 41, AfterKind.LANDS))
        kept = await put(links, link(41, 43))

        assert await links.cut(41) == [first, second]
        assert await links.cut(41) == []
        assert await links.of_project(1) == [kept]

    async def test_a_deleted_task_s_own_links_go_with_it_and_those_to_it_stay(
        self, links
    ):
        await put(links, link(55, 41))
        await put(links, link(55, 43))
        to_it = await put(links, link(56, 55))

        await links.delete_task(55)
        await links.delete_task(55)

        assert await links.of_project(1) == [to_it]

    async def test_a_project_s_links_both_ways(self, links):
        out = await put(
            links, link(55, 43)
        )  # 55 (project 1) comes after 43 (project 2)
        inside = await put(links, link(56, 55))
        back = await put(
            links, link(43, 41)
        )  # 43 (project 2) comes after 41 (project 1)

        assert await links.of_project(1) == [out, inside]
        assert await links.of_project(2) == [back]
        assert await links.to_project(1) == [back, inside]
        assert await links.to_project(2) == [out]
        assert (await links.of_project(3), await links.to_project(3)) == ([], [])

    async def test_a_task_comes_after_ten_tasks_at_most(self, links):
        for other in range(60, 70):
            await put(links, link(55, other))
        await put(
            links, link(55, 60, AfterKind.LANDS)
        )  # the same link again: no new one

        with pytest.raises(InvalidTask, match="10 tasks already"):
            await put(links, link(55, 70))
        assert len(await links.of_task(55)) == 10
