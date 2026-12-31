import threading

import pytest

from naas_abi_core.engine.call_context import current_call_context
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.source_control.SourceControlPorts import AccessDeniedError
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_default_branches import (
    NO_ANSWER,
    UNREADABLE,
    SourceControlDefaultBranches,
)
from naas_abi_core.services.work.runs.domain.models import (
    DefaultBranchUnknown,
    NoDefaultBranch,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def world():
    return SourceControlWorld()


async def why(world, **settings) -> str:
    """What the forge says when it gives no answer that decides."""
    with pytest.raises(DefaultBranchUnknown) as unknown:
        await SourceControlDefaultBranches(
            world.source_control, **settings
        ).default_branch("acme/web")
    assert not isinstance(unknown.value, NoDefaultBranch)
    return str(unknown.value)


async def none(world) -> str:
    """What the forge says when it answers that there is none."""
    with pytest.raises(NoDefaultBranch) as said:
        await SourceControlDefaultBranches(world.source_control).default_branch(
            "acme/web"
        )
    return str(said.value)


@pytest.mark.parametrize("repository", ["acme/web", "github:acme/web"])
async def test_the_forge_of_the_repository_says_it(world, repository):
    world.repository(repository, ["release"])
    double, path = world.double(repository)
    double._repo(path)["default_branch"] = "release"

    defaults = SourceControlDefaultBranches(world.source_control)

    assert await defaults.default_branch(repository) == "release"


async def test_it_asks_as_the_platform_s_account(world, monkeypatch):
    world.repository("acme/web")
    asked = []
    listed = world.source_control.list_repos

    def list_repos(**which):
        asked.append(current_call_context().principal.id)
        return listed(**which)

    monkeypatch.setattr(world.source_control, "list_repos", list_repos)
    await SourceControlDefaultBranches(world.source_control).default_branch("acme/web")
    assert asked == ["api"]


async def test_a_forge_that_names_none_or_has_no_branch_yet_says_which(world):
    assert await none(world) == "the forge names no default branch for it."

    world.repository("acme/web")
    double, path = world.double("acme/web")
    double._repo(path)["default_branch"] = ""
    assert await none(world) == "the forge names no default branch for it."

    double._repo(path).update(default_branch="main", empty=True)
    assert await none(world) == "it has no branch yet."


@pytest.mark.parametrize(
    ("raised", "said"),
    [
        (ConnectionError("10.0.0.1 refused"), NO_ANSWER),
        (AccessDeniedError("The token has expired"), "The token has expired."),
        (PermissionDeniedError(message="not allowed"), "not allowed."),
        (ValueError("a bug"), UNREADABLE),
    ],
    ids=["down", "refused", "iam", "unexpected"],
)
async def test_a_read_that_fails_says_why(world, monkeypatch, raised, said):
    def refuse(**_):
        raise raised

    monkeypatch.setattr(world.source_control, "list_repos", refuse)
    assert await why(world) == said


async def test_a_forge_that_takes_too_long_is_not_waited_for(world, monkeypatch):
    answered = threading.Event()
    monkeypatch.setattr(
        world.source_control, "list_repos", lambda **_: answered.wait(30) and []
    )
    try:
        assert await why(world, wait=0.05) == NO_ANSWER
    finally:
        answered.set()
