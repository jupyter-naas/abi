import pytest

from naas_abi_core.services.work.board.adapters.contracts.task_secrets_contract import (
    DATABASE_URL,
    KOAN,
    STRIPE_KEY,
    TOKEN,
    VALUES,
    WEB,
    TaskSecretsContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_secrets import (
    InMemoryTaskSecrets,
)

pytestmark = pytest.mark.anyio


class Harness:
    def __init__(self) -> None:
        shared = {DATABASE_URL: VALUES["DATABASE_URL"], TOKEN: VALUES["TOKEN"]}
        self.secrets = InMemoryTaskSecrets(
            {WEB: {**shared, STRIPE_KEY: VALUES["STRIPE_KEY"]}, KOAN: shared}
        )

    async def uses(self, name):
        return [
            (task, stage, sandbox)
            for project, used, task, stage, sandbox in reversed(self.secrets.used)
            if (project, used) == (WEB, name)
        ]


class TestInMemoryTaskSecrets(TaskSecretsContract):
    @pytest.fixture
    def harness(self):
        return Harness()


async def test_a_name_asked_twice_is_handed_out_and_recorded_once():
    secrets = Harness().secrets

    assert list(await secrets.values(WEB, ["TOKEN", "TOKEN"])) == ["TOKEN"]
    await secrets.record_use(WEB, ["TOKEN", "TOKEN"], 1, "review", "box")
    assert secrets.used == [(WEB, "TOKEN", 1, "review", "box")]
