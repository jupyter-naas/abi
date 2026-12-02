from dataclasses import replace
from datetime import UTC, datetime

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    NotDelivered,
    Place,
    StartRefused,
)
from naas_abi_core.services.work.coordinators.domain.request_models import MasterView


class InMemoryCoordinatorMasters:
    """Each coordinator's Master by key. A start is starting until `run` makes it live on an agent session; `end` ends
    it. `refusal` refuses every start, saying it. `started` records each start (key, request, reason), `started_by` who
    approved each, `told` what was typed into each; `sends` False types it without sending it, as a busy Master's prompt
    does."""

    def __init__(self) -> None:
        self.views: dict[CoordinatorKey, MasterView] = {}
        self.refusal: str | None = None
        self.started: list[tuple[CoordinatorKey, int, str]] = []
        self.started_by: list[Actor | None] = []
        self.told: list[tuple[CoordinatorKey, str]] = []
        self.sends = True

    async def master(self, key: CoordinatorKey) -> MasterView | None:
        return self.views.get(key)

    async def start(
        self, place: Place, request_id: int, reason: str, by: Actor | None = None
    ) -> MasterView:
        if self.refusal is not None:
            raise StartRefused(self.refusal)
        current = self.views.get(place.key)
        if current is not None and current.running:
            raise StartRefused(
                f"{place.label} has a Master already: talk to it, or wait until it ends."
            )
        view = MasterView(
            request_id, live=False, starting=True, started_at=datetime.now(UTC)
        )
        self.views[place.key] = view
        self.started.append((place.key, request_id, reason))
        self.started_by.append(by)
        return view

    async def tell(self, key: CoordinatorKey, text: str) -> bool:
        view = self.views.get(key)
        if view is None or not view.live:
            raise NotDelivered("No Master of this coordinator is live.")
        self.told.append((key, text))
        return self.sends

    def run(self, key: CoordinatorKey, session_id: str = "m1") -> MasterView:
        """Its Master is live now, on that agent session."""
        view = self.views[key] = replace(
            self.views[key], live=True, starting=False, session_id=session_id
        )
        return view

    def end(
        self,
        key: CoordinatorKey,
        ended: str,
        outcome: str | None = None,
        error: str | None = None,
    ) -> MasterView:
        """Its Master ended that way: `finished`, `idle`, `stopped`, `gone` or `failed`."""
        view = self.views[key] = replace(
            self.views[key],
            live=False,
            starting=False,
            ended=ended,
            outcome=outcome,
            error=error,
        )
        return view
