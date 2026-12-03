import dataclasses
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from naas_abi_core.services.work.board.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    Built,
    Column,
    InvalidTask,
    Task,
    Workflow,
)
from naas_abi_core.services.work.board.domain.subtasks import (
    MAX_PARALLEL,
    Adding,
    Archiving,
    adding,
    archiving,
    check_after,
    check_parallel,
    in_flight,
    loop,
    release,
    waves,
)

T0 = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)
CASES = json.loads(Path(__file__).with_name("subtask_cases.json").read_text())
STANDARD, STANDARD_SUBTASKS = seeded()
# A parent's workflow releasing in `build`, its subtask workflow queueing in `queue` and starting in `build`.
CUSTOM = Workflow(
    5,
    "Custom",
    (
        Column("plan", "Plan"),
        Column("build", "Build"),
        Column("final", "Final", final=True),
    ),
    go="build",
    final_review="final",
    subtasks=6,
)
CUSTOM_SUBTASKS = Workflow(
    6,
    "Custom subtasks",
    (
        Column("queue", "Queue"),
        Column("build", "Build"),
        Column("check", "Check"),
        Column("ship", "Ship", lands=True, final=True),
    ),
    start="build",
)


def task(id, stage="ready", rank=1024.0, after=(), parent_id=31, parallel=3):
    return Task(
        id,
        1,
        f"t{id}",
        "",
        (),
        stage,
        rank,
        (),
        T0,
        T0,
        parent_id=parent_id,
        after=tuple(after),
        parallel=parallel,
    )


def on(parent, subtasks, top=STANDARD, below=STANDARD_SUBTASKS):
    """Each task's workflow, by id: the parent on `top`, its subtasks on `below`."""
    return {parent.id: top, **{t.id: below for t in subtasks}}


# The web tests check these same cases.
@pytest.mark.parametrize("case", CASES["after"], ids=lambda c: c["name"])
def test_shared_after_cases(case):
    family = {int(id): tuple(after) for id, after in case["family"].items()}

    if case["error"] is None:
        assert list(
            check_after(case["parent"], case["task"], case["after"], family)
        ) == case.get("expected", case["after"])
    else:
        with pytest.raises(InvalidTask) as refused:
            check_after(case["parent"], case["task"], case["after"], family)
        assert str(refused.value) == case["error"]


@pytest.mark.parametrize("case", CASES["adding"], ids=lambda c: c["name"])
def test_shared_adding_cases(case):
    given = case["task"]
    parent = Task(
        given["id"],
        1,
        "Big job",
        "",
        (),
        given["stage"],
        1024.0,
        tuple(AgentLink(f"mac:w{n}:p1") for n in range(given["agents"])),
        T0,
        T0,
        parent_id=given["parent_id"],
        base=given["base"],
        family_branch=given["family_branch"],
        landed=given["landed"],
        archived_at=T0 if given["archived"] else None,
    )
    built = (
        None
        if case["built"] is None
        else Built(None if case["built"] == "shared" else case["built"])
    )

    planned = adding(
        parent,
        {"standard": STANDARD, "custom": CUSTOM}[case["workflow"]],
        case["subtasks"],
        built,
    )

    assert planned == Adding(**case["adding"])


@pytest.mark.parametrize("case", CASES["archiving"], ids=lambda c: c["name"])
def test_shared_archiving_cases(case):
    given, wanted = case["task"], case["parent"]
    subtask = task(given["id"], parent_id=given["parent_id"])
    parent = (
        None
        if wanted is None
        else dataclasses.replace(
            task(wanted["id"], wanted["stage"], parent_id=None),
            archived_at=T0 if wanted["archived"] else None,
        )
    )

    assert archiving(
        subtask, parent, {"standard": STANDARD, "custom": CUSTOM}[case["workflow"]]
    ) == Archiving(**case["archiving"])


@pytest.mark.parametrize("case", CASES["release"], ids=lambda c: c["name"])
def test_shared_release_cases(case):
    parent = task(
        case["parent"]["id"],
        case["parent"]["stage"],
        parent_id=None,
        parallel=case["parent"]["parallel"],
    )
    subtasks = [
        task(s["id"], s["stage"], s["rank"], s["after"]) for s in case["subtasks"]
    ]

    planned = release(parent, subtasks, set(case["landed"]), on(parent, subtasks))

    assert {str(id): wave for id, wave in waves(subtasks).items()} == case["waves"]
    assert planned.start == case["start"]
    assert planned.in_flight == case["in_flight"]
    assert {
        str(id): {
            "kind": w.kind,
            "ids": list(w.ids),
            "in_flight": w.in_flight,
            "cap": w.cap,
            "text": w.text(parent.id),
        }
        for id, w in planned.waits.items()
    } == case["waits"]


@pytest.mark.parametrize(
    ("stage", "landed", "flying"),
    [
        ("scoping", False, False),
        ("ready", False, False),
        ("in_progress", False, True),
        ("review", False, True),
        ("security", False, True),
        ("done", False, True),
        ("done", True, False),
    ],
)
def test_a_subtask_is_in_flight_from_in_progress_until_it_lands(stage, landed, flying):
    assert in_flight(stage, landed, STANDARD_SUBTASKS, STANDARD) is flying


def test_a_subtask_that_fell_back_to_a_workflow_with_incoming_takes_a_slot_from_the_column_after_its_first_but_incoming():
    """Standard, with no start column and Incoming first, is what a subtask falls back to when its subtask workflow
    is gone. Scoping, where it starts, takes no slot; Ready, the column after, does."""
    assert [
        in_flight(stage, False, STANDARD, STANDARD)
        for stage in ("incoming", "scoping", "ready", "in_progress")
    ] == [False, False, True, True]


