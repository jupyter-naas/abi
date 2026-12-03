import pytest

from naas_abi_core.services.work.waits.adapters.contracts.wait_facts_contract import (
    MIN,
    T0,
    Placed,
    WaitFactsContract,
)
from naas_abi_core.services.work.waits.adapters.secondary.board_wait_facts import (
    workflow_fact,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_wait_facts import (
    InMemoryWaitFacts,
)
from naas_abi_core.services.work.waits.domain.models import (
    AgentFact,
    Facts,
    LandingFact,
    ProjectFact,
    RunFact,
    TaskFact,
)
from naas_abi_core.services.work.workflows.domain.standard import (
    DEFAULT_RECIPES,
    standard,
)

pytestmark = pytest.mark.anyio


class TestInMemoryWaitFacts(WaitFactsContract):
    @pytest.fixture
    def arranged(self):
        async def make():
            workflow = workflow_fact(standard(1, 2, DEFAULT_RECIPES, 5))
            task = TaskFact(1, 3, "in_progress", T0, workflow, agents=("session-2",))
            return Placed(
                InMemoryWaitFacts(
                    Facts(
                        (
                            AgentFact("session-1", "blocked", T0 + 4 * MIN, 3),
                            AgentFact("session-9", "working", T0, master=True),
                        ),
                        (task,),
                        {
                            1: (
                                RunFact(
                                    "b",
                                    1,
                                    "build",
                                    "in_progress",
                                    "builds",
                                    "running",
                                    T0 + 2 * MIN,
                                    "session-1",
                                ),
                                RunFact(
                                    "a",
                                    1,
                                    "build",
                                    "in_progress",
                                    "builds",
                                    "stopped",
                                    T0,
                                    ended_at=T0 + MIN,
                                ),
                            )
                        },
                        {
                            1: LandingFact(
                                "failed", T0 + 2 * MIN, T0 + 3 * MIN, "conflict"
                            )
                        },
                        (ProjectFact(3, "w7"),),
                    )
                ),
                "w7",
                3,
                1,
                2,
            )

        return make


async def test_it_gives_the_facts_it_was_last_given():
    facts = InMemoryWaitFacts()
    assert await facts.facts() == Facts()

    facts.set(Facts(projects=(ProjectFact(1, "w1"),)))
    assert (await facts.facts()).projects == (ProjectFact(1, "w1"),)
