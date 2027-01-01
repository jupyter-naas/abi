import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_forges import (
    InMemoryForges,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_pull_request_repository import (
    InMemoryPullRequestRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_task_issues import (
    InMemoryTaskIssues,
)
from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    ForgeInfo,
    GitRefused,
    HeadNotReviewed,
    LandingFailed,
    LandingStatus,
    ProjectInfo,
    PullCheck,
    PullFailed,
    PullRequestChanged,
    PullRequestRecord,
    PullState,
    PullStatus,
    PushResult,
    PushSpec,
    Role,
    Run,
    RunRefused,
    RunStatus,
    SandboxUnreachable,
    SecretFound,
    SessionState,
    Summary,
    TaskInfo,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.runs.domain.pull_requests import (
    RECORD_LOST,
    PullRequestService,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)
STANDARD, SUBTASKS = seeded()
GITHUB = ForgeInfo("acme/web")
WEB = ProjectInfo(10, "web", "acme", (), workspace_id="acme", forge=GITHUB)
BRANCH = "work/12-fix-login"
COMMIT = "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d"
BUILD = Run(
    "b1", 12, 10, Role.BUILDS, AgentPreset("claude"), RunStatus.STOPPED, T0, "in_progress", "build",
    session_id="s1", branch=BRANCH, base="main",
)  # fmt: skip


class Tasks:
    def __init__(self, **fields):
        fields = {"description": "The login page forgets its user.", "stage": "qa", "workflow": STANDARD, "lands": True} | fields  # fmt: skip
        self.task_info = TaskInfo(12, 10, "Fix login", agents=(), choices={}, **fields)
        self.notes: list[str] = []
        self.sent_back: list[str] = []
        self.moves: list[tuple[str, str]] = []
        self.holds: list[tuple[int, str]] = []
        self.projects = [10]

    async def task(self, task_id):
        if task_id not in (12, 13):
            raise LookupError(task_id)
        if task_id == 12:
            return self.task_info
        return dataclasses.replace(self.task_info, id=13, project_id=11)

    async def project_ids(self):
        return list(self.projects)

    def change(self, **fields):
        self.task_info = dataclasses.replace(self.task_info, **fields)

    async def add_note(self, task_id, body):
        if self.task_info.archived:
            raise LookupError("archived")
        self.notes.append(body)

    async def send_back(self, task_id, column):
        if self.task_info.archived:
            raise LookupError("archived")
        self.sent_back.append(column)
        self.task_info = dataclasses.replace(self.task_info, stage=column)

    async def land_merged(self, task_id, column, expect, entered, note):
        self._still(expect, entered)
        self.notes.append(note)
        self.moves.append((expect, column))
        self.task_info = dataclasses.replace(self.task_info, stage=column)

    async def conflict_back(self, task_id, column, expect, entered, note):
        self._still(expect, entered)
        self.notes.append(note)
        self.sent_back.append(column)
        self.task_info = dataclasses.replace(self.task_info, stage=column)

    async def hold_merged(self, task_id, number, note, expect, entered):
        self._still(expect, entered)
        self.notes.append(note)
        self.holds.append((number, expect))

    def _still(self, expect, entered):
        if self.task_info.archived:
            raise LookupError("archived")
        if self.task_info.stage != expect or self.task_info.stage_since != entered:
            raise ValueError(f"#12 is no longer in {expect}.")


class Projects:
    def __init__(self, project=WEB):
        self.project_info = project

    async def project(self, project_id):
        return self.project_info


class Lander:
    """What carries out the push in git: it pushes what it is asked to, or answers as it is told to."""

    def __init__(self, result=None, fail=None):
        self.result = result
        self.fail = fail
        self.pushes: list[PushSpec] = []
        self.commit = COMMIT  # the head of the task's branch
        self.put: str | None = (
            None  # a new branch's head once the branch is put onto it; None: made at the branch
        )

    async def push(self, spec):
        self.pushes.append(spec)
        if self.fail is not None:
            raise self.fail
        if self.result is not None:
            return self.result
        if spec.pin is not None and self.commit != spec.pin:
            raise HeadNotReviewed(None, spec.pin, self.commit)
        commit = (self.put or self.commit) if spec.head else self.commit
        return PushResult(
            "origin",
            spec.head or spec.branch,
            spec.base,
            commit,
            branch_commit=self.commit,
        )


class Sessions:
    """The agent session service, as the refresh reads it: each session's state."""

    def __init__(self, states=None):
        self.states = dict(states or {})

    async def state(self, session_id):
        return self.states.get(session_id)


async def setup(*runs, tasks=None, project=WEB, lander=None, world=None, issues=None, landings=None, sessions=None, **fields):  # fmt: skip
    lander = lander or Lander()
    repository = InMemoryRunRepository()
    for run in runs or (BUILD,):
        await repository.save(run)
    tasks = tasks or Tasks(**fields)
    world = world or InMemoryForges()
    world.push(BRANCH, COMMIT)
    pulls = InMemoryPullRequestRepository()
    clock = SimpleNamespace(now=T0)
    service = PullRequestService(
        tasks, Projects(project), lander, repository, pulls, world, clock=lambda: clock.now, issues=issues, landings=landings, sessions=sessions,
    )  # fmt: skip
    changes = []
    service.on_change(lambda: changes.append(1))
    return SimpleNamespace(
        service=service, tasks=tasks, lander=lander, runs=repository, pulls=pulls, world=world, changes=changes,
        clock=clock,
    )  # fmt: skip


def restarted(w):
    """A restarted API: another service on the same stores and forge."""
    return PullRequestService(
        w.tasks, Projects(), Lander(), w.runs, w.pulls, w.world, clock=lambda: T0
    )  # fmt: skip


async def rebased(w, base):
    """The task's work lands on `base` now: its build says so."""
    build = await w.runs.get(BUILD.id)
    await w.runs.save(dataclasses.replace(build, base=base))


async def entered_qa(w, previous="security"):
    w.service.task_moved(12, "qa", previous)
    await w.service.settled()
    return await w.pulls.get(12)


# Entering the column


async def test_entering_qa_pushes_the_branch_and_opens_a_pull_request_into_the_target():
    w = await setup()

    record = await entered_qa(w)

    assert w.lander.pushes == [PushSpec(12, 10, BRANCH, "main", repository="acme/web")]
    [(_, forge, head, base, title, body)] = [
        call for call in w.world.calls if call[0] == "open_or_update"
    ]
    assert (forge, head, base, title) == (GITHUB, BRANCH, "main", "Fix login")
    assert body == "The login page forgets its user.\n\nTask #12"
    assert (record.number, record.state, record.head, record.base, record.head_commit) == (1, PullState.OPEN, BRANCH, "main", COMMIT)  # fmt: skip
    assert record.url == "https://forge.test/acme/web/pull/1"
    assert (record.pushed, record.pushed_head, record.forge, record.reason, record.failed) == (COMMIT, BRANCH, GITHUB, None, False)  # fmt: skip
    assert record.project_id == 10
    assert record.read_at == T0 and w.changes


async def test_the_body_is_the_summary_else_the_description_then_a_line_naming_the_task_and_nothing_else():
    w = await setup(summary=Summary("What changed.\n\n- The form.", "build"))
    await entered_qa(w)
    bare = await setup(description="")
    await entered_qa(bare)

    assert w.world.pull(1).body == "What changed.\n\n- The form.\n\nTask #12"
    assert bare.world.pull(1).body == "Task #12"


async def test_a_task_made_from_an_issue_of_the_pull_request_s_repository_closes_it_and_only_such_a_task():
    w = await setup(issues=InMemoryTaskIssues({12: ("acme/web", 7)}))
    await entered_qa(w)
    other = await setup(issues=InMemoryTaskIssues({12: ("acme/api", 7)}))
    await entered_qa(other)
    none = await setup(issues=InMemoryTaskIssues({13: ("acme/web", 7)}))
    await entered_qa(none)

    assert (
        w.world.pull(1).body
        == "The login page forgets its user.\n\nTask #12\nCloses #7"
    )
    assert other.world.pull(1).body == "The login page forgets its user.\n\nTask #12"
    assert none.world.pull(1).body == "The login page forgets its user.\n\nTask #12"


async def test_a_send_back_and_the_return_push_with_a_lease_and_update_the_same_pull_request():
    w = await setup()
    first = await entered_qa(w)
    w.tasks.change(title="Fix the login form")
    w.lander.commit = "feedfacecafe0123456789abcdef0123456789ab"
    w.world.push(BRANCH, w.lander.commit)

    w.service.task_moved(12, "in_progress", "qa")
    w.service.task_moved(12, "qa", "security")
    await w.service.settled()
    second = await w.pulls.get(12)

    assert [(spec.lease, spec.head) for spec in w.lander.pushes] == [(None, None), (COMMIT, None)]  # fmt: skip
    assert (second.number, second.url) == (first.number, first.url)
    assert second.pushed == w.lander.commit and second.head_commit == w.lander.commit
    assert w.world.pull(1).title == "Fix the login form"


async def test_a_value_of_a_secret_stops_the_pull_request_and_sends_the_task_back_to_its_builder():
    found = PushResult(secrets_found=(SecretFound("STRIPE_KEY", "c0ffee000001", "app.py"),))  # fmt: skip
    w = await setup(lander=Lander(found))

    record = await entered_qa(w)

    assert [(spec.project_id, spec.repository) for spec in w.lander.pushes] == [
        (10, "acme/web")
    ]
    assert w.world.calls == []  # nothing reached the forge
    assert w.tasks.sent_back == ["in_progress"]
    [note] = w.tasks.notes
    assert (
        "commit c0ffee000001 holds the value of STRIPE_KEY in `app.py`. The value is on the forge already, in "
        "branch work/12-fix-login: the agent pushed it before the scan" in note
    )
    assert "pull request #" not in note  # none was open
    assert "Rotate STRIPE_KEY first: give it a new value where it is issued" in note
    assert (
        "`git fetch`, then `git reset --soft $(git merge-base origin/main HEAD)`"
        in note
        and "push the branch (`git push --force-with-lease`)" in note
        and "`task.move review`" in note
    )
    assert "fake-stripe-value" not in note
    assert (
        record.number is None
        and "The work service sent the task back to its builder" in record.reason
    )


async def test_a_secret_found_after_a_send_back_keeps_the_pull_request_and_the_next_push_leases_against_what_was_pushed():
    found = PushResult(secrets_found=(SecretFound("STRIPE_KEY", "c0ffee000001", "app.py"),))  # fmt: skip
    w = await setup()
    first = await entered_qa(w)
    w.lander.result = found
    w.service.task_moved(12, "qa", "in_progress")
    await w.service.settled()

    stopped = await w.pulls.get(12)

    assert (stopped.number, stopped.url, stopped.state, stopped.forge) == (1, first.url, PullState.OPEN, GITHUB)  # fmt: skip
    assert (stopped.pushed, stopped.pushed_head) == (COMMIT, BRANCH)
    assert "The work service sent the task back to its builder" in stopped.reason and stopped.failed is False  # fmt: skip
    assert [r.task_id for r in await w.pulls.open_of_project(10)] == [12]  # still read
    w.lander.result = None
    w.lander.commit = "feedfacecafe0123456789abcdef0123456789ab"
    w.world.push(BRANCH, w.lander.commit)
    w.tasks.change(stage="qa")
    w.service.task_moved(
        12, "qa", "in_progress"
    )  # back in QA: the new head is the one reviewed now
    await w.service.settled()

    again = await w.pulls.get(12)

    assert [spec.lease for spec in w.lander.pushes] == [None, COMMIT, COMMIT]
    assert (again.number, again.reason, again.pushed) == (1, None, w.lander.commit)


async def test_turning_the_switch_off_or_landing_off_while_a_pull_request_is_open_keeps_it_with_the_reason():
    w = await setup()
    await entered_qa(w)
    w.tasks.change(lands=False)

    record = await w.service.open(12)

    assert (record.number, record.state, record.reason) == (1, PullState.OPEN, "Landing is off for this task: no pull request.")  # fmt: skip
    assert (record.pushed, record.forge) == (COMMIT, GITHUB)
    await w.service.refresh()
    assert (await w.pulls.get(12)).reason == "Landing is off for this task: no pull request."  # fmt: skip


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ({"parent_id": 5}, "Subtasks land on their family branch: no pull request."),
        ({"lands": False}, "Landing is off for this task: no pull request."),
    ],
)
async def test_a_task_that_cannot_have_a_pull_request_says_why_and_nothing_is_pushed(fields, why):  # fmt: skip
    w = await setup(**fields)

    record = await entered_qa(w)

    assert (record.number, record.reason, record.failed) == (None, why, False)
    assert (w.lander.pushes, w.world.calls) == ([], [])


