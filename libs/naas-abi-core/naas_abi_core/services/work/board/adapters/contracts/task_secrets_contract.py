"""Generic tests every TaskSecrets adapter must pass. Subclass and provide a `harness` fixture implementing
`TaskSecretsHarness`, with the secrets below."""

from typing import Protocol

import pytest

from naas_abi_core.services.work.board.domain.models import AgentSecret, InvalidTask
from naas_abi_core.services.work.board.ports import TaskSecrets

WEB = 10  # has the secrets below
KOAN = 11  # a project of the same workspace: every project's and the workspace's, not web's
UNKNOWN = 99  # a project the secrets domain doesn't know
STRIPE_KEY = AgentSecret("STRIPE_KEY", "project", "Stripe test key")
DATABASE_URL = AgentSecret("DATABASE_URL", "global", "")
TOKEN = AgentSecret("TOKEN", "workspace", "The workspace's API token")
VALUES = {
    "STRIPE_KEY": "sk_test_zen_stripe_value",
    "DATABASE_URL": "postgres://u:p@db/shared",
    "TOKEN": "workspace-token-value",
}


class TaskSecretsHarness(Protocol):
    secrets: TaskSecrets

    async def uses(self, name: str) -> list[tuple[int, str, str]]:
        """The uses recorded for the secret of that name web's agents get: task, stage and sandbox, newest first."""


class TaskSecretsContract:
    async def test_a_project_s_agents_see_one_secret_per_name_without_values(
        self, harness: TaskSecretsHarness
    ):
        assert await harness.secrets.available(WEB) == [DATABASE_URL, STRIPE_KEY, TOKEN]
        assert await harness.secrets.available(KOAN) == [DATABASE_URL, TOKEN]

    async def test_a_project_unknown_to_secrets_has_none(
        self, harness: TaskSecretsHarness
    ):
        assert await harness.secrets.available(UNKNOWN) == []

    async def test_values_are_the_named_ones_in_the_order_asked(
        self, harness: TaskSecretsHarness
    ):
        values = await harness.secrets.values(WEB, ["TOKEN", "STRIPE_KEY"])

        assert list(values.items()) == [
            ("TOKEN", VALUES["TOKEN"]),
            ("STRIPE_KEY", VALUES["STRIPE_KEY"]),
        ]

    async def test_an_unknown_name_is_refused_with_the_names_the_project_has(
        self, harness: TaskSecretsHarness
    ):
        with pytest.raises(
            InvalidTask, match=r"STRIPE_KEY.*It has DATABASE_URL, TOKEN\."
        ) as refused:
            await harness.secrets.values(KOAN, ["TOKEN", "STRIPE_KEY"])

        assert not any(value in str(refused.value) for value in VALUES.values())

    async def test_a_use_is_recorded_for_each_name(self, harness: TaskSecretsHarness):
        await harness.secrets.record_use(
            WEB, ["STRIPE_KEY", "TOKEN"], 7, "in_progress", "box"
        )

        assert await harness.uses("STRIPE_KEY") == [(7, "in_progress", "box")]
        assert await harness.uses("TOKEN") == [(7, "in_progress", "box")]
        assert await harness.uses("DATABASE_URL") == []

    async def test_a_use_of_an_unknown_name_is_refused(
        self, harness: TaskSecretsHarness
    ):
        with pytest.raises(InvalidTask):
            await harness.secrets.record_use(
                KOAN, ["STRIPE_KEY"], 7, "in_progress", "box"
            )
