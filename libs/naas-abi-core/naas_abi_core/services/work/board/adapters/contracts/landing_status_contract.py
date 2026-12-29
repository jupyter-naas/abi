"""Generic tests every LandingStatus adapter must pass. Subclass and provide a `harness` fixture implementing
`LandingStatusHarness`."""

import dataclasses
from datetime import UTC, datetime, timedelta
from typing import Protocol

from naas_abi_core.services.work.board.domain.models import PullWork, Task, TaskWork
from naas_abi_core.services.work.board.ports import LandingStatus

T0 = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)
ONTO, COMMIT = (
    "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c",
    "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d",
)


def in_done(*tasks: Task) -> dict[int, str | None]:
    """Each task on a workflow that lands in Done, as Standard does."""
    return {t.id: "done" for t in tasks}


def task(task_id: int, stage: str) -> Task:
    return Task(
        task_id,
        1,
        f"t{task_id}",
        "",
        (),
        stage,
        1.0,
        (),
        T0,
        T0,
        stage_since=T0 + timedelta(hours=1),
    )


class LandingStatusHarness(Protocol):
    status: LandingStatus

    async def started(self, task_id: int) -> None:
        """A session that worked outside any checkout: scoping, say."""

    async def built(self, task_id: int, branch: str, base: str = "main") -> None:
        """A build in a checkout of its own, on `branch`, cut from `base`."""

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
        """Its latest landing: landing, landed, failed or conflict; where it was pushed, and for a new branch, its
        pull request link or what became of it; landing through its pull request, its number,
        what it waits for and why it failed; why it landed with nothing on a branch."""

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
        """Its pull request: the number, link and state, each check's name and state; or why it has none."""


