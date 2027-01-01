"""Generic tests every Forges adapter must pass. Subclass and provide a `forges` fixture, a `repo` fixture (the
`ForgeInfo` of a repository whose `main` and `release` branches exist) and a `world` fixture implementing
`ForgesWorld` for that repository. No token goes with any call: the adapter acts as the caller."""

from typing import Protocol

import pytest

from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    ForgeInfo,
    ProjectInfo,
    PullCheck,
    PullChecksFailed,
    PullConflict,
    PullFailed,
    PullGone,
    PullHeadChanged,
    PullState,
    PullUnreachable,
)

BRANCH = "work/12-fix-login"


class ForgesWorld(Protocol):
    def push(self, branch: str) -> str:
        """The agent pushed a new commit on `branch` (cut from `main` the first time): its head commit."""

    def set_checks(self, number: int, checks: list[PullCheck]) -> None: ...

    def unreachable(self) -> None:
        """The forge, and what reaches it, stop answering."""

    def change_by_hand(self, number: int, state: PullState) -> None: ...

    def change_base_by_hand(self, number: int, base: str) -> None:
        """Someone changed the branch it merges into on the forge."""

    def set_conflicting(self, number: int) -> None: ...

    def refuse_merges(self, reason: str | None) -> None: ...

    def pinned(self, number: int) -> str | None:
        """The head commit the merge was pinned to; None when it did not merge."""

    def comments(self, number: int) -> list[str]: ...


def _project(forge: ForgeInfo | None) -> ProjectInfo:
    return ProjectInfo(1, "web", "acme", (), workspace_id="acme", forge=forge)


