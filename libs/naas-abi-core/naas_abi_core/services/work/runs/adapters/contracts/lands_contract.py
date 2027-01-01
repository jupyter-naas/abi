"""Generic tests every forge-only `Lands` adapter must pass. Subclass and provide a `world` fixture implementing
`LandsWorld` (one repository, `world.repository`, whose `main` exists) and a `lands` fixture: the adapter on that
world, with a `SecretScan` that gives project `WEB`'s agents secret `STRIPE_KEY` (value `STRIPE_VALUE`) and project
`BROKEN`'s agents secret `GONE`, which it can't scan. Nothing runs git: the agent pushed its branch, and the forge
merges it."""

import dataclasses
from typing import Protocol

import pytest

from naas_abi_core.services.work.runs.domain.models import (
    DiscardSpec,
    GitRefused,
    HeadNotReviewed,
    LandingFailed,
    LandSpec,
    MergedSpec,
    PushSpec,
    SecretFound,
)

WEB, BROKEN = 10, 12
STRIPE_VALUE = "fake-stripe-value-for-the-lands-contract"
BRANCH = "work/12-fix-login"
FAMILY = "family/7-checkout"


class LandsWorld(Protocol):
    repository: str

    def push(
        self, branch: str, files: dict[str, str] | None = None, start: str = "main"
    ) -> str:
        """The agent commits `files` on `branch` (made from `start` the first time) and pushes it: its head."""

    def make_branch(self, branch: str, start: str = "main") -> None:
        """`branch` made from `start`, with no commit of its own."""

    def head(self, branch: str) -> str | None: ...

    def branches(self) -> set[str]: ...

    def file(self, branch: str, path: str) -> str | None:
        """What `path` holds on `branch`."""

    def conflict(self, branch: str) -> None:
        """`branch` conflicts with what it would merge into."""

    def unreachable(self) -> None: ...

    def pull_requests(self) -> list[tuple[str, str, str]]:
        """Each pull request's head, base and state (`open`, `merged` or `closed`)."""

    def open_pull(self, head: str, base: str) -> int:
        """Someone opens a pull request from `head` into `base`: its number."""

    def pull_state(self, number: int) -> str: ...

    def cut(self, max_files: int) -> None:
        """The forge lists `max_files` files of a diff at most, and says the list is cut."""

    def binary(self, path: str) -> None:
        """The forge gives `path`'s patch as git's binary line, with no hunk."""

    def keep(self, branch: str, reason: str) -> None:
        """The forge refuses to delete `branch`, with `reason`."""


def _no_value_in(*outputs: object) -> bool:
    return not any(STRIPE_VALUE in f"{output!s} {output!r}" for output in outputs)


