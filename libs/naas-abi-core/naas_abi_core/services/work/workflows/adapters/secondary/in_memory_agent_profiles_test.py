import pytest

from naas_abi_core.services.work.workflows.adapters.contracts.agent_profiles_contract import (
    NOT_OFFERED,
    USABLE,
    AgentProfilesContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_agent_profiles import (
    InMemoryAgentProfiles,
)
from naas_abi_core.services.work.workflows.domain.models import (
    ProfileChoice,
    ProfilesUnavailable,
)

pytestmark = pytest.mark.anyio


class TestInMemoryAgentProfiles(AgentProfilesContract):
    @pytest.fixture
    def profiles(self):
        return InMemoryAgentProfiles(
            [
                ProfileChoice(USABLE, "Usable", "model-a", True, True),
                ProfileChoice(NOT_OFFERED, "Not offered", "model-b", True, False),
            ]
        )


async def test_a_read_that_cannot_be_done_says_so():
    profiles = InMemoryAgentProfiles()
    profiles.unavailable = True

    with pytest.raises(ProfilesUnavailable):
        await profiles.profile(USABLE)
