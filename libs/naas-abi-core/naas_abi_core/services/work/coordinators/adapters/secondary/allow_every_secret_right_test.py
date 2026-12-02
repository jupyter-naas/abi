import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_secret_rights_contract import (
    CoordinatorSecretRightsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.allow_every_secret_right import (
    AllowEverySecretRight,
)

pytestmark = pytest.mark.anyio


class TestAllowEverySecretRight(CoordinatorSecretRightsContract):
    @pytest.fixture
    def rights(self):
        return AllowEverySecretRight()
