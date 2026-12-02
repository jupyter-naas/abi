import pytest

from naas_abi_core.services.work.schedules.adapters.secondary.in_memory_schedule_repository import (
    InMemoryScheduleRepository,
)
from naas_abi_core.services.work.schedules.adapters.secondary.native_cron import (
    NativeCron,
)
from naas_abi_core.services.work.schedules.domain.models import Template
from naas_abi_core.services.work.schedules.domain.schedules import Schedules
from naas_abi_core.services.work.workflows.adapters.contracts.schedule_places_contract import (
    SchedulePlacesContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.schedules_schedule_places import (
    SchedulesSchedulePlaces,
)

pytestmark = pytest.mark.anyio


class Board:
    async def check(self, template):
        return template


class TestSchedulesSchedulePlaces(SchedulePlacesContract):
    @pytest.fixture
    def places(self):
        async def make():
            schedules = Schedules(InMemoryScheduleRepository(), NativeCron(), Board())
            await schedules.create(
                Template(3, 1, "review", "Weekly audit"), "@weekly", "UTC"
            )
            daily = await schedules.create(
                Template(4, 2, "ready", "Daily check"), "@daily", "UTC"
            )
            await schedules.pause(daily.id)
            return SchedulesSchedulePlaces(schedules)

        return make
