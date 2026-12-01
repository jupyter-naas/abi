"""Generic tests every LandingRepository adapter must pass. Subclass and provide a `repository` fixture."""

import dataclasses
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.runs.domain.models import LandingStatus, TaskLanding

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)

LANDED = TaskLanding(
    task_id=12,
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
            LandingStatus.CONFLICT,
            "work/7-x",
            T0,
            conflicts=("app.py", "src/login.py"),
        )

        await repository.save(LANDED)
        await repository.save(conflict)

        assert (await repository.get(12), await repository.get(7)) == (LANDED, conflict)
        assert await repository.get(99) is None
        assert sorted(await repository.all(), key=lambda landing: landing.task_id) == [
            conflict,
            LANDED,
        ]

    async def test_a_failure_says_whether_git_refused_it(self, repository):
        refused = TaskLanding(
            12,
            LandingStatus.FAILED,
            "work/12-fix-login",
            T0,
            "main",
            error="push rejected",
            git_refused=True,
        )
        offline = TaskLanding(
            7,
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

    async def test_work_that_did_not_land_keeps_its_worktree(self, repository):
        kept = TaskLanding(
            12,
            LandingStatus.NOT_LANDED,
            "work/12-fix-login",
            T0,
            "release",
            ended_at=T0,
            worktree="/sandbox/web",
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
        await repository.save(
            TaskLanding(
                12, LandingStatus.FAILED, "work/12-fix-login", T0, error="push rejected"
            )
        )

        await repository.save(LANDED)

        assert await repository.all() == [LANDED]

    async def test_landings_can_be_forgotten(self, repository):
        await repository.save(LANDED)
        await repository.save(dataclasses.replace(LANDED, task_id=7))

        await repository.delete(12)
        await repository.delete(12)

        assert [landing.task_id for landing in await repository.all()] == [7]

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
            12, LandingStatus.LANDING, "work/12-fix-login", T0, "main",
            pull_request="https://github.com/acme/web/pull/41", pull_number=41, waiting="Waiting for checks on PR 41",
        )  # fmt: skip
        merged = dataclasses.replace(
            waiting,
            status=LandingStatus.LANDED,
            waiting=None,
            ended_at=T0,
            commit="c0ffee",
        )

        await repository.save(waiting)
        assert await repository.get(12) == waiting
        await repository.save(merged)
        assert await repository.get(12) == merged
        assert (await repository.get(12)).waiting is None
