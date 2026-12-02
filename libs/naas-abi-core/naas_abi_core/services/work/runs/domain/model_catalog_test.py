import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_offered_models import (
    InMemoryOfferedModels,
)
from naas_abi_core.services.work.runs.domain.model_catalog import ModelCatalog
from naas_abi_core.services.work.runs.domain.models import InvalidRecipe, OfferedModel

pytestmark = pytest.mark.anyio

OPUS = OfferedModel("claude", "opus", "Opus")
HAIKU = OfferedModel("claude", "haiku", "Haiku")


def catalog() -> ModelCatalog:
    return ModelCatalog(
        InMemoryOfferedModels({"acme": {"claude": (OPUS, HAIKU), "cursor": ()}})
    )


async def test_a_model_the_workspace_offers_can_be_chosen():
    await catalog().check("claude", "opus", "acme")


async def test_a_model_the_offer_doesnt_list_is_refused_with_the_ones_it_does():
    with pytest.raises(
        InvalidRecipe,
        match=r"doesn't list 'sonnet' for Claude\. Choose one of its models \(opus, haiku\)",
    ):
        await catalog().check("claude", "sonnet", "acme")


async def test_an_offer_with_no_model_for_a_provider_refuses_every_one():
    with pytest.raises(InvalidRecipe, match="gives no Cursor model"):
        await catalog().check("cursor", "auto", "acme")


async def test_an_offer_that_lists_no_models_leaves_the_choice_open():
    await catalog().check("codex", "gpt-6.1-sol", "acme")
    await catalog().check("claude", "sonnet", "demo")


async def test_the_models_offered_are_read_in_order():
    assert await catalog().models("acme", "claude") == (OPUS, HAIKU)
    assert await catalog().models("acme", "codex") is None
