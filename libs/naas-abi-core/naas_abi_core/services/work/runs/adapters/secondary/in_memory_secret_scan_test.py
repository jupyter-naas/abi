import pytest

from naas_abi_core.services.work.runs.adapters.contracts.secret_scan_contract import (
    BROKEN,
    PEM_VALUE,
    STRIPE_VALUE,
    UNUSED_VALUE,
    WEB,
    SecretScanContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_secret_scan import (
    InMemorySecretScan,
)

pytestmark = pytest.mark.anyio


class TestInMemorySecretScan(SecretScanContract):
    @pytest.fixture
    def scan(self):
        return InMemorySecretScan(
            {
                WEB: {
                    "STRIPE_KEY": STRIPE_VALUE,
                    "DEPLOY_KEY": PEM_VALUE,
                    "UNUSED": UNUSED_VALUE,
                },
                BROKEN: {"STRIPE_KEY": STRIPE_VALUE, "GONE": "a-value-gone-since"},
            },
            unreadable=("GONE",),
        )
