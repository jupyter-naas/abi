import pytest

from naas_abi_core.services.work.workflows.adapters.contracts.schedule_places_contract import (
    SchedulePlacesContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_schedule_places import (
    InMemorySchedulePlaces,
)
from naas_abi_core.services.work.workflows.domain.models import PlacedSchedule

pytestmark = pytest.mark.anyio


class TestInMemorySchedulePlaces(SchedulePlacesContract):
    @pytest.fixture
    def places(self):
        async def make():
            return InMemorySchedulePlaces(
                (
                    PlacedSchedule(1, "Weekly audit", 1, "review"),
                    PlacedSchedule(2, "Daily check", 2, "ready"),
                )
            )

        return make
