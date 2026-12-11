"""Copy LangGraph threads from a checkpoint saver into the document service.

Moves agent memory out of LangGraph's PostgreSQL tables (PostgresSaver), or out
of document schema 1 (``LegacyDocumentCheckpointReader``), into schema 2
(``DocumentCheckpointSaver``). The source is read through LangGraph's public
saver API and the target written through its ``put``/``put_writes``.

One-shot and idempotent. Without a target it is a dry run that only reads the
source; with one and ``apply=False``, a dry run that also reads the target, to
count what it lacks and list diverged threads. Applied, each checkpoint the
target lacks is written oldest first, so an interrupted run leaves complete
older history, and the target stores only what changed between steps. Pending
writes are sent again (the first write of a task wins: repeats change nothing).
Run it while no agent writes to the source.
A thread whose schema 2 history does not grow out of the source's (an engine
served it on documents before the copy) is reported as ``diverged``: its newer
head hides the copied history. A thread continued after the copy is not: its
stored chain passes through the source's head.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    CheckpointTuple,
)
from naas_abi_core.services.agent.thread_owners import ThreadOwner

if TYPE_CHECKING:
    from naas_abi_core.services.agent.DocumentCheckpointSaver import (
        DocumentCheckpointSaver,
    )
    from naas_abi_core.services.agent.thread_owners import ThreadOwnersPort


@dataclass
class MigrationSummary:
    threads: int = 0
    checkpoints: int = 0
    writes: int = 0
    # With a target: checkpoints it already had, those it lacked, and (applied
    # runs only) those written.
    copied: int = 0
    present: int = 0
    missing: int = 0
    # Threads whose schema 2 history does not continue the source's.
    diverged: list[str] = field(default_factory=list)
    # Owner records carried over (or, in a dry run, to carry).
    owners: int = 0
    # Threads not copied: the target holds them for another owner, for the same
    # owner with a lower floor, or (nobody's on the source) for anyone at all.
    owner_conflicts: list[str] = field(default_factory=list)
    # Threads not copied: their owner's floor on the target is above every
    # checkpoint the source holds (the target holds newer memory under that id
    # from before owners), so the copy would show nothing.
    hidden_by_floor: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def postgres_thread_ids(connection: Any) -> list[str]:
    """Thread IDs in LangGraph's PostgreSQL ``checkpoints`` table.

    LangGraph has no public thread listing, and ``PostgresSaver.list(None)``
    fetches every checkpoint at once; this reads only the IDs.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT DISTINCT thread_id FROM checkpoints ORDER BY thread_id")
        return [
            row["thread_id"] if isinstance(row, dict) else row[0]
            for row in cursor.fetchall()
        ]


@contextmanager
def postgres_source(url: str) -> Iterator[tuple[BaseCheckpointSaver, list[str]]]:
    """LangGraph's PostgreSQL saver on ``url`` and its thread IDs, read only."""
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg import Connection
    from psycopg.rows import dict_row

    with Connection.connect(
        url, autocommit=True, prepare_threshold=0, row_factory=dict_row
    ) as connection:
        yield PostgresSaver(connection), postgres_thread_ids(connection)


def postgres_owners(source: BaseCheckpointSaver) -> ThreadOwnersPort | None:
    """The thread owners kept beside a ``PostgresSaver`` (``PostgresThreadOwners``),
    read from its connection; None for another saver."""
    connection = getattr(source, "conn", None)
    if connection is None:
        return None
    from naas_abi_core.services.agent.thread_owner_stores import PostgresThreadOwners

    return PostgresThreadOwners(connection)


def migrate_checkpoints(
    source: BaseCheckpointSaver,
    target: DocumentCheckpointSaver | None = None,
    *,
    threads: Iterable[str] | None = None,
    apply: bool = True,
    source_owners: ThreadOwnersPort | None = None,
    target_owners: ThreadOwnersPort | None = None,
) -> MigrationSummary:
    """Copy ``threads`` (default: every thread ``source.list(None)`` finds).

    With ``apply=False`` nothing is written: the target is only read.

    With ``source_owners`` and ``target_owners``, who owns each thread goes too
    (agent memory bound to its owner, services/agent/AGENTS.md): the target's
    start of owners moves back to the source's when that is earlier, and each
    copied thread keeps its owner and floor, before its checkpoints arrive, so
    no conversation adopts what its owner, or a floor, kept out of reach. A
    record new on the target starts above what the target already holds under
    that id (it was nobody's there). Not copied at all, so its checkpoints never
    show to who must not see them: a thread the target holds for another owner,
    for the same owner with a lower floor, or, when nobody owns it on the source,
    for anyone (``owner_conflicts``); and one whose floor on the target hides
    every source checkpoint (``hidden_by_floor``, not counted as carried).
    """
    carry_owners = source_owners is not None and target_owners is not None
    if carry_owners and apply:
        started = source_owners.recorded_since()  # type: ignore[union-attr]
        if started is not None:
            target_owners.start_no_later_than(started)  # type: ignore[union-attr]
    if threads is None:
        threads = sorted(
            {item.config["configurable"]["thread_id"] for item in source.list(None)}
        )
    summary = MigrationSummary()
    for thread_id in threads:
        # Every checkpoint namespace of the thread (subgraphs included), newest first.
        history = list(source.list({"configurable": {"thread_id": thread_id}}))
        if not history:
            continue
        summary.threads += 1
        summary.checkpoints += len(history)
        summary.writes += sum(len(item.pending_writes or ()) for item in history)
        if carry_owners and not _carry_owner(
            source_owners,  # type: ignore[arg-type]
            target_owners,  # type: ignore[arg-type]
            target,
            thread_id,
            history,
            summary,
            apply=apply,
        ):
            continue
        if target is not None:
            _copy_thread(target, thread_id, history, summary, apply=apply)
    return summary


