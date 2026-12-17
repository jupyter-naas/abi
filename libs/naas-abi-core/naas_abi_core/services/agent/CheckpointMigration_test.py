"""Copying LangGraph threads from a checkpoint saver into the document service."""

from __future__ import annotations

import operator
from datetime import UTC, datetime
from typing import Annotated, TypedDict
from unittest.mock import MagicMock

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command
from naas_abi_core.services.agent.CheckpointMigration import (
    migrate_checkpoints,
    postgres_owners,
    postgres_source,
    postgres_thread_ids,
)
from naas_abi_core.services.agent.DocumentCheckpointSaver import (
    ENGINE_MEMORY_ID,
    ENGINE_MEMORY_NAMESPACE,
    DocumentCheckpointSaver,
    LegacyDocumentCheckpointReader,
)
from naas_abi_core.services.agent.OwnerBoundSaver import OwnerBoundSaver
from naas_abi_core.services.agent.SqliteCheckpointSaver import SqliteCheckpointSaver
from naas_abi_core.services.agent.tests.callers import acting_for
from naas_abi_core.services.agent.tests.checkpoint_saver__generic_test import (
    approval_graph,
    thread,
)
from naas_abi_core.services.agent.tests.langgraph_postgres import langgraph_postgres
from naas_abi_core.services.agent.tests.legacy_checkpoints import v1_saver
from naas_abi_core.services.agent.thread_owner_stores import (
    DocumentThreadOwners,
    InMemoryThreadOwners,
    PostgresThreadOwners,
)
from naas_abi_core.services.agent.thread_owners import (
    ThreadNotOwned,
    ThreadOwner,
    memory_config,
)
from naas_abi_core.services.document.DocumentFactory import DocumentFactory
from naas_abi_core.services.document.DocumentService import DocumentService


class _State(TypedDict):
    log: Annotated[list[str], operator.add]


def nested_graph() -> StateGraph:
    """A parent graph running a subgraph: checkpoints in a child namespace too."""
    child = StateGraph(_State)
    child.add_node("work", lambda state: {"log": ["child"]})
    child.add_edge(START, "work")
    child.add_edge("work", END)
    parent = StateGraph(_State)
    parent.add_node("child", child.compile())
    parent.add_edge(START, "child")
    parent.add_edge("child", END)
    return parent


@pytest.fixture(params=["memory", "sqlite"])
def source(request, tmp_path):
    """A legacy saver holding an interrupted thread and a finished nested one."""
    if request.param == "memory":
        saver = InMemorySaver()
    else:
        saver = SqliteCheckpointSaver(str(tmp_path / "legacy.sqlite"))
    approval_graph().compile(checkpointer=saver).invoke(
        {"log": ["start"]}, thread("pending")
    )
    nested_graph().compile(checkpointer=saver).invoke(
        {"log": ["start"]}, thread("nested")
    )
    return saver


@pytest.fixture
def target(tmp_path):
    root = DocumentService._for_engine(
        DocumentFactory.DocumentAdapterSQLite(str(tmp_path / "documents.sqlite"))
    )
    yield DocumentCheckpointSaver.for_engine(root)
    root.adapter.close()


def everything(saver):
    return list(saver.list(None))


def by_task(item) -> dict[str, list]:
    grouped: dict[str, list] = {}
    for task_id, channel, value in item.pending_writes:
        grouped.setdefault(task_id, []).append((channel, value))
    return grouped


def test_a_dry_run_only_reads_the_source(source):
    history = everything(source)
    summary = migrate_checkpoints(source)
    assert (summary.threads, summary.checkpoints, summary.writes) == (
        2,
        len(history),
        sum(len(item.pending_writes) for item in history),
    )
    assert (summary.copied, summary.present, summary.diverged) == (0, 0, [])
    assert summary.writes > 0  # the pending interrupt


def test_applying_copies_every_checkpoint_and_pending_write(source, target):
    summary = migrate_checkpoints(source, target)
    history = everything(source)
    assert (summary.copied, summary.present) == (len(history), 0)
    assert len(everything(target)) == len(history)
    namespaces = {item.config["configurable"]["checkpoint_ns"] for item in history}
    assert len(namespaces) > 1  # the subgraph's own history came along
    for item in history:
        copied = target.get_tuple(item.config)
        assert copied.config == item.config
        assert copied.parent_config == item.parent_config
        assert copied.metadata == item.metadata
        assert copied.checkpoint["channel_values"] == item.checkpoint["channel_values"]
        assert (
            copied.checkpoint["channel_versions"] == item.checkpoint["channel_versions"]
        )
        assert by_task(copied) == by_task(item)


