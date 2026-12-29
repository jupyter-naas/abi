import pytest

from naas_abi_core.services.work.runs.adapters.contracts.runs_contract import (
    RunsContract,
    spec,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.domain.models import (
    SessionBlocked,
    SessionState,
)

pytestmark = pytest.mark.anyio


class TestInMemoryRuns(RunsContract):
    @pytest.fixture
    def runs(self):
        return InMemoryRuns()

    @pytest.fixture
    def without_repository(self):
        runs = InMemoryRuns()
        runs.repository = False
        return runs


async def test_a_session_waiting_for_an_answer_takes_no_prompt():
    runs = InMemoryRuns()
    started = await runs.start(spec())
    runs.set_state(started.session_id, SessionState.WAITING)

    with pytest.raises(SessionBlocked):
        await runs.prompt(started.session_id, "Carry on.")


async def test_a_build_is_cut_from_the_base_it_asked_for():
    runs = InMemoryRuns()

    started = await runs.start(spec(base="develop", base_remote="origin/develop"))

    assert (started.base, started.base_remote, started.family_base) == (
        "develop",
        "origin/develop",
        None,
    )
