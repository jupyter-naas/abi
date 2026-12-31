from collections.abc import Iterable

from naas_abi_core.services.work.board.adapters.secondary.target_refusals import (
    BUILD_CUTTING,
    DISCARDING,
    LANDING,
)
from naas_abi_core.services.work.board.domain.models import Built


class InMemoryTargetRules:
    """Builds and landings as tests and previews set them, by task. `set`: "cutting" for a build in a checkout of its own
     that is starting, anything else (or nothing) for one that lets the branch change. `set_landing`: "landing" or
     "discarding" holds the branch, "landed" has landed, anything else lets it change. `set_built`: where the task built
    , a checkout on a branch or the project checkout."""

    def __init__(self) -> None:
        self._builds: dict[int, str] = {}
        self._landings: dict[int, str] = {}
        self._built: dict[int, Built] = {}

    def set_built(self, task_id: int, branch: str | None, shared: bool = False) -> None:
        """The task built in a checkout of its own on `branch`, or with `shared`, in the project's shared checkout;
        without either, never."""
        if shared:
            self._built[task_id] = Built()
        elif branch is None:
            self._built.pop(task_id, None)
        else:
            self._built[task_id] = Built(branch)

    def set_landing(self, task_id: int, landing: str | None) -> None:
        if landing is None:
            self._landings.pop(task_id, None)
        else:
            self._landings[task_id] = landing

    def set(self, task_id: int, build: str | None) -> None:
        if build is None:
            self._builds.pop(task_id, None)
        else:
            self._builds[task_id] = build

    async def refusal(self, task_id: int) -> str | None:
        return BUILD_CUTTING if self._builds.get(task_id) == "cutting" else None

    async def refusals(
        self, task_ids: Iterable[int], project_ids: Iterable[int]
    ) -> dict[int, str]:
        return {
            task_id: BUILD_CUTTING
            for task_id in task_ids
            if self._builds.get(task_id) == "cutting"
        }

    async def landing(self, task_id: int) -> str | None:
        return {"landing": LANDING, "discarding": DISCARDING}.get(
            self._landings.get(task_id, "")
        )

    async def landed(self, task_id: int) -> bool:
        return self._landings.get(task_id) == "landed"

    async def built(self, task_id: int) -> Built | None:
        return self._built.get(task_id)