def test_applying_again_changes_nothing(source, target):
    first = migrate_checkpoints(source, target)
    again = migrate_checkpoints(source, target)
    assert (again.copied, again.present) == (0, first.copied)
    assert len(everything(target)) == first.copied
    assert again.diverged == []


def test_a_migrated_thread_resumes_on_the_document_service(source, target):
    migrate_checkpoints(source, target)
    resumed = (
        approval_graph()
        .compile(checkpointer=target)
        .invoke(Command(resume="yes"), thread("pending"))
    )
    assert resumed["log"] == ["start", "approved:yes"]


def test_threads_continued_before_the_migration_are_reported(source, target):
    # The engine ran on documents before the copy: the conversation's head is
    # newer than the migrated history, which it will not see.
    approval_graph().compile(checkpointer=target).invoke(
        {"log": ["fresh"]}, thread("pending")
    )
    summary = migrate_checkpoints(source, target)
    assert summary.diverged == ["pending"]


def test_threads_continued_after_the_migration_are_not_reported(source, target):
    # agent_memory_migrate listed a chat continued after the cutover as
    # diverged: its new head descends from the copied one.
    migrate_checkpoints(source, target)
    approval_graph().compile(checkpointer=target).invoke(
        Command(resume="yes"), thread("pending")
    )

    summary = migrate_checkpoints(source, target, apply=False)

    assert summary.diverged == []
    assert summary.missing == 0


def test_a_source_that_moved_on_since_the_copy_is_not_reported(source, target):
    # The stored head is an older source checkpoint: the copy is behind, and
    # the next applied run completes it.
    migrate_checkpoints(source, target)
    approval_graph().compile(checkpointer=source).invoke(
        Command(resume="no"), thread("pending")
    )

    summary = migrate_checkpoints(source, target, apply=False)

    assert summary.diverged == []
    assert summary.missing > 0


def test_a_thread_continued_on_both_sides_since_the_copy_is_reported(
    source, target
):
    migrate_checkpoints(source, target)
    approval_graph().compile(checkpointer=target).invoke(
        Command(resume="yes"), thread("pending")
    )
    approval_graph().compile(checkpointer=source).invoke(
        Command(resume="no"), thread("pending")
    )

    summary = migrate_checkpoints(source, target, apply=False)

    assert summary.diverged == ["pending"]


def test_selected_threads_only(source, target):
    summary = migrate_checkpoints(source, target, threads=["nested"])
    assert summary.threads == 1
    assert {i.config["configurable"]["thread_id"] for i in everything(target)} == {
        "nested"
    }


def test_an_applied_run_counts_what_the_target_lacked(source, target):
    summary = migrate_checkpoints(source, target)
    assert summary.missing == summary.copied == len(everything(source))


def test_a_dry_run_against_the_target_reports_without_writing(source, target):
    approval_graph().compile(checkpointer=target).invoke(
        {"log": ["fresh"]}, thread("pending")
    )
    before = everything(target)

    summary = migrate_checkpoints(source, target, apply=False)

    assert summary.diverged == ["pending"]
    assert (summary.missing, summary.present, summary.copied) == (
        len(everything(source)),
        0,
        0,
    )
    assert len(everything(target)) == len(before)


def test_a_dry_run_after_the_copy_finds_everything_present(source, target):
    migrate_checkpoints(source, target)

    summary = migrate_checkpoints(source, target, apply=False)

    assert (summary.present, summary.missing, summary.copied) == (
        len(everything(source)),
        0,
        0,
    )
    assert summary.diverged == []


@pytest.fixture
def postgres_url():
    with langgraph_postgres() as url:
        yield url


def test_postgres_source_reads_langgraph_s_tables(postgres_url, target):
    from langgraph.checkpoint.postgres import PostgresSaver

    with PostgresSaver.from_conn_string(postgres_url) as saver:
        approval_graph().compile(checkpointer=saver).invoke(
            {"log": ["start"]}, thread("pending")
        )

    with postgres_source(postgres_url) as (source, thread_ids):
        assert thread_ids == ["pending"]
        summary = migrate_checkpoints(source, target, threads=thread_ids)

    assert summary.copied == summary.checkpoints > 0
    resumed = (
        approval_graph()
        .compile(checkpointer=target)
        .invoke(Command(resume="yes"), thread("pending"))
    )
    assert resumed["log"] == ["start", "approved:yes"]


