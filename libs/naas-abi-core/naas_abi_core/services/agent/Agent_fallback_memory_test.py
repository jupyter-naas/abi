"""Agent memory outside the engine's document memory is bound to owners too.

Without NATS, agents keep memory in ``POSTGRES_URL`` (a shared PostgresSaver)
or in the process. A Nexus serving several people that way runs their turns on
one cached agent: its memory binds each thread to its owner like the engine's
(#909, F1). PostgreSQL runs on ``DOCUMENT_TEST_POSTGRES_DSN`` and skips without it.
"""

from __future__ import annotations

from collections.abc import Iterator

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
from naas_abi_core.services.agent.thread_owners import ThreadNotOwned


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


def test_a_standalone_script_still_remembers(fallback):
    model = Scripted(replies=[AIMessage("noted"), AIMessage("Bob")])
    alone = template(model)
    turn(alone, "my name is Bob", "t-1")  # no caller at all: a script
    turn(alone, "what is my name?", "t-1")
    assert model.received[1] == ["my name is Bob", "noted", "what is my name?"]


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
