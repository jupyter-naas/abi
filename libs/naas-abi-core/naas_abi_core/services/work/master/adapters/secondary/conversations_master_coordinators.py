"""Coordinators as the Master reaches them, through the coordinators' own conversations. Their refusals become the
Master's. A coordinator's own Master writes to it as "your Master (request N)"."""

from collections.abc import Awaitable
from typing import Any, TypeVar

from naas_abi_core.services.work.coordinators.domain.conversations import Conversations
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorError,
    CoordinatorKey,
    CoordinatorNotFound,
    Kind,
    MasterSender,
    StartRefused,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    InvalidRequest as CoordinatorInvalid,
)
from naas_abi_core.services.work.coordinators.domain.views import (
    counts_json,
    entry_json,
)
from naas_abi_core.services.work.master.domain.agent import MasterAgent
from naas_abi_core.services.work.master.domain.models import (
    InvalidRequest,
    MasterError,
    MasterSession,
)

T = TypeVar("T")


class ConversationsMasterCoordinators:
    def __init__(
        self, conversations: Conversations, agent: MasterAgent | None = None
    ) -> None:
        """`agent`: the Masters, whose coordinators' own the overview names while they run."""
        self._conversations = conversations
        self._agent = agent

    async def overview(self) -> list[dict[str, Any]]:
        listed = []
        running = {}
        if self._agent is not None:
            running = {
                (m.key.kind.value, m.key.id): m
                for m in await self._agent.coordinators()
                if m.live or m.starting
            }
        for state, counts in await self._conversations.overview():
            name = await self._conversations.name(state.key)
            master = running.get((state.key.kind.value, state.key.id))
            listed.append(
                {
                    "name": name,
                    "label": state.label,
                    "enabled": state.enabled,
                    "live": state.live,
                    "starting": state.starting,
                    "queued": state.queued,
                    "error": state.error,
                    "counts": counts_json(counts),
                    "master": None
                    if master is None
                    else {
                        "request_id": master.request_id,
                        "live": master.live,
                        "starting": master.starting,
                        "session_id": master.session_id,
                    },
                }
            )
        return listed

    async def log(self, target: str, before: int | None, limit: int) -> dict[str, Any]:
        place = await _said(self._conversations.find(target))
        entries, more = await _said(self._conversations.page(place.key, before, limit))
        return {
            "coordinator": place.label,
            "entries": [entry_json(e) for e in entries],
            "more": more,
        }

    async def send(
        self, target: str, text: str, by: MasterSession | None = None
    ) -> dict[str, Any]:
        place = await _said(self._conversations.find(target))
        entry = await _said(
            self._conversations.from_master(place.key, text, _sender(by))
        )
        return {"coordinator": place.label, "entry": entry_json(entry)}


def _sender(by: MasterSession | None) -> MasterSender | None:
    """The coordinators domain's name for the Master that sends: none for the owner's."""
    if by is None or by.key.owners:
        return None
    return MasterSender(
        CoordinatorKey(Kind(by.key.kind.value), by.key.id),
        by.request_id,
        by.label or "",
    )


async def _said(work: Awaitable[T]) -> T:
    try:
        return await work
    except (CoordinatorInvalid, CoordinatorNotFound) as error:
        raise InvalidRequest(str(error)) from error
    except (StartRefused, CoordinatorError) as error:
        raise MasterError(str(error)) from error
