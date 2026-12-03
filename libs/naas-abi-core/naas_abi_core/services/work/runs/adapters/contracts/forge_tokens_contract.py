"""Generic tests every ForgeTokens adapter must pass. Subclass and provide a `tokens` fixture, a `given` fixture: an async
function `given(project_id, name, value)` that sets a secret for that one project in the adapter's own world, an
`unopenable` fixture: an async function `unopenable(project_id, name)` that sets one the secret service can't open, and
a `used` fixture: an async function `used(project_id, name)` giving the uses recorded for the secret, as (task, stage).
Projects 10 and 11 exist; 99 doesn't."""

import pytest

from naas_abi_core.services.work.runs.domain.models import TokenUnreadable

PROJECT, OTHER, UNKNOWN = 10, 11, 99


class ForgeTokensContract:
    async def test_a_project_with_the_secret_has_its_token(self, tokens, given):
        await given(PROJECT, "GH_TOKEN", "fake-forge-token")

        assert (
            await tokens.has(PROJECT, "GH_TOKEN"),
            await tokens.value(PROJECT, "GH_TOKEN"),
        ) == (True, "fake-forge-token")

    async def test_a_project_without_it_or_unknown_has_none(self, tokens, given):
        await given(OTHER, "GH_TOKEN", "fake-forge-token")

        for project in (PROJECT, UNKNOWN):
            assert (
                await tokens.has(project, "GH_TOKEN"),
                await tokens.value(project, "GH_TOKEN"),
            ) == (False, None)

    async def test_each_name_is_its_own_secret(self, tokens, given):
        await given(PROJECT, "GITLAB_TOKEN", "fake-gitlab-token")

        assert (
            await tokens.has(PROJECT, "GH_TOKEN"),
            await tokens.has(PROJECT, "GITLAB_TOKEN"),
        ) == (False, True)

    async def test_a_token_that_cannot_be_opened_is_known_by_its_metadata_but_never_read(
        self, tokens, given, unopenable
    ):
        await given(OTHER, "GITLAB_TOKEN", "fake-gitlab-token")
        await unopenable(PROJECT, "GITEA_TOKEN")

        assert await tokens.has(PROJECT, "GITEA_TOKEN") is True
        with pytest.raises(TokenUnreadable, match="GITEA_TOKEN"):
            await tokens.value(PROJECT, "GITEA_TOKEN")

    async def test_a_use_is_recorded_without_its_value(self, tokens, given, used):
        await given(PROJECT, "GH_TOKEN", "fake-forge-token")

        await tokens.record_use(PROJECT, "GH_TOKEN", 233, "qa")

        assert await used(PROJECT, "GH_TOKEN") == [(233, "qa")]

    async def test_a_use_of_a_token_the_project_does_not_have_records_nothing(
        self, tokens, used
    ):
        await tokens.record_use(PROJECT, "GH_TOKEN", 233, "qa")
        await tokens.record_use(UNKNOWN, "GH_TOKEN", 233, "qa")

        assert await used(PROJECT, "GH_TOKEN") == []
        assert await used(UNKNOWN, "GH_TOKEN") == []
