"""Generic tests every ProjectSecrets adapter must pass. Subclass and provide a `secrets` fixture, a `given` fixture: an
async function `given(project_id, name, *masks)` that sets a secret for that one project in the adapter's own world,
with the strings that count as its value, and an `unopenable` fixture: an async function `unopenable(project_id, name)`
that sets one the secret service can't open. Projects 10 and 11 exist; 99 doesn't."""

import pytest

from naas_abi_core.services.work.runs.domain.models import SecretMasks, SecretsUnopened

PROJECT, OTHER, UNKNOWN = 10, 11, 99
PEM_LINE = "MIIBOgIBAAJBAKj34GkxFhD9"
PEM = f"-----BEGIN KEY-----\n{PEM_LINE}\n-----END KEY-----"


class ProjectSecretsContract:
    async def test_each_secret_comes_with_its_value(self, secrets, given):
        await given(PROJECT, "STRIPE_KEY", "fake-stripe-value")

        assert await secrets.masks(PROJECT) == (
            SecretMasks("STRIPE_KEY", ("fake-stripe-value",)),
        )

    async def test_a_secret_keeps_every_string_that_counts_as_its_value(
        self, secrets, given
    ):
        await given(PROJECT, "PEM_KEY", PEM, PEM_LINE)

        [found] = await secrets.masks(PROJECT)
        assert (found.name, set(found.masks)) == ("PEM_KEY", {PEM, PEM_LINE})

    async def test_a_project_gets_its_own_secrets_only(self, secrets, given):
        await given(OTHER, "STRIPE_KEY", "fake-stripe-value")

        assert await secrets.masks(PROJECT) == ()

    async def test_a_project_without_secrets_or_unknown_has_none(self, secrets, given):
        assert await secrets.masks(PROJECT) == ()
        assert await secrets.masks(UNKNOWN) == ()

    async def test_a_project_has_secrets_once_one_is_set(self, secrets, given):
        assert not await secrets.has_secrets(PROJECT)
        assert not await secrets.has_secrets(UNKNOWN)

        await given(PROJECT, "STRIPE_KEY", "fake-stripe-value")

        assert await secrets.has_secrets(PROJECT)
        assert not await secrets.has_secrets(OTHER)

    async def test_a_secret_that_cannot_be_opened_is_named_never_skipped(
        self, secrets, given, unopenable
    ):
        await given(PROJECT, "SENTRY_DSN", "https://sentry.example.com/1")
        await unopenable(PROJECT, "STRIPE_KEY")

        with pytest.raises(SecretsUnopened) as unopened:
            await secrets.masks(PROJECT)

        assert unopened.value.names == ("STRIPE_KEY",)
        assert await secrets.has_secrets(PROJECT)
