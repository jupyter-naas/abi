"""Generic tests every PullRequestRepository adapter must pass. Subclass and provide a `repository` fixture."""

import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    ForgeInfo,
    PullCheck,
    PullRequestChanged,
    PullRequestRecord,
    PullState,
)

T0 = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)
FORGE = ForgeInfo("gitea:acme/web")

OPEN = PullRequestRecord(
    task_id=233,
    project_id=1,
    number=41,
    url="http://git.example.com:3000/acme/web/pulls/41",
    state=PullState.OPEN,
    head="work/233-pull-requests-at-qa",
    base="main",
    head_commit="1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d",
    mergeable=True,
    checks=(
        PullCheck("test", CheckState.FAILING, "https://ci.example.com/jobs/1"),
        PullCheck("build", CheckState.PASSING, None),
        PullCheck("lint", CheckState.PENDING, "https://ci.example.com/jobs/3"),
        PullCheck("docs", CheckState.SKIPPED),
    ),
    pushed="1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d",
    pushed_head="work/233-pull-requests-at-qa",
    forge=FORGE,
    read_at=T0,
    updated_at=T0,
    opened_base="main",
    review_entered=True,
    reviewed="1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d",
    reviewed_from="1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d",
)
NONE = PullRequestRecord(
    12,
    1,
    reason="Subtasks land on their family branch: no pull request.",
    updated_at=T0,
)


class PullRequestRepositoryContract:
    async def test_a_record_keeps_every_field(self, repository):
        await repository.save(OPEN)
        await repository.save(NONE)

        assert (await repository.get(233), await repository.get(12)) == (OPEN, NONE)
        assert await repository.get(99) is None
        assert await repository.of_project(1) == [NONE, OPEN]

    async def test_unknown_mergeable_and_a_failure_are_told_from_false_and_a_reason(
        self, repository
    ):
        unknown = dataclasses.replace(OPEN, mergeable=None)
        conflicting = dataclasses.replace(OPEN, task_id=2, mergeable=False)
        failed = dataclasses.replace(
            NONE,
            task_id=3,
            reason="The forge refused it: no access.",
            failed=True,
            pushed="abc",
        )

        for record in (unknown, conflicting, failed):
            await repository.save(record)

        assert [await repository.get(task_id) for task_id in (233, 2, 3)] == [
            unknown,
            conflicting,
            failed,
        ]

    async def test_a_review_that_read_no_head_yet_is_told_from_no_review(
        self, repository
    ):
        pending = dataclasses.replace(NONE, review_entered=True, failed=True)

        await repository.save(pending)

        read = await repository.get(12)
        assert (read.review_entered, read.reviewed, read.reviewed_from) == (
            True,
            None,
            None,
        )

    async def test_a_new_branch_s_reviewed_head_is_kept_apart_from_the_head_of_the_task_s_branch(
        self, repository
    ):
        new_branch = dataclasses.replace(
            OPEN,
            head="125-fix-login",
            pushed_head="125-fix-login",
            # The new branch's head, the task's branch merged into it; then the task's branch's head.
            reviewed="7" * 40,
            reviewed_from="8" * 40,
        )

        await repository.save(new_branch)

        assert await repository.get(233) == new_branch

    async def test_the_head_a_conflict_sent_the_task_back_for_is_kept_and_cleared(
        self, repository
    ):
        sent_back = await repository.save(
            dataclasses.replace(OPEN, mergeable=False, conflict_head="9" * 40)
        )
        assert await repository.get(233) == sent_back

        await repository.save(dataclasses.replace(OPEN, version=sent_back.version))

        assert (await repository.get(233)).conflict_head is None

    async def test_a_base_never_set_here_is_told_from_the_one_the_forge_shows(
        self, repository
    ):
        """`base` follows the forge, `opened_base` is the work service's; a record without one keeps none."""
        moved = dataclasses.replace(
            OPEN,
            base="release",
            opened_base="main",
            moved_on_forge=True,
            held_reason="The forge refused it: no access.",
            held_failed=True,
        )
        unknown = dataclasses.replace(OPEN, task_id=2, opened_base=None)

        await repository.save(moved)
        await repository.save(unknown)

        assert (await repository.get(233), await repository.get(2)) == (moved, unknown)

    async def test_a_task_keeps_its_latest_record(self, repository):
        none = await repository.save(NONE)
        merged = dataclasses.replace(
            none, number=7, url="u", state=PullState.MERGED, reason=None
        )

        await repository.save(merged)

        assert await repository.of_project(1) == [merged]

    async def test_a_record_saved_since_it_was_read_is_not_overwritten(
        self, repository
    ):
        read = await repository.save(OPEN)
        await repository.save(dataclasses.replace(read, reason="first"))

        with pytest.raises(PullRequestChanged):
            await repository.save(dataclasses.replace(read, reason="second"))
        with pytest.raises(PullRequestChanged):
            await repository.save(dataclasses.replace(OPEN, reason="new"))
        saved = await repository.get(233)
        assert saved.reason == "first" and saved.version > read.version

    async def test_the_open_ones_are_those_of_the_project_with_an_open_pull_request(
        self, repository
    ):
        closed = dataclasses.replace(OPEN, task_id=2, state=PullState.CLOSED)
        merged = dataclasses.replace(OPEN, task_id=3, state=PullState.MERGED)
        elsewhere = dataclasses.replace(OPEN, task_id=4, project_id=2)
        for record in (OPEN, NONE, closed, merged, elsewhere):
            await repository.save(record)

        assert await repository.open_of_project(1) == [OPEN]
        assert await repository.open_of_project(2) == [elsewhere]

    async def test_a_record_that_closes_leaves_the_open_ones(self, repository):
        read = await repository.save(OPEN)

        await repository.save(dataclasses.replace(read, state=PullState.CLOSED))

        assert await repository.open_of_project(1) == []

    async def test_records_are_read_by_project(self, repository):
        other = dataclasses.replace(NONE, task_id=30, project_id=2)
        await repository.save(NONE)
        await repository.save(other)

        assert (await repository.of_project(1), await repository.of_project(2)) == (
            [NONE],
            [other],
        )

    async def test_a_record_is_deleted_with_its_task_and_deleting_twice_is_fine(
        self, repository
    ):
        await repository.save(OPEN)

        await repository.delete(233)
        await repository.delete(233)

        assert (await repository.get(233), await repository.of_project(1)) == (None, [])