async def test_a_build_without_a_branch_of_its_own_has_nothing_to_open_a_pull_request_from():
    shared = dataclasses.replace(BUILD, branch=None)
    w = await setup(shared)

    assert (await entered_qa(w)).reason.startswith(
        "Nothing to open a pull request from"
    )
    assert (await entered_qa(await setup())).reason is None
    assert (await entered_qa(await setup(dataclasses.replace(BUILD, role=Role.REVIEWS)))).reason.startswith("Nothing to open a pull request from")  # fmt: skip


async def test_a_project_with_pull_requests_off_says_so_and_a_project_without_a_forge_is_left_as_before():
    off = await setup(project=dataclasses.replace(WEB, pull_requests=False))
    none = await setup(project=dataclasses.replace(WEB, forge=None))

    assert (await entered_qa(off)).reason == "Pull requests are off for web."
    assert await entered_qa(none) is None
    assert (none.lander.pushes, none.world.calls, none.changes) == ([], [], [])


async def test_a_target_the_remote_lacks_gets_no_pull_request_and_the_reason():
    lacking = PushResult(unpushed="`release` isn't on `origin`: push it there first, or choose a target the remote has.")  # fmt: skip
    w = await setup(lander=Lander(lacking))

    record = await entered_qa(w)

    assert (record.number, record.failed) == (None, False)
    assert (
        record.reason
        == "`release` isn't on `origin`: push it there first, or choose a target the remote has."
    )
    assert w.world.calls == []


EMPTY = PushResult("origin", base="main", unpushed="No commits ahead of main: nothing to land, so no pull request.", nothing=COMMIT)  # fmt: skip


async def test_a_branch_with_no_commits_ahead_gets_no_pull_request_and_the_reason_which_is_not_a_failure():
    w = await setup(lander=Lander(EMPTY))

    record = await entered_qa(w)

    # Nothing was pushed, and the forge is never asked to open a pull request that would hold nothing.
    assert (record.number, record.failed, record.pushed) == (None, False, None)
    assert (
        record.reason
        == "No commits ahead of main: nothing to land, so no pull request."
    )
    assert w.world.calls == [] and w.tasks.notes == []


async def test_a_branch_emptied_after_its_pull_request_was_opened_keeps_it_with_the_reason():
    w = await setup()
    first = await entered_qa(w)
    w.lander.result = EMPTY

    w.service.task_moved(12, "in_progress", "qa")
    w.service.task_moved(12, "qa", "security")
    await w.service.settled()
    second = await w.pulls.get(12)

    assert (second.number, second.url, second.pushed, second.state) == (first.number, first.url, COMMIT, PullState.OPEN)  # fmt: skip
    assert (second.reason, second.failed) == ("No commits ahead of main: nothing to land, so no pull request.", False)  # fmt: skip
    assert [call[0] for call in w.world.calls] == [
        "open_or_update"
    ]  # the first entry's, nothing since


async def test_a_new_branch_task_pushes_its_work_as_the_new_branch_and_opens_it_into_the_branch_it_was_made_from():
    lander = Lander(PushResult("origin", "125-fix-login", "develop", COMMIT))
    w = await setup(
        dataclasses.replace(BUILD, base="125-fix-login"), lander=lander, target="125-fix-login", new_branch=True,
        new_from="develop", made_from="develop",
    )  # fmt: skip
    w.world.push("125-fix-login", COMMIT)

    record = await entered_qa(w)

    assert lander.pushes == [
        PushSpec(12, 10, BRANCH, "develop", "125-fix-login", repository="acme/web")
    ]
    assert (record.head, record.base, record.pushed_head) == ("125-fix-login", "develop", "125-fix-login")  # fmt: skip


NEW = "125-fix-login"
REBASED = "feedfacecafe0123456789abcdef0123456789ab"
MERGE = "7" * 40  # the new branch once the task's branch merged into it


async def new_branch_in_qa():
    """A task that lands on a new branch, made from develop: it entered QA with its branch at COMMIT, and the new
    branch took it as a merge commit."""
    lander = Lander()
    lander.put = MERGE
    w = await setup(
        dataclasses.replace(BUILD, base=NEW), lander=lander, target=NEW, new_branch=True, new_from="develop",
        made_from="develop",
    )  # fmt: skip
    w.world.push(NEW, MERGE)
    record = await entered_qa(w)
    assert lander.pushes[-1].pin is None  # an entry starts a review: nothing pins it
    assert (record.number, record.pushed, record.reviewed, record.reviewed_from) == (1, MERGE, MERGE, COMMIT)  # fmt: skip
    return w


def updates(w) -> int:
    return sum(1 for call in w.world.calls if call[0] == "open_or_update")


