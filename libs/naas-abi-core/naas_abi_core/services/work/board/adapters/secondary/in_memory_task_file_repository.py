import dataclasses
import itertools
from collections.abc import Sequence
from datetime import datetime

from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    FileUpload,
    TaskFile,
    Upload,
)


class InMemoryTaskFileRepository:
    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._files: list[TaskFile] = []
        self._projects: dict[int, int] = {}  # each file's project, by file id
        self._data: dict[int, bytes] = {}
        self._uploads: dict[str, Upload] = {}  # in the order they started
        self._staged: dict[str, list[bytearray]] = {}

    async def add(
        self,
        project_id: int,
        task_id: int,
        uploads: Sequence[FileUpload],
        now: datetime,
        by: str,
    ) -> list[TaskFile]:
        rows = [
            (u.name, u.content_type, u.size, u.sha256, u.data) for u in uploads
        ]  # everything read before any is kept
        added = []
        for name, content_type, size, sha256, data in rows:
            file = TaskFile(
                next(self._ids), task_id, name, content_type, size, sha256, now, by
            )
            self._files.append(file)
            self._projects[file.id] = project_id
            self._data[file.id] = data
            added.append(file)
        return added

    async def of_task(self, task_id: int) -> list[TaskFile]:
        return [file for file in self._files if file.task_id == task_id]

    async def of_project(self, project_id: int) -> list[TaskFile]:
        return [file for file in self._files if self._projects[file.id] == project_id]

    async def get(self, file_id: int) -> TaskFile | None:
        return next((file for file in self._files if file.id == file_id), None)

    async def read(
        self, file_id: int, offset: int = 0, size: int | None = None
    ) -> bytes | None:
        if (data := self._data.get(file_id)) is None:
            return None
        return data[offset:] if size is None else data[offset : offset + size]

    async def delete(self, file_id: int) -> None:
        self._files = [file for file in self._files if file.id != file_id]
        self._projects.pop(file_id, None)
        self._data.pop(file_id, None)

    async def delete_task(self, task_id: int) -> None:
        for file in await self.of_task(task_id):
            await self.delete(file.id)

    # Agents' uploads

    async def stage(self, upload: Upload) -> None:
        self._uploads[upload.id] = upload
        self._staged[upload.id] = [bytearray(file.size) for file in upload.files]

    async def upload(self, upload_id: str) -> Upload | None:
        return self._uploads.get(upload_id)

    async def uploads(self, agent: AgentLink) -> list[Upload]:
        return [u for u in self._uploads.values() if u.agent == agent]

    async def idle_uploads(
        self, project_id: int, since: datetime | None = None
    ) -> list[Upload]:
        return [
            u
            for u in self._uploads.values()
            if u.project_id == project_id and (since is None or u.touched_at < since)
        ]

    async def write_chunk(
        self, upload_id: str, index: int, offset: int, data: bytes, now: datetime
    ) -> bool:
        upload = self._uploads.get(upload_id)
        if upload is None or not 0 <= index < len(upload.files):
            return False
        file = upload.files[index]
        if file.received != offset or offset + len(data) > file.size:
            return False
        self._staged[upload_id][index][offset : offset + len(data)] = data
        files = list(upload.files)
        files[index] = dataclasses.replace(file, received=offset + len(data))
        self._uploads[upload_id] = dataclasses.replace(
            upload, files=tuple(files), touched_at=now
        )
        return True

    async def read_staged(
        self, upload_id: str, index: int, offset: int, size: int
    ) -> bytes | None:
        staged = self._staged.get(upload_id)
        if staged is None or not 0 <= index < len(staged):
            return None
        received = self._uploads[upload_id].files[index].received
        return bytes(staged[index][offset : min(offset + size, received)])

    async def commit(
        self,
        upload_id: str,
        task_id: int,
        names: Sequence[str],
        replacing: Sequence[int],
        now: datetime,
        by: str,
    ) -> list[TaskFile] | None:
        upload = self._uploads.get(upload_id)
        if upload is None:
            return None
        staged = self._staged[upload_id]
        for file_id in replacing:
            await self.delete(file_id)
        added = []
        for file, data, name in zip(upload.files, staged, names, strict=True):
            kept = TaskFile(
                next(self._ids),
                task_id,
                name,
                file.content_type,
                file.size,
                file.sha256,
                now,
                by,
            )
            self._files.append(kept)
            self._projects[kept.id] = upload.project_id
            self._data[kept.id] = bytes(data)
            added.append(kept)
        await self.drop(upload_id)
        return added

    async def drop(self, upload_id: str) -> None:
        self._uploads.pop(upload_id, None)
        self._staged.pop(upload_id, None)
