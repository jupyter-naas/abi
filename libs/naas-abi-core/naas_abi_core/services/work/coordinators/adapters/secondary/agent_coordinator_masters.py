"""Coordinators' Masters through the master domain's `MasterAgent`: a coordinator's key and place become a
`MasterFor`, the Master's refusals the coordinators' own, and text goes to its Master as a prompt through the agent's
launcher (the `Runs` port), as a brief does."""

import logging
from collections.abc import Callable

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.coordinators.domain.conversations import sender_mark
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    NotDelivered,
    Place,
    StartRefused,
)
from naas_abi_core.services.work.coordinators.domain.request_models import MasterView
from naas_abi_core.services.work.master.domain.agent import MasterAgent
from naas_abi_core.services.work.master.domain.models import (
    CoordinatorMasterState,
    MasterError,
    MasterFor,
    MasterKey,
    MasterKind,
    NotMaster,
)

log = logging.getLogger(__name__)


class AgentCoordinatorMasters:
    def __init__(self, agent: Callable[[], MasterAgent]) -> None:
        """`agent`: the service's `MasterAgent`, read when used (it is made after the coordinators' requests, which it
        tells of each Master's life)."""
        self._agent = agent

    async def master(self, key: CoordinatorKey) -> MasterView | None:
        state = await self._agent().coordinator(_key(key))
        return _view(state) if state is not None else None

    async def start(
        self, place: Place, request_id: int, reason: str, by: Actor | None = None
    ) -> MasterView:
        coordinator = MasterFor(
            MasterKind(place.key.kind.value),
            place.key.id,
            place.label,
            sender_mark(place),
            place.person,
        )
        try:
            state = await self._agent().start_for(
                coordinator, request_id, reason, by=by
            )
        except MasterError as refused:
            raise StartRefused(str(refused)) from refused
        return _view(state)

    async def tell(self, key: CoordinatorKey, text: str) -> bool:
        try:
            return await self._agent().tell(_key(key), text)
        except NotMaster as none:
            raise NotDelivered(str(none)) from none
        except MasterError as refused:
            log.warning("prompting the Master of %s failed: %s", key, refused)
            raise NotDelivered(
                f"The agent session service didn't take it: {refused}"
            ) from refused


def _key(key: CoordinatorKey) -> MasterKey:
    return MasterKey(MasterKind(key.kind.value), key.id, key.person)


def _view(state: CoordinatorMasterState) -> MasterView:
    return MasterView(
        request_id=state.request_id,
        live=state.live,
        starting=state.starting,
        session_id=state.session_id,
        started_at=state.started_at,
        ended=state.ended.value if state.ended is not None else None,
        outcome=state.outcome,
        error=state.error,
    )
