"""Generic tests every ProjectSecrets adapter must pass. Subclass and provide a `secrets` fixture, a `given` fixture: an
async function `given(project_id, name, value)` that sets a secret for that one project in the adapter's own world, and
an `unopenable` fixture: an async function `unopenable(project_id, name)` that sets one that can't be opened.
Projects 10 and 11 exist; 99 doesn't."""

from naas_abi_core.services.work.board.domain.models import SecretMasks

PROJECT, OTHER, UNKNOWN = 10, 11, 99
PEM = "-----BEGIN KEY-----\nMIIBOgIBAAJBAKj34GkxFhD9\n-----END KEY-----"


class ProjectSecretsContract:
    async def test_each_secret_comes_with_its_value(self, secrets, given):
        await given(PROJECT, "STRIPE_KEY", "fake-stripe-value")

        assert await secrets.masks(PROJECT) == [
            SecretMasks("STRIPE_KEY", ("fake-stripe-value",))
        ]

    async def test_a_multi_line_value_counts_each_of_its_long_lines(
        self, secrets, given
    ):
        await given(PROJECT, "PEM_KEY", PEM)

        [found] = await secrets.masks(PROJECT)
        assert (found.name, set(found.masks)) == (
            "PEM_KEY",
            {PEM, "MIIBOgIBAAJBAKj34GkxFhD9"},
        )

    async def test_a_project_gets_its_own_secrets_only(self, secrets, given):
        await given(OTHER, "STRIPE_KEY", "fake-stripe-value")

        assert await secrets.masks(PROJECT) == []

    async def test_a_project_without_secrets_or_unknown_has_none(self, secrets, given):
        assert await secrets.masks(PROJECT) == []
        assert await secrets.masks(UNKNOWN) == []

    async def test_a_secret_the_key_can_t_open_is_left_out(
        self, secrets, given, unopenable
    ):
        await given(PROJECT, "SENTRY_DSN", "https://sentry.example/1")
        await unopenable(PROJECT, "STRIPE_KEY")

        assert await secrets.masks(PROJECT) == [
            SecretMasks("SENTRY_DSN", ("https://sentry.example/1",))
        ]
