"""Agent memory bound to its owner: a LangGraph checkpointer over another.

Agents share one checkpoint scope, so a thread id alone would let anyone who
names it read or extend someone else's conversation. This saver wraps the
scope's saver and keeps each thread to its owner (``thread_owners``):

* the first principal to write a thread owns it; anyone else naming it reads
  nothing and may not write to it (``ThreadNotOwned``);
* a thread stored before owners existed is nobody's, and reading it claims
  nothing: it reads as empty. ``adopt`` hands that memory to the conversation
  it belongs to, when the conversation is older than owners
  (``ThreadOwnersPort.since``); otherwise the first write claims the thread
  *fresh*, and its owner sees only checkpoints from that write on;
* a call for nobody has no stored memory (``NoMemoryCaller``), unless the saver
  keeps memory for the anonymous caller (a standalone process's in-memory
  fallback).
"""

from __future__ import annotations

import asyncio
import threading
from collections import OrderedDict
from collections.abc import AsyncIterator, Iterator, Sequence
from datetime import datetime
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)
from langgraph.checkpoint.base.id import uuid6
from langgraph.checkpoint.memory import InMemorySaver
from naas_abi_core import logger
from naas_abi_core.engine.call_context import call_subject
from naas_abi_core.services.agent.thread_owners import (
    ANONYMOUS_OWNER,
    NoMemoryCaller,
    ThreadNotOwned,
    ThreadOwner,
    ThreadOwnersPort,
    as_utc,
    memory_owner,
    memory_run,
)

# Owners verified per run (``memory_config`` names the run): a run reads a
# thread's owner once, and a new run always asks the store again.
_KNOWN_RUNS = 10_000


