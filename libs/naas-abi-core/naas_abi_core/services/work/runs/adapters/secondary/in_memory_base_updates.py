from typing import Any

from naas_abi_core.services.work.runs.domain.models import (
    BaseState,
    BaseUpdate,
    Checkout,
)


class InMemoryBaseUpdates:
    """Bringing a base up to date, for tests: it records each call into `calls` (the git adapter's own, to see the
    order) and answers `outcome`, or raises it when it is an exception."""

    def __init__(
        self,
        calls: list[tuple[Any, ...]] | None = None,
        outcome: BaseUpdate | Exception = BaseUpdate(
            BaseState.FAST_FORWARDED, "origin/main", "7a2ge7"
        ),
    ) -> None:
        self.calls = calls if calls is not None else []
        self.outcome = outcome

    async def bring_up_to_date(self, repo: Checkout, target: str) -> BaseUpdate:
        self.calls.append(("bring_up_to_date", repo, target))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome
