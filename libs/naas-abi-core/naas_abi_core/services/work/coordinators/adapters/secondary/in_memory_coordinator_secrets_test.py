import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_secrets_contract import (
    CoordinatorSecretsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_secrets import (
    InMemoryCoordinatorSecrets,
)

pytestmark = pytest.mark.anyio


def seeded() -> InMemoryCoordinatorSecrets:
    secrets = InMemoryCoordinatorSecrets({3: "w1", 4: "w1", 5: "w2"})
    secrets.add(
        "organisation", None, "TOKEN", "every_token_value", "Every project's token"
    )
    secrets.add("organisation", None, "SENTRY_DSN", "https://sentry.example/1")
    secrets.add("workspace", "w1", "TOKEN", "acme_token_value")
    secrets.add("workspace", "w1", "DEPLOY_TOKEN", "deploy_token_value", "Deploys")
    secrets.add("project", 3, "TOKEN", "web_token_value")
    secrets.add("project", 4, "API_ONLY", "api_only_value")
    secrets.add("workspace", "w2", "GLOBEX_KEY", "globex_key_value")
    return secrets


class TestInMemoryCoordinatorSecrets(CoordinatorSecretsContract):
    @pytest.fixture
    def secrets(self):
        return seeded()

    @pytest.fixture
    def recorded(self, secrets):
        async def every():
            return [
                (u.name, u.level, u.coordinator, u.session_id) for u in secrets.uses
            ]

        return every