async def test_a_re_open_of_a_new_branch_task_puts_nothing_of_a_branch_that_moved_after_the_review():
    w = await new_branch_in_qa()
    before = updates(w)
    w.lander.commit = REBASED  # pushed after the review

    record = await w.service.open(12)

    assert w.lander.pushes[-1].pin == COMMIT
    assert record.failed and record.reason == (
        "The task's branch moved after the review at 1a2b3c4d: it is feedface now, so nothing was opened or "
        "updated: a re-open keeps the head that was reviewed. Send the task back (or move it out of QA), then move "
        "it to QA again for a review of the new head."
    )
    assert (record.pushed, record.reviewed, record.reviewed_from) == (MERGE, MERGE, COMMIT)  # fmt: skip
    assert updates(w) == before

    # A retry keeps it too.
    await w.service.retry(12)
    await w.service.settled()
    retried = await w.pulls.get(12)
    assert retried.failed and retried.reviewed_from == COMMIT and updates(w) == before

    # Entering QA again reviews the new head.
    w.lander.put = "6" * 40
    entered = await entered_qa(w, previous="in_progress")
    assert w.lander.pushes[-1].pin is None
    assert (entered.failed, entered.reviewed, entered.reviewed_from) == (False, "6" * 40, REBASED)  # fmt: skip


async def test_a_re_open_of_a_new_branch_task_at_the_head_reviewed_updates_its_pull_request():
    w = await new_branch_in_qa()

    record = await w.service.open(12)

    assert w.lander.pushes[-1].pin == COMMIT
    assert (record.failed, record.reviewed, record.reviewed_from) == (False, MERGE, COMMIT)  # fmt: skip


async def test_a_parent_pushes_its_family_branch():
    family = "work/12-big-job"
    w = await setup(
        dataclasses.replace(BUILD, branch=family, role=Role.REVIEWS), family_branch=family, subtasks=(13, 14),
        base="main",
    )  # fmt: skip
    w.world.push(family, COMMIT)

    await entered_qa(w)

    assert [spec.branch for spec in w.lander.pushes] == [family]


# Failures


async def test_a_forge_that_refuses_keeps_the_task_in_the_column_with_the_reason_and_a_retry_opens_it():
    w = await setup()
    w.world.refusal = "You may not open pull requests in acme/web."

    failed = await entered_qa(w)
    assert (failed.number, failed.failed, failed.reason) == (None, True, "You may not open pull requests in acme/web.")  # fmt: skip
    assert (failed.pushed, failed.pushed_head) == (COMMIT, BRANCH)  # the branch is on the forge: the next push leases against it  # fmt: skip

    w.world.refusal = None
    retried = await w.service.open(12)

    assert (retried.number, retried.failed, retried.reason) == (1, False, None)
    assert [spec.lease for spec in w.lander.pushes] == [None, COMMIT]


@pytest.mark.parametrize(
    ("fail", "reason"),
    [
        (
            GitRefused(
                "origin/work/12-fix-login rejected the push of work/12-fix-login (stale info)."
            ),
            "rejected the push",
        ),
        (LandingFailed("The task's checkout is gone."), "The task's checkout is gone."),
        (
            SandboxUnreachable("no answer"),
            "The task's sandbox did not answer. Retry once it does.",
        ),
    ],
)
async def test_a_push_that_fails_is_a_failure_on_the_record(fail, reason):
    w = await setup(lander=Lander(fail=fail))

    record = await entered_qa(w)

    assert (record.number, record.failed) == (None, True) and reason in record.reason
    assert w.world.calls == []


async def test_a_forge_that_does_not_answer_the_request_is_a_failure_to_retry():
    w = await setup(world=InMemoryForges(reachable=False))

    record = await entered_qa(w)

    assert record.failed and record.reason == "The forge did not answer. Retry once it does."  # fmt: skip


async def test_a_project_whose_forge_hangs_holds_up_only_its_own_pull_requests_in_a_refresh():
    class Slow(InMemoryForges):
        """The forge of project 11 hangs until let go."""

        def __init__(self):
            super().__init__()
            self.gate = asyncio.Event()

        async def pull_request(self, forge, number):
            if forge.repository == "globex/web":
                await self.gate.wait()
                forge = GITHUB
            return await super().pull_request(forge, number)

    world = Slow()
    w = await setup(world=world)
    w.tasks.projects = [10, 11]
    first = await entered_qa(w)
    elsewhere = ForgeInfo("globex/web")
    await w.pulls.save(
        dataclasses.replace(
            first, task_id=13, project_id=11, forge=elsewhere, version=0
        )
    )
    world.set_checks(1, [PullCheck("test", CheckState.FAILING)])

    refreshing = asyncio.create_task(w.service.refresh())
    for _ in range(100):
        await asyncio.sleep(0.001)
        if (await w.pulls.get(12)).checks:
            break

    assert (await w.pulls.get(12)).summary == "1 failing" and not refreshing.done()
    assert (await w.pulls.get(13)).checks == ()
    world.gate.set()
    await refreshing
    assert (await w.pulls.get(13)).summary == "1 failing"


# Retrying, and the moves that open nothing


async def test_retry_needs_the_task_in_the_column_that_opens_pull_requests():
    w = await setup()

    w.tasks.change(stage="security")
    with pytest.raises(
        RunRefused, match="Move the task to QA to open its pull request."
    ):
        await w.service.open(12)
    w.tasks.change(stage="qa", archived=True)
    with pytest.raises(RunRefused, match="archived"):
        await w.service.open(12)
    with pytest.raises(LookupError):
        await w.service.open(99)


async def test_other_moves_open_nothing():
    w = await setup()

    w.service.task_moved(12, "qa", "qa")
    w.service.task_moved(12, "security", "review")
    w.service.task_moved(12, "done", "qa")
    await w.service.settled()

    assert (w.lander.pushes, await w.pulls.of_project(10)) == ([], [])


async def test_a_pull_request_closed_by_hand_gets_a_new_one_when_the_task_comes_back():
    w = await setup()
    first = await entered_qa(w)
    w.world.change_by_hand(1, PullState.CLOSED)

    again = await entered_qa(w)

    assert (first.number, again.number, again.state) == (1, 2, PullState.OPEN)


async def test_deleting_the_task_forgets_its_record():
    w = await setup()
    await entered_qa(w)

    w.service.task_deleted(12)
    await w.service.settled()

    assert await w.pulls.get(12) is None


# The refresh


async def test_the_refresh_reads_each_open_pull_request_and_tells_the_board_what_changed():
    w = await setup()
    await entered_qa(w)
    w.changes.clear()
    checks = [
        PullCheck("test", CheckState.FAILING, "https://ci.example.com/1"),
        PullCheck("build", CheckState.PASSING),
        PullCheck("lint", CheckState.PENDING),
    ]
    w.world.set_checks(1, checks)
    w.clock.now = T0 + timedelta(seconds=30)

    await w.service.refresh()
    record = await w.pulls.get(12)

    assert record.checks == tuple(checks) and record.summary == "1 failing"
    assert record.read_at == T0 + timedelta(seconds=30)
    assert len(w.changes) == 1
    w.clock.now = T0 + timedelta(seconds=60)
    await w.service.refresh()
    assert len(w.changes) == 1  # nothing changed: the board isn't told
    assert (await w.pulls.get(12)).read_at == T0 + timedelta(seconds=60)


async def test_the_refresh_reads_project_by_project():
    w = await setup()
    await entered_qa(w)
    w.world.set_checks(1, [PullCheck("test", CheckState.PASSING)])
    asked = []
    open_of_project = w.pulls.open_of_project

    async def counted(project_id):
        asked.append(project_id)
        return await open_of_project(project_id)

    w.pulls.open_of_project = counted
    w.tasks.projects = [10, 11]

    await w.service.refresh()

    assert sorted(asked) == [10, 11] and (await w.pulls.get(12)).summary == "1 passing"
    w.tasks.projects = [11]
    w.world.set_checks(1, [PullCheck("test", CheckState.FAILING)])
    await w.service.refresh()
    assert (
        await w.pulls.get(12)
    ).summary == "1 passing"  # a project not on the board isn't read


class Late(InMemoryForges):
    """A forge whose answer to a read reaches the API late: what it said is already out of date when it arrives."""

    def __init__(self):
        super().__init__()
        self.gate = asyncio.Event()
        self.asked = asyncio.Event()
        self.late = False

    async def pull_request(self, forge, number):
        answer = await super().pull_request(forge, number)
        if self.late:
            self.asked.set()
            await self.gate.wait()
        return answer


