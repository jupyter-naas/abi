import dataclasses

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_base_updates import (
    InMemoryBaseUpdates,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing import (
    InMemoryLanding,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_secret_scan import (
    InMemorySecretScan,
)
from naas_abi_core.services.work.runs.domain.lander import Lander, secrets_in
from naas_abi_core.services.work.runs.domain.models import (
    BaseFollow,
    BaseState,
    BaseUpdate,
    BranchPush,
    Checkout,
    CommitChange,
    DiscardResult,
    DiscardSpec,
    GitRefused,
    GitTimedOut,
    LandingFailed,
    LandResult,
    LandSpec,
    MergedResult,
    MergedSpec,
    NotLanded,
    PushResult,
    PushSpec,
    SecretFound,
    WorkGone,
)

pytestmark = pytest.mark.anyio

PROJECT = Checkout(1)  # the project's checkout
CHECKOUT = Checkout(1, 12)  # the task's checkout
BRANCH = "work/12-fix-login"
SPEC = LandSpec(12, 1, BRANCH, "main")


async def test_a_spec_pinned_to_the_head_that_was_reviewed_lands_and_pushes_nothing():
    """This git lander can't hold a landing to a head: a composition that binds it never merges an unpinned head."""
    git = InMemoryLanding()

    with pytest.raises(LandingFailed, match="head that was reviewed"):
        await Lander(git).land(dataclasses.replace(SPEC, pin="1" * 40))
    with pytest.raises(LandingFailed, match="head that was reviewed"):
        await Lander(git).push(
            PushSpec(12, 1, BRANCH, "main", head="feat/new", pin="1" * 40)
        )

    assert git.calls == []


async def test_a_branch_is_rebased_fast_forwarded_pushed_then_cleaned_up():
    git = InMemoryLanding()

    result = await Lander(git).land(SPEC)

    assert git.calls == [
        ("current_branch", PROJECT),
        ("uncommitted", CHECKOUT),
        ("rebase", CHECKOUT, "main"),
        ("head", PROJECT, "main"),
        ("fast_forward", PROJECT, "main", BRANCH),
        ("push", PROJECT, "main"),
        ("clean_up", PROJECT, CHECKOUT, BRANCH, "main"),
    ]
    # Its work is the commits between the base it landed onto and the base's new head.
    assert result == LandResult("main", "c0ffee", "origin/main", onto="0dd5")


EARLIER = LandResult("main", "c0ffee", "origin/main", onto="0dd5")


class Unmoved(InMemoryLanding):
    """The base holds the whole branch already: the rebase and the fast-forward move nothing."""

    async def fast_forward(self, project, base, branch):
        self._step("fast_forward", project, base, branch)
        return "0dd5"

    async def fast_forward_branch(self, project, base, branch):
        self._step("fast_forward_branch", project, base, branch)
        return "be4e00"


@pytest.mark.parametrize(
    "checked_out", [True, False], ids=["checked-out", "on-its-own"]
)
async def test_a_branch_with_nothing_to_land_lands_onto_the_commit_it_lands(
    checked_out,
):
    git = Unmoved(branch="main" if checked_out else "spike")

    result = await Lander(git).land(SPEC)

    assert result.onto == result.commit == ("0dd5" if checked_out else "be4e00")
    assert ("landed_before", PROJECT, BRANCH, "main") in git.calls
    assert git.calls[-1][0] == "clean_up"


@pytest.mark.parametrize(
    "checked_out", [True, False], ids=["checked-out", "on-its-own"]
)
async def test_a_retry_after_a_push_that_failed_once_the_base_moved_lands_onto_where_that_try_moved_it_from(
    checked_out,
):
    # The first try fast-forwarded main, then its push was rejected. The retry moves nothing, and pushes the work: it
    # starts where the base's history says the first try moved it from, so it never reads as nothing to land.
    git = Unmoved(
        branch="main" if checked_out else "spike",
        earlier=LandResult("main", "0dd5", onto="5747"),
    )

    result = await Lander(git).land(SPEC)

    assert (result.onto, result.commit) == (
        "5747",
        "0dd5" if checked_out else "be4e00",
    )
    assert result.pushed_to == "origin/main"


@pytest.mark.parametrize(
    ("spec", "gone"),
    [(SPEC, "uncommitted"), (dataclasses.replace(SPEC, opens=True), "open_checkout")],
    ids=["checkout", "family-branch"],
)
async def test_a_landing_that_went_through_unheard_is_found_again_and_its_leftovers_cleaned_up(
    spec, gone
):
    """The service stopped waiting (a slow pre-push hook), so its Retry finds the checkout or branch gone."""
    git = InMemoryLanding(gone=gone, earlier=EARLIER)

    assert await Lander(git).land(spec) == EARLIER

    # Pushed already: no push, which would run the project's pre-push hook again.
    assert git.calls[-3:] == [
        (gone, *git.calls[-3][1:]),
        ("landed_before", PROJECT, BRANCH, "main"),
        ("clean_up", PROJECT, CHECKOUT, BRANCH, "main"),
    ]


async def test_a_landing_found_that_never_reached_the_remote_is_pushed_by_the_retry():
    git = InMemoryLanding(
        gone="uncommitted", earlier=dataclasses.replace(EARLIER, pushed_to=None)
    )

    assert await Lander(git).land(SPEC) == EARLIER

    assert git.calls[-3:] == [
        ("landed_before", PROJECT, BRANCH, "main"),
        ("push", PROJECT, "main"),
        ("clean_up", PROJECT, CHECKOUT, BRANCH, "main"),
    ]


async def test_a_landing_found_on_a_base_that_tracks_no_remote_stays_unpushed():
    git = InMemoryLanding(
        gone="uncommitted",
        upstream=None,
        earlier=dataclasses.replace(EARLIER, pushed_to=None),
    )

    assert (await Lander(git).land(SPEC)).pushed_to is None


class OneStepGone(InMemoryLanding):
    """The checkout is gone until it is opened again on its branch."""

    def __init__(self, branch_there=True, **options):
        super().__init__(**options)
        self.branch_there, self.opened_again = branch_there, False

    async def uncommitted(self, checkout):
        self.calls.append(("uncommitted", checkout))
        if not self.opened_again:
            raise WorkGone("The task's checkout is gone.")
        return self.dirty

    async def open_checkout(self, project, checkout, branch):
        self._step("open_checkout", project, checkout, branch)
        if not self.branch_there:
            raise WorkGone(f"The project has no branch {branch} any more.")
        self.opened_again = True


async def test_a_checkout_that_went_before_anything_landed_is_opened_again_on_its_branch_and_lands():
    """The upkeep removes the clean checkout of a task kept after Done, or archived."""
    git = OneStepGone()

    result = await Lander(git).land(SPEC)

    assert result.commit == "c0ffee"
    assert [call[0] for call in git.calls[:5]] == [
        "current_branch",
        "uncommitted",
        "landed_before",
        "open_checkout",
        "uncommitted",
    ]
    names = [call[0] for call in git.calls]
    assert "rebase" in names and "clean_up" in names


async def test_a_checkout_that_went_after_the_landing_went_through_is_not_opened_again():
    git = OneStepGone(earlier=EARLIER)

    await Lander(git).land(SPEC)

    assert "open_checkout" not in [call[0] for call in git.calls]


async def test_a_checkout_gone_without_this_branch_s_landing_fails_as_before():
    """Never landed, with no branch to open it again on: the base's history has none of its latest work."""
    git = InMemoryLanding(gone="uncommitted")

    with pytest.raises(LandingFailed, match="uncommitted found it gone.") as gone:
        await Lander(git).land(SPEC)

    assert not isinstance(gone.value, GitRefused)
    # The checkout is opened again on its branch, and is still not there: it is the checkout that is gone, as ever.
    assert [call[0] for call in git.calls] == [
        "current_branch",
        "uncommitted",
        "landed_before",
        "open_checkout",
        "uncommitted",
    ]


async def test_git_refusing_is_not_mistaken_for_a_landing_gone():
    git = InMemoryLanding(fail="uncommitted", earlier=EARLIER)

    with pytest.raises(GitRefused, match="uncommitted failed"):
        await Lander(git).land(SPEC)

    assert [call[0] for call in git.calls] == ["current_branch", "uncommitted"]


@pytest.mark.parametrize("checked_out", ["main", None])
async def test_a_base_the_project_s_checkout_doesn_t_have_checked_out_is_fast_forwarded_on_its_own(
    checked_out,
):
    git = InMemoryLanding(branch=checked_out)

    result = await Lander(git).land(LandSpec(12, 1, BRANCH, "release"))

    # A base gone is refused before anything changes; where it was is read again just before it moves.
    assert git.calls[2:] == [
        ("commit_of", PROJECT, "release"),
        ("rebase", CHECKOUT, "release"),
        ("commit_of", PROJECT, "release"),
        ("fast_forward_branch", PROJECT, "release", BRANCH),
        ("push", PROJECT, "release"),
        ("clean_up", PROJECT, CHECKOUT, BRANCH, "release"),
    ]
    assert result == LandResult("release", "c0ffee", "origin/main", onto="be4e00")


FAMILY_BRANCH = "work/7-big-job"
FAMILY = LandSpec(12, 1, BRANCH, FAMILY_BRANCH, family_task=7)
PARENT = Checkout(1, 7)  # the parent's checkout


async def test_a_subtask_lands_inside_its_parent_s_checkout_when_the_family_branch_is_checked_out_there():
    git = InMemoryLanding(opened=True)

    result = await Lander(git).land(FAMILY)

    assert git.calls[2:] == [
        ("commit_of", PROJECT, FAMILY_BRANCH),
        ("rebase", CHECKOUT, FAMILY_BRANCH),
        ("commit_of", PROJECT, FAMILY_BRANCH),
        ("checked_out_in", PROJECT, FAMILY_BRANCH, PARENT),
        ("in_the_way", PARENT, BRANCH),
        ("fast_forward_in", PARENT, BRANCH),
        ("clean_up", PROJECT, CHECKOUT, BRANCH, FAMILY_BRANCH),
    ]
    # A family branch is pushed nowhere.
    assert result == LandResult(FAMILY_BRANCH, "d00d", None, onto="be4e00")


async def test_a_family_branch_checked_out_anywhere_else_keeps_git_s_refusal():
    git = InMemoryLanding(opened=False)

    await Lander(git).land(FAMILY)

    assert ("fast_forward_branch", PROJECT, FAMILY_BRANCH, BRANCH) in git.calls
    assert not any(call[0] == "fast_forward_in" for call in git.calls)


async def test_a_subtask_without_a_parent_lands_on_the_family_branch_on_its_own():
    git = InMemoryLanding(opened=True)

    await Lander(git).land(dataclasses.replace(FAMILY, family_task=None))

    assert ("fast_forward_branch", PROJECT, FAMILY_BRANCH, BRANCH) in git.calls
    assert not any(
        call[0] in ("checked_out_in", "fast_forward_in") for call in git.calls
    )


async def test_local_changes_in_the_parent_s_checkout_fail_the_landing_with_the_files_and_what_to_do():
    git = InMemoryLanding(opened=True, in_the_way=("a.py", "b.py"))

    with pytest.raises(LandingFailed) as failure:
        await Lander(git).land(FAMILY)

    # No landing agent can clear another task's checkout.
    assert not isinstance(failure.value, GitRefused)
    assert str(failure.value) == (
        "work/7-big-job is checked out in #7's checkout, where changes that aren't committed would be overwritten by "
        "the subtask's work: a.py, b.py. Commit or discard them in #7's checkout, then Retry."
    )
    assert not any(
        call[0] in ("fast_forward_in", "clean_up", "push") for call in git.calls
    )


# A push that still follows a local move: a new branch's. A base that tracks a remote branch is pushed to before
# anything local moves, and one that tracks none is never pushed.

NEW = "12-fix-login"
LINK = "https://github.com/acme/web/pull/new/12-fix-login"
NEW_SPEC = LandSpec(12, 1, BRANCH, NEW, new_branch=True, made_from="main")


async def test_a_push_rejected_puts_the_base_back_where_it_was_just_before_it_moved():
    git = InMemoryLanding(fail="push_new")
    git.commits = ["be4e00", "5ca1ab1e"]  # someone moved it during the rebase

    with pytest.raises(GitRefused, match="push_new failed"):
        await Lander(git).land(NEW_SPEC)

    assert git.calls[-1] == ("move_back", PROJECT, NEW, "c0ffee", "5ca1ab1e")


async def test_a_push_rejected_keeps_the_rejection_even_when_the_base_moved_meanwhile():
    git = InMemoryLanding(fail="push_new")
    moved = git.move_back

    async def refused(*args):
        await moved(*args)
        raise GitRefused(f"cannot lock ref 'refs/heads/{NEW}'")

    git.move_back = refused  # type: ignore[method-assign]

    with pytest.raises(GitRefused, match="push_new failed"):
        await Lander(git).land(NEW_SPEC)


async def test_a_push_rejected_leaves_the_project_s_own_checked_out_branch_alone():
    """Its landing agent rebases it onto its remote there, as before."""
    git = InMemoryLanding(branch=NEW, fail="push_new")

    with pytest.raises(GitRefused):
        await Lander(git).land(NEW_SPEC)

    assert "move_back" not in [call[0] for call in git.calls]


async def test_discarding_throws_the_checkout_and_the_branch_away():
    git = InMemoryLanding()

    await Lander(git).discard(DiscardSpec(12, 1, BRANCH))

    assert git.calls == [("discard", PROJECT, CHECKOUT, BRANCH)]


async def test_without_a_recorded_base_the_project_s_checked_out_branch_is_the_base():
    git = InMemoryLanding(branch="develop")

    result = await Lander(git).land(LandSpec(12, 1, BRANCH))

    assert git.calls[:2] == [("current_branch", PROJECT), ("uncommitted", CHECKOUT)]
    assert ("rebase", CHECKOUT, "develop") in git.calls
    assert result.base == "develop"


async def test_a_project_s_checkout_on_no_branch_has_nothing_to_land_onto():
    git = InMemoryLanding(branch=None)

    with pytest.raises(GitRefused, match="The project's checkout isn't on a branch"):
        await Lander(git).land(LandSpec(12, 1, BRANCH))
    assert git.calls == [("current_branch", PROJECT)]


async def test_a_checkout_with_work_that_is_not_committed_is_refused_before_anything_changes():
    git = InMemoryLanding(
        uncommitted=["a.py", "b.py", "c.py", "d.py", "e.py", "f.py", "g.py"]
    )

    with pytest.raises(GitRefused) as refused:
        await Lander(git).land(SPEC)

    assert str(refused.value) == (
        "The task's checkout has changes that aren't committed: a.py, b.py, c.py, d.py, e.py and 2 more. Commit or "
        "remove them, then Retry."
    )
    assert git.calls == [("current_branch", PROJECT), ("uncommitted", CHECKOUT)]


async def test_a_conflict_stops_before_anything_lands():
    git = InMemoryLanding(conflicts=["app.py", "web/login.tsx"])

    result = await Lander(git).land(SPEC)

    assert result == LandResult("main", conflicts=("app.py", "web/login.tsx"))
    assert [call[0] for call in git.calls] == [
        "current_branch",
        "uncommitted",
        "rebase",
    ]


@pytest.mark.parametrize("step", ["rebase", "fast_forward", "push"])
async def test_a_failed_step_stops_the_landing_and_keeps_the_checkout(step):
    git = InMemoryLanding(fail=step)

    with pytest.raises(LandingFailed, match=f"{step} failed"):
        await Lander(git).land(SPEC)
    assert git.calls[-1][0] == step and "clean_up" not in [
        call[0] for call in git.calls
    ]


async def test_a_base_that_tracks_no_remote_lands_without_a_push():
    assert (await Lander(InMemoryLanding(upstream=None)).land(SPEC)).pushed_to is None


async def test_a_failed_landing_runs_every_step_again_when_retried():
    git = InMemoryLanding(fail="push")
    with pytest.raises(LandingFailed):
        await Lander(git).land(SPEC)

    git.fail, git.calls = None, []
    result = await Lander(git).land(SPEC)

    assert [call[0] for call in git.calls] == [
        "current_branch",
        "uncommitted",
        "rebase",
        "head",
        "fast_forward",
        "push",
        "clean_up",
    ]
    assert result.commit == "c0ffee"


# The landing scan

STRIPE_VALUE = "fake-stripe-51Hxyz"
STRIPE = ("STRIPE_KEY", STRIPE_VALUE)
PEM_LINE = "MIIBOgIBAAJBAKj34GkxFhD9"
PEM = ("PEM_KEY", f"-----BEGIN KEY-----\n{PEM_LINE}\n-----END KEY-----")


def scan(*secrets: tuple[str, str]) -> InMemorySecretScan:
    """The scan of project 1, whose agents are given `secrets` (name, value)."""
    return InMemorySecretScan({1: dict(secrets)})


ADDS = "a1b2c3d4e5f6a7b8c9d0a1b2c3d4e5f6a7b8c9d0"
REMOVES = "0f9e8d7c6b5a0f9e8d7c6b5a0f9e8d7c6b5a0f9e"
STRIPE_BYTES = STRIPE_VALUE.encode()


async def changes(*items):
    for item in items:
        yield item


async def test_a_value_added_in_one_commit_and_removed_in_the_next_is_found_in_the_first():
    found = await secrets_in(
        changes(
            CommitChange(ADDS, None, b"Call the API"),
            CommitChange(ADDS, "config.py", b"KEY = '" + STRIPE_BYTES + b"'\n", (b"",)),
            CommitChange(REMOVES, None, b"Use the secret by name"),
            CommitChange(
                REMOVES,
                "config.py",
                b"KEY = os.environ['STRIPE_KEY']\n",
                (b"KEY = '" + STRIPE_BYTES + b"'\n",),
            ),
        ),
        scan(STRIPE, PEM),
        1,
    )

    assert found == (SecretFound("STRIPE_KEY", ADDS[:12], "config.py"),)


async def test_a_value_inside_a_binary_file_a_commit_message_or_one_line_of_a_multi_line_value_is_found():
    found = await secrets_in(
        changes(
            CommitChange(
                ADDS,
                "logo.png",
                b"\x89PNG\r\n\x1a\n\x00\xff" + STRIPE_BYTES + b"\x00\xfe",
                (b"\x89PNG",),
            ),
            CommitChange(REMOVES, None, f"Fix\n\nkey: {PEM_LINE}".encode()),
        ),
        scan(STRIPE, PEM),
        1,
    )

    assert found == (
        SecretFound("STRIPE_KEY", ADDS[:12], "logo.png"),
        SecretFound("PEM_KEY", REMOVES[:12], None),
    )


async def test_a_value_a_parent_already_had_isn_t_the_commit_s():
    """It came from the base, or from an earlier commit of the branch, which is where it is found."""
    found = await secrets_in(
        changes(
            CommitChange(
                ADDS,
                "config.py",
                b"KEY = '" + STRIPE_BYTES + b"'\nmore\n",
                (b"KEY = '" + STRIPE_BYTES + b"'\n",),
            )
        ),
        scan(STRIPE),
        1,
    )

    assert found == ()


async def test_a_merge_brings_what_none_of_its_parents_had():
    found = await secrets_in(
        changes(
            # From its second parent.
            CommitChange(ADDS, "a.py", STRIPE_BYTES, (b"", STRIPE_BYTES)),
            # Added by the merge itself.
            CommitChange(REMOVES, "b.py", STRIPE_BYTES, (b"x", b"y")),
        ),
        scan(STRIPE),
        1,
    )

    assert found == (SecretFound("STRIPE_KEY", REMOVES[:12], "b.py"),)


async def test_a_branch_holding_a_value_lands_nothing_and_says_where():
    git = InMemoryLanding(
        changes=[CommitChange(ADDS, "config.py", STRIPE_BYTES, (b"",))]
    )

    result = await Lander(git, scan=scan(STRIPE)).land(SPEC)

    assert result == LandResult(
        "main", secrets_found=(SecretFound("STRIPE_KEY", ADDS[:12], "config.py"),)
    )
    assert git.calls == [
        ("current_branch", PROJECT),
        ("uncommitted", CHECKOUT),
        ("changes", CHECKOUT, "main", BRANCH),
    ]


async def test_a_clean_branch_is_scanned_then_lands():
    git = InMemoryLanding(
        changes=[
            CommitChange(ADDS, "config.py", b"KEY = os.environ['STRIPE_KEY']", (b"",))
        ]
    )

    result = await Lander(git, scan=scan(STRIPE)).land(SPEC)

    assert result.commit == "c0ffee" and result.secrets_found == ()
    assert [call[0] for call in git.calls][:4] == [
        "current_branch",
        "uncommitted",
        "changes",
        "rebase",
    ]


async def test_without_secrets_nothing_is_scanned():
    git = InMemoryLanding(
        changes=[CommitChange(ADDS, "config.py", STRIPE_BYTES, (b"",))]
    )

    await Lander(git).land(SPEC)

    assert "changes" not in [call[0] for call in git.calls]


def test_a_land_spec_carries_no_secret():
    assert "secrets" not in {field.name for field in dataclasses.fields(SPEC)}


PARENT_SPEC = LandSpec(7, 1, FAMILY_BRANCH, "main", opens=True)


async def test_a_parent_s_family_branch_opens_its_checkout_before_anything_else_reads_it():
    git = InMemoryLanding()

    result = await Lander(git).land(PARENT_SPEC)

    assert git.calls[:3] == [
        ("current_branch", PROJECT),
        ("open_checkout", PROJECT, PARENT, FAMILY_BRANCH),
        ("uncommitted", PARENT),
    ]
    assert git.calls[-1] == ("clean_up", PROJECT, PARENT, FAMILY_BRANCH, "main")
    assert result.commit == "c0ffee"


async def test_a_family_branch_that_can_t_open_its_checkout_lands_nothing_and_isn_t_a_git_refusal():
    class Held(InMemoryLanding):
        async def open_checkout(self, project, checkout, branch):
            self._step("open_checkout", project, checkout, branch)
            raise LandingFailed(
                f"{branch} is checked out in the project's checkout: check out another branch there, then Retry."
            )

    git = Held()

    with pytest.raises(
        LandingFailed, match="checked out in the project's checkout"
    ) as failure:
        await Lander(git).land(LandSpec(7, 1, "work/7-x", "main", opens=True))

    assert not isinstance(failure.value, GitRefused)
    # Its branch is there, held elsewhere: not a landing that went through, so nothing looks for one.
    assert [call[0] for call in git.calls] == ["current_branch", "open_checkout"]


async def test_a_task_s_own_checkout_is_never_opened_to_land():
    git = InMemoryLanding()

    await Lander(git).land(SPEC)

    assert "open_checkout" not in [call[0] for call in git.calls]


async def test_a_parent_s_family_branch_is_opened_before_the_whole_job_is_scanned_and_a_secret_lands_nothing():
    """The scan reads the checkout the landing opens, never one that isn't there."""
    git = InMemoryLanding(
        changes=[CommitChange(ADDS, "config.py", STRIPE_BYTES, (b"",))]
    )

    result = await Lander(git, scan=scan(STRIPE)).land(PARENT_SPEC)

    assert result == LandResult(
        "main", secrets_found=(SecretFound("STRIPE_KEY", ADDS[:12], "config.py"),)
    )
    assert git.calls == [
        ("current_branch", PROJECT),
        ("open_checkout", PROJECT, PARENT, FAMILY_BRANCH),
        ("uncommitted", PARENT),
        ("changes", PARENT, "main", FAMILY_BRANCH),
    ]


# New branches


@pytest.mark.parametrize("checked_out", ["main", NEW])
async def test_a_new_branch_lands_then_is_pushed_with_an_upstream_and_its_pull_request_link(
    checked_out,
):
    git = InMemoryLanding(branch=checked_out)

    result = await Lander(git).land(NEW_SPEC)

    assert ("push_new", PROJECT, NEW, "main") in git.calls
    assert "push" not in [call[0] for call in git.calls]
    assert git.calls[-1] == ("clean_up", PROJECT, CHECKOUT, BRANCH, NEW)
    assert (result.base, result.pushed_to, result.pull_request, result.unpushed) == (
        NEW,
        f"origin/{NEW}",
        LINK,
        None,
    )


async def test_a_new_branch_with_no_remote_lands_in_the_project_s_checkout_and_says_why():
    why = f"The project has no remote to push {NEW} to: it stays in the project's checkout."
    git = InMemoryLanding(pushed=BranchPush(None, unpushed=why))

    result = await Lander(git).land(NEW_SPEC)

    assert (result.commit, result.pushed_to, result.pull_request, result.unpushed) == (
        "c0ffee",
        None,
        None,
        why,
    )
    assert git.calls[-1][0] == "clean_up"


async def test_a_new_branch_s_rejected_push_puts_it_back_where_it_was():
    git = InMemoryLanding(fail="push_new")

    with pytest.raises(GitRefused, match="push_new failed"):
        await Lander(git).land(NEW_SPEC)

    assert git.calls[-2:] == [
        ("push_new", PROJECT, NEW, "main"),
        ("move_back", PROJECT, NEW, "c0ffee", "be4e00"),
    ]


async def test_a_new_branch_s_landing_found_unpushed_is_pushed_with_an_upstream_by_the_retry():
    git = InMemoryLanding(
        gone="uncommitted", earlier=LandResult(NEW, "c0ffee", None, onto="0dd5")
    )

    result = await Lander(git).land(NEW_SPEC)

    assert result == LandResult(
        NEW, "c0ffee", f"origin/{NEW}", onto="0dd5", pull_request=LINK
    )
    assert [call[0] for call in git.calls[-3:]] == [
        "landed_before",
        "push_new",
        "clean_up",
    ]


@pytest.mark.parametrize(
    ("kept", "link", "note"),
    [
        (BranchPush(f"origin/{NEW}", LINK), LINK, None),
        (BranchPush(f"origin/{NEW}"), None, None),  # the remote printed none
        (
            None,
            None,
            (
                f"{NEW} was pushed to origin/{NEW} before the work service heard back, and its pull request link wasn't "
                "kept: open the pull request from the forge."
            ),
        ),
    ],
)
async def test_a_new_branch_s_landing_found_pushed_keeps_the_pull_request_link_its_push_printed(
    kept, link, note
):
    """The retry of a landing pushed unheard (a slow pre-push hook) must not lose the link."""
    git = InMemoryLanding(
        gone="uncommitted",
        earlier=LandResult(NEW, "c0ffee", f"origin/{NEW}", onto="0dd5"),
        pushed_before=kept,
    )

    result = await Lander(git).land(NEW_SPEC)

    assert result == LandResult(
        NEW, "c0ffee", f"origin/{NEW}", onto="0dd5", pull_request=link, unpushed=note
    )
    assert [call[0] for call in git.calls[-3:]] == [
        "landed_before",
        "pushed_new",
        "clean_up",
    ]
    # A branch it didn't make has no link to look for.
    plain = InMemoryLanding(
        gone="uncommitted",
        earlier=LandResult("main", "c0ffee", "origin/main", onto="0dd5"),
    )
    assert (await Lander(plain).land(SPEC)).pull_request is None
    assert "pushed_new" not in [call[0] for call in plain.calls]


async def test_discarding_a_new_branch_s_work_drops_the_branch_when_it_holds_none():
    git = InMemoryLanding()
    why = f"{NEW} has commits main doesn't have: the work service kept it."
    kept = InMemoryLanding(kept=why)
    discarding = DiscardSpec(12, 1, BRANCH, NEW, new_branch=True)

    assert await Lander(git).discard(discarding) == DiscardResult()
    assert await Lander(kept).discard(discarding) == DiscardResult(why)
    assert git.calls == [
        ("discard", PROJECT, CHECKOUT, BRANCH),
        ("drop_new_branch", PROJECT, NEW),
    ]
    # A branch it didn't make is left alone.
    plain = InMemoryLanding()
    assert await Lander(plain).discard(DiscardSpec(12, 1, BRANCH, "main")) == (
        DiscardResult()
    )
    assert plain.calls == [("discard", PROJECT, CHECKOUT, BRANCH)]


# Pushing a task's branch for its pull request

PUSH = PushSpec(12, 1, BRANCH, "main")
TOKEN = ("TOKEN", "hunter2")


async def test_a_branch_is_pushed_as_itself_to_the_remote_its_base_tracks_with_an_upstream_the_first_time():
    git = InMemoryLanding()

    result = await Lander(git).push(PUSH)

    assert result == PushResult("origin", BRANCH, "main", "fe11ed")
    assert git.calls == [
        ("push_target", PROJECT, "main"),
        ("fetch_target", PROJECT, "origin", "main"),
        ("remote_has", PROJECT, "origin", "main"),
        ("ahead", PROJECT, BRANCH, ("refs/remotes/origin/main", "refs/heads/main")),
        ("push_branch", PROJECT, "origin", BRANCH, BRANCH, None),
    ]


async def test_the_base_is_the_branch_the_remote_calls_it_and_a_return_pushes_against_the_commit_pushed_last():
    git = InMemoryLanding(target=("upstream", "release-2"))

    result = await Lander(git).push(
        dataclasses.replace(PUSH, base="release", head="12-fix-login", lease="abc123")
    )

    assert result == PushResult("upstream", "12-fix-login", "release-2", "fe11ed")
    assert git.calls[-1] == (
        "push_branch",
        PROJECT,
        "upstream",
        BRANCH,
        "12-fix-login",
        "abc123",
    )


async def test_the_values_of_the_projects_secrets_stop_the_push_before_anything_is_pushed():
    """The remote's target is fetched first: the scan reads it as it is now."""
    git = InMemoryLanding(
        changes=[CommitChange("a" * 40, "app.py", b"key = fake-stripe-123\n")]
    )

    result = await Lander(git, scan=scan(("STRIPE_KEY", "fake-stripe-123"))).push(PUSH)

    assert result == PushResult(
        secrets_found=(SecretFound("STRIPE_KEY", "a" * 12, "app.py"),)
    )
    assert [call[0] for call in git.calls] == [
        "push_target",
        "fetch_target",
        "head",
        "changes",
    ]
    assert git.calls[-1] == ("changes", PROJECT, "refs/remotes/origin/main", BRANCH)


async def test_a_push_scans_and_counts_against_the_same_remote_branch_fetched_first():
    """The count and the scan read one branch, the remote's target as fetched now, even for a base that tracks no
    remote branch."""
    git = InMemoryLanding(target=("upstream", "release-2"))

    await Lander(git, scan=scan(TOKEN)).push(dataclasses.replace(PUSH, base="release"))

    names = [call[0] for call in git.calls]
    assert names.index("fetch_target") < names.index("changes") < names.index("ahead")
    assert ("changes", PROJECT, "refs/remotes/upstream/release-2", BRANCH) in git.calls
    assert (
        "ahead",
        PROJECT,
        BRANCH,
        ("refs/remotes/upstream/release-2", "refs/heads/release"),
    ) in git.calls


async def test_a_project_without_a_remote_scans_against_its_base():
    git = InMemoryLanding(target=None)

    await Lander(git, scan=scan(TOKEN)).push(PUSH)

    assert [call[0] for call in git.calls] == ["push_target", "changes"]
    assert git.calls[-1] == ("changes", PROJECT, "main", BRANCH)


async def test_clean_commits_pass_the_scan():
    git = InMemoryLanding(changes=[CommitChange("a" * 40, "app.py", b"key = 1\n")])

    result = await Lander(git, scan=scan(("STRIPE_KEY", "fake-stripe-123"))).push(PUSH)

    assert result.commit == "fe11ed"


async def test_a_project_without_a_remote_pushes_nothing_and_says_so():
    git = InMemoryLanding(target=None)

    result = await Lander(git).push(PUSH)

    assert result.commit is None and "no remote" in (result.unpushed or "")
    assert [call[0] for call in git.calls] == ["push_target"]


async def test_a_base_the_remote_lacks_pushes_nothing_and_says_which():
    git = InMemoryLanding(target=("origin", "release"), remote_has=False)

    result = await Lander(git).push(PUSH)

    assert result.unpushed == (
        "`release` isn't on `origin`: push it there first, or choose a target the remote has."
    )
    assert [call[0] for call in git.calls] == [
        "push_target",
        "fetch_target",
        "remote_has",
    ]


async def test_a_branch_with_no_commits_ahead_pushes_nothing_and_names_what_it_was_compared_against():
    git = InMemoryLanding(target=("upstream", "release-2"), ahead=(0, "be4e00"))

    result = await Lander(git).push(
        dataclasses.replace(PUSH, base="release", lease="abc123")
    )

    # The forge would refuse a pull request that holds nothing.
    assert result == PushResult(
        "upstream", base="release-2", nothing="be4e00",
        unpushed="No commits ahead of release-2: nothing to land, so no pull request.",
    )  # fmt: skip
    assert git.calls == [
        ("push_target", PROJECT, "release"),
        ("fetch_target", PROJECT, "upstream", "release-2"),
        ("remote_has", PROJECT, "upstream", "release-2"),
        (
            "ahead",
            PROJECT,
            BRANCH,
            ("refs/remotes/upstream/release-2", "refs/heads/release"),
        ),
    ]


@pytest.mark.parametrize(
    "failure",
    [GitRefused("origin can't be reached."), GitTimedOut("git didn't answer in 60 s.")],
)
async def test_a_target_that_cannot_be_fetched_is_counted_as_last_fetched(failure):
    class Git(InMemoryLanding):
        async def fetch_target(self, project, remote, branch, timeout=None):
            self._step("fetch_target", project, remote, branch)
            assert timeout == 60.0
            raise failure

    git = Git(ahead=(0, "be4e00"))

    result = await Lander(git).push(PUSH)

    assert result.nothing == "be4e00" and result.commit is None
    assert [call[0] for call in git.calls] == [
        "push_target",
        "fetch_target",
        "remote_has",
        "ahead",
    ]


async def test_an_empty_branch_with_work_that_is_not_committed_is_refused_not_found_empty():
    git = InMemoryLanding(uncommitted=("scratch.py",), ahead=(0, "be4e00"))

    with pytest.raises(GitRefused, match="scratch.py"):
        await Lander(git).push(dataclasses.replace(PUSH, clean=True))

    assert "ahead" not in [call[0] for call in git.calls]


async def test_the_remote_s_refusal_of_the_push_is_a_git_refusal():
    git = InMemoryLanding(fail="push_branch")

    with pytest.raises(GitRefused, match="push_branch failed"):
        await Lander(git).push(PUSH)


async def test_a_checkout_with_work_that_is_not_committed_is_refused_before_anything_is_pushed_for_a_merge():
    git = InMemoryLanding(uncommitted=("scratch.py",))

    with pytest.raises(GitRefused, match="scratch.py"):
        await Lander(git).push(dataclasses.replace(PUSH, clean=True))

    assert git.calls == [("uncommitted", CHECKOUT)]
    # A push for QA looks at no checkout.
    assert (
        await Lander(InMemoryLanding(uncommitted=("scratch.py",))).push(PUSH)
    ).commit == "fe11ed"


async def test_a_checkout_gone_is_nothing_uncommitted_for_a_merge():
    """A family branch nobody opened a checkout for has nothing to lose there."""
    git = InMemoryLanding(gone="uncommitted")

    assert (
        await Lander(git).push(dataclasses.replace(PUSH, clean=True))
    ).commit == "fe11ed"


async def test_a_new_branch_is_pushed_over_what_was_pushed_at_qa_with_the_lease_landing_carries():
    seen = []

    class Git(InMemoryLanding):
        async def push_new(self, project, branch, made_from, lease=None):
            seen.append(lease)
            return await super().push_new(project, branch, made_from, lease)

    await Lander(Git()).land(dataclasses.replace(NEW_SPEC, lease="abc123"))
    await Lander(Git()).land(NEW_SPEC)

    assert seen == ["abc123", None]


# Bringing the project's checkout up to date once the forge merged the pull request

MERGED = MergedSpec(12, 1, BRANCH, "main", head=BRANCH, merged="c0ffee")


async def test_a_merged_pull_request_fetches_the_target_fast_forwards_the_local_one_and_removes_the_branch_everywhere():
    git = InMemoryLanding(range=("0dd5", "c0ffee"))

    result = await Lander(git).merged(MERGED)

    assert result == MergedResult("c0ffee", "0dd5", "origin/main")
    assert git.calls == [
        ("unmerged_work", PROJECT, CHECKOUT, BRANCH, "c0ffee"),
        ("push_target", PROJECT, "main"),
        ("fetch_target", PROJECT, "origin", "main"),
        ("merged_range", PROJECT, "refs/remotes/origin/main", BRANCH),
        ("bring_up", PROJECT, "main", "refs/remotes/origin/main"),
        ("clean_up_merged", PROJECT, CHECKOUT, BRANCH),
        ("delete_remote_branch", PROJECT, "origin", BRANCH),
    ]


async def test_commits_not_found_on_the_target_leave_the_head_it_has_for_the_merged_commit():
    git = InMemoryLanding(range=(None, None))

    assert await Lander(git).merged(MERGED) == MergedResult(
        "7a2ge7", None, "origin/main"
    )


async def test_commits_that_cannot_be_looked_for_leave_the_head_it_has_and_do_not_fail_the_merge():
    git = InMemoryLanding(fail="merged_range")

    assert await Lander(git).merged(MERGED) == MergedResult(
        "7a2ge7", None, "origin/main"
    )
    assert [call[0] for call in git.calls[-2:]] == [
        "clean_up_merged",
        "delete_remote_branch",
    ]


async def test_a_local_target_that_cannot_fast_forward_is_a_note_and_the_rest_still_happens():
    class Git(InMemoryLanding):
        async def bring_up(self, project, base, ref):
            raise GitRefused(
                "main has commits the remote doesn't, so it can't fast-forward."
            )

    git = Git()

    result = await Lander(git).merged(MERGED)

    assert result.commit == "c0ffee" and result.pushed_to == "origin/main"
    assert result.note is not None
    assert "main in the project's checkout is behind origin/main" in result.note
    assert "can't fast-forward" in result.note
    assert [call[0] for call in git.calls[-2:]] == [
        "clean_up_merged",
        "delete_remote_branch",
    ]


async def test_a_remote_copy_that_stays_is_a_note():
    git = InMemoryLanding(stayed=f"Couldn't delete origin/{BRANCH}: protected.")

    assert (await Lander(git).merged(MERGED)).note == (
        f"Couldn't delete origin/{BRANCH}: protected."
    )


async def test_a_merge_without_a_remote_only_cleans_up_here_and_says_so():
    git = InMemoryLanding(target=None)

    result = await Lander(git).merged(MERGED)

    assert result.commit is None and "no remote" in (result.note or "")
    assert [call[0] for call in git.calls] == [
        "unmerged_work",
        "push_target",
        "clean_up_merged",
    ]


async def test_a_target_that_cannot_be_fetched_changes_nothing():
    git = InMemoryLanding(fail="fetch_target")

    with pytest.raises(GitRefused, match="fetch_target failed"):
        await Lander(git).merged(MERGED)

    assert "clean_up_merged" not in [call[0] for call in git.calls]


async def test_no_remote_branch_is_deleted_when_the_pull_request_did_not_come_from_one():
    git = InMemoryLanding()

    await Lander(git).merged(dataclasses.replace(MERGED, head=None))

    assert "delete_remote_branch" not in [call[0] for call in git.calls]


async def test_work_the_merged_pull_request_does_not_hold_stops_everything_before_anything_is_touched():
    git = InMemoryLanding(unmerged="1 commit it didn't merge")

    assert await Lander(git).merged(MERGED) == MergedResult(
        unmerged="1 commit it didn't merge"
    )

    assert [call[0] for call in git.calls] == ["unmerged_work"]


async def test_a_lease_goes_with_the_deletion_of_the_remote_branch_when_nothing_merged():
    why = f"origin/{BRANCH} stays: it has commits the work service didn't push there."
    git = InMemoryLanding(range=(None, None), stayed=why)

    result = await Lander(git).merged(
        dataclasses.replace(MERGED, merged="be4e00", lease="fe11ed")
    )

    assert git.calls[-1] == (
        "delete_remote_branch",
        PROJECT,
        "origin",
        BRANCH,
        "fe11ed",
    )
    assert result.note == why


async def test_a_remote_that_fails_when_the_branch_is_deleted_is_a_note_not_a_failed_landing():
    class Git(InMemoryLanding):
        async def delete_remote_branch(self, project, remote, head, lease=None):
            raise GitRefused("origin can't be reached.")

    result = await Lander(Git()).merged(MERGED)

    assert result.commit == "c0ffee" and result.unmerged is None
    assert result.note == f"Couldn't delete origin/{BRANCH}: origin can't be reached."


# Bringing the base up to date before a landing


def updates(git, outcome=None):
    """The step, recording into the same `calls` as the git adapter."""
    if outcome is None:
        return InMemoryBaseUpdates(git.calls)
    return InMemoryBaseUpdates(git.calls, outcome)


async def test_the_base_is_brought_up_to_date_before_the_secret_scan_and_the_rebase():
    git = InMemoryLanding()

    await Lander(git, updates=updates(git), scan=scan(TOKEN)).land(SPEC)

    names = [call[0] for call in git.calls]
    assert (
        names.index("bring_up_to_date") < names.index("changes") < names.index("rebase")
    )
    assert git.calls[names.index("bring_up_to_date")] == (
        "bring_up_to_date",
        PROJECT,
        "main",
    )


async def test_the_base_the_project_s_checkout_does_not_have_checked_out_is_brought_up_to_date_too():
    git = InMemoryLanding(branch="spike")

    await Lander(git, updates=updates(git)).land(SPEC)

    assert ("bring_up_to_date", PROJECT, "main") in git.calls


@pytest.mark.parametrize(
    "outcome",
    [
        BaseUpdate(
            BaseState.COULD_NOT,
            "origin/main",
            "be4e00",
            "the fetch failed: Could not resolve host: github.com",
        ),
        BaseUpdate(
            BaseState.COULD_NOT,
            "origin/main",
            "be4e00",
            "it has diverged: each has commits the other lacks.",
        ),
        BaseUpdate(BaseState.NOTHING_TO_DO),
        RuntimeError("boom"),
    ],
    ids=["unreachable", "diverged", "tracks none", "a bug"],
)
async def test_a_base_that_could_not_be_brought_up_to_date_lands_as_it_would_have_and_says_nothing(
    outcome,
):
    plain, updating = InMemoryLanding(), InMemoryLanding()

    expected = await Lander(plain).land(SPEC)
    result = await Lander(updating, updates=updates(updating, outcome)).land(SPEC)

    assert result == expected
    assert [call for call in updating.calls if call[0] != "bring_up_to_date"] == (
        plain.calls
    )


async def test_a_push_the_remote_rejects_anyway_still_fails_the_landing_for_the_landing_agent():
    git = InMemoryLanding(fail="push")

    with pytest.raises(GitRefused, match="push failed"):
        await Lander(git, updates=updates(git)).land(SPEC)

    assert ("bring_up_to_date", PROJECT, "main") in git.calls


async def test_a_conflict_after_the_update_is_reported_as_before():
    git = InMemoryLanding(conflicts=("app.py",))

    result = await Lander(git, updates=updates(git)).land(SPEC)

    assert result == LandResult("main", conflicts=("app.py",))


async def test_a_checkout_with_changes_that_are_not_committed_is_refused_before_anything_is_fetched():
    git = InMemoryLanding(uncommitted=("login.py",))

    with pytest.raises(GitRefused):
        await Lander(git, updates=updates(git)).land(SPEC)

    assert "bring_up_to_date" not in [call[0] for call in git.calls]


async def test_a_landing_found_gone_is_not_brought_up_to_date():
    git = InMemoryLanding(gone="uncommitted", earlier=EARLIER)

    await Lander(git, updates=updates(git)).land(SPEC)

    assert "bring_up_to_date" not in [call[0] for call in git.calls]


async def test_a_pull_request_s_push_and_merge_bring_nothing_up_to_date_here():
    git = InMemoryLanding()
    lander = Lander(git, updates=updates(git))

    await lander.push(PUSH)
    await lander.merged(MERGED)

    assert "bring_up_to_date" not in [call[0] for call in git.calls]


# Landing onto the remote's base: a base that tracks a remote branch is landed on there, then the local one follows
# when it can.

TRACKED = ("origin", "main")
REMOTE = "refs/remotes/origin/main"


def on_remote(**options) -> InMemoryLanding:
    return InMemoryLanding(**{"tracked": TRACKED, **options})


@pytest.mark.parametrize("checked_out", ["main", "spike"])
async def test_a_base_that_tracks_a_remote_branch_is_landed_on_there_from_the_checkout_then_the_local_one_follows(
    checked_out,
):
    git = on_remote(branch=checked_out)

    result = await Lander(git).land(SPEC)

    assert git.calls == [
        ("current_branch", PROJECT),
        ("fetch_target", PROJECT, "origin", "main"),
        ("uncommitted", CHECKOUT),
        ("landed_before", PROJECT, BRANCH, "main"),
        ("head", PROJECT, REMOTE),
        ("rebase", CHECKOUT, "0dd5"),
        ("head", CHECKOUT, "HEAD"),
        ("mark_landing", PROJECT, BRANCH, "origin/main", "0dd5", "c0ffee"),
        ("push_landed", CHECKOUT, "origin", "main", "HEAD"),
        ("follow", PROJECT, "main", "c0ffee"),
        ("clean_up", PROJECT, CHECKOUT, BRANCH, REMOTE),
    ]
    # Its work is the commits between the remote branch it was rebased onto and the commit that landed.
    assert result == LandResult("main", "c0ffee", "origin/main", onto="0dd5")


async def test_the_remote_branch_is_the_one_the_base_tracks_under_its_own_name():
    git = on_remote(tracked=("upstream", "trunk"))

    result = await Lander(git).land(SPEC)

    assert ("push_landed", CHECKOUT, "upstream", "trunk", "HEAD") in git.calls
    assert git.calls[-1] == (
        "clean_up",
        PROJECT,
        CHECKOUT,
        BRANCH,
        "refs/remotes/upstream/trunk",
    )
    assert result.pushed_to == "upstream/trunk"


LANDED = "Landed on origin/main (c0ffee). main in the project's checkout"


@pytest.mark.parametrize(
    ("follow", "note"),
    [
        (
            BaseFollow("def5678aa", in_the_way=("README.md",)),
            (
                f"{LANDED} stays at def5678: uncommitted files in the project's checkout are in the way: README.md. Update "
                "it there with `git pull --ff-only` once they're out of the way."
            ),
        ),
        (
            BaseFollow(
                "def5678aa",
                own=("b93375b Empty first commit", "a1b2c3d Fix"),
                own_count=2,
            ),
            (
                f"{LANDED} stays at def5678: it has 2 commits origin/main lacks (b93375b Empty first commit, a1b2c3d Fix). "
                "Put them on top with `git pull --rebase` (with main checked out there), or push them. Nothing local is "
                "lost."
            ),
        ),
        (
            BaseFollow("def5678aa", own=("b93375b Empty first commit",), own_count=4),
            (
                f"{LANDED} stays at def5678: it has 4 commits origin/main lacks (b93375b Empty first commit, ...). Put them "
                "on top with `git pull --rebase` (with main checked out there), or push them. Nothing local is lost."
            ),
        ),
        (
            BaseFollow(
                "def5678aa",
                in_the_way=("README.md",),
                own=("b93375b Empty first commit",),
                own_count=1,
            ),
            (
                f"{LANDED} stays at def5678: it has 1 commit origin/main lacks (b93375b Empty first commit), and "
                "uncommitted files in the project's checkout are in the way: README.md. Put them on top with `git pull "
                "--rebase` once the files are out of the way (with main checked out there), or push them. Nothing local is "
                "lost."
            ),
        ),
        (
            BaseFollow("def5678aa", elsewhere="web-main"),
            (
                f"{LANDED} stays at def5678: it is checked out in another checkout, web-main. Update it there with `git "
                "pull --ff-only`."
            ),
        ),
        (
            BaseFollow("def5678aa", refused="cannot lock ref 'refs/heads/main'."),
            f"{LANDED} stays at def5678: cannot lock ref 'refs/heads/main'. Update it there with `git pull --ff-only`.",
        ),
        (
            BaseFollow(None, missing=True),
            f"{LANDED} wasn't updated: the project's checkout has no branch main.",
        ),
    ],
    ids=[
        "in the way",
        "own commits",
        "more own commits",
        "own commits and files in the way",
        "elsewhere",
        "refused",
        "gone",
    ],
)
async def test_a_local_base_that_can_t_follow_leaves_the_landing_landed_with_a_note_saying_why_and_how(
    follow, note
):
    git = on_remote(follow=follow)

    result = await Lander(git).land(SPEC)

    assert (result.commit, result.pushed_to, result.note) == (
        "c0ffee",
        "origin/main",
        note,
    )
    # The remote branch holds the work: nothing local is lost.
    assert git.calls[-1][0] == "clean_up"


async def test_a_local_base_the_project_s_checkout_doesn_t_have_checked_out_is_updated_with_a_fetch_into_it_not_a_pull():
    """A pull would move the checked-out branch, not the base."""
    git = on_remote(
        branch="spike",
        follow=BaseFollow("def5678aa", refused="cannot lock ref 'refs/heads/main'."),
    )

    result = await Lander(git).land(SPEC)

    assert result.note == (
        f"{LANDED} stays at def5678: cannot lock ref 'refs/heads/main'. Update it there with `git fetch origin "
        "main:main`."
    )


async def test_git_failing_after_the_push_leaves_the_task_landed_with_a_note_saying_why():
    """The work is on the remote: a failed landing would send a landing agent for nothing."""
    git = on_remote(fail="follow")

    result = await Lander(git).land(SPEC)

    assert (result.commit, result.pushed_to) == ("c0ffee", "origin/main")
    assert result.note == (
        f"{LANDED} wasn't updated: follow failed Update it there with `git pull --ff-only`."
    )
    assert git.calls[-1] == ("clean_up", PROJECT, CHECKOUT, BRANCH, REMOTE)


CANT_REMOVE = "The work service couldn't remove the task's checkout and branch:"


async def test_git_failing_to_clean_up_after_the_push_leaves_the_task_landed_with_a_note_saying_how():
    """Removing the checkout was refused (a busy file, say). The work is on the remote branch."""
    git = on_remote(fail="clean_up")

    result = await Lander(git).land(SPEC)

    assert (result.commit, result.pushed_to, result.onto) == (
        "c0ffee",
        "origin/main",
        "0dd5",
    )
    assert result.note == (
        f"{CANT_REMOVE} clean_up failed. Its work is on origin/main, so remove its checkout, and the branch with "
        f"`git branch -D {BRANCH}` in the project's checkout."
    )


async def test_a_branch_the_remote_branch_lacks_at_the_clean_up_fails_the_landing_and_says_nothing_to_delete():
    """An agent committed in the checkout after the push. The clean-up keeps the branch (NotLanded), and the landing
    fails, so a Retry lands that commit. No note tells to delete it."""

    class Git(InMemoryLanding):
        async def clean_up(self, project, checkout, branch, base):
            self._step("clean_up", project, checkout, branch, base)
            raise NotLanded(
                f"{branch} isn't in {base}: the work service keeps it, and its checkout."
            )

    git = Git(tracked=TRACKED)

    with pytest.raises(NotLanded, match="the work service keeps it"):
        await Lander(git).land(SPEC)

    assert ("push_landed", CHECKOUT, "origin", "main", "HEAD") in git.calls


async def test_a_clean_up_note_for_a_branch_with_nothing_to_land_says_nothing_was_pushed():
    """No push, so the remote branch had all of it already. git's reason ends with a full stop of its own."""
    git = on_remote(fail="clean_up", heads={"HEAD": "0dd5"})

    result = await Lander(git).land(SPEC)

    assert (result.commit, result.onto) == ("0dd5", "0dd5")
    assert result.note is not None and result.note.startswith(
        f"{CANT_REMOVE} clean_up failed. It had nothing to land (origin/main held all of it already), so remove its "
        "checkout"
    )


async def test_both_notes_come_when_the_local_base_stays_and_the_clean_up_fails():
    class Git(InMemoryLanding):
        async def clean_up(self, project, checkout, branch, base):
            self._step("clean_up", project, checkout, branch, base)
            raise WorkGone("removing the checkout failed: Device or resource busy")

    git = Git(
        tracked=TRACKED, follow=BaseFollow("def5678aa", in_the_way=("README.md",))
    )

    result = await Lander(git).land(SPEC)

    assert result.note is not None
    assert result.note.startswith(f"{LANDED} stays at def5678: uncommitted files")
    assert f"{CANT_REMOVE} removing the checkout failed" in result.note


async def test_a_follow_that_fails_with_no_git_refusal_is_a_note_too():
    class Git(InMemoryLanding):
        async def follow(self, project, base, commit):
            self._step("follow", project, base, commit)
            raise LandingFailed("The project's checkout is gone.")

    result = await Lander(Git(tracked=TRACKED)).land(SPEC)

    assert (result.commit, result.pushed_to) == ("c0ffee", "origin/main")
    assert result.note is not None
    assert (
        "main in the project's checkout wasn't updated: The project's checkout is gone."
        in result.note
    )


async def test_a_local_base_an_earlier_try_moved_before_its_push_was_rejected_is_told_its_commits_landed():
    """An earlier try fast-forwarded the checked-out main to the task's work, then the remote rejected the push. The
    retry lands it on the remote, rebased: main's commits the remote lacks are the task's own, not work to push."""
    moved = LandResult("main", "be4e00c1", None, onto="0dd5")
    git = on_remote(
        earlier=moved,
        follow=BaseFollow("be4e00c1", own=("be4e00c Fix login",), own_count=1),
    )

    result = await Lander(git).land(SPEC)

    assert ("push_landed", CHECKOUT, "origin", "main", "HEAD") in git.calls
    assert result.note == (
        f"{LANDED} stays at be4e00c: a try before this one moved it there, then the remote rejected that try's push. "
        "The commit origin/main lacks there is this task's own, landed now as c0ffee. Don't push it. Update main "
        "with `git pull --rebase` (with main checked out there): git leaves out the commits that landed."
    )


async def test_a_local_base_moved_on_since_an_earlier_try_gets_the_usual_note():
    moved = LandResult("main", "be4e00c1", None, onto="0dd5")
    git = on_remote(
        earlier=moved, follow=BaseFollow("f00dfeed", own=("f00dfee Mine",), own_count=2)
    )

    result = await Lander(git).land(SPEC)

    assert (
        result.note is not None
        and "it has 2 commits origin/main lacks (f00dfee Mine, ...)" in result.note
    )


async def test_a_local_base_that_followed_needs_no_note():
    assert (await Lander(on_remote()).land(SPEC)).note is None


async def test_a_push_the_remote_rejects_moves_nothing_local_and_sends_the_landing_agent():
    git = on_remote(fail="push_landed")

    with pytest.raises(GitRefused, match="push_landed failed"):
        await Lander(git).land(SPEC)

    assert git.calls[-1] == ("push_landed", CHECKOUT, "origin", "main", "HEAD")
    moved = {
        "fast_forward",
        "fast_forward_branch",
        "fast_forward_in",
        "push",
        "move_back",
        "follow",
        "clean_up",
        "bring_up",
    }
    assert not moved & {call[0] for call in git.calls}


@pytest.mark.parametrize("fail", ["fetch_target", "fetch_timed_out"])
async def test_a_fetch_that_fails_lands_on_the_remote_branch_last_fetched(fail):
    git = on_remote(fail=fail)

    result = await Lander(git).land(SPEC)

    assert result == LandResult("main", "c0ffee", "origin/main", onto="0dd5")
    assert ("push_landed", CHECKOUT, "origin", "main", "HEAD") in git.calls


async def test_a_remote_branch_never_fetched_whose_fetch_fails_lands_nothing_and_says_why():
    git = on_remote(fail="fetch_target", heads={REMOTE: GitRefused})

    with pytest.raises(GitRefused) as refused:
        await Lander(git).land(SPEC)

    assert str(refused.value) == (
        "origin/main was never fetched here, and fetching it failed: fetch_target failed Fetch it, then Retry."
    )
    assert "rebase" not in [call[0] for call in git.calls]


@pytest.mark.parametrize(
    "gone", ["uncommitted", None], ids=["checkout gone", "checkout there"]
)
async def test_a_landing_pushed_unheard_is_found_on_the_remote_branch_and_never_pushed_again(
    gone,
):
    """The service stopped waiting (a slow pre-push hook). The local base may not have moved, so the remote branch
    says it landed."""
    git = on_remote(
        gone=gone,
        earlier=EARLIER,
        follow=BaseFollow("def5678", in_the_way=("README.md",)),
    )

    result = await Lander(git).land(SPEC)

    assert (result.commit, result.pushed_to, result.onto) == (
        "c0ffee",
        "origin/main",
        "0dd5",
    )
    assert result.note is not None
    assert (
        "uncommitted files in the project's checkout are in the way: README.md"
        in result.note
    )
    assert git.calls[-3:] == [
        ("landed_before", PROJECT, BRANCH, "main"),
        ("follow", PROJECT, "main", "c0ffee"),
        ("clean_up", PROJECT, CHECKOUT, BRANCH, REMOTE),
    ]
    assert not {"rebase", "mark_landing", "push_landed", "push"} & {
        call[0] for call in git.calls
    }


async def test_a_landing_found_in_the_local_base_s_history_that_never_reached_the_remote_lands_from_its_checkout():
    """Moved locally by an earlier try, and never pushed: its checkout is there, so it lands as any other."""
    git = on_remote(earlier=dataclasses.replace(EARLIER, pushed_to=None))

    result = await Lander(git).land(SPEC)

    assert ("push_landed", CHECKOUT, "origin", "main", "HEAD") in git.calls
    assert result.pushed_to == "origin/main"


async def test_a_landing_found_unpushed_with_its_checkout_gone_pushes_its_commit_from_the_project_s_checkout():
    git = on_remote(
        gone="uncommitted", earlier=dataclasses.replace(EARLIER, pushed_to=None)
    )

    result = await Lander(git).land(SPEC)

    assert ("push_landed", PROJECT, "origin", "main", "c0ffee") in git.calls
    assert (result.commit, result.pushed_to) == ("c0ffee", "origin/main")


async def test_the_commits_the_remote_branch_lacks_are_scanned_and_a_secret_lands_nothing():
    found = CommitChange("a1b2c3d4e5f6a7b8", "config.py", b"KEY = 'hunter2'")
    git = on_remote(changes=[found])

    result = await Lander(git, scan=scan(TOKEN)).land(SPEC)

    assert result == LandResult(
        "main",
        secrets_found=(SecretFound("TOKEN", ADDS[:12], "config.py"),),
        against="origin/main",
    )
    assert ("changes", CHECKOUT, REMOTE, BRANCH) in git.calls
    assert not {"rebase", "push_landed"} & {call[0] for call in git.calls}


async def test_a_conflict_with_the_remote_branch_lands_nothing():
    git = on_remote(conflicts=["app.py"])

    # The builder rebases onto the remote branch: the local base may be behind it.
    assert await Lander(git).land(SPEC) == LandResult(
        "main", conflicts=("app.py",), against="origin/main"
    )
    assert git.calls[-1] == ("rebase", CHECKOUT, "0dd5")


async def test_a_branch_with_nothing_the_remote_lacks_lands_onto_itself_and_pushes_nothing():
    """Nothing to land. No push, so no pre-push hook runs for nothing."""
    git = on_remote(heads={"HEAD": "0dd5"})

    result = await Lander(git).land(SPEC)

    assert (result.onto, result.commit) == ("0dd5", "0dd5")
    assert not {"mark_landing", "push_landed"} & {call[0] for call in git.calls}
    # Nothing landed, so the local base has nothing to follow, and no note says where it stays.
    assert "follow" not in [call[0] for call in git.calls] and result.note is None
    assert git.calls[-1] == ("clean_up", PROJECT, CHECKOUT, BRANCH, REMOTE)


async def test_the_whole_job_lands_from_the_family_branch_onto_the_remote_branch_its_base_tracks():
    git = on_remote()

    await Lander(git).land(dataclasses.replace(SPEC, opens=True))

    assert git.calls[1:3] == [
        ("fetch_target", PROJECT, "origin", "main"),
        ("open_checkout", PROJECT, CHECKOUT, BRANCH),
    ]
    assert ("push_landed", CHECKOUT, "origin", "main", "HEAD") in git.calls


async def test_a_new_branch_lands_as_before_whatever_its_base_tracks():
    git = on_remote()

    await Lander(git).land(NEW_SPEC)

    assert ("push_new", PROJECT, NEW, "main") in git.calls
    assert not {"fetch_target", "push_landed", "follow"} & {
        call[0] for call in git.calls
    }


async def test_a_base_that_tracks_a_remote_branch_is_not_brought_up_to_date_first():
    git = on_remote()

    await Lander(git, updates=updates(git)).land(SPEC)

    assert "bring_up_to_date" not in [call[0] for call in git.calls]


async def test_a_pull_request_s_push_scans_what_the_remote_branch_of_its_base_lacks():
    git = on_remote()

    await Lander(git, scan=scan(TOKEN)).push(PUSH)

    assert ("changes", PROJECT, REMOTE, PUSH.branch) in git.calls


async def test_a_pull_request_s_push_scans_against_the_base_when_its_remote_branch_was_never_fetched():
    git = on_remote(heads={REMOTE: GitRefused})

    await Lander(git, scan=scan(TOKEN)).push(PUSH)

    assert ("changes", PROJECT, PUSH.base, PUSH.branch) in git.calls
