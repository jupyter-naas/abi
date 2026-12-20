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
    rights,
    says,
    step_rights,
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


def _landing_task(lands: bool = True, landable: bool = True) -> RequestTask:
    return RequestTask(
        44,
        3,
        "review",
        (ColumnView("review", "Review"), ColumnView("done", "Done", lands=True)),
        T0,
        lands=lands,
        landable=landable,
    )


def test_a_move_into_the_column_that_lands_needs_the_landing_right_while_landing_is_on():
    """Entering the column that lands lands the task: a person's own move there needs `work:LandTask`, so the
    approver of a coordinator's request needs it too (`land`)."""
    into_done = Step(StepKind.MOVE, "done")

    assert step_rights(into_done, "review", _landing_task()) == ("move:done", "land")
    assert step_rights(into_done, "review", _landing_task(lands=False)) == (
        "move:done",
    )
    # A move into another column, or staying where it is, lands nothing.
    assert step_rights(Step(StepKind.MOVE, "review"), "done", _landing_task()) == (
        "move:review",
    )
    assert step_rights(into_done, "done", _landing_task()) == ("move:done",)


def test_a_move_into_the_column_that_lands_needs_no_landing_right_when_nothing_would_land():
    """No landing service, no repository, landed already or archived (`landable` False): the person's own move into
    the column that lands lands nothing and needs no `work:LandTask`, so the request needs none either, landing on or
    not."""
    into_done = Step(StepKind.MOVE, "done")
    on = Step(StepKind.LANDING_ON)

    assert step_rights(into_done, "review", _landing_task(landable=False)) == (
        "move:done",
    )
    assert rights((on, into_done), "review", _landing_task(False, False)) == (
        "landing:on",
        "move:done",
    )


def test_a_step_that_turns_landing_on_or_off_counts_for_the_next_moves():
    on, off = Step(StepKind.LANDING_ON), Step(StepKind.LANDING_OFF)
    into_done = Step(StepKind.MOVE, "done")

    assert rights((on, into_done), "review", _landing_task(lands=False)) == (
        "landing:on",
        "move:done",
        "land",
    )
    assert rights((off, into_done), "review", _landing_task()) == (
        "landing:off",
        "move:done",
    )
