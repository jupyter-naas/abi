from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.coordinators.domain.models import (
    ColumnView,
    CoordinatorKey,
    Forbidden,
    InvalidRequest,
    Kind,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    CoordinatorRequest,
    RequestTask,
    Step,
    StepKind,
    parse_step,
    says,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "parsed"),
    [
        ("land", (StepKind.LAND, None)),
        (" LIFT-HOLD ", (StepKind.LIFT_HOLD, None)),
        ("landing:on", (StepKind.LANDING_ON, None)),
        ("landing:off", (StepKind.LANDING_OFF, None)),
        ("move:done", (StepKind.MOVE, "done")),
        ("Move: In progress ", (StepKind.MOVE, "In progress")),
    ],
)
def test_a_step_as_written(text, parsed):
    assert parse_step(text) == parsed


@pytest.mark.parametrize(
    "text",
    ["discard", "delete", "archive", "merge", "settings", "DISCARD", "merge:pr-1444"],
)
def test_what_no_request_holds(text):
    with pytest.raises(Forbidden):
        parse_step(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "  ",
        None,
        3,
        "landing",
        "landing:maybe",
        "move",
        "move:",
        "reopen-pr",
        "land:now",
    ],
)
def test_anything_else_is_no_step(text):
    with pytest.raises(InvalidRequest):
        parse_step(text)


def test_steps_read_in_order():
    steps = (
        Step(StepKind.LANDING_OFF),
        Step(StepKind.MOVE, "done", "Done"),
        Step(StepKind.LAND),
        Step(StepKind.LIFT_HOLD),
    )

    assert [str(s) for s in steps] == ["landing:off", "move:done", "land", "lift-hold"]
    assert (
        says(steps)
        == "turn landing off, then move it to Done, then land it, then lift its hold"
    )
    assert Step(StepKind.LANDING_ON).words == "turn landing on"
    assert Step(StepKind.MOVE, "qa").words == "move it to qa"


def test_a_request_says_its_steps():
    request = CoordinatorRequest(
        1,
        CoordinatorKey(Kind.PROJECT, 3, "ann"),
        44,
        (Step(StepKind.LAND),),
        "Why",
        "done",
        T0,
        T0,
    )

    assert request.says == "land it"


def test_a_task_finds_a_column_by_id_or_label():
    task = RequestTask(
        44,
        3,
        "review",
        (ColumnView("in_progress", "In progress"), ColumnView("done", "Done")),
        T0,
    )

    assert task.column("done").id == "done"
    assert task.column(" in PROGRESS ").id == "in_progress"
    assert task.column("qa") is None
    assert (task.label("done"), task.label("gone")) == ("Done", "gone")
