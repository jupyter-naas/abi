from dataclasses import replace
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.changes_place import changes_place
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


def place(task=TASK, build=BUILD, opened=None, landing=None):
    return changes_place(task, build, opened, landing)


def test_a_build_is_its_branch_against_the_base_it_was_cut_from():
    assert place() == ChangesPlace("work/12-fix-login", "main")


def test_a_subtask_is_compared_with_its_family_branch_as_its_build_recorded_it():
    family = "work/11-job"
    subtask = replace(TASK, parent_id=11, base=family, family_branch=family)

    assert place(subtask, replace(BUILD, base=family)).base == family


def test_a_build_that_recorded_no_base_falls_back_on_the_base_the_board_resolved():
    assert (
        place(replace(TASK, base="release"), replace(BUILD, base=None)).base
        == "release"
    )


def test_a_build_with_no_base_anywhere_has_nothing_to_compare():
    with pytest.raises(NoChanges, match="didn't record the branch") as none:
        place(build=replace(BUILD, base=None))
    assert none.value.kind == "nothing"


def test_a_parent_in_final_review_is_its_family_branch_against_its_base():
    family = "work/11-job"
    parent = replace(TASK, id=11, subtasks=(12, 13), family_branch=family, base="main")
    opened = replace(BUILD, task_id=11, branch=family, base=None)

    assert place(parent, None, opened) == ChangesPlace(family, "main")


def test_a_build_cut_from_its_base_s_remote_branch_is_compared_with_that():
    """The local main may be behind origin/main."""
    assert place(build=replace(BUILD, base_remote="origin/main")).base == "origin/main"
    # A build that recorded no base reads the task's, with the remote branch the task recorded with it.
    task = replace(TASK, base="main", base_remote="origin/main")
    assert place(task, replace(BUILD, base=None)).base == "origin/main"
    # One that recorded the base with no remote branch was cut from the local branch: the sandbox says so.
    assert place(task).base == "main"


def test_a_parent_s_family_branch_cut_from_its_base_s_remote_branch_is_compared_with_that():
    family = "work/11-job"
    parent = replace(
        TASK,
        id=11,
        subtasks=(12, 13),
        family_branch=family,
        base="main",
        base_remote="origin/main",
    )
    opened = replace(BUILD, task_id=11, branch=family, base=None)

    assert place(parent, None, opened).base == "origin/main"
    # Not the one the task recorded.
    assert place(parent, None, replace(opened, base="develop")).base == "develop"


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


def test_a_task_built_on_a_repository_since_it_finished_with_nothing_to_land_shows_its_changes():
    finished = TaskLanding(
        12, 1, LandingStatus.LANDED, "work/12-fix-login", T1, nothing=NO_REPOSITORY
    )
    failed = replace(finished, status=LandingStatus.FAILED, nothing=None)

    for landing in (finished, failed):
        shown = place(build=replace(BUILD, cloned=True), landing=landing)
        assert shown == ChangesPlace("work/12-fix-login", "main")


def test_work_that_was_discarded_after_the_build_has_no_branch_left():
    landing = TaskLanding(12, 1, LandingStatus.DISCARDED, "work/12-fix-login", T1)

    with pytest.raises(NoChanges) as none:
        place(landing=landing)
    assert none.value.kind == "gone"
    # A build made after it.
    earlier = replace(landing, started_at=T0.replace(minute=0, hour=8))
    assert place(landing=earlier).branch == "work/12-fix-login"
