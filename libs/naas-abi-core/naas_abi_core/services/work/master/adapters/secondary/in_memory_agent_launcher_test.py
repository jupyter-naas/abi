import pytest

from naas_abi_core.services.work.master.adapters.contracts.agent_launcher_contract import (
    FRESH,
    AgentLauncherContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_agent_launcher import (
    InMemoryAgentLauncher,
)
from naas_abi_core.services.work.master.domain.models import AgentState, StartRefused

pytestmark = pytest.mark.anyio


def launcher(answers: bool = True) -> InMemoryAgentLauncher:
    made = InMemoryAgentLauncher()
    made.answers = answers
    return made


class TestInMemoryAgentLauncher(AgentLauncherContract):
    @pytest.fixture
    def make(self):
        return launcher


async def test_a_failure_is_answered_once_and_a_test_moves_the_state_on():
    made = InMemoryAgentLauncher(clock=lambda: 7.0)
    made.failure = "No room for another agent."

    with pytest.raises(StartRefused, match="No room"):
        await made.launch(FRESH)
    launched = await made.launch(FRESH)
    made.report(launched.session_id, AgentState.IDLE)

    seen = await made.seen(launched.session_id)
    assert seen is not None and seen.ready and seen.since == 7.0
    made.forget(launched.session_id)
    assert await made.seen(launched.session_id) is None
