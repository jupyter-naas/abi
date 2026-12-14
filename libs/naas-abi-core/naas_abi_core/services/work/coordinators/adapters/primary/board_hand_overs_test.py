import dataclasses

import pytest

from naas_abi_core.services.work.coordinators.adapters.primary.board_hand_overs import (
    BoardHandOvers,
)
from naas_abi_core.services.work.coordinators.domain.routing_test import (
    BOB_WEB,
    close,
    held,
    two_chains,
)
from naas_abi_core.services.work.coordinators.domain.threads_test import (
    WEB as THREAD_WEB,
)
from naas_abi_core.services.work.coordinators.domain.threads_test import (
    Setup,
    opened,
)

pytestmark = pytest.mark.anyio


@dataclasses.dataclass(frozen=True)
class Handed:
    id: int
    owner_id: str | None


class NoThreads:
    def __init__(self) -> None:
        self.heard: list[tuple[int, str | None]] = []

    async def handed_over(self, task_id, after):
        self.heard.append((task_id, after))


async def test_a_hand_over_drops_the_old_owner_s_hold_and_tells_the_threads():
    desk = await two_chains(BOB_WEB)
    threads = NoThreads()
    try:
        desk.routing.route(held())
        await desk.settled()
        hook = BoardHandOvers(desk.routing, threads)

        hook.heard(Handed(44, "bob"), "ann")
        await hook.settled()
        await desk.settled()

        assert await desk.store.all() == []
        assert threads.heard == [(44, "bob")]
    finally:
        await close(desk)


async def test_a_hand_over_unfollows_the_task_in_the_old_owner_s_threads():
    setup = Setup()
    coordinators, threads, routing = setup.routed()
    try:
        await routing.start()
        thread = await opened(threads, coordinators, THREAD_WEB, tasks=[44, 45])
        hook = BoardHandOvers(routing, threads)

        hook.heard(Handed(44, "bob"), "ann")
        await hook.settled()

        assert (await setup.threads.get(thread.id)).tasks == (45,)
    finally:
        await routing.close()
        await coordinators.close()
