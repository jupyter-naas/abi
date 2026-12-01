import pytest

from naas_abi_core.services.work.schedules.adapters.contracts.schedule_jobs_contract import (
    ScheduleJobsContract,
)
from naas_abi_core.services.work.schedules.adapters.secondary.in_memory_schedule_jobs import (
    InMemoryScheduleJobs,
)

pytestmark = pytest.mark.anyio


class TestInMemoryScheduleJobs(ScheduleJobsContract):
    @pytest.fixture
    def jobs(self):
        return InMemoryScheduleJobs()
