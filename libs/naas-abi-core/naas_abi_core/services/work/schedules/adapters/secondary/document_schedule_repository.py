"""The schedules of a workspace: each one document in the work service's documents, its files' bytes in ABI's object
storage.

- **One document,** `schedules/<project>:<schedule id>`, in the partition of its template's project: the template, the
  times, the last run, and its files' metadata (`files`, and their ids in `file_ids` for a find by file id). Its
  `revision` is the schedule's version, moved on by each write, a move included (a new document starts again at
  version 1): a save of a schedule changed since it was read is refused (`ScheduleChanged`). Each write is a CAS on
  the document's version.
  Schedule ids come from the platform's counter `schedules`, file ids from its counter `schedule_files`.
- **Bytes first, then the schedule.** A file's bytes go to the object `work/schedules/<schedule id>/<file id>` (a
  fixed key, the same in every project), then the schedule names it. A delete removes the schedule, then its bytes.
- **A change of project** is a create, then a delete (`WorkStore.write`): the schedule's document in the new project's
  partition, with the same id, then the old one, by CAS on the version read. While both exist, the older document
  counts: a stop in between leaves the schedule where it was, with a copy that the next move replaces and the sweep
  removes. A move whose old document changed meanwhile deletes its copy and is refused.
- **The sweep rule** (`sweep`): copies of a move that stopped, and bytes no schedule names, once older than `LEASE`.
- **The workspace.** `schedules` and `ids` read the workspace's projects one by one (`ProjectDirectory.ids`). A read
  by id, a schedule's or a file's, finds it in any project: the caller checks its access.
- **Places** (`schedule_project`, `file_place`): the project a schedule's or a file's stored document names, for the
  service's IAM check, from any workspace. `paused_for_owner` finds the schedules paused because their owner lost
  their project (`paused_reason`, indexed), on the whole platform.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from naas_abi_core.services.document.DocumentPort import (
    FieldSpec,
    Value,
    VersionConflict,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.work.board.domain.models import FileUpload
from naas_abi_core.services.work.board.ports import ProjectDirectory
from naas_abi_core.services.work.schedules.domain.models import (
    LastRun,
    Schedule,
    ScheduleChanged,
    ScheduleFile,
    StartChoice,
    Template,
)
from naas_abi_core.services.work.schedules.domain.schedules import OWNER_LOST
from naas_abi_core.services.work.store.documents import (
    Collection,
    Delete,
    Partition,
    Put,
    Stored,
    WorkStore,
    Write,
)

SCHEDULES = Collection(
    "schedules",
    "project",
    (
        FieldSpec(name="number", type="int", indexed=True),
        FieldSpec(name="file_ids", type="json"),
        FieldSpec(name="paused_reason", type="string", indexed=True),
    ),
)
COUNTER = "schedules"
FILE_COUNTER = "schedule_files"
LEASE = timedelta(seconds=60)
CAS_ATTEMPTS = 10
READ_STEP = 1024 * 1024  # bytes skipped at a time on a stream that doesn't seek
OBJECTS = "work/schedules"


def object_prefix(schedule_id: int) -> str:
    return f"{OBJECTS}/{schedule_id}"


def document_id(project_id: int, schedule_id: int) -> str:
    return f"{project_id}:{schedule_id}"


def _file_data(file: ScheduleFile) -> dict[str, Value]:
    return {
        "id": file.id,
        "name": file.name,
        "content_type": file.content_type,
        "size": file.size,
        "sha256": file.sha256,
        "added_at": file.added_at,
    }


def _files_data(files: Sequence[ScheduleFile]) -> dict[str, Value]:
    return {
        "files": [_file_data(f) for f in files],
        "file_ids": [f.id for f in files],
    }


def _data(
    schedule: Schedule, files: Sequence[ScheduleFile], revision: int
) -> dict[str, Value]:
    template = schedule.template
    choice = template.choice
    last = schedule.last_run
    return {
        "number": schedule.id,
        "revision": revision,
        "template": {
            "workflow_id": template.workflow_id,
            "stage": template.stage,
            "title": template.title,
            "description": template.description,
            "links": list(template.links),
            "target": template.target,
            "lands": template.lands,
            "new_branch": template.new_branch,
            "new_from": template.new_from,
            "choice": None
            if choice is None
            else {
                "provider": choice.provider,
                "model": choice.model,
                "effort": choice.effort,
            },
        },
        "cron": schedule.cron,
        "timezone": schedule.timezone,
        "created_at": schedule.created_at,
        "updated_at": schedule.updated_at,
        "cursor": schedule.cursor,
        "paused": schedule.paused,
        "last_run": None
        if last is None
        else {
            "due": last.due,
            "at": last.at,
            "task_id": last.task_id,
            "outcome": last.outcome,
        },
        "latest_task": schedule.latest_task,
        "owner_id": schedule.owner_id,
        "paused_reason": schedule.paused_reason,
        **_files_data(files),
    }


def _files_of(stored: Stored) -> tuple[ScheduleFile, ...]:
    number = stored.data["number"]
    return tuple(
        ScheduleFile(
            f["id"],
            number,
            f["name"],
            f["content_type"],
            f["size"],
            f["sha256"],
            f["added_at"],
        )
        for f in stored.data["files"]
    )


def _schedule_of(stored: Stored) -> Schedule:
    data = stored.data
    template = data["template"]
    choice = template["choice"]
    last = data["last_run"]
    return Schedule(
        data["number"],
        Template(
            data["project"],
            template["workflow_id"],
            template["stage"],
            template["title"],
            template["description"],
            tuple(template["links"]),
            template["target"],
            template["lands"],
            template["new_branch"],
            template["new_from"],
            None
            if choice is None
            else StartChoice(choice["provider"], choice["model"], choice["effort"]),
        ),
        data["cron"],
        data["timezone"],
        data["created_at"],
        data["updated_at"],
        data["cursor"],
        data["paused"],
        None
        if last is None
        else LastRun(last["due"], last["at"], last["task_id"], last["outcome"]),
        data["latest_task"],
        _files_of(stored),
        data["owner_id"],
        data["paused_reason"],
        data["revision"],
    )


async def schedule_project(store: WorkStore, schedule_id: int) -> int | None:
    """The project of the schedule's document that counts, in any workspace; None for no schedule."""
    real = _real(await store.all(SCHEDULES, [("number", "eq", schedule_id)]))
    return None if real is None else int(real.data["project"])


