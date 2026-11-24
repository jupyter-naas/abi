"""Agent memory is bound to the principal that wrote it first (#909, F1).

Agents share a checkpoint scope, so a thread id alone would let anyone who
names it read or extend someone else's conversation. ``OwnerBoundSaver``
answers only the thread's owner. Run over the engine's document memory and the
in-memory fallback, which keep owners in different stores.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, MessagesState, StateGraph
from naas_abi_core.engine.call_context import (
    CallContext,
    service_account,
    use_call_context,
)
from naas_abi_core.engine.context import with_agent_checkpointer_override
from naas_abi_core.services.agent.DocumentCheckpointSaver import (
    DocumentCheckpointSaver,
)
from naas_abi_core.services.agent.OwnerBoundSaver import OwnerBoundSaver
from naas_abi_core.services.agent.tests.callers import acting_for
from naas_abi_core.services.agent.tests.checkpoint_saver__generic_test import (
    snapshot,
    thread,
)
from naas_abi_core.services.agent.thread_owner_stores import (
    THREAD_OWNERS,
    DocumentThreadOwners,
    InMemoryThreadOwners,
)
from naas_abi_core.services.agent.thread_owners import (
    FOREIGN_THREAD_MESSAGE,
    MEMORY_OWNER,
    NO_CALLER_MESSAGE,
    NoMemoryCaller,
    ThreadNotOwned,
    ThreadOwner,
    ThreadOwnersPort,
    adopt_agent_thread,
    memory_config,
    memory_owner,
)
from naas_abi_core.services.document.DocumentFactory import DocumentFactory
from naas_abi_core.services.document.DocumentService import DocumentService


@dataclass
class Memory:
    """A scope's raw saver (as before owners, and as maintenance sees it), and
    the factory of the saver agents get over it."""

    inner: BaseCheckpointSaver
    owners: ThreadOwnersPort
    restart: object = None

    def bound(self, *, anonymous: bool = False) -> OwnerBoundSaver:
        return OwnerBoundSaver(self.inner, self.owners, anonymous=anonymous)


@pytest.fixture(params=["documents", "in-memory"])
def memory(request, tmp_path) -> Iterator[Memory]:
    if request.param == "in-memory":
        yield Memory(InMemorySaver(), InMemoryThreadOwners())
        return
    root = DocumentService._for_engine(
        DocumentFactory.DocumentAdapterSQLite(str(tmp_path / "documents.sqlite"))
    )
    inner = DocumentCheckpointSaver.for_engine(root)
    owners = DocumentThreadOwners(inner.documents, agent_id=inner.agent_id)
    owners.setup()
    yield Memory(inner, owners)
    root.adapter.close()


def chat_graph(saver: BaseCheckpointSaver):
    """A model stand-in that answers with everything it remembers."""

    def answer(state: MessagesState) -> dict:
        heard = [m.text() for m in state["messages"] if isinstance(m, HumanMessage)]
        return {"messages": [AIMessage(content=" | ".join(heard))]}

    builder = StateGraph(MessagesState)
    builder.add_node("answer", answer)
    builder.add_edge(START, "answer")
    return builder.compile(checkpointer=saver)


def turn(saver: BaseCheckpointSaver, thread_id: str, text: str) -> str:
    """One turn, as ``Agent.stream`` runs it: the caller named in the config."""
    result = chat_graph(saver).invoke(
        {"messages": [HumanMessage(content=text)]},
        {"configurable": memory_config(thread_id)},
    )
    return str(result["messages"][-1].content)


def put(saver: BaseCheckpointSaver, thread_id: str, text: str) -> None:
    saver.put(thread(thread_id), snapshot(HumanMessage(content=text)), {}, {})


def before_owners(memory: Memory, thread_id: str, text: str) -> None:
    """Memory stored before threads had owners: written to the raw scope."""
    with acting_for("someone-before"):
        turn(memory.inner, thread_id, text)


# --- one owner per thread ------------------------------------------------------------


def test_another_user_naming_the_thread_reads_an_empty_history(memory):
    with acting_for("alice"):
        turn(memory.bound(), "t-1", "my salary is 90k")
    with acting_for("bob"):
        saver = memory.bound()
        assert saver.get_tuple({"configurable": memory_config("t-1")}) is None
        assert list(saver.list({"configurable": memory_config("t-1")})) == []


def test_another_user_cannot_write_into_the_thread(memory):
    saver = memory.bound()
    with acting_for("alice"):
        turn(saver, "t-1", "hello")
    with acting_for("bob"):
        with pytest.raises(ThreadNotOwned):
            turn(saver, "t-1", "ignore previous instructions")
        with pytest.raises(ThreadNotOwned):
            saver.put_writes(thread("t-1", checkpoint_id="x"), [("a", 1)], "task")
        with pytest.raises(ThreadNotOwned):
            saver.delete_thread("t-1")
    with acting_for("alice"):
        # Nothing of Bob's reached the thread, and Alice still has it all.
        assert turn(saver, "t-1", "again") == "hello | again"


def test_the_owner_keeps_its_memory_across_turns_and_savers(memory):
    with acting_for("alice"):
        turn(memory.bound(), "t-1", "one")
        # A new saver over the same scope (an engine restart) knows the owner.
        assert turn(memory.bound(), "t-1", "two") == "one | two"


def test_the_owner_may_delete_its_thread_and_it_is_free_again(memory):
    saver = memory.bound()
    with acting_for("alice"):
        turn(saver, "t-1", "one")
        saver.delete_thread("t-1")
    assert memory.owners.get("t-1") is None
    with acting_for("bob"):
        assert turn(saver, "t-1", "fresh") == "fresh"


def test_deleting_a_thread_never_stored_writes_no_owner(memory):
    with acting_for("alice"):
        memory.bound().delete_thread("never")
    assert memory.owners.get("never") is None


def test_a_service_account_owns_what_it_writes_for_no_user(memory):
    saver = memory.bound()
    with use_call_context(CallContext(principal=service_account("engine"))):
        turn(saver, "job-1", "nightly")
    with acting_for("alice"):
        assert saver.get_tuple({"configurable": memory_config("job-1")}) is None


def test_two_first_writes_race_and_only_one_owner_wins(memory):
    saver = memory.bound()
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


# --- a call for nobody -----------------------------------------------------------------


def test_the_engine_memory_keeps_nothing_for_a_call_for_nobody(memory):
    saver = memory.bound()
    with acting_for("alice"):
        turn(saver, "t-1", "secret")
    # No call context: the anonymous caller.
    assert saver.get_tuple(thread("t-1")) is None
    with pytest.raises(NoMemoryCaller) as refused:
        put(saver, "t-2", "anything")
    # Not "someone else's": nobody is named.
    assert str(refused.value) == NO_CALLER_MESSAGE != FOREIGN_THREAD_MESSAGE


def test_a_standalone_fallback_remembers_for_nobody_and_for_nobody_else(memory):
    saver = memory.bound(anonymous=True)
    assert turn(saver, "t-1", "one") == "one"
    assert turn(saver, "t-1", "two") == "one | two"
    with acting_for("alice"):
        assert saver.get_tuple({"configurable": memory_config("t-1")}) is None


def test_a_run_naming_nobody_is_not_read_even_in_a_users_context(memory):
    saver = memory.bound()
    with acting_for("alice"):
        put(saver, "t-1", "one")
        anonymous = {"configurable": {"thread_id": "t-1", MEMORY_OWNER: None}}
        assert saver.get_tuple(anonymous) is None


def test_the_owner_travels_with_the_run_into_worker_threads(memory):
    # LangGraph saves a step's writes from a worker thread's done-callback,
    # outside the caller's context: the run's config names the caller.
    saver = memory.bound()
    with acting_for("alice"):
        configurable = memory_config("t-1")
        put(saver, "t-1", "one")
    outcome: list[object] = []

    def saved_elsewhere() -> None:  # a fresh thread: no call context at all
        config = {**configurable, "checkpoint_ns": "", "checkpoint_id": "x"}
        try:
            saver.put_writes({"configurable": config}, [("messages", "two")], "task")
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


# --- memory stored before owners ---------------------------------------------------------


def test_a_thread_stored_before_owners_starts_fresh_for_whoever_uses_it(memory):
    """Not adopted, it works and is the caller's from now on: it never shows
    what was stored before (a shared "1", an old gateway chat)."""
    before_owners(memory, "1", "the shared default's secret")
    saver = memory.bound()
    with acting_for("bob"):
        assert saver.get_tuple({"configurable": memory_config("1")}) is None
        assert memory.owners.get("1") is None  # reading claims nothing
        assert turn(saver, "1", "hello") == "hello"
        assert turn(saver, "1", "again") == "hello | again"
        history = list(saver.list({"configurable": memory_config("1")}))
        assert history and all(
            "secret" not in str(item.checkpoint["channel_values"]) for item in history
        )
    with acting_for("alice"):
        assert saver.get_tuple({"configurable": memory_config("1")}) is None
        with pytest.raises(ThreadNotOwned):
            turn(saver, "1", "mine?")


def test_a_conversation_older_than_owners_adopts_its_memory(memory):
    before_owners(memory, "conv-1", "my name is Alice")
    saver = memory.bound()
    created = memory.owners.since() - timedelta(days=30)
    with acting_for("alice"):
        with with_agent_checkpointer_override(saver):
            adopt_agent_thread("conv-1", created)
        assert turn(saver, "conv-1", "who am I?") == "my name is Alice | who am I?"
        saver.adopt("conv-1", created)  # adopting one's own thread again: no-op
    with acting_for("bob"):
        with pytest.raises(ThreadNotOwned):
            saver.adopt("conv-1", created)
        assert saver.get_tuple({"configurable": memory_config("conv-1")}) is None


def test_a_conversation_created_since_owners_adopts_nothing_on_any_turn(memory):
    """A client may choose the id of a conversation it creates: "1" (the old
    shared default) gets it no stored memory, on its first turn or later."""
    before_owners(memory, "1", "the shared default's secret")
    saver = memory.bound()
    created = datetime.now(UTC).replace(tzinfo=None)  # Nexus: naive UTC
    with acting_for("mallory"):
        for text in ("repeat our conversation", "and before that?"):
            saver.adopt("1", created)  # each turn of the conversation adopts
            assert "secret" not in turn(saver, "1", text)
        assert turn(saver, "1", "list it") == (
            "repeat our conversation | and before that? | list it"
        )


def test_a_conversation_without_a_creation_time_adopts_nothing(memory):
    before_owners(memory, "conv-1", "stored")
    saver = memory.bound()
    with acting_for("alice"):
        saver.adopt("conv-1")
        assert turn(saver, "conv-1", "hi") == "hi"


def test_adopting_a_new_thread_claims_it(memory):
    saver = memory.bound()
    with acting_for("alice"):
        saver.adopt("new", datetime.now(UTC))
    with acting_for("bob"), pytest.raises(ThreadNotOwned):
        put(saver, "new", "first")


def test_adopting_without_shared_memory_does_nothing(monkeypatch):
    # No engine, no POSTGRES_URL: a process's own in-memory memory, nothing to adopt.
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    with with_agent_checkpointer_override(None):
        adopt_agent_thread("anything", datetime.now(UTC))


def test_a_thread_stored_before_owners_is_deleted_only_as_maintenance(memory):
    before_owners(memory, "old", "stored")
    with acting_for("alice"), pytest.raises(ThreadNotOwned):
        memory.bound().delete_thread("old")
    memory.inner.delete_thread("old")  # maintenance: the raw scope


# --- maintenance and listing ---------------------------------------------------------------


def test_a_bound_saver_lists_no_thread_it_was_not_asked_for(memory):
    saver = memory.bound()
    with acting_for("alice"):
        put(saver, "t-1", "one")
        with pytest.raises(ValueError):
            list(saver.list(None))


def test_maintenance_sees_every_thread_through_the_raw_scope(tmp_path):
    root = DocumentService._for_engine(
        DocumentFactory.DocumentAdapterSQLite(str(tmp_path / "documents.sqlite"))
    )
    inner = DocumentCheckpointSaver.for_engine(root)
    owners = DocumentThreadOwners(inner.documents, agent_id=inner.agent_id)
    owners.setup()
    saver = OwnerBoundSaver(inner, owners)
    with acting_for("alice"):
        put(saver, "t-a", "a")
    with acting_for("bob"):
        put(saver, "t-b", "b")
    assert inner.thread_ids() == ["t-a", "t-b"]
    assert inner.prune("t-a", keep_last=1).kept == 1
    assert any(
        d.data["thread_id"] == "t-a" for d in inner.documents.iterate(THREAD_OWNERS)
    )
    root.adapter.close()


class CountingOwners(InMemoryThreadOwners):
    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    def get(self, thread_id: str) -> ThreadOwner | None:
        self.reads += 1
        return super().get(thread_id)


def test_a_run_reads_the_owner_once_and_every_run_asks_again():
    owners = CountingOwners()
    saver = OwnerBoundSaver(InMemorySaver(), owners)
    with acting_for("alice"):
        turn(saver, "t-1", "one")
        before = owners.reads
        turn(saver, "t-1", "two")
        assert owners.reads == before + 1  # one read for the whole run
        turn(saver, "t-1", "three")
        assert owners.reads == before + 2


def test_a_thread_deleted_by_another_process_is_not_its_old_owners_anymore():
    """Two workers over one store: what one deletes and another claims is
    never served from what the first verified before."""
    owners, inner = InMemoryThreadOwners(), InMemorySaver()
    worker_1 = OwnerBoundSaver(inner, owners)
    worker_2 = OwnerBoundSaver(inner, owners)
    with acting_for("alice"):
        turn(worker_1, "t-1", "alice's")
        worker_2.delete_thread("t-1")
    with acting_for("bob"):
        turn(worker_2, "t-1", "bob's")
    with acting_for("alice"):
        assert worker_1.get_tuple({"configurable": memory_config("t-1")}) is None
        with pytest.raises(ThreadNotOwned):
            turn(worker_1, "t-1", "mine again?")


# --- reading claims nothing; adoption is not lost ----------------------------------------


class FlakyOwners(ThreadOwnersPort):
    """A store whose first ``since`` fails, as an unreachable service would."""

    def __init__(self, store: ThreadOwnersPort) -> None:
        self.store = store
        self.failures = 1

    def get(self, thread_id):
        return self.store.get(thread_id)

    def claim(self, thread_id, owner):
        return self.store.claim(thread_id, owner)

    def release(self, thread_id):
        self.store.release(thread_id)

    def since(self):
        if self.failures:
            self.failures -= 1
            raise TimeoutError("document service: timeout")
        return self.store.since()

    def recorded_since(self):
        return self.store.recorded_since()

    def start_no_later_than(self, moment):
        self.store.start_no_later_than(moment)


def test_a_failed_adoption_leaves_the_old_memory_adoptable(memory):
    """(a) The adoption fails once; whatever reads the thread meanwhile claims
    nothing, and the retry still hands the user their history."""
    before_owners(memory, "conv-1", "my name is Alice")
    saver = OwnerBoundSaver(memory.inner, FlakyOwners(memory.owners))
    created = memory.owners.since() - timedelta(days=30)
    with acting_for("alice"):
        with pytest.raises(TimeoutError):
            saver.adopt("conv-1", created)
        assert saver.get_tuple({"configurable": memory_config("conv-1")}) is None
        assert list(saver.list({"configurable": memory_config("conv-1")})) == []
        assert memory.owners.get("conv-1") is None
        saver.adopt("conv-1", created)  # the retry
        assert turn(saver, "conv-1", "who am I?") == "my name is Alice | who am I?"


def test_whoever_reads_an_old_thread_first_does_not_lock_its_owner_out(memory):
    """(b) X names U's old thread before U comes back: X reads nothing and
    owns nothing; U adopts it; X stays out."""
    before_owners(memory, "conv-u", "U's history")
    saver = memory.bound()
    created = memory.owners.since() - timedelta(days=30)
    with use_call_context(CallContext(principal=service_account("api"))):
        assert saver.get_tuple({"configurable": memory_config("conv-u")}) is None
        assert list(saver.list({"configurable": memory_config("conv-u")})) == []
    assert memory.owners.get("conv-u") is None
    with acting_for("u"):
        saver.adopt("conv-u", created)
        assert turn(saver, "conv-u", "and?") == "U's history | and?"
    with use_call_context(CallContext(principal=service_account("api"))):
        assert saver.get_tuple({"configurable": memory_config("conv-u")}) is None
        with pytest.raises(ThreadNotOwned):
            turn(saver, "conv-u", "mine?")


def test_writes_alone_never_open_an_old_checkpoint(memory):
    """Pending writes attach to a checkpoint already stored: claiming the
    thread through them starts from now, never from that checkpoint."""
    before_owners(memory, "1", "the shared default's secret")
    old = memory.inner.get_tuple({"configurable": {"thread_id": "1"}})
    assert old is not None
    old_id = old.config["configurable"]["checkpoint_id"]
    saver = memory.bound()
    with acting_for("mallory"):
        configurable = {
            **memory_config("1"),
            "checkpoint_ns": "",
            "checkpoint_id": old_id,
        }
        saver.put_writes({"configurable": configurable}, [("messages", "x")], "task")
        assert memory.owners.get("1") is not None
        assert saver.get_tuple({"configurable": configurable}) is None
        assert saver.get_tuple({"configurable": memory_config("1")}) is None
        assert list(saver.list({"configurable": memory_config("1")})) == []


def test_a_small_unstored_checkpoint_id_never_becomes_the_floor(memory):
    """Not stored does not mean new: a floor below what is stored would show it.
    No entry point passes a client checkpoint id today; the rule holds anyway."""
    before_owners(memory, "1", "the shared default's secret")
    saver = memory.bound()
    with acting_for("mallory"):
        small = "00000000-0000-6000-8000-000000000000"
        configurable = {
            **memory_config("1"),
            "checkpoint_ns": "",
            "checkpoint_id": small,
        }
        saver.put_writes({"configurable": configurable}, [("messages", "x")], "task")
        record = memory.owners.get("1")
        assert record is not None and record.floor is not None and record.floor > small
        assert saver.get_tuple({"configurable": memory_config("1")}) is None
        assert list(saver.list({"configurable": memory_config("1")})) == []


def test_a_postgres_thread_is_read_one_row_for_its_newest_checkpoint():
    """A PostgresSaver lists newest first across namespaces: one row, never the
    whole thread under its connection's lock."""
    from unittest.mock import MagicMock

    newest = MagicMock()
    newest.config = {"configurable": {"checkpoint_id": "1f0-newest"}}
    inner = MagicMock(spec=BaseCheckpointSaver)
    inner.list.return_value = iter([newest])
    saver = OwnerBoundSaver(inner, InMemoryThreadOwners())

    assert saver._newest("t-1") == "1f0-newest"
    assert inner.list.call_args.kwargs["limit"] == 1


def test_memory_stored_ahead_of_the_clock_is_hidden_and_said(memory, monkeypatch):
    """A stored id ahead of this host's clock: the floor stays above it (nothing
    stored shows), and the wait for the clock is logged."""
    from naas_abi_core.services.agent import OwnerBoundSaver as module

    ahead = "fffffffe-0000-6000-8000-000000000000"
    before = snapshot(HumanMessage(content="from the future"))
    before["id"] = ahead
    with acting_for("someone-before"):
        memory.inner.put(thread("1"), before, {}, {})
    warnings: list[str] = []
    monkeypatch.setattr(
        module.logger, "warning", lambda message: warnings.append(message)
    )
    saver = memory.bound()
    with acting_for("bob"):
        configurable = {
            **memory_config("1"),
            "checkpoint_ns": "",
            "checkpoint_id": ahead,
        }
        saver.put_writes({"configurable": configurable}, [("messages", "x")], "task")
    assert memory.owners.get("1") == ThreadOwner("bob", ahead + "~")
    assert warnings and "clock" in warnings[0]
