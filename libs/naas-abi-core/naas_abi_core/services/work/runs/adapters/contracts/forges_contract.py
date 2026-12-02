"""Generic tests every Forges adapter must pass. Subclass and provide a `forges` fixture and a `world` fixture implementing
`ForgesWorld`: `GITHUB`'s repository on a forge, and the project's checkout `HERE`, whose remote the world sets."""

from typing import Protocol

import pytest

from naas_abi_core.services.work.runs.domain.models import (
    Checkout,
    CheckState,
    ForgeInfo,
    PullCheck,
    PullChecksFailed,
    PullConflict,
    PullFailed,
    PullGone,
    PullState,
    PullUnreachable,
)

GITHUB = ForgeInfo("github", "github.com", "acme", "web")
BRANCH = "work/12-fix-login"
HERE = Checkout(1)


class ForgesWorld(Protocol):
    tokens: list[str | None]  # the token of each forge call, in order

    def push(self, branch: str, commit: str) -> None: ...

    def set_checks(self, number: int, checks: list[PullCheck]) -> None: ...

    def log_out(self) -> None: ...

    def remote(self, url: str | None) -> None:
        """The project's checkout `HERE` has this remote (None: none)."""

    def unreachable(self) -> None:
        """The forge, and the sandbox that reaches it, stop answering."""

    def change_by_hand(self, number: int, state: PullState) -> None: ...

    def change_base_by_hand(self, number: int, base: str) -> None:
        """Someone changed the branch it merges into on the forge."""

    def set_conflicting(self, number: int) -> None: ...

    def refuse_merges(self, reason: str | None) -> None: ...

    def pinned(self, number: int) -> str | None:
        """The head commit the merge was pinned to; None when it did not merge."""

    def comments(self, number: int) -> list[str]: ...


