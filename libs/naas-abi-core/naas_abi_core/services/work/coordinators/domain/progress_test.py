import logging

import pytest

from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_progress import (
    InMemoryTaskProgress,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    Kind,
    Reason,
)
from naas_abi_core.services.work.coordinators.domain.progress import (
    closest_first,
    columns_left,
    next_reason,
    read_left,
)

pytestmark = pytest.mark.anyio

KEY = CoordinatorKey(Kind.PROJECT, 3, "ann")
STANDARD = (
    ("incoming", False),
    ("scoping", False),
    ("ready", False),
    ("in_progress", False),
    ("review", False),
    ("security", False),
    ("qa", False),
    ("done", True),
)


def test_columns_left_count_from_the_task_s_column_to_the_final_one():
    assert columns_left(STANDARD, "done") == 0
    assert columns_left(STANDARD, "qa") == 1
    assert columns_left(STANDARD, "review") == 3
    assert columns_left(STANDARD, "ready") == 5
    assert columns_left(STANDARD, "incoming") == 7


def test_the_final_column_is_the_first_final_one_on_from_the_task_s():
    columns = (("ready", False), ("done", True), ("archive", False), ("gone", True))

    assert columns_left(columns, "ready") == 1
    assert columns_left(columns, "archive") == 1
    assert (
        columns_left((("ready", False), ("done", True), ("after", False)), "after") == 0
    )  # past every final one


def test_without_a_final_column_the_last_one_is():
    assert (
        columns_left((("todo", False), ("doing", False), ("did", False)), "todo") == 2
    )


def test_a_column_the_workflow_does_not_have_gives_none():
    assert columns_left(STANDARD, "gone") is None


def reason(reason_id: int, task_id: int | None = None, message: bool = False) -> Reason:
    return Reason(reason_id, KEY, f"r{reason_id}", None, task_id, message)


def test_messages_go_first_oldest_first():
    pending = [reason(1, 44), reason(2, message=True), reason(3, message=True)]

    assert next_reason(pending, {44: 0}).id == 2


def test_then_reasons_about_a_task_fewest_columns_left_first_then_oldest():
    pending = [reason(1), reason(2, 44), reason(3, 45), reason(4, 46)]

    assert next_reason(pending, {44: 5, 45: 3, 46: 3}).id == 3


def test_then_the_rest_oldest_first_a_task_left_out_among_them():
    pending = [reason(1, 99), reason(2), reason(3, 44)]

    assert next_reason(pending, {44: 3}).id == 3
    assert next_reason(pending[:2], {}).id == 1


def test_closest_first_keeps_the_given_order_among_ties_and_puts_the_unknown_last():
    items = [
        {"id": 1, "task_id": None},
        {"id": 2, "task_id": 44},
        {"id": 3, "task_id": 45},
        {"id": 4, "task_id": 46},
    ]

    ordered = closest_first(items, lambda i: i["task_id"], {44: 5, 45: 1, 46: 5})

    assert [i["id"] for i in ordered] == [3, 2, 4, 1]


async def test_reading_columns_left_fails_soft_saying_what_happens_instead(caplog):
    progress = InMemoryTaskProgress({44: "qa"})

    assert await read_left(progress, {44, 99}, "board order") == {44: 1}
    assert await read_left(None, {44}, "board order") == {}
    assert await read_left(progress, set(), "board order") == {}
    progress.fails = OSError("disk")
    with caplog.at_level(logging.ERROR):
        assert await read_left(progress, {44}, "board order") == {}
    assert "wasn't read: board order" in caplog.text
