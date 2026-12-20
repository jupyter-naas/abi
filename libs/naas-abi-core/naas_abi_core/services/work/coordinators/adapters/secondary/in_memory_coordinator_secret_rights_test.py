import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_secret_rights_contract import (
    CoordinatorSecretRightsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_secret_rights import (
    InMemoryCoordinatorSecretRights,
)
from naas_abi_core.services.work.coordinators.domain.models import project_key
from naas_abi_core.services.work.coordinators.domain.secret_models import ScopeSecret

pytestmark = pytest.mark.anyio


class TestInMemoryCoordinatorSecretRights(CoordinatorSecretRightsContract):
    @pytest.fixture
    def rights(self):
        return InMemoryCoordinatorSecretRights()


async def test_a_denied_name_is_denied_to_that_coordinator_alone():
    rights = InMemoryCoordinatorSecretRights()
    rights.deny(project_key(3, "ann"), "TOKEN")

    token = ScopeSecret("TOKEN", "organisation", None)
    other = ScopeSecret("OTHER", "organisation", None)
    assert await rights.usable(project_key(3, "ann"), [token, other]) == [False, True]
    assert await rights.usable(project_key(4, "ann"), [token]) == [True]
