import dataclasses

import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.task_agents_contract import (
    TaskAgentsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_agents import (
    InMemoryTaskAgents,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    ColumnView,
    SessionView,
    TaskView,
)

pytestmark = pytest.mark.anyio

COLUMNS = (
    ColumnView("scoping", "Scoping", split=True),
    ColumnView("in_progress", "In progress"),
    ColumnView("review", "Review"),
    ColumnView("done", "Done", lands=True, final=True),
)


def task_44() -> TaskView:
    builder = SessionView("s7", "build", "Builder", "in_progress", "running", "a7")
    earlier = SessionView("s6", "build", "Builder", "in_progress", "stopped", "a6")
    return TaskView(
        44, 3, "Talking", "in_progress", COLUMNS, ("review",), (builder, earlier)
    )


def task_45() -> TaskView:
    error = "PR #7 was closed on the forge: reopen it there, then Retry."
    return TaskView(
        45, 3, "Landing", "done", COLUMNS, landing_error=error, landing="failed"
    )


class TestInMemoryTaskAgents(TaskAgentsContract):
    async def link_notes(self, agents, task_id):
        return [body for _, body in agents.notes.get(task_id, []) if "linked" in body]

    async def run_acts(self, agents):
        return [(op, run_id) for op, _, run_id in agents.done]

    @pytest.fixture
    def agents(self):
        agents = InMemoryTaskAgents(
            [task_44(), task_45()], {"a7": "Edit file?\nAllow? (y/n)"}
        )
        agents.closed_pulls[45] = 7
        return agents


async def test_each_act_is_recorded_and_a_refusal_says_why():
    agents = InMemoryTaskAgents([task_44()])
    await agents.answer("a7", "r1", "y")
    agents.refuse["remind"] = "This session has ended."

    with pytest.raises(Exception, match="has ended"):
        await agents.remind(44, "s7")
    assert agents.done == [("answer", "a7", "r1", "y")]


@pytest.mark.parametrize("landing", ["landing", "landed", "discarding", "discarded"])
async def test_a_retry_is_refused_where_the_real_one_is(landing):
    """`LandingService._landable` refuses a landing in progress or done, and work being or already discarded."""
    agents = InMemoryTaskAgents([dataclasses.replace(task_45(), landing=landing)])

    with pytest.raises(Exception):
        await agents.retry_landing(45)
    assert agents.done == []
