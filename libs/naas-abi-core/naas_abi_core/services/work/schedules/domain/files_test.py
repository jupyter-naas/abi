from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.domain.models import FileUpload
from naas_abi_core.services.work.schedules.domain.files import prepare
from naas_abi_core.services.work.schedules.domain.models import (
    InvalidSchedule,
    ScheduleFile,
)
from naas_abi_core.services.work.sizes import MB

T0 = datetime(2026, 10, 18, tzinfo=UTC)


def stored(name: str, size: int = 10, id: int = 1) -> ScheduleFile:
    return ScheduleFile(id, 4, name, "text/plain", size, "0" * 64, T0)


def file(name: str, size: int = 10, content_type: str = "text/plain") -> FileUpload:
    return FileUpload(name, content_type, b"x" * size)


def test_names_are_cleaned_and_made_unique_as_a_task_s_are():
    prepared = prepare(
        4,
        [stored("spec.pdf")],
        [
            file("../../etc/spec.pdf"),
            file("Spec.PDF"),
            file("notes.txt; x", content_type="TEXT/Plain; charset=x"),
        ],
    )

    assert [(f.name, f.content_type) for f in prepared] == [
        ("spec (2).pdf", "text/plain"),
        ("Spec (3).PDF", "text/plain"),
        ("notes.txt; x", "text/plain"),
    ]


def test_a_file_over_25_mb_is_refused_with_its_name():
    with pytest.raises(InvalidSchedule, match=r"big\.bin is more than 25 MB"):
        prepare(4, [], [file("big.bin", 25 * MB + 1)])


def test_a_schedule_holds_100_mb_of_files_at_most():
    with pytest.raises(
        InvalidSchedule,
        match="would hold .* of files: a schedule holds at most 100 MB. It has 90 MB already",
    ):
        prepare(4, [stored("a.bin", 90 * MB)], [file("b.bin", 20 * MB)])
    with pytest.raises(
        InvalidSchedule,
        match="These files add up to .*: a schedule holds at most 100 MB",
    ):
        prepare(None, [], [file(f"{i}.bin", 25 * MB) for i in range(5)])


def test_nothing_is_prepared_when_one_file_is_refused():
    with pytest.raises(InvalidSchedule):
        prepare(4, [], [file("fine.txt"), file("big.bin", 25 * MB + 1)])
