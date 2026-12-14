import dataclasses

import pytest

from naas_abi_core.services.work.projects.adapters.contracts.branch_lister_contract import (
    PROJECT,
    BranchListerContract,
)
from naas_abi_core.services.work.projects.adapters.secondary.source_control_branch_lister import (
    SourceControlBranchLister,
)
from naas_abi_core.services.work.projects.domain.models import BranchesUnavailable
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)

pytestmark = pytest.mark.anyio


class TestSourceControlBranchLister(BranchListerContract):
    @pytest.fixture(params=("acme/web", "github:acme/web"))
    def lister(self, request):
        async def make(branches, answers=True):
            world = SourceControlWorld()
            repository = None
            if branches is not None:
                repository = world.repository(
                    request.param, [b.name for b in branches if b.name != "main"]
                )
            world.source_control.down = not answers
            return _Lister(SourceControlBranchLister(world.source_control), repository)

        return make


class _Lister:
    """The adapter, on the project with the repository the test made (or none)."""

    def __init__(self, adapter: SourceControlBranchLister, repository: str | None):
        self._adapter = adapter
        self._repository = repository

    def _project(self, project):
        return dataclasses.replace(project, repository=self._repository)

    async def branches(self, project):
        return await self._adapter.branches(self._project(project))

    async def fetch(self, project):
        return await self._adapter.fetch(self._project(project))


async def test_a_repository_source_control_lacks_is_a_reason():
    lister = SourceControlBranchLister(SourceControlWorld().source_control)

    with pytest.raises(BranchesUnavailable, match="isn't in source control"):
        await lister.branches(dataclasses.replace(PROJECT, repository="acme/gone"))
