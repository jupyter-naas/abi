import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.adapters.secondary.workflow_view import (
    board_workflow,
)
from naas_abi_core.services.work.board.domain.comes_after import (
    builds_in,
    check_link,
    hold_of,
    is_done,
    lift_note,
    link_note,
    named,
    off_text,
    parse_kind,
    pending,
    unlink_note,
)
from naas_abi_core.services.work.board.domain.models import (
    AfterHold,
    AfterKind,
    InvalidTask,
    Task,
    TaskLink,
)
from naas_abi_core.services.work.workflows.domain.standard import (
    DEFAULT_RECIPES,
    standard,
)

T0 = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
STANDARD = board_workflow(standard(1, 2, DEFAULT_RECIPES, 5))
LABELS = {41: "acme / web", 43: "demo / docs"}
# A workflow whose tasks never land: no column lands.
NEVER_LANDS = dataclasses.replace(
    STANDARD,
    id=9,
    columns=tuple(dataclasses.replace(c, lands=False) for c in STANDARD.columns),
)


def task(task_id: int = 55, stage: str = "ready", **fields) -> Task:
    return Task(
        task_id,
        fields.pop("project_id", 10),
        f"t{task_id}",
        "",
        (),
        stage,
        1.0,
        (),
        T0,
        T0,
        **fields,
    )


def link(
    task_id: int,
    other_id: int,
    kind: AfterKind = AfterKind.STARTS,
    landed: bool = False,
) -> TaskLink:
    return TaskLink(task_id, other_id, kind, T0, landed_at=T0 if landed else None)


def test_a_link_is_starts_after_unless_it_says_lands():
    assert parse_kind(None) is AfterKind.STARTS
    assert parse_kind(" Lands ") is AfterKind.LANDS
    with pytest.raises(
        InvalidTask, match="A link is one of starts, lands, not 'before'"
    ):
        parse_kind("before")


def test_a_task_comes_after_another_of_any_project():
    check_link(task(55, project_id=10), task(41, project_id=20), [])
    check_link(task(55), task(41), [link(55, 41)])  # again, to change its kind


@pytest.mark.parametrize(
    ("mine", "other", "refusal"),
    [
        (task(55), task(55), "#55 can't come after itself"),
        (
            task(57, parent_id=50),
            task(41),
            "#57 is a subtask of #50: link #50 instead, and its subtasks wait with it",
        ),
        (
            task(55),
            task(42, parent_id=41),
            "#42 is a subtask of #41: link #55 to come after #41",
        ),
        (task(55, archived_at=T0), task(41), "#55 is archived: unarchive it first"),
        (
            task(55),
            task(41, archived_at=T0),
            "#41 is archived: a task comes after tasks on the board",
        ),
    ],
)
def test_a_link_joins_two_top_level_tasks_on_the_board(mine, other, refusal):
    with pytest.raises(InvalidTask, match=refusal):
        check_link(mine, other, [])


def test_a_task_comes_after_ten_tasks_at_most():
    links = [link(55, other) for other in range(1, 11)]

    with pytest.raises(
        InvalidTask,
        match="#55 comes after 10 tasks already, the most it may: remove a link first",
    ):
        check_link(task(55), task(41), links)
    check_link(task(55), task(10), links)  # the kind of one it has


def test_a_loop_is_refused_with_the_way_round_whatever_the_kinds():
    # Task 41 (web) starts after 43 (docs), which lands after 55 (paper): 55 can't come after 41.
    links = [link(41, 43), link(43, 55, AfterKind.LANDS)]

    with pytest.raises(
        InvalidTask,
        match="#55 can't come after #41: #41 comes after #43, which comes after #55",
    ):
        check_link(task(55, project_id=30), task(41, project_id=10), links)
    with pytest.raises(
        InvalidTask, match="#43 can't come after #41: #41 comes after #43"
    ):
        check_link(task(43), task(41), links)


def test_where_a_task_builds_is_a_column_with_a_builder():
    assert [
        column.id for column in STANDARD.columns if builds_in(STANDARD, column.id)
    ] == ["in_progress"]


def test_a_starts_after_link_holds_the_build_in_the_column_where_it_builds():
    links = [
        link(55, 43),
        link(55, 41),
        link(55, 44, landed=True),
        link(55, 45, AfterKind.LANDS),
    ]

    assert hold_of(task(stage="in_progress"), STANDARD, links, LABELS) == AfterHold(
        AfterKind.STARTS,
        (41, 43),
        "Waits for #41 (acme / web) and #43 (demo / docs) to land",
    )
    assert hold_of(task(stage="ready"), STANDARD, links, LABELS) is None
    assert hold_of(task(stage="review"), STANDARD, links, LABELS) is None


def test_the_column_that_lands_waits_for_every_link():
    links = [link(55, 41, AfterKind.LANDS), link(55, 43), link(55, 44, landed=True)]

    assert hold_of(task(stage="done"), STANDARD, links, LABELS) == AfterHold(
        AfterKind.LANDS,
        (41, 43),
        "Lands after #41 (acme / web) and #43 (demo / docs)",
    )
    assert (
        hold_of(task(stage="in_progress"), STANDARD, links[:1], LABELS) is None
    )  # lands after only


