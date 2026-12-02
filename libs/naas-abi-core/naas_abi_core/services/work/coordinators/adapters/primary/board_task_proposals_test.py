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


def drafted(desk: Desk) -> ProposedTask:
    return ProposedTask(
        3, desk.origin, f"#{desk.origin}'s Builder agent", "Flaky upload test", "Why"
    )


async def test_it_is_the_board_s_port():
    assert isinstance(BoardTaskProposals(Desk().proposals), TaskProposals)


async def test_a_proposal_for_a_coordinator_that_is_on_is_kept_and_handed_over():
    desk = Desk()
    proposals = BoardTaskProposals(desk.proposals)

    number = await proposals.propose(drafted(desk))

    assert number == 1 and await proposals.made_from(desk.origin) == 1
    assert await proposals.hand_over(number) is None
    assert (await desk.store.get(number)).title == "Flaky upload test"
    await desk.coordinators.close()


async def test_none_for_a_coordinator_that_is_off():
    desk = Desk(CoordinatorConfig(WEB, enabled=False))

    assert await BoardTaskProposals(desk.proposals).propose(drafted(desk)) is None


async def test_one_filed_at_once_says_so():
    desk = Desk()
    refusing(desk)
    proposals = BoardTaskProposals(desk.proposals)

    filed = await proposals.hand_over(await proposals.propose(drafted(desk)))

    assert isinstance(filed, FiledAtOnce)
    assert filed.why == "the project coordinator couldn't start (no sandbox is free)"
    assert desk.tasks.tasks[filed.task_id].stage == "incoming"
    assert await proposals.made_from(desk.origin) == 0  # it counts as its task now


async def test_one_dropped_at_once_says_so_with_no_task():
    desk = Desk()
    refusing(desk)
    desk.tasks.incoming = None
    proposals = BoardTaskProposals(desk.proposals)

    dropped = await proposals.hand_over(await proposals.propose(drafted(desk)))

    assert dropped is not None and dropped.task_id is None
    assert dropped.why.endswith(
        "and it can't be filed (Standard has no Incoming column)"
    )
