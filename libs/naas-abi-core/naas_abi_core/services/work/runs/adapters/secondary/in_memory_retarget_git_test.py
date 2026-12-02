import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_retarget_git import (
    InMemoryRetargetGit,
)
from naas_abi_core.services.work.runs.domain.models import Checkout

pytestmark = pytest.mark.anyio

REPO = Checkout(1)


async def test_branches_remember_their_base_and_the_remote_branch_they_were_cut_from():
    git = InMemoryRetargetGit({"main": None, "work/12-x": "main"})

    await git.remember_base(REPO, "work/12-x", "release", "origin/release")

    assert await git.cut_from(REPO, "work/12-x") == "release"
    assert await git.cut_remote(REPO, "work/12-x") == "origin/release"
    assert git.calls == [("remember", "work/12-x", "release")]


async def test_branches_are_made_tracked_and_deleted():
    git = InMemoryRetargetGit({"main": None}, remote_branches={"origin/release"})

    assert await git.has_remote_branch(REPO, "origin/release")
    await git.track(REPO, "release", "origin/release")
    await git.create_branch(REPO, "feat/new", "main")
    await git.delete_branch(REPO, "feat/new", "c0ffee")

    assert (
        await git.has_branch(REPO, "release"),
        await git.has_branch(REPO, "feat/new"),
    ) == (True, False)
    assert await git.remotes(REPO) == ("origin",)


async def test_every_commit_is_held_but_those_it_was_told_of():
    git = InMemoryRetargetGit({"main": None}, unheld={"dead"})

    assert await git.holds(REPO, "main", "c0ffee")
    assert not await git.holds(REPO, "main", "dead")
