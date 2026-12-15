"""Generic tests every BranchLister adapter must pass. Subclass and provide a `lister` fixture: an async function taking
the branches of the repository of project `PROJECT` (None: the project names no repository) and whether it answers,
and returning the adapter."""

import pytest

from naas_abi_core.services.work.projects.domain.models import (
    Branch,
    BranchesUnavailable,
    Project,
    RepositoryUnreachable,
)

PROJECT = Project(7, "w1", "web", repository="acme/web")
BRANCHES = (Branch("main"), Branch("release"))


class BranchListerContract:
    async def test_the_repository_s_branches(self, lister):
        assert set(await (await lister(BRANCHES)).branches(PROJECT)) == set(BRANCHES)

    async def test_no_repository_is_a_reason(self, lister):
        with pytest.raises(BranchesUnavailable):
            await (await lister(None)).branches(PROJECT)

    async def test_a_repository_that_does_not_answer(self, lister):
        adapter = await lister(BRANCHES, answers=False)

        with pytest.raises(RepositoryUnreachable):
            await adapter.branches(PROJECT)
        with pytest.raises(RepositoryUnreachable):
            await adapter.fetch(PROJECT)

    async def test_a_fetch_leaves_the_branches_as_the_repository_has_them(self, lister):
        adapter = await lister(BRANCHES)

        await adapter.fetch(PROJECT)

        assert set(await adapter.branches(PROJECT)) == set(BRANCHES)
