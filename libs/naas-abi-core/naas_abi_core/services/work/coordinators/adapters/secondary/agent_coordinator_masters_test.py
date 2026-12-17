import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_masters_contract import (
    ACME,
    ORG,
    WEB,
    WHY,
    CoordinatorMastersContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.agent_coordinator_masters import (
    AgentCoordinatorMasters,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    NotDelivered,
    StartRefused,
)
from naas_abi_core.services.work.master.domain.agent_test import Parts
from naas_abi_core.services.work.master.domain.models import (
    MasterEnd,
    MasterKey,
    MasterKind,
    MasterSettings,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def parts():
    return Parts()


@pytest.fixture
async def agent(parts):
    agent = parts.agent()
    yield agent
    await agent.close()


def master_key(place) -> MasterKey:
    return MasterKey(MasterKind(place.key.kind.value), place.key.id, "ann")


class TestAgentCoordinatorMasters(CoordinatorMastersContract):
    @pytest.fixture
    def masters(self, agent):
        return AgentCoordinatorMasters(lambda: agent)

    @pytest.fixture
    def make_live(self, agent):
        async def make_live(key):
            await agent.settled()

        return make_live

    @pytest.fixture
    def typed(self, agent, parts):
        def typed(key):
            sessions = {
                s.session_id
                for s in agent.sessions().values()
                if s.key == MasterKey(MasterKind(key.kind.value), key.id, "ann")
            }
            return [
                text
                for session_id, text in parts.launcher.briefs
                if session_id in sessions
            ]

        return typed

    @pytest.fixture
    async def refusing(self):
        parts = Parts(MasterSettings(None, "claude"))
        agent = parts.agent()
        yield AgentCoordinatorMasters(lambda: agent)
        await agent.close()


async def test_a_start_is_the_master_domain_s_for_that_coordinator_marked_as_its_messages_are(
    agent, parts
):
    masters = AgentCoordinatorMasters(lambda: agent)

    await masters.start(WEB, 12, WHY)
    await masters.start(ACME, 13, WHY)
    await masters.start(ORG, 14, WHY)
    await agent.settled()

    launched = {
        launch.coordinator.key: launch
        for launch in parts.launcher.launches
        if launch.coordinator
    }
    web = launched[master_key(WEB)]
    assert (
        web.coordinator.label,
        web.coordinator.sender,
        web.request_id,
        web.reason,
    ) == (
        "Coordinator · acme/web",
        "the acme/web coordinator",
        12,
        WHY,
    )
    assert launched[master_key(ACME)].coordinator.sender == "the coordinator of acme"
    assert (
        launched[master_key(ORG)].coordinator.sender == "the organisation coordinator"
    )


async def test_how_its_master_ended_is_read_from_the_master_domain(agent):
    masters = AgentCoordinatorMasters(lambda: agent)
    await masters.start(WEB, 12, WHY)
    await agent.settled()

    await agent.finish(master_key(WEB), "Fixed the landing of task 44.")

    ended = await masters.master(WEB.key)
    assert (
        ended.live,
        ended.running,
        ended.ended,
        ended.outcome,
        ended.request_id,
    ) == (
        False,
        False,
        MasterEnd.FINISHED.value,
        "Fixed the landing of task 44.",
        12,
    )
    with pytest.raises(NotDelivered):
        await masters.tell(WEB.key, "Still there?")


async def test_a_reason_the_master_domain_refuses_is_a_start_refused(agent):
    masters = AgentCoordinatorMasters(lambda: agent)

    with pytest.raises(StartRefused, match="reason"):
        await masters.start(WEB, 12, "x" * 8_001)


async def test_a_prompt_the_agent_session_service_doesn_t_take_is_not_delivered(
    agent, parts
):
    masters = AgentCoordinatorMasters(lambda: agent)
    await masters.start(WEB, 12, WHY)
    await agent.settled()
    parts.launcher.answers = False

    with pytest.raises(NotDelivered, match="didn't take it"):
        await masters.tell(WEB.key, "Hello")


async def test_a_person_s_own_master_is_no_coordinator_s(agent):
    await agent.start(by=Actor("ann", "Ann"))
    await agent.settled()

    assert await AgentCoordinatorMasters(lambda: agent).master(ORG.key) is None


async def test_a_prompt_its_master_took_nothing_of_says_so(agent, parts):
    masters = AgentCoordinatorMasters(lambda: agent)
    await masters.start(WEB, 12, WHY)
    await agent.settled()
    parts.launcher.sends = False

    assert await masters.tell(WEB.key, "Hello") is False
