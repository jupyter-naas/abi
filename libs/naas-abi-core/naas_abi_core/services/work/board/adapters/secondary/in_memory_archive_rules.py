from naas_abi_core.services.work.board.adapters.secondary.archive_refusals import (
    LANDING_RUNNING,
    LANDING_STARTING,
    WORK_DISCARDING,
)


class InMemoryArchiveRules:
    """Landings as tests and previews set them, by task: a landing status ("landing", "landed", "failed",
    "conflict", "not_landed", "discarding", "discarded"), "starting" for one not recorded yet, or "unlanded" for a
    checkout build that never landed, or "no_repository" for one that finished with nothing to land in a project with
    no repository. A task it doesn't know had nothing to land."""

    def __init__(self) -> None:
        self._landings: dict[int, str] = {}

    def set(self, task_id: int, landing: str | None) -> None:
        """None or "shared": nothing to land."""
        if landing is None or landing == "shared":
            self._landings.pop(task_id, None)
        else:
            self._landings[task_id] = landing

    async def refusal(self, task_id: int) -> str | None:
        refusals = {
            "starting": LANDING_STARTING,
            "landing": LANDING_RUNNING,
            "discarding": WORK_DISCARDING,
        }
        return refusals.get(self._landings.get(task_id, ""))

    async def auto_archivable(self, task_id: int) -> bool:
        return self._landings.get(task_id, "landed") in ("landed", "discarded")

    async def finished(self, task_id: int) -> bool:
        return (
            await self.auto_archivable(task_id)
            or self._landings.get(task_id) == "no_repository"
        )