@pytest.mark.alone
async def test_a_refresh_that_comes_back_late_keeps_a_note_made_meanwhile_and_never_puts_back_an_older_state():
    world = Late()
    w = await setup(world=world)
    await entered_qa(w)
    world.set_checks(1, [PullCheck("test", CheckState.PENDING)])
    world.late = True

    refreshing = asyncio.create_task(w.service.refresh())
    await world.asked.wait()  # the forge said "open, one check running"
    noted = await asyncio.wait_for(w.service.note(12, "Left open on the forge for others to merge."), 1)  # not held up by the read  # fmt: skip
    assert noted is not None
    world.gate.set()
    await refreshing

    record = await w.pulls.get(12)
    assert (record.state, record.reason, record.summary) == (PullState.OPEN, "Left open on the forge for others to merge.", "1 running")  # fmt: skip


async def test_a_refresh_that_comes_back_after_the_merge_leaves_the_pull_request_merged():
    world = Late()
    w = await setup(world=world)
    first = await entered_qa(w)
    world.late = True

    refreshing = asyncio.create_task(w.service.refresh())
    await world.asked.wait()  # the forge said "open"
    world.late = False
    task = await w.tasks.task(12)
    merged = await w.service.merge_for_landing(task, WEB, first, COMMIT, "main")  # the landing merges while that read is on its way  # fmt: skip
    assert merged.state is PullState.MERGED
    world.gate.set()
    await refreshing

    record = await w.pulls.get(12)
    assert (record.state, record.number) == (PullState.MERGED, 1)


async def test_a_pull_request_merged_or_closed_by_hand_shows_as_such_and_is_read_no_more():
    w = await setup()
    await entered_qa(w)
    w.world.change_by_hand(1, PullState.MERGED)

    await w.service.refresh()

    assert (await w.pulls.get(12)).state is PullState.MERGED
    reads = len([call for call in w.world.calls if call[0] == "pull_request"])
    await w.service.refresh()
    assert len([call for call in w.world.calls if call[0] == "pull_request"]) == reads


async def test_a_pull_request_the_forge_lost_is_closed_with_the_reason():
    w = await setup()
    await entered_qa(w)
    w.world.forget(1)

    await w.service.refresh()

    record = await w.pulls.get(12)
    assert (record.state, record.reason) == (PullState.CLOSED, "Pull request #1 isn't on the forge any more.")  # fmt: skip


async def test_a_forge_that_does_not_answer_is_skipped_quietly():
    w = await setup()
    await entered_qa(w)
    w.changes.clear()
    w.world.unreachable()

    await w.service.refresh()
    await w.service.refresh()

    assert w.changes == [] and (await w.pulls.get(12)).reason is None


async def test_a_read_that_fails_keeps_the_last_state_with_the_reason_until_the_next_one_works():
    w = await setup()
    await entered_qa(w)
    w.world.refusal = "HTTP 502 Bad Gateway"

    await w.service.refresh()
    kept = await w.pulls.get(12)
    w.changes.clear()
    await w.service.refresh()

    assert kept.state is PullState.OPEN and kept.reason == "Couldn't read it from the forge: HTTP 502 Bad Gateway"  # fmt: skip
    assert w.changes == []  # the same reason: not told again
    w.world.refusal = None
    await w.service.refresh()
    assert (await w.pulls.get(12)).reason is None


async def test_a_failed_update_stays_on_the_record_while_the_pull_request_is_read_as_the_forge_has_it():
    w = await setup()
    await entered_qa(w)
    w.lander.fail = GitRefused(
        "origin/work/12-fix-login rejected the push (stale info)."
    )
    w.service.task_moved(12, "qa", "in_progress")
    await w.service.settled()
    failed = await w.pulls.get(12)
    w.world.set_checks(1, [PullCheck("test", CheckState.FAILING)])

    await w.service.refresh()
    read = await w.pulls.get(12)

    assert (failed.number, failed.failed, read.number, read.failed) == (
        1,
        True,
        1,
        True,
    )
    assert "rejected the push" in read.reason and read.summary == "1 failing"


async def test_archived_tasks_are_not_read_and_a_restart_picks_the_open_ones_back_up():
    w = await setup()
    await entered_qa(w)
    w.tasks.change(archived=True)
    await w.service.refresh()
    assert [call for call in w.world.calls if call[0] == "pull_request"] == []
    w.tasks.change(archived=False)
    again = restarted(w)

    w.world.set_checks(1, [PullCheck("test", CheckState.PASSING)])
    await again.refresh()

    assert (await w.pulls.get(12)).summary == "1 passing"


async def test_start_reads_now_and_then_every_interval_until_stopped():
    w = await setup()
    await entered_qa(w)
    w.service._refresh_every = 0.01
    w.world.set_checks(1, [PullCheck("test", CheckState.FAILING)])

    await w.service.start()
    for _ in range(100):
        if (await w.pulls.get(12)).checks:
            break
        await asyncio.sleep(0.01)
    await w.service.stop()

    assert (await w.pulls.get(12)).summary == "1 failing"
    assert w.service._refreshing is None


# Merged on the forge

MOVED = "PR #1 was merged on the forge: the work service moved the task to Done, which finishes its landing."


async def merged_by_hand(w, **fields):
    """The task's pull request is open, then merged on the forge by hand while the task is as `fields` say."""
    await entered_qa(w)
    w.tasks.change(**fields)
    w.world.change_by_hand(1, PullState.MERGED)
    await w.service.refresh()


async def test_a_pull_request_merged_on_the_forge_while_its_task_is_in_qa_moves_the_task_to_done_with_a_note():
    w = await setup()

    await merged_by_hand(w, stage_since=T0)

    assert (await w.pulls.get(12)).state is PullState.MERGED
    assert (w.tasks.moves, w.tasks.notes, w.tasks.holds) == ([("qa", "done")], [MOVED], [])  # fmt: skip


async def test_the_merge_is_acted_on_once_whatever_comes_after():
    w = await setup()
    await merged_by_hand(w)

    await w.service.refresh()
    w.tasks.change(stage="qa")  # moved back to QA
    await w.service.refresh()
    await restarted(w).refresh()

    assert (w.tasks.moves, len(w.tasks.notes)) == ([("qa", "done")], 1)


async def test_a_merge_made_while_the_api_was_down_is_acted_on_at_the_first_refresh_after_it_starts():
    w = await setup()
    await entered_qa(w)
    w.world.change_by_hand(1, PullState.MERGED)  # nothing read it: the API was down

    await restarted(w).refresh()

    assert (w.tasks.moves, w.tasks.notes) == ([("qa", "done")], [MOVED])


@pytest.mark.parametrize("stage, label", [("in_progress", "In progress"), ("review", "Review"), ("security", "Security"), ("ready", "Ready")])  # fmt: skip
async def test_a_task_merged_elsewhere_stays_put_with_a_note_and_a_hold(stage, label):
    w = await setup()

    await merged_by_hand(w, stage=stage)

    assert (w.tasks.moves, w.tasks.holds) == ([], [(1, stage)])
    assert w.tasks.notes == [
        (
            f"PR #1 was merged on the forge while the task was in {label}, so the work service left it there and stopped "
            "starting agents on it. If nothing else is left on its branch, move it to Done to finish the landing. Otherwise "
            "carry on: its newer work gets a new pull request when it re-enters QA."
        )
    ]


async def test_a_new_branch_task_is_held_in_qa_with_why_it_was_not_moved():
    lander = Lander(PushResult("origin", "release-3", "main", COMMIT))
    w = await setup(
        dataclasses.replace(BUILD, base="release-3"), lander=lander, target="release-3", new_branch=True,
        new_from="main", made_from="main",
    )  # fmt: skip
    w.world.push("release-3", COMMIT)

    await merged_by_hand(w)

    assert (w.tasks.moves, w.tasks.holds) == ([], [(1, "qa")])
    assert w.tasks.notes == [
        (
            "PR #1 was merged on the forge while the task was in QA. The work service didn't move it to Done: it lands by "
            "pushing its new branch release-3, which the pull request doesn't do. It stays here, and the work service "
            "stopped starting agents on it: move it to Done when you want it landed."
        )
    ]


async def test_a_task_with_landing_off_is_held_in_qa_with_why_it_was_not_moved():
    w = await setup()

    await merged_by_hand(w, lands=False)

    assert (w.tasks.moves, w.tasks.holds) == ([], [(1, "qa")])
    assert w.tasks.notes == [
        (
            "PR #1 was merged on the forge while the task was in QA. The work service didn't move it to Done: landing is "
            "off for this task. It stays here, and the work service stopped starting agents on it."
        )
    ]


@pytest.mark.parametrize("fields", [{"stage": "done"}, {"parent_id": 3}])
async def test_a_task_in_done_or_a_subtask_gets_nothing_new(fields):
    w = await setup()

    await merged_by_hand(w, **fields)

    assert (await w.pulls.get(12)).state is PullState.MERGED
    assert (w.tasks.moves, w.tasks.holds, w.tasks.notes) == ([], [], [])


