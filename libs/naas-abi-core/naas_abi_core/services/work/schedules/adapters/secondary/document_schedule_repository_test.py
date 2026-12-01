"""The schedule repository on the document service (SQLite and PostgreSQL) and object storage: the contract, the
documents and objects it writes, a change of project stopped between its writes, and the sweep rule."""

import dataclasses
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest

from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from naas_abi_core.services.work.board.domain.models import FileUpload
from naas_abi_core.services.work.schedules.adapters.contracts.schedule_repository_contract import (
    PDF,
    PNG,
    ScheduleRepositoryContract,
    draft,
)
from naas_abi_core.services.work.schedules.adapters.secondary.document_schedule_repository import (
    LEASE,
    SCHEDULES,
    DocumentScheduleRepository,
    object_prefix,
)
from naas_abi_core.services.work.schedules.domain.models import ScheduleChanged
from naas_abi_core.services.work.store.documents import WorkStore

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class Projects:
    """The workspace's projects."""

    def __init__(self, *ids: int) -> None:
        self.project_ids = list(ids)

    async def ids(self) -> list[int]:
        return list(self.project_ids)

    async def exists(self, project_id: int) -> bool:
        return project_id in self.project_ids

    async def is_git(self, project_id: int) -> bool:
        return True


class TestDocumentScheduleRepository(ScheduleRepositoryContract):
    @pytest.fixture
    def repository(self, work_store, object_storage):
        return DocumentScheduleRepository(work_store, object_storage, Projects(1, 3))


class Stopped(Exception):
    """The process stopped between two writes."""


class StopsAfter:
    """The document service of a process that stops after `writes` writes."""

    def __init__(self, documents, writes: int) -> None:
        self._documents = documents
        self._left = writes

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, *args, **kwargs):
        return self._write(self._documents.put, *args, **kwargs)

    def delete(self, *args, **kwargs):
        return self._write(self._documents.delete, *args, **kwargs)

    def _write(self, write, *args, **kwargs):
        if self._left == 0:
            raise Stopped()
        self._left -= 1
        return write(*args, **kwargs)


@pytest.fixture
def clock():
    return [T0]


@pytest.fixture
def repository(work_store, object_storage, clock):
    return DocumentScheduleRepository(
        work_store, object_storage, Projects(1, 3), lambda: clock[0]
    )


def stopping(work_store, object_storage, writes: int) -> DocumentScheduleRepository:
    return DocumentScheduleRepository(
        WorkStore(cast(DocumentService, StopsAfter(work_store.documents, writes))),
        object_storage,
        Projects(1, 3),
    )


def documents(work_store) -> list[tuple[str, int]]:
    """Each schedule document's id and number."""
    return sorted(
        (d.id, d.data["number"])
        for d in work_store.documents.iterate(SCHEDULES.name, where=())
    )


def objects(object_storage) -> list[str]:
    try:
        return sorted(object_storage.list_objects_recursive("work/schedules"))
    except Exceptions.ObjectNotFound:
        return []


async def test_a_schedule_is_one_document_in_its_project_and_its_bytes_are_objects(
    repository, work_store, object_storage
):
    added = await repository.add(draft(owner_id="user:3"), [PDF])
    [pdf] = added.files

    stored = work_store.documents.get(SCHEDULES.name, f"1:{added.id}")
    assert (stored.data["_partition"], stored.data["project"]) == ("project:1", 1)
    assert (
        stored.data["number"],
        stored.data["file_ids"],
        stored.data["owner_id"],
    ) == (
        added.id,
        [pdf.id],
        "user:3",
    )
    assert object_storage.get_object(object_prefix(added.id), str(pdf.id)) == PDF.data


async def test_a_schedule_whose_bytes_fail_is_not_made_and_leaves_no_bytes(
    work_store, object_storage
):
    # The two counters (schedule, file) and the bytes go; the schedule's document does not.
    repository = stopping(work_store, object_storage, 2)

    with pytest.raises(Stopped):
        await repository.add(draft(), [PDF])

    assert documents(work_store) == []
    assert objects(object_storage) == []


async def test_only_the_schedules_of_the_workspace_s_projects_are_listed(
    work_store, object_storage, repository
):
    mine = await repository.add(draft())
    theirs = await repository.add(
        dataclasses.replace(
            draft(), template=dataclasses.replace(draft().template, project_id=9)
        )
    )

    assert [s.id for s in await repository.schedules()] == [mine.id]
    assert await repository.ids() == [mine.id]
    # Read by id, a schedule is found in any project: the caller checks its access.
    assert await repository.schedule(theirs.id) == theirs


async def test_a_change_of_project_creates_then_deletes_with_the_same_id(
    repository, work_store
):
    added = await repository.add(draft(), [PDF])

    moved = await repository.save(
        dataclasses.replace(
            added, template=dataclasses.replace(added.template, project_id=3)
        )
    )

    assert documents(work_store) == [(f"3:{added.id}", added.id)]
    stored = work_store.documents.get(SCHEDULES.name, f"3:{added.id}")
    assert stored.data["_partition"] == "project:3"
    assert moved.files == added.files
    assert await repository.read_file(added.files[0].id) == PDF.data


