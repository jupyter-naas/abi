import pytest

from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.source_control.adapters.secondary.GitLabAdapter import (
    GitLabAdapter,
)
from naas_abi_core.services.work.runs.adapters.contracts.forges_contract import (
    BRANCH,
    ForgesContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_landing import (
    SourceControlForges,
    _status,
)
from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    ForgeInfo,
    PullCheck,
    PullFailed,
    PullState,
    PullUnreachable,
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
        self.world.unreachable()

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


async def test_the_line_that_names_the_person_stays_when_the_text_changes():
    """`source_control` ends the text of what the forge's own account opened with it."""
    world = SourceControlWorld()
    world.repository("acme/web")
    world.push("acme/web", BRANCH)
    forges = SourceControlForges(world.source_control)
    forge = ForgeInfo("acme/web")
    line = "Opened for Ada Byron."
    first = await forges.open_or_update(
        forge, BRANCH, "main", "Fix login", f"one\n\n{line}"
    )

    await forges.open_or_update(forge, BRANCH, "main", "Fix login", "two")
    assert world.proposal("acme/web", first.number).body == f"two\n\n{line}"

    # The same text again changes nothing.
    double, _ = world.double("acme/web")
    double.update_proposal = None  # type: ignore[assignment, method-assign]
    await forges.open_or_update(forge, BRANCH, "main", "Fix login", "two")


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


# What `mergeable` says: `source_control` gives False for a conflict and for much else, so it is never read as one.


def _merge_request(**fields):
    return {
        "iid": 3,
        "state": "opened",
        "source_branch": BRANCH,
        "target_branch": "main",
        "sha": "a" * 40,
        "web_url": "https://gitlab.test/acme/web/-/merge_requests/3",
        **fields,
    }


@pytest.mark.parametrize(
    "status",
    [
        "ci_still_running",
        "ci_must_pass",
        "not_approved",
        "draft_status",
        "checking",
        "unchecked",
        "discussions_not_resolved",
        "conflict",
    ],
)
def test_a_merge_request_gitlab_does_not_call_mergeable_is_not_read_as_a_conflict(
    status,
):
    proposal = GitLabAdapter._to_proposal(_merge_request(detailed_merge_status=status))

    assert proposal.mergeable is False
    assert _status(proposal, []).mergeable is None


def test_a_merge_request_gitlab_calls_mergeable_is_read_as_mergeable():
    proposal = GitLabAdapter._to_proposal(
        _merge_request(detailed_merge_status="mergeable")
    )

    assert _status(proposal, []).mergeable is True


async def test_a_pull_request_the_forge_does_not_call_mergeable_still_merges():
    world = SourceControlWorld()
    world.repository("acme/web")
    head = world.push("acme/web", BRANCH)
    forges = SourceControlForges(world.source_control)
    opened = await forges.open_or_update(
        ForgeInfo("acme/web"), BRANCH, "main", "Fix login", "one"
    )
    world.undecided("acme/web", BRANCH)

    read = await forges.pull_request(ForgeInfo("acme/web"), opened.number)
    await forges.merge(ForgeInfo("acme/web"), opened.number, head, "main")

    assert read.mergeable is None
    assert world.pinned("acme/web", opened.number) == head


async def test_a_read_that_iam_refuses_is_not_a_forge_without_an_answer(monkeypatch):
    world = SourceControlWorld()
    repository = world.repository("acme/web")

    def refused(**_):
        raise PermissionDeniedError("source_control:GetProposal", "abi:x")

    monkeypatch.setattr(world.source_control, "get_proposal", refused)
    with pytest.raises(PullFailed, match="GetProposal is not allowed") as said:
        await SourceControlForges(world.source_control).pull_request(
            ForgeInfo(repository=repository), 1
        )
    assert not isinstance(said.value, PullUnreachable)
