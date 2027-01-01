import dataclasses
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account, current_call_context
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.source_control.SourceControlPorts import (
    RepoNotFoundError,
    SourceControlError,
)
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
from naas_abi_core.services.work.runs.domain.models import (
    GitRefused,
    HeadNotReviewed,
    LandingFailed,
    LandSpec,
    MergedSpec,
    PushSpec,
)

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
        self.world.unreachable()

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


# Forgejo's compare: each commit's files, oldest first, with no patch and no merging of entries.


def _forgejo(repository: str = "acme/web") -> OneRepository:
    world = OneRepository(SourceControlWorld(), repository)
    world.world.per_commit(world.repository)
    return world


class Counted(Watched):
    """`source_control`, counting each `get_file` by path."""

    def __init__(self, inner: Any) -> None:
        super().__init__(inner)
        self.reads: list[str] = []

    def __getattr__(self, name: str) -> Any:
        step = super().__getattr__(name)
        if name != "get_file":
            return step

        def call(**arguments: Any) -> Any:
            self.reads.append(arguments["path"])
            return step(**arguments)

        return call


@pytest.mark.parametrize("repository", ["acme/web", "github:acme/web"])
async def test_on_forgejo_a_file_added_then_removed_or_renamed_lands_and_each_path_is_read_once(
    repository,
):
    world = _forgejo(repository)
    sc = world.world
    world.push(BRANCH, files={"gone.txt": "draft\n", "old.txt": "moved\n"})
    sc.remove(world.repository, BRANCH, "gone.txt")
    sc.rename(world.repository, BRANCH, "old.txt", "new.txt")
    world.push(BRANCH, files={"app.py": "one = 1\n"})
    world.push(BRANCH, files={"app.py": "one = 2\n"})
    diff = sc.source_control.get_diff(
        repo_id=world.repository, base=world.head("main"), head=world.head(BRANCH)
    )
    assert [(f.path, f.status) for f in diff.files] == [
        ("gone.txt", "added"),
        ("old.txt", "added"),
        ("gone.txt", "removed"),
        ("new.txt", "renamed"),
        ("app.py", "added"),
        ("app.py", "modified"),
    ]
    counted = Counted(sc.source_control)
    scan = _scan()
    lands = SourceControlLands(counted, scan)

    pushed = await lands.push(
        PushSpec(12, WEB, BRANCH, "main", repository=world.repository)
    )
    landed = await lands.land(
        LandSpec(12, WEB, BRANCH, "main", repository=world.repository)
    )

    assert not pushed.secrets_found and not landed.secrets_found
    assert landed.commit == world.head("main")
    assert world.file("main", "new.txt") == "moved\n"
    assert world.file("main", "gone.txt") is None
    assert sorted(counted.reads) == sorted(
        ["gone.txt", "old.txt", "new.txt", "app.py"] * 2
    )
    assert scan.scanned[0] == (WEB, ("moved\n", "one = 2\n"))


async def test_on_forgejo_a_value_of_a_secret_in_a_file_at_the_head_is_found():
    world = _forgejo()
    world.push(BRANCH, files={"draft.txt": "draft\n"})
    world.world.remove(world.repository, BRANCH, "draft.txt")
    world.push(BRANCH, files={"config.py": "KEY = 'none yet'\n"})
    world.push(BRANCH, files={"config.py": f"KEY = '{STRIPE_VALUE}'\n"})

    pushed = await SourceControlLands(world.world.source_control, _scan()).push(
        PushSpec(12, WEB, BRANCH, "main", repository=world.repository)
    )

    assert [(f.name, f.path) for f in pushed.secrets_found] == [
        ("STRIPE_KEY", "config.py")
    ]
    assert all(STRIPE_VALUE not in repr(found) for found in pushed.secrets_found)


class RepositoryGone(Watched):
    """`source_control` of a repository that went: a file and the root alike are not found."""

    def __getattr__(self, name: str) -> Any:
        if name in ("get_file", "list_contents"):

            def gone(**arguments: Any) -> Any:
                raise RepoNotFoundError(f"{arguments['repo_id']} not found")

            return gone
        return super().__getattr__(name)


