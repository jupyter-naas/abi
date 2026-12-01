import pytest

from naas_abi_core.services.work.workflows.adapters.contracts.task_places_contract import (
    TaskPlacesContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_task_places import (
    InMemoryTaskPlaces,
)
from naas_abi_core.services.work.workflows.domain.models import PlacedTask

pytestmark = pytest.mark.anyio


class TestInMemoryTaskPlaces(TaskPlacesContract):
    @pytest.fixture
    def places(self):
        async def make():
            return InMemoryTaskPlaces(
                (
                    PlacedTask(1, "Fix login", 1, "review", 3),
                    PlacedTask(2, "Old", 1, "done", 3, archived=True),
                    PlacedTask(3, "Split", 1, "scoping", 4),
                    PlacedTask(4, "Part", 2, "ready", 4, 3),
                )
            )

        return make
