"""A schedule's fire on the document adapters (SQLite and PostgreSQL), with the board on them too: its job fires at
least once for each due time, and one due time makes one task, however many times it fires and in how many
processes."""

import asyncio
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.adapters.secondary.document_task_file_repository import (
    DocumentTaskFileRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_note_repository import (
    DocumentTaskNoteRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_repository import (
    DocumentTaskRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_workflow_source import (
    InMemoryWorkflowSource,
)
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import FileUpload
from naas_abi_core.services.work.schedules.adapters.secondary.board_task_maker import (
    BoardTaskMaker,
)
from naas_abi_core.services.work.schedules.adapters.secondary.document_schedule_repository import (
    DocumentScheduleRepository,
)
from naas_abi_core.services.work.schedules.adapters.secondary.in_memory_schedule_jobs import (
    InMemoryScheduleJobs,
)
from naas_abi_core.services.work.schedules.adapters.secondary.native_cron import (
    NativeCron,
)
from naas_abi_core.services.work.schedules.domain.models import Template
from naas_abi_core.services.work.schedules.domain.schedules import Schedules

pytestmark = pytest.mark.anyio

CREATED = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
DUE = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
FIRED = datetime(2026, 12, 2, 0, 0, 1, tzinfo=UTC)


class Projects:
    async def ids(self):
        return [1]

    async def exists(self, project_id):
        return project_id == 1

    async def is_git(self, project_id):
        return True


class Stopped(Exception):
    """The process stopped before it saved what its run came to."""


class StopsBeforeSave(DocumentScheduleRepository):
    """Stops before its next `stops` saves."""

    stops = 0

    async def save(self, schedule):
        if self.stops:
            self.stops -= 1
            raise Stopped()
        return await super().save(schedule)


class Process:
    """One process of the work service: its own board, schedules and locks, on the shared documents and objects."""

    def __init__(self, work_store, object_storage, clock) -> None:
        self.repository = StopsBeforeSave(
            work_store, object_storage, Projects(), lambda: clock[0]
        )
        self.board = TaskBoard(
            DocumentTaskRepository(work_store),
            DocumentTaskNoteRepository(work_store),
            Projects(),
            InMemoryArchiveRules(),
            InMemoryBoardSettings(),
            InMemoryWorkflowSource(),
            clock=lambda: clock[0],
            files=DocumentTaskFileRepository(work_store, object_storage),
        )
        self.jobs = InMemoryScheduleJobs()
        self.schedules = Schedules(
            self.repository,
            NativeCron(),
            BoardTaskMaker(self.board),
            clock=lambda: clock[0],
            jobs=self.jobs,
        )


@pytest.fixture
def clock():
    return [CREATED]


@pytest.fixture
def process(work_store, object_storage, clock):
    return Process(work_store, object_storage, clock)


async def made(board, schedule_id):
    return [
        (task.schedule_id, task.scheduled_for)
        for task in [*await board.tasks(), *await board.archived()]
        if task.schedule_id == schedule_id
    ]


async def test_the_same_due_time_fired_twice_makes_one_task(process, clock):
    schedule = await process.schedules.create(
        Template(1, None, None, "Daily check"),
        "@daily",
        "UTC",
        [FileUpload("notes.txt", "text/plain", b"look here")],
    )
    clock[0] = FIRED
    process.repository.stops = 1

    with pytest.raises(Stopped):  # the task is made; what the run came to is not saved
        await process.schedules.fire(schedule.id)
    [task] = await process.board.tasks()
    await process.board.move(
        task.id, "done"
    )  # finished: nothing open holds the repeat back
    again = await process.schedules.fire(schedule.id)

    assert await made(process.board, schedule.id) == [(schedule.id, DUE)]
    assert (again.last_run.task_id, again.latest_task, again.cursor) == (
        task.id,
        task.id,
        DUE,
    )
    assert [f.name for f in await process.board.files(task.id)] == ["notes.txt"]


async def test_the_same_due_time_fired_in_two_processes_at_once_makes_one_task(
    work_store, object_storage, clock, process
):
    other = Process(work_store, object_storage, clock)
    schedule = await process.schedules.create(
        Template(1, None, None, "Daily check"), "@daily", "UTC"
    )
    clock[0] = FIRED

    first, second = await asyncio.gather(
        process.schedules.fire(schedule.id), other.schedules.fire(schedule.id)
    )

    [task] = await process.board.tasks()
    assert await made(process.board, schedule.id) == [(schedule.id, DUE)]
    assert {first.latest_task, second.latest_task} == {task.id}
    assert (await process.schedules.schedule(schedule.id)).cursor == DUE


async def test_a_fire_with_nothing_due_makes_nothing(process, clock):
    schedule = await process.schedules.create(
        Template(1, None, None, "Daily check"), "@daily", "UTC"
    )
    clock[0] = FIRED
    await process.schedules.fire(schedule.id)

    await process.schedules.fire(schedule.id)

    assert await made(process.board, schedule.id) == [(schedule.id, DUE)]
    assert [job.schedule_id for job in await process.jobs.jobs()] == [schedule.id]
