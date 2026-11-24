"""Whose agent memory a thread is.

The engine's agents share one checkpoint scope, so a thread id names a
conversation for every agent and every caller. The engine saver
(``DocumentCheckpointSaver.for_engine``) binds each thread to the principal
that writes it first and answers nobody else: another caller naming the thread
reads an empty history and may not write to it.

The principal travels with the run: LangGraph saves a step's writes from a
worker thread's done-callback, outside the caller's context, so a graph run on
that memory names its caller in its config (``memory_config``) when the run
starts, in the caller's context.
"""

from __future__ import annotations

from typing import Any

from naas_abi_core.engine.call_context import call_subject
from naas_abi_core.engine.context import get_default_agent_checkpointer

# The configurable key naming the run's caller. LangGraph copies configurable
# keys into checkpoint metadata, except those starting with "__".
MEMORY_OWNER = "__abi_memory_owner"


class ThreadNotOwned(PermissionError):
    """The thread's memory belongs to another principal, or the call has none."""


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


def adopt_agent_thread(thread_id: str) -> None:
    """Bind ``thread_id`` to the caller in the engine's agent memory.

    For a front end that has itself authorized the conversation as the
    caller's (Nexus, for a conversation the user already owned): a thread
    stored before memory had owners is then the caller's, and a new one is
    claimed. Does nothing outside an engine, or with a saver that binds no
    owners. ``ThreadNotOwned`` when another principal already owns it.
    """
    saver = get_default_agent_checkpointer()
    adopt = getattr(saver, "adopt", None)
    if callable(adopt) and getattr(saver, "bind_owners", False):
        adopt(thread_id)