async def test_an_archived_task_or_a_closed_pull_request_gets_nothing_new():
    w = await setup()
    await entered_qa(w)
    w.world.change_by_hand(1, PullState.CLOSED)
    await w.service.refresh()
    assert (await w.pulls.get(12)).state is PullState.CLOSED

    archived = await setup()
    await merged_by_hand(archived, archived=True)

    assert (w.tasks.moves, w.tasks.holds, w.tasks.notes) == ([], [], [])
    assert (archived.tasks.moves, archived.tasks.holds, archived.tasks.notes) == ([], [], [])  # fmt: skip


class Moving(InMemoryForges):
    """A forge read during which the owner moves the task (`move`), out of QA or out and back."""

    def __init__(self, tasks_of, move):
        super().__init__()
        self.tasks_of = tasks_of
        self.move = move
        self.armed = False

    async def pull_request(self, forge, number):
        answer = await super().pull_request(forge, number)
        if self.armed:
            self.armed = False
            self.tasks_of().change(**self.move)
        return answer


@pytest.mark.parametrize("move", [{"stage": "in_progress"}, {"stage_since": T0 + timedelta(minutes=5)}])  # fmt: skip
async def test_a_task_you_move_while_the_forge_is_read_is_left_alone(move):
    holder = SimpleNamespace(w=None)
    world = Moving(lambda: holder.w.tasks, move)
    w = holder.w = await setup(world=world, stage_since=T0)
    await entered_qa(w)
    w.world.change_by_hand(1, PullState.MERGED)
    world.armed = True

    await w.service.refresh()

    assert (await w.pulls.get(12)).state is PullState.MERGED
    assert (w.tasks.moves, w.tasks.holds, w.tasks.notes) == ([], [], [])


async def test_a_move_the_board_refuses_is_logged_and_nothing_more(caplog):
    w = await setup(stage_since=T0)
    await entered_qa(w)
    w.world.change_by_hand(1, PullState.MERGED)

    async def refused(*args):
        raise ValueError("#12 is no longer in QA.")

    w.tasks.land_merged = refused
    with caplog.at_level("INFO"):
        await w.service.refresh()

    assert w.tasks.notes == [] and "no longer in QA" in caplog.text


async def test_a_merge_read_by_a_landing_is_left_to_the_landing():
    w = await setup()
    first = await entered_qa(w)
    w.tasks.change(stage="done")
    w.world.change_by_hand(1, PullState.MERGED)

    await w.service.read_for_landing(await w.tasks.task(12), WEB, first)
    w.tasks.change(stage="qa")
    await w.service.refresh()

    assert (w.tasks.moves, w.tasks.holds, w.tasks.notes) == ([], [], [])


# Conflicts in QA

SENT_BACK = (
    "PR #1 conflicts with main on the forge, so it can't be merged as it is. Run `git fetch`, rebase the branch onto the "
    "remote's main (`git rebase origin/main`), resolve each conflict, commit, run the tests, then run "
    "`task.move review`."
)
STILL = (
    "PR #1 still conflicts with main at the commit its builder was sent back for, so the work service didn't send it "
    "back again: rebase it, or send it back by hand."
)
STILL_REASON = "PR #1 still conflicts with main at the commit its builder was sent back for: rebase it, or send it back by hand."  # fmt: skip
NEWER = "9f8e7d6c5b4a39281706f5e4d3c2b1a098765432"


async def conflicting(w, reads=2, **fields):
    """The task's pull request is open in QA, then conflicts with its base on the forge for `reads` refreshes."""
    await entered_qa(w)
    w.tasks.change(**fields)
    w.world.set_conflicting(1)
    for _ in range(reads):
        await w.service.refresh()


async def back_in_qa(w, commit=COMMIT):
    """The builder pushed `commit` and the task came back to QA, which updates the same pull request."""
    w.world.push(BRANCH, commit)
    w.lander.commit = commit
    w.tasks.change(stage="qa", stage_since=w.tasks.task_info.stage_since + timedelta(hours=1))  # fmt: skip
    return await entered_qa(w)


async def test_a_pull_request_conflicting_on_two_reads_in_a_row_sends_its_task_back_to_its_builder_with_a_note():
    w = await setup(stage_since=T0)

    await conflicting(w)

    assert (w.tasks.sent_back, w.tasks.notes) == (["in_progress"], [SENT_BACK])
    record = await w.pulls.get(12)
    assert (record.mergeable, record.conflict_head, record.reason) == (
        False,
        COMMIT,
        None,
    )


async def test_a_single_conflicting_read_does_nothing_and_a_new_head_starts_over():
    w = await setup(stage_since=T0)
    await conflicting(w, reads=1)
    assert (w.tasks.sent_back, w.tasks.notes) == ([], [])

    w.world.push(BRANCH, NEWER)
    await w.service.refresh()
    assert (w.tasks.sent_back, w.tasks.notes) == ([], [])

    await w.service.refresh()
    assert (w.tasks.sent_back, (await w.pulls.get(12)).conflict_head) == (["in_progress"], NEWER)  # fmt: skip


async def test_what_the_forge_answers_a_push_is_not_a_read_and_a_push_starts_over():
    w = await setup(stage_since=T0)
    await conflicting(w, reads=1)

    await w.service.open(
        12
    )  # a Retry pushes again: the forge's answer to it doesn't count
    await w.service.refresh()
    assert w.tasks.sent_back == []

    await w.service.refresh()
    assert w.tasks.sent_back == ["in_progress"]


async def test_a_conflict_the_forge_is_still_working_out_or_a_pull_request_that_merges_does_nothing():
    w = await setup(stage_since=T0)
    await entered_qa(w)
    w.world.pull(1).mergeable = None  # the forge hasn't worked it out yet

    for _ in range(3):
        await w.service.refresh()

    assert (w.tasks.sent_back, w.tasks.notes) == ([], [])


@pytest.mark.parametrize("move", [{"stage": "in_progress"}, {"stage_since": T0 + timedelta(minutes=5)}])  # fmt: skip
async def test_a_task_you_move_while_its_conflict_is_read_is_left_alone(move):
    holder = SimpleNamespace(w=None)
    world = Moving(lambda: holder.w.tasks, move)
    w = holder.w = await setup(world=world, stage_since=T0)
    await conflicting(w, reads=1)
    world.armed = True

    await w.service.refresh()

    assert (w.tasks.sent_back, w.tasks.notes) == ([], [])


@pytest.mark.parametrize(
    "fields",
    [
        {"held": "Sent back 3 times in a row."},
        {"parent_id": 3},
        {"lands": False},
        {"archived": True},
        {"stage": "review"},
        {"stage": "done"},
    ],
)
async def test_a_held_task_a_subtask_landing_off_an_archived_task_or_one_outside_qa_is_left_alone(fields):  # fmt: skip
    w = await setup(stage_since=T0)

    await conflicting(w, reads=3, **fields)

    assert (w.tasks.sent_back, w.tasks.notes) == ([], [])
    assert (await w.pulls.get(12)).conflict_head is None


async def test_a_new_branch_task_is_left_alone():
    lander = Lander(PushResult("origin", "release-3", "main", COMMIT))
    w = await setup(
        dataclasses.replace(BUILD, base="release-3"), lander=lander, target="release-3", new_branch=True,
        new_from="main", made_from="main", stage_since=T0,
    )  # fmt: skip
    w.world.push("release-3", COMMIT)

    await conflicting(w, reads=3)

    assert (w.tasks.sent_back, w.tasks.notes) == ([], [])


async def test_a_task_moved_between_the_check_and_the_move_gets_no_note_no_move_and_no_conflict_head():
    w = await setup(stage_since=T0)
    send_back = w.tasks.conflict_back

    async def moved_first(task_id, column, expect, entered, note):
        w.tasks.change(
            stage="done", stage_since=T0 + timedelta(minutes=5)
        )  # you moved it to Done meanwhile
        await send_back(task_id, column, expect, entered, note)

    w.tasks.conflict_back = moved_first
    await conflicting(w)

    assert (w.tasks.sent_back, w.tasks.notes, w.tasks.task_info.stage) == (
        [],
        [],
        "done",
    )
    assert (await w.pulls.get(12)).conflict_head is None