class LandsContract:
    # push: what QA reads of the branch the agent pushed

    async def test_a_pushed_branch_is_read_where_it_is_and_nothing_is_pushed(
        self, lands, world
    ):
        head = world.push(BRANCH)

        pushed = await lands.push(
            PushSpec(12, WEB, BRANCH, "main", repository=world.repository)
        )

        assert (pushed.head, pushed.base, pushed.commit) == (BRANCH, "main", head)
        assert not (pushed.unpushed or pushed.nothing or pushed.secrets_found)
        assert world.head(BRANCH) == head

    async def test_a_branch_the_agent_did_not_push_is_unpushed_with_the_reason(
        self, lands, world
    ):
        pushed = await lands.push(
            PushSpec(12, WEB, BRANCH, "main", repository=world.repository)
        )

        assert pushed.head is None
        assert "did not push its branch" in (pushed.unpushed or "")

    async def test_a_branch_with_nothing_ahead_of_its_target_is_nothing(
        self, lands, world
    ):
        start = world.head("main")
        world.make_branch(BRANCH)

        pushed = await lands.push(
            PushSpec(12, WEB, BRANCH, "main", repository=world.repository)
        )

        assert pushed.nothing == start
        assert pushed.head is None

    async def test_a_value_of_a_secret_stops_the_push_naming_the_secret_and_the_file_never_the_value(
        self, lands, world
    ):
        head = world.push(
            BRANCH,
            files={"app.py": "ok = 1\n", "config.py": f"KEY = '{STRIPE_VALUE}'\n"},
        )

        pushed = await lands.push(
            PushSpec(12, WEB, BRANCH, "main", repository=world.repository)
        )

        assert [(found.name, found.path) for found in pushed.secrets_found] == [
            ("STRIPE_KEY", "config.py")
        ]
        assert pushed.secrets_found[0].commit == head[:12]
        assert pushed.head is None
        assert _no_value_in(pushed)

    async def test_a_new_branch_task_s_work_goes_to_its_new_branch(self, lands, world):
        head = world.push(BRANCH)

        pushed = await lands.push(
            PushSpec(
                12, WEB, BRANCH, "main", head="feat/new", repository=world.repository
            )
        )

        assert (pushed.head, pushed.commit) == ("feat/new", head)
        assert world.head("feat/new") == head

    async def test_a_new_branch_someone_else_moved_is_not_moved(self, lands, world):
        world.push(BRANCH)
        world.push("feat/new")

        with pytest.raises(GitRefused, match="someone's work"):
            await lands.push(
                PushSpec(
                    12,
                    WEB,
                    BRANCH,
                    "main",
                    head="feat/new",
                    lease="0" * 40,
                    repository=world.repository,
                )
            )

    async def test_a_file_list_the_forge_cut_stops_the_push(self, lands, world):
        world.cut(1)
        world.push(BRANCH, files={"a.py": "a\n", "b.py": "b\n"})

        with pytest.raises(LandingFailed, match="listed only part of the files"):
            await lands.push(
                PushSpec(12, WEB, BRANCH, "main", repository=world.repository)
            )

    async def test_a_binary_file_is_read_whole_for_the_scan(self, lands, world):
        world.binary("key.bin")
        world.push(BRANCH, files={"key.bin": f"\x00{STRIPE_VALUE}\x00"})

        pushed = await lands.push(
            PushSpec(12, WEB, BRANCH, "main", repository=world.repository)
        )

        assert [(f.name, f.path) for f in pushed.secrets_found] == [
            ("STRIPE_KEY", "key.bin")
        ]

    async def test_a_new_branch_takes_new_work_without_closing_its_pull_request(
        self, lands, world
    ):
        first = world.push(BRANCH, files={"one.py": "one\n"})
        spec = PushSpec(
            12, WEB, BRANCH, "main", head="feat/new", repository=world.repository
        )
        pushed = await lands.push(spec)
        number = world.open_pull("feat/new", "main")
        world.push(BRANCH, files={"two.py": "two\n"})

        again = await lands.push(dataclasses.replace(spec, lease=pushed.commit))

        assert pushed.commit == first
        assert again.head == "feat/new" and again.commit == world.head("feat/new")
        # The new branch took the work as a merge: the head of the task's branch that it read is apart.
        assert again.branch_commit == world.head(BRANCH) != again.commit
        assert world.pull_state(number) == "open"
        assert world.file("feat/new", "two.py") == "two\n"
        assert world.file("feat/new", "one.py") == "one\n"
        # Once there, the same push moves nothing.
        same = await lands.push(dataclasses.replace(spec, lease=again.commit))
        assert same.commit == again.commit

    async def test_a_new_branch_takes_nothing_from_a_branch_that_moved_past_the_pin(
        self, lands, world
    ):
        reviewed = world.push(BRANCH, files={"one.py": "one\n"})
        spec = PushSpec(
            12, WEB, BRANCH, "main", head="feat/new", repository=world.repository
        )
        pushed = await lands.push(spec)
        assert pushed.branch_commit == reviewed
        moved = world.push(BRANCH, files={"two.py": "two\n"})

        with pytest.raises(HeadNotReviewed) as refused:
            await lands.push(
                dataclasses.replace(spec, lease=pushed.commit, pin=reviewed)
            )

        assert (refused.value.reviewed, refused.value.head) == (reviewed, moved)
        assert world.head("feat/new") == pushed.commit
        assert world.file("feat/new", "two.py") is None
        assert world.pull_requests() == []
        # Pinned to the head the branch is at, the push goes through.
        same = await lands.push(
            dataclasses.replace(spec, lease=pushed.commit, pin=moved)
        )
        assert (same.commit, same.branch_commit) == (world.head("feat/new"), moved)
        assert world.file("feat/new", "two.py") == "two\n"

    async def test_a_new_branch_that_conflicts_with_new_work_is_git_s_refusal(
        self, lands, world
    ):
        world.push(BRANCH)
        spec = PushSpec(
            12, WEB, BRANCH, "main", head="feat/new", repository=world.repository
        )
        pushed = await lands.push(spec)
        world.push(BRANCH, files={"two.py": "two\n"})
        world.conflict(BRANCH)

        with pytest.raises(GitRefused, match="merge origin/feat/new into"):
            await lands.push(dataclasses.replace(spec, lease=pushed.commit))

        assert world.head("feat/new") == pushed.commit

    # land: Done with pull requests off, a subtask onto its family branch

    async def test_a_landing_opens_a_pull_request_and_merges_it_at_once_then_deletes_the_branch(
        self, lands, world
    ):
        start = world.head("main")
        world.push(BRANCH, files={"login.py": "fixed = True\n"})

        landed = await lands.land(
            LandSpec(
                12,
                WEB,
                BRANCH,
                "main",
                repository=world.repository,
                title="Fix login",
                body="Fixes it.",
            )
        )

        assert landed.onto == start
        assert landed.commit == world.head("main") != start
        assert landed.pull_number is not None and landed.pull_request
        assert world.pull_requests() == [(BRANCH, "main", "merged")]
        assert world.file("main", "login.py") == "fixed = True\n"
        assert BRANCH not in world.branches()

    async def test_a_cut_file_list_lands_nothing(self, lands, world):
        start = world.head("main")
        world.cut(1)
        world.push(BRANCH, files={"a.py": "a\n", "b.py": "b\n"})

        with pytest.raises(LandingFailed, match="listed only part of the files"):
            await lands.land(
                LandSpec(12, WEB, BRANCH, "main", repository=world.repository)
            )

        assert world.pull_requests() == [] and world.head("main") == start

    async def test_a_task_branch_the_forge_keeps_after_the_merge_is_a_note_and_a_retry_lands_too(
        self, lands, world
    ):
        world.push(BRANCH, files={"login.py": "fixed = True\n"})
        world.keep(BRANCH, "The branch is protected.")
        spec = LandSpec(12, WEB, BRANCH, "main", repository=world.repository)

        landed = await lands.land(spec)
        again = await lands.land(spec)

        assert landed.commit == world.head("main") and landed.pull_number is not None
        assert "stays on the forge" in (landed.note or "")
        assert "The branch is protected." in (landed.note or "")
        assert again.commit == world.head("main") and not again.conflict
        assert "stays on the forge" in (again.note or "")
        assert BRANCH in world.branches()

    async def test_a_family_branch_the_forge_lacks_is_made_from_the_family_s_base(
        self, lands, world
    ):
        start = world.head("main")
        world.push(BRANCH)

        landed = await lands.land(
            LandSpec(
                12,
                WEB,
                BRANCH,
                FAMILY,
                repository=world.repository,
                create_from="main",
                family_task=7,
            )
        )

        assert landed.onto == start
        assert landed.commit == world.head(FAMILY)
        assert world.head("main") == start
        assert world.pull_requests() == [(BRANCH, FAMILY, "merged")]

    async def test_a_new_branch_qa_put_at_the_task_s_work_is_landed_there_already(
        self, lands, world
    ):
        start = world.head("main")
        head = world.push(BRANCH)
        await lands.push(
            PushSpec(
                12, WEB, BRANCH, "main", head="feat/new", repository=world.repository
            )
        )

        landed = await lands.land(
            LandSpec(
                12,
                WEB,
                BRANCH,
                "feat/new",
                repository=world.repository,
                new_branch=True,
                made_from="main",
                lease=head,
                create_from="main",
            )
        )

        assert (landed.commit, landed.onto) == (head, start)
        assert world.head("feat/new") == head
        assert world.pull_requests() == []
        assert BRANCH not in world.branches()

    async def test_a_new_branch_task_s_later_work_merges_onto_its_new_branch(
        self, lands, world
    ):
        first = world.push(BRANCH)
        await lands.push(
            PushSpec(
                12, WEB, BRANCH, "main", head="feat/new", repository=world.repository
            )
        )
        world.push(BRANCH, files={"more.py": "more = 1\n"})

        landed = await lands.land(
            LandSpec(
                12,
                WEB,
                BRANCH,
                "feat/new",
                repository=world.repository,
                new_branch=True,
                made_from="main",
                lease=first,
                create_from="main",
            )
        )

        assert landed.onto == first and landed.commit == world.head("feat/new")
        assert world.file("feat/new", "more.py") == "more = 1\n"
        assert world.pull_requests() == [(BRANCH, "feat/new", "merged")]

    async def test_a_pinned_landing_merges_only_the_pinned_head(self, lands, world):
        reviewed = world.push(BRANCH)
        await lands.push(
            PushSpec(
                12, WEB, BRANCH, "main", head="feat/new", repository=world.repository
            )
        )
        world.push(BRANCH, files={"more.py": "more = 1\n"})
        spec = LandSpec(
            12,
            WEB,
            BRANCH,
            "feat/new",
            repository=world.repository,
            new_branch=True,
            made_from="main",
            lease=reviewed,
            create_from="main",
            pin=reviewed,
        )

        with pytest.raises(HeadNotReviewed) as refused:
            await lands.land(spec)

        assert refused.value.reviewed == reviewed
        assert refused.value.head == world.head(BRANCH)
        assert world.head("feat/new") == reviewed
        assert world.pull_requests() == [] and BRANCH in world.branches()

        landed = await lands.land(dataclasses.replace(spec, pin=world.head(BRANCH)))

        assert landed.commit == world.head("feat/new")
        assert world.file("feat/new", "more.py") == "more = 1\n"
        assert world.pull_requests() == [(BRANCH, "feat/new", "merged")]

    async def test_a_pinned_landing_of_a_branch_with_nothing_to_land_lands_nothing_and_keeps_it(
        self, lands, world
    ):
        world.make_branch("feat/new")
        world.make_branch(BRANCH)  # put back onto its base after the review
        spec = LandSpec(
            12,
            WEB,
            BRANCH,
            "feat/new",
            repository=world.repository,
            new_branch=True,
            made_from="main",
            create_from="main",
            pin="0" * 40,  # the head that was reviewed
        )

        with pytest.raises(HeadNotReviewed) as refused:
            await lands.land(spec)

        assert refused.value.head == world.head(BRANCH)
        assert BRANCH in world.branches() and world.pull_requests() == []

    async def test_a_pinned_landing_of_a_branch_that_is_gone_lands_nothing(
        self, lands, world
    ):
        world.make_branch("feat/new")

        with pytest.raises(HeadNotReviewed) as refused:
            await lands.land(
                LandSpec(
                    12,
                    WEB,
                    BRANCH,
                    "feat/new",
                    repository=world.repository,
                    new_branch=True,
                    made_from="main",
                    pin="0" * 40,
                )
            )

        # Not git's refusal of a branch the agent did not push, which would start the landing agent.
        assert (refused.value.reviewed, refused.value.head) == ("0" * 40, None)
        assert world.pull_requests() == []

    async def test_a_base_the_forge_lacks_with_nothing_to_make_it_from_lands_nothing(
        self, lands, world
    ):
        world.push(BRANCH)

        with pytest.raises(LandingFailed, match="no branch release"):
            await lands.land(
                LandSpec(12, WEB, BRANCH, "release", repository=world.repository)
            )

        assert world.pull_requests() == []

    async def test_a_branch_the_agent_did_not_push_is_git_s_refusal(self, lands, world):
        with pytest.raises(GitRefused, match="did not push its branch"):
            await lands.land(
                LandSpec(12, WEB, BRANCH, "main", repository=world.repository)
            )

    async def test_a_conflict_merges_nothing_and_keeps_the_branch(self, lands, world):
        start = world.head("main")
        head = world.push(BRANCH)
        world.conflict(BRANCH)

        landed = await lands.land(
            LandSpec(12, WEB, BRANCH, "main", repository=world.repository)
        )

        assert landed.conflict
        assert landed.commit is None
        assert world.head("main") == start
        assert world.head(BRANCH) == head

    async def test_a_value_of_a_secret_opens_no_pull_request_and_lands_nothing(
        self, lands, world
    ):
        start = world.head("main")
        world.push(BRANCH, files={"config.py": f"KEY = '{STRIPE_VALUE}'\n"})

        landed = await lands.land(
            LandSpec(12, WEB, BRANCH, "main", repository=world.repository)
        )

        assert [(found.name, found.path) for found in landed.secrets_found] == [
            ("STRIPE_KEY", "config.py")
        ]
        assert all(isinstance(found, SecretFound) for found in landed.secrets_found)
        assert landed.commit is None
        assert world.pull_requests() == []
        assert world.head("main") == start
        assert _no_value_in(landed)

    async def test_a_value_a_later_commit_removes_is_not_landed_so_it_is_not_found(
        self, lands, world
    ):
        world.push(BRANCH, files={"config.py": f"KEY = '{STRIPE_VALUE}'\n"})
        world.push(BRANCH, files={"config.py": "KEY = read_it()\n"})

        landed = await lands.land(
            LandSpec(12, WEB, BRANCH, "main", repository=world.repository)
        )

        assert landed.secrets_found == ()
        assert world.file("main", "config.py") == "KEY = read_it()\n"

    async def test_a_branch_with_nothing_to_land_merges_nothing_and_goes(
        self, lands, world
    ):
        start = world.head("main")
        world.make_branch(BRANCH)

        landed = await lands.land(
            LandSpec(12, WEB, BRANCH, "main", repository=world.repository)
        )

        assert landed.commit == landed.onto == start
        assert world.pull_requests() == []
        assert BRANCH not in world.branches()

    async def test_secrets_that_can_t_be_scanned_land_nothing_and_are_named(
        self, lands, world
    ):
        world.push(BRANCH)

        with pytest.raises(LandingFailed, match="GONE"):
            await lands.land(
                LandSpec(12, BROKEN, BRANCH, "main", repository=world.repository)
            )

        assert world.pull_requests() == []

    async def test_a_forge_that_does_not_answer_lands_nothing(self, lands, world):
        world.push(BRANCH)
        world.unreachable()

        with pytest.raises(LandingFailed, match="did not answer"):
            await lands.land(
                LandSpec(12, WEB, BRANCH, "main", repository=world.repository)
            )
        with pytest.raises(LandingFailed, match="did not answer"):
            await lands.push(
                PushSpec(12, WEB, BRANCH, "main", repository=world.repository)
            )

    async def test_a_project_without_a_repository_lands_nothing(self, lands, world):
        with pytest.raises(LandingFailed, match="no repository"):
            await lands.land(LandSpec(12, WEB, BRANCH, "main"))

    # merged: after the pull request merged on the forge

    async def test_once_merged_the_task_s_branch_is_deleted_and_gone_already_is_fine(
        self, lands, world
    ):
        head = world.push(BRANCH)
        spec = MergedSpec(
            12,
            WEB,
            BRANCH,
            "main",
            head=BRANCH,
            merged=head,
            repository=world.repository,
        )

        first = await lands.merged(spec)
        again = await lands.merged(spec)

        assert BRANCH not in world.branches()
        assert first.commit == again.commit == world.head("main")
        assert not (first.unmerged or again.unmerged)

    async def test_once_merged_a_branch_the_forge_keeps_is_a_note(self, lands, world):
        head = world.push(BRANCH)
        world.keep(BRANCH, "The branch is protected.")

        result = await lands.merged(
            MergedSpec(
                12,
                WEB,
                BRANCH,
                "main",
                head=BRANCH,
                merged=head,
                repository=world.repository,
            )
        )

        assert result.commit == world.head("main")
        assert "stays on the forge" in (result.note or "")

    async def test_a_branch_with_work_past_what_merged_stays(self, lands, world):
        merged = world.push(BRANCH)
        world.push(BRANCH)

        result = await lands.merged(
            MergedSpec(
                12,
                WEB,
                BRANCH,
                "main",
                head=BRANCH,
                merged=merged,
                repository=world.repository,
            )
        )

        assert result.unmerged
        assert BRANCH in world.branches()

    async def test_a_branch_someone_pushed_to_since_it_was_read_stays(
        self, lands, world
    ):
        pushed = world.push(BRANCH)
        world.push(BRANCH)

        result = await lands.merged(
            MergedSpec(
                12,
                WEB,
                BRANCH,
                "main",
                head=BRANCH,
                merged=world.head("main"),
                lease=pushed,
                repository=world.repository,
            )
        )

        assert "stays" in (result.note or "")
        assert BRANCH in world.branches()

    # discard

    async def test_a_discard_deletes_the_task_s_branch_and_gone_already_is_fine(
        self, lands, world
    ):
        world.push(BRANCH)
        spec = DiscardSpec(12, WEB, BRANCH, repository=world.repository)

        await lands.discard(spec)
        await lands.discard(spec)

        assert BRANCH not in world.branches()

    async def test_a_new_branch_goes_with_the_discard_only_while_it_holds_nothing_new(
        self, lands, world
    ):
        world.push(BRANCH)
        world.make_branch("feat/empty")
        world.push("feat/busy")

        gone = await lands.discard(
            DiscardSpec(
                12,
                WEB,
                BRANCH,
                "feat/empty",
                new_branch=True,
                repository=world.repository,
                made_from="main",
            )
        )
        kept = await lands.discard(
            DiscardSpec(
                13,
                WEB,
                "work/13",
                "feat/busy",
                new_branch=True,
                repository=world.repository,
                made_from="main",
            )
        )

        assert gone.kept is None and "feat/empty" not in world.branches()
        assert "feat/busy stays" in (kept.kept or "")
        assert "feat/busy" in world.branches()

    async def test_a_branch_pushed_to_after_its_approval_lands_nothing(
        self, lands, world
    ):
        world.push(BRANCH, {"a.py": "reviewed"})
        approved = await lands.head(world.repository, BRANCH)
        assert approved == world.head(BRANCH)
        spec = LandSpec(
            12,
            WEB,
            BRANCH,
            "main",
            repository=world.repository,
            title="Fix login",
            approved=approved,
        )
        main = world.head("main")
        world.push(BRANCH, {"late.py": "nobody read it"})

        with pytest.raises(LandingFailed, match="when its landing was approved"):
            await lands.land(spec)
        assert world.head("main") == main
        assert world.file("main", "late.py") is None

        # A Retry reads the head again: what it lands then is what the person looked at.
        again = await lands.head(world.repository, BRANCH)
        await lands.land(dataclasses.replace(spec, approved=again))
        assert world.file("main", "late.py") == "nobody read it"

    async def test_a_branch_that_was_not_there_at_the_approval_lands_nothing(
        self, lands, world
    ):
        assert await lands.head(world.repository, BRANCH) == ""
        world.push(BRANCH, {"late.py": "nobody read it"})

        with pytest.raises(LandingFailed, match="was not on the forge"):
            await lands.land(
                LandSpec(
                    12,
                    WEB,
                    BRANCH,
                    "main",
                    repository=world.repository,
                    approved="",
                )
            )
        assert world.file("main", "late.py") is None
