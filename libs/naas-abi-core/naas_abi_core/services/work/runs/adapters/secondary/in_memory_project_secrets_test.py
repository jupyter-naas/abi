import pytest

from naas_abi_core.services.work.runs.adapters.contracts.project_secrets_contract import (
    PROJECT,
    ProjectSecretsContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_project_secrets import (
    InMemoryProjectSecrets,
)

pytestmark = pytest.mark.anyio


class TestInMemoryProjectSecrets(ProjectSecretsContract):
    @pytest.fixture
    def secrets(self):
        return InMemoryProjectSecrets()

    @pytest.fixture
    def given(self, secrets):
        async def given(project_id, name, *masks):
            secrets.set(project_id, name, *masks)

        return given

    @pytest.fixture
    def unopenable(self, secrets):
        async def unopenable(project_id, name):
            secrets.set_unopened(project_id, name)

        return unopenable


async def test_a_project_s_secrets_can_be_cleared():
    secrets = InMemoryProjectSecrets()
    secrets.set(PROJECT, "STRIPE_KEY", "fake-stripe-value")

    secrets.clear(PROJECT)

    assert await secrets.masks(PROJECT) == ()


async def test_a_project_whose_secrets_can_t_be_opened_can_be_cleared():
    secrets = InMemoryProjectSecrets()
    secrets.set_unopened(PROJECT, "STRIPE_KEY")

    secrets.clear(PROJECT)

    assert await secrets.masks(PROJECT) == ()
    assert not await secrets.has_secrets(PROJECT)