class ForgesContract:
    async def test_a_pull_request_opens_for_a_pushed_branch_and_reads_back_with_its_checks(
        self, forges, world
    ):
        world.push(BRANCH, "c0ffee")

        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "Fixes it.\n\nTask #12", "ghp_tok"
        )
        world.set_checks(
            opened.number,
            [
                PullCheck("test", CheckState.FAILING, "http://ci/1"),
                PullCheck("build", CheckState.PASSING),
            ],
        )
        read = await forges.pull_request(GITHUB, opened.number, "ghp_tok")

        assert (opened.state, opened.head, opened.base, opened.head_commit) == (
            PullState.OPEN,
            BRANCH,
            "main",
            "c0ffee",
        )
        assert opened.url.endswith(f"/{opened.number}")
        assert read.number == opened.number
        assert read.checks == (
            PullCheck("test", CheckState.FAILING, "http://ci/1"),
            PullCheck("build", CheckState.PASSING),
        )
        assert world.tokens == ["ghp_tok", "ghp_tok"]

    async def test_a_second_call_for_the_same_branch_updates_the_same_pull_request(
        self, forges, world
    ):
        world.push(BRANCH, "c0ffee")

        first = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        second = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login!", "two", None
        )

        assert second.number == first.number
        assert world.tokens == [None, None]

    async def test_a_pull_request_closed_by_hand_is_read_as_closed_and_the_next_call_opens_a_new_one(
        self, forges, world
    ):
        world.push(BRANCH, "c0ffee")
        first = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        world.change_by_hand(first.number, PullState.CLOSED)

        assert (
            await forges.pull_request(GITHUB, first.number, None)
        ).state is PullState.CLOSED
        assert (
            await forges.open_or_update(
                GITHUB, BRANCH, "main", "Fix login", "one", None
            )
        ).number != first.number

    async def test_a_branch_that_is_not_pushed_is_the_forge_s_refusal(
        self, forges, world
    ):
        with pytest.raises(PullFailed, match="push it first"):
            await forges.open_or_update(
                GITHUB, BRANCH, "main", "Fix login", "one", None
            )

    async def test_no_login_and_no_token_is_a_refusal_that_says_so(self, forges, world):
        world.push(BRANCH, "c0ffee")
        world.log_out()

        with pytest.raises(PullFailed, match="No login"):
            await forges.open_or_update(
                GITHUB, BRANCH, "main", "Fix login", "one", None
            )
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", "ghp_tok"
        )
        assert opened.state is PullState.OPEN

    async def test_an_unknown_pull_request_is_gone(self, forges, world):
        with pytest.raises(PullGone):
            await forges.pull_request(GITHUB, 99, None)

    async def test_a_forge_that_does_not_answer_is_unreachable(self, forges, world):
        world.unreachable()

        with pytest.raises(PullUnreachable):
            await forges.pull_request(GITHUB, 1, None)
        with pytest.raises(PullUnreachable):
            await forges.open_or_update(GITHUB, BRANCH, "main", "x", "y", None)
        with pytest.raises(PullUnreachable):
            await forges.detect(HERE, None)

    async def test_a_checkout_s_forge_is_detected_or_its_absence_explained(
        self, forges, world
    ):
        world.remote("git@github.com:acme/web.git")
        assert (await forges.detect(HERE, None)).forge == GITHUB

        world.remote(None)
        found = await forges.detect(HERE, "main")
        assert found.forge is None and found.reason

    async def test_a_merge_is_pinned_to_the_head_commit_and_reads_back_as_merged(
        self, forges, world
    ):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )

        await forges.merge(GITHUB, opened.number, "c0ffee", "ghp_tok")

        assert world.pinned(opened.number) == "c0ffee"
        assert (
            await forges.pull_request(GITHUB, opened.number, None)
        ).state is PullState.MERGED
        assert world.tokens[-2:] == ["ghp_tok", None]

    async def test_checks_still_running_do_not_stop_a_merge(self, forges, world):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        world.set_checks(opened.number, [PullCheck("test", CheckState.PENDING)])

        await forges.merge(GITHUB, opened.number, "c0ffee", None)

        assert world.pinned(opened.number) == "c0ffee"

    async def test_failing_checks_are_a_refusal_that_names_them(self, forges, world):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        world.set_checks(
            opened.number,
            [
                PullCheck("lint", CheckState.PASSING),
                PullCheck("e2e", CheckState.FAILING),
            ],
        )

        with pytest.raises(PullChecksFailed, match="e2e"):
            await forges.merge(GITHUB, opened.number, "c0ffee", None)

        assert world.pinned(opened.number) is None

    async def test_a_conflict_is_a_refusal_of_its_own(self, forges, world):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        world.set_conflicting(opened.number)

        with pytest.raises(PullConflict):
            await forges.merge(GITHUB, opened.number, "c0ffee", None)

    async def test_a_head_that_moved_is_refused_with_the_commits(self, forges, world):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        world.push(BRANCH, "decade")

        with pytest.raises(PullFailed, match="head") as refused:
            await forges.merge(GITHUB, opened.number, "c0ffee", None)

        assert not isinstance(refused.value, (PullConflict, PullChecksFailed, PullGone))

    async def test_a_pull_request_closed_by_hand_is_gone_for_a_merge(
        self, forges, world
    ):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        world.change_by_hand(opened.number, PullState.CLOSED)

        with pytest.raises(PullGone):
            await forges.merge(GITHUB, opened.number, "c0ffee", None)

    async def test_the_forge_s_own_refusal_comes_back_with_its_reason(
        self, forges, world
    ):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        world.refuse_merges("2 approving reviews are required")

        with pytest.raises(
            PullFailed, match="2 approving reviews are required"
        ) as refused:
            await forges.merge(GITHUB, opened.number, "c0ffee", None)

        assert not isinstance(refused.value, (PullConflict, PullChecksFailed, PullGone))

    async def test_a_pull_request_is_closed_with_a_comment_and_closing_twice_is_fine(
        self, forges, world
    ):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )

        await forges.close(GITHUB, opened.number, "The task was discarded.", None)
        await forges.close(GITHUB, opened.number, None, None)

        assert (
            await forges.pull_request(GITHUB, opened.number, None)
        ).state is PullState.CLOSED
        assert world.comments(opened.number) == ["The task was discarded."]

    async def test_a_forge_that_does_not_answer_cannot_merge_close_or_reopen(
        self, forges, world
    ):
        world.unreachable()

        with pytest.raises(PullUnreachable):
            await forges.merge(GITHUB, 1, "c0ffee", None)
        with pytest.raises(PullUnreachable):
            await forges.close(GITHUB, 1, None, None)
        with pytest.raises(PullUnreachable):
            await forges.reopen(GITHUB, 1, None)
        with pytest.raises(PullUnreachable):
            await forges.set_base(GITHUB, 1, "main", None)

    async def test_a_pull_request_closed_by_hand_is_reopened_as_the_same_one(
        self, forges, world
    ):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        world.change_by_hand(opened.number, PullState.CLOSED)

        await forges.reopen(GITHUB, opened.number, "ghp_token")

        read = await forges.pull_request(GITHUB, opened.number, None)
        assert (read.number, read.state, read.head_commit) == (
            opened.number,
            PullState.OPEN,
            "c0ffee",
        )
        assert "ghp_token" in world.tokens

    async def test_a_merged_pull_request_is_not_reopened(self, forges, world):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        world.change_by_hand(opened.number, PullState.MERGED)

        with pytest.raises(PullFailed, match="merged") as refused:
            await forges.reopen(GITHUB, opened.number, None)

        assert not isinstance(refused.value, PullGone)

    async def test_an_unknown_pull_request_is_gone_for_a_reopen(self, forges, world):
        with pytest.raises(PullGone):
            await forges.reopen(GITHUB, 4242, None)

    async def test_the_base_of_an_open_pull_request_changes_on_the_same_one(
        self, forges, world
    ):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )

        await forges.set_base(GITHUB, opened.number, "release", "ghp_token")

        read = await forges.pull_request(GITHUB, opened.number, None)
        assert (read.number, read.state, read.base) == (
            opened.number,
            PullState.OPEN,
            "release",
        )
        assert "ghp_token" in world.tokens
        again = await forges.open_or_update(
            GITHUB, BRANCH, "release", "Fix login", "two", None
        )
        assert again.number == opened.number

    async def test_a_base_changed_by_hand_reads_so(self, forges, world):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        world.change_base_by_hand(opened.number, "release")

        assert (
            await forges.pull_request(GITHUB, opened.number, None)
        ).base == "release"

    async def test_a_merged_pull_request_keeps_its_base(self, forges, world):
        world.push(BRANCH, "c0ffee")
        opened = await forges.open_or_update(
            GITHUB, BRANCH, "main", "Fix login", "one", None
        )
        world.change_by_hand(opened.number, PullState.MERGED)

        with pytest.raises(PullFailed, match="base can't be changed") as refused:
            await forges.set_base(GITHUB, opened.number, "release", None)

        assert not isinstance(refused.value, PullGone)

    async def test_an_unknown_pull_request_is_gone_for_a_base_change(
        self, forges, world
    ):
        with pytest.raises(PullGone):
            await forges.set_base(GITHUB, 4242, "release", None)
