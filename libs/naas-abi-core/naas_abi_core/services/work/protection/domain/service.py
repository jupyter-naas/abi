"""The protection of the branches where tasks land.

A task lands by a merge, made by the platform's own forge account for a person who may merge. So nobody else pushes to
such a branch or merges into it on the forge. `LandingBranches` keeps the branches where a workspace's tasks land, and
gives each one that protection:

- when a project gets a repository or another default branch (`projects_changed`), with the branches its open tasks chose;
  and when a task chooses another branch that exists, records the one its build was cut from, or comes back from the
  archive (`lands_on`);
- when the workspace is adopted, for each project, so also for those from before the protection (`start`);
- again at a sweep (`retry`), when the forge refused it or did not answer, or when it was last given `CHECK_EVERY` ago: a
  protection somebody changed on the forge comes back.

A step that fails before its records, or the forge's answers, are stored leaves nothing to try again. So it is kept
(`_missed`), each project it is about says so (`states`), and the next sweep reads the projects and their tasks again and
asks the forge for each branch of those projects, until each answer is stored. A sweep reads them again each `CHECK_EVERY`
too, whatever was missed.

The record is written before the forge is asked: `source_control` reads it to refuse a write on such a branch
(`DocumentLandingBranches.lands_on`), whatever the forge says. A record stays while its project names the repository, but
for one: a branch that is not on the forge any more (deleted, or renamed), once no open task and no project default
names it. The protection on the forge stays after that: an administrator of the forge removes it there.

The branch of a split task's family, and a branch a task makes itself, are not landing branches: agents push there.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Callable, Coroutine, Iterable
from collections.abc import Set as AbstractSet
from datetime import datetime, timedelta
from typing import Any

from naas_abi_core.services.work.protection.domain.models import (
    BranchNotThere,
    LandingBranch,
    LandingBranchChanged,
    ProjectProtection,
    ProtectionFailed,
)
from naas_abi_core.services.work.protection.ports import (
    BranchProtection,
    LandingBranchRepository,
    ProjectPlaces,
)

log = logging.getLogger(__name__)

CHECK_EVERY = timedelta(hours=1)
UNKNOWN = "The forge gave no answer that can be read."
MISSED = (
    "The branches of {repository} where the project's tasks land could not be checked, so one of them may not be protected "
    "on the forge."
)
FAILED = (
    "{branch} in {repository} is not protected on the forge, so a person who may write to the repository can push to it "
    "there: {why}"
)
NOT_THERE = (
    "{branch} is not in {repository}, so the forge can't protect it yet, and a person who may write to the repository can "
    "make it there. It gets its protection at the first check after it is there."
)


class LandingBranches:
    def __init__(
        self,
        records: LandingBranchRepository,
        forge: BranchProtection,
        places: ProjectPlaces,
        clock: Callable[[], datetime],
        check_every: timedelta = CHECK_EVERY,
    ) -> None:
        self._records = records
        self._forge = forge
        self._places = places
        self._clock = clock
        self._check_every = check_every
        self._lock = asyncio.Lock()
        self._pending: set[asyncio.Task[None]] = set()
        # The projects a step failed for, until each of their branches has a stored answer; None: every one.
        self._missed: set[int | None] = set()
        self._followed_at: datetime | None = None

    # What it hears

    def start(self) -> None:
        """Each project of the workspace, in the background: the forge is asked for each branch again."""
        self._spawn(self._follow_now(again=True))

    def projects_changed(self) -> None:
        """A project was made, changed or deleted."""
        self._spawn(self._follow_now())

    def lands_on(self, project_id: int, branch: str) -> None:
        """A task of the project lands on `branch`, which exists: it chose it, or its build was cut from it."""
        self._spawn(self._chosen(project_id, branch), project_id)

    def sweep(self) -> None:
        """`retry` in the background, unless the forge still works on an earlier one."""
        if not self._lock.locked():
            self._spawn(self.retry())

    # Reads

    async def states(self) -> dict[int, ProjectProtection]:
        """By project that names a repository, whether the branches its tasks land on are protected. The records follow
        a project's change in the background: one of an earlier repository says nothing, and a default branch with no
        record yet, or no answer, is not protected yet."""
        records: dict[int, list[LandingBranch]] = {}
        for record in sorted(await self._records.all(), key=lambda r: r.chosen or ""):
            records.setdefault(record.project_id, []).append(record)
        found: dict[int, ProjectProtection] = {}
        for project_id, (repository, default) in (
            await self._places.projects()
        ).items():
            if repository is None:
                continue
            own = [
                r
                for r in records.get(project_id, ())
                if r.repository.lower() == repository.lower()
            ]
            said = [r.error for r in own if r.error]
            if self._missed & {project_id, None}:
                said.append(MISSED.format(repository=repository))
            found[project_id] = ProjectProtection(
                protected=not said
                and any(r.chosen == default for r in own)
                and all(r.protected_at is not None for r in own),
                # A default branch that a task also names has two records, and one reason.
                problem=" ".join(dict.fromkeys(said)) or None,
            )
        return found

    # Work

    async def retry(self) -> int:
        """Protects again each branch that has no protection, or whose last check is old. How many it asked for. When a
        step failed, or the last full read is old, it reads the projects and their tasks again first."""
        async with self._lock:
            if (
                self._missed
                or self._followed_at is None
                or self._clock() - self._followed_at >= self._check_every
            ):
                return await self._follow()
            asked, self._missed = await self._protect_all(await self._records.all())
            return asked

    async def settled(self) -> None:
        """Waits for the work in flight (tests, shutdown)."""
        while pending := [task for task in self._pending if not task.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    async def _follow_now(self, again: bool = False) -> None:
        async with self._lock:
            await self._follow(again)

    async def _follow(self, again: bool = False) -> int:
        """The records follow the projects: those of a repository a project no longer names go, and each project's
        default branch gets one, and each branch its open tasks chose. Then the forge protects what it does not protect
        yet (`again`: each one; else also each one of a project that a step failed for). How many it asked for."""
        missed = self._missed
        places = await self._places.projects()
        chosen = await self._places.chosen_branches()
        kept: list[LandingBranch] = []
        for record in await self._records.all():
            repository, _ = places.get(record.project_id, (None, None))
            if repository is None or repository.lower() != record.repository.lower():
                await self._records.delete(record)
            else:
                kept.append(record)
        for project_id, (repository, default) in sorted(places.items()):
            if repository is None:
                continue
            branches = [default, *chosen.get(project_id, ())]
            kept = await self._with(kept, project_id, repository, branches)
        # Each one has its record now: a retry finds it, whatever the forge says. What was missed is known again only
        # with the forge's answers.
        self._followed_at = self._clock()
        asked, self._missed = await self._protect_all(kept, {None} if again else missed)
        return asked

    async def _chosen(self, project_id: int, branch: str) -> None:
        async with self._lock:
            repository, _ = (await self._places.projects()).get(
                project_id, (None, None)
            )
            if repository is None:
                return
            records = await self._records.of_project(project_id)
            _, failed = await self._protect_all(
                await self._with(records, project_id, repository, [branch])
            )
            self._missed = self._missed | failed

    async def _with(
        self,
        records: list[LandingBranch],
        project_id: int,
        repository: str,
        chosen: Iterable[str | None],
    ) -> list[LandingBranch]:
        """`records` with a stored one for each branch of `chosen`."""
        known = {r.chosen for r in records if r.project_id == project_id}
        for branch in dict.fromkeys(chosen):
            if branch not in known:
                record = LandingBranch(project_id, repository, branch, branch=branch)
                records = [*records, await self._records.save(record)]
        return records

    async def _protect_all(
        self,
        records: Iterable[LandingBranch],
        again: AbstractSet[int | None] = frozenset(),
    ) -> tuple[int, set[int | None]]:
        """Asks the forge for each one that is due, or whose project is in `again` (None: every one). How many it asked
        for, and the projects of those whose answer is not stored."""
        asked = 0
        failed: set[int | None] = set()
        for record in records:
            if again & {record.project_id, None} or self._due(record):
                asked += 1
                try:
                    await self._protect(record)
                except LandingBranchChanged:
                    failed.add(record.project_id)
                    log.info(
                        "the landing branch %s of project %s changed: the next sweep reads it again",
                        record.chosen,
                        record.project_id,
                    )
                except Exception:
                    # Its answer is not stored: the record says nothing of it.
                    failed.add(record.project_id)
                    log.exception(
                        "the protection of %s of project %s was not recorded: the next sweep tries again",
                        record.chosen,
                        record.project_id,
                    )
        return asked, failed

    def _due(self, record: LandingBranch) -> bool:
        return (
            bool(record.error)
            or record.protected_at is None
            or record.checked_at is None
            or self._clock() - record.checked_at >= self._check_every
        )

    async def _protect(self, record: LandingBranch) -> None:
        """Asks the forge, then stores what it said. The name of the default branch is stored first: from then on a
        write there needs the right to merge. A branch that is not there and that nothing names any more loses its
        record."""
        where = record.chosen or "the default branch"
        try:
            name = record.chosen or await self._forge.default_branch(record.repository)
            if name != record.branch:
                record = await self._records.save(
                    dataclasses.replace(record, branch=name)
                )
            where = name
            await self._forge.protect(record.repository, name)
            error = ""
        except BranchNotThere:
            if not await self._named(record):
                await self._records.delete(record)
                return
            error = NOT_THERE.format(branch=where, repository=record.repository)
        except ProtectionFailed as failed:
            error = self._failed(where, record, str(failed))
        except LandingBranchChanged:
            raise
        except Exception:
            log.exception("the protection of %s in %s", where, record.repository)
            error = self._failed(where, record)
        now = self._clock()
        if error:
            log.warning("%s", error)
        await self._records.save(
            dataclasses.replace(
                record,
                protected_at=record.protected_at if error else now,
                checked_at=now,
                error=error,
            )
        )

    async def _named(self, record: LandingBranch) -> bool:
        """Whether its project, or an open task of it, names the branch now."""
        _, default = (await self._places.projects()).get(
            record.project_id, (None, None)
        )
        chosen = await self._places.chosen_branches()
        return record.chosen in (default, *chosen.get(record.project_id, ()))

    @staticmethod
    def _failed(where: str, record: LandingBranch, why: str = "") -> str:
        return FAILED.format(
            branch=where, repository=record.repository, why=why or UNKNOWN
        )

    # Background

    def _spawn(
        self, work: Coroutine[Any, Any, object], project_id: int | None = None
    ) -> None:
        """`work` in the background; `project_id`: the project it is about, None for all."""
        task = asyncio.create_task(self._quietly(work, project_id))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _quietly(
        self, work: Coroutine[Any, Any, object], project_id: int | None
    ) -> None:
        try:
            await work
        except Exception:
            self._missed.add(project_id)
            log.exception(
                "the landing branches were not followed: the next sweep tries again"
            )
