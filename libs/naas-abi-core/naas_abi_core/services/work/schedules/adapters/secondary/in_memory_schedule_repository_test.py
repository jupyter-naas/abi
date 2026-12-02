import pytest

from naas_abi_core.services.work.schedules.adapters.contracts.schedule_repository_contract import (
    ScheduleRepositoryContract,
)
from naas_abi_core.services.work.schedules.adapters.secondary.in_memory_schedule_repository import (
    InMemoryScheduleRepository,
)

pytestmark = pytest.mark.anyio


class TestInMemoryScheduleRepository(ScheduleRepositoryContract):
    @pytest.fixture
    def repository(self):
        return InMemoryScheduleRepository()
