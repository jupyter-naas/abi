import pytest

from naas_abi_core.engine.call_context import current_call_context
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.source_control.SourceControlPorts import (
    AccessDeniedError,
    BranchNotFoundError,
)
from naas_abi_core.services.work.protection.adapters.secondary.source_control_branch_protection import (
    MAX_REASON,
    NOT_HERE,
    SourceControlBranchProtection,
)
from naas_abi_core.services.work.protection.domain.models import (
    BranchNotThere,
    ProtectionFailed,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def world():
    return SourceControlWorld()


@pytest.mark.parametrize("repository", ["acme/web", "github:acme/web"])
async def test_the_branch_is_protected_on_its_forge_and_the_rest_stays(
    world, repository
):
    world.repository(repository, ["release"])
    double, path = world.double(repository)
    double.set_branch_protection(repo_id=path, branch="release", required_approvals=2)
    forge = SourceControlBranchProtection(world.source_control)

    await forge.protect(repository, "release")

    assert double._repo(path)["protection"] == {
        "release": {
            "required_approvals": 2,
            "required_checks": [],
            "service_only": True,
        }
    }
    assert await forge.default_branch(repository) == "main"


async def test_it_asks_as_the_platform_s_account(world, monkeypatch):
    world.repository("acme/web")
    asked = []
    monkeypatch.setattr(
        world.source_control,
        "set_branch_protection",
        lambda **_: asked.append(current_call_context().principal.id),
    )
    await SourceControlBranchProtection(world.source_control).protect(
        "acme/web", "main"
    )
    assert asked == ["api"]


@pytest.mark.parametrize(
    ("raised", "said"),
    [
        (AccessDeniedError("Upgrade to\n GitHub Pro"), "Upgrade to GitHub Pro"),
        (AccessDeniedError("x" * 900), "x" * (MAX_REASON - 1) + "…"),
        (PermissionDeniedError(message="not allowed"), "not allowed"),
        (NotImplementedError("LocalGit"), NOT_HERE),
        (ConnectionError("10.0.0.1 refused"), "the forge does not answer."),
    ],
    ids=["refused", "long", "iam", "unsupported", "down"],
)
async def test_what_the_forge_says_is_the_reason(world, monkeypatch, raised, said):
    def refuse(**_):
        raise raised

    monkeypatch.setattr(world.source_control, "set_branch_protection", refuse)
    with pytest.raises(ProtectionFailed) as failed:
        await SourceControlBranchProtection(world.source_control).protect(
            "acme/web", "main"
        )
    assert str(failed.value) == said


async def test_a_branch_that_is_not_there_is_told_apart(world, monkeypatch):
    def refuse(**_):
        raise BranchNotFoundError("Branch release/2 is not in acme/web", status=404)

    monkeypatch.setattr(world.source_control, "set_branch_protection", refuse)
    with pytest.raises(BranchNotThere):
        await SourceControlBranchProtection(world.source_control).protect(
            "acme/web", "release/2"
        )


async def test_a_repository_the_forge_does_not_list_has_no_default_branch(world):
    with pytest.raises(ProtectionFailed, match="names no default branch"):
        await SourceControlBranchProtection(world.source_control).default_branch(
            "acme/web"
        )


async def test_a_repository_with_no_branch_yet_has_no_default_one_that_is_there(world):
    world.repository("acme/web")
    double, path = world.double("acme/web")
    double._repo(path)["empty"] = True  # its forge names what the first push makes
    forge = SourceControlBranchProtection(world.source_control)

    assert await forge.default_branch("acme/web") == "main"
    with pytest.raises(ProtectionFailed, match="it has no branch yet"):
        await forge.default_branch("acme/web", there=True)
