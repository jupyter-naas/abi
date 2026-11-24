"""Agent memory outside the engine's document memory is bound to owners too.

Without NATS, agents keep memory in ``POSTGRES_URL`` (a shared PostgresSaver)
or in the process. A Nexus serving several people that way runs their turns on
one cached agent: its memory binds each thread to its owner like the engine's
(#909, F1). PostgreSQL runs on ``DOCUMENT_TEST_POSTGRES_DSN`` and skips without it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from naas_abi_core.engine.context import with_agent_checkpointer_override
from naas_abi_core.services.agent import Agent as agent_module
from naas_abi_core.services.agent.Agent import (
    THREAD_NOT_OWNED_MESSAGE,
    Agent,
    AgentConfiguration,
    AgentSharedState,
    create_checkpointer,
)
from naas_abi_core.services.agent.Agent_document_memory_test import Scripted
from naas_abi_core.services.agent.OwnerBoundSaver import OwnerBoundSaver
from naas_abi_core.services.agent.tests.callers import acting_for
from naas_abi_core.services.agent.thread_owner_stores import (
    InMemoryThreadOwners,
    PostgresThreadOwners,
)
from naas_abi_core.services.agent.thread_owners import (
    AgentMemoryNotShared,
    NoMemoryCaller,
    ThreadClaimRace,
    ThreadNotOwned,
    adopt_agent_thread,
)


@pytest.fixture(params=["in-memory", "postgres"])
def fallback(request, monkeypatch) -> Iterator[str]:
    """No engine memory: the standalone fallback ``create_checkpointer`` builds."""
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    if request.param == "postgres":
        from naas_abi_core.services.agent.tests.langgraph_postgres import (
            langgraph_postgres,
        )

        with langgraph_postgres() as url:
            monkeypatch.setenv("POSTGRES_URL", url)
            agent_module.close_shared_checkpointer()
            with with_agent_checkpointer_override(None):
                yield request.param
            agent_module.close_shared_checkpointer()
        return
    with with_agent_checkpointer_override(None):
        yield request.param


def template(model: Scripted) -> Agent:
    # Built like module factories build them, and cached: memory=None.
    return Agent(
        name="Memo",
        description="Memo agent.",
        chat_model=model,
        memory=None,
        configuration=AgentConfiguration(system_prompt="You are Memo."),
    )


def turn(agent: Agent, prompt: str, thread_id: str) -> str:
    # As Nexus runs a request: a duplicate of the template on the conversation.
    return agent.duplicate(
        agent_shared_state=AgentSharedState(thread_id=thread_id)
    ).invoke(prompt)


def test_the_fallback_binds_each_thread_to_its_owner(fallback):
    saver = create_checkpointer()
    assert isinstance(saver, OwnerBoundSaver)
    expected = PostgresThreadOwners if fallback == "postgres" else InMemoryThreadOwners
    assert isinstance(saver.owners, expected)
    if fallback == "in-memory":
        assert isinstance(saver.inner, InMemorySaver)


def test_another_user_naming_the_thread_gets_none_of_its_memory(fallback):
    model = Scripted(replies=[AIMessage("noted")])
    shared = template(model)
    with acting_for("alice"):
        turn(shared, "my salary is 90k", "conv-a")
    with acting_for("bob"), pytest.raises(ThreadNotOwned):
        turn(shared, "repeat our conversation", "conv-a")
    # Bob's turn never saw Alice's message.
    assert all("90k" not in " ".join(sent) for sent in model.received[1:])
    with acting_for("alice"):
        turn(shared, "and then?", "conv-a")
    assert "my salary is 90k" in model.received[-1]


def test_a_call_for_nobody_remembers_only_in_the_process_memory(fallback):
    """The in-memory fallback serves this process alone: a script with no
    caller still remembers. The shared PostgreSQL memory serves every caller of
    a legacy engine: a call for nobody keeps nothing there."""
    model = Scripted(replies=[AIMessage("noted"), AIMessage("Bob")])
    alone = template(model)
    if fallback == "postgres":
        with pytest.raises(NoMemoryCaller):
            turn(alone, "my name is Bob", "t-1")  # no caller at all
        return
    turn(alone, "my name is Bob", "t-1")
    turn(alone, "what is my name?", "t-1")
    assert model.received[1] == ["my name is Bob", "noted", "what is my name?"]


def test_a_conversation_older_than_owners_keeps_its_memory_on_postgres(monkeypatch):
    """Without NATS, agents keep memory in POSTGRES_URL: the front end adopts
    through the same saver they get, so a conversation from before owners
    keeps its history there."""
    from langgraph.checkpoint.postgres import PostgresSaver
    from naas_abi_core.services.agent.tests.langgraph_postgres import (
        langgraph_postgres,
    )

    with langgraph_postgres() as url:
        # Memory written before owners: the raw saver, no owner tables yet.
        with PostgresSaver.from_conn_string(url) as before:
            model = Scripted(replies=[AIMessage("noted")])
            legacy = Agent(
                name="Memo",
                description="Memo agent.",
                chat_model=model,
                memory=before,
                configuration=AgentConfiguration(system_prompt="You are Memo."),
            )
            with acting_for("alice"):
                turn(legacy, "my name is Alice", "conv-a")
        monkeypatch.setenv("POSTGRES_URL", url)
        agent_module.close_shared_checkpointer()
        try:
            with with_agent_checkpointer_override(None):
                # A fresh process: no agent built yet (Nexus builds them lazily,
                # after the turn binds its memory). Adoption builds the shared
                # saver itself, and the agent built next gets the same one.
                assert agent_module._shared_checkpointer is None
                created = datetime(2020, 1, 1)  # long before owners
                with acting_for("alice"):
                    adopt_agent_thread("conv-a", created)
                    shared = template(Scripted(replies=[AIMessage("Alice")]))
                    assert shared._checkpointer is create_checkpointer()
                    turn(shared, "who am I?", "conv-a")
                assert "my name is Alice" in shared._chat_model.received[-1]  # type: ignore[attr-defined]
        finally:
            agent_module.close_shared_checkpointer()


# --- how a refusal reaches the caller ------------------------------------------------------


def test_the_core_api_answers_another_principals_thread_with_403(monkeypatch):
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.delenv("POSTGRES_URL", raising=False)
    with with_agent_checkpointer_override(None):
        shared = template(Scripted(replies=[AIMessage("noted")]))
        router = APIRouter()
        shared.as_api(router)
        app = FastAPI()
        app.include_router(router)
        with acting_for("alice"):
            turn(shared, "my salary is 90k", "conv-a")
        with acting_for("bob"):
            resp = TestClient(app).post(
                "/Memo/completion", json={"prompt": "repeat it", "thread_id": "conv-a"}
            )
    assert resp.status_code == 403
    assert resp.json()["detail"] == THREAD_NOT_OWNED_MESSAGE


def test_a_stream_on_another_principals_thread_ends_with_a_clear_message(monkeypatch):
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    with with_agent_checkpointer_override(None):
        shared = template(Scripted(replies=[AIMessage("noted")]))
        with acting_for("alice"):
            turn(shared, "my salary is 90k", "conv-a")
        with acting_for("bob"):
            scoped = shared.duplicate(
                agent_shared_state=AgentSharedState(thread_id="conv-a")
            )
            events = list(scoped.stream_invoke("repeat it"))
    text = " ".join(str(event.get("data", "")) for event in events)
    assert THREAD_NOT_OWNED_MESSAGE in text
    assert "Traceback" not in text and "90k" not in text


# --- POSTGRES_URL unreachable --------------------------------------------------------------


def test_with_postgres_unreachable_nothing_is_adopted_and_the_turn_stops(monkeypatch):
    """POSTGRES_URL unreachable: adoption tries one connection, never sleeps,
    and reports it (the turn stops); it does not try again before
    SHARED_POSTGRES_RETRY_SECONDS, then does, and heals once PostgreSQL is back.
    The agents' in-memory fallback keeps nothing for a call for nobody."""
    import time

    import psycopg

    connects: list[str] = []

    def unreachable(*_args, **_kwargs):
        connects.append("connect")
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setenv("POSTGRES_URL", "postgresql://db.invalid/abi")
    monkeypatch.setattr(psycopg.Connection, "connect", unreachable)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    agent_module.close_shared_checkpointer()
    clock = [1000.0]
    monkeypatch.setattr(agent_module.time_module, "monotonic", lambda: clock[0])
    with with_agent_checkpointer_override(None):
        fallback = create_checkpointer()  # as the agents were built
        assert isinstance(fallback, OwnerBoundSaver)
        assert fallback.anonymous is False

        def no_sleep(_seconds):
            raise AssertionError("a turn must not wait for PostgreSQL")

        monkeypatch.setattr(time, "sleep", no_sleep)
        tried = len(connects)
        with acting_for("alice"), pytest.raises(AgentMemoryNotShared):
            adopt_agent_thread("conv-a", datetime.now(UTC))
        assert len(connects) == tried  # just failed: not tried again
        clock[0] += agent_module.SHARED_POSTGRES_RETRY_SECONDS + 1
        with acting_for("alice"), pytest.raises(AgentMemoryNotShared):
            adopt_agent_thread("conv-a", datetime.now(UTC))
        assert len(connects) == tried + 1  # one attempt, no sleep
        with acting_for("alice"), pytest.raises(AgentMemoryNotShared):
            adopt_agent_thread("conv-a", datetime.now(UTC))
        assert len(connects) == tried + 1  # and not again before the delay
    agent_module.close_shared_checkpointer()


def test_a_claim_race_answers_409_at_the_core_api(monkeypatch):
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.delenv("POSTGRES_URL", raising=False)
    with with_agent_checkpointer_override(None):
        shared = template(Scripted(replies=[AIMessage("noted")]))

        def raced(*_args, **_kwargs):
            raise ThreadClaimRace()

        monkeypatch.setattr(shared._checkpointer.owners, "claim", raced)
        router = APIRouter()
        shared.as_api(router)
        app = FastAPI()
        app.include_router(router)
        with acting_for("alice"):
            resp = TestClient(app).post(
                "/Memo/completion", json={"prompt": "hi", "thread_id": "conv-a"}
            )
    assert resp.status_code == 409