class ForgesContract:
    async def test_a_pull_request_opens_for_a_pushed_branch_and_reads_back_with_its_checks(
        self, forges, world, repo
    ):
        head = world.push(BRANCH)

        opened = await forges.open_or_update(
            repo, BRANCH, "main", "Fix login", "Fixes it.\n\nTask #12"
        )
        world.set_checks(
            opened.number,
            [
                PullCheck("test", CheckState.FAILING),
                PullCheck("build", CheckState.PASSING),
                PullCheck("lint", CheckState.PENDING),
                PullCheck("docs", CheckState.SKIPPED),
            ],
        )
        read = await forges.pull_request(repo, opened.number)

        assert (opened.state, opened.head, opened.base, opened.head_commit) == (
            PullState.OPEN,
            BRANCH,
            "main",
            head,
        )
        assert opened.url.endswith(f"/{opened.number}")
        assert read.number == opened.number
        assert read.checks == (
            PullCheck("test", CheckState.FAILING),
            PullCheck("build", CheckState.PASSING),
            PullCheck("lint", CheckState.PENDING),
            PullCheck("docs", CheckState.SKIPPED),
        )

    async def test_a_second_call_for_the_same_branch_updates_the_same_pull_request(
        self, forges, world, repo
    ):
        world.push(BRANCH)

        first = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        second = await forges.open_or_update(repo, BRANCH, "main", "Fix login!", "two")

        assert second.number == first.number

    async def test_a_pull_request_closed_by_hand_is_read_as_closed_and_the_next_call_opens_a_new_one(
        self, forges, world, repo
    ):
        world.push(BRANCH)
        first = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        world.change_by_hand(first.number, PullState.CLOSED)

        assert (await forges.pull_request(repo, first.number)).state is PullState.CLOSED
        assert (
            await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        ).number != first.number

    async def test_a_branch_that_is_not_pushed_is_the_forge_s_refusal(
        self, forges, world, repo
    ):
        with pytest.raises(PullFailed, match="push it first"):
            await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")

    async def test_an_unknown_pull_request_is_gone(self, forges, world, repo):
        with pytest.raises(PullGone):
            await forges.pull_request(repo, 99)

    async def test_a_forge_that_does_not_answer_is_unreachable(
        self, forges, world, repo
    ):
        world.unreachable()

        with pytest.raises(PullUnreachable):
            await forges.pull_request(repo, 1)
        with pytest.raises(PullUnreachable):
            await forges.open_or_update(repo, BRANCH, "main", "x", "y")

    async def test_a_project_s_repository_is_its_forge_or_its_absence_explained(
        self, forges, world, repo
    ):
        assert (await forges.detect(_project(repo))).forge == repo

        found = await forges.detect(_project(None))
        assert found.forge is None and "no repository" in (found.reason or "")

    async def test_a_merge_is_pinned_to_the_head_commit_and_reads_back_as_merged(
        self, forges, world, repo
    ):
        head = world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")

        await forges.merge(repo, opened.number, head, "main")

        assert world.pinned(opened.number) == head
        assert (
            await forges.pull_request(repo, opened.number)
        ).state is PullState.MERGED

    async def test_checks_still_running_do_not_stop_a_merge(self, forges, world, repo):
        head = world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        world.set_checks(opened.number, [PullCheck("test", CheckState.PENDING)])

        await forges.merge(repo, opened.number, head, "main")

        assert world.pinned(opened.number) == head

    async def test_failing_checks_are_a_refusal_that_names_them(
        self, forges, world, repo
    ):
        head = world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        world.set_checks(
            opened.number,
            [
                PullCheck("lint", CheckState.PASSING),
                PullCheck("e2e", CheckState.FAILING),
            ],
        )

        with pytest.raises(PullChecksFailed, match="e2e"):
            await forges.merge(repo, opened.number, head, "main")

        assert world.pinned(opened.number) is None

    async def test_a_conflict_is_a_refusal_of_its_own(self, forges, world, repo):
        head = world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        world.set_conflicting(opened.number)

        with pytest.raises(PullConflict):
            await forges.merge(repo, opened.number, head, "main")

        assert world.pinned(opened.number) is None

    async def test_a_head_that_moved_merges_nothing(self, forges, world, repo):
        head = world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        world.push(BRANCH)

        with pytest.raises(PullHeadChanged, match="head"):
            await forges.merge(repo, opened.number, head, "main")

        assert world.pinned(opened.number) is None
        assert (await forges.pull_request(repo, opened.number)).state is PullState.OPEN

    async def test_a_pull_request_into_another_branch_merges_nothing(
        self, forges, world, repo
    ):
        """Who can write can change where a pull request goes after the approval."""
        head = world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")

        with pytest.raises(PullFailed, match="goes into main, not release"):
            await forges.merge(repo, opened.number, head, "release")

        assert world.pinned(opened.number) is None
        assert (await forges.pull_request(repo, opened.number)).state is PullState.OPEN

    async def test_a_pull_request_closed_by_hand_is_gone_for_a_merge(
        self, forges, world, repo
    ):
        head = world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        world.change_by_hand(opened.number, PullState.CLOSED)

        with pytest.raises(PullGone):
            await forges.merge(repo, opened.number, head, "main")

    async def test_the_forge_s_own_refusal_comes_back_with_its_reason(
        self, forges, world, repo
    ):
        head = world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        world.refuse_merges("2 approving reviews are required")

        with pytest.raises(
            PullFailed, match="2 approving reviews are required"
        ) as refused:
            await forges.merge(repo, opened.number, head, "main")

        assert not isinstance(
            refused.value, (PullConflict, PullChecksFailed, PullGone, PullHeadChanged)
        )

    async def test_a_pull_request_is_closed_with_a_comment_and_closing_twice_is_fine(
        self, forges, world, repo
    ):
        world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")

        await forges.close(repo, opened.number, "The task was discarded.")
        await forges.close(repo, opened.number, None)

        assert (
            await forges.pull_request(repo, opened.number)
        ).state is PullState.CLOSED
        assert world.comments(opened.number) == ["The task was discarded."]

    async def test_a_forge_that_does_not_answer_cannot_merge_close_or_reopen(
        self, forges, world, repo
    ):
        world.unreachable()

        with pytest.raises(PullUnreachable):
            await forges.merge(repo, 1, "c" * 40, "main")
        with pytest.raises(PullUnreachable):
            await forges.close(repo, 1, None)
        with pytest.raises(PullUnreachable):
            await forges.reopen(repo, 1)
        with pytest.raises(PullUnreachable):
            await forges.set_base(repo, 1, "main")

    async def test_a_pull_request_closed_by_hand_is_reopened_as_the_same_one(
        self, forges, world, repo
    ):
        head = world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        world.change_by_hand(opened.number, PullState.CLOSED)

        await forges.reopen(repo, opened.number)

        read = await forges.pull_request(repo, opened.number)
        assert (read.number, read.state, read.head_commit) == (
            opened.number,
            PullState.OPEN,
            head,
        )

    async def test_a_merged_pull_request_is_not_reopened(self, forges, world, repo):
        world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        world.change_by_hand(opened.number, PullState.MERGED)

        with pytest.raises(PullFailed, match="merged") as refused:
            await forges.reopen(repo, opened.number)

        assert not isinstance(refused.value, PullGone)

    async def test_an_unknown_pull_request_is_gone_for_a_reopen(
        self, forges, world, repo
    ):
        with pytest.raises(PullGone):
            await forges.reopen(repo, 4242)

    async def test_the_base_of_an_open_pull_request_changes_on_the_same_one(
        self, forges, world, repo
    ):
        world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")

        await forges.set_base(repo, opened.number, "release")

        read = await forges.pull_request(repo, opened.number)
        assert (read.number, read.state, read.base) == (
            opened.number,
            PullState.OPEN,
            "release",
        )
        again = await forges.open_or_update(repo, BRANCH, "release", "Fix login", "two")
        assert again.number == opened.number

    async def test_a_base_changed_by_hand_reads_so(self, forges, world, repo):
        world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        world.change_base_by_hand(opened.number, "release")

        assert (await forges.pull_request(repo, opened.number)).base == "release"

    async def test_a_merged_pull_request_keeps_its_base(self, forges, world, repo):
        world.push(BRANCH)
        opened = await forges.open_or_update(repo, BRANCH, "main", "Fix login", "one")
        world.change_by_hand(opened.number, PullState.MERGED)

        with pytest.raises(PullFailed, match="base can't be changed") as refused:
            await forges.set_base(repo, opened.number, "release")

        assert not isinstance(refused.value, PullGone)

    async def test_an_unknown_pull_request_is_gone_for_a_base_change(
        self, forges, world, repo
    ):
        with pytest.raises(PullGone):
            await forges.set_base(repo, 4242, "release")
