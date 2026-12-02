import pytest

from naas_abi_core.services.work.runs.adapters.contracts.forge_tokens_contract import (
    ForgeTokensContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_forge_tokens import (
    InMemoryForgeTokens,
)

pytestmark = pytest.mark.anyio


class TestInMemoryForgeTokens(ForgeTokensContract):
    @pytest.fixture
    def world(self):
        return {"tokens": {}, "unreadable": set()}

    @pytest.fixture
    def tokens(self, world):
        tokens = InMemoryForgeTokens(world["tokens"])
        tokens.unreadable = world["unreadable"]
        return tokens

    @pytest.fixture
    def given(self, world):
        async def given(project_id, name, value):
            world["tokens"][(project_id, name)] = value

        return given

    @pytest.fixture
    def unopenable(self, world):
        async def unopenable(project_id, name):
            world["tokens"][(project_id, name)] = "sealed_elsewhere"
            world["unreadable"].add(name)

        return unopenable

    @pytest.fixture
    def used(self, tokens):
        async def used(project_id, name):
            return [
                (task, stage)
                for project, secret, task, stage in tokens.uses
                if (project, secret) == (project_id, name)
            ]

        return used