def test_nothing_holds_a_landing_that_is_off_done_already_or_a_subtask():
    links = [link(55, 41, AfterKind.LANDS)]

    assert hold_of(task(stage="done", lands=False), STANDARD, links, LABELS) is None
    assert hold_of(task(stage="done"), STANDARD, links, LABELS, done=True) is None
    assert hold_of(task(stage="done", parent_id=50), STANDARD, links, LABELS) is None
    assert (
        hold_of(
            task(stage="done"),
            STANDARD,
            [link(55, 41, AfterKind.LANDS, landed=True)],
            LABELS,
        )
        is None
    )


def test_a_task_the_reader_cannot_place_is_named_by_its_number():
    assert named([41, 99], LABELS) == "#41 (acme / web) and #99"
    assert named([41, 43, 99], LABELS) == "#41 (acme / web), #43 (demo / docs) and #99"


def test_a_task_counts_as_landed_once_it_landed_or_reached_its_final_column_with_landing_off():
    assert is_done(task(stage="done", landed=True), STANDARD, landed_work=False)
    assert is_done(task(stage="done"), STANDARD, landed_work=True)  # nothing to land
    assert is_done(task(stage="done", lands=False), STANDARD, landed_work=False)
    assert not is_done(task(stage="done"), STANDARD, landed_work=False)
    assert not is_done(task(stage="qa", lands=False), STANDARD, landed_work=False)
    # On a workflow that never lands, its final column counts as landing off does.
    assert is_done(task(stage="done"), NEVER_LANDS, landed_work=False)
    assert not is_done(task(stage="qa"), NEVER_LANDS, landed_work=False)


def test_pending_links_are_the_ones_not_landed_of_a_kind():
    links = [link(55, 43), link(55, 41, AfterKind.LANDS), link(55, 44, landed=True)]

    assert pending(links) == (41, 43)
    assert pending(links, AfterKind.STARTS) == (43,)


def test_a_task_whose_landing_is_off_says_its_lands_after_links_hold_nothing():
    assert off_text(task(lands=False), [link(55, 41, AfterKind.LANDS)]) == (
        "Landing is off for this task: its lands-after links hold nothing."
    )
    assert off_text(task(lands=False), [link(55, 41)]) is None
    assert off_text(task(), [link(55, 41, AfterKind.LANDS)]) is None


def test_the_notes_say_what_happened_and_what_it_lets_go():
    assert lift_note(41, "landed", AfterKind.STARTS) == "#41 landed: the build starts."
    assert lift_note(41, "landed", AfterKind.LANDS) == "#41 landed: it lands now."
    assert lift_note(41, "landed", None) == "#41 landed."
    assert (
        lift_note(41, "done", AfterKind.STARTS)
        == "#41 is done, with its landing off: the build starts."
    )
    assert (
        lift_note(41, "final", AfterKind.STARTS)
        == "#41 is done, on a workflow that never lands: the build starts."
    )
    assert (
        lift_note(41, "deleted", None)
        == "#41 was deleted without landing, which cuts the link to it."
    )
    assert (
        lift_note(41, "archived", AfterKind.LANDS)
        == "#41 was archived without landing, which cuts the link to it: it lands now."
    )
    # By number alone: a note is kept once for every reader of the task.
    assert (
        link_note("The organisation coordinator", 55, 41, AfterKind.STARTS)
        == "The organisation coordinator linked #55 to come after #41."
    )
    assert (
        link_note("The web coordinator", 56, 41, AfterKind.LANDS)
        == "The web coordinator linked #56 to land after #41."
    )
    assert (
        unlink_note("The organisation coordinator", 55, 41)
        == "The organisation coordinator removed the link that had #55 come after #41."
    )


def test_a_reader_s_links_keep_the_number_of_a_task_they_don_t_see_and_no_title_nor_project():
    """Its hold names it by number alone, the others as they were."""
    from naas_abi_core.services.work.board.domain.comes_after import links_seen

    def link(task_id, project_id):
        return {
            "id": task_id,
            "kind": "starts",
            "landed": False,
            "title": f"T{task_id}",
            "project": f"p{project_id}",
            "project_id": project_id,
        }

    entry = {
        "comes_after": [link(41, 1), link(43, 2)],
        "followed_by": [link(50, 2)],
        "after_hold": {
            "kind": "starts",
            "ids": [41, 43],
            "text": "Waits for #41 (p1) and #43 (p2) to land",
        },
        "after_off": None,
    }
    seen = links_seen(entry, lambda project_id: project_id == 1)

    blank = {
        "kind": "starts",
        "landed": False,
        "title": None,
        "project": None,
        "project_id": None,
    }
    assert seen["comes_after"] == [link(41, 1), {"id": 43, **blank}]
    assert seen["followed_by"] == [{"id": 50, **blank}]
    assert seen["after_hold"]["text"] == "Waits for #41 (p1) and #43 to land"
    assert links_seen({"comes_after": [], "followed_by": []}, lambda _: False) == {
        "comes_after": [],
        "followed_by": [],
    }
    # Written again from what the reader sees, never cut out of the text: a name holding ")" leaks nothing either.
    odd = {**link(43, 2), "project": "acme (old) / web"}
    lands = {
        "comes_after": [odd],
        "followed_by": [],
        "after_hold": {
            "kind": "lands",
            "ids": [43],
            "text": "Lands after #43 (acme (old) / web)",
        },
    }
    assert links_seen(lands, lambda _: False)["after_hold"]["text"] == "Lands after #43"
    assert (
        links_seen(lands, lambda _: True)["after_hold"]["text"]
        == "Lands after #43 (acme (old) / web)"
    )
