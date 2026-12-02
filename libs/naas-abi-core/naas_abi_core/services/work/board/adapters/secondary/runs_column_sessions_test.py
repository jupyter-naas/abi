import dataclasses
import itertools
from datetime import timedelta

import pytest

from naas_abi_core.services.work.board.adapters.contracts.column_sessions_contract import (
    ENTERED,
    T0,
    ColumnSessionsContract,
    in_review,
)
from naas_abi_core.services.work.board.adapters.secondary.runs_column_sessions import (
    RunsColumnSessions,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_run_repository import (
    DocumentRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.domain.models import (
    Origin,
    Role,
    Run,
    RunStatus,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.store.ops import new_op_id, op_document_id, stage_op

pytestmark = pytest.mark.anyio

STATUS = {
    "live": RunStatus.RUNNING,
    "failed": RunStatus.FAILED,
    "exited": RunStatus.EXITED,
    "stopped": RunStatus.STOPPED,
    "linked": RunStatus.RUNNING,
}


def given_on(runs):
    ids = itertools.count(1)

    async def given(task, agent, column, at, how):
        origin = Origin.LINKED if how == "linked" else Origin.STARTED
        role = Role.BUILDS if column == "in_progress" else Role.REVIEWS
        run = Run(
            f"r{next(ids)}",
            task.id,
            task.project_id,
            role,
            AgentPreset("claude"),
            STATUS[how],
            at,
            column,
            agent,
            origin=origin,
        )
        await runs.save(run)

    return given


class TestRunsColumnSessions(ColumnSessionsContract):
    @pytest.fixture
    def runs(self):
        return InMemoryRunRepository()

    @pytest.fixture
    def sessions(self, runs):
        return RunsColumnSessions(runs)

    @pytest.fixture
    def given(self, runs):
        return given_on(runs)


class TestRunsColumnSessionsOnDocuments(ColumnSessionsContract):
    @pytest.fixture
    def runs(self, work_store):
        return DocumentRunRepository(work_store)

    @pytest.fixture
    def sessions(self, runs):
        return RunsColumnSessions(runs)

    @pytest.fixture
    def given(self, runs):
        return given_on(runs)


def run(run_id: str, **changes) -> Run:
    base = Run(
        run_id,
        12,
        1,
        Role.REVIEWS,
        AgentPreset("claude"),
        RunStatus.EXITED,
        T0,
        "review",
        "docs",
    )
    return dataclasses.replace(base, **changes)


async def test_a_session_resumed_during_the_stay_counts_from_when_it_was_asked_for():
    runs = InMemoryRunRepository()
    await runs.save(run("r1", asked_at=ENTERED + timedelta(minutes=1)))

    assert await RunsColumnSessions(runs).started(in_review()) == {"docs": False}


async def test_a_run_of_a_stage_change_counts_once_its_card_names_it():
    runs = InMemoryRunRepository()
    op = new_op_id()
    in_flight = run(
        op_document_id(12, 4, op, "run"),
        status=RunStatus.STARTING,
        started_at=ENTERED + timedelta(minutes=1),
        op=op,
        task_version=4,
        real=False,
    )
    await runs.save(in_flight)
    sessions = RunsColumnSessions(runs)

    assert await sessions.started(in_review()) == {}
    named = dataclasses.replace(in_review(), stage_ops=(stage_op(op, 4),))
    assert await sessions.started(named) == {"docs": True}
