"""Files and uploads on the document service (SQLite and PostgreSQL) and the file-system object storage: the contracts,
where the bytes go, a commit stopped half way and repeated, and the sweep rule."""

from datetime import UTC, datetime, timedelta
from typing import cast

import pytest

from naas_abi_core.services.document.DocumentPort import Delete as PortDelete
from naas_abi_core.services.document.DocumentPort import Put as PortPut
from naas_abi_core.services.document.DocumentPort import VersionConflict
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.work.board.adapters.contracts.task_file_repository_contract import (
    PDF,
    PNG,
    REPORT,
    SHOT,
    T0,
    TaskFileRepositoryContract,
    UploadStagingContract,
    staged,
    upload,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_file_repository import (
    FILES,
    LEASE,
    UPLOADS,
    DocumentTaskFileRepository,
    file_prefix,
    upload_prefix,
)
from naas_abi_core.services.work.board.domain.models import FileUpload, InvalidTask
from naas_abi_core.services.work.store.documents import WorkStore

pytestmark = pytest.mark.anyio


class TestDocumentTaskFileRepository(TaskFileRepositoryContract, UploadStagingContract):
    @pytest.fixture
    def repository(self, work_store, object_storage):
        return DocumentTaskFileRepository(work_store, object_storage)


class Stopped(Exception):
    """The process stopped."""


class StopsAfter:
    """The document service of a process that stops after `writes` writes. A batch is all or none: the process stops
    before it when no write is left; else it commits, and the process stops before its reply when it took the last
    writes."""

    def __init__(self, documents, writes: int) -> None:
        self._documents = documents
        self._left = writes

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, *args, **kwargs):
        return self._write(self._documents.put, *args, **kwargs)

    def delete(self, *args, **kwargs):
        return self._write(self._documents.delete, *args, **kwargs)

    def batch(self, partition, operations, **kwargs):
        if self._left == 0:
            raise Stopped()
        documents = self._documents.batch(partition, operations, **kwargs)
        if self._left < len(operations):
            self._left = 0
            raise Stopped()
        self._left -= len(operations)
        return documents

    def _write(self, write, *args, **kwargs):
        if self._left == 0:
            raise Stopped()
        self._left -= 1
        return write(*args, **kwargs)


async def test_bytes_go_to_object_storage_and_metadata_to_the_task_s_project(
    work_store, object_storage
):
    repository = DocumentTaskFileRepository(work_store, object_storage)

    [pdf] = await repository.add(7, 12, [PDF], T0, "you")

    stored = work_store.documents.get(FILES.name, str(pdf.id))
    assert stored.data["_partition"] == "project:7"
    assert object_storage.get_object(file_prefix(7), str(pdf.id)) == PDF.data
    assert "data" not in stored.data


async def test_a_deleted_file_goes_metadata_and_bytes(work_store, object_storage):
    repository = DocumentTaskFileRepository(work_store, object_storage)
    [pdf] = await repository.add(7, 12, [PDF], T0, "you")

    await repository.delete(pdf.id)

    assert await work_store.all(FILES) == []
    assert object_storage.list_objects(file_prefix(7)) == []


@pytest.mark.parametrize("writes", range(4))
async def test_a_commit_stopped_half_way_is_repeated_to_the_same_files(
    work_store, object_storage, writes
):
    repository = DocumentTaskFileRepository(work_store, object_storage)
    await repository.stage(upload())
    await repository.write_chunk("u1", 0, 0, REPORT, T0)
    await repository.write_chunk("u1", 1, 0, SHOT, T0)
    names = ["report.html", "shot.png"]
    stopping = DocumentTaskFileRepository(
        WorkStore(StopsAfter(work_store.documents, writes)), object_storage
    )

    with pytest.raises(Stopped):
        await stopping.commit("u1", 12, names, [], T0, "build")
    report, shot = await repository.commit(
        "u1", 12, names, [], T0 + timedelta(minutes=1), "build"
    )

    assert await repository.of_task(12) == [report, shot]
    assert (await repository.read(report.id), await repository.read(shot.id)) == (
        REPORT,
        SHOT,
    )
    assert (await repository.upload("u1"), await work_store.all(UPLOADS)) == (None, [])


async def test_the_sweep_drops_idle_uploads_orphan_bytes_and_orphan_parts(
    work_store, object_storage
):
    later = [datetime.now(UTC)]
    repository = DocumentTaskFileRepository(
        work_store, object_storage, lambda: later[0]
    )
    [kept] = await repository.add(1, 12, [PNG], T0, "you")
    object_storage.put_object(file_prefix(1), "999", b"bytes a stopped add left")
    await repository.stage(upload("idle", at=T0))
    await repository.write_chunk("idle", 0, 0, REPORT[:10], T0)
    await repository.stage(upload("busy", at=T0 + timedelta(days=1)))
    await repository.write_chunk("busy", 0, 0, REPORT[:10], T0 + timedelta(days=1))
    object_storage.put_object(
        upload_prefix(1, "busy"), "0-10-lost", b"a chunk whose CAS lost"
    )

    assert (
        await repository.sweep(1, T0 + timedelta(hours=1)) == 1
    )  # the idle upload; the rest is within the lease
    later[0] += LEASE * 2
    assert await repository.sweep(1) == 2

    assert (await repository.of_task(12), await repository.read(kept.id)) == (
        [kept],
        PNG.data,
    )
    assert [u.id for u in await repository.idle_uploads(1)] == ["busy"]
    assert await repository.read_staged("busy", 0, 0, 10) == REPORT[:10]
    assert object_storage.list_objects(file_prefix(1)) == [
        f"{file_prefix(1)}/{kept.id}"
    ]