async def test_a_change_of_project_stopped_after_its_create_leaves_the_schedule_where_it_was(
    repository, work_store, object_storage, clock
):
    added = await repository.add(draft())
    moving = dataclasses.replace(
        added, template=dataclasses.replace(added.template, project_id=3), paused=True
    )

    with pytest.raises(Stopped):
        await stopping(work_store, object_storage, 1).save(moving)

    assert len(documents(work_store)) == 2
    found = await repository.schedule(added.id)
    assert (found.template.project_id, found.paused, found.version) == (
        1,
        False,
        added.version,
    )
    assert [s.id for s in await repository.schedules()] == [added.id]
    # A repeat of the move completes it.
    moved = await repository.save(moving)
    assert documents(work_store) == [(f"3:{added.id}", added.id)]
    assert (moved.template.project_id, moved.paused) == (3, True)


async def test_the_sweep_deletes_the_copy_a_stopped_move_left_once_its_lease_is_over(
    repository, work_store, object_storage, clock
):
    added = await repository.add(draft())
    with pytest.raises(Stopped):
        await stopping(work_store, object_storage, 1).save(
            dataclasses.replace(
                added, template=dataclasses.replace(added.template, project_id=3)
            )
        )

    assert await repository.sweep() == 0
    clock[0] = datetime.now(UTC) + LEASE + timedelta(seconds=1)
    assert await repository.sweep() == 1

    assert documents(work_store) == [(f"1:{added.id}", added.id)]
    assert await repository.schedule(added.id) == added


async def test_a_move_after_a_stopped_one_to_a_third_project_leaves_one_document(
    repository, work_store, object_storage
):
    added = await repository.add(draft())
    with pytest.raises(Stopped):
        await stopping(work_store, object_storage, 1).save(
            dataclasses.replace(
                added, template=dataclasses.replace(added.template, project_id=3)
            )
        )

    moved = await repository.save(
        dataclasses.replace(
            added, template=dataclasses.replace(added.template, project_id=5)
        )
    )

    assert documents(work_store) == [(f"5:{added.id}", added.id)]
    assert await repository.schedule(added.id) == moved


async def test_a_move_whose_schedule_changed_meanwhile_is_refused_and_leaves_no_copy(
    repository, work_store
):
    read = await repository.add(draft())
    await repository.save(dataclasses.replace(read, paused=True))

    with pytest.raises(ScheduleChanged):
        await repository.save(
            dataclasses.replace(
                read, template=dataclasses.replace(read.template, project_id=3)
            )
        )

    assert documents(work_store) == [(f"1:{read.id}", read.id)]
    assert (await repository.schedule(read.id)).paused


async def test_a_delete_removes_the_schedule_then_its_bytes(
    repository, work_store, object_storage
):
    gone = await repository.add(draft(), [PDF, PNG])
    kept = await repository.add(draft(), [PNG])

    await repository.delete(gone.id)

    assert documents(work_store) == [(f"1:{kept.id}", kept.id)]
    assert objects(object_storage) == [f"work/schedules/{kept.id}/{kept.files[0].id}"]


async def test_the_sweep_deletes_bytes_no_schedule_names_once_its_lease_is_over(
    repository, object_storage, clock
):
    kept = await repository.add(draft(), [PDF])
    object_storage.put_object(object_prefix(kept.id), "999", b"left by a stop")
    object_storage.put_object(object_prefix(4040), "998", b"of a schedule that is gone")

    assert await repository.sweep() == 0
    clock[0] = datetime.now(UTC) + LEASE + timedelta(seconds=1)
    assert await repository.sweep() == 2

    assert objects(object_storage) == [f"work/schedules/{kept.id}/{kept.files[0].id}"]
    assert await repository.read_file(kept.files[0].id) == PDF.data


async def test_files_added_meanwhile_by_another_process_are_kept(
    repository, work_store, object_storage
):
    added = await repository.add(draft())
    other = DocumentScheduleRepository(work_store, object_storage, Projects(1, 3))

    await other.add_files(added.id, [PDF], T0)
    await repository.add_files(added.id, [FileUpload("b.txt", "text/plain", b"b")], T0)

    assert [f.name for f in (await repository.schedule(added.id)).files] == [
        "spec.pdf",
        "b.txt",
    ]


class DeletesDuringAMove:
    """The document service, where another process deletes `gone` right after the document `after` is written."""

    def __init__(self, documents, after: str, gone: str) -> None:
        self._documents = documents
        self._after = after
        self._gone = gone

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, collection, document_id, *args, **kwargs):
        written = self._documents.put(collection, document_id, *args, **kwargs)
        if document_id == self._after:
            self._documents.delete(collection, self._gone)
        return written


async def test_a_schedule_deleted_while_it_moves_stays_deleted(
    repository, work_store, object_storage
):
    added = await repository.add(draft())
    moving = DocumentScheduleRepository(
        WorkStore(
            cast(
                DocumentService,
                DeletesDuringAMove(
                    work_store.documents, f"3:{added.id}", f"1:{added.id}"
                ),
            )
        ),
        object_storage,
        Projects(1, 3),
    )

    with pytest.raises(LookupError):
        await moving.save(
            dataclasses.replace(
                added, template=dataclasses.replace(added.template, project_id=3)
            )
        )

    assert documents(work_store) == []
    assert await repository.schedule(added.id) is None
