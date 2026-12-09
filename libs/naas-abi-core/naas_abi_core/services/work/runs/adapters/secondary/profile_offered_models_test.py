import pytest

from naas_abi_core.services.work.runs.adapters.secondary.profile_offered_models import (
    ProfileOfferedModels,
)
from naas_abi_core.services.work.runs.domain.model_catalog import ModelCatalog
from naas_abi_core.services.work.runs.domain.models import InvalidRecipe, OfferedModel
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_agent_profiles import (
    InMemoryAgentProfiles,
)
from naas_abi_core.services.work.workflows.domain.models import ProfileChoice
from naas_abi_core.services.work.workflows.domain.recipes import ProfileNames

pytestmark = pytest.mark.anyio

WORKSPACES = {
    "acme": InMemoryAgentProfiles(
        [
            ProfileChoice("claude-code", "Claude Code", "claude-sonnet-5", True, True),
            ProfileChoice("big", "Big", "claude-opus-5-5", True, False),
        ]
    ),
    "demo": InMemoryAgentProfiles(),
}


@pytest.fixture
def offered() -> ProfileOfferedModels:
    return ProfileOfferedModels(
        lambda workspace: WORKSPACES[workspace], ProfileNames({"claude": "claude-code"})
    )


async def test_a_provider_s_offered_models_are_its_profile_s_model_when_offered(
    offered,
):
    assert await offered.models("acme", "claude") == (
        OfferedModel("claude", "claude-sonnet-5", "claude-sonnet-5"),
    )
    assert await offered.models("acme", "claude-code") == (
        OfferedModel("claude-code", "claude-sonnet-5", "claude-sonnet-5"),
    )


async def test_a_model_the_workspace_does_not_offer_or_no_profile_lists_none(offered):
    assert await offered.models("acme", "big") == ()
    assert await offered.models("demo", "claude") == ()
    assert await offered.models(None, "claude") == ()


async def test_the_model_catalog_checks_a_choice_against_the_profiles(offered):
    catalog = ModelCatalog(offered)

    await catalog.check("claude", "claude-sonnet-5", "acme")
    with pytest.raises(InvalidRecipe, match="claude-sonnet-5"):
        await catalog.check("claude", "claude-opus-5-5", "acme")
    with pytest.raises(InvalidRecipe):
        await catalog.check("big", "claude-opus-5-5", "acme")
