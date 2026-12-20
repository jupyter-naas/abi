import pytest

from naas_abi_core.services.work.coordinators.domain.conversations_test import (
    ALL_ON,
    Chat,
)
from naas_abi_core.services.work.coordinators.domain.coordinators_test import (
    ACME,
    API,
    WEB,
)
from naas_abi_core.services.work.coordinators.domain.models import CoordinatorConfig
from naas_abi_core.services.work.master.adapters.contracts.master_coordinators_contract import (
    ANN,
    MasterCoordinatorsContract,
)
from naas_abi_core.services.work.master.adapters.secondary.conversations_master_coordinators import (
    ConversationsMasterCoordinators,
)
from naas_abi_core.services.work.master.domain.agent_test import Parts as MasterParts
from naas_abi_core.services.work.master.domain.models import (
    MasterFor,
    MasterKey,
    MasterKind,
    MasterSession,
)

pytestmark = pytest.mark.anyio


class TestConversationsMasterCoordinators(MasterCoordinatorsContract):
    @pytest.fixture
    async def coordinators(self):
        chat = Chat(
            *[c for c in ALL_ON if c.key != API], CoordinatorConfig(API, enabled=False)
        )
        yield ConversationsMasterCoordinators(chat.conversations)
        await chat.coordinators.close()


async def test_the_master_s_instruction_wakes_its_coordinator():
    chat = Chat()
    try:
        await ConversationsMasterCoordinators(chat.conversations).send(
            "workspace:acme", "Check every project.", ANN
        )
        await chat.settled()

        assert (await chat.parts.reasons.pending(ACME))[
            0
        ].text == "From the Master:\n\nCheck every project."
        assert (await chat.parts.sessions.get(ACME)).live
    finally:
        await chat.coordinators.close()


async def test_a_coordinator_s_master_writes_to_its_own_coordinator_as_its_master():
    chat = Chat()
    mine = MasterSession(
        MasterKey(MasterKind.PROJECT, 3, "ann"),
        4,
        "claude",
        live=True,
        request_id=12,
        label="Coordinator · acme/web",
    )
    try:
        coordinators = ConversationsMasterCoordinators(chat.conversations)
        own = await coordinators.send(
            "acme/web", "Found it: two landings of task 44.", mine
        )
        other = await coordinators.send(
            "workspace:acme", "For your record: task 44 landed twice.", mine
        )
        await chat.settled()

        assert own["entry"]["author"] == "your Master (request 12)"
        assert (await chat.parts.reasons.pending(WEB))[
            0
        ].text == "From your Master (request 12):\n\nFound it: two landings of task 44."
        assert (
            other["entry"]["author"]
            == "the Master of Coordinator · acme/web (request 12)"
        )
        owners = MasterSession(
            MasterKey(MasterKind.PERSON, "o1", "ann"), 4, "claude", live=True
        )
        assert (await coordinators.send("acme/web", "Hold task 45.", owners))["entry"][
            "author"
        ] == "the Master"
    finally:
        await chat.coordinators.close()


async def test_a_refusal_of_the_coordinators_becomes_the_master_s():
    from naas_abi_core.services.work.master.domain.models import InvalidRequest

    chat = Chat()
    try:
        with pytest.raises(InvalidRequest):
            await ConversationsMasterCoordinators(chat.conversations).send(
                "nowhere", "Hello.", ANN
            )
    finally:
        await chat.coordinators.close()


async def test_the_overview_names_the_master_running_for_a_coordinator():
    chat = Chat()
    agent = MasterParts().agent()
    web = MasterFor(
        MasterKind.PROJECT,
        3,
        "Coordinator · acme/web",
        "the acme/web coordinator",
        "ann",
    )
    try:
        await agent.start_for(web, 12, "Why.")
        await agent.settled()

        listed = {
            c["name"]: c
            for c in await ConversationsMasterCoordinators(
                chat.conversations, agent
            ).overview("ann")
        }

        master = listed["acme/web"]["master"]
        assert (master["request_id"], master["live"], master["starting"]) == (
            12,
            True,
            False,
        )
        assert master["session_id"]
        assert listed["workspace:acme"]["master"] is None
        await agent.finish(web.key, "Done.")
        listed = {
            c["name"]: c
            for c in await ConversationsMasterCoordinators(
                chat.conversations, agent
            ).overview("ann")
        }
        assert listed["acme/web"]["master"] is None
    finally:
        await agent.close()
        await chat.coordinators.close()
