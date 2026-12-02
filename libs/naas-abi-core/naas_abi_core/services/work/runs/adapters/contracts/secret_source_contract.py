"""Generic tests every SecretSource adapter must pass. Subclass and provide a `source` fixture with the secrets below:
`TOKEN` and `STRIPE_KEY` for project `WEB`."""

from datetime import UTC, datetime

from naas_abi_core.services.work.runs.domain.models import SecretInfo

T0 = datetime(2026, 10, 14, 9, 0, tzinfo=UTC)
WEB = 10
UNKNOWN = 99
STRIPE_KEY = SecretInfo("STRIPE_KEY", "project", "Stripe test key", T0)
TOKEN = SecretInfo("TOKEN", "workspace", "", T0)  # overrides every project's TOKEN


class SecretSourceContract:
    async def test_a_project_s_secrets_one_per_name_by_name(self, source):
        assert await source.secrets(WEB) == [STRIPE_KEY, TOKEN]

    async def test_a_project_unknown_to_secrets_has_none(self, source):
        assert await source.secrets(UNKNOWN) == []
