import logging

import pytest

from naas_abi_core.services.work.coordinators.domain.models import CoordinatorKey, Kind
from naas_abi_core.services.work.master.adapters.contracts.master_events_contract import (
    ACME,
    MasterEventsContract,
)
from naas_abi_core.services.work.master.adapters.secondary.coordinator_master_events import (
    CoordinatorMasterEvents,
)
from naas_abi_core.services.work.master.domain.models import (
    MasterEvent,
    MasterKey,
    MasterKind,
    MasterLife,
)

pytestmark = pytest.mark.anyio


class Heard:
    def __init__(self, failure: Exception | None = None) -> None:
        self.heard: list[tuple] = []
        self.failure = failure

    async def told(self, key, request_id, life, detail):
        if self.failure is not None:
            raise self.failure
        self.heard.append((key, request_id, life, detail))


class TestCoordinatorMasterEvents(MasterEventsContract):
    @pytest.fixture
    def events(self):
        return CoordinatorMasterEvents(Heard())


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (
            MasterKey(MasterKind.PROJECT, 4, "ann"),
            CoordinatorKey(Kind.PROJECT, 4, "ann"),
        ),
        (
            MasterKey(MasterKind.WORKSPACE, "w1", "ann"),
            CoordinatorKey(Kind.WORKSPACE, "w1", "ann"),
        ),
        (
            MasterKey(MasterKind.ORGANISATION, "o1", "ann"),
            CoordinatorKey(Kind.ORGANISATION, "o1", "ann"),
        ),
    ],
)
async def test_each_event_reaches_its_coordinator_by_its_key(key, expected):
    heard = Heard()

    await CoordinatorMasterEvents(heard).told(
        MasterEvent(
            key, "Coordinator · acme", 12, MasterLife.FINISHED, "Fixed task 44."
        )
    )

    assert heard.heard == [(expected, 12, "finished", "Fixed task 44.")]


async def test_each_event_is_logged_and_a_failure_to_tell_raises_nothing(caplog):
    caplog.set_level(logging.INFO)

    await CoordinatorMasterEvents(Heard(RuntimeError("the chat is gone"))).told(
        MasterEvent(
            ACME, "Coordinator · acme", 12, MasterLife.FINISHED, "Fixed task 44."
        )
    )

    assert (
        "the Master of Coordinator · acme (request 12) is finished: Fixed task 44."
        in caplog.text
    )
    assert "wasn't told its Master is finished" in caplog.text
