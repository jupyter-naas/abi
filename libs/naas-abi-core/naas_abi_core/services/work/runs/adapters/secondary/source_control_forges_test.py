import pytest

from naas_abi_core.services.work.runs.adapters.contracts.forges_contract import (
    BRANCH,
    ForgesContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_landing import (
    SourceControlForges,
)
from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    ForgeInfo,
    PullCheck,
    PullState,
)

pytestmark = pytest.mark.anyio

REPOSITORIES = ("acme/web", "github:acme/web")  # the default forge, a named forge


class OneRepository:
    """`ForgesWorld` on one repository of a `SourceControlWorld`."""

    def __init__(self, world: SourceControlWorld, repository: str) -> None:
        self.world = world
        self.repository = world.repository(repository, ["release"])

    def push(self, branch: str) -> str:
        return self.world.push(self.repository, branch)

    def set_checks(self, number: int, checks: list[PullCheck]) -> None:
        self.world.set_checks(self.repository, number, checks)

    def unreachable(self) -> None:
        self.world.source_control.down = True

    def change_by_hand(self, number: int, state: PullState) -> None:
        self.world.change_by_hand(self.repository, number, state)

    def change_base_by_hand(self, number: int, base: str) -> None:
        self.world.change_base_by_hand(self.repository, number, base)

    def set_conflicting(self, number: int) -> None:
        branch = self.world.proposal(self.repository, number).source_branch
        self.world.conflict(self.repository, branch)

    def refuse_merges(self, reason: str | None) -> None:
        self.world.double(self.repository)[0].refusal = reason

    def pinned(self, number: int) -> str | None:
        return self.world.pinned(self.repository, number)

    def comments(self, number: int) -> list[str]:
        return self.world.comments(self.repository, number)


class TestSourceControlForges(ForgesContract):
    @pytest.fixture(params=REPOSITORIES)
    def world(self, request):
        return OneRepository(SourceControlWorld(), request.param)

    @pytest.fixture
    def forges(self, world):
        return SourceControlForges(world.world.source_control)

    @pytest.fixture
    def repo(self, world):
        return ForgeInfo(world.repository)


@pytest.mark.parametrize("repository", REPOSITORIES)
async def test_an_open_pull_request_s_title_and_body_follow_the_task(repository):
    world = SourceControlWorld()
    world.repository(repository)
    world.push(repository, BRANCH)
    forges = SourceControlForges(world.source_control)
    forge = ForgeInfo(repository)

    first = await forges.open_or_update(forge, BRANCH, "main", "Fix login", "one")
    await forges.open_or_update(forge, BRANCH, "main", "Fix the login", "two")

    proposal = world.proposal(repository, first.number)
    assert (proposal.title, proposal.body) == ("Fix the login", "two")
    assert len(world.proposals(repository)) == 1


async def test_each_forge_keeps_its_own_pull_requests():
    world = SourceControlWorld()
    for repository in REPOSITORIES:
        world.repository(repository)
        world.push(repository, BRANCH)
    forges = SourceControlForges(world.source_control)

    on_default = await forges.open_or_update(
        ForgeInfo("acme/web"), BRANCH, "main", "Fix login", "one"
    )
    world.set_checks("github:acme/web", 1, [PullCheck("lint", CheckState.FAILING)])

    assert on_default.number == 1
    assert world.proposals("github:acme/web") == []
    assert (await forges.pull_request(ForgeInfo("acme/web"), 1)).checks == ()
