import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_retarget_git import (
    InMemoryRetargetGit as Git,
)
from naas_abi_core.services.work.runs.domain.models import RetargetRefused, RetargetSpec
from naas_abi_core.services.work.runs.domain.retargeter import Retargeter

pytestmark = pytest.mark.anyio

PROJECT = 2


async def test_an_accepted_change_writes_only_the_work_branches_it_still_has():
    git = Git({"main": None, "release": None, "work/55-a": "main"})

    await Retargeter(git).retarget(
        RetargetSpec(PROJECT, "main", "release", ("work/55-a", "work/56-gone"))
    )

    assert git.calls == [("remember", "work/55-a", "release")]


async def test_git_failing_partway_puts_back_the_branches_it_told_with_their_remote_branch():
    """The board hears a failure, and undoes nothing."""

    class Failing(Git):
        async def cut_remote(self, repo, branch):
            return "origin/main"

        async def remember_base(self, repo, branch, base, remote=None):
            if branch == "work/56-b" and base == "release":
                raise RetargetRefused("git config failed: could not lock config file")
            self.calls.append(("remember", branch, base, remote))
            self.branches[branch] = base

    git = Failing(
        {"main": None, "release": None, "work/55-a": "main", "work/56-b": "main"}
    )

    with pytest.raises(RetargetRefused, match="could not lock"):
        await Retargeter(git).retarget(
            RetargetSpec(PROJECT, "main", "release", ("work/55-a", "work/56-b"))
        )

    assert git.calls == [
        ("remember", "work/55-a", "release", None),
        ("remember", "work/55-a", "main", "origin/main"),
        ("remember", "work/56-b", "main", "origin/main"),
    ]


@pytest.mark.parametrize(
    "fails", ["cut_remote", "remember_base", "merge_base", "has_branch"]
)
async def test_a_branch_made_for_a_change_that_fails_goes_even_when_putting_back_fails_too(
    fails,
):
    """The board hears a failure and undoes nothing, so a branch left made would be found by the next "create" with
    the same name."""

    class Failing(Git):
        async def has_branch(self, repo, branch):
            if fails == "has_branch" and branch == "work/55-a":
                raise RetargetRefused("git rev-parse failed")
            return await super().has_branch(repo, branch)

        async def cut_remote(self, repo, branch):
            if fails == "cut_remote":
                raise RetargetRefused("git config failed")

        async def merge_base(self, repo, branch, other):
            if fails == "merge_base":
                raise RetargetRefused("git merge-base failed")
            return "5ta7t"

        async def remember_base(self, repo, branch, base, remote=None):
            if fails == "remember_base":
                raise RetargetRefused("git config failed: could not lock config file")
            await super().remember_base(repo, branch, base, remote)

    git = Failing({"main": None, "work/55-a": "main"})

    with pytest.raises(RetargetRefused, match="failed"):
        await Retargeter(git).retarget(
            RetargetSpec(PROJECT, "main", "feat/new", ("work/55-a",), create=True)
        )

    assert (
        "delete",
        "feat/new",
        "c0ffee",
    ) in git.calls and "feat/new" not in git.branches
    assert git.branches["work/55-a"] == "main"


async def test_a_name_that_isn_t_a_branch_touches_nothing():
    git = Git({"main": None, "work/55-a": "main"})

    with pytest.raises(
        RetargetRefused, match="isn't a branch the work service can land on"
    ):
        await Retargeter(git).retarget(
            RetargetSpec(PROJECT, "main", "-x", ("work/55-a",), create=True)
        )

    assert git.calls == []


async def test_undo_puts_back_only_the_branches_that_remember_the_change():
    git = Git(
        {
            "main": None,
            "feat/new": None,
            "work/55-a": "feat/new",
            "work/56-b": "develop",
        }
    )

    await Retargeter(git).retarget(
        RetargetSpec(
            PROJECT,
            "main",
            "feat/new",
            ("work/55-a", "work/56-b"),
            undo=True,
            made="c0ffee",
        )
    )

    assert git.calls == [
        ("remember", "work/55-a", "main"),
        ("delete", "feat/new", "c0ffee"),
    ]


async def test_undo_without_a_branch_made_deletes_nothing():
    git = Git({"main": None, "release": None, "work/55-a": "release"})

    await Retargeter(git).retarget(
        RetargetSpec(PROJECT, "main", "release", ("work/55-a",), undo=True)
    )

    assert git.calls == [("remember", "work/55-a", "main")]
