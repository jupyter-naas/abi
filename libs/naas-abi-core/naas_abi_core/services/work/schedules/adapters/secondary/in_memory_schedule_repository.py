import dataclasses
import itertools
from collections.abc import Sequence
from datetime import datetime

from naas_abi_core.services.work.board.domain.models import FileUpload
from naas_abi_core.services.work.schedules.domain.models import (
    Schedule,
    ScheduleChanged,
    ScheduleFile,
)


class InMemoryScheduleRepository:
    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._file_ids = itertools.count(1)
        self._schedules: dict[int, Schedule] = {}
        self._data: dict[int, bytes] = {}

    async def schedules(self) -> list[Schedule]:
        return list(self._schedules.values())

    async def schedule(self, schedule_id: int) -> Schedule | None:
        return self._schedules.get(schedule_id)

    async def ids(self) -> list[int]:
        return list(self._schedules)

    async def add(
        self, draft: Schedule, uploads: Sequence[FileUpload] = ()
    ) -> Schedule:
        schedule = dataclasses.replace(draft, id=next(self._ids), files=(), version=1)
        self._schedules[schedule.id] = schedule
        if uploads:
            await self.add_files(schedule.id, uploads, draft.created_at)
        return self._schedules[schedule.id]

    async def save(self, schedule: Schedule) -> Schedule:
        if (stored := self._schedules.get(schedule.id)) is None:
            raise LookupError(schedule.id)
        if schedule.version and schedule.version != stored.version:
            raise ScheduleChanged(
                f"Schedule {schedule.id} changed since it was read: read it again."
            )
        saved = dataclasses.replace(
            schedule,
            created_at=stored.created_at,
            files=stored.files,
            version=stored.version + 1,
        )
        self._schedules[schedule.id] = saved
        return saved

    async def delete(self, schedule_id: int) -> None:
        if (schedule := self._schedules.pop(schedule_id, None)) is not None:
            for file in schedule.files:
                self._data.pop(file.id, None)

    async def add_files(
        self, schedule_id: int, uploads: Sequence[FileUpload], now: datetime
    ) -> list[ScheduleFile]:
        schedule = self._schedules[schedule_id]
        added = []
        for upload in uploads:
            file = ScheduleFile(
                next(self._file_ids),
                schedule_id,
                upload.name,
                upload.content_type,
                upload.size,
                upload.sha256,
                now,
            )
            self._data[file.id] = upload.data
            added.append(file)
        self._schedules[schedule_id] = dataclasses.replace(
            schedule, files=(*schedule.files, *added), version=schedule.version + 1
        )
        return added

    async def file(self, file_id: int) -> ScheduleFile | None:
        return next(
            (f for s in self._schedules.values() for f in s.files if f.id == file_id),
            None,
        )

    async def delete_file(self, file_id: int) -> None:
        for schedule in list(self._schedules.values()):
            if any(f.id == file_id for f in schedule.files):
                self._schedules[schedule.id] = dataclasses.replace(
                    schedule,
                    files=tuple(f for f in schedule.files if f.id != file_id),
                    version=schedule.version + 1,
                )
        self._data.pop(file_id, None)

    async def read_file(
        self, file_id: int, offset: int = 0, size: int | None = None
    ) -> bytes | None:
        if (data := self._data.get(file_id)) is None:
            return None
        return data[offset:] if size is None else data[offset : offset + size]
