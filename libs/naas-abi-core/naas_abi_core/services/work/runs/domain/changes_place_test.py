from dataclasses import replace
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.builds import cut_from
from naas_abi_core.services.work.runs.domain.changes_place import (
    changes_place,
    remote_for,
)
from naas_abi_core.services.work.runs.domain.models import (
    NO_REPOSITORY,
    ChangesPlace,
    LandingStatus,
    NoChanges,
    Role,
    Run,
    RunStatus,
    TaskInfo,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
T1 = datetime(2026, 10, 12, 9, 5, tzinfo=UTC)
STANDARD, _ = seeded()
TASK = TaskInfo(12, 10, "Fix login", "", (), {}, stage="review", workflow=STANDARD)
BUILD = Run(
    "b1",
    12,
    10,
    Role.BUILDS,
    AgentPreset("claude"),
    RunStatus.STOPPED,
    T0,
    "in_progress",
    "build",
    branch="work/12-fix-login",
    session_id="s-1",
    base="main",
)


FAMILY = "work/11-job"
PARENT = replace(TASK, id=11, subtasks=(12, 13), family_branch=FAMILY, base="main")
ON_FAMILY = replace(BUILD, task_id=11, branch=FAMILY)


def place(
    task=TASK, build=BUILD, opened=None, landing=None, parent=None, default="main"
):
    return changes_place(task, build, opened, landing, cut_from(task, parent, default))


def on_new_branch(task):
    """`task`, which lands on the new branch `big`, made from `develop`."""
    return replace(task, base="big", target="big", new_branch=True, new_from="develop")


def test_a_build_is_its_branch_against_the_branch_it_was_cut_from():
    assert place() == ChangesPlace("work/12-fix-login", ("main",))
    assert place(replace(TASK, base="release")).cut_from == ("release",)


def test_a_subtask_is_compared_with_its_family_branch_else_with_where_that_is_cut():
    subtask = replace(TASK, parent_id=11, base=FAMILY, family_branch=FAMILY)
    build = replace(BUILD, base=FAMILY)

    develop = replace(PARENT, base="develop")
    assert place(subtask, build, parent=develop).cut_from == (FAMILY, "develop")
    # The whole job lands on a new branch: the family branch is cut from the one that is made from.
    new = on_new_branch(PARENT)
    assert place(subtask, build, parent=new).cut_from == (FAMILY, "develop")


def test_a_task_on_a_new_branch_is_compared_with_the_branch_that_one_is_made_from():
    """Its build recorded the new branch as its base: the repository has it only in QA, at the task's own head."""
    found = place(on_new_branch(TASK), replace(BUILD, base="big"))

    assert found == ChangesPlace("work/12-fix-login", ("develop",))


def test_the_repository_s_own_default_branch_has_no_name_to_compare_with():
    assert place(default=None).cut_from == ()
    subtask = replace(TASK, parent_id=11, base=FAMILY, family_branch=FAMILY)
    parent = replace(PARENT, base=None)
    assert place(subtask, parent=parent, default=None).cut_from == (FAMILY,)


def test_a_build_that_recorded_no_base_falls_back_on_the_base_the_board_resolved():
    found = place(replace(TASK, base="release"), replace(BUILD, base=None))

    assert found.cut_from == ("release",)


def test_a_build_with_no_base_anywhere_has_nothing_to_compare():
    with pytest.raises(NoChanges, match="didn't record the branch") as none:
        place(build=replace(BUILD, base=None))
    assert none.value.kind == "nothing"


def test_a_parent_in_final_review_is_its_family_branch_against_where_that_was_cut():
    opened = replace(ON_FAMILY, base=None)

    assert place(PARENT, None, opened) == ChangesPlace(FAMILY, ("main",))
    # One built again works on the family branch.
    assert place(PARENT, ON_FAMILY) == ChangesPlace(FAMILY, ("main",))


def test_a_parent_on_a_new_branch_is_compared_with_the_branch_that_one_is_made_from():
    opened = replace(ON_FAMILY, base="big")

    found = place(on_new_branch(PARENT), None, opened)

    assert found == ChangesPlace(FAMILY, ("develop",))


def test_a_session_s_remote_branch_is_the_one_it_recorded_with_the_base_else_the_task_s():
    """The local main may be behind origin/main."""
    task = replace(TASK, base="main", base_remote="origin/main")
    assert remote_for("main", replace(BUILD, base_remote="origin/main"), TASK) == (
        "origin/main"
    )
    # One that recorded no base reads the task's.
    assert remote_for("main", replace(BUILD, base=None), task) == "origin/main"
    # One that recorded the base with no remote branch was cut from the local branch: the sandbox says so.
    assert remote_for("main", BUILD, task) is None
    # Another base than the task's.
    assert remote_for("develop", replace(BUILD, base=None), task) is None


def test_a_task_nothing_was_built_for_has_no_branch_yet():
    with pytest.raises(NoChanges, match="no branch") as none:
        place(build=None)
    assert none.value.kind == "nothing"


def test_a_parent_whose_family_branch_nobody_opened_has_none_yet():
    parent = replace(TASK, id=11, subtasks=(12,), family_branch="work/11-job")

    with pytest.raises(NoChanges) as none:
        place(parent, None, None)
    assert none.value.kind == "nothing"


def test_a_landed_task_names_the_commit_it_landed():
    landing = TaskLanding(
        12, 1, LandingStatus.LANDED, "work/12-fix-login", T1, commit="f" * 40
    )

    with pytest.raises(NoChanges) as none:
        place(replace(TASK, landed=True), landing=landing)
    assert (none.value.kind, none.value.commit) == ("landed", "f" * 40)


def test_a_task_with_nothing_to_land_says_that_its_work_is_on_no_branch():
    landing = TaskLanding(
        12, 1, LandingStatus.LANDED, "work/12-fix-login", T1, nothing=NO_REPOSITORY
    )

    with pytest.raises(NoChanges, match="only in its sandbox and files") as none:
        place(build=replace(BUILD, base=None, cloned=False), landing=landing)
    assert (none.value.kind, none.value.commit) == (NO_REPOSITORY, None)


def test_work_that_was_discarded_after_the_build_has_no_branch_left():
    landing = TaskLanding(12, 1, LandingStatus.DISCARDED, "work/12-fix-login", T1)

    with pytest.raises(NoChanges) as none:
        place(landing=landing)
    assert none.value.kind == "gone"
    # A build made after it.
    earlier = replace(landing, started_at=T0.replace(minute=0, hour=8))
    assert place(landing=earlier).branch == "work/12-fix-login"