def test_postgres_thread_ids_come_from_the_checkpoints_table():
    cursor = MagicMock()
    cursor.fetchall.return_value = [{"thread_id": "a"}, {"thread_id": "b"}]
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    assert postgres_thread_ids(connection) == ["a", "b"]
    statement = cursor.execute.call_args.args[0]
    assert "DISTINCT thread_id" in statement and "checkpoints" in statement


# --- schema 1 documents to schema 2 ----------------------------------------------------


@pytest.fixture
def engine_namespace(tmp_path):
    root = DocumentService._for_engine(
        DocumentFactory.DocumentAdapterSQLite(str(tmp_path / "engine.sqlite"))
    )
    yield root.for_namespace(ENGINE_MEMORY_NAMESPACE)
    root.adapter.close()


def test_schema_1_threads_copy_to_schema_2_and_continue(engine_namespace):
    legacy = v1_saver(engine_namespace, ENGINE_MEMORY_ID)
    approval_graph().compile(checkpointer=legacy).invoke(
        {"log": ["start"]}, thread("old")
    )
    target = DocumentCheckpointSaver(
        engine_namespace, agent_id=ENGINE_MEMORY_ID, legacy_reads=False
    )
    target.setup()
    source = LegacyDocumentCheckpointReader(engine_namespace, agent_id=ENGINE_MEMORY_ID)
    assert source.thread_ids() == ["old"]

    dry = migrate_checkpoints(source, threads=source.thread_ids())
    applied = migrate_checkpoints(source, target, threads=source.thread_ids())
    again = migrate_checkpoints(source, target, threads=source.thread_ids())
    assert dry.checkpoints == applied.copied == again.present > 0
    assert again.copied == 0
    resumed = (
        approval_graph()
        .compile(checkpointer=target)
        .invoke(Command(resume="yes"), thread("old"))
    )
    assert resumed["log"] == ["start", "approved:yes"]


def test_a_schema_1_thread_already_continued_in_schema_2_is_not_diverged(
    engine_namespace,
):
    legacy = v1_saver(engine_namespace, ENGINE_MEMORY_ID)
    approval_graph().compile(checkpointer=legacy).invoke(
        {"log": ["start"]}, thread("old")
    )
    engine = DocumentCheckpointSaver(engine_namespace, agent_id=ENGINE_MEMORY_ID)
    engine.setup()
    # The engine read the schema 1 head and went on in schema 2.
    approval_graph().compile(checkpointer=engine).invoke(
        Command(resume="ok"), thread("old")
    )

    target = DocumentCheckpointSaver(
        engine_namespace, agent_id=ENGINE_MEMORY_ID, legacy_reads=False
    )
    source = LegacyDocumentCheckpointReader(engine_namespace, agent_id=ENGINE_MEMORY_ID)
    summary = migrate_checkpoints(source, target, threads=source.thread_ids())
    assert summary.diverged == []
    assert summary.copied > 0


# --- owners go with their threads (agent memory bound to its owner, #909) -----------------


def _owned_target(tmp_path):
    root = DocumentService._for_engine(
        DocumentFactory.DocumentAdapterSQLite(str(tmp_path / "target.sqlite"))
    )
    target = DocumentCheckpointSaver.for_engine(root)
    owners = DocumentThreadOwners(target.documents, agent_id=target.agent_id)
    owners.setup()  # the first NATS boot: its own start, later than the source's
    return root, target, owners


def _legacy_source():
    """PostgreSQL memory with owners: "pending" Alice's, "nested" Bob's from a
    floor (below its checkpoints here: they all show to him)."""
    source = InMemorySaver()
    approval_graph().compile(checkpointer=source).invoke(
        {"log": ["start"]}, thread("pending")
    )
    nested_graph().compile(checkpointer=source).invoke(
        {"log": ["start"]}, thread("nested")
    )
    owners = InMemoryThreadOwners()
    owners.start_no_later_than(datetime(2026, 1, 1, tzinfo=UTC))
    owners.claim("pending", ThreadOwner("alice"))
    owners.claim("nested", ThreadOwner("bob", floor="0-floor"))
    return source, owners


