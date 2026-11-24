"""Whose agent memory a thread is.

Agents share a checkpoint scope (the engine's document memory, or the process's
fallback), so a thread id names a conversation for every agent and every
caller. ``OwnerBoundSaver`` binds each thread to the principal that first
writes it and answers nobody else: another caller naming the thread reads an
empty history and may not write to it. Who owns what is kept behind
``ThreadOwnersPort`` (``thread_owner_stores``: documents, PostgreSQL, memory).

The principal travels with the run: LangGraph saves a step's writes from a
worker thread's done-callback, outside the caller's context, so a graph run on
that memory names its caller in its config (``memory_config``) when the run
starts, in the caller's context.
"""

from __future__ import annotations

import os
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from naas_abi_core.engine.call_context import call_subject
from naas_abi_core.engine.context import get_default_agent_checkpointer

# The configurable key naming the run's caller. LangGraph copies configurable
# keys into checkpoint metadata, except those starting with "__".
MEMORY_OWNER = "__abi_memory_owner"
# The configurable key naming the run itself: a saver verifies a thread's owner
# once per run.
MEMORY_RUN = "__abi_memory_run"
# The principal of a call for nobody, where a saver keeps memory for it.
ANONYMOUS_OWNER = "anonymous"

FOREIGN_THREAD_MESSAGE = (
    "This conversation's memory belongs to someone else. Start a new conversation."
)
NO_CALLER_MESSAGE = (
    "Agent memory is kept only for a known caller: this turn runs for nobody."
)
CLAIM_RACE_MESSAGE = (
    "This conversation's memory changed hands while it was being opened: try again."
)
NOT_SHARED_MESSAGE = (
    "This conversation's memory could not be loaded: the agent memory is "
    "unreachable. Try again in a minute."
)


class ThreadNotOwned(PermissionError):
    """The thread's memory belongs to another principal."""

    def __init__(self, message: str = FOREIGN_THREAD_MESSAGE) -> None:
        super().__init__(message)


class NoMemoryCaller(ThreadNotOwned):
    """The call names no principal, and this memory keeps none for nobody."""

    def __init__(self, message: str = NO_CALLER_MESSAGE) -> None:
        super().__init__(message)


class ThreadClaimRace(RuntimeError):
    """The thread was released while being claimed: a retry settles it. Not a
    refusal: nobody else is known to own it."""

    def __init__(self, message: str = CLAIM_RACE_MESSAGE) -> None:
        super().__init__(message)


class AgentMemoryNotShared(RuntimeError):
    """``POSTGRES_URL`` names the agents' memory, but it cannot be reached:
    nothing can be adopted. It is tried again after a while."""

    def __init__(self, message: str = NOT_SHARED_MESSAGE) -> None:
        super().__init__(message)


@dataclass(frozen=True)
class ThreadOwner:
    """Who a thread belongs to, and from which checkpoint on it is theirs.

    ``floor``: a thread claimed over memory stored before owners starts fresh:
    only checkpoints whose id is at least ``floor`` are its owner's (checkpoint
    ids are time-ordered). None: the whole thread is theirs.
    """

    owner: str
    floor: str | None = None

    def sees(self, checkpoint_id: str) -> bool:
        return self.floor is None or checkpoint_id >= self.floor


class ThreadOwnersPort(ABC):
    """The owner of each thread of one memory scope. A record is created once
    (the first claim wins) and only ``release`` removes it."""

    @abstractmethod
    def get(self, thread_id: str) -> ThreadOwner | None:
        """The thread's owner, or None for a thread nobody claimed."""

    @abstractmethod
    def claim(self, thread_id: str, owner: ThreadOwner) -> ThreadOwner:
        """Record ``owner`` unless the thread has one: the record that holds.
        ``ThreadClaimRace`` when the thread is released while claiming."""

    @abstractmethod
    def release(self, thread_id: str) -> None:
        """Forget the thread's owner (its memory was deleted)."""

    @abstractmethod
    def since(self) -> datetime:
        """When this scope started binding owners (UTC), recorded on first use:
        memory stored before then may be adopted by the conversation it
        belongs to. Read from the store each time (a migration may move it)."""

    @abstractmethod
    def recorded_since(self) -> datetime | None:
        """``since`` if this scope ever bound owners, without recording it."""

    @abstractmethod
    def start_no_later_than(self, moment: datetime) -> None:
        """Move ``since`` back to ``moment`` if that is earlier: a scope copied
        from one that bound owners earlier inherits that start."""


def as_utc(moment: datetime) -> datetime:
    """``moment`` in UTC; a naive one is read as UTC (Nexus stores naive UTC)."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def memory_config(thread_id: str) -> dict[str, Any]:
    """The ``configurable`` of a graph run on ``thread_id`` for the caller."""
    return {
        "thread_id": thread_id,
        MEMORY_OWNER: call_subject(),
        MEMORY_RUN: uuid.uuid4().hex,
    }


def memory_owner(config: Any) -> str | None:
    """The principal a run's ``config`` is for: the one it names
    (``memory_config``), else the call's subject; None for nobody."""
    configurable = (config or {}).get("configurable") or {}
    if MEMORY_OWNER in configurable:
        owner = configurable[MEMORY_OWNER]
        return str(owner) if owner else None
    return call_subject()


def memory_run(config: Any) -> str | None:
    """The run a config belongs to (``memory_config``), if it names one."""
    configurable = (config or {}).get("configurable") or {}
    run = configurable.get(MEMORY_RUN)
    return str(run) if run else None


def adopt_agent_thread(thread_id: str, existed_at: datetime | None = None) -> None:
    """Bind ``thread_id`` to the caller in the agent memory agents share.

    For a front end that has itself authorized the conversation as the
    caller's (Nexus, for a conversation the user owns), before an agent turn
    runs on it: the engine's memory, else the shared memory of ``POSTGRES_URL``.
    ``existed_at``: when the conversation was created. Memory stored under the
    thread before owners is adopted only when the conversation is older than
    owners (``ThreadOwnersPort.since``); otherwise the thread is claimed fresh,
    and that memory stays out of reach. Without either memory (a process's own
    in-memory memory) there is nothing to adopt.

    The shared ``POSTGRES_URL`` memory is built here when no agent has built it
    yet (agents are built lazily, after this): one connection attempt, and after
    a failure none again for ``Agent.SHARED_POSTGRES_RETRY_SECONDS``.

    ``ThreadNotOwned`` when another principal owns it. Any other error, among
    them ``AgentMemoryNotShared`` (``POSTGRES_URL`` set but unreachable), means
    it was not adopted: do not run the turn then.
    """
    saver = get_default_agent_checkpointer()
    if saver is None:
        if not os.getenv("POSTGRES_URL"):
            return
        from naas_abi_core.services.agent.Agent import shared_postgres_checkpointer

        saver = shared_postgres_checkpointer()
        if saver is None:
            raise AgentMemoryNotShared()
    adopt = getattr(saver, "adopt", None)
    if callable(adopt):
        adopt(thread_id, existed_at)
