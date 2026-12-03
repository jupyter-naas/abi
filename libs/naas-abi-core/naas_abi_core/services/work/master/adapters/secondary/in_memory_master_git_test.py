import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_git_contract import (
    MasterGitContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_git import (
    InMemoryMasterGit,
)
from naas_abi_core.services.work.master.domain.models import GitResult, GitRun, Place

pytestmark = pytest.mark.anyio


class TestInMemoryMasterGit(MasterGitContract):
    @pytest.fixture
    def make(self):
        def build(available: bool = True) -> InMemoryMasterGit:
            git = InMemoryMasterGit(
                (1, 2), {("branch", "--list"): GitResult(0, "* main\n")}
            )
            git.available = available
            return git

        return build


async def test_it_records_each_run_with_its_place():
    git = InMemoryMasterGit()
    place = Place(1, None, "project web's checkout")

    await git.run(place, GitRun(("status",), read=True))

    assert git.runs == [(place, GitRun(("status",), read=True))]
