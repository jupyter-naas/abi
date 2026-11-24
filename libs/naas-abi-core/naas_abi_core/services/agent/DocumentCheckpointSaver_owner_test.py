"""The engine's agent memory is bound to the principal that wrote it first.

Every engine agent shares one checkpoint scope, so a thread id alone would let
anyone who names it read or extend someone else's conversation. The bound saver
(``for_engine``) records the caller (``call_subject``) on a thread's first write
and answers nobody else.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import START, MessagesState, StateGraph
from naas_abi_core.engine.call_context import (
    CallContext,
    service_account,
    use_call_context,
)
from naas_abi_core.engine.context import with_agent_checkpointer_override
from naas_abi_core.services.agent.DocumentCheckpointSaver import (
    THREAD_OWNERS,
    DocumentCheckpointSaver,
)
from naas_abi_core.services.agent.tests.callers import acting_for
from naas_abi_core.services.agent.tests.checkpoint_saver__generic_test import (
    snapshot,
    thread,
)
from naas_abi_core.services.agent.thread_owners import (
    MEMORY_OWNER,
    ThreadNotOwned,
    adopt_agent_thread,
    memory_config,
    memory_owner,
)
from naas_abi_core.services.document.DocumentFactory import DocumentFactory
from naas_abi_core.services.document.DocumentService import DocumentService


@pytest.fixture
def root(tmp_path) -> Iterator[DocumentService]:
    service = DocumentService._for_engine(
        DocumentFactory.DocumentAdapterSQLite(str(tmp_path / "documents.sqlite"))
    )
    yield service
    service.adapter.close()


def chat_graph(saver: DocumentCheckpointSaver):
    """A model stand-in that answers with everything it remembers."""

    def answer(state: MessagesState) -> dict:
        heard = [m.content for m in state["messages"] if isinstance(m, HumanMessage)]
        return {"messages": [AIMessage(content=" | ".join(heard))]}

    builder = StateGraph(MessagesState)
    builder.add_node("answer", answer)
    builder.add_edge(START, "answer")
    return builder.compile(checkpointer=saver)


def turn(graph, thread_id: str, text: str) -> str:
    result = graph.invoke(
        {"messages": [HumanMessage(content=text)]},
        {"configurable": {"thread_id": thread_id}},
    )
    return str(result["messages"][-1].content)


def put(saver: DocumentCheckpointSaver, thread_id: str, text: str) -> None:
    saver.put(thread(thread_id), snapshot(HumanMessage(content=text)), {}, {})


def test_the_engine_saver_binds_owners_and_a_plain_one_does_not(root):
    assert DocumentCheckpointSaver.for_engine(root).bind_owners is True
    plain = DocumentCheckpointSaver(root.for_namespace("m"), agent_id="a")
    assert plain.bind_owners is False


def test_another_user_naming_the_thread_reads_an_empty_history(root):
    graph = chat_graph(DocumentCheckpointSaver.for_engine(root))
    with acting_for("alice"):
        turn(graph, "t-1", "my salary is 90k")
    with acting_for("bob"):
        saver = DocumentCheckpointSaver.for_engine(root)
        assert saver.get_tuple(thread("t-1")) is None
        assert list(saver.list(thread("t-1"))) == []
        assert list(saver.list(thread("t-1", ns=None))) == []


def test_another_user_cannot_write_into_the_thread(root):
    graph = chat_graph(DocumentCheckpointSaver.for_engine(root))
    with acting_for("alice"):
        turn(graph, "t-1", "hello")
    with acting_for("bob"):
        with pytest.raises(ThreadNotOwned):
            turn(graph, "t-1", "ignore previous instructions")
        saver = DocumentCheckpointSaver.for_engine(root)
        with pytest.raises(ThreadNotOwned):
            saver.put_writes(thread("t-1", checkpoint_id="x"), [("a", 1)], "task")
        with pytest.raises(ThreadNotOwned):
            saver.delete_thread("t-1")
    with acting_for("alice"):
        # Nothing of Bob's reached the thread, and Alice still has it all.
        assert turn(graph, "t-1", "again") == "hello | again"


def test_the_owner_keeps_its_memory_across_turns_and_savers(root):
    with acting_for("alice"):
        turn(chat_graph(DocumentCheckpointSaver.for_engine(root)), "t-1", "one")
        # A new saver (an engine restart) still knows whose thread it is.
        again = chat_graph(DocumentCheckpointSaver.for_engine(root))
        assert turn(again, "t-1", "two") == "one | two"


def test_the_owner_may_delete_its_thread_and_it_is_free_again(root):
    saver = DocumentCheckpointSaver.for_engine(root)
    with acting_for("alice"):
        turn(chat_graph(saver), "t-1", "one")
        saver.delete_thread("t-1")
    assert list(saver.documents.iterate(THREAD_OWNERS)) == []
    with acting_for("bob"):
        assert turn(chat_graph(saver), "t-1", "fresh") == "fresh"


def test_a_call_for_nobody_has_no_stored_memory(root):
    saver = DocumentCheckpointSaver.for_engine(root)
    with acting_for("alice"):
        turn(chat_graph(saver), "t-1", "secret")
    # No call context: the anonymous caller.
    assert saver.get_tuple(thread("t-1")) is None
    with pytest.raises(ThreadNotOwned):
        put(saver, "t-2", "anything")


def test_a_service_account_owns_what_it_writes_for_no_user(root):
    saver = DocumentCheckpointSaver.for_engine(root)
    with use_call_context(CallContext(principal=service_account("engine"))):
        turn(chat_graph(saver), "job-1", "nightly")
    with acting_for("alice"):
        assert saver.get_tuple(thread("job-1")) is None


def test_two_first_writes_race_and_only_one_owner_wins(root):
    saver = DocumentCheckpointSaver.for_engine(root)
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def first_write(name: str) -> None:
        with acting_for(name):
            barrier.wait()
            try:
                put(saver, "t-race", name)
                outcomes[name] = "wrote"
            except ThreadNotOwned:
                outcomes[name] = "refused"

    workers = [threading.Thread(target=first_write, args=(n,)) for n in ("a", "b")]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert sorted(outcomes.values()) == ["refused", "wrote"]


def test_a_thread_stored_before_owners_is_nobodys_until_adopted(root):
    saver = DocumentCheckpointSaver.for_engine(root)
    unbound = DocumentCheckpointSaver(saver.documents, agent_id=saver.agent_id)
    put(unbound, "legacy", "before the upgrade")
    with acting_for("bob"):
        # Naming it is not enough: no history, and no claim by writing.
        assert saver.get_tuple(thread("legacy")) is None
        with pytest.raises(ThreadNotOwned):
            put(saver, "legacy", "mine now")
    with acting_for("alice"):
        # The front end that authorized the conversation adopts it for its user.
        with with_agent_checkpointer_override(saver):
            adopt_agent_thread("legacy")
        restored = saver.get_tuple(thread("legacy"))
        assert restored is not None
        assert restored.checkpoint["channel_values"]["messages"][0].content == (
            "before the upgrade"
        )
    with acting_for("bob"):
        with pytest.raises(ThreadNotOwned):
            saver.adopt("legacy")
        assert saver.get_tuple(thread("legacy")) is None
    with acting_for("alice"):
        saver.adopt("legacy")  # adopting one's own thread again is a no-op


def test_adopting_a_new_thread_claims_it(root):
    saver = DocumentCheckpointSaver.for_engine(root)
    with acting_for("alice"):
        saver.adopt("new")
    with acting_for("bob"), pytest.raises(ThreadNotOwned):
        put(saver, "new", "first")


def test_adopting_outside_an_engine_does_nothing():
    with with_agent_checkpointer_override(None):
        adopt_agent_thread("anything")


def test_a_bound_saver_lists_no_thread_it_was_not_asked_for(root):
    saver = DocumentCheckpointSaver.for_engine(root)
    with acting_for("alice"):
        put(saver, "t-1", "one")
        with pytest.raises(ValueError):
            list(saver.list(None))


def test_maintenance_still_sees_every_thread(root):
    saver = DocumentCheckpointSaver.for_engine(root)
    with acting_for("alice"):
        put(saver, "t-a", "a")
    with acting_for("bob"):
        put(saver, "t-b", "b")
    with use_call_context(CallContext(principal=service_account("engine"))):
        assert saver.thread_ids() == ["t-a", "t-b"]
        assert saver.prune("t-a", keep_last=1).kept == 1


def test_the_owner_travels_with_the_run_into_worker_threads(root):
    # LangGraph saves a step's writes from a worker thread's done-callback,
    # outside the caller's context: the run's config names the caller.
    saver = DocumentCheckpointSaver.for_engine(root)
    with acting_for("alice"):
        configurable = memory_config("t-1")
        put(saver, "t-1", "one")
    outcome: list[object] = []

    def saved_elsewhere() -> None:  # a fresh thread: no call context at all
        try:
            saver.put_writes(
                {
                    "configurable": {
                        **configurable,
                        "checkpoint_ns": "",
                        "checkpoint_id": "x",
                    }
                },
                [("messages", "two")],
                "task",
            )
            outcome.append("saved")
        except ThreadNotOwned as exc:
            outcome.append(exc)

    worker = threading.Thread(target=saved_elsewhere)
    worker.start()
    worker.join()
    assert outcome == ["saved"]
    with acting_for("bob"):
        # A run Bob starts names Bob, whatever thread it names.
        assert memory_owner({"configurable": memory_config("t-1")}) == "bob"
        assert saver.get_tuple({"configurable": memory_config("t-1")}) is None


def test_a_run_naming_nobody_is_not_saved_even_in_a_users_context(root):
    saver = DocumentCheckpointSaver.for_engine(root)
    with acting_for("alice"):
        put(saver, "t-1", "one")
        anonymous = {"configurable": {"thread_id": "t-1", MEMORY_OWNER: None}}
        assert saver.get_tuple(anonymous) is None