def test_owners_and_their_floors_arrive_before_the_checkpoints(tmp_path):
    source, source_owners = _legacy_source()
    root, target, target_owners = _owned_target(tmp_path)

    summary = migrate_checkpoints(
        source, target, source_owners=source_owners, target_owners=target_owners
    )

    assert summary.owners == 2 and summary.owner_conflicts == []
    assert target_owners.get("pending") == ThreadOwner("alice")
    assert target_owners.get("nested") == ThreadOwner("bob", floor="0-floor")
    # The documents' start moved back to PostgreSQL's: a conversation created
    # in between adopts nothing.
    assert target_owners.since() == datetime(2026, 1, 1, tzinfo=UTC)
    memory = OwnerBoundSaver(target, target_owners)
    between = datetime(2026, 6, 1)
    with acting_for("mallory"):
        for thread_id in ("pending", "nested"):
            with pytest.raises(ThreadNotOwned):
                memory.adopt(thread_id, between)
    with acting_for("bob"):
        assert memory.get_tuple({"configurable": memory_config("nested")}) is not None
    with acting_for("alice"):
        assert memory.get_tuple({"configurable": memory_config("pending")}) is not None
    root.adapter.close()


def test_a_dry_run_counts_owners_and_writes_none(tmp_path):
    source, source_owners = _legacy_source()
    root, target, target_owners = _owned_target(tmp_path)
    started = target_owners.since()

    summary = migrate_checkpoints(
        source,
        target,
        apply=False,
        source_owners=source_owners,
        target_owners=target_owners,
    )

    assert summary.owners == 2
    assert target_owners.get("pending") is None
    assert target_owners.since() == started
    root.adapter.close()


def test_an_owner_the_target_already_has_is_kept_and_reported(tmp_path):
    source, source_owners = _legacy_source()
    root, target, target_owners = _owned_target(tmp_path)
    target_owners.claim("pending", ThreadOwner("carol"))

    summary = migrate_checkpoints(
        source, target, source_owners=source_owners, target_owners=target_owners
    )

    assert summary.owner_conflicts == ["pending"]
    assert target_owners.get("pending") == ThreadOwner("carol")
    # None of Alice's checkpoints land in Carol's thread.
    assert target.newest_checkpoint_id("pending") is None
    assert summary.copied == sum(
        1 for _ in target.list({"configurable": {"thread_id": "nested"}})
    )
    root.adapter.close()


def test_the_same_owner_with_a_lower_floor_on_the_target_gets_no_copy(tmp_path):
    """The source's floor hid checkpoints from its owner: a target record that
    hides less would show them."""
    source, source_owners = _legacy_source()
    root, target, target_owners = _owned_target(tmp_path)
    target_owners.claim("nested", ThreadOwner("bob"))  # no floor

    summary = migrate_checkpoints(
        source, target, source_owners=source_owners, target_owners=target_owners
    )

    assert summary.owner_conflicts == ["nested"]
    assert target.newest_checkpoint_id("nested") is None
    root.adapter.close()


def test_a_carried_owner_does_not_see_what_the_target_held_before_owners(tmp_path):
    """The target already holds "pending" from before owners (schema 2 and
    schema 1, which agents read too): the carried owner sees only what was
    copied."""
    root, target, target_owners = _owned_target(tmp_path)
    reader = DocumentCheckpointSaver(target.documents, agent_id=target.agent_id)
    old_v1 = v1_saver(target.documents, target.agent_id)
    approval_graph().compile(checkpointer=old_v1).invoke(
        {"log": ["schema 1, someone else"]}, thread("pending")
    )
    approval_graph().compile(checkpointer=reader).invoke(
        {"log": ["schema 2, someone else"]}, thread("pending")
    )
    source, source_owners = _legacy_source()  # written now: newer than those

    summary = migrate_checkpoints(
        source, target, source_owners=source_owners, target_owners=target_owners
    )

    assert summary.owners == 2 and summary.copied > 0
    memory = OwnerBoundSaver(reader, target_owners)
    with acting_for("alice"):
        seen = list(memory.list({"configurable": memory_config("pending")}))
        assert seen
        assert all(
            "someone else" not in str(item.checkpoint["channel_values"]) for item in seen
        )
        head = memory.get_tuple({"configurable": memory_config("pending")})
        assert head is not None and head.checkpoint["channel_values"]["log"] == ["start"]
    root.adapter.close()


