"""The contract of ``ThreadOwnersPort``, held by every store of thread owners.

PostgreSQL runs on ``DOCUMENT_TEST_POSTGRES_DSN`` (a throwaway schema), and
skips without it.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from naas_abi_core.services.agent.thread_owner_stores import (
    DocumentThreadOwners,
    InMemoryThreadOwners,
    PostgresThreadOwners,
)
from naas_abi_core.services.agent.thread_owners import ThreadOwner, ThreadOwnersPort
from naas_abi_core.services.document.DocumentFactory import DocumentFactory
from naas_abi_core.services.document.DocumentService import DocumentService


@pytest.fixture(params=["memory", "documents", "postgres"])
def store(request, tmp_path) -> Iterator[ThreadOwnersPort]:
    if request.param == "memory":
        yield InMemoryThreadOwners()
    elif request.param == "documents":
        root = DocumentService._for_engine(
            DocumentFactory.DocumentAdapterSQLite(str(tmp_path / "documents.sqlite"))
        )
        documents = DocumentThreadOwners(
            root.for_namespace("memory"), agent_id="engine.v1"
        )
        documents.setup()
        yield documents
        root.adapter.close()
    else:
        import psycopg
        from naas_abi_core.services.agent.tests.langgraph_postgres import (
            langgraph_postgres,
        )
        from psycopg.rows import dict_row

        with (
            langgraph_postgres() as url,
            psycopg.connect(url, autocommit=True, row_factory=dict_row) as conn,
        ):
            owners = PostgresThreadOwners(conn, lock=threading.Lock())
            owners.setup()
            yield owners


def test_a_thread_nobody_claimed_has_no_owner(store):
    assert store.get("t-1") is None


def test_the_first_claim_holds(store):
    alice = ThreadOwner("alice")
    assert store.claim("t-1", alice) == alice
    assert store.claim("t-1", ThreadOwner("bob")) == alice
    assert store.get("t-1") == alice


def test_a_claim_keeps_its_floor(store):
    fresh = ThreadOwner("alice", floor="1f0-floor")
    store.claim("t-1", fresh)
    assert store.get("t-1") == fresh
    assert store.get("t-1").sees("1f1") and not store.get("t-1").sees("1ef")


def test_a_released_thread_may_be_claimed_again(store):
    store.claim("t-1", ThreadOwner("alice"))
    store.release("t-1")
    store.release("t-1")  # releasing twice is no error
    assert store.get("t-1") is None
    assert store.claim("t-1", ThreadOwner("bob")) == ThreadOwner("bob")


def test_threads_are_independent(store):
    store.claim("t-1", ThreadOwner("alice"))
    store.claim("t-2", ThreadOwner("bob"))
    assert store.get("t-1") == ThreadOwner("alice")
    assert store.get("t-2") == ThreadOwner("bob")


def test_the_start_of_owners_is_recorded_once(store):
    first = store.since()
    assert first.tzinfo is not None and first <= datetime.now(UTC)
    assert store.since() == first


def test_concurrent_claims_agree_on_one_owner(store):
    barrier = threading.Barrier(4)
    held: list[ThreadOwner] = []

    def claim(name: str) -> None:
        barrier.wait()
        held.append(store.claim("t-race", ThreadOwner(name)))

    workers = [threading.Thread(target=claim, args=(f"u{i}",)) for i in range(4)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert len(set(held)) == 1
    assert store.get("t-race") == held[0]


def test_a_document_scope_records_its_start_once_across_restarts(tmp_path):
    root = DocumentService._for_engine(
        DocumentFactory.DocumentAdapterSQLite(str(tmp_path / "documents.sqlite"))
    )
    first = DocumentThreadOwners(root.for_namespace("memory"), agent_id="engine.v1")
    first.setup()
    again = DocumentThreadOwners(root.for_namespace("memory"), agent_id="engine.v1")
    again.setup()
    assert again.since() == first.since()
    root.adapter.close()
