from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account, current_call_context
from naas_abi_core.services.work.runs.adapters.contracts.lands_contract import (
    BRANCH,
    BROKEN,
    STRIPE_VALUE,
    WEB,
    LandsContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_secret_scan import (
    InMemorySecretScan,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_landing import (
    SourceControlLands,
)
from naas_abi_core.services.work.runs.domain.models import LandSpec, PushSpec

pytestmark = pytest.mark.anyio

# The default forge, a named forge, and a forge that gives no patch (a file too large): the file is read whole.
FORGES = (("acme/web", True), ("github:acme/web", True), ("acme/web", False))


class OneRepository:
    """`LandsWorld` on one repository of a `SourceControlWorld`."""

    def __init__(self, world: SourceControlWorld, repository: str) -> None:
        self.world = world
        self.repository = world.repository(repository)

    def push(
        self, branch: str, files: dict[str, str] | None = None, start: str = "main"
    ) -> str:
        return self.world.push(self.repository, branch, files, start)

    def make_branch(self, branch: str, start: str = "main") -> None:
        double, path = self.world.double(self.repository)
        double.create_branch(repo_id=path, name=branch, from_ref=start)

    def head(self, branch: str) -> str | None:
        return self.world.head(self.repository, branch)

    def branches(self) -> set[str]:
        return self.world.branches(self.repository)

    def file(self, branch: str, path: str) -> str | None:
        return self.world.file(self.repository, branch, path)

    def conflict(self, branch: str) -> None:
        self.world.conflict(self.repository, branch)

    def unreachable(self) -> None:
        self.world.source_control.down = True

    def pull_requests(self) -> list[tuple[str, str, str]]:
        return [
            (p.source_branch, p.target_branch, p.state)
            for p in self.world.proposals(self.repository)
        ]

    def open_pull(self, head: str, base: str) -> int:
        double, path = self.world.double(self.repository)
        return double.create_proposal(
            repo_id=path, title=head, body="", source_branch=head, target_branch=base
        ).number

    def pull_state(self, number: int) -> str:
        return self.world.proposal(self.repository, number).state

    def cut(self, max_files: int) -> None:
        self.world.cut(self.repository, max_files)

    def binary(self, path: str) -> None:
        self.world.binary(self.repository, path)

    def keep(self, branch: str, reason: str) -> None:
        self.world.keep(self.repository, branch, reason)


def _scan() -> InMemorySecretScan:
    return InMemorySecretScan(
        {WEB: {"STRIPE_KEY": STRIPE_VALUE}, BROKEN: {"GONE": "a-value-gone-since"}},
        unreadable=("GONE",),
    )


class TestSourceControlLands(LandsContract):
    @pytest.fixture(params=FORGES, ids=("default", "named", "no-patch"))
    def world(self, request):
        repository, patches = request.param
        return OneRepository(SourceControlWorld(patches), repository)

    @pytest.fixture
    def lands(self, world):
        return SourceControlLands(world.world.source_control, _scan())


class Watched:
    """`source_control`, noting who called each step."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.callers: list[str | None] = []

    def __getattr__(self, name: str) -> Any:
        step = getattr(self.inner, name)

        def call(**arguments: Any) -> Any:
            self.callers.append(current_call_context().principal.id)
            return step(**arguments)

        return call


async def test_each_step_on_the_forge_runs_as_the_caller_of_the_work_operation():
    world = OneRepository(SourceControlWorld(), "github:acme/web")
    world.push(BRANCH)
    watched = Watched(world.world.source_control)
    lands = SourceControlLands(watched, _scan())

    with as_service_account("lander") as caller:
        await lands.push(PushSpec(12, WEB, BRANCH, "main", repository=world.repository))
        await lands.land(LandSpec(12, WEB, BRANCH, "main", repository=world.repository))

    assert watched.callers and set(watched.callers) == {caller.principal.id}


async def test_without_a_scan_nothing_is_scanned_and_a_branch_lands():
    world = OneRepository(SourceControlWorld(), "acme/web")
    world.push(BRANCH, files={"config.py": f"KEY = '{STRIPE_VALUE}'\n"})

    landed = await SourceControlLands(world.world.source_control).land(
        LandSpec(12, WEB, BRANCH, "main", repository=world.repository)
    )

    assert landed.commit == world.head("main")


async def test_the_scan_gets_only_what_the_branch_adds():
    world = OneRepository(SourceControlWorld(), "acme/web")
    world.push(BRANCH, files={"a.py": "one\ntwo\n"})
    scan = _scan()

    await SourceControlLands(world.world.source_control, scan).push(
        PushSpec(12, WEB, BRANCH, "main", repository=world.repository)
    )

    assert scan.scanned == [(WEB, ("one\ntwo",))]
