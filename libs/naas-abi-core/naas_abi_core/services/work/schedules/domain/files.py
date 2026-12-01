"""A schedule's files follow the rules of a task's: 25 MB each, 100 MB in all, cleaned names."""

from collections.abc import Sequence

from naas_abi_core.services.work.board.domain.files import (
    MAX_FILE_SIZE,
    MAX_TASK_SIZE,
    clean_content_type,
    clean_name,
    unique_name,
)
from naas_abi_core.services.work.board.domain.models import FileUpload
from naas_abi_core.services.work.schedules.domain.models import (
    InvalidSchedule,
    ScheduleFile,
)
from naas_abi_core.services.work.sizes import human_size


def _over(size: int, limit: str) -> str:
    """A size over a limit: a few bytes over still read as the limit itself, so they say so."""
    return f"more than {limit}" if human_size(size) == limit else human_size(size)


def prepare(
    schedule_id: int | None, stored: Sequence[ScheduleFile], files: Sequence[FileUpload]
) -> list[FileUpload]:
    """The files as they are stored: within the limits, with clean names, unique in the schedule. `schedule_id` is None
    for a schedule about to be made. Raises InvalidSchedule, with the reason, and prepares none."""
    for file in files:
        if file.size > MAX_FILE_SIZE:
            limit = human_size(MAX_FILE_SIZE)
            raise InvalidSchedule(
                f"{clean_name(file.name)} is {_over(file.size, limit)}: a file can be at most {limit}."
            )
    held = sum(f.size for f in stored)
    total = held + sum(f.size for f in files)
    if total > MAX_TASK_SIZE:
        limit = human_size(MAX_TASK_SIZE)
        if schedule_id is None:
            raise InvalidSchedule(
                f"These files add up to {_over(total, limit)}: a schedule holds at most {limit}."
            )
        raise InvalidSchedule(
            f"Schedule {schedule_id} would hold {_over(total, limit)} of files: a schedule holds at most {limit}. "
            f"It has {human_size(held)} already."
        )
    taken = [f.name for f in stored]
    prepared = []
    for file in files:
        name = unique_name(clean_name(file.name), taken)
        taken.append(name)
        prepared.append(
            FileUpload(name, clean_content_type(file.content_type), file.data)
        )
    return prepared
