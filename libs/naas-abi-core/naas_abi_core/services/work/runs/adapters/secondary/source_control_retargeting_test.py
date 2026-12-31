import pytest

from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_landing import (
    SourceControlRetargeting,
)
from naas_abi_core.services.work.runs.domain.models import (
    RetargetRefused,
    RetargetSpec,
)

pytestmark = pytest.mark.anyio

REPOSITORIES = ("acme/web", "github:acme/web")


@pytest.fixture(params=REPOSITORIES)
def at(request):
    return request.param


@pytest.fixture
def world(at):
    world = SourceControlWorld()
    world.repository(at, ["release"])
    return world


async def test_a_branch_the_repository_has_is_the_new_target_and_nothing_is_made(
    world, at
):
    retarget = SourceControlRetargeting(world.source_control)

    done = await retarget.retarget(RetargetSpec(1, "main", "release", repository=at))

    assert (done.base, done.made) == ("release", None)


async def test_a_branch_the_repository_lacks_is_refused_unless_it_is_a_new_one(
    world, at
):
    retarget = SourceControlRetargeting(world.source_control)

    with pytest.raises(RetargetRefused, match="no branch feat/x"):
        await retarget.retarget(RetargetSpec(1, "main", "feat/x", repository=at))
    assert "feat/x" not in world.branches(at)

    made = await retarget.retarget(
        RetargetSpec(1, "main", "feat/x", create=True, repository=at)
    )

    assert (made.base, made.made) == ("feat/x", world.head(at, "main"))
    assert world.head(at, "feat/x") == world.head(at, "main")


async def test_an_undo_deletes_only_a_branch_it_made_that_did_not_move(world, at):
    retarget = SourceControlRetargeting(world.source_control)
    made = await retarget.retarget(
        RetargetSpec(1, "main", "feat/x", create=True, repository=at)
    )
    moved = await retarget.retarget(
        RetargetSpec(1, "main", "feat/y", create=True, repository=at)
    )
    world.push(at, "feat/y")

    for new, done in (("feat/x", made), ("feat/y", moved)):
        await retarget.retarget(
            RetargetSpec(1, "main", new, undo=True, made=done.made, repository=at)
        )

    assert "feat/x" not in world.branches(at)
    assert "feat/y" in world.branches(at)


async def test_no_repository_or_no_answer_is_refused(world, at):
    retarget = SourceControlRetargeting(world.source_control)

    with pytest.raises(RetargetRefused, match="no repository"):
        await retarget.retarget(RetargetSpec(1, "main", "release"))
    world.unreachable()
    with pytest.raises(RetargetRefused, match="did not answer"):
        await retarget.retarget(RetargetSpec(1, "main", "release", repository=at))


async def test_a_refusal_by_iam_is_not_a_forge_without_an_answer(
    world, at, monkeypatch
):
    def refused(**_):
        raise PermissionDeniedError("source_control:ListBranches", "abi:x")

    monkeypatch.setattr(world.source_control, "list_branches", refused)
    with pytest.raises(RetargetRefused, match="refused it: .*ListBranches") as said:
        await SourceControlRetargeting(world.source_control).retarget(
            RetargetSpec(1, "main", "release", repository=at)
        )
    assert "did not answer" not in str(said.value)


async def test_a_new_branch_is_made_from_an_old_base_named_with_its_remote(world, at):
    retarget = SourceControlRetargeting(world.source_control)

    made = await retarget.retarget(
        RetargetSpec(1, "origin/main", "origin/feat/x", create=True, repository=at)
    )

    assert (made.base, made.made) == ("feat/x", world.head(at, "main"))
