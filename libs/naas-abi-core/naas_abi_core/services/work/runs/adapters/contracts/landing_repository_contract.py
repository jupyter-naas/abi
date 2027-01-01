"""Generic tests every LandingRepository adapter must pass. Subclass and provide a `repository` fixture."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.runs.domain.models import (
    NO_REPOSITORY,
    LandingChanged,
    LandingStatus,
    TaskLanding,
)

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)

LANDED = TaskLanding(
    task_id=12,
    project_id=1,
    status=LandingStatus.LANDED,
    branch="work/12-fix-login",
    started_at=T0,
    base="main",
    commit="1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d",
    pushed_to="origin/main",
    ended_at=T0 + timedelta(seconds=8),
    onto="0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c",
)


class LandingRepositoryContract:
    async def test_landings_keep_every_field(self, repository):
        conflict = TaskLanding(
            7,
            1,
            LandingStatus.CONFLICT,
            "work/7-x",
            T0,
            conflicts=("app.py", "src/login.py"),
        )

        nothing = TaskLanding(
            8, 1, LandingStatus.LANDED, "work/8-x", T0, ended_at=T0, nothing=NO_REPOSITORY
        )  # fmt: skip
        # "": its branch was not on the forge when it was approved, which is not "never read" (None).
        kept = TaskLanding(9, 2, LandingStatus.FAILED, "work/9-x", T0, approved="")
        approved = dataclasses.replace(kept, task_id=10, approved="a" * 40)

        await repository.save(LANDED)
        await repository.save(conflict)
        await repository.save(nothing)
        await repository.save(kept)
        await repository.save(approved)

        assert (await repository.get(9)).approved == ""
        assert (await repository.get(10)).approved == "a" * 40
        assert (await repository.get(12), await repository.get(7)) == (LANDED, conflict)
        assert await repository.get(8) == nothing
        assert await repository.get(99) is None
        assert await repository.of_project(1) == [conflict, nothing, LANDED]

    async def test_a_failure_says_whether_git_refused_it(self, repository):
        refused = TaskLanding(
            12,
            1,
            LandingStatus.FAILED,
            "work/12-fix-login",
            T0,
            "main",
            error="push rejected",
            git_refused=True,
        )
        offline = TaskLanding(
            7,
            1,
            LandingStatus.FAILED,
            "work/7-x",
            T0,
            error="The repository did not answer.",
            ended_at=T0,
        )

        await repository.save(refused)
        await repository.save(offline)

        assert (await repository.get(12), await repository.get(7)) == (refused, offline)
        assert (await repository.get(7)).git_refused is False

    async def test_work_that_did_not_land_is_kept_or_discarded(self, repository):
        kept = TaskLanding(
            12,
            1,
            LandingStatus.NOT_LANDED,
            "work/12-fix-login",
            T0,
            "release",
            ended_at=T0,
        )
        discarding = dataclasses.replace(
            kept, task_id=7, status=LandingStatus.DISCARDING, ended_at=None
        )
        discarded = dataclasses.replace(kept, task_id=8, status=LandingStatus.DISCARDED)

        for landing in (kept, discarding, discarded):
            await repository.save(landing)

        assert [await repository.get(task_id) for task_id in (12, 7, 8)] == [
            kept,
            discarding,
            discarded,
        ]

    async def test_a_task_keeps_its_latest_landing(self, repository):
        failed = await repository.save(
            TaskLanding(
                12,
                1,
                LandingStatus.FAILED,
                "work/12-fix-login",
                T0,
                error="push rejected",
            )
        )

        await repository.save(dataclasses.replace(LANDED, version=failed.version))

        assert await repository.of_project(1) == [LANDED]

    async def test_a_save_gives_the_landing_at_its_new_version(self, repository):
        saved = await repository.save(LANDED)
        again = await repository.save(dataclasses.replace(saved, waiting="w"))

        assert saved.version >= 1 and again.version > saved.version
        assert (await repository.get(12)).version == again.version

    async def test_a_landing_saved_since_it_was_read_is_not_overwritten(
        self, repository
    ):
        """Two writers read the same version: the second save is refused, and so is a create over one there."""
        read = await repository.save(LANDED)
        await repository.save(dataclasses.replace(read, error="first"))

        with pytest.raises(LandingChanged):
            await repository.save(dataclasses.replace(read, error="second"))
        with pytest.raises(LandingChanged):
            await repository.save(dataclasses.replace(LANDED, error="new"))
        assert (await repository.get(12)).error == "first"

    async def test_landings_are_read_by_project(self, repository):
        other = dataclasses.replace(LANDED, task_id=30, project_id=2)
        await repository.save(LANDED)
        await repository.save(other)

        assert (await repository.of_project(1), await repository.of_project(2)) == (
            [LANDED],
            [other],
        )
        assert await repository.of_project(3) == []

    async def test_landings_can_be_forgotten(self, repository):
        await repository.save(LANDED)
        await repository.save(dataclasses.replace(LANDED, task_id=7))

        await repository.delete(12)
        await repository.delete(12)

        assert [landing.task_id for landing in await repository.of_project(1)] == [7]

    async def test_a_new_branch_s_landing_keeps_its_pull_request_link_and_what_became_of_the_branch(
        self, repository
    ):
        """Pushed with an upstream, or kept with the reason."""
        pushed = dataclasses.replace(
            LANDED,
            base="12-fix-login",
            pushed_to="origin/12-fix-login",
            pull_request="https://github.com/acme/web/pull/new/12-fix-login",
        )
        unpushed = dataclasses.replace(
            LANDED,
            task_id=7,
            base="7-docs",
            pushed_to=None,
            branch_note="The project has no remote to push 7-docs to: it stays in the repository.",
        )
        kept = TaskLanding(
            8,
            1,
            LandingStatus.DISCARDED,
            "work/8-x",
            T0,
            "8-x",
            ended_at=T0,
            branch_note="8-x has commits main doesn't have: it is kept.",
        )

        for landing in (pushed, unpushed, kept):
            await repository.save(landing)

        assert [await repository.get(task_id) for task_id in (12, 7, 8)] == [
            pushed,
            unpushed,
            kept,
        ]
        assert (await repository.get(12)).branch_note is None

    async def test_a_landing_through_a_pull_request_keeps_its_number_and_what_it_waits_for(
        self, repository
    ):
        """Waiting for checks is on the landing, and a restart finds it."""
        waiting = TaskLanding(
            12, 1, LandingStatus.LANDING, "work/12-fix-login", T0, "main",
            pull_request="https://github.com/acme/web/pull/41", pull_number=41, waiting="Waiting for checks on PR 41",
        )  # fmt: skip
        saved = await repository.save(waiting)
        assert await repository.get(12) == waiting
        merged = dataclasses.replace(
            saved,
            status=LandingStatus.LANDED,
            waiting=None,
            ended_at=T0,
            commit="c0ffee",
        )
        await repository.save(merged)
        assert await repository.get(12) == merged
        assert (await repository.get(12)).waiting is None
