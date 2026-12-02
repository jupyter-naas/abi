import pytest

from naas_abi_core.services.work.schedules.adapters.contracts.owner_access_contract import (
    OwnerAccessContract,
)
from naas_abi_core.services.work.schedules.adapters.secondary.in_memory_owner_access import (
    InMemoryOwnerAccess,
)

pytestmark = pytest.mark.anyio


class TestInMemoryOwnerAccess(OwnerAccessContract):
    @pytest.fixture
    def world(self):
        owners = InMemoryOwnerAccess()

        async def share(principal_id: str) -> int:
            owners.allow(principal_id, 10)
            return 10

        async def unshare(principal_id: str, project_id: int) -> None:
            owners.lose(principal_id, project_id)

        return owners, share, unshare


async def test_allowing_all_lets_everyone_work_on_every_project():
    assert await InMemoryOwnerAccess(allow_all=True).works_on("user:9", 404)
