import json
from pathlib import Path

import pytest

from naas_abi_core.services.work.branches import (
    MAX_BRANCH,
    branch_name,
    choosable_branch,
    head_remote,
    named_for,
    new_branch_name,
    new_branch_refusal,
    plain_branch,
    remote_of,
    slug,
    target_refusal,
    task_branch,
)

# A client's New task dialog shows the same name as its placeholder: both read these cases.
CASES = json.loads(Path(__file__).with_name("branch_cases.json").read_text())


@pytest.mark.parametrize(
    "name", ["main", "release/2.3", "origin/release-2.3", "v1.2_rc-3", "a" * MAX_BRANCH]
)
def test_plain_names_are_taken_as_they_are(name):
    assert plain_branch(name)


@pytest.mark.parametrize(
    "name",
    [
        "",
        "main\n",
        "-f",
        ".hidden",
        "a..b",
        "a b",
        "x/",
        "x.",
        "x.lock",
        "a.lock/b",
        "a//b",
        "a/.b",
        "@{u}",
        "ma~in",
        "a" * (MAX_BRANCH + 1),
    ],
)
def test_names_git_would_need_quoting_for_are_not(name):
    assert not plain_branch(name)


@pytest.mark.parametrize(
    "name", ["work/4-fix-login", "origin/work/7-docs", "upstream/work/7-docs"]
)
def test_branches_made_for_tasks_and_their_remote_copies_are_task_branches(name):
    assert task_branch(name)
    assert not choosable_branch(name)


def test_a_task_lands_on_a_plain_branch_no_task_owns():
    names = ("main", "origin/release-2.3", "a b", "workish", "team/work/infra")
    assert [choosable_branch(name) for name in names] == [True, True, False, True, True]


def test_a_remote_s_copy_of_a_task_branch_is_one_for_the_remotes_named():
    assert task_branch("my/fork/work/7-docs", remotes=("my/fork",))
    assert not task_branch("team/work/infra", remotes=("origin", "my/fork"))
    assert not choosable_branch("fork/work/7-docs", remotes=("fork",))


def test_a_task_s_branch_is_named_after_its_number_and_title():
    assert (
        branch_name(12, "Fix the login redirect!") == "work/12-fix-the-login-redirect"
    )
    assert branch_name(3, "Écrire la doc — v2") == "work/3-ecrire-la-doc-v2"
    assert branch_name(4, "!!!") == "work/4-task"
    assert len(slug("x" * 100)) <= 40


def test_a_branch_named_for_a_task_starts_with_its_number_whatever_its_title():
    assert named_for("work/31-subtasks", 31)
    assert named_for(branch_name(31, "Renamed since"), 31)
    assert not named_for("work/310-other", 31)
    assert not named_for("work/32-sibling", 31)
    assert not named_for("origin/work/31-subtasks", 31)
    assert not named_for("work/31-a..b", 31)


@pytest.mark.parametrize("case", CASES["slug"], ids=lambda case: case["name"])
def test_a_title_s_slug(case):
    assert slug(case["title"]) == case["expected"]


@pytest.mark.parametrize(
    "case", CASES["new_branch_name"], ids=lambda case: case["name"]
)
def test_a_new_branch_left_unnamed_is_named_after_the_task_s_number_and_title(case):
    assert new_branch_name(case["number"], case["title"]) == case["expected"]


@pytest.mark.parametrize("case", CASES["new_branch"], ids=lambda case: case["name"])
def test_a_new_branch_s_name_is_plain_no_task_s_and_starts_with_no_remote(case):
    assert new_branch_refusal(case["branch"]) == case["error"]


def test_a_new_branch_may_not_start_with_a_remote_the_repository_names():
    assert new_branch_refusal("fork/fix", remotes=("fork",)) == (
        "fork/fix starts with the remote fork: name the new branch without it, as the work service pushes it there itself."
    )
    assert new_branch_refusal("origin/fix", remotes=("fork",)) is None


def test_the_remote_a_branch_name_starts_with():
    assert remote_of("origin/release") == "origin"
    assert remote_of("my/fork/x", remotes=("my", "my/fork")) == "my/fork"
    assert remote_of("release") is None
    assert remote_of("originals/x") is None


def test_the_remote_whose_default_branch_tasks_land_on_is_origin_else_the_only_one():
    assert head_remote(("fork", "origin")) == "origin"
    assert head_remote(("upstream",)) == "upstream"
    assert head_remote(("fork", "upstream")) is None  # which one would be a guess
    assert head_remote(()) is None


def test_a_branch_a_task_lands_on_is_plain_and_no_task_s():
    assert target_refusal("release/2.3") is None
    assert target_refusal("origin/main") is None
    assert (
        target_refusal("a b")
        == "'a b' isn't a branch a task can land on: use letters, digits, '.', '_', '/' and '-'."
    )
    assert (
        target_refusal("work/4-fix")
        == "work/4-fix belongs to a task, and goes when that task lands: choose another branch to land on."
    )