@pytest.mark.parametrize("builders", [None, "qa"])
async def test_without_a_builder_in_another_column_the_task_stays_with_one_note_and_no_conflict_head(monkeypatch, builders):  # fmt: skip
    monkeypatch.setattr(
        "naas_abi_core.services.work.runs.domain.pull_requests.builders",
        lambda workflow, build: builders,
    )
    w = await setup(stage_since=T0)

    await conflicting(w, reads=4)

    assert (w.tasks.sent_back, w.tasks.task_info.stage, len(w.tasks.notes)) == ([], "qa", 1)  # fmt: skip
    assert w.tasks.notes[0].startswith("PR #1 conflicts with main on the forge, so it can't be merged as it is.")  # fmt: skip
    assert (await w.pulls.get(12)).conflict_head is None


async def test_a_task_waits_while_one_of_its_agent_sessions_is_mid_turn_and_goes_back_at_the_first_read_after(caplog):  # fmt: skip
    sessions = Sessions({"s7": SessionState.RUNNING})
    w = await setup(sessions=sessions, stage_since=T0)
    w.tasks.change(agents=("s7",))

    with caplog.at_level("INFO"):
        await conflicting(w, reads=5)
    assert (w.tasks.sent_back, w.tasks.notes) == ([], [])
    assert caplog.text.count("waiting for its agent") == 1  # once, not at every refresh

    sessions.states["s7"] = SessionState.IDLE
    await w.service.refresh()

    assert (w.tasks.sent_back, w.tasks.notes) == (["in_progress"], [SENT_BACK])


async def test_a_session_whose_state_cannot_be_read_does_not_hold_the_task_back():
    class Unread(Sessions):
        async def state(self, session_id):
            raise RuntimeError("the agent session service did not answer")

    w = await setup(sessions=Unread(), stage_since=T0)
    w.tasks.change(agents=("s7",))

    await conflicting(w)

    assert w.tasks.sent_back == ["in_progress"]


async def test_the_same_head_conflicting_after_a_send_back_gets_one_note_and_the_reason_and_no_move():
    w = await setup(stage_since=T0)
    await conflicting(w)

    record = await back_in_qa(w)  # the builder changed nothing
    assert (record.number, record.conflict_head) == (
        1,
        COMMIT,
    )  # a push keeps the head it was sent back for
    for _ in range(4):
        await w.service.refresh()

    assert (w.tasks.sent_back, w.tasks.notes) == (["in_progress"], [SENT_BACK, STILL])
    assert (await w.pulls.get(12)).reason == STILL_REASON

    w.world.pull(1).mergeable = True  # rebased by hand, or the base moved
    await w.service.refresh()
    assert (await w.pulls.get(12)).reason is None


async def test_the_still_conflicting_note_is_written_once_across_a_restart():
    w = await setup(stage_since=T0)
    await conflicting(w)
    await back_in_qa(w)
    await w.service.refresh()
    await w.service.refresh()
    again = restarted(w)

    for _ in range(3):
        await again.refresh()

    assert w.tasks.notes == [SENT_BACK, STILL]


async def test_a_new_head_that_conflicts_again_is_sent_back_again():
    w = await setup(stage_since=T0)
    await conflicting(w)

    await back_in_qa(w, NEWER)
    await w.service.refresh()
    await w.service.refresh()

    assert (w.tasks.sent_back, w.tasks.notes) == (["in_progress", "in_progress"], [SENT_BACK, SENT_BACK])  # fmt: skip
    assert (await w.pulls.get(12)).conflict_head == NEWER


# Reopening the task's own pull request (a coordinator's `coordinator.reopen-pr`)


async def closed_by_hand(**fields):
    w = await setup(**fields)
    await entered_qa(w)
    w.world.change_by_hand(1, PullState.CLOSED)
    await w.service.refresh()
    assert (await w.pulls.get(12)).state is PullState.CLOSED
    return w


async def test_a_pull_request_closed_by_hand_is_reopened_the_same_one():
    w = await closed_by_hand()
    w.tasks.change(stage="done")

    status = await w.service.reopen(12)

    assert (status.number, status.state) == (1, PullState.OPEN)
    assert w.world.pull(1).state is PullState.OPEN
    assert ("reopen", GITHUB, 1) in w.world.calls
    record = await w.pulls.get(12)
    assert (record.number, record.state) == (1, PullState.OPEN)


async def test_the_refresh_reads_a_reopened_pull_request_again():
    w = await closed_by_hand()
    await w.service.reopen(12)
    w.world.set_checks(1, [PullCheck("unit", CheckState.PASSING)])

    await w.service.refresh()

    assert (await w.pulls.get(12)).checks == (PullCheck("unit", CheckState.PASSING),)


async def test_an_open_or_merged_pull_request_is_refused_and_nothing_is_reopened():
    opened = await setup()
    await entered_qa(opened)
    merged = await closed_by_hand()
    merged.world.change_by_hand(1, PullState.MERGED)

    with pytest.raises(RunRefused, match=r"^PR #1 is open on the forge already: there is nothing to reopen\.$"):  # fmt: skip
        await opened.service.reopen(12)
    with pytest.raises(RunRefused, match=r"^PR #1 was merged on the forge: it can't be reopened\.$"):  # fmt: skip
        await merged.service.reopen(12)

    assert not [call for w in (opened, merged) for call in w.world.calls if call[0] == "reopen"]  # fmt: skip
    assert (
        await merged.pulls.get(12)
    ).state is PullState.MERGED  # the record keeps what the forge said


async def test_a_task_without_a_pull_request_has_nothing_to_reopen():
    w = await setup()

    with pytest.raises(RunRefused, match=r"^#12 has no pull request the work service opened: there is nothing to reopen\.$"):  # fmt: skip
        await w.service.reopen(12)
    with pytest.raises(LookupError):
        await w.service.reopen(99)


async def test_a_pull_request_gone_from_the_forge_or_a_forge_refusal_is_refused_with_the_reason():
    gone = await closed_by_hand()
    gone.world.forget(1)
    refused = await closed_by_hand()
    refused.world.refusal = "Resource not accessible by integration"
    unanswered = await closed_by_hand()
    unanswered.world.unreachable()

    with pytest.raises(RunRefused, match=r"^PR #1 isn't on the forge any more: there is nothing to reopen\.$"):  # fmt: skip
        await gone.service.reopen(12)
    with pytest.raises(RunRefused, match=r"^The forge didn't reopen PR #1: Resource not accessible by integration$"):  # fmt: skip
        await refused.service.reopen(12)
    with pytest.raises(RunRefused, match=r"^The forge didn't answer: PR #1 can't be reopened now\.$"):  # fmt: skip
        await unanswered.service.reopen(12)
    assert unanswered.world.pull(1).state is PullState.CLOSED


@pytest.mark.parametrize("status", [LandingStatus.DISCARDING, LandingStatus.DISCARDED])
async def test_a_pull_request_closed_because_its_work_was_discarded_is_never_reopened(status):  # fmt: skip
    """Discarding is the owner's, so undoing one is too: the branch stays on the remote, but its pull request stays closed."""
    landings = InMemoryLandingRepository()
    w = await setup(landings=landings)
    await entered_qa(w)
    w.tasks.change(stage="done", lands=False)
    await landings.save(TaskLanding(12, 10, status, BRANCH, T0))
    assert await w.service.close_for_discard(w.tasks.task_info, WEB) == "PR #1 was closed on the forge."  # fmt: skip

    with pytest.raises(RunRefused) as refused:
        await w.service.reopen(12)

    assert str(refused.value) == "#12's work was discarded: its pull request, PR #1, stays closed."  # fmt: skip
    assert w.world.pull(1).state is PullState.CLOSED and not [c for c in w.world.calls if c[0] == "reopen"]  # fmt: skip


async def test_a_landing_that_failed_or_never_ran_doesnt_stop_a_reopen():
    landings = InMemoryLandingRepository()
    w = await closed_by_hand(landings=landings)
    await landings.save(
        TaskLanding(
            12, 10, LandingStatus.FAILED, BRANCH, T0,
            error="PR #1 was closed on the forge: reopen it there, then Retry.",
        )
    )  # fmt: skip

    assert (await w.service.reopen(12)).state is PullState.OPEN


async def test_the_record_is_read_under_the_lock_so_a_newer_pull_request_is_the_one_reopened():
    """The record changes while a refresh holds the task's lock: the reopen reads it once it has the lock."""
    w = await closed_by_hand()
    record = await w.pulls.get(12)
    async with w.service._lock(12):
        reopening = asyncio.create_task(w.service.reopen(12))
        await asyncio.sleep(0.01)
        await w.pulls.save(dataclasses.replace(record, number=None, reason="No pull request now."))  # fmt: skip

    with pytest.raises(RunRefused, match="has no pull request the work service opened"):
        await reopening
    assert w.world.pull(1).state is PullState.CLOSED


async def test_a_reopen_asks_the_forge_once_for_the_state_then_reopens():
    w = await closed_by_hand()
    calls = len(w.world.calls)

    await w.service.reopen(12)

    assert [c[0] for c in w.world.calls[calls:]] == ["pull_request", "reopen"]


