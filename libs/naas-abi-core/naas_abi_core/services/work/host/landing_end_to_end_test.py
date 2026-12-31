"""A task lands from end to end, on a project whose repository is on the default forge and on one whose repository is
on a forge named `github`, both in memory: the scenarios of `tests/landing_world.py` (the work host with IAM, the
`agent_session` service with the fake ACP agent, and `source_control`, wired as the engine wires them). On the SQLite
and the PostgreSQL document adapters.

- Ready → In progress (the build pushes) → Review → Security → QA (the pull request opens) → a round with a line
  comment (the task goes back; the builder is told the note and the round's head) → a new push → QA (the pull request
  shows it) → Done: merged, pinned to the head that was reviewed; the branch is deleted; the task has landed.
- The pull request, its merge and its merge commit are the person's on a forge where they have an account; else the
  forge's own account opens it, and its text names them.
- The QA helper still works at the move to Done (its turn holds): leaving QA winds it down and stops it, and Done
  lands the task once it stopped.
- A push after QA (the review) and before Done: Done finds a head that was not reviewed, nothing merges, and the task
  says why. A Retry refuses again; once the task went through QA again, Done lands the new head.
- A push while Done lands the task, after the head was read: the forge refuses the merge pinned to the old head,
  nothing merges, and the task says why. A Retry refuses too; once the task went through QA again, Done lands the new
  head.
- A task that lands on a new branch, with a push after QA: Done merges nothing onto the new branch and says why; a
  Retry refuses again; once the task went through QA again, the new branch holds the new head, and Done lands it.
- A pull request merged by hand on the forge while the task is in QA: the task lands, and its branch stays, with a note
  that says why (the work service's account only reads the forge).
- A read of the pull request that IAM refuses: the record says so, and nothing else changes.
- A task split in two: the first subtask makes the family branch, the second is cut from it, and the parent lands both
  on `main`, or on a new branch whose pull request stays open.
- A project that names no repository: a task alone, two subtasks and their parent finish with nothing to land.
- A project that names no branch, on the default branch of its repository: a task alone, a split task and a task on a
  new branch land as in a project that names it. A task lands where it was built when the default changes later. While
  the forge does not answer, the build fails once and says why; a new start works when it answers again.
- A build that moves on through its tool before it pushed: refused, with what to do; once it pushed, it moves on.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.tests.landing_world import (
    MAIN,
    InMemoryForge,
    World,
    a_branch_its_owner_may_not_list_stops_no_build,
    a_build_moves_on_once_its_work_is_pushed,
    a_first_subtask_is_reviewed_before_its_branch_is_pushed,
    a_new_branch_task_with_a_push_after_the_review_merges_nothing,
    a_parent_whose_project_names_a_repository_later_is_built_again,
    a_push_after_the_read_merges_nothing,
    a_push_after_the_review_merges_nothing,
    a_refused_read_decides_nothing,
    a_repository_named_later_takes_the_work_of_a_new_build,
    a_review_compares_with_what_its_build_was_cut_from,
    a_split_task_lands_through_its_family_branch,
    landing_world,
    lands_after_a_merge_by_hand,
    lands_after_a_review_round,
    lands_once_the_qa_helper_stopped,
    lands_where_it_was_built_after_the_default_changes,
    project_on,
    the_forge_shows_who_opened_and_who_merged_it,
    with_no_repository_tasks_finish_with_nothing_to_land,
)
from naas_abi_core.services.work.WorkPorts import NewTask


@pytest.fixture(params=("acme/web", "github:acme/web"), ids=("default", "named"))
def repository(request) -> str:
    return request.param


@pytest.fixture
def world(work_store, object_storage, tmp_path) -> Iterator[World]:
    forges = SourceControlWorld()
    with landing_world(
        work_store,
        object_storage,
        tmp_path,
        forges.source_control,
        InMemoryForge(forges),
    ) as world:
        yield world


def test_a_task_lands_through_its_pull_request_after_a_review_round(
    world: World, repository: str
):
    lands_after_a_review_round(world, repository)


@pytest.mark.parametrize("forge_user", [True, False], ids=["a user", "no user"])
def test_the_forge_shows_who_opened_and_who_merged_a_task(
    world: World, repository: str, forge_user: bool
):
    the_forge_shows_who_opened_and_who_merged_it(world, repository, forge_user)


def test_a_qa_helper_still_working_at_done_stops_and_the_task_lands(
    world: World, repository: str
):
    lands_once_the_qa_helper_stopped(world, repository)


def test_a_task_lands_after_a_merge_by_hand_and_its_branch_stays(
    world: World, repository: str
):
    lands_after_a_merge_by_hand(world, repository)


def test_a_refused_read_of_the_pull_request_decides_nothing(
    world: World, repository: str
):
    a_refused_read_decides_nothing(world, repository)


def test_a_push_after_the_head_was_read_merges_nothing_and_the_task_says_why(
    world: World, repository: str
):
    a_push_after_the_read_merges_nothing(world, repository)


def test_a_push_after_the_review_merges_nothing_until_the_task_goes_through_qa_again(
    world: World, repository: str
):
    a_push_after_the_review_merges_nothing(world, repository)


def test_a_new_branch_task_with_a_push_after_the_review_merges_nothing_until_it_goes_through_qa_again(
    world: World, repository: str
):
    a_new_branch_task_with_a_push_after_the_review_merges_nothing(world, repository)


def test_a_build_moves_on_once_its_work_is_pushed(world: World, repository: str):
    a_build_moves_on_once_its_work_is_pushed(world, repository)


def test_a_branch_the_session_s_owner_may_not_list_stops_no_build(
    world: World, repository: str
):
    a_branch_its_owner_may_not_list_stops_no_build(world, repository)


def test_a_review_compares_with_what_its_build_was_cut_from(
    world: World, repository: str
):
    a_review_compares_with_what_its_build_was_cut_from(world, repository)


@pytest.mark.parametrize("new_branch", [False, True], ids=["on main", "on a new one"])
def test_a_split_task_lands_through_its_family_branch(
    world: World, repository: str, new_branch: bool
):
    a_split_task_lands_through_its_family_branch(world, repository, new_branch)


def test_a_task_of_a_project_that_names_no_branch_lands_on_the_default_one(
    world: World, repository: str
):
    world.names_branch = False
    lands_after_a_review_round(world, repository)


# One forge is enough from here: the test above reads the default branch of each.
@pytest.mark.parametrize("repository", ["acme/web"])
@pytest.mark.parametrize("new_branch", [False, True], ids=["on main", "on a new one"])
def test_a_split_task_of_a_project_that_names_no_branch_lands(
    world: World, repository: str, new_branch: bool
):
    world.names_branch = False
    a_split_task_lands_through_its_family_branch(world, repository, new_branch)


@pytest.mark.parametrize("repository", ["acme/web"])
def test_a_task_on_a_new_branch_of_a_project_that_names_none_lands(
    world: World, repository: str
):
    world.names_branch = False
    a_new_branch_task_with_a_push_after_the_review_merges_nothing(world, repository)


@pytest.mark.parametrize("repository", ["acme/web"])
def test_a_task_lands_where_it_was_built_after_the_default_branch_changes(
    world: World, repository: str
):
    lands_where_it_was_built_after_the_default_changes(world, repository)


@pytest.mark.parametrize("repository", ["acme/web"])
def test_a_build_fails_once_while_the_forge_does_not_name_its_default_branch(
    world: World, repository: str
):
    world.names_branch = False
    project_id = project_on(world, repository)
    assert isinstance(world.forge, InMemoryForge)
    with world.as_ada():
        task_id = world.work.create_task(project_id, NewTask("Login", stage="ready")).id

    world.forge.world.unreachable()
    world.move(task_id, "in_progress")
    world.host.run_settled()

    with world.as_ada():
        [failed] = world.work.get_task(task_id).runs
    assert (failed.status, world.base(task_id)) == ("failed", None)
    assert f"the default branch of {repository} is not known" in (failed.error or "")

    world.forge.world.unreachable(False)
    with world.as_ada():
        world.work.start_run(task_id, "build")
    world.working(task_id)
    assert world.base(task_id) == MAIN


def test_with_no_repository_tasks_and_a_family_finish_with_nothing_to_land(
    world: World,
):
    with_no_repository_tasks_finish_with_nothing_to_land(world)


def test_a_first_subtask_is_reviewed_before_its_branch_is_pushed(
    world: World, repository: str
):
    a_first_subtask_is_reviewed_before_its_branch_is_pushed(world, repository)


def test_a_repository_named_later_takes_the_work_of_a_new_build(
    world: World, repository: str
):
    a_repository_named_later_takes_the_work_of_a_new_build(world, repository)


def test_a_parent_whose_project_names_a_repository_later_is_built_again(
    world: World, repository: str
):
    a_parent_whose_project_names_a_repository_later_is_built_again(world, repository)
