from datetime import UTC, datetime

from naas_abi_core.services.work.board.domain.models import Retarget, Retargeted, Task
from naas_abi_core.services.work.board.domain.retarget import (
    moved_note,
    refused_meanwhile,
)

T0 = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)


def task(task_id: int, base: str | None = "main", parent_id: int | None = None) -> Task:
    return Task(
        task_id,
        2,
        "Permissions",
        "",
        (),
        "security",
        1.0,
        (),
        T0,
        T0,
        base=base,
        parent_id=parent_id,
    )


def test_a_single_task_s_note_says_where_rebases_go_now():
    note = moved_note(
        Retarget(12, 2, "main", "release-2.3"),
        Retargeted("release-2.3"),
        task(12),
        task(12),
    )

    assert note == (
        "The branch this task lands on changed from `main` to `release-2.3`. Rebase onto `release-2.3` from now on "
        "(`git rebase release-2.3`), never onto `main`: notes written before this one that name `main` are out of date. "
        "Nothing was rewritten: the next landing replays its commits onto `release-2.3`."
    )


def test_it_names_the_local_branch_of_one_only_a_remote_had():
    note = moved_note(
        Retarget(12, 2, "main", "origin/release-2.3"),
        Retargeted("release-2.3", made="abc"),
        task(12),
        task(12),
    )

    assert "to `release-2.3`" in note and "origin/" not in note
    assert "new local branch" not in note  # it tracks its remote


def test_a_new_branch_says_it_isn_t_pushed():
    note = moved_note(
        Retarget(12, 2, "main", "feat/new", create=True),
        Retargeted("feat/new", made="abc"),
        task(12),
        task(12),
    )

    assert note.endswith(
        " `feat/new` is a new local branch, made at `main`'s commit: it tracks no remote, so landings on it aren't pushed."
    )


def test_a_family_from_before_family_branches_tells_its_parent_and_its_subtasks():
    change = Retarget(44, 2, "main", "feat/permission-system", subtask_ids=(55,))
    parent, sub = task(44), task(55, parent_id=44)

    assert moved_note(
        change, Retargeted("feat/permission-system"), parent, parent
    ).startswith(
        "The branch this family lands on changed from `main` to `feat/permission-system`: each subtask lands there now."
    )
    assert moved_note(
        change, Retargeted("feat/permission-system"), sub, parent
    ).startswith(
        "The branch #44's family lands on changed from `main` to `feat/permission-system`. Rebase onto"
    )


def test_a_family_branch_s_parent_rebases_the_family_branch():
    change = Retarget(
        31, 2, "main", "feat/x", family_branch="work/31-big-job", subtask_ids=(32,)
    )

    note = moved_note(change, Retargeted("feat/x"), task(31), task(31))

    assert "Subtasks still land on the family branch `work/31-big-job`" in note
    assert (
        "Rebase the family branch onto `feat/x` from now on, never onto `main`" in note
    )


def test_a_change_saved_too_late_says_what_moved():
    change = Retarget(
        44,
        2,
        "main",
        "release",
        subtask_ids=(55, 56),
        subtask_states=((55, "main", False), (56, None, False)),
    )
    built = Retarget(
        44,
        2,
        "main",
        "release",
        subtask_ids=(55, 56),
        subtask_states=((55, "main", False), (56, "main", False)),
    )
    landed = Retarget(
        44,
        2,
        "main",
        "release",
        subtask_ids=(55, 56),
        subtask_states=((55, "main", True), (56, None, False)),
    )

    assert (
        refused_meanwhile(change, change, task(44, base="develop"))
        == "Its branch changed to develop meanwhile: choose the branch again."
    )
    assert (
        refused_meanwhile(change, built, task(44))
        == "A build in its family started meanwhile: choose the branch again."
    )
    assert refused_meanwhile(change, landed, task(44)) == (
        "#55 landed meanwhile: choose the branch again, so its sandbox checks the work it landed."
    )