def test_a_read_that_says_open_clears_the_reason_the_work_service_left_when_it_closed_it_for_nothing_to_land():
    from naas_abi_core.services.work.runs.domain.pull_requests import (
        CLOSED_EMPTY,
        NOT_READ,
        _read_as,
        closed_empty,
    )

    empty = CLOSED_EMPTY.format(branch=BRANCH, target="main")
    record = PullRequestRecord(12, 10, 1, state=PullState.CLOSED, reason=empty)
    status = PullStatus(1, "https://forge.test/acme/web/pull/1", PullState.OPEN, BRANCH, "main", COMMIT, True, ())  # fmt: skip

    assert closed_empty(empty) and not closed_empty("Pushing failed.") and not closed_empty(None)  # fmt: skip
    assert (
        _read_as(record, status, T0).reason is None
    )  # reopened: the work service's reason no longer holds
    assert _read_as(record, dataclasses.replace(status, state=PullState.CLOSED), T0).reason == empty  # fmt: skip
    assert _read_as(dataclasses.replace(record, reason="Pushing failed."), status, T0).reason == "Pushing failed."  # fmt: skip
    assert _read_as(dataclasses.replace(record, reason=f"{NOT_READ}timeout"), status, T0).reason is None  # fmt: skip


# One pull request per task

BASE_MOVED = "PR #1 now merges into release, not main. Set its base back on the forge, or change the task's branch, then Retry."  # fmt: skip
HELD = "The forge refused it: no access."


def forge_calls(w, *names):
    return [call[0] for call in w.world.calls if call[0] in names]


async def test_a_pull_request_opened_records_the_base_the_work_service_opened_it_into():
    w = await setup()

    record = await entered_qa(w)

    assert (record.base, record.opened_base) == ("main", "main")


async def test_a_base_changed_on_the_forge_is_refused_at_the_next_push_and_no_second_pull_request_opens():
    w = await setup()
    await entered_qa(w)
    w.world.change_base_by_hand(1, "release")
    w.world.calls.clear()

    record = await entered_qa(w)

    assert (record.number, record.base, record.opened_base, record.reason, record.failed) == (1, "release", "main", BASE_MOVED, True)  # fmt: skip
    assert (
        forge_calls(w, "open_or_update", "set_base") == [] and len(w.world._pulls) == 1
    )
    assert w.world.pull(1).base == "release"  # nothing changed on the forge


async def test_the_qa_retry_of_a_base_changed_on_the_forge_is_refused_the_same_way():
    w = await setup()
    await entered_qa(w)
    w.world.change_base_by_hand(1, "release")

    record = await w.service.open(12)

    assert (record.number, record.reason, record.failed) == (1, BASE_MOVED, True)
    assert forge_calls(w, "open_or_update") == [
        "open_or_update"
    ]  # the first one, at QA
    w.world.change_base_by_hand(1, "main")
    again = await w.service.open(12)
    assert (again.number, again.reason, again.failed, again.opened_base) == (1, None, False, "main")  # fmt: skip


async def test_a_record_without_the_base_it_was_opened_into_whose_pull_request_moved_is_refused_too():
    w = await setup()
    record = await entered_qa(w)
    await w.pulls.save(dataclasses.replace(record, opened_base=None))
    w.world.change_base_by_hand(1, "release")

    refused = await entered_qa(w)

    assert (refused.reason, refused.failed) == (BASE_MOVED, True) and len(
        w.world._pulls
    ) == 1


async def test_the_refresh_shows_a_base_changed_on_the_forge_at_once_and_clears_it_once_it_is_back():
    w = await setup()
    await entered_qa(w)
    w.world.change_base_by_hand(1, "release")
    w.changes.clear()

    await w.service.refresh()
    moved = await w.pulls.get(12)
    w.world.change_base_by_hand(1, "main")
    await w.service.refresh()
    back = await w.pulls.get(12)

    assert (moved.base, moved.reason, moved.failed) == ("release", BASE_MOVED, True) and w.changes  # fmt: skip
    assert (back.base, back.reason, back.failed) == ("main", None, False)
    assert forge_calls(w, "set_base", "open_or_update") == ["open_or_update"]


async def test_the_refresh_leaves_a_retargeted_task_s_pull_request_alone_until_its_next_push():
    w = await setup()
    await entered_qa(w)
    await rebased(w, "release")  # the task's branch changed in the work service

    await w.service.refresh()

    record = await w.pulls.get(12)
    assert (record.base, record.reason, record.failed) == ("main", None, False)


async def test_a_task_retargeted_in_the_work_service_moves_the_same_pull_request_at_its_next_push():
    w = await setup()
    await entered_qa(w)
    await rebased(w, "release")
    w.world.calls.clear()

    record = await entered_qa(w)

    assert [call for call in w.world.calls if call[0] == "set_base"] == [("set_base", GITHUB, 1, "release")]  # fmt: skip
    assert (record.number, record.base, record.opened_base, record.reason, record.failed) == (1, "release", "release", None, False)  # fmt: skip
    assert len(w.world._pulls) == 1 and w.world.pull(1).base == "release"


async def test_a_pull_request_whose_base_the_forge_wont_change_fails_the_record_with_its_reason():
    w = await setup()
    await entered_qa(w)
    await rebased(w, "release")
    w.world.refusal = "Branch release isn't on acme/web."

    record = await entered_qa(w)

    assert (record.reason, record.failed) == ("Branch release isn't on acme/web.", True) and len(w.world._pulls) == 1  # fmt: skip


async def test_a_pull_request_closed_by_hand_after_its_base_changed_still_gets_a_new_one():
    w = await setup()
    await entered_qa(w)
    w.world.change_base_by_hand(1, "release")
    w.world.change_by_hand(1, PullState.CLOSED)

    again = await entered_qa(w)

    assert (again.number, again.base, again.opened_base, again.failed) == (2, "main", "main", False)  # fmt: skip


@pytest.mark.parametrize("stage, label", [("qa", "QA"), ("review", "Review")])
async def test_a_pull_request_merged_by_hand_into_another_branch_holds_the_task_with_a_note_naming_both(stage, label):  # fmt: skip
    w = await setup()
    await entered_qa(w)
    w.tasks.change(stage=stage)
    w.world.change_base_by_hand(1, "release")
    w.world.change_by_hand(1, PullState.MERGED)

    await w.service.refresh()

    assert (w.tasks.moves, w.tasks.holds) == ([], [(1, stage)])
    assert w.tasks.notes == [
        (
            f"PR #1 was merged on the forge into release, not main, the branch the task lands on, while the task was in "
            f"{label}. The work service left it there, stopped starting agents on it and touched nothing in its checkouts. "
            "Change the task's branch, or turn its landing off and discard it."
        )
    ]


async def test_a_failure_the_record_had_comes_back_once_the_base_is_back():
    """A base changed on the forge holds back the record's own failure, and gives it back."""
    w = await setup()
    await entered_qa(w)
    record = await w.pulls.get(12)
    await w.pulls.save(dataclasses.replace(record, reason=HELD, failed=True))
    w.world.change_base_by_hand(1, "release")

    await w.service.refresh()
    moved = await w.pulls.get(12)
    w.world.change_base_by_hand(1, "main")
    await w.service.refresh()
    back = await w.pulls.get(12)

    assert (moved.reason, moved.failed, moved.held_reason, moved.held_failed) == (BASE_MOVED, True, HELD, True)  # fmt: skip
    assert (back.reason, back.failed, back.held_reason, back.held_failed) == (HELD, True, None, False)  # fmt: skip


class FailingUpdates(InMemoryForges):
    """A forge that takes a change of base, then refuses the update of the title and body."""

    def __init__(self):
        super().__init__()
        self.refuse_updates = False

    async def open_or_update(self, forge, head, base, title, body):
        if self.refuse_updates:
            raise PullFailed("Validation Failed: body is too long.")
        return await super().open_or_update(forge, head, base, title, body)


async def test_a_base_the_work_service_changed_is_kept_on_the_record_even_when_the_update_after_it_fails():
    """Moved onto release, set_base works and the update fails; moved back onto main, the pull request into release is
    the work service's own change, never "changed on the forge"."""
    world = FailingUpdates()
    w = await setup(world=world)
    await entered_qa(w)
    await rebased(w, "release")
    world.refuse_updates = True

    failed = await entered_qa(w)

    assert (failed.base, failed.opened_base, failed.reason, failed.failed) == ("release", "release", "Validation Failed: body is too long.", True)  # fmt: skip
    world.refuse_updates = False
    await rebased(w, "main")  # moved back onto main
    await w.service.refresh()
    assert (
        await w.pulls.get(12)
    ).reason == "Validation Failed: body is too long."  # not "now merges into"
    again = await entered_qa(w)
    assert (again.number, again.base, again.opened_base, again.reason, again.failed) == (1, "main", "main", None, False)  # fmt: skip
    assert [call[3] for call in world.calls if call[0] == "set_base"] == [
        "release",
        "main",
    ]


