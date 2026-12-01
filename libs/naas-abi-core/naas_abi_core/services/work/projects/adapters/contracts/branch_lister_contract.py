"""Generic tests every BranchLister adapter must pass. Subclass and provide a `lister` fixture: an async function taking
the branches of the repository of project `PROJECT` (None: no repository), whether it answers, and the reason a fetch
fails (None: it works), and returning the adapter."""

import pytest

from naas_abi_core.services.work.projects.domain.models import (
    Branch,
    BranchesUnavailable,
    Project,
    RepositoryUnreachable,
)

PROJECT = Project(7, "w1", "web")
BRANCHES = (
    Branch("main", checked_out=True, default=True),
    Branch("origin/release", remote="origin"),
)


class BranchListerContract:
    async def test_the_repository_s_branches(self, lister):
        assert await (await lister(BRANCHES)).branches(PROJECT) == BRANCHES

    async def test_no_repository_is_a_reason(self, lister):
        with pytest.raises(BranchesUnavailable):
            await (await lister(None)).branches(PROJECT)

    async def test_a_repository_that_does_not_answer(self, lister):
        adapter = await lister(BRANCHES, answers=False)

        with pytest.raises(RepositoryUnreachable):
            await adapter.branches(PROJECT)
        with pytest.raises(RepositoryUnreachable):
            await adapter.fetch(PROJECT)

    async def test_a_fetch_that_fails_says_why(self, lister):
        adapter = await lister(BRANCHES, failing="origin can't be reached.")

        with pytest.raises(BranchesUnavailable, match="origin can't be reached"):
            await adapter.fetch(PROJECT)
        assert await adapter.branches(PROJECT) == BRANCHES
