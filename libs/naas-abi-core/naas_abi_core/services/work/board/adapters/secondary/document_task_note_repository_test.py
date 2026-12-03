"""The notes on the document service (SQLite and PostgreSQL): the contract, and a note's comments in documents of their
own once the note would pass the document port's 2 MB."""

from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.adapters.contracts.task_note_repository_contract import (
    TaskNoteRepositoryContract,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_note_repository import (
    COMMENTS,
    NOTE_BYTES,
    NOTES,
    DocumentTaskNoteRepository,
    size,
)
from naas_abi_core.services.work.board.domain.comments import (
    MAX_BODY,
    MAX_COMMENTS,
    MAX_TEXT,
)
from naas_abi_core.services.work.board.domain.models import (
    CommentSide,
    LineComment,
    NoteKind,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
TWO_MB = 2 * 1024 * 1024


class TestDocumentTaskNoteRepository(TaskNoteRepositoryContract):
    @pytest.fixture
    def repository(self, work_store):
        return DocumentTaskNoteRepository(work_store)


def comment(n: int, chars: int) -> LineComment:
    """A comment as large as the board takes: its quoted lines and its body of `chars` characters, two bytes each."""
    return LineComment(
        f"src/{n}.py", CommentSide.NEW, 1, 500, "abc1234", "é" * chars, "è" * chars
    )


async def test_the_largest_note_keeps_its_comments_apart_and_reads_whole(work_store):
    repository = DocumentTaskNoteRepository(work_store)
    comments = [comment(n, min(MAX_TEXT, MAX_BODY)) for n in range(MAX_COMMENTS)]

    note = await repository.add(
        1, 12, "review", NoteKind.NOTE, "Findings", T0, comments=comments
    )

    stored = await work_store.all(NOTES)
    apart = await work_store.all(COMMENTS)
    assert len(stored) == 1 and stored[0].data["comments_apart"] == MAX_COMMENTS
    assert len(apart) == MAX_COMMENTS
    assert max(size(c.data) for c in [*stored, *apart]) < TWO_MB
    assert await repository.of_task(12) == [note]
    assert (await repository.of_task(12))[0].comments == tuple(comments)
    assert await repository.of_project(1) == [note]


async def test_a_note_below_the_limit_keeps_its_comments_in_one_document(work_store):
    repository = DocumentTaskNoteRepository(work_store)
    comments = [comment(n, 1_000) for n in range(MAX_COMMENTS)]  # about 400 KB in all

    note = await repository.add(
        1, 12, "review", NoteKind.NOTE, "", T0, comments=comments
    )

    [stored] = await work_store.all(NOTES)
    assert (stored.data["comments_apart"], len(stored.data["comments"])) == (
        0,
        MAX_COMMENTS,
    )
    assert size(stored.data) < NOTE_BYTES
    assert await work_store.all(COMMENTS) == []
    assert (await repository.of_task(12))[0] == note


async def test_the_limit_is_on_the_size_of_the_note(work_store):
    repository = DocumentTaskNoteRepository(work_store, note_bytes=10_000)
    small = await repository.add(
        1, 12, "review", NoteKind.NOTE, "", T0, comments=[comment(1, 100)]
    )
    large = await repository.add(
        1,
        12,
        "review",
        NoteKind.NOTE,
        "",
        T0,
        comments=[comment(2, 3_000), comment(3, 3_000)],
    )

    assert [
        len(await work_store.all(COMMENTS, [("note", "eq", f"1:{n.id}")]))
        for n in (small, large)
    ] == [0, 2]
    assert await repository.of_task(12) == [small, large]


async def test_a_deleted_task_s_notes_go_with_the_comments_kept_apart(work_store):
    repository = DocumentTaskNoteRepository(work_store, note_bytes=10_000)
    await repository.add(
        1,
        12,
        "review",
        NoteKind.NOTE,
        "",
        T0,
        comments=[comment(1, 3_000), comment(2, 3_000)],
    )
    kept = await repository.add(
        1,
        7,
        "review",
        NoteKind.NOTE,
        "",
        T0,
        comments=[comment(3, 3_000), comment(4, 3_000)],
    )

    await repository.delete_task(12)

    assert await repository.of_project(1) == [kept]
    assert {c.data["task"] for c in await work_store.all(COMMENTS)} == {7}
