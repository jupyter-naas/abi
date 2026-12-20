"""Generic tests every TaskNoteRepository adapter must pass. Subclass and provide a `repository` fixture."""

from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.board.domain.models import (
    CommentSide,
    LineComment,
    NoteKind,
    TaskNote,
)

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
NEW = LineComment(
    "src/a.py",
    CommentSide.NEW,
    12,
    14,
    "abc1234",
    "def f():\n    return 1\n",
    "Rename `f`.",
)
OLD = LineComment(
    "src/b.py",
    CommentSide.OLD,
    3,
    3,
    "abc1234",
    "x = 'it''s; fine'",
    "Why was this removed?\n\nSee **above**.",
)


class TaskNoteRepositoryContract:
    async def test_notes_get_ids_and_keep_every_field(self, repository):
        note = await repository.add(
            1,
            12,
            "review",
            NoteKind.NOTE,
            "## Findings\n- `login.py:12` leaks the token",
            T0,
        )

        assert note == TaskNote(
            note.id,
            12,
            "review",
            NoteKind.NOTE,
            "## Findings\n- `login.py:12` leaks the token",
            T0,
        )
        assert await repository.of_task(12) == [note]
        assert await repository.of_task(99) == []

    async def test_a_note_from_another_task_keeps_the_task_it_came_from(
        self, repository
    ):
        theirs = await repository.add(
            1,
            71,
            "review",
            NoteKind.NOTE,
            "The certificate covers api and www.",
            T0,
            from_task_id=70,
        )
        own = await repository.add(1, 71, "build", NoteKind.NOTE, "Done.", T0)

        assert (theirs.from_task_id, own.from_task_id) == (70, None)
        assert await repository.of_task(71) == [theirs, own]
        assert await repository.of_project(1) == [theirs, own]

    async def test_a_task_s_notes_come_oldest_first_even_written_in_the_same_instant(
        self, repository
    ):
        first = await repository.add(1, 12, "review", NoteKind.NOTE, "a", T0)
        second = await repository.add(
            1, 12, "security", NoteKind.APPROVAL, "Approved by Security", T0
        )
        other = await repository.add(
            1, 7, "you", NoteKind.NOTE, "c", T0 - timedelta(hours=1)
        )

        assert await repository.of_task(12) == [first, second]
        assert await repository.of_project(1) == [first, second, other]

    async def test_a_deleted_task_s_notes_go_with_it(self, repository):
        await repository.add(1, 12, "review", NoteKind.NOTE, "a", T0)
        kept = await repository.add(1, 7, "you", NoteKind.NOTE, "b", T0)

        await repository.delete_task(12)
        await repository.delete_task(12)

        assert (await repository.of_task(12), await repository.of_project(1)) == (
            [],
            [kept],
        )

    async def test_a_note_keeps_its_comments_in_order_with_every_field(
        self, repository
    ):
        note = await repository.add(
            1, 12, "review", NoteKind.NOTE, "", T0, comments=[OLD, NEW]
        )
        plain = await repository.add(
            1, 12, "review", NoteKind.NOTE, "No comments here.", T0
        )

        assert note.comments == (OLD, NEW)
        assert plain.comments == ()
        assert await repository.of_task(12) == [note, plain]
        assert (await repository.of_task(12))[0].comments == (OLD, NEW)

    async def test_comments_stay_with_their_own_note_whatever_the_task(
        self, repository
    ):
        first = await repository.add(
            1, 12, "review", NoteKind.NOTE, "a", T0, comments=[NEW]
        )
        other = await repository.add(
            1, 7, "you", NoteKind.NOTE, "b", T0, comments=[OLD, OLD]
        )
        last = await repository.add(1, 12, "review", NoteKind.NOTE, "c", T0)

        assert [n.comments for n in await repository.of_task(12)] == [(NEW,), ()]
        assert [n.comments for n in await repository.of_task(7)] == [(OLD, OLD)]
        assert await repository.of_project(1) == [first, other, last]

    async def test_a_deleted_task_takes_its_comments_with_it(self, repository):
        await repository.add(1, 12, "review", NoteKind.NOTE, "a", T0, comments=[NEW])
        kept = await repository.add(1, 7, "you", NoteKind.NOTE, "b", T0, comments=[OLD])

        await repository.delete_task(12)
        later = await repository.add(1, 12, "review", NoteKind.NOTE, "again", T0)

        assert await repository.of_project(1) == [kept, later]
        assert later.comments == ()

    async def test_a_note_keeps_the_person_who_wrote_it(self, repository):
        theirs = await repository.add(
            1,
            12,
            "you",
            NoteKind.NOTE,
            "Looks good.",
            T0,
            comments=[NEW],
            by=Actor("user:3", "Ada"),
        )
        agent = await repository.add(1, 12, "review", NoteKind.NOTE, "Fix it.", T0)

        assert (theirs.by, agent.by) == (Actor("user:3", "Ada"), None)
        assert await repository.of_task(12) == [theirs, agent]
        assert (await repository.of_project(1))[0].by == Actor("user:3", "Ada")

    async def test_a_project_s_notes_are_listed_without_the_others(self, repository):
        mine = await repository.add(
            1, 12, "review", NoteKind.NOTE, "a", T0, comments=[NEW]
        )
        theirs = await repository.add(2, 30, "review", NoteKind.NOTE, "b", T0)

        assert (await repository.of_project(1), await repository.of_project(2)) == (
            [mine],
            [theirs],
        )
        assert await repository.of_project(3) == []

    async def test_a_note_written_with_a_key_is_found_by_it_in_its_task_only(
        self, repository
    ):
        keyed = await repository.add(
            1,
            12,
            "you",
            NoteKind.NOTE,
            "Fix it",
            T0,
            comments=[NEW],
            by=Actor("user:3", "Ada"),
            key="send-back-1",
        )
        await repository.add(1, 12, "you", NoteKind.NOTE, "other", T0)

        found = await repository.of_key(12, "send-back-1")
        assert found == keyed
        assert found is not None and found.key == "send-back-1"
        assert found.comments == (NEW,)
        assert await repository.of_key(12, "send-back-2") is None
        assert await repository.of_key(13, "send-back-1") is None
        assert [n.key for n in await repository.of_task(12)] == ["send-back-1", None]