async def test_the_refresh_reads_the_task_s_runs_only_after_a_read_that_works():
    """A forge that fails every read costs no read of the task's runs."""
    w = await setup()
    await entered_qa(w)
    reads = []
    of_task = w.runs.of_task

    async def counted(task_id):
        reads.append(task_id)
        return await of_task(task_id)

    w.runs.of_task = counted
    w.world.refusal = "The forge is down."
    await w.service.refresh()
    assert reads == []
    w.world.refusal = None
    await w.service.refresh()
    assert reads == [12]


class Offline(InMemoryForges):
    """A forge that misses some reads (the refresh keeps a NOT_READ reason meanwhile)."""

    def __init__(self):
        super().__init__()
        self.failing = False

    async def pull_request(self, forge, number):
        if self.failing:
            raise PullFailed("connection reset by peer.")
        return await super().pull_request(forge, number)


@pytest.mark.parametrize("still_moved_after_the_failed_read", [False, True])
async def test_a_failed_read_while_the_base_is_moved_keeps_what_the_base_holds_back(still_moved_after_the_failed_read):  # fmt: skip
    """Moved, then a read fails, then (maybe moved still) the base is back: the record's own failure comes back, never a
    failure without a reason."""
    world = Offline()
    w = await setup(world=world)
    await entered_qa(w)
    await w.pulls.save(
        dataclasses.replace(await w.pulls.get(12), reason=HELD, failed=True)
    )
    world.change_base_by_hand(1, "release")
    await w.service.refresh()
    world.failing = True
    await w.service.refresh()
    unread = await w.pulls.get(12)
    assert unread.reason.startswith("Couldn't read it from the forge") and unread.moved_on_forge  # fmt: skip
    world.failing = False
    if still_moved_after_the_failed_read:
        await w.service.refresh()
        moved = await w.pulls.get(12)
        assert (moved.reason, moved.failed, moved.held_reason, moved.held_failed) == (BASE_MOVED, True, HELD, True)  # fmt: skip

    world.change_base_by_hand(1, "main")
    await w.service.refresh()
    back = await w.pulls.get(12)

    assert (back.reason, back.failed, back.moved_on_forge, back.held_reason, back.held_failed) == (HELD, True, False, None, False)  # fmt: skip


async def test_a_push_refused_for_a_moved_base_clears_once_the_base_is_back():
    w = await setup()
    await entered_qa(w)
    w.world.change_base_by_hand(1, "release")
    refused = await entered_qa(w)
    assert (refused.reason, refused.failed, refused.moved_on_forge) == (BASE_MOVED, True, True)  # fmt: skip

    w.world.change_base_by_hand(1, "main")
    await w.service.refresh()

    back = await w.pulls.get(12)
    assert (back.reason, back.failed, back.moved_on_forge) == (None, False, False)


async def test_a_conflict_with_a_base_changed_on_the_forge_sends_nothing_back_until_the_base_is_back():
    """A conflict and a base moved on the forge are acted on from one refresh read: a conflict with a branch the forge
    changed isn't the builder's to fix, so the record says the base moved and nothing goes back; with the base back, two
    reads send it back."""
    w = await setup(stage_since=T0)
    await entered_qa(w)
    w.world.change_base_by_hand(1, "release")
    w.world.set_conflicting(1)

    await w.service.refresh()
    await w.service.refresh()

    assert (w.tasks.sent_back, w.tasks.notes) == ([], [])
    assert (await w.pulls.get(12)).reason == BASE_MOVED
    w.world.change_base_by_hand(1, "main")
    await w.service.refresh()
    await w.service.refresh()
    assert w.tasks.sent_back == ["in_progress"]


async def test_a_save_made_elsewhere_meanwhile_is_not_overwritten():
    """The record is one document saved by CAS: a refresh that read it before another process saved it leaves that
    save as it is, and the next read puts it right."""
    w = await setup()
    first = await entered_qa(w)
    w.world.set_checks(1, [PullCheck("test", CheckState.PASSING)])
    elsewhere = await w.pulls.save(
        dataclasses.replace(first, reason="Saved elsewhere.")
    )

    await w.service._write(dataclasses.replace(first, reason="Stale."), tell=True)

    assert (await w.pulls.get(12)).reason == "Saved elsewhere." == elsewhere.reason
    await w.service.refresh()
    assert (await w.pulls.get(12)).summary == "1 passing"


# A record saved elsewhere meanwhile (CAS)


def lose_next_save(pulls) -> None:
    """Another process saves the task's record just before the next save here: that one is refused."""
    save = pulls.save

    async def lost(record):
        pulls.save = save
        raise PullRequestChanged(f"the record of #{record.task_id} changed")

    pulls.save = lost


async def test_an_open_whose_record_is_saved_elsewhere_meanwhile_is_refused_and_a_retry_records_it():
    """The caller goes on with the record it gets: one not stored is never given back as if it was."""
    w = await setup()
    w.tasks.change(stage="qa")
    lose_next_save(w.pulls)

    with pytest.raises(RunRefused) as refused:
        await w.service.open(12)

    assert str(refused.value) == RECORD_LOST and await w.pulls.get(12) is None
    assert (await w.service.open(12)).number == 1


async def test_a_note_whose_record_is_saved_elsewhere_meanwhile_is_refused():
    w = await setup()
    await entered_qa(w)
    lose_next_save(w.pulls)

    with pytest.raises(RunRefused) as refused:
        await w.service.note(12, "Left open on the forge for others to merge.")

    assert str(refused.value) == RECORD_LOST
    assert (await w.pulls.get(12)).reason is None


async def test_closing_reads_the_record_under_the_lock_so_a_refresh_kept_meanwhile_does_not_lose_its_reason():
    """A refresh keeps what it read under the task's lock: a close that read the record before it took the lock would
    save over a version saved since, and lose the reason a later landing reads."""
    w = await setup()
    await entered_qa(w)
    w.world.set_checks(
        1, [PullCheck("test", CheckState.PASSING)]
    )  # the refresh has something to keep
    save, gate, held = w.pulls.save, asyncio.Event(), asyncio.Event()

    async def slow(record):
        w.pulls.save = save
        held.set()
        await gate.wait()
        return await save(record)

    w.pulls.save = slow
    refreshing = asyncio.create_task(w.service.refresh())
    await held.wait()  # the refresh keeps its read, holding the task's lock
    closing = asyncio.create_task(
        w.service.close(
            w.tasks.task_info, WEB, "Nothing to land.", reason="nothing to land"
        )
    )
    for _ in range(5):
        await asyncio.sleep(0)  # the close waits for the lock
    gate.set()
    await refreshing

    assert await closing == "PR #1 was closed on the forge."
    record = await w.pulls.get(12)
    assert (record.state, record.reason, record.summary) == (
        PullState.CLOSED,
        "nothing to land",
        "1 passing",
    )


# A change of the task's branch


async def test_a_change_of_branch_moves_the_open_pull_request_onto_the_new_branch():
    w = await setup()
    await entered_qa(w)

    await w.service.rebase((12,), "release")
    await w.service.rebase((12, 99), "release")  # once moved, nothing more to do

    record = await w.pulls.get(12)
    assert w.world.pull(1).base == "release"
    assert (record.base, record.opened_base, record.moved_on_forge) == (
        "release",
        "release",
        False,
    )
    assert forge_calls(w, "set_base") == ["set_base"]


async def test_a_pull_request_the_forge_does_not_move_keeps_why_and_the_next_push_moves_it():
    w = await setup()
    await entered_qa(w)
    w.world.refusal = "The base branch can't be changed."

    await w.service.rebase((12,), "release")

    record = await w.pulls.get(12)
    assert (record.opened_base, w.world.pull(1).base) == ("main", "main")
    assert record.reason == (
        "PR #1 still merges into main: The base branch can't be changed. The next push moves it."
    )
    w.world.refusal = None
    await rebased(w, "release")

    again = await entered_qa(w)

    assert (again.base, again.opened_base, w.world.pull(1).base) == (
        "release",
        "release",
        "release",
    )


async def test_a_change_of_branch_moves_no_closed_pull_request_and_no_task_without_one():
    w = await setup()
    await entered_qa(w)
    w.world.change_by_hand(1, PullState.CLOSED)
    await w.service.refresh()

    await w.service.rebase((12, 13), "release")

    assert forge_calls(w, "set_base") == []