class LandingStatusContract:
    async def test_a_task_s_pull_request_and_its_checks_are_part_of_its_work(
        self, harness: LandingStatusHarness
    ):
        await harness.pulled(
            1,
            41,
            "https://github.com/acme/web/pull/41",
            "open",
            (("test", "failing"), ("build", "passing")),
        )
        await harness.pulled(
            2, reason="Subtasks land on their family branch: no pull request."
        )
        await harness.pulled(
            3, reason="gh isn't logged in on this sandbox.", failed=True
        )

        work = await harness.status.of(
            tasks := [task(1, "qa"), task(2, "qa"), task(3, "qa"), task(4, "qa")],
            in_done(*tasks),
        )

        assert work[1].pull == PullWork(
            41,
            "https://github.com/acme/web/pull/41",
            "open",
            (("test", "failing"), ("build", "passing")),
        )
        assert work[2].pull == PullWork(
            reason="Subtasks land on their family branch: no pull request."
        )
        assert work[3].pull == PullWork(
            reason="gh isn't logged in on this sandbox.", failed=True
        )
        assert work[4].pull is None

    async def test_a_landing_says_where_it_was_pushed_and_a_new_branch_s_pull_request(
        self, harness: LandingStatusHarness
    ):
        link = "https://github.com/acme/web/pull/new/1-a"
        await harness.built(1, "work/1-a", "1-a")
        await harness.landing(
            1, "landed", ONTO, COMMIT, T0, pushed_to="origin/1-a", pull_request=link
        )
        await harness.built(2, "work/2-b", "2-b")
        await harness.landing(
            2,
            "landed",
            ONTO,
            COMMIT,
            T0,
            branch_note="The project has no remote to push 2-b to: it stays on the sandbox.",
        )

        work = await harness.status.of(
            tasks := [task(1, "done"), task(2, "done")], in_done(*tasks)
        )

        assert (work[1].pushed_to, work[1].pull_request, work[1].branch_note) == (
            "origin/1-a",
            link,
            None,
        )
        assert (work[2].pushed_to, work[2].pull_request, work[2].branch_note) == (
            None,
            None,
            "The project has no remote to push 2-b to: it stays on the sandbox.",
        )

    async def test_a_landing_through_a_pull_request_says_what_it_waits_for_and_why_it_failed(
        self, harness: LandingStatusHarness
    ):
        url = "https://github.com/acme/web/pull/41"
        await harness.built(1, "work/1-a")
        await harness.landing(
            1,
            "landing",
            pull_request=url,
            pull_number=41,
            waiting="Waiting for checks on PR #41",
        )
        await harness.built(2, "work/2-b")
        await harness.landing(
            2,
            "failed",
            pull_request=url,
            pull_number=41,
            error="Checks failed on PR #41: test.",
        )

        work = await harness.status.of(
            tasks := [task(1, "done"), task(2, "done")], in_done(*tasks)
        )

        assert (work[1].pull_number, work[1].waiting, work[1].landing_error) == (
            41,
            "Waiting for checks on PR #41",
            None,
        )
        assert (work[2].pull_number, work[2].waiting, work[2].landing_error) == (
            41,
            None,
            "Checks failed on PR #41: test.",
        )

    async def test_a_task_with_no_record_has_no_work(
        self, harness: LandingStatusHarness
    ):
        assert await harness.status.of(
            tasks := [task(1, "ready")], in_done(*tasks)
        ) == {1: TaskWork()}

    async def test_a_build_names_its_branch_and_base_and_sessions_are_counted(
        self, harness: LandingStatusHarness
    ):
        await harness.started(1)
        await harness.built(1, "work/1-a", "develop")

        assert await harness.status.of(
            tasks := [task(1, "review")], in_done(*tasks)
        ) == {1: TaskWork("work/1-a", "develop", sessions=2)}

    async def test_a_task_in_done_whose_branch_landed_has_landed_with_its_range(
        self, harness: LandingStatusHarness
    ):
        await harness.built(1, "work/1-a")
        at = T0 + timedelta(hours=2)
        await harness.landing(1, "landed", ONTO, COMMIT, at)

        assert await harness.status.of(tasks := [task(1, "done")], in_done(*tasks)) == {
            1: TaskWork(
                "work/1-a",
                "main",
                "landed",
                ONTO,
                COMMIT,
                landed=True,
                landed_at=at,
                sessions=1,
            )
        }

    async def test_a_landing_that_has_not_landed_yet_or_failed_has_not(
        self, harness: LandingStatusHarness
    ):
        for task_id, status in ((1, "landing"), (2, "failed")):
            await harness.built(task_id, f"work/{task_id}-a")
            await harness.landing(task_id, status)
        await harness.built(3, "work/3-a")  # just entered Done: no landing yet

        work = await harness.status.of(
            tasks := [task(1, "done"), task(2, "done"), task(3, "done")],
            in_done(*tasks),
        )

        assert [(w.landing, w.landed) for w in work.values()] == [
            ("landing", False),
            ("failed", False),
            (None, False),
        ]

    async def test_a_task_that_left_done_has_not_landed_but_keeps_its_range(
        self, harness: LandingStatusHarness
    ):
        await harness.built(1, "work/1-a")
        await harness.landing(1, "landed", ONTO, COMMIT, T0)

        [work] = (
            await harness.status.of(tasks := [task(1, "review")], in_done(*tasks))
        ).values()

        assert (work.landed, work.landing, work.onto, work.commit) == (
            False,
            "landed",
            ONTO,
            COMMIT,
        )

    async def test_a_task_that_finished_with_no_repository_says_why_nothing_landed(
        self, harness: LandingStatusHarness
    ):
        await harness.built(1, "work/1-a")
        await harness.landing(1, "landed", at=T0, nothing="no_repository")
        await harness.built(2, "work/2-a")
        await harness.landing(2, "landed", ONTO, COMMIT, T0)

        work = await harness.status.of(
            tasks := [task(1, "done"), task(2, "done")], in_done(*tasks)
        )

        assert [(w.landed, w.nothing) for w in work.values()] == [
            (True, "no_repository"),
            (True, None),
        ]

    async def test_a_task_in_done_with_nothing_to_land_has_landed_when_it_entered_done(
        self, harness: LandingStatusHarness
    ):
        await harness.started(1)

        [work] = (
            await harness.status.of(tasks := [task(1, "done")], in_done(*tasks))
        ).values()

        assert (work.landed, work.landed_at, work.branch) == (
            True,
            T0 + timedelta(hours=1),
            None,
        )

    async def test_a_task_lands_in_its_own_workflow_s_landing_column(
        self, harness: LandingStatusHarness
    ):
        for task_id in (1, 2):
            await harness.built(task_id, f"work/{task_id}-a")
            await harness.landing(task_id, "landed", ONTO, COMMIT, T0)
        await harness.started(3)

        work = await harness.status.of(
            [task(1, "ship"), task(2, "done"), task(3, "done")],
            {1: "ship", 2: "ship", 3: None},
        )

        assert [w.landed for w in work.values()] == [
            True,
            False,
            False,
        ]  # 2 isn't in Ship; 3's workflow never lands

    async def test_a_parent_s_work_is_its_family_branch_until_it_has_landed(
        self, harness: LandingStatusHarness
    ):
        """Its subtasks landed there, and it lands the whole job, with or without a build of its own."""
        await harness.started(1)
        parent = dataclasses.replace(
            task(1, "done"), family_branch="work/1-big-job", base="main"
        )

        [work] = (await harness.status.of([parent], in_done(parent))).values()

        assert (work.branch, work.base, work.landed) == (
            "work/1-big-job",
            "main",
            False,
        )
