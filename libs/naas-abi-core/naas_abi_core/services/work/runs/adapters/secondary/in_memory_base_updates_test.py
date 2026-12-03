import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_base_updates import (
    InMemoryBaseUpdates,
)
from naas_abi_core.services.work.runs.domain.models import (
    BaseState,
    BaseUpdate,
    Checkout,
)

pytestmark = pytest.mark.anyio


async def test_it_records_the_call_and_answers_its_outcome():
    calls: list = []
    updates = InMemoryBaseUpdates(calls)

    update = await updates.bring_up_to_date(Checkout(1), "main")

    assert update.state is BaseState.FAST_FORWARDED
    assert calls == [("bring_up_to_date", Checkout(1), "main")]


async def test_an_exception_as_outcome_is_raised():
    updates = InMemoryBaseUpdates(outcome=RuntimeError("boom"))

    with pytest.raises(RuntimeError, match="boom"):
        await updates.bring_up_to_date(Checkout(1), "main")

    updates.outcome = BaseUpdate(BaseState.NOTHING_TO_DO)
    assert (await updates.bring_up_to_date(Checkout(1), "main")).state is (
        BaseState.NOTHING_TO_DO
    )