async def test_a_file_whose_repository_does_not_answer_stops_the_landing():
    world = _forgejo()
    world.push(BRANCH, files={"app.py": "one = 1\n"})
    world.push(BRANCH, files={"app.py": "one = 2\n"})

    with pytest.raises(LandingFailed, match="The forge refused it"):
        await SourceControlLands(
            RepositoryGone(world.world.source_control), _scan()
        ).push(PushSpec(12, WEB, BRANCH, "main", repository=world.repository))


async def test_a_new_branch_s_proposal_that_conflicts_is_closed():
    world = OneRepository(SourceControlWorld(), "acme/web")
    world.push(BRANCH)
    lands = SourceControlLands(world.world.source_control, _scan())
    spec = PushSpec(
        12, WEB, BRANCH, "main", head="feat/new", repository=world.repository
    )
    pushed = await lands.push(spec)
    world.push(BRANCH, files={"two.py": "two\n"})
    world.conflict(BRANCH)

    with pytest.raises(GitRefused, match="conflicts with feat/new"):
        await lands.push(dataclasses.replace(spec, lease=pushed.commit))

    assert world.pull_requests() == [(BRANCH, "feat/new", "closed")]


@pytest.mark.parametrize("repository", ["acme/web", "github:acme/web"])
async def test_a_file_the_forge_gives_with_no_content_stops_the_push_and_the_landing(
    repository,
):
    world = OneRepository(SourceControlWorld(patches=False), repository)
    world.world.blank(world.repository, "big.bin")
    world.push(BRANCH, files={"big.bin": f"{STRIPE_VALUE}\n", "app.py": "ok = 1\n"})
    start = world.head("main")
    lands = SourceControlLands(world.world.source_control, _scan())

    with pytest.raises(LandingFailed, match="`big.bin` with no content") as stopped:
        await lands.push(PushSpec(12, WEB, BRANCH, "main", repository=world.repository))
    with pytest.raises(LandingFailed, match="`big.bin` with no content"):
        await lands.land(LandSpec(12, WEB, BRANCH, "main", repository=world.repository))

    assert world.pull_requests() == [] and world.head("main") == start
    assert STRIPE_VALUE not in str(stopped.value)


async def test_an_empty_file_with_no_content_is_nothing_to_scan_and_lands():
    world = OneRepository(SourceControlWorld(patches=False), "acme/web")
    world.world.blank(world.repository, "empty.txt")
    world.push(BRANCH, files={"empty.txt": ""})

    landed = await SourceControlLands(world.world.source_control, _scan()).land(
        LandSpec(12, WEB, BRANCH, "main", repository=world.repository)
    )

    assert landed.commit == world.head("main")


class PushedBeforeTheMerge:
    """`source_control`, where the agent pushes the task's branch again between the landing's read and its merge.
    `silent`: after the merge, the forge lists no branches (it answers 503)."""

    def __init__(self, world: OneRepository, silent: bool = False) -> None:
        self.world = world
        self.late: str | None = None
        self.silent = silent

    def __getattr__(self, name: str) -> Any:
        return getattr(self.world.world.source_control, name)

    def merge(self, **arguments: Any) -> Any:
        if self.late is None:
            self.late = self.world.push(BRANCH, files={"late.py": "late = 1\n"})
        return self.world.world.source_control.merge(**arguments)

    def list_branches(self, **arguments: Any) -> Any:
        if self.silent and self.late is not None:
            raise SourceControlError("Service Unavailable", status=503)
        return self.world.world.source_control.list_branches(**arguments)


@pytest.mark.parametrize("pinned", [True, False])
async def test_a_push_between_the_read_and_the_merge_merges_nothing(pinned):
    world = OneRepository(SourceControlWorld(), "acme/web")
    world.make_branch("feat/new")
    reviewed = world.push(BRANCH)
    forge = PushedBeforeTheMerge(world)
    spec = LandSpec(
        12,
        WEB,
        BRANCH,
        "feat/new",
        repository=world.repository,
        new_branch=True,
        made_from="main",
        pin=reviewed if pinned else None,
    )

    if pinned:
        # What the branch holds now was not reviewed: only a review of it lands it, never a Retry.
        with pytest.raises(HeadNotReviewed) as refused:
            await SourceControlLands(forge, _scan()).land(spec)
        assert (refused.value.reviewed, refused.value.head) == (reviewed, forge.late)
    else:
        with pytest.raises(LandingFailed, match="Retry to land its new head"):
            await SourceControlLands(forge, _scan()).land(spec)

    assert world.file("feat/new", "late.py") is None
    assert world.head("feat/new") != forge.late


