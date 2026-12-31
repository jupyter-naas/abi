import asyncio

import pytest

from naas_abi_core.engine.call_context import (
    as_service_account,
    current_call_context,
    service_account,
)
from naas_abi_core.services.work.host.shared_reads import SharedReads

pytestmark = pytest.mark.anyio


class Source:
    """A read that ends when it is told to, and gives its own number."""

    def __init__(self) -> None:
        self.began = 0
        self.ends = asyncio.Semaphore(0)

    async def __call__(self) -> int:
        self.began += 1
        number = self.began
        await self.ends.acquire()
        return number


async def asks(shared: SharedReads, source: Source, count: int, asked: str = "board"):
    asking = [asyncio.create_task(shared.get(asked, source)) for _ in range(count)]
    await asyncio.sleep(0.01)
    return asking


async def test_those_who_come_during_a_read_share_the_next_one():
    shared, source = SharedReads(), Source()
    [first] = await asks(shared, source, 1)
    others = await asks(shared, source, 5)
    assert source.began == 1

    source.ends.release()
    assert await first == 1
    source.ends.release()
    assert await asyncio.gather(*others) == [2] * 5
    assert source.began == 2 and shared._lines == {}


async def test_another_question_has_a_read_of_its_own():
    shared, source = SharedReads(), Source()
    [one] = await asks(shared, source, 1, "one")
    [two] = await asks(shared, source, 1, "two")
    assert source.began == 2
    for _ in range(2):
        source.ends.release()
    assert {await one, await two} == {1, 2}


async def test_an_error_is_for_those_who_share_the_read_and_the_next_one_reads_again():
    shared = SharedReads()
    calls = 0

    async def read() -> str:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        if calls == 1:
            raise LookupError("away")
        return "there"

    first = asyncio.create_task(shared.get("board", read))
    await asyncio.sleep(0)
    second = asyncio.create_task(shared.get("board", read))

    with pytest.raises(LookupError):
        await first
    assert await second == "there"


async def test_one_who_leaves_stops_nobody_and_the_last_one_stops_the_read():
    shared, source = SharedReads(), Source()
    [one, two] = await asks(shared, source, 1) + await asks(shared, source, 1)
    [three] = await asks(shared, source, 1)
    two.cancel()
    source.ends.release()
    assert await one == 1
    source.ends.release()
    assert await three == 2

    [alone] = await asks(shared, source, 1)
    alone.cancel()
    await asyncio.sleep(0.01)
    assert shared._lines == {}
    [later] = await asks(shared, source, 1)
    source.ends.release()
    assert await later == 4


async def test_a_read_runs_as_the_engine_not_as_who_asked_first():
    async def read():
        return current_call_context().principal

    with as_service_account("api"):
        assert await SharedReads().get("board", read) == service_account("engine")
