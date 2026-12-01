"""Ports of runs that the board uses: the stored runs, landings and pull request records. Adapters in `adapters/`,
shared tests in `adapters/contracts/`. The ports of the stage engine and of landing come with them."""

from typing import Protocol

from naas_abi_core.services.work.runs.domain.models import (
    PullRequestRecord,
    Run,
    TaskLanding,
)


class RunRepository(Protocol):
    async def save(self, run: Run) -> None:
        """Inserts or updates."""
        ...

    async def get(self, run_id: str) -> Run | None: ...

    async def delete(self, run_id: str) -> None: ...

    async def all(self) -> list[Run]: ...

    async def listed(self) -> list[Run]:
        """Every run, as the board lists them."""
        ...

    async def of_task(self, task_id: int) -> list[Run]:
        """Newest first."""
        ...

    async def live(self) -> list[Run]:
        """Runs that are live: starting, running, or stopped at a prompt (`NEEDS_YOU`)."""
        ...


class LandingRepository(Protocol):
    async def save(self, landing: TaskLanding) -> None:
        """Inserts or replaces the task's landing: a task keeps its latest one."""
        ...

    async def get(self, task_id: int) -> TaskLanding | None: ...

    async def all(self) -> list[TaskLanding]: ...

    async def delete(self, task_id: int) -> None: ...


class PullRequestRepository(Protocol):
    """A task's pull request record."""

    async def save(self, record: PullRequestRecord) -> None:
        """Replaces the task's record."""
        ...

    async def get(self, task_id: int) -> PullRequestRecord | None: ...

    async def all(self) -> list[PullRequestRecord]: ...

    async def open_pulls(self) -> list[PullRequestRecord]:
        """The records whose pull request is open: what the refresh reads."""
        ...

    async def delete(self, task_id: int) -> None: ...