async def test_a_forge_that_does_not_answer_after_a_moved_head_still_says_the_branch_moved():
    world = OneRepository(SourceControlWorld(), "acme/web")
    world.make_branch("feat/new")
    reviewed = world.push(BRANCH)
    forge = PushedBeforeTheMerge(world, silent=True)

    with pytest.raises(LandingFailed) as failed:
        await SourceControlLands(forge, _scan()).land(
            LandSpec(
                12,
                WEB,
                BRANCH,
                "feat/new",
                repository=world.repository,
                new_branch=True,
                made_from="main",
                pin=reviewed,
            )
        )

    assert str(failed.value) == (
        f"{BRANCH} moved after it was read at {reviewed[:8]}, so nothing merged, and the forge did not say where it "
        "is now: Retry, which lands it only at the head that was reviewed."
    )
    assert world.file("feat/new", "late.py") is None


@pytest.mark.parametrize(
    ("raised", "why"),
    [
        (
            PermissionDeniedError("source_control:DeleteBranch", "abi:x"),
            "the account that finished the landing may not delete a branch there",
        ),
        (ConnectionError("no route"), "the forge did not answer"),
    ],
)
async def test_a_branch_that_stays_says_a_refusal_apart_from_no_answer(
    monkeypatch, raised, why
):
    world = OneRepository(SourceControlWorld(), "acme/web")
    head = world.push(BRANCH)

    def fails(**_: Any) -> None:
        raise raised

    monkeypatch.setattr(world.world.source_control, "delete_branch", fails)
    result = await SourceControlLands(world.world.source_control, _scan()).merged(
        MergedSpec(
            12, WEB, BRANCH, "main", head=BRANCH, merged=head, repository="acme/web"
        )
    )
    assert result.note is not None and f"could not be deleted ({why})" in result.note


async def test_a_landing_that_iam_refuses_to_read_says_so(monkeypatch):
    world = OneRepository(SourceControlWorld(), "acme/web")
    world.push(BRANCH)

    def refused(**_: Any) -> None:
        raise PermissionDeniedError("source_control:ListBranches", "abi:x")

    monkeypatch.setattr(world.world.source_control, "list_branches", refused)
    with pytest.raises(LandingFailed, match="ListBranches is not allowed") as failed:
        await SourceControlLands(world.world.source_control, _scan()).land(
            LandSpec(12, WEB, BRANCH, "main", repository="acme/web")
        )
    assert "did not answer" not in str(failed.value)


@pytest.mark.parametrize("step", ["land", "push"])
async def test_a_merge_into_another_branch_is_told_as_a_merge_and_says_where_the_code_is(
    monkeypatch, step
):
    """The target of its pull request changed between the last look at it and the merge: no forge pins it. `push` brings
    the task's branch onto the new branch it made."""
    world = OneRepository(SourceControlWorld(), "acme/web")
    world.make_branch("release")
    world.make_branch("other")
    world.push(BRANCH, {"app.py": "fixed"})
    double, _ = world.world.double("acme/web")
    merge = double.merge

    def moved(**values: Any) -> Any:
        values.pop("target_branch")
        world.world.change_base_by_hand("acme/web", values["number"], "other")
        return merge(**values)

    monkeypatch.setattr(double, "merge", moved)
    lands = SourceControlLands(world.world.source_control, _scan())
    with pytest.raises(LandingFailed) as failed:
        if step == "land":
            await lands.land(
                LandSpec(12, WEB, BRANCH, "release", repository="acme/web")
            )
        else:
            await lands.push(
                PushSpec(
                    12,
                    WEB,
                    BRANCH,
                    "main",
                    head="release",
                    repository="acme/web",
                    lease=world.head("release"),
                )
            )

    assert "merged, but not into release" in str(failed.value)
    assert "merged into other" in str(failed.value)
    assert "refused to merge" not in str(failed.value)
    assert world.file("other", "app.py") == "fixed"
    assert world.file("release", "app.py") is None