async def file_place(store: WorkStore, file_id: int) -> tuple[int, int] | None:
    """The schedule that names the file and its project, in any workspace; None for no file."""
    for stored in await store.all(SCHEDULES, [("file_ids", "contains", file_id)]):
        real = _real(
            await store.all(SCHEDULES, [("number", "eq", stored.data["number"])])
        )
        if real is not None and file_id in real.data["file_ids"]:
            return int(real.data["number"]), int(real.data["project"])
    return None


async def schedule_numbers(store: WorkStore) -> set[int]:
    """The number of every schedule on the platform, from one read of all of their documents: a number with a
    document in any partition (a move's copy too) is there."""
    return {int(stored.data["number"]) for stored in await store.all(SCHEDULES)}


async def paused_for_owner(store: WorkStore) -> list[tuple[int, int]]:
    """Each schedule paused because its owner lost its project, and its project, on the whole platform: a find on the
    indexed `paused_reason`."""
    found: dict[int, int] = {}
    for stored in await store.all(SCHEDULES, [("paused_reason", "eq", OWNER_LOST)]):
        number = int(stored.data["number"])
        real = _real(await store.all(SCHEDULES, [("number", "eq", number)]))
        if real is not None and real.data["paused_reason"] == OWNER_LOST:
            found[number] = int(real.data["project"])
    return sorted(found.items())


def _real(copies: Sequence[Stored]) -> Stored | None:
    """The document that counts among a schedule's: the oldest. Two exist only while a move goes, or after one stopped."""
    return min(copies, key=lambda c: (c.created_at, c.id), default=None)


def _own(data: dict[str, Any]) -> dict[str, Any]:
    """A document's data without the partition field the store sets."""
    return {key: value for key, value in data.items() if key != "project"}


