import pytest

from naas_abi_core.services.work.board.domain.models import FiledAtOnce, ProposedTask
from naas_abi_core.services.work.board.ports import TaskProposals
from naas_abi_core.services.work.coordinators.adapters.primary.board_task_proposals import (
    BoardTaskProposals,
)
from naas_abi_core.services.work.coordinators.domain.coordinators_test import WEB
from naas_abi_core.services.work.coordinators.domain.models import CoordinatorConfig
from naas_abi_core.services.work.coordinators.domain.proposals_test import (
    Desk,
    refusing,
)

pytestmark = pytest.mark.anyio


def drafted(
    desk: Desk, session_id: str = "session-ann", origin_owner: str | None = "ann"
) -> ProposedTask:
    return ProposedTask(
        3,
        desk.origin,
        f"#{desk.origin}'s Builder agent",
        "Flaky upload test",
        "Why",
        session_id,
        origin_owner,
    )


async def owners(session_id: str) -> str | None:
    """Each test session's owner: session-ann is ann's; any other, no one's."""
    return {"session-ann": "ann", "session-bob": "bob"}.get(session_id)


async def test_it_is_the_board_s_port():
    assert isinstance(BoardTaskProposals(Desk().proposals), TaskProposals)


async def test_a_proposal_for_a_coordinator_that_is_on_is_kept_and_handed_over():
    desk = Desk()
    proposals = BoardTaskProposals(desk.proposals, owners)

    number = await proposals.propose(drafted(desk))

    assert number == 1 and await proposals.made_from(desk.origin) == 1
    assert await proposals.hand_over(number) is None
    assert (await desk.store.get(number)).title == "Flaky upload test"
    await desk.coordinators.close()


async def test_none_for_a_coordinator_that_is_off():
    desk = Desk(CoordinatorConfig(WEB, enabled=False))

    assert (
        await BoardTaskProposals(desk.proposals, owners).propose(drafted(desk)) is None
    )


async def test_one_filed_at_once_says_so():
    desk = Desk()
    refusing(desk)
    proposals = BoardTaskProposals(desk.proposals, owners)

    filed = await proposals.hand_over(await proposals.propose(drafted(desk)))

    assert isinstance(filed, FiledAtOnce)
    assert filed.why == "the project coordinator couldn't start (no sandbox is free)"
    assert desk.tasks.tasks[filed.task_id].stage == "incoming"
    assert await proposals.made_from(desk.origin) == 0  # it counts as its task now


async def test_one_dropped_at_once_says_so_with_no_task():
    desk = Desk()
    refusing(desk)
    desk.tasks.incoming = None
    proposals = BoardTaskProposals(desk.proposals, owners)

    dropped = await proposals.hand_over(await proposals.propose(drafted(desk)))

    assert dropped is not None and dropped.task_id is None
    assert dropped.why.endswith(
        "and it can't be filed (Standard has no Incoming column)"
    )


async def test_a_proposal_goes_to_the_coordinator_of_its_session_s_owner():
    desk = Desk()
    proposals = BoardTaskProposals(desk.proposals, owners)

    number = await proposals.propose(drafted(desk))

    assert (await desk.store.get(number)).person == "ann"
    assert [p.id for p in await desk.store.open(WEB)] == [number]
    await desk.coordinators.close()


async def test_a_proposal_whose_session_owner_s_coordinator_is_off_or_unknown_is_filed_as_before():
    """bob's coordinator of the project was never switched on; a session no one owns has no coordinator."""
    desk = Desk()
    proposals = BoardTaskProposals(desk.proposals, owners)

    assert await proposals.propose(drafted(desk, "session-bob")) is None
    assert await proposals.propose(drafted(desk, "session-gone")) is None
    assert await BoardTaskProposals(desk.proposals).propose(drafted(desk)) is None
    assert await desk.store.open() == []
    await desk.coordinators.close()


async def test_a_proposal_of_an_agent_of_another_person_than_the_task_s_owner_is_filed_as_before():
    """bob's agent works on ann's task: bob's coordinator, on, would file a task ann owns, out of its scope, and ann's
    never sees it. So no proposal: the board files it in Incoming."""
    desk = Desk()
    await desk.coordinators.configure(
        CoordinatorConfig(WEB.of("bob"), enabled=True), by="bob"
    )
    proposals = BoardTaskProposals(desk.proposals, owners)

    assert await proposals.propose(drafted(desk, "session-bob")) is None
    assert await proposals.propose(drafted(desk, origin_owner=None)) is None
    assert await desk.store.open() == []
    await desk.coordinators.close()


async def test_a_session_owner_that_can_t_be_read_never_fails_the_agent_s_command(
    caplog,
):
    desk = Desk()

    async def broken(session_id: str) -> str | None:
        raise ConnectionError("the agent session service doesn't answer")

    assert (
        await BoardTaskProposals(desk.proposals, broken).propose(drafted(desk)) is None
    )
    assert await desk.store.open() == []
    assert "the owner of agent session session-ann can't be read" in caplog.text
    await desk.coordinators.close()
