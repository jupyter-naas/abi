"""The agents of a project's coordinator end when the project is deleted, on real services (the world of
`work_coordinators_test.py`: the work service with a real IAM, the `agent_session` service with the fake ACP agent),
on the SQLite and the PostgreSQL document adapters.

The delete of a project removes its IAM container, and with it the place of each session there: after that no account
may read or stop one. So the sessions close before the container goes, and the container stays while one is left."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from naas_abi_core.services.agent_session.AgentSessionPorts import SessionState
from naas_abi_core.services.work.coordinators.domain.models import StartRefused
from naas_abi_core.services.work.iam_catalog import PROJECT, SERVICE
from naas_abi_core.services.work.tests import work_coordinators_test as coordinators
from naas_abi_core.services.work.tests.work_coordinators_test import (
    WS,
    World,
    wait_for,
)
from naas_abi_core.services.work.tests.work_lost_session_test import Agent
from naas_abi_core.services.work.WorkPorts import NewProject

QUIET_WORK_AGENTS = True
world = coordinators.world  # the fixture


def _started(world: World, kind: str) -> tuple[Agent, str]:
    """Mia's agent of a project's coordinator, and its session, idle."""
    agent = Agent(world, kind)
    agent.acts("Look at the board")
    session = wait_for(agent.session, what=f"the {kind}'s session")
    agent.settled(session)
    return agent, session


def _state(world: World, session_id: str) -> SessionState:
    # From the store: Mia can no longer read it either, once the project is gone.
    return world.agent.store.get_session(session_id).state


def _delete(world: World, agent: Agent) -> None:
    with world.as_("ada"):
        world.work.delete_project(agent.key.project_id)


def _container(world: World, agent: Agent) -> Any:
    return world.h.iam.store.get_container(SERVICE, PROJECT, str(agent.key.project_id))


@pytest.mark.parametrize("kind", ["coordinator", "thread"])
def test_the_agent_of_a_deleted_project_ends_with_it(world, kind, caplog):
    agent, session = _started(world, kind)
    with world.as_("ada"):
        api = world.work.create_project(WS, NewProject("api"))
    with world.as_("mia"):
        world.work.configure_coordinator(f"project:{api.id}", True)
        world.work.talk_to_coordinator(f"project:{api.id}", "Look at the board")
    other = wait_for(
        lambda: next(
            (
                sid
                for sid, s in agent.org.coordinators.live_sessions().items()
                if s.key.id == api.id
            ),
            None,
        ),
        what="the session of the other project's coordinator",
    )

    with caplog.at_level(logging.WARNING):
        _delete(world, agent)
        assert _state(world, session) is SessionState.CLOSED
        agent.look()
        agent.look()

    assert agent.session() is None
    assert _state(world, other) not in (SessionState.STOPPED, SessionState.CLOSED)
    assert _container(world, agent) is None
    assert not [r.getMessage() for r in caplog.records if "work" in r.name]


def test_an_agent_that_did_not_close_is_stopped_on_the_next_look(
    world, monkeypatch, caplog
):
    agent, session = _started(world, "coordinator")

    async def no_answer(session_id: str) -> bool:
        raise StartRefused("It couldn't be closed: no answer.")

    monkeypatch.setattr(agent.org.coordinators._launcher, "close_session", no_answer)

    _delete(world, agent)

    with world.as_("ada"):
        assert agent.key.project_id not in [p.id for p in world.work.list_projects(WS)]
    assert _container(world, agent) is not None
    assert _state(world, session) is SessionState.IDLE
    assert "its IAM container stays" in caplog.text

    agent.look()

    assert _state(world, session) is SessionState.STOPPED
