import pytest

from naas_abi_core.services.work.board.adapters.contracts.project_secrets_contract import (
    ProjectSecretsContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_project_secrets import (
    InMemoryProjectSecrets,
)
from naas_abi_core.services.work.board.domain.leaks import masking_strings

pytestmark = pytest.mark.anyio


class TestInMemoryProjectSecrets(ProjectSecretsContract):
    @pytest.fixture
    def secrets(self):
        return InMemoryProjectSecrets()

    @pytest.fixture
    def given(self, secrets):
        async def given(project_id, name, value):
            secrets.set(project_id, name, *masking_strings(value))

        return given

    @pytest.fixture
    def unopenable(self, secrets):
        async def unopenable(project_id, name):
            secrets.set_unopened(project_id, name)

        return unopenable
