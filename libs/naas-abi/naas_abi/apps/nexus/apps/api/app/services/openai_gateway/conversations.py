"""A gateway chat kept as the person's Nexus conversation (#2047).

What ``/api/v1/chat/completions`` answers a portal's people (External viewers) is a chat
of theirs: each turn is recorded, after the answer, as their conversation of the
workspace the turn is decided in, as the Nexus chat stores one (``services/chat``): the
conversation ``openai-<chat id>`` (the id of the reply's marker), titled by its first
prompt, then the user's message and the assistant's answer (without the marker). So it
is listed with their Nexus chats, opened, exported and deleted there.

Only the levels of ``RECORDED_LEVELS`` are recorded (``kept_for``): the gateway's other
callers (Continue on a coding station, whose prompts are code; an app) keep their turns
out of Nexus's chats. Widen it to record them too.

The record is the conversation, not the agent's memory: the gateway names the agent's
memory thread itself (bound to the user since #2051), so a conversation continued in
Nexus may start with an empty agent memory.

Two turns of a chat may both start its conversation (the first record still writing past
``RECORD_SECONDS`` when the next turn comes): the one that loses the create appends to
the other's conversation.

Recorded only where the caller may write their own conversations (``SendMessage`` in
that workspace), and never into someone else's or another workspace's (a marker names
a conversation, it does not prove it is one's own). For a relying app's token (#2051)
that is decided within the app's scope: an app without ``nexus:SendMessage`` has its
people's turns answered, not recorded. Best effort: a failure is logged,
the gateway's answer never changes.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from naas_abi.agents.conversation_title import conversation_title_from_prompt
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]
_session_factory: SessionFactory | None = None
PREFIX = "openai-"


def configure(factory: SessionFactory | None) -> SessionFactory | None:
    """Use ``factory`` for the sessions the turns are recorded in (None: the API's own
    database); returns the one before (a test puts it back)."""
    global _session_factory
    before, _session_factory = _session_factory, factory
    return before


def _sessions() -> SessionFactory:
    if _session_factory is not None:
        return _session_factory
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal

    return AsyncSessionLocal


# The levels whose gateway turns are kept as Nexus conversations: a portal's people.
RECORDED_LEVELS: frozenset[str] = frozenset({"external_viewer"})
# How long the gateway waits for a record before it ends its answer (the write goes on).
RECORD_SECONDS = 3.0


async def kept_for(user: Any) -> bool:
    """Whether ``user``'s gateway turns are recorded: their level is one of
    ``RECORDED_LEVELS``. Never raises (no level known: not recorded)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS

    try:
        return await MEMBERSHIPS.level_of(str(user.id)) in RECORDED_LEVELS
    except Exception:  # noqa: BLE001 - a record, never a failed answer
        logger.exception("The level of a gateway caller could not be read: turn not recorded")
        return False


def conversation_id(chat_id: str) -> str:
    """The Nexus conversation of a gateway chat."""
    return f"{PREFIX}{chat_id}"


async def _may_write(user: Any, workspace_id: str, conversation: str) -> bool:
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

    return await AUTHZ.allowed(
        "SendMessage", user=user, workspace=workspace_id, id=(str(user.id), conversation)
    )


async def record_turn(
    *,
    user: Any,
    workspace_id: str,
    chat_id: str,
    agent: str,
    prompt: str,
    answer: str,
) -> bool:
    """Record a gateway turn as the user's conversation in ``workspace_id``. True when
    it was; never raises."""
    from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.secondary.postgres import (
        ChatSecondaryAdapterPostgres,
    )

    conversation = conversation_id(chat_id)
    try:
        if not await _may_write(user, workspace_id, conversation):
            return False
        now = datetime.now(UTC).replace(tzinfo=None)
        async with _sessions()() as session:
            store = ChatSecondaryAdapterPostgres(db=session)
            found = await store.get_conversation_by_id(conversation)
            if found is None:
                try:
                    await store.create_conversation(
                        conversation_id=conversation,
                        workspace_id=workspace_id,
                        user_id=str(user.id),
                        title=conversation_title_from_prompt(prompt) or agent,
                        agent=agent,
                        now=now,
                    )
                    # The conversation alone first: another turn of the chat may be
                    # creating it too (a record still writing past RECORD_SECONDS).
                    await session.commit()
                except IntegrityError:
                    await session.rollback()
                    found = await store.get_conversation_by_id(conversation)
                    if found is None:
                        raise
            if found is not None and (
                found.user_id != str(user.id) or found.workspace_id != workspace_id
            ):
                logger.warning(
                    f"Gateway chat {chat_id} names conversation {conversation} of another "
                    "user or workspace: not recorded"
                )
                return False
            if prompt:
                await store.create_message(
                    message_id=f"msg-{uuid4().hex[:12]}",
                    conversation_id=conversation,
                    role="user",
                    content=prompt,
                    created_at=now,
                )
            await store.create_message(
                message_id=f"msg-{uuid4().hex[:12]}",
                conversation_id=conversation,
                role="assistant",
                content=answer,
                created_at=datetime.now(UTC).replace(tzinfo=None),
                agent=agent,
            )
            await store.touch_conversation(conversation, datetime.now(UTC).replace(tzinfo=None))
            await session.commit()
        return True
    except Exception:  # noqa: BLE001 - a record, never a failed answer
        logger.exception(f"Gateway chat {chat_id} could not be recorded as a conversation")
        return False


__all__ = [
    "PREFIX",
    "RECORDED_LEVELS",
    "RECORD_SECONDS",
    "configure",
    "conversation_id",
    "kept_for",
    "record_turn",
]