def test_a_subtask_in_a_column_its_workflow_lacks_counts_where_its_parent_s_workflow_puts_it():
    """Ones from before workflows you moved to Scoping or QA: Standard subtasks has neither."""
    assert [
        in_flight(stage, False, STANDARD_SUBTASKS, STANDARD)
        for stage in ("scoping", "qa", "gone")
    ] == [False, True, True]


@pytest.mark.parametrize(
    ("stage", "landed", "flying"),
    [
        ("queue", False, False),
        ("build", False, True),
        ("check", False, True),
        ("ship", False, True),
        ("ship", True, False),
    ],
)
def test_on_a_custom_workflow_a_subtask_is_in_flight_from_its_start_column_until_it_lands(
    stage, landed, flying
):
    assert in_flight(stage, landed, CUSTOM_SUBTASKS, CUSTOM) is flying


def test_a_custom_parent_releases_from_its_subtask_workflow_s_first_column_in_its_go_column():
    parent = task(31, "build", parent_id=None, parallel=2)
    subtasks = [
        task(32, "queue"),
        task(33, "queue", 2048.0),
        task(34, "queue", 3072.0),
        task(35, "check"),
        task(36, "ship"),
    ]

    planned = release(
        parent, subtasks, {36}, on(parent, subtasks, CUSTOM, CUSTOM_SUBTASKS)
    )

    assert (planned.start, planned.in_flight) == ([32], 1)
    assert {id: w.kind for id, w in planned.waits.items()} == {33: "slot", 34: "slot"}


@pytest.mark.parametrize("stage", ["plan", "final"])
def test_a_custom_parent_out_of_its_go_column_releases_nothing(stage):
    parent = task(31, stage, parent_id=None)
    subtasks = [task(32, "queue")]

    planned = release(
        parent, subtasks, set(), on(parent, subtasks, CUSTOM, CUSTOM_SUBTASKS)
    )

    assert (planned.start, {id: w.kind for id, w in planned.waits.items()}) == (
        [],
        {32: "go"},
    )


def test_a_parent_whose_workflow_has_no_go_column_releases_nothing():
    parent = task(31, "build", parent_id=None)
    subtasks = [task(32, "queue")]
    nowhere = Workflow(7, "Nowhere", CUSTOM.columns, subtasks=6)

    planned = release(
        parent, subtasks, set(), on(parent, subtasks, nowhere, CUSTOM_SUBTASKS)
    )

    assert (planned.start, {id: w.kind for id, w in planned.waits.items()}) == (
        [],
        {32: "go"},
    )


def test_subtasks_on_different_subtask_workflows_wait_in_their_own_first_column():
    """The parent's workflow named another subtask workflow after the first subtasks were added: each keeps its own."""
    parent = task(31, "in_progress", parent_id=None)
    old, new = task(32, "ready"), task(33, "queue")

    planned = release(
        parent,
        [old, new],
        set(),
        {31: STANDARD, 32: STANDARD_SUBTASKS, 33: CUSTOM_SUBTASKS},
    )

    assert planned.start == [32, 33]


# A landing column that isn't final: subtasks land in `ship`, and are archived from `archive`.
ARCHIVING_SUBTASKS = Workflow(
    8,
    "Archiving subtasks",
    (
        Column("queue", "Queue"),
        Column("build", "Build"),
        Column("ship", "Ship", lands=True),
        Column("archive", "Archive", final=True),
    ),
    start="build",
)


def test_a_subtask_that_landed_in_a_landing_column_that_isn_t_final_frees_its_slot():
    parent = task(31, "build", parent_id=None, parallel=1)
    subtasks = [task(32, "ship"), task(33, "queue")]

    assert in_flight("ship", True, ARCHIVING_SUBTASKS, CUSTOM) is False
    assert release(
        parent, subtasks, {32}, on(parent, subtasks, CUSTOM, ARCHIVING_SUBTASKS)
    ).start == [33]


def test_a_subtask_whose_workflow_has_no_start_column_is_never_released_and_takes_no_slot():
    """One that fell back to a workflow that isn't fit for subtasks."""
    parent = task(31, "build", parent_id=None, parallel=1)
    stray, fit = task(32, "plan"), task(33, "queue")
    planned = release(
        parent, [stray, fit], set(), {31: CUSTOM, 32: CUSTOM, 33: CUSTOM_SUBTASKS}
    )

    assert (planned.start, planned.in_flight, planned.waits) == ([33], 0, {})


@pytest.mark.parametrize("value", [1, 3, MAX_PARALLEL])
def test_the_cap_goes_from_one_to_ten(value):
    assert check_parallel(value) == value


@pytest.mark.parametrize("value", [0, -1, MAX_PARALLEL + 1])
def test_a_cap_out_of_bounds_is_refused(value):
    with pytest.raises(InvalidTask, match="1 to 10"):
        check_parallel(value)


def test_a_loop_is_found_and_walked_in_order():
    assert loop({1: (), 2: (1,), 3: (2,)}) is None
    assert loop({1: (3,), 2: (1,), 3: (2,)}) == [1, 3, 2, 1]
    assert loop({1: (1,)}) == [1, 1]


def test_waves_survive_a_loop_in_bad_data():
    # Links are checked before they're saved; a loop that got in anyway must not hang the board.
    assert waves([task(1, after=(2,)), task(2, after=(1,)), task(3)])[3] == 1


def test_a_parent_with_no_subtasks_releases_nothing():
    parent = task(31, "in_progress", parent_id=None)
    planned = release(parent, [], set(), on(parent, []))
    assert (planned.start, planned.waits, planned.in_flight) == ([], {}, 0)