class OwnerBoundSaver(BaseCheckpointSaver):
    """``inner``'s memory, each thread readable and writable by its owner only.

    ``anonymous``: a call for nobody keeps memory as one more principal
    (``ANONYMOUS_OWNER``). Only for memory that serves no one else: a
    standalone process's in-memory fallback. Maintenance (pruning, migration,
    listing every thread) goes to ``inner``, which checks no owner.
    """

    def __init__(
        self,
        inner: BaseCheckpointSaver,
        owners: ThreadOwnersPort,
        *,
        anonymous: bool = False,
    ) -> None:
        super().__init__(serde=inner.serde)
        self.inner = inner
        self.owners = owners
        self.anonymous = anonymous
        self._known: OrderedDict[tuple[str, str], ThreadOwner] = OrderedDict()
        self._known_lock = threading.Lock()

    @property
    def config_specs(self) -> list:
        return self.inner.config_specs

    def get_next_version(self, current: Any, channel: None) -> Any:
        return self.inner.get_next_version(current, channel)

    # --- owners ---------------------------------------------------------------------

    def _principal(self, subject: str | None) -> str | None:
        if subject is None and self.anonymous:
            return ANONYMOUS_OWNER
        return subject

    def _owner(self, thread_id: str, run: str | None) -> ThreadOwner | None:
        """The thread's owner: from the store, once per run."""
        if run is not None:
            with self._known_lock:
                known = self._known.get((run, thread_id))
            if known is not None:
                return known
        record = self.owners.get(thread_id)
        if record is not None:
            self._remember(thread_id, run, record)
        return record

    def _remember(self, thread_id: str, run: str | None, record: ThreadOwner) -> None:
        if run is None:
            return
        with self._known_lock:
            self._known[(run, thread_id)] = record
            self._known.move_to_end((run, thread_id))
            while len(self._known) > _KNOWN_RUNS:
                self._known.popitem(last=False)

    def _forget(self, thread_id: str) -> None:
        with self._known_lock:
            for key in [key for key in self._known if key[1] == thread_id]:
                del self._known[key]

    def _newest(self, thread_id: str) -> str | None:
        """The greatest checkpoint id ``inner`` holds for the thread, None when
        it holds none, read once per thread at its first claim. A saver that can
        tell it in one read does (``DocumentCheckpointSaver.newest_checkpoint_id``);
        a ``PostgresSaver`` lists a thread newest first, across namespaces
        (``ORDER BY checkpoint_id DESC``), so its first is it; only the in-memory
        saver, which lists per namespace, is read through."""
        newest = getattr(self.inner, "newest_checkpoint_id", None)
        if callable(newest):
            found = newest(thread_id)
            return None if found is None else str(found)
        limit = None if isinstance(self.inner, InMemorySaver) else 1
        history = iter(
            self.inner.list({"configurable": {"thread_id": thread_id}}, limit=limit)
        )
        try:
            return max(
                (str(item.config["configurable"]["checkpoint_id"]) for item in history),
                default=None,
            )
        finally:
            # A PostgresSaver holds its connection's lock while a listing is open.
            close = getattr(history, "close", None)
            if callable(close):
                close()

    def _claim(
        self,
        thread_id: str,
        principal: str | None,
        *,
        run: str | None = None,
        writing: str | None = None,
        adopt: bool = False,
    ) -> ThreadOwner:
        """The caller's record of the thread, claiming it if nobody holds it.

        A thread with memory stored before owners is claimed fresh unless
        ``adopt``: from ``writing``, the checkpoint a write stores or attaches
        to, when its id is greater than every stored one (this run's, just
        generated), else from now and above everything stored. Never at or
        below a stored checkpoint: its history would show.
        """
        if principal is None:
            raise NoMemoryCaller()
        record = self._owner(thread_id, run)
        if record is None:
            fresh = None
            newest = None if adopt else self._newest(thread_id)
            if newest is not None:
                if writing is not None and writing > newest:
                    fresh = writing
                else:
                    # "~" sorts after every character of a checkpoint id.
                    now = str(uuid6())
                    fresh = max(now, newest + "~")
                    if fresh != now:
                        # Stored ahead of this host's clock: the owner's new
                        # checkpoints stay hidden until the clock passes it.
                        logger.warning(
                            f"Agent memory thread {thread_id!r} holds a checkpoint "
                            "newer than this host's clock: its owner's new "
                            "checkpoints stay hidden until the clock catches up"
                        )
            record = self.owners.claim(thread_id, ThreadOwner(principal, fresh))
            self._remember(thread_id, run, record)
        if record.owner != principal:
            raise ThreadNotOwned()
        return record

    def _visible(self, config: RunnableConfig) -> ThreadOwner | None:
        """The caller's record of the thread ``config`` names, if it may read it.
        Reading claims nothing: a thread nobody holds reads as empty."""
        principal = self._principal(memory_owner(config))
        if principal is None:
            return None
        record = self._owner(config["configurable"]["thread_id"], memory_run(config))
        return record if record is not None and record.owner == principal else None

    def adopt(self, thread_id: str, existed_at: datetime | None = None) -> None:
        """Bind ``thread_id`` to the caller before a turn runs on it.

        For a front end that authorized the conversation as the caller's.
        Memory stored before owners is handed over only when the conversation
        ``existed_at`` before owners did; otherwise the thread is claimed
        fresh. ``ThreadNotOwned`` when another principal owns it.
        """
        older = existed_at is not None and as_utc(existed_at) < self.owners.since()
        self._claim(thread_id, self._principal(call_subject()), adopt=older)

    # --- LangGraph ------------------------------------------------------------------

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        record = self._visible(config)
        if record is None:
            return None
        found = self.inner.get_tuple(config)
        if found is None or not record.sees(
            found.config["configurable"]["checkpoint_id"]
        ):
            return None
        return found

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        if config is None:
            raise ValueError(
                "Agent memory bound to owners is listed one thread at a time"
            )
        if limit is not None and limit <= 0:
            return
        record = self._visible(config)
        if record is None:
            return
        count = 0
        inner_limit = limit if record.floor is None else None
        for found in self.inner.list(
            config, filter=filter, before=before, limit=inner_limit
        ):
            if not record.sees(found.config["configurable"]["checkpoint_id"]):
                continue
            yield found
            count += 1
            if limit is not None and count >= limit:
                return

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        # A first write over stored memory starts the owner's history here.
        self._claim(
            config["configurable"]["thread_id"],
            self._principal(memory_owner(config)),
            run=memory_run(config),
            writing=checkpoint["id"],
        )
        return self.inner.put(config, checkpoint, metadata, new_versions)

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        # LangGraph saves a run's first checkpoint and its first writes on
        # worker threads, in either order: writes that claim first start from
        # their checkpoint when it is newer than everything stored (this run's,
        # just generated), else from now, above everything stored.
        self._claim(
            config["configurable"]["thread_id"],
            self._principal(memory_owner(config)),
            run=memory_run(config),
            writing=config["configurable"].get("checkpoint_id"),
        )
        self.inner.put_writes(config, writes, task_id, task_path)

    def delete_thread(self, thread_id: str) -> None:
        """Its owner deletes a thread. One stored before owners, never claimed,
        is deleted through ``inner`` (maintenance); one never stored is a no-op."""
        principal = self._principal(call_subject())
        record = self._owner(thread_id, None)
        if record is None:
            if self._newest(thread_id) is not None:
                raise ThreadNotOwned(
                    "This conversation's memory predates owners: delete it as maintenance"
                )
            return
        if principal is None:
            raise NoMemoryCaller()
        if record.owner != principal:
            raise ThreadNotOwned()
        self.inner.delete_thread(thread_id)
        # The owner goes last: until then the thread stays its owner's.
        self.owners.release(thread_id)
        self._forget(thread_id)

    # --- async API ------------------------------------------------------------------

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return await asyncio.to_thread(self.get_tuple, config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        results = self.list(config, filter=filter, before=before, limit=limit)
        while (result := await asyncio.to_thread(next, results, None)) is not None:
            yield result

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return await asyncio.to_thread(
            self.put, config, checkpoint, metadata, new_versions
        )

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await asyncio.to_thread(self.put_writes, config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id: str) -> None:
        await asyncio.to_thread(self.delete_thread, thread_id)
