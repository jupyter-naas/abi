import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_places_contract import (
    API,
    ORG,
    WEB,
    CoordinatorPlacesContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_places import (
    InMemoryCoordinatorPlaces,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    Place,
    ScopeWorkspace,
    project_key,
    workspace_key,
)

pytestmark = pytest.mark.anyio

ORGANISATION = "Be brief."


class TestInMemoryCoordinatorPlaces(CoordinatorPlacesContract):
    @pytest.fixture
    def places(self):
        workspaces = (ScopeWorkspace("w1", "acme"), ScopeWorkspace("w2", "globex"))
        return InMemoryCoordinatorPlaces(
            Place(ORG, None, "", None, (WEB, API), ORGANISATION, workspaces, "o1"),
            Place(
                workspace_key("w1", "ann"),
                "w1",
                "acme",
                None,
                (WEB, API),
                ORGANISATION,
                organisation_id="o1",
            ),
            Place(
                workspace_key("w2", "ann"),
                "w2",
                "globex",
                None,
                (),
                "",
                organisation_id="o1",
            ),
            Place(
                project_key(3, "ann"),
                "w1",
                "acme",
                "web",
                (WEB,),
                "Be brief.\n\nRun the suites.",
                organisation_id="o1",
            ),
            Place(
                project_key(4, "ann"),
                "w1",
                "acme",
                "api",
                (API,),
                ORGANISATION,
                organisation_id="o1",
            ),
        )
