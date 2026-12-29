from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from naas_abi_core.services.work.board.domain.models import PullWork, Task, TaskWork


@dataclass
class _Record:
    branch: str | None = None
    base: str | None = None
    landing: str | None = None
    onto: str | None = None
    commit: str | None = None
    at: datetime | None = None
    sessions: int = 0
    pushed_to: str | None = None
    pull_request: str | None = None
    branch_note: str | None = None
    pull: PullWork | None = None
    pull_number: int | None = None
    waiting: str | None = None
    error: str | None = None
    nothing: str | None = None


class InMemoryLandingStatus:
    """Where tasks' work stands, for tests and previews: told what each task's sessions and landings did."""

    def __init__(self) -> None:
        self._records: dict[int, _Record] = {}

    async def started(self, task_id: int) -> None:
        self._records.setdefault(task_id, _Record()).sessions += 1

    async def built(self, task_id: int, branch: str, base: str = "main") -> None:
        record = self._records.setdefault(task_id, _Record())
        record.sessions += 1
        record.branch, record.base = branch, base

    async def landing(
        self,
        task_id: int,
        status: str,
        onto: str | None = None,
        commit: str | None = None,
        at: datetime | None = None,
        *,
        pushed_to: str | None = None,
        pull_request: str | None = None,
        branch_note: str | None = None,
        pull_number: int | None = None,
        waiting: str | None = None,
        error: str | None = None,
        nothing: str | None = None,
    ) -> None:
        record = self._records.setdefault(task_id, _Record())
        record.nothing = nothing
        record.landing, record.onto, record.commit, record.at = status, onto, commit, at
        record.pushed_to, record.pull_request, record.branch_note = (
            pushed_to,
            pull_request,
            branch_note,
        )
        record.pull_number, record.waiting, record.error = pull_number, waiting, error

    async def pulled(
        self,
        task_id: int,
        number: int | None = None,
        url: str | None = None,
        state: str | None = None,
        checks: tuple[tuple[str, str], ...] = (),
        reason: str | None = None,
        failed: bool = False,
    ) -> None:
        self._records.setdefault(task_id, _Record()).pull = PullWork(
            number, url, state, checks, reason, failed
        )

    async def of(
        self, tasks: Sequence[Task], lands: Mapping[int, str | None]
    ) -> dict[int, TaskWork]:
        work = {}
        for task in tasks:
            record = self._records.get(task.id, _Record())
            landing = lands.get(task.id)
            family = (
                task.family_branch if task.parent_id is None else None
            )  # a parent's whole job
            branch, base = (
                record.branch or family,
                record.base or (task.base if family else None),
            )
            landed = (
                landing is not None
                and task.stage == landing
                and (record.landing == "landed" if record.landing else branch is None)
            )
            landed_at = (
                (record.at if record.landing == "landed" else task.stage_since)
                if landed
                else None
            )
            work[task.id] = TaskWork(
                branch,
                base,
                record.landing,
                record.onto,
                record.commit,
                landed,
                landed_at,
                record.sessions,
                record.pushed_to,
                record.pull_request,
                record.branch_note,
                record.pull,
                record.pull_number,
                record.waiting,
                record.error,
                nothing=record.nothing,
            )
        return work
