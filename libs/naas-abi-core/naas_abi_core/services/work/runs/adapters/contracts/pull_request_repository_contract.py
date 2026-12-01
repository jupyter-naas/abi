"""Generic tests every PullRequestRepository adapter must pass. Subclass and provide a `repository` fixture."""

import dataclasses
from datetime import UTC, datetime

from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    ForgeInfo,
    PullCheck,
    PullRequestRecord,
    PullState,
)

T0 = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)
FORGE = ForgeInfo("gitea", "git.example.com:3000", "acme", "web", "http")

OPEN = PullRequestRecord(
    task_id=233,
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
)
NONE = PullRequestRecord(
    12, reason="Subtasks land on their family branch: no pull request.", updated_at=T0
)


class PullRequestRepositoryContract:
    async def test_a_record_keeps_every_field(self, repository):
        await repository.save(OPEN)
        await repository.save(NONE)

        assert (await repository.get(233), await repository.get(12)) == (OPEN, NONE)
        assert await repository.get(99) is None
        assert await repository.all() == [NONE, OPEN]

    async def test_unknown_mergeable_and_a_failure_are_told_from_false_and_a_reason(
        self, repository
    ):
        unknown = dataclasses.replace(OPEN, mergeable=None)
        conflicting = dataclasses.replace(OPEN, task_id=2, mergeable=False)
        failed = dataclasses.replace(
            NONE,
            task_id=3,
            reason="The forge refused the token.",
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

    async def test_the_head_a_conflict_sent_the_task_back_for_is_kept_and_cleared(
        self, repository
    ):
        sent_back = dataclasses.replace(OPEN, mergeable=False, conflict_head="9" * 40)
        await repository.save(sent_back)
        assert await repository.get(233) == sent_back

        await repository.save(OPEN)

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
            held_reason="The forge refused the token.",
            held_failed=True,
        )
        unknown = dataclasses.replace(OPEN, task_id=2, opened_base=None)

        await repository.save(moved)
        await repository.save(unknown)

        assert (await repository.get(233), await repository.get(2)) == (moved, unknown)

    async def test_a_task_keeps_its_latest_record(self, repository):
        await repository.save(NONE)
        merged = dataclasses.replace(
            NONE, number=7, url="u", state=PullState.MERGED, reason=None
        )

        await repository.save(merged)

        assert await repository.all() == [merged]

    async def test_the_open_ones_are_those_with_an_open_pull_request(self, repository):
        closed = dataclasses.replace(OPEN, task_id=2, state=PullState.CLOSED)
        merged = dataclasses.replace(OPEN, task_id=3, state=PullState.MERGED)
        await repository.save(OPEN)
        await repository.save(NONE)
        await repository.save(closed)
        await repository.save(merged)

        assert await repository.open_pulls() == [OPEN]

    async def test_a_record_is_deleted_with_its_task_and_deleting_twice_is_fine(
        self, repository
    ):
        await repository.save(OPEN)

        await repository.delete(233)
        await repository.delete(233)

        assert (await repository.get(233), await repository.all()) == (None, [])
