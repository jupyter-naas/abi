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

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from naas_abi_core.engine.call_context import call_subject
from naas_abi_core.engine.context import get_default_agent_checkpointer

# The configurable key naming the run's caller. LangGraph copies configurable
# keys into checkpoint metadata, except those starting with "__".
MEMORY_OWNER = "__abi_memory_owner"
# The principal of a call for nobody, where a saver keeps memory for it.
ANONYMOUS_OWNER = "anonymous"


class ThreadNotOwned(PermissionError):
    """The thread's memory belongs to another principal, or the call has none."""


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
        """Record ``owner`` unless the thread has one: the record that holds."""

    @abstractmethod
    def release(self, thread_id: str) -> None:
        """Forget the thread's owner (its memory was deleted)."""

    @abstractmethod
    def since(self) -> datetime:
        """When this scope started binding owners (UTC): memory stored before
        then may be adopted by the conversation it belongs to."""


def as_utc(moment: datetime) -> datetime:
    """``moment`` in UTC; a naive one is read as UTC (Nexus stores naive UTC)."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def memory_config(thread_id: str) -> dict[str, Any]:
    """The ``configurable`` of a graph run on ``thread_id`` for the caller."""
    return {"thread_id": thread_id, MEMORY_OWNER: call_subject()}


def memory_owner(config: Any) -> str | None:
    """The principal a run's ``config`` is for: the one it names
    (``memory_config``), else the call's subject; None for nobody."""
    configurable = (config or {}).get("configurable") or {}
    if MEMORY_OWNER in configurable:
        owner = configurable[MEMORY_OWNER]
        return str(owner) if owner else None
    return call_subject()


def adopt_agent_thread(thread_id: str, existed_at: datetime | None = None) -> None:
    """Bind ``thread_id`` to the caller in the engine's agent memory.

    For a front end that has itself authorized the conversation as the
    caller's (Nexus, for a conversation the user owns), before an agent turn
    runs on it. ``existed_at``: when the conversation was created. Memory
    stored under the thread before owners existed is adopted only when the
    conversation is older than owners (``ThreadOwnersPort.since``); otherwise
    the thread is claimed fresh, and that memory stays out of reach. Does
    nothing outside an engine. ``ThreadNotOwned`` when another principal owns it.
    """
    saver = get_default_agent_checkpointer()
    adopt = getattr(saver, "adopt", None)
    if callable(adopt):
        adopt(thread_id, existed_at)
