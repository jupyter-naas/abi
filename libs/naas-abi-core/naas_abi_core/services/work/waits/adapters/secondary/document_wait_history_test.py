import dataclasses

import anyio
import pytest

from naas_abi_core.services.work.waits.adapters.contracts.wait_history_contract import (
    MIN,
    T0,
    WaitHistoryContract,
    blocked,
    held,
)
from naas_abi_core.services.work.waits.adapters.secondary.document_wait_history import (
    UPTIMES,
    WAIT_SPANS,
    WORK_SPANS,
    DocumentWaitHistory,
)
from naas_abi_core.services.work.waits.domain.models import On, TaskPlace

pytestmark = pytest.mark.anyio


class TestDocumentWaitHistory(WaitHistoryContract):
    @pytest.fixture
    def history(self, work_store):
        return DocumentWaitHistory(work_store)


async def test_open_waits_and_work_outlive_a_restart(work_store):
    history = DocumentWaitHistory(work_store)
    await history.begin(T0)
    await history.open(blocked(), T0)
    await history.open(held(), T0)
    await history.close(["task:12:held"], T0)
    await history.start_work(TaskPlace(12, 10, "w1"), T0)

    again = DocumentWaitHistory(work_store)
    assert [span.id for span in await again.open_waits()] == ["agent:session-1"]
    assert [span.task_id for span in await again.working()] == [12]
    before = await again.begin(T0 + MIN)
    assert before is not None and before.start == T0


async def test_each_span_lives_in_its_place_s_partition(work_store):
    history = DocumentWaitHistory(work_store)
    await history.begin(T0)
    await history.open(blocked("session-1"), T0)
    await history.open(dataclasses.replace(blocked("session-2"), project_id=None), T0)
    await history.open(
        dataclasses.replace(blocked("session-3"), project_id=None, workspace_id=None),
        T0,
    )
    await history.start_work(TaskPlace(12, 10, "w1"), T0)

    waits = {
        stored.data["wait_id"]: work_store.documents.get(
            WAIT_SPANS.name, stored.id
        ).data["_partition"]
        for stored in await work_store.all(WAIT_SPANS)
    }
    assert waits == {
        "agent:session-1": "project:10",
        "agent:session-2": "workspace:w1",
        "agent:session-3": "platform",
    }
    assert {
        work_store.documents.get(WORK_SPANS.name, s.id).data["_partition"]
        for s in await work_store.all(WORK_SPANS)
    } == {"project:10"}
    assert {
        work_store.documents.get(UPTIMES.name, s.id).data["_partition"]
        for s in await work_store.all(UPTIMES)
    } == {"platform"}


async def test_a_wait_opened_by_two_writers_at_once_is_one_span(work_store):
    first, second = DocumentWaitHistory(work_store), DocumentWaitHistory(work_store)

    async with anyio.create_task_group() as group:
        group.start_soon(first.open, blocked(), T0)
        group.start_soon(second.open, blocked(), T0)
        group.start_soon(first.start_work, TaskPlace(12, 10, "w1"), T0)
        group.start_soon(second.start_work, TaskPlace(12, 10, "w1"), T0)

    assert [span.id for span in await first.open_waits()] == ["agent:session-1"]
    assert [span.task_id for span in await first.working()] == [12]


async def test_a_hand_over_and_a_close_at_once_both_hold(work_store):
    first, second = DocumentWaitHistory(work_store), DocumentWaitHistory(work_store)
    await first.open(blocked(), T0)

    async with anyio.create_task_group() as group:
        group.start_soon(first.hand_over, "agent:session-1", On.COORDINATOR, T0 + MIN)
        group.start_soon(second.close, ["agent:session-1"], T0 + 2 * MIN)

    assert await first.open_waits() == []
    [span] = (await first.history(T0, T0 + 3 * MIN)).waits
    assert span.closed == T0 + 2 * MIN
    assert span.hands[-1].end == T0 + 2 * MIN


async def test_a_span_closed_before_a_range_is_not_read_for_it(work_store):
    history = DocumentWaitHistory(work_store)
    await history.begin(T0)
    await history.open(held(12), T0)
    await history.close(["task:12:held"], T0 + MIN)
    await history.open(held(13), T0 + 10 * MIN)

    spans = (await history.history(T0 + 5 * MIN, T0 + 20 * MIN)).waits
    assert [span.id for span in spans] == ["task:13:held"]
