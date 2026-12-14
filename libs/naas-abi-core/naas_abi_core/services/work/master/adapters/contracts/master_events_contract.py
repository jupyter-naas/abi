"""Generic tests every MasterEvents adapter must pass. Provide an `events` fixture."""

import pytest

from naas_abi_core.services.work.master.domain.models import (
    MasterEvent,
    MasterKey,
    MasterKind,
    MasterLife,
)

ACME = MasterKey(MasterKind.WORKSPACE, "w1", "ann")


class MasterEventsContract:
    @pytest.mark.parametrize("life", list(MasterLife))
    async def test_every_step_of_a_coordinator_s_master_is_heard(self, events, life):
        detail = {
            MasterLife.FINISHED: "Fixed task 44's base.",
            MasterLife.FAILED: "The service did not answer.",
        }.get(life)

        assert (
            await events.told(MasterEvent(ACME, "Coordinator · acme", 12, life, detail))
            is None
        )
