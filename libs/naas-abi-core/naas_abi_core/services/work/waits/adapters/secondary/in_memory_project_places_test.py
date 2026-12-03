import pytest

from naas_abi_core.services.work.waits.adapters.contracts.project_places_contract import (
    ProjectPlacesContract,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_project_places import (
    InMemoryProjectPlaces,
)
from naas_abi_core.services.work.waits.domain.models import ProjectPlace

pytestmark = pytest.mark.anyio


class TestInMemoryProjectPlaces(ProjectPlacesContract):
    @pytest.fixture
    def places(self):
        async def make():
            return InMemoryProjectPlaces(
                [
                    ProjectPlace(3, "docs", "w2", "Globex"),
                    ProjectPlace(1, "web", "w1", "Acme"),
                    ProjectPlace(2, "api", "w1", "Acme"),
                ]
            )

        return make
