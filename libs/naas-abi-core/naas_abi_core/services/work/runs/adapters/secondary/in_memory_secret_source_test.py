import pytest

from naas_abi_core.services.work.runs.adapters.contracts.secret_source_contract import (
    STRIPE_KEY,
    TOKEN,
    WEB,
    SecretSourceContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_secret_source import (
    InMemorySecretSource,
)

pytestmark = pytest.mark.anyio


class TestInMemorySecretSource(SecretSourceContract):
    @pytest.fixture
    def source(self):
        return InMemorySecretSource({WEB: [TOKEN, STRIPE_KEY]})