class StopsAt:
    """The document service of a process that stops at its first write to `collection` (a put or a delete), or
    before a batch that holds one."""

    def __init__(self, documents, collection: str, write: str = "put") -> None:
        self._documents = documents
        self._collection = collection
        self._write = write

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, collection, *args, **kwargs):
        if collection == self._collection and self._write == "put":
            raise Stopped()
        return self._documents.put(collection, *args, **kwargs)

    def delete(self, collection, *args, **kwargs):
        if collection == self._collection and self._write == "delete":
            raise Stopped()
        return self._documents.delete(collection, *args, **kwargs)

    def batch(self, partition, operations, **kwargs):
        kind = PortPut if self._write == "put" else PortDelete
        if any(
            isinstance(o, kind) and o.collection == self._collection for o in operations
        ):
            raise Stopped()
        return self._documents.batch(partition, operations, **kwargs)


def at(
    work_store, object_storage, collection: str, write: str = "put", clock=None
) -> DocumentTaskFileRepository:
    documents = cast(DocumentService, StopsAt(work_store.documents, collection, write))
    return DocumentTaskFileRepository(
        WorkStore(documents), object_storage, *([clock] if clock else [])
    )


async def test_a_repeat_of_a_commit_stopped_before_the_upload_went_keeps_what_it_attached(
    work_store, object_storage
):
    repository = DocumentTaskFileRepository(work_store, object_storage)
    [old] = await repository.add(
        1, 12, [FileUpload("report.html", "text/html", b"old")], T0, "build"
    )
    await repository.stage(upload(files=[staged(REPORT, "report.html")]))
    await repository.write_chunk("u1", 0, 0, REPORT, T0)

    with pytest.raises(Stopped):
        # Its metadata is written and the file it replaces forgotten; the upload is still there.
        await at(work_store, object_storage, UPLOADS.name, "delete").commit(
            "u1", 12, ["report.html"], [old.id], T0, "build"
        )
    [attached] = await repository.of_task(12)
    # The repeat sees its own file under the same name and signer, and names it as the one to replace.
    [again] = await repository.commit(
        "u1", 12, ["report.html"], [attached.id], T0 + timedelta(minutes=1), "build"
    )

    assert again == attached
    assert await repository.of_task(12) == [attached]
    assert (await repository.read(attached.id), await repository.read(old.id)) == (
        REPORT,
        None,
    )
    assert await repository.upload("u1") is None


class PlanRefused:
    """A document service where every write of an upload's commit plan loses its CAS."""

    def __init__(self, documents) -> None:
        self._documents = documents

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, collection, document_id, data, if_version=None):
        if collection == UPLOADS.name and data.get("commit") is not None:
            raise VersionConflict(document_id)
        return self._documents.put(collection, document_id, data, if_version=if_version)

    def batch(self, partition, operations, **kwargs):
        for index, o in enumerate(operations):
            if (
                isinstance(o, PortPut)
                and o.collection == UPLOADS.name
                and o.data.get("commit") is not None
            ):
                raise VersionConflict(o.id, index=index)
        return self._documents.batch(partition, operations, **kwargs)


async def test_a_commit_whose_plan_keeps_changing_says_so_and_attaches_nothing(
    work_store, object_storage
):
    repository = DocumentTaskFileRepository(work_store, object_storage)
    await repository.stage(upload())
    refused = DocumentTaskFileRepository(
        WorkStore(cast(DocumentService, PlanRefused(work_store.documents))),
        object_storage,
    )

    with pytest.raises(InvalidTask, match="kept changing"):
        await refused.commit("u1", 12, ["report.html", "shot.png"], [], T0, "build")

    assert (await repository.of_task(12), (await repository.upload("u1")).id) == (
        [],
        "u1",
    )


async def test_the_sweep_keeps_the_bytes_of_a_commit_under_way(
    work_store, object_storage
):
    later = [datetime.now(UTC) + LEASE * 2]
    repository = DocumentTaskFileRepository(
        work_store, object_storage, lambda: later[0]
    )
    await repository.stage(upload())
    await repository.write_chunk("u1", 0, 0, REPORT, T0)
    await repository.write_chunk("u1", 1, 0, SHOT, T0)
    with pytest.raises(Stopped):
        # Its bytes are written; its metadata is not.
        await at(work_store, object_storage, FILES.name).commit(
            "u1", 12, ["report.html", "shot.png"], [], T0, "build"
        )
    planned = (await work_store.get(UPLOADS, "u1")).data["commit"]["ids"]

    assert await repository.sweep(1) == 0
    assert sorted(object_storage.list_objects(file_prefix(1))) == sorted(
        f"{file_prefix(1)}/{i}" for i in planned
    )
    report, shot = await repository.commit(
        "u1", 12, ["report.html", "shot.png"], [], T0, "build"
    )
    assert [report.id, shot.id] == planned
    assert (await repository.read(report.id, 6, 3), await repository.read(shot.id)) == (
        bytes([0, 1, 2]),
        SHOT,
    )
