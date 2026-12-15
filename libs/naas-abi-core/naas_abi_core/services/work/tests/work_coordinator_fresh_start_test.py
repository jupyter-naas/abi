"""A coordinator whose last agent session is closed starts a new conversation, on real services (the world of
`work_coordinators_test.py`: the work service with a real IAM, the `agent_session` service with the fake ACP agent),
on the SQLite and the PostgreSQL document adapters.

Mia's project coordinator runs. She closes its session on the agent sessions page, switches the coordinator off and on,
and wakes it: the service refuses to resume the closed session, and the coordinator starts a new one, which holds what
woke it. It never goes back to the closed one."""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.work.coordinators.domain.models import project_key
from naas_abi_core.services.work.tests import work_coordinators_test as coordinators
from naas_abi_core.services.work.tests.work_coordinators_test import (
    ORG,
    World,
    wait_for,
)
from naas_abi_core.services.work.tests.work_needs_you_test import (
    _live,
    _project,
    _switch,
)

QUIET_WORK_AGENTS = True
world = coordinators.world  # the fixture


def _wake(world: World, key: Any, reason: str) -> None:
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def wake() -> Any:
        return await org.coordinators.wake(key, reason)

    world.on_loop(wake)


def test_a_coordinator_whose_session_was_closed_starts_a_new_conversation(world):
    project = _project(world)
    key = project_key(project.id, world.people["mia"].id)
    _switch(world, "mia", f"project:{project.id}")
    _wake(world, key, "Look at the board")
    closed = _live(world, key)

    with world.as_("mia"):
        world.agent.close(closed)
        assert world.work.configure_coordinator(f"project:{project.id}", False)
        assert world.work.configure_coordinator(f"project:{project.id}", True).enabled
    _wake(world, key, "Look again")

    fresh = wait_for(
        lambda: (sid := _live(world, key)) != closed and sid,
        what="a new conversation",
    )
    assert fresh != closed
    with world.as_("mia"):
        [mine] = [
            c
            for c in world.work.list_coordinators(coordinators.WS)
            if c.key == f"project:{project.id}"
        ]
    assert mine.live and mine.error is None
