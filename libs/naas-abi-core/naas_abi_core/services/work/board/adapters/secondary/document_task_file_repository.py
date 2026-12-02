"""The files attached to tasks: their bytes in ABI's object storage, their metadata in the work service's documents.

- **Bytes first, then metadata.** A file's bytes go to the object `work/files/<project>/<file id>` (a fixed key), then
  its metadata document `task_files/<file id>`, in the task's project partition. Deleting a file deletes its metadata,
  then its bytes. File ids come from the platform's counter `files`.
- **An upload is one document,** `task_uploads/<upload id>`: its files and how much of each was received. Each chunk is
  an object part `work/uploads/<project>/<upload id>/<file>-<offset>-<nonce>`, written first; the upload then names it
  by CAS. A part no upload names is left by a chunk whose CAS lost.
- **A commit** first records in the upload the file ids and the time it gives its files (by CAS, once), then writes
  each file's bytes and metadata under those ids (create-only, so a repeat finds them), then forgets the files it
  replaces, and deletes the upload last, then its parts. A commit stopped half way can be repeated.
- **The sweep rule** (`sweep`): bytes no metadata names, parts no upload names, and uploads idle for `UPLOAD_IDLE` are
  deleted, once older than `LEASE`.

Limits (the board's): 25 MB a file, 100 MB a task, 512 KiB a chunk.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from naas_abi_core.services.document.DocumentPort import (
    FieldSpec,
    Value,
    VersionConflict,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    FileUpload,
    InvalidTask,
    StagedFile,
    TaskFile,
    Upload,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Delete,
    Partition,
    Put,
    Stored,
    WorkStore,
    Write,
)

FILES = Collection(
    "task_files",
    "project",
    (FieldSpec(name="task", type="int", indexed=True),),
)
UPLOADS = Collection(
    "task_uploads",
    "project",
    (
        FieldSpec(name="agent", type="string", indexed=True),
        FieldSpec(name="touched_at", type="datetime", indexed=True),
    ),
)
COUNTER = "files"
LEASE = timedelta(seconds=60)
CAS_ATTEMPTS = 10
READ_STEP = 1024 * 1024  # bytes skipped at a time on a stream that doesn't seek


def file_prefix(project_id: int) -> str:
    return f"work/files/{project_id}"


def upload_prefix(project_id: int, upload_id: str) -> str:
    return f"work/uploads/{project_id}/{upload_id}"


def file_data(file: TaskFile) -> dict[str, Value]:
    return {
        "task": file.task_id,
        "number": file.id,
        "name": file.name,
        "content_type": file.content_type,
        "size": file.size,
        "sha256": file.sha256,
        "added_at": file.added_at,
        "added_by": file.added_by,
    }


def file_of(stored: Stored) -> TaskFile:
    data = stored.data
    return TaskFile(
        data["number"],
        data["task"],
        data["name"],
        data["content_type"],
        data["size"],
        data["sha256"],
        data["added_at"],
        data["added_by"],
    )


def upload_of(stored: Stored) -> Upload:
    data = stored.data
    files = tuple(
        StagedFile(f["name"], f["content_type"], f["size"], f["sha256"], f["received"])
        for f in data["files"]
    )
    return Upload(
        stored.id,
        data["task"],
        AgentLink(data["agent"]),
        files,
        data["touched_at"],
        data["project"],
    )


class DocumentTaskFileRepository:
    """TaskFileRepository on the work service's documents and an object storage service (see the module's docstring)."""

    def __init__(
        self,
        store: WorkStore,
        objects: ObjectStorageService,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._objects = objects
        self._clock = clock

    # Files

    async def add(
        self,
        project_id: int,
        task_id: int,
        uploads: Sequence[FileUpload],
        now: datetime,
        by: str,
    ) -> list[TaskFile]:
        files = [
            TaskFile(
                await self._store.next_number(Partition.platform(), COUNTER),
                task_id,
                upload.name,
                upload.content_type,
                upload.size,
                upload.sha256,
                now,
                by,
            )
            for upload in uploads
        ]
        try:
            for file, upload in zip(files, uploads, strict=True):
                await self._put_object(
                    file_prefix(project_id), str(file.id), upload.data
                )
            await self._store.write(
                [
                    Put(
                        FILES,
                        str(f.id),
                        Partition.project(project_id),
                        file_data(f),
                        if_version=0,
                    )
                    for f in files
                ]
            )
        except BaseException:
            # None of them: what was written goes, metadata first.
            await asyncio.shield(self._forget(project_id, [f.id for f in files]))
            raise
        return files

    async def of_task(self, task_id: int) -> list[TaskFile]:
        found = await self._store.all(FILES, [("task", "eq", task_id)])
        return [
            file_of(stored)
            for stored in sorted(found, key=lambda stored: stored.data["number"])
        ]

    async def of_project(self, project_id: int) -> list[TaskFile]:
        found = await self._store.all(FILES, [("project", "eq", project_id)])
        return [
            file_of(stored)
            for stored in sorted(found, key=lambda stored: stored.data["number"])
        ]

    async def get(self, file_id: int) -> TaskFile | None:
        stored = await self._store.get(FILES, str(file_id))
        return file_of(stored) if stored is not None else None

    async def read(
        self, file_id: int, offset: int = 0, size: int | None = None
    ) -> bytes | None:
        stored = await self._store.get(FILES, str(file_id))
        if stored is None:
            return None
        return await self._read_range(
            file_prefix(stored.data["project"]), str(file_id), offset, size
        )

    async def delete(self, file_id: int) -> None:
        stored = await self._store.get(FILES, str(file_id))
        if stored is not None:
            await self._forget(stored.data["project"], [file_id])

    async def delete_task(self, task_id: int) -> None:
        for stored in await self._store.all(FILES, [("task", "eq", task_id)]):
            await self._forget(stored.data["project"], [stored.data["number"]])

    # Agents' uploads

    async def stage(self, upload: Upload) -> None:
        data: dict[str, Value] = {
            "task": upload.task_id,
            "agent": upload.agent.session_id,
            "files": [
                {
                    "name": f.name,
                    "content_type": f.content_type,
                    "size": f.size,
                    "sha256": f.sha256,
                    "received": f.received,
                    "parts": [],
                }
                for f in upload.files
            ],
            "touched_at": upload.touched_at,
            "commit": None,
        }
        await self._store.put(
            UPLOADS, upload.id, Partition.project(upload.project_id), data, if_version=0
        )

    async def upload(self, upload_id: str) -> Upload | None:
        stored = await self._store.get(UPLOADS, upload_id)
        return upload_of(stored) if stored is not None else None

    async def uploads(self, agent: AgentLink) -> list[Upload]:
        found = await self._store.all(UPLOADS, [("agent", "eq", agent.session_id)])
        return [upload_of(stored) for stored in sorted(found, key=_started)]

    async def idle_uploads(
        self, project_id: int, since: datetime | None = None
    ) -> list[Upload]:
        where: list[Any] = [("project", "eq", project_id)]
        if since is not None:
            where.append(("touched_at", "lt", since))
        found = await self._store.all(UPLOADS, where)
        return [upload_of(stored) for stored in sorted(found, key=_started)]

    async def write_chunk(
        self, upload_id: str, index: int, offset: int, data: bytes, now: datetime
    ) -> bool:
        stored = await self._store.get(UPLOADS, upload_id)
        if stored is None or not 0 <= index < len(stored.data["files"]):
            return False
        file = stored.data["files"][index]
        if (
            file["received"] != offset
            or offset + len(data) > file["size"]
            or stored.data["commit"] is not None
        ):
            return False
        project_id = stored.data["project"]
        key = f"{index}-{offset}-{uuid4().hex[:12]}"
        await self._put_object(upload_prefix(project_id, upload_id), key, data)
        files: list[Value] = [dict(f) for f in stored.data["files"]]
        files[index] = {
            **file,
            "received": offset + len(data),
            "parts": [*file["parts"], [offset, len(data), key]],
        }
        try:
            await self._store.put(
                UPLOADS,
                upload_id,
                Partition.project(project_id),
                {**_own(stored.data), "files": files, "touched_at": now},
                if_version=stored.version,
            )
        except VersionConflict:
            # Another chunk came in between: this one is out of order. Its part is named by no upload.
            await self._delete_object(upload_prefix(project_id, upload_id), key)
            return False
        return True

    async def read_staged(
        self, upload_id: str, index: int, offset: int, size: int
    ) -> bytes | None:
        stored = await self._store.get(UPLOADS, upload_id)
        if stored is None or not 0 <= index < len(stored.data["files"]):
            return None
        file = stored.data["files"][index]
        end = min(offset + size, file["received"])
        if offset >= end:
            return b""
        prefix = upload_prefix(stored.data["project"], upload_id)
        out = bytearray()
        for start, length, key in file["parts"]:
            if start + length <= offset or start >= end:
                continue
            part = await self._get_object(prefix, key)
            if part is None:
                return None
            out += part[max(offset - start, 0) : min(end - start, length)]
        return bytes(out)

    async def commit(
        self,
        upload_id: str,
        task_id: int,
        names: Sequence[str],
        replacing: Sequence[int],
        now: datetime,
        by: str,
    ) -> list[TaskFile] | None:
        stored = await self._planned(upload_id, names, replacing, now, by)
        if stored is None:
            return None
        # A repeat commits what the first attempt planned: the same ids, names, time and signer, and it forgets the
        # files that attempt replaced, never one the attempt attached itself.
        plan = stored.data["commit"]
        project_id = stored.data["project"]
        partition = Partition.project(project_id)
        added = []
        for index, (file, name, file_id) in enumerate(
            zip(stored.data["files"], plan["names"], plan["ids"], strict=True)
        ):
            # Its parts stay until the upload is gone: a repeat reads them again.
            data = await self.read_staged(upload_id, index, 0, file["size"])
            if data is None:
                return None
            await self._put_object(file_prefix(project_id), str(file_id), data)
            added.append(
                TaskFile(
                    file_id,
                    task_id,
                    name,
                    file["content_type"],
                    file["size"],
                    file["sha256"],
                    plan["at"],
                    plan["by"],
                )
            )
        writes: list[Write] = [
            Put(FILES, str(f.id), partition, file_data(f), if_version=0) for f in added
        ]
        await self._store.write(writes)
        for file_id in plan["replacing"]:
            if file_id not in plan["ids"]:
                await self.delete(file_id)
        # The upload goes last, then what it staged.
        await self._store.delete(UPLOADS, upload_id)
        await self._drop_parts(project_id, upload_id, stored.data["files"])
        return added

    async def drop(self, upload_id: str) -> None:
        stored = await self._store.get(UPLOADS, upload_id)
        if stored is None:
            return
        await self._store.delete(UPLOADS, upload_id)
        await self._drop_parts(stored.data["project"], upload_id, stored.data["files"])

    # The sweep rule

    async def sweep(self, project_id: int, idle_since: datetime | None = None) -> int:
        """Deletes the project's uploads untouched since `idle_since` (with what they staged), then, once older than
        `LEASE`, the bytes of files with no metadata and the parts no upload names. How many it deleted."""
        deleted = 0
        if idle_since is not None:
            for upload in await self.idle_uploads(project_id, idle_since):
                await self.drop(upload.id)
                deleted += 1
        old = self._clock() - LEASE
        known = {
            str(stored.data["number"])
            for stored in await self._store.all(FILES, [("project", "eq", project_id)])
        }
        # The bytes of a commit under way are written before their metadata.
        known |= {
            str(file_id)
            for stored in await self._store.all(
                UPLOADS, [("project", "eq", project_id)]
            )
            for file_id in (stored.data["commit"] or {}).get("ids", ())
        }
        for path in await self._list(file_prefix(project_id)):
            key = path.rsplit("/", 1)[-1]
            if key not in known and await self._older(
                file_prefix(project_id), key, old
            ):
                await self._delete_object(file_prefix(project_id), key)
                deleted += 1
        uploads = {
            stored.id: {
                part[2] for file in stored.data["files"] for part in file["parts"]
            }
            for stored in await self._store.all(
                UPLOADS, [("project", "eq", project_id)]
            )
        }
        for path in await self._list(f"work/uploads/{project_id}", recursive=True):
            upload_id, key = path.split("/")[-2:]
            if key not in uploads.get(upload_id, set()) and await self._older(
                upload_prefix(project_id, upload_id), key, old
            ):
                await self._delete_object(upload_prefix(project_id, upload_id), key)
                deleted += 1
        return deleted

    # Inside

    async def _planned(
        self,
        upload_id: str,
        names: Sequence[str],
        replacing: Sequence[int],
        now: datetime,
        by: str,
    ) -> Stored | None:
        """The upload with its commit's plan: the file ids, their names, the files they replace, the time and the
        signer, recorded once, by CAS, so a repeat commits the same files. None for an upload that is gone."""
        for _ in range(CAS_ATTEMPTS):
            stored = await self._store.get(UPLOADS, upload_id)
            if stored is None or stored.data["commit"] is not None:
                return stored
            ids: list[Value] = [
                await self._store.next_number(Partition.platform(), COUNTER)
                for _ in names
            ]
            plan: dict[str, Value] = {
                "ids": ids,
                "names": list(names),
                "replacing": list(replacing),
                "at": now,
                "by": by,
            }
            try:
                await self._store.put(
                    UPLOADS,
                    upload_id,
                    Partition.project(stored.data["project"]),
                    # Touched now: the idle sweep leaves an upload alone while it commits.
                    {**_own(stored.data), "commit": plan, "touched_at": now},
                    if_version=stored.version,
                )
            except VersionConflict:
                continue
        raise InvalidTask(
            f"The upload {upload_id} kept changing while its files were attached: nothing was attached, try again."
        )

    async def _forget(self, project_id: int, file_ids: Sequence[int]) -> None:
        """The metadata, then the bytes."""
        partition = Partition.project(project_id)
        await self._store.write(
            [Delete(FILES, str(file_id), partition) for file_id in file_ids]
        )
        for file_id in file_ids:
            await self._delete_object(file_prefix(project_id), str(file_id))

    async def _drop_parts(
        self, project_id: int, upload_id: str, files: Sequence[dict[str, Any]]
    ) -> None:
        for file in files:
            for _, _, key in file["parts"]:
                await self._delete_object(upload_prefix(project_id, upload_id), key)

    async def _put_object(self, prefix: str, key: str, data: bytes) -> None:
        await asyncio.to_thread(self._objects.put_object, prefix, key, data)

    async def _read_range(
        self, prefix: str, key: str, offset: int, size: int | None
    ) -> bytes | None:
        """`size` bytes of an object from `offset` (all of the rest without `size`), read from its stream: a stream that
        seeks starts at `offset`; one that doesn't (S3) is read from the start and skipped up to it. The object storage
        port has no ranged read."""

        def read() -> bytes:
            with self._objects.get_object_stream(prefix, key) as stream:
                if stream.seekable():
                    stream.seek(offset)
                else:
                    left = offset
                    while left > 0 and (skipped := stream.read(min(left, READ_STEP))):
                        left -= len(skipped)
                return stream.read() if size is None else stream.read(size)

        try:
            return await asyncio.to_thread(read)
        except Exceptions.ObjectNotFound:
            return None

    async def _get_object(self, prefix: str, key: str) -> bytes | None:
        try:
            return await asyncio.to_thread(self._objects.get_object, prefix, key)
        except Exceptions.ObjectNotFound:
            return None

    async def _delete_object(self, prefix: str, key: str) -> None:
        try:
            await asyncio.to_thread(self._objects.delete_object, prefix, key)
        except Exceptions.ObjectNotFound:
            pass

    async def _list(self, prefix: str, recursive: bool = False) -> list[str]:
        try:
            listing = (
                self._objects.list_objects_recursive
                if recursive
                else self._objects.list_objects
            )
            return await asyncio.to_thread(listing, prefix)
        except Exceptions.ObjectNotFound:
            return []

    async def _older(self, prefix: str, key: str, than: datetime) -> bool:
        try:
            meta = await asyncio.to_thread(
                self._objects.get_object_metadata, prefix, key
            )
        except Exceptions.ObjectNotFound:
            return False
        written = meta.modified_time or meta.created_time
        if written is None:
            return True
        if written.tzinfo is None:
            written = written.replace(tzinfo=UTC)
        return written < than


def _own(data: dict[str, Any]) -> dict[str, Any]:
    """A document's data without the partition field the store sets."""
    return {key: value for key, value in data.items() if key != "project"}


def _started(stored: Stored) -> tuple[datetime, str]:
    return stored.created_at, stored.id