class DocumentScheduleRepository:
    """ScheduleRepository on the work service's documents and an object storage service (see the module's docstring).
    `projects` are the workspace's."""

    def __init__(
        self,
        store: WorkStore,
        objects: ObjectStorageService,
        projects: ProjectDirectory,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._objects = objects
        self._projects = projects
        self._clock = clock

    # Reading

    async def schedules(self) -> list[Schedule]:
        return [_schedule_of(stored) for stored in await self._listed()]

    async def schedule(self, schedule_id: int) -> Schedule | None:
        stored = _real(await self._copies(schedule_id))
        return _schedule_of(stored) if stored is not None else None

    async def ids(self) -> list[int]:
        return [stored.data["number"] for stored in await self._listed()]

    # Writing

    async def add(
        self, draft: Schedule, uploads: Sequence[FileUpload] = ()
    ) -> Schedule:
        number = await self._store.next_number(Partition.platform(), COUNTER)
        files = await self._new_files(number, uploads, draft.created_at)
        project_id = draft.template.project_id
        schedule = dataclasses.replace(draft, id=number, files=files, version=0)
        try:
            await self._put_bytes(files, uploads)
            await self._store.put(
                SCHEDULES,
                document_id(project_id, number),
                Partition.project(project_id),
                _data(schedule, files, 1),
                if_version=0,
            )
        except BaseException:
            # None of it: what was written goes.
            await asyncio.shield(self._delete_bytes(number, [f.id for f in files]))
            raise
        return dataclasses.replace(schedule, version=1)

    async def save(self, schedule: Schedule) -> Schedule:
        copies = await self._copies(schedule.id)
        if (stored := _real(copies)) is None:
            raise LookupError(schedule.id)
        revision = stored.data["revision"]
        if schedule.version and schedule.version != revision:
            raise _changed(schedule.id)
        files = _files_of(stored)
        kept = dataclasses.replace(
            schedule, created_at=stored.data["created_at"], files=files
        )
        kept = dataclasses.replace(kept, version=revision + 1)
        data = _data(kept, files, revision + 1)
        old_project, new_project = (
            stored.data["project"],
            schedule.template.project_id,
        )
        if new_project == old_project:
            try:
                await self._store.put(
                    SCHEDULES,
                    stored.id,
                    Partition.project(old_project),
                    data,
                    if_version=stored.version,
                )
            except VersionConflict:
                if await self.schedule(schedule.id) is None:
                    raise LookupError(schedule.id) from None
                raise _changed(schedule.id) from None
            return kept
        return await self._move(stored, copies, kept, data, new_project)

    async def delete(self, schedule_id: int) -> None:
        copies = await self._copies(schedule_id)
        if (stored := _real(copies)) is None:
            return
        # The copies of a stopped move first, the schedule last, then its bytes.
        await self._store.write(
            [
                *(
                    Delete(SCHEDULES, c.id, c.partition)
                    for c in copies
                    if c is not stored
                ),
                Delete(SCHEDULES, stored.id, stored.partition),
            ]
        )
        for path in await self._list(object_prefix(schedule_id)):
            await self._delete_object(
                object_prefix(schedule_id), path.rsplit("/", 1)[-1]
            )

    async def add_files(
        self, schedule_id: int, uploads: Sequence[FileUpload], now: datetime
    ) -> list[ScheduleFile]:
        if await self.schedule(schedule_id) is None:
            raise LookupError(schedule_id)
        files = await self._new_files(schedule_id, uploads, now)
        try:
            await self._put_bytes(files, uploads)
            await self._change_files(
                schedule_id, lambda stored: (*_files_of(stored), *files)
            )
        except BaseException:
            await asyncio.shield(self._delete_bytes(schedule_id, [f.id for f in files]))
            raise
        return list(files)

    async def file(self, file_id: int) -> ScheduleFile | None:
        stored = await self._holding(file_id)
        if stored is None:
            return None
        return next(f for f in _files_of(stored) if f.id == file_id)

    async def delete_file(self, file_id: int) -> None:
        """The schedule's metadata, then the bytes."""
        stored = await self._holding(file_id)
        if stored is None:
            return
        schedule_id = stored.data["number"]
        try:
            await self._change_files(
                schedule_id,
                lambda current: tuple(f for f in _files_of(current) if f.id != file_id),
            )
        except LookupError:
            pass
        await self._delete_bytes(schedule_id, [file_id])

    async def read_file(
        self, file_id: int, offset: int = 0, size: int | None = None
    ) -> bytes | None:
        stored = await self._holding(file_id)
        if stored is None:
            return None
        return await self._read_range(
            object_prefix(stored.data["number"]), str(file_id), offset, size
        )

    # The sweep rule

    async def sweep(self) -> int:
        """Deletes, once older than `LEASE`, the copies a stopped move left in the workspace's projects, and the bytes no
        schedule names. How many it deleted."""
        deleted = 0
        old = self._clock() - LEASE
        by_number: dict[int, list[Stored]] = {}
        for stored in await self._in_projects():
            by_number.setdefault(stored.data["number"], []).append(stored)
        for copies in by_number.values():
            real = _real(copies)
            for copy in copies:
                if copy is not real and _when(copy.updated_at) < old:
                    try:
                        await self._store.delete(
                            SCHEDULES, copy.id, if_version=copy.version
                        )
                    except VersionConflict:
                        continue  # a move wrote it again meanwhile: the next sweep looks again
                    deleted += 1
        for path in await self._list(OBJECTS, recursive=True):
            schedule_key, key = path.split("/")[-2:]
            if not (schedule_key.isdigit() and key.isdigit()):
                continue
            holder = _real(await self._copies(int(schedule_key)))
            named = holder is not None and int(key) in holder.data["file_ids"]
            if not named and await self._older(
                object_prefix(int(schedule_key)), key, old
            ):
                await self._delete_object(object_prefix(int(schedule_key)), key)
                deleted += 1
        return deleted

    # Inside

    async def _copies(self, schedule_id: int) -> list[Stored]:
        return await self._store.all(SCHEDULES, [("number", "eq", schedule_id)])

    async def _in_projects(self) -> list[Stored]:
        found: list[Stored] = []
        for project_id in await self._projects.ids():
            found += await self._store.all(SCHEDULES, [("project", "eq", project_id)])
        return found

    async def _listed(self) -> list[Stored]:
        """The workspace's schedules, one document each, oldest first."""
        by_number: dict[int, list[Stored]] = {}
        for stored in await self._in_projects():
            by_number.setdefault(stored.data["number"], []).append(stored)
        return [
            real
            for _, copies in sorted(by_number.items())
            if (real := _real(copies)) is not None
        ]

    async def _holding(self, file_id: int) -> Stored | None:
        """The schedule document that names the file, as it counts."""
        for stored in await self._store.all(
            SCHEDULES, [("file_ids", "contains", file_id)]
        ):
            real = _real(await self._copies(stored.data["number"]))
            if real is not None and file_id in real.data["file_ids"]:
                return real
        return None

    async def _move(
        self,
        stored: Stored,
        copies: Sequence[Stored],
        kept: Schedule,
        data: dict[str, Value],
        project_id: int,
    ) -> Schedule:
        """Its document in the new project, then the old one deleted by CAS. The copies a stopped move left go first, so
        the new document is the older one once the old is gone. The old document's delete must find it: one that another
        process changed or deleted meanwhile refuses the move, and its copy goes, so a deleted schedule never comes
        back."""
        new_id = document_id(project_id, kept.id)
        writes: list[Write] = [
            *(Delete(SCHEDULES, c.id, c.partition) for c in copies if c is not stored),
            Put(SCHEDULES, new_id, Partition.project(project_id), data),
            Delete(
                SCHEDULES,
                stored.id,
                stored.partition,
                if_version=stored.version,
                must_exist=True,
            ),
        ]
        try:
            await self._store.write(writes)
        except VersionConflict:
            await self._store.delete(SCHEDULES, new_id)
            if not any(c.id == stored.id for c in await self._copies(kept.id)):
                raise LookupError(kept.id) from None  # deleted meanwhile
            raise _changed(kept.id) from None  # changed meanwhile
        return kept

    async def _change_files(
        self,
        schedule_id: int,
        change: Callable[[Stored], Sequence[ScheduleFile]],
    ) -> None:
        """Writes the schedule's files as `change` makes them from the document as it is, by CAS, again on a conflict.
        Raises LookupError for a schedule that is gone."""
        for _ in range(CAS_ATTEMPTS):
            stored = _real(await self._copies(schedule_id))
            if stored is None:
                raise LookupError(schedule_id)
            try:
                await self._store.put(
                    SCHEDULES,
                    stored.id,
                    Partition.project(stored.data["project"]),
                    {
                        **_own(stored.data),
                        **_files_data(change(stored)),
                        "revision": stored.data["revision"] + 1,
                    },
                    if_version=stored.version,
                )
            except VersionConflict:
                continue
            return
        raise _changed(schedule_id)

    async def _new_files(
        self, schedule_id: int, uploads: Sequence[FileUpload], now: datetime
    ) -> tuple[ScheduleFile, ...]:
        return tuple(
            [
                ScheduleFile(
                    await self._store.next_number(Partition.platform(), FILE_COUNTER),
                    schedule_id,
                    upload.name,
                    upload.content_type,
                    upload.size,
                    upload.sha256,
                    now,
                )
                for upload in uploads
            ]
        )

    async def _put_bytes(
        self, files: Sequence[ScheduleFile], uploads: Sequence[FileUpload]
    ) -> None:
        for file, upload in zip(files, uploads, strict=True):
            await asyncio.to_thread(
                self._objects.put_object,
                object_prefix(file.schedule_id),
                str(file.id),
                upload.data,
            )

    async def _delete_bytes(self, schedule_id: int, file_ids: Sequence[int]) -> None:
        for file_id in file_ids:
            await self._delete_object(object_prefix(schedule_id), str(file_id))

    async def _read_range(
        self, prefix: str, key: str, offset: int, size: int | None
    ) -> bytes | None:
        """`size` bytes of an object from `offset` (all of the rest without `size`), read from its stream: a stream that
        seeks starts at `offset`; one that doesn't is read from the start and skipped up to it. The object storage port
        has no ranged read."""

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
        return written is None or _when(written) < than


def _when(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _changed(schedule_id: int) -> ScheduleChanged:
    return ScheduleChanged(
        f"Schedule {schedule_id} changed since it was read: read it again."
    )
