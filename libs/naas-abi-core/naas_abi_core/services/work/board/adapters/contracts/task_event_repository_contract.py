"""Generic tests every TaskEventRepository adapter must pass. Subclass and provide a `repository` fixture."""

import dataclasses
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.board.domain.models import EventKind, TaskEvent
from naas_abi_core.services.work.store.ops import new_op_id, stage_op

T0 = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)
ADA = Actor("user:3", "Ada")


def change(task_id: int, kind: EventKind, op: str, version: int, **fields) -> TaskEvent:
    """An event written with a change of its task, as the board writes it."""
    return TaskEvent(
        "",
        task_id,
        kind,
        fields.pop("author", "you"),
        fields.pop("at", T0),
        project_id=1,
        op=op,
        task_version=version,
        real=False,
        **fields,
    )


class TaskEventRepositoryContract:
    async def test_events_get_ids_and_keep_every_field(self, repository):
        moved = await repository.add(
            1, 12, EventKind.MOVED, "you", T0, by=ADA, source="review", target="done"
        )
        edited = await repository.add(
            1, 12, EventKind.EDITED, "build", T0, field="description"
        )

        assert moved == TaskEvent(
            moved.id, 12, EventKind.MOVED, "you", T0, ADA, "review", "done"
        )
        assert edited == TaskEvent(
            edited.id, 12, EventKind.EDITED, "build", T0, field="description"
        )
        assert moved.id != edited.id
        assert (moved.project_id, moved.op, moved.real) == (1, None, True)
        assert await repository.of_task(12) == [moved, edited]
        assert await repository.of_task(99) == []

    async def test_a_task_s_events_come_oldest_first_even_in_the_same_instant(
        self, repository
    ):
        first = await repository.add(1, 12, EventKind.ARCHIVED, "work", T0)
        await repository.add(
            1, 7, EventKind.LANDING, "you", T0 - timedelta(hours=1), by=ADA
        )
        second = await repository.add(1, 12, EventKind.UNARCHIVED, "you", T0, by=ADA)

        assert await repository.of_task(12) == [first, second]

    async def test_several_events_are_added_at_once_in_order(self, repository):
        before = await repository.add(
            1, 7, EventKind.MOVED, "review", T0, source="review", target="security"
        )

        added = await repository.add_many(
            [
                TaskEvent("", 12, EventKind.ARCHIVED, "you", T0, ADA, project_id=1),
                TaskEvent("", 13, EventKind.ARCHIVED, "you", T0, ADA, project_id=1),
            ]
        )

        assert [(e.task_id, e.kind, e.by) for e in added] == [
            (12, EventKind.ARCHIVED, ADA),
            (13, EventKind.ARCHIVED, ADA),
        ]
        assert len({before.id, *(e.id for e in added)}) == 3
        assert await repository.of_tasks([7, 12, 13]) == [before, *added]
        assert await repository.add_many([]) == []

    async def test_the_events_of_some_tasks_only(self, repository):
        first = await repository.add(
            1, 12, EventKind.MOVED, "you", T0, by=ADA, source="ready", target="done"
        )
        await repository.add(1, 7, EventKind.ARCHIVED, "work", T0)
        last = await repository.add(
            1, 13, EventKind.UNARCHIVED, "you", T0 + timedelta(seconds=1), by=ADA
        )

        assert await repository.of_tasks([13, 12, 99]) == [first, last]
        assert await repository.of_tasks([]) == []

    async def test_a_deleted_task_s_events_go_with_it_and_ids_are_never_given_again(
        self, repository
    ):
        gone = await repository.add(1, 12, EventKind.DISCARDED, "you", T0, by=ADA)
        kept = await repository.add(
            1, 7, EventKind.MOVED, "review", T0, source="review", target="in_progress"
        )

        await repository.delete_task(12)
        await repository.delete_task(12)
        later = await repository.add(
            1, 12, EventKind.MOVED, "you", T0, source="ready", target="in_progress"
        )

        assert await repository.of_task(12) == [later]
        assert await repository.of_task(7) == [kept]
        assert later.id not in (gone.id, kept.id)

    # Events of a change (the stage-change protocol)

    async def test_an_event_of_a_change_is_written_once_and_unmarked_until_marked_real(
        self, repository
    ):
        op = new_op_id()
        [first] = await repository.add_many(
            [change(12, EventKind.MOVED, op, 3, source="ready", target="review")]
        )

        # A repeat of the same change at the same version keeps the event stored, whatever its time says now.
        [again] = await repository.add_many(
            [
                change(
                    12,
                    EventKind.MOVED,
                    op,
                    3,
                    source="ready",
                    target="security",
                    at=T0 + timedelta(minutes=1),
                )
            ]
        )

        assert again == first and again.target == "review"
        assert (first.op, first.task_version, first.real) == (op, 3, False)
        assert await repository.of_task(12) == [first]
        assert [e.real for e in await repository.of_task(12)] == [False]

        await repository.mark_real(12, [stage_op(op, 3)])
        await repository.mark_real(12, [stage_op(op, 3)])

        assert [e.real for e in await repository.of_task(12)] == [True]

    async def test_the_events_of_one_change_keep_their_places(self, repository):
        op = new_op_id()
        events = [
            change(12, EventKind.EDITED, op, 2, field="title", edit=1),
            change(12, EventKind.EDITED, op, 2, field="description", edit=1),
        ]

        first = await repository.add_many(events)
        again = await repository.add_many(events)

        assert again == first
        assert [e.field for e in await repository.of_task(12)] == [
            "title",
            "description",
        ]

    async def test_a_change_tried_at_two_versions_keeps_both_events(self, repository):
        op = new_op_id()
        [old] = await repository.add_many(
            [change(12, EventKind.MOVED, op, 3, target="review")]
        )
        [new] = await repository.add_many(
            [change(12, EventKind.MOVED, op, 4, target="review")]
        )

        assert old.id != new.id
        assert [e.task_version for e in await repository.of_op(12, op)] == [3, 4]
        assert await repository.of_op(12, new_op_id()) == []
        assert await repository.of_op(13, op) == []

    async def test_marking_real_marks_only_the_entries_named(self, repository):
        one, two = new_op_id(), new_op_id()
        await repository.add_many(
            [change(12, EventKind.MOVED, one, 1, target="review")]
        )
        await repository.add_many([change(12, EventKind.MOVED, two, 2, target="done")])
        await repository.add_many(
            [change(13, EventKind.MOVED, one, 1, target="review")]
        )

        await repository.mark_real(12, [stage_op(one, 1)])

        assert [
            (e.task_id, e.task_version, e.real)
            for e in await repository.of_tasks([12, 13])
        ] == [
            (12, 1, True),
            (12, 2, False),
            (13, 1, False),
        ]

    async def test_a_project_s_unsettled_events_are_listed_for_the_sweep(
        self, repository
    ):
        op = new_op_id()
        [mine] = await repository.add_many(
            [change(12, EventKind.MOVED, op, 1, target="review")]
        )
        await repository.add(1, 12, EventKind.LANDING, "you", T0)
        await repository.add_many(
            [dataclasses.replace(change(30, EventKind.MOVED, op, 1), project_id=2)]
        )

        assert await repository.unsettled(1) == [mine]
        await repository.mark_real(12, [stage_op(op, 1)])
        assert await repository.unsettled(1) == []
        assert [e.task_id for e in await repository.unsettled(2)] == [30]

    async def test_events_are_deleted_one_by_one(self, repository):
        op = new_op_id()
        [orphan] = await repository.add_many(
            [change(12, EventKind.MOVED, op, 1, target="review")]
        )
        kept = await repository.add(1, 12, EventKind.LANDING, "you", T0)

        await repository.delete(12, [orphan.id])
        await repository.delete(12, [orphan.id])

        assert await repository.of_task(12) == [kept]

    async def test_a_round_s_fields_are_kept_and_its_head_is_recorded_once(
        self, repository
    ):
        op = new_op_id()
        [sent] = await repository.add_many(
            [
                change(
                    12,
                    EventKind.MOVED,
                    op,
                    3,
                    source="review",
                    target="in_progress",
                    sent_back=True,
                    note_id=4,
                )
            ]
        )
        assert (sent.sent_back, sent.head, sent.note_id) == (True, None, 4)

        assert await repository.set_head(12, sent.id, "a" * 40) is True
        assert await repository.set_head(12, sent.id, "b" * 40) is False
        assert await repository.set_head(13, sent.id, "b" * 40) is False
        assert await repository.set_head(12, "gone", "b" * 40) is False
        await repository.mark_real(12, [stage_op(op, 3)])

        [stored] = await repository.of_task(12)
        assert (stored.sent_back, stored.head, stored.note_id, stored.real) == (
            True,
            "a" * 40,
            4,
            True,
        )
