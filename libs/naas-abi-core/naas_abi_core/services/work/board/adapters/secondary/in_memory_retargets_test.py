import pytest

from naas_abi_core.services.work.board.adapters.contracts.retargets_contract import (
    RetargetsContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_retargets import (
    InMemoryRetargets,
)

pytestmark = pytest.mark.anyio


class Harness:
    def __init__(self) -> None:
        self.retargets = InMemoryRetargets()

    async def built(self, task_id, base):
        self.retargets.built(task_id, base)

    async def refuse(self, branch, reason):
        self.retargets.refuse(branch, reason)

    async def base(self, task_id):
        return self.retargets.base(task_id)


class TestInMemoryRetargets(RetargetsContract):
    @pytest.fixture
    def harness(self):
        return Harness()


async def test_it_records_what_it_was_asked():
    from naas_abi_core.services.work.board.domain.models import Retarget, Retargeted

    retargets = InMemoryRetargets()
    change = Retarget(12, 10, "main", "release")

    done = await retargets.check(change)
    await retargets.undo(change, done)

    assert (retargets.checked, retargets.undone, done) == (
        [change],
        [(change, Retargeted("release"))],
        Retargeted("release"),
    )