def _carry_owner(
    source: ThreadOwnersPort,
    target: ThreadOwnersPort,
    target_saver: DocumentCheckpointSaver | None,
    thread_id: str,
    history: list[CheckpointTuple],
    summary: MigrationSummary,
    *,
    apply: bool,
) -> bool:
    """Carry the thread's owner over; whether its checkpoints may follow."""
    newest_copied = max(
        str(item.config["configurable"]["checkpoint_id"]) for item in history
    )
    owner = source.get(thread_id)
    held = target.get(thread_id)
    if owner is None:
        if held is None:
            return True  # nobody's on either side: copied as nobody's
        if held.floor is not None and newest_copied < held.floor:
            summary.hidden_by_floor.append(thread_id)
        else:
            summary.owner_conflicts.append(thread_id)
        return False
    if held is not None:
        if held.owner != owner.owner or (held.floor or "") < (owner.floor or ""):
            summary.owner_conflicts.append(thread_id)
            return False
        floor = held.floor
    else:
        floor = owner.floor
        newest = target_saver.newest_checkpoint_id(thread_id) if target_saver else None
        if newest is not None:
            # Already on the target, nobody's (older documents, schema 1): kept
            # out of the carried owner's view. "~" sorts after an id's characters.
            floor = max(floor or "", newest + "~")
    if floor is not None and newest_copied < floor:
        summary.hidden_by_floor.append(thread_id)
        return False
    if held is None and apply:
        wanted = ThreadOwner(owner.owner, floor)
        if target.claim(thread_id, wanted) != wanted:  # claimed meanwhile
            summary.owner_conflicts.append(thread_id)
            return False
    summary.owners += 1
    return True


def _diverged(
    target: DocumentCheckpointSaver, thread_id: str, history: list[CheckpointTuple]
) -> bool:
    """Whether the stored thread does not grow out of the source's: its head is
    no source checkpoint (an incomplete copy's is) and the source's head is not
    on its chain (a continuation's is)."""
    stored = target.lineage(thread_id)
    head = next(stored, None)
    if head is None:
        return False
    source_ids = {item.config["configurable"]["checkpoint_id"] for item in history}
    if head in source_ids:
        return False
    # ``history`` is newest first: the root namespace's first item is its head.
    source_head = next(
        (
            item.config["configurable"]["checkpoint_id"]
            for item in history
            if item.config["configurable"]["checkpoint_ns"] == ""
        ),
        None,
    )
    return source_head is None or source_head not in stored


def _copy_thread(
    target: DocumentCheckpointSaver,
    thread_id: str,
    history: list[CheckpointTuple],
    summary: MigrationSummary,
    *,
    apply: bool,
) -> None:
    if _diverged(target, thread_id, history):
        summary.diverged.append(thread_id)
    for item in reversed(history):
        stored = target.contains(item.config)
        if stored:
            summary.present += 1
        else:
            summary.missing += 1
        if not apply:
            continue
        if not stored:
            configurable = item.config["configurable"]
            parent = {
                "thread_id": thread_id,
                "checkpoint_ns": configurable["checkpoint_ns"],
            }
            if item.parent_config is not None:
                parent["checkpoint_id"] = item.parent_config["configurable"][
                    "checkpoint_id"
                ]
            target.put(
                {"configurable": parent},
                item.checkpoint,
                item.metadata,
                item.checkpoint["channel_versions"],
            )
            summary.copied += 1
        for task_id, writes in _writes_by_task(item).items():
            # Ordinary and special writes apart, so ordinary ones keep their indices.
            for group in (
                [w for w in writes if w[0] not in WRITES_IDX_MAP],
                [w for w in writes if w[0] in WRITES_IDX_MAP],
            ):
                if group:
                    target.put_writes(item.config, group, task_id)


def _writes_by_task(item: CheckpointTuple) -> dict[str, list[tuple[str, Any]]]:
    grouped: dict[str, list[tuple[str, Any]]] = {}
    for task_id, channel, value in item.pending_writes or ():
        grouped.setdefault(task_id, []).append((channel, value))
    return grouped
