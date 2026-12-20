import pytest

from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets
from naas_abi_core.services.work.runs.adapters.contracts.secret_scan_contract import (
    BROKEN,
    EMPTY,
    PEM_VALUE,
    STRIPE_VALUE,
    UNUSED_VALUE,
    WEB,
    SecretScanContract,
    no_value_in,
)
from naas_abi_core.services.work.runs.adapters.secondary.secret_service_scan import (
    SecretServiceScan,
)
from naas_abi_core.services.work.runs.domain.models import SecretsUnopened

pytestmark = pytest.mark.anyio

GIVEN = {
    WEB: ("STRIPE_KEY", "DEPLOY_KEY", "UNUSED"),
    EMPTY: (),
    BROKEN: ("STRIPE_KEY", "GONE"),
}


class Watched(Secret):
    """The secret service, noting each operation the work service calls on it."""

    def __init__(self, adapters) -> None:
        super().__init__(adapters)
        self.called: list[str] = []

    def scan(self, keys, texts):
        self.called.append("scan")
        return super().scan(keys, texts)

    def get(self, key, default=None):
        self.called.append("get")
        return super().get(key, default)

    def use(self, *args, **kwargs):
        self.called.append("use")
        return super().use(*args, **kwargs)

    def list(self):
        self.called.append("list")
        return super().list()


def _store() -> MemorySecrets:
    store = MemorySecrets()
    store.values.update(
        {"STRIPE_KEY": STRIPE_VALUE, "DEPLOY_KEY": PEM_VALUE, "UNUSED": UNUSED_VALUE}
    )
    return store


async def _given(project_id: int, branch: str | None = None) -> tuple[str, ...]:
    return GIVEN.get(project_id, ())


class TestSecretServiceScan(SecretScanContract):
    @pytest.fixture
    def scan(self):
        return SecretServiceScan(Secret([_store()]), _given)


async def test_no_secret_value_enters_the_work_service():
    secrets = Watched([_store()])
    scan = SecretServiceScan(secrets, _given)

    held = await scan.held(WEB, [f"+ STRIPE = '{STRIPE_VALUE}'"])

    assert held == ("STRIPE_KEY",)
    assert set(secrets.called) == {
        "scan"
    }  # never `get`, `use` or `list`: keys in, keys out
    assert no_value_in(held, scan.__dict__)


async def test_texts_and_keys_past_the_service_s_limits_go_in_pieces_and_a_value_cut_in_two_is_still_found():
    secrets = Watched([_store()])
    scan = SecretServiceScan(secrets, _given, chunk=64, overlap=40)
    long = "x" * 50 + STRIPE_VALUE + "y" * 50

    held = await scan.held(WEB, ["a" * 60, long, "b" * 10])

    assert held == ("STRIPE_KEY",)
    assert secrets.called.count("scan") > 2


async def test_the_scan_runs_as_the_caller_who_needs_scan_on_each_key():
    iam = contract_iam()
    secrets = wire(Secret([_store()]), iam)
    harness = IAMHarness(iam)
    alice, bob = harness.user("alice"), harness.user("bob")
    keys = ("STRIPE_KEY", "DEPLOY_KEY", "UNUSED")
    harness.grant(
        alice.id,
        statement(
            "Allow", ["secret:Scan"], [f"abi:secret:secret/{key}" for key in keys]
        ),
    )
    harness.grant(
        bob.id, statement("Allow", ["secret:Scan"], ["abi:secret:secret/STRIPE_KEY"])
    )
    scan = SecretServiceScan(secrets, _given)

    with harness.as_(alice):
        assert await scan.held(WEB, [STRIPE_VALUE]) == ("STRIPE_KEY",)
    with harness.as_(bob), pytest.raises(SecretsUnopened) as refused:
        await scan.held(WEB, [STRIPE_VALUE])

    assert refused.value.names == ("DEPLOY_KEY", "UNUSED")
