"""Generic tests every OfferedModels adapter must pass. Subclass and provide an `offered` fixture: a function that takes
an offer (workspace id, then provider, then its models in order) and returns the adapter that reads it."""

from naas_abi_core.services.work.runs.domain.models import OfferedModel

OPUS = OfferedModel("claude", "opus", "Opus")
HAIKU = OfferedModel("claude", "haiku", "Haiku")
SOL = OfferedModel("codex", "gpt-6.1-sol", "GPT 6.1 Sol")


class OfferedModelsContract:
    async def test_the_models_a_workspace_offers_for_a_provider_in_order(self, offered):
        adapter = offered({"acme": {"claude": (OPUS, HAIKU), "codex": (SOL,)}})

        assert await adapter.models("acme", "claude") == (OPUS, HAIKU)
        assert await adapter.models("acme", "codex") == (SOL,)

    async def test_a_provider_the_offer_lists_no_models_for_is_none(self, offered):
        adapter = offered({"acme": {"claude": (OPUS,)}})

        assert await adapter.models("acme", "cursor") is None
        assert await adapter.models("demo", "claude") is None

    async def test_an_offer_can_list_no_model_at_all_for_a_provider(self, offered):
        adapter = offered({"acme": {"claude": ()}})

        assert await adapter.models("acme", "claude") == ()