def test_a_postgres_source_carries_its_owner_tables(tmp_path):
    """The job's path: owners read from the PostgresSaver's own connection."""
    import psycopg
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row

    with langgraph_postgres() as url:
        with PostgresSaver.from_conn_string(url) as saver:
            approval_graph().compile(checkpointer=saver).invoke(
                {"log": ["start"]}, thread("pending")
            )
        with psycopg.connect(url, autocommit=True, row_factory=dict_row) as conn:
            owners = PostgresThreadOwners(conn)
            owners.setup()
            owners.claim("pending", ThreadOwner("alice", floor="0-floor"))
            started = owners.since()
        root, target, target_owners = _owned_target(tmp_path)
        with postgres_source(url) as (source, available):
            summary = migrate_checkpoints(
                source,
                target,
                threads=available,
                source_owners=postgres_owners(source),
                target_owners=target_owners,
            )
        assert summary.owners == 1
        assert target_owners.get("pending") == ThreadOwner("alice", floor="0-floor")
        assert target_owners.since() == started
        root.adapter.close()


def test_a_postgres_source_without_owner_tables_carries_nothing(tmp_path):
    with langgraph_postgres() as url:
        from langgraph.checkpoint.postgres import PostgresSaver

        with PostgresSaver.from_conn_string(url) as saver:
            approval_graph().compile(checkpointer=saver).invoke(
                {"log": ["start"]}, thread("pending")
            )
        root, target, target_owners = _owned_target(tmp_path)
        started = target_owners.since()
        with postgres_source(url) as (source, available):
            summary = migrate_checkpoints(
                source,
                target,
                threads=available,
                source_owners=postgres_owners(source),
                target_owners=target_owners,
            )
        assert summary.threads == 1 and summary.owners == 0
        assert target_owners.since() == started
        root.adapter.close()


def test_a_thread_nobody_owned_is_not_copied_into_someone_elses(tmp_path):
    """The old shared "1" has no owner in PostgreSQL; on documents Bob wrote "1"
    first: none of PostgreSQL's checkpoints reach him."""
    source = InMemorySaver()
    approval_graph().compile(checkpointer=source).invoke(
        {"log": ["the shared default's"]}, thread("1")
    )
    root, target, target_owners = _owned_target(tmp_path)
    target_owners.claim("1", ThreadOwner("bob"))

    summary = migrate_checkpoints(
        source, target, source_owners=InMemoryThreadOwners(), target_owners=target_owners
    )

    assert summary.owner_conflicts == ["1"] and summary.copied == 0
    assert target.newest_checkpoint_id("1") is None
    root.adapter.close()


def test_a_thread_nobody_owned_beneath_an_owners_floor_is_reported_not_copied(tmp_path):
    source = InMemorySaver()
    approval_graph().compile(checkpointer=source).invoke({"log": ["old"]}, thread("1"))
    root, target, target_owners = _owned_target(tmp_path)
    target_owners.claim("1", ThreadOwner("bob", floor="ffffffff-floor"))

    summary = migrate_checkpoints(
        source, target, source_owners=InMemoryThreadOwners(), target_owners=target_owners
    )

    assert summary.hidden_by_floor == ["1"] and summary.owner_conflicts == []
    assert target.newest_checkpoint_id("1") is None
    root.adapter.close()


def test_a_floor_that_hides_every_source_checkpoint_counts_nothing_carried(tmp_path):
    """Bob's PostgreSQL floor is above everything PostgreSQL holds of the
    thread: copying would show him nothing, so nothing is copied or recorded."""
    source, source_owners = _legacy_source()
    source_owners.release("nested")
    source_owners.claim("nested", ThreadOwner("bob", floor="ffffffff-floor"))
    root, target, target_owners = _owned_target(tmp_path)

    summary = migrate_checkpoints(
        source, target, source_owners=source_owners, target_owners=target_owners
    )

    assert summary.hidden_by_floor == ["nested"] and summary.owners == 1  # "pending"
    assert target_owners.get("nested") is None
    assert target.newest_checkpoint_id("nested") is None
    root.adapter.close()


def test_newer_memory_on_the_target_reports_the_thread_instead_of_hiding_it(tmp_path):
    """Diverged: the documents hold "pending" from before owners, newer than
    PostgreSQL's. Carried, Alice's floor would sit above every copied checkpoint
    and she would see none of her history: reported, not carried."""
    source, source_owners = _legacy_source()  # written first: older
    root, target, target_owners = _owned_target(tmp_path)
    reader = DocumentCheckpointSaver(target.documents, agent_id=target.agent_id)
    approval_graph().compile(checkpointer=reader).invoke(
        {"log": ["newer, nobody's"]}, thread("pending")
    )

    summary = migrate_checkpoints(
        source,
        target,
        threads=["pending"],
        source_owners=source_owners,
        target_owners=target_owners,
    )

    assert summary.hidden_by_floor == ["pending"] and summary.owners == 0
    assert target_owners.get("pending") is None
    root.adapter.close()
