"""Landing a task through its pull request: the forge merges it, then the project's checkout comes up to date. On the
in-memory forge, a fake sandbox for git, and the in-memory repositories."""

import asyncio
import dataclasses
from datetime import UTC, datetime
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
from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.landing import (
    ARCHIVED_WAITING,
    LAND_BROKE,
    PULL_NOT_CLOSED,
    LandingService,
)
from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    DiscardResult,
    ForgeInfo,
    GitRefused,
    HeadNotReviewed,
    LandingStatus,
    LandResult,
    LandSpec,
    MergedResult,
    MergedSpec,
    NoteInfo,
    Origin,
    ProjectInfo,
    PullCheck,
    PullFailed,
    PullState,
    PushResult,
    PushSpec,
    Role,
    Run,
    RunRefused,
    RunStatus,
    SandboxUnreachable,
    SecretFound,
    TaskInfo,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.runs.domain.pull_landing import (
    CLOSED_BY_HAND,
    LEFT_OPEN,
    PullLanding,
)
from naas_abi_core.services.work.runs.domain.pull_requests import (
    BASE_MOVED,
    CLOSED_EMPTY,
    MERGED_ELSEWHERE,
    RECORD_LOST,
    PullRequestService,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
STANDARD, _ = seeded()
GITHUB = ForgeInfo("acme/web")
WEB = ProjectInfo(10, "web", "acme", (), workspace_id="acme", forge=GITHUB)
BRANCH = "work/12-fix-login"
COMMIT = "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d"
MERGED_COMMIT = "9f8e7d6c5b4a39281706f5e4d3c2b1a09f8e7d6c"
REBASED = "feedfacecafe0123456789abcdef0123456789ab"
PASSING = [PullCheck("test", CheckState.PASSING), PullCheck("lint", CheckState.PASSING)]
RUNNING = [PullCheck("test", CheckState.PENDING), PullCheck("lint", CheckState.PASSING)]
GONE = "PR #1 isn't on the forge any more. Move the task back to QA to open a new one, then land it."
CLOSED = CLOSED_BY_HAND.format(number=1)
MOVED = BASE_MOVED.format(number=1, now="release", base="main")
PR_1 = "https://forge.test/acme/web/pull/1"
BUILD = Run(
    "b1",
    12,
    10,
    Role.BUILDS,
    AgentPreset("claude"),
    RunStatus.STOPPED,
    T0,
    "in_progress",
    "build",
    branch=BRANCH,
    base="main",
    session_id="5b1c0a4e-1111-4222-8333-944445555666",
)


class Tasks:
    """Task 12 of project 10, on Standard, as the board gives it to landing and to its pull request."""

    def __init__(self, stage="done", target=None, lands=True):
        self.task_info = TaskInfo(
            12, 10, "Fix login", "", (), {}, stage=stage, target=target, lands=lands, workflow=STANDARD
        )  # fmt: skip
        self.written: list[str] = []
        self.sent_back = 0
        self.refusals = 0
        self.landed: list[int] = []
        self.parent: TaskInfo | None = (
            None  # task 12's parent, 31, once it is a subtask
        )

    async def project_ids(self):
        return [10]

    async def tasks_in(self, project_id):
        return [] if self.task_info.archived else [self.task_info]

    async def archived_in(self, project_id):
        return [self.task_info] if self.task_info.archived else []

    async def landing_refused(self, task_id):
        if task_id != 12:
            raise LookupError(task_id)
        self.refusals += 1

    async def moved_in(self, task_id):
        if task_id != 12:
            raise LookupError(task_id)

    async def task_landed(self, task_id):
        if task_id != 12:
            raise LookupError(task_id)
        self.refusals = 0
        self.landed.append(task_id)

    def choose_landing(self, lands):
        self.task_info = dataclasses.replace(self.task_info, lands=lands)

    def move(self, stage):
        self.task_info = dataclasses.replace(self.task_info, stage=stage)

    async def task(self, task_id):
        if task_id == 31 and self.parent is not None:
            return self.parent
        if task_id != 12:
            raise LookupError(task_id)
        if self.parent is not None:
            return dataclasses.replace(
                self.task_info,
                target=self.parent.target,
                base=self.parent.base or self.task_info.base,
            )
        return self.task_info

    async def add_note(self, task_id, body):
        if self.task_info.archived:
            raise LookupError("archived")
        self.written.append(body)

    async def send_back(self, task_id, column):
        if self.task_info.archived:
            raise LookupError("archived")
        self.sent_back += 1
        self.task_info = dataclasses.replace(self.task_info, stage=column)

    async def notes(self, task_id):
        return [NoteInfo("work service", body, T0) for body in self.written]


class Projects:
    def __init__(self, project=WEB):
        self.project_info = project

    async def project(self, project_id):
        return self.project_info


class Sandbox:
    """The task's sandbox as landing sees it (`Lands`): it pushes branches to the world's forge, lands with git, and
    brings the project's checkout up to date on a merge."""

    def __init__(
        self, world, found=(), push_fails=None, merge_result=None, merge_fails=None
    ):
        self.world = world
        self.commit = COMMIT
        self.remote_base = "main"  # the branch the base tracks on the remote
        self.found, self.push_fails = tuple(found), push_fails
        self.merge_result = merge_result or MergedResult(
            MERGED_COMMIT, "0dd5", "origin/main"
        )
        self.merge_fails = merge_fails
        self.pushes: list[PushSpec] = []
        self.merges: list[MergedSpec] = []
        self.lands: list[LandSpec] = []
        self.discards = []
        self.nothing: str | None = (
            None  # the branch has no commits ahead of main: the commit compared against
        )
        self.target = (
            "main"  # where the remote's branch for main is, as the push names it
        )
        self.put: str | None = (
            None  # the new branch's head once the task's branch is put onto it, None: made at the branch's head
        )

    async def push(self, spec):
        self.pushes.append(spec)
        if self.push_fails:
            raise self.push_fails
        if self.found:
            return PushResult(secrets_found=self.found)
        if self.nothing:
            return PushResult(
                "origin",
                base=self.target,
                commit=self.commit,  # the branch's head, as the forge has it
                unpushed="No commits ahead of main.",
                nothing=self.nothing,
                branch_commit=self.commit,
            )
        if spec.pin is not None and self.commit != spec.pin:
            raise HeadNotReviewed(None, spec.pin, self.commit)
        head = spec.head or spec.branch
        self.world.push(head, self.commit)
        # A new branch takes the task's branch as a merge commit (`put`), unless it is made at it.
        commit = (self.put or self.commit) if spec.head else self.commit
        return PushResult(
            "origin", head, self.remote_base, commit, branch_commit=self.commit
        )

    async def merged(self, spec):
        self.merges.append(spec)
        if self.merge_fails:
            raise self.merge_fails
        return self.merge_result

    async def head(self, repository, branch):
        return None

    async def land(self, spec):
        self.lands.append(spec)
        if spec.pin is not None and self.commit != spec.pin:
            raise HeadNotReviewed(None, spec.pin, self.commit)
        return LandResult(
            spec.base or "main", "c0ffee", f"origin/{spec.base}", onto="0dd5",
            pull_request="https://forge.test/acme/web/pull/new/x",
        )  # fmt: skip

    async def discard(self, spec):
        self.discards.append(spec)
        return DiscardResult()


async def setup(
    *,
    project=WEB,
    sandbox=None,
    opened=True,
    build=BUILD,
    **task,
):
    """A task of a project on GitHub with its pull request opened at QA (`opened`), waiting in QA to be moved to
    Done."""
    world = InMemoryForges()
    sandbox = sandbox or Sandbox(world)
    sandbox.world = world
    runs = InMemoryRunRepository()
    await runs.save(build)
    tasks = Tasks("qa", task.pop("target", None))
    tasks.task_info = dataclasses.replace(tasks.task_info, **task)
    projects = Projects(project)
    pulls_repository, landings = (
        InMemoryPullRequestRepository(),
        InMemoryLandingRepository(),
    )
    pulls = PullRequestService(
        tasks, projects, sandbox, runs, pulls_repository, world, clock=lambda: T0,
        landings=landings,
    )  # fmt: skip
    world.push(BRANCH, COMMIT)
    if opened:
        pulls.task_moved(12, "qa", "security")
        await pulls.settled()
    tasks.move("done")
    landing = PullLanding(
        pulls,
        runs,
        sandbox,
        check_every=0.01,
        head_every=0.001,
        head_tries=3,
        checks_grace=0.003,
    )

    def service():  # a restarted service builds another one on the same stores
        return LandingService(
            tasks, projects, sandbox, runs, landings, clock=lambda: T0, stop_wait=1.0, poll=0.001,
            pull_landing=landing,
        )  # fmt: skip

    heard = SimpleNamespace(failures=[], landed=[])
    landing_service = service()
    landing_service.on_failure(heard.failures.append)
    landing_service.on_landed(heard.landed.append)
    return SimpleNamespace(
        service=landing_service, again=service, tasks=tasks, sandbox=sandbox, world=world, pulls=pulls,
        records=pulls_repository, landings=landings, heard=heard, runs=runs, projects=projects,
    )  # fmt: skip


def done_pushes(w):
    """The pushes Done made: those that require a clean checkout, unlike QA's."""
    return [spec for spec in w.sandbox.pushes if spec.clean]


async def entered_done(w):
    w.service.task_moved(12, "done", "security")
    await w.service.settled()
    return await w.landings.get(12)


async def through_qa(w):
    """The task enters QA again (a review of what its branch holds now), then is moved to Done."""
    w.tasks.move("qa")
    w.pulls.task_moved(12, "qa", "security")
    await w.pulls.settled()
    w.tasks.move("done")


async def test_a_task_with_an_open_pull_request_waits_for_its_checks_then_merges_it_with_the_rebase_pinned_to_its_head():
    w = await setup()
    w.world.set_checks(1, RUNNING)

    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.05)
    waiting = await w.landings.get(12)

    assert (waiting.status, waiting.waiting, waiting.pull_number) == (
        LandingStatus.LANDING,
        "Waiting for checks on PR #1",
        1,
    )
    assert waiting.pull_request == PR_1
    assert (
        not any(call[0] == "merge" for call in w.world.calls) and w.sandbox.merges == []
    )

    w.world.set_checks(1, PASSING)
    await w.service.settled()
    landed = await w.landings.get(12)

    assert [call[1:] for call in w.world.calls if call[0] == "merge"] == [
        (GITHUB, 1, COMMIT)
    ]
    assert w.world.pinned(1) == COMMIT
    assert w.sandbox.merges == [
        MergedSpec(
            12, 10, BRANCH, "main", head=BRANCH, merged=COMMIT, repository="acme/web"
        )
    ]
    assert w.sandbox.lands == []  # git landed nothing
    assert (landed.status, landed.commit, landed.onto, landed.pushed_to, landed.waiting) == (
        LandingStatus.LANDED, MERGED_COMMIT, "0dd5", "origin/main", None
    )  # fmt: skip
    assert (
        landed.pull_request,
        landed.pull_number,
        landed.error,
        landed.branch_note,
    ) == (PR_1, 1, None, None)
    assert (await w.records.get(12)).state is PullState.MERGED
    assert w.heard.landed == [12] and w.tasks.landed == [12]


async def test_a_landing_that_waits_is_ended_by_leaving_done():
    w = await setup()
    w.world.set_checks(1, RUNNING)
    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.05)

    w.tasks.move("qa")
    w.service.task_moved(12, "qa", "done")
    await w.service.settled()
    landing = await w.landings.get(12)

    assert (landing.status, landing.waiting) == (LandingStatus.FAILED, None)
    assert "left" in landing.error and w.sandbox.merges == []
    w.world.set_checks(1, PASSING)
    await asyncio.sleep(0.05)
    assert w.sandbox.merges == [] and not any(
        call[0] == "merge" for call in w.world.calls
    )


async def test_a_task_archived_while_its_landing_waits_for_checks_says_so_and_merges_nothing():
    w = await setup()
    w.world.set_checks(1, RUNNING)
    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.05)

    w.tasks.task_info = dataclasses.replace(w.tasks.task_info, archived=True)
    await asyncio.sleep(0.05)
    await w.service.settled()
    landing = await w.landings.get(12)

    assert (landing.status, landing.error, landing.waiting) == (
        LandingStatus.FAILED,
        ARCHIVED_WAITING,
        None,
    )
    assert w.sandbox.merges == [] and not any(
        call[0] == "merge" for call in w.world.calls
    )


async def test_a_project_whose_forge_changed_after_qa_merges_the_pull_request_on_its_record_and_opens_none_elsewhere():
    """Done reads the record's forge first: it never opens a second pull request on the new forge and leaves the first
    one open."""
    w = await setup()
    gitlab = ForgeInfo("gitlab:globex/web")
    w.projects.project_info = dataclasses.replace(WEB, forge=gitlab)

    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED and landed.pull_number == 1
    assert w.world.pull(1).state is PullState.MERGED
    assert not [call for call in w.world.calls if gitlab in call]


async def test_a_restart_during_the_wait_resumes_it():
    w = await setup()
    w.world.set_checks(1, RUNNING)
    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.05)
    assert (await w.landings.get(12)).waiting == "Waiting for checks on PR #1"
    # The API restarts: its landing service is another one, over the same stores. The old one dies with it.
    for pending in list(w.service._pending):
        pending.cancel()
    await asyncio.gather(*w.service._pending, return_exceptions=True)
    restarted = w.again()
    assert (await w.landings.get(12)).status is LandingStatus.LANDING

    await restarted.adopt()
    await asyncio.sleep(0.05)
    assert (await w.landings.get(12)).waiting == "Waiting for checks on PR #1"
    w.world.set_checks(1, PASSING)
    await restarted.settled()

    landed = await w.landings.get(12)
    assert (landed.status, landed.commit) == (LandingStatus.LANDED, MERGED_COMMIT)
    assert w.world.pinned(1) == COMMIT


async def test_a_landing_cut_short_before_it_waited_still_fails_for_a_retry_after_a_restart():
    w = await setup()
    await entered_done(w)
    await w.landings.save(
        dataclasses.replace(
            await w.landings.get(12),
            status=LandingStatus.LANDING,
            waiting=None,
            ended_at=None,
        )
    )

    await w.again().adopt()

    landing = await w.landings.get(12)
    assert (landing.status, landing.error) == (
        LandingStatus.FAILED,
        "The work service restarted while it was landing: Retry.",
    )


async def test_failing_checks_fail_the_landing_with_their_names_no_agent_and_a_retry_merges_once_they_pass():
    w = await setup()
    w.world.set_checks(
        1,
        [
            PullCheck("test", CheckState.FAILING),
            PullCheck("e2e", CheckState.FAILING),
            PullCheck("lint", CheckState.PASSING),
        ],
    )

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED and failed.git_refused is False
    assert "test, e2e" in failed.error and "Retry" in failed.error
    assert (failed.pull_number, w.tasks.refusals, w.heard.failures) == (1, 0, [failed])
    assert not any(call[0] == "merge" for call in w.world.calls)

    w.world.set_checks(1, PASSING)
    await w.service.land(12)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_a_conflict_sends_the_task_back_to_its_builder_and_its_new_push_lands_once_it_is_done_again():
    w = await setup()
    w.world.set_conflicting(1)

    stopped = await entered_done(w)

    assert (stopped.status, stopped.git_refused, w.tasks.refusals) == (
        LandingStatus.CONFLICT,
        False,
        0,
    )
    assert (stopped.base, stopped.pull_number) == ("main", 1)
    assert w.tasks.sent_back == 1 and w.sandbox.merges == []
    [note] = w.tasks.written
    assert "it conflicts with main on the forge, so nothing landed" in note
    assert "`git rebase origin/main`" in note and "--force-with-lease" in note
    # The builder rebases the branch onto the forge's main and pushes it: the forge sees no conflict any more. The
    # task goes through QA again on its way to Done, where the new head is reviewed.
    w.sandbox.commit = REBASED
    w.world.pull(1).mergeable = True
    await through_qa(w)

    await entered_done(w)

    assert w.world.pinned(1) == REBASED
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_a_head_that_moved_between_the_read_and_the_merge_merges_nothing_and_a_retry_does_not_merge_it_either():
    w = await setup()
    real = w.world.merge

    async def moved(forge, number, head_commit, base):
        w.world.push(BRANCH, REBASED)
        w.sandbox.commit = REBASED  # the agent's push: the branch is at it now
        await real(forge, number, head_commit, base)

    w.world.merge = moved

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED and not failed.git_refused
    assert "head moved after it was read at 1a2b3c4d" in failed.error
    assert (
        "Move the task back to QA (or send it back) for a review of the new head"
        in failed.error
    )
    assert w.world.pull(1).state is PullState.OPEN and w.sandbox.merges == []

    w.world.merge = real
    await w.service.land(12)  # Retry
    await w.service.settled()

    again = await w.landings.get(12)
    assert again.status is LandingStatus.FAILED
    assert "head moved after the review at 1a2b3c4d: it is feedface now" in again.error
    assert not any(call[0] == "merge" and call[-1] == REBASED for call in w.world.calls)
    assert w.world.pull(1).state is PullState.OPEN and w.sandbox.merges == []


async def test_any_other_refusal_of_the_forge_fails_the_landing_with_its_reason_for_a_retry():
    w = await setup()
    w.world.refuse_merges("2 approving reviews are required")

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED and failed.git_refused is False
    assert "2 approving reviews are required" in failed.error and "#1" in failed.error
    assert w.tasks.refusals == 0 and w.sandbox.merges == []
    w.world.refuse_merges(None)
    await w.service.land(12)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_a_forge_that_does_not_answer_fails_the_landing_for_a_retry():
    w = await setup()
    w.world.unreachable()

    failed = await entered_done(w)

    assert (failed.status, failed.error, failed.git_refused) == (
        LandingStatus.FAILED,
        "The forge did not answer. Retry once it does.",
        False,
    )
    assert done_pushes(w) == [] and w.sandbox.merges == [] and w.sandbox.lands == []


async def test_a_pull_request_merged_by_hand_only_runs_the_local_part():
    w = await setup()
    w.world.change_by_hand(1, PullState.MERGED)

    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED and landed.pull_number == 1
    assert not any(call[0] == "merge" for call in w.world.calls)
    assert [(spec.head, spec.merged) for spec in w.sandbox.merges] == [
        (BRANCH, COMMIT)
    ]  # the commit the forge merged
    assert done_pushes(w) == [] and len(w.sandbox.pushes) == 1  # only QA's push


async def test_a_pull_request_merged_by_hand_while_the_task_went_back_for_more_removes_nothing_and_fails_for_a_retry():
    w = await setup()
    w.world.change_by_hand(1, PullState.MERGED)
    w.sandbox.merge_result = MergedResult(
        unmerged="1 commit it didn't merge and files that aren't committed (scratch.py)"
    )

    failed = await entered_done(w)

    assert (
        failed.status is LandingStatus.FAILED and failed.git_refused is False
    )  # no Done agent: it may not commit
    assert failed.error.startswith(
        "PR #1 is merged on the forge, but the branch has work it doesn't hold: 1 commit it didn't merge"
    )
    assert "so nothing was removed" in failed.error and "Retry" in failed.error
    assert w.tasks.refusals == 0 and w.tasks.landed == [] and w.heard.landed == []
    # Once the work is dealt with, the Retry finishes it.
    w.sandbox.merge_result = MergedResult(MERGED_COMMIT, "0dd5", "origin/main")
    await w.service.land(12)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_the_same_goes_for_a_pull_request_that_merges_between_the_read_and_the_merge():
    w = await setup()
    w.sandbox.merge_result = MergedResult(unmerged="2 commits it didn't merge")
    w.world.merge_refusal = "Pull request is already merged"
    real = w.world.merge

    async def merged_by_hand(forge, number, head_commit, base):
        w.world.change_by_hand(number, PullState.MERGED)
        await real(forge, number, head_commit, base)

    w.world.merge = merged_by_hand

    failed = await entered_done(w)

    assert (
        failed.status is LandingStatus.FAILED
        and "2 commits it didn't merge" in failed.error
    )


async def test_a_forge_that_has_not_worked_out_whether_it_merges_is_asked_again_after_a_push():
    w = await setup(opened=False)  # Done pushes the branch and opens its pull request
    answers = [None, None]
    real = w.world.pull_request

    async def pull_request(forge, number):
        status = await real(forge, number)
        if status.state is PullState.OPEN and status.head_commit == COMMIT and answers:
            answers.pop()
            return dataclasses.replace(status, mergeable=None)
        return status

    w.world.pull_request = pull_request

    landed = await entered_done(w)

    assert (
        landed.status is LandingStatus.LANDED and answers == []
    )  # asked again, not merged on a guess
    assert w.world.pinned(1) == COMMIT


async def test_a_pull_request_closed_by_hand_fails_with_the_reason_and_changes_nothing():
    w = await setup()
    w.world.change_by_hand(1, PullState.CLOSED)

    failed = await entered_done(w)

    assert (failed.status, failed.error) == (LandingStatus.FAILED, CLOSED)
    assert (
        failed.git_refused is False and done_pushes(w) == [] and w.sandbox.merges == []
    )
    w.world.change_by_hand(1, PullState.OPEN)
    await w.service.land(12)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_a_pull_request_the_forge_no_longer_has_says_how_to_open_a_new_one():
    w = await setup()
    w.world.forget(1)

    failed = await entered_done(w)

    assert failed.error == GONE


async def test_a_task_that_skipped_qa_has_its_pull_request_opened_before_it_is_merged():
    w = await setup(opened=False)

    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED and landed.pull_number == 1
    assert [
        call[0] for call in w.world.calls if call[0] in ("open_or_update", "merge")
    ] == ["open_or_update", "merge"]
    assert w.sandbox.pushes == [
        PushSpec(12, 10, BRANCH, "main", repository="acme/web", clean=True)
    ]
    assert w.sandbox.lands == []


def checks_on_open(w, checks):
    """The forge lists `checks` on the pull request as soon as it is opened (not on a later update)."""
    real = w.world.open_or_update
    listed: set[int] = set()

    async def opened(*args, **kwargs):
        status = await real(*args, **kwargs)
        if status.number not in listed:
            listed.add(status.number)
            w.world.set_checks(status.number, checks)
        return status

    w.world.open_or_update = opened


async def test_a_pull_request_done_opened_itself_lands_after_a_restart_during_its_checks():
    w = await setup(opened=False)  # no review: the task went to Done from In progress
    checks_on_open(w, RUNNING)
    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.05)
    assert (await w.landings.get(12)).waiting == "Waiting for checks on PR #1"
    record = await w.records.get(12)
    assert (record.review_entered, record.reviewed) == (
        False,
        COMMIT,
    )  # the head Done read and opened it at
    for pending in list(w.service._pending):
        pending.cancel()
    await asyncio.gather(*w.service._pending, return_exceptions=True)
    restarted = w.again()

    await restarted.adopt()
    await asyncio.sleep(0.05)
    w.world.set_checks(1, PASSING)
    await restarted.settled()

    landed = await w.landings.get(12)
    assert (landed.status, landed.commit) == (LandingStatus.LANDED, MERGED_COMMIT)
    assert w.world.pinned(1) == COMMIT


async def test_a_retry_of_a_pull_request_done_opened_itself_merges_once_its_checks_pass_but_not_a_later_push():
    w = await setup(opened=False)
    checks_on_open(w, [PullCheck("test", CheckState.FAILING)])
    failed = await entered_done(w)
    assert "Checks failed on PR #1" in failed.error

    w.world.set_checks(1, PASSING)
    w.sandbox.commit = REBASED  # pushed after Done read the branch
    await w.service.land(12)
    await w.service.settled()

    refused = await w.landings.get(12)
    assert refused.status is LandingStatus.FAILED
    assert refused.error.startswith(
        "PR #1's head moved after the review at 1a2b3c4d: it is feedface now, so nothing merged."
    )
    assert not any(call[0] == "merge" for call in w.world.calls)

    w.sandbox.commit = COMMIT  # the branch is back at the head Done read
    await w.service.land(12)
    await w.service.settled()
    landed = await w.landings.get(12)
    assert landed.status is LandingStatus.LANDED, landed.error
    assert w.world.pinned(1) == COMMIT


async def test_a_pull_request_done_opened_itself_gets_a_review_when_the_task_enters_qa_and_a_re_open_keeps_it():
    w = await setup(opened=False)
    checks_on_open(w, [PullCheck("test", CheckState.FAILING)])
    await entered_done(w)  # Done opened PR #1 at COMMIT; its checks fail
    w.world.set_checks(1, PASSING)
    w.sandbox.commit = REBASED  # the task went back for a fix

    entered = await enters_qa(w)  # a second entry: a new review, at the new head
    assert (entered.review_entered, entered.reviewed, entered.pushed) == (
        True,
        REBASED,
        REBASED,
    )
    w.sandbox.commit = "0" * 40  # pushed while the task is still in QA
    reopened = await w.pulls.open(12)
    assert (reopened.reviewed, reopened.failed) == (REBASED, True)  # a re-open keeps it
    w.sandbox.commit = REBASED
    w.tasks.move("done")

    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED, landed.error
    assert merges(w) == [REBASED]


async def test_a_task_whose_project_turned_pull_requests_off_is_told_to_turn_them_on_for_a_new_review():
    w = await setup()  # PR #1 reviewed at COMMIT
    off = Projects(dataclasses.replace(WEB, pull_requests=False))
    w.service._projects = off
    w.pulls._projects = off
    w.sandbox.commit = REBASED
    await enters_qa(w)  # no new review while pull requests are off
    w.tasks.move("done")

    failed = await entered_done(w)

    assert failed.error == (
        "PR #1's head moved after the review at 1a2b3c4d: it is feedface now, so nothing merged. The work service "
        "merges only the head that was reviewed, and the task gets no new review while web has pull requests off or "
        "names no repository. Turn pull requests on again (or name the repository again), move the task back to QA "
        "for a review of the new head, then move it to Done again."
    )
    assert not any(call[0] == "merge" for call in w.world.calls)


async def test_a_pull_request_that_could_not_be_opened_fails_the_landing_with_the_reason_for_a_retry():
    w = await setup(opened=False)
    w.world.refusal = "GraphQL: Resource not accessible by integration"

    failed = await entered_done(w)

    assert (
        failed.status is LandingStatus.FAILED
        and "Resource not accessible" in failed.error
    )
    assert (
        failed.git_refused is False and w.sandbox.lands == [] and w.sandbox.merges == []
    )


async def test_a_branch_moved_after_the_review_merges_nothing_and_the_task_says_why():
    w = await setup()
    w.sandbox.commit = REBASED  # pushed after the task entered QA, before Done

    failed = await entered_done(w)

    assert [(spec.lease, spec.clean) for spec in done_pushes(w)] == [(COMMIT, True)]
    assert failed.status is LandingStatus.FAILED and failed.git_refused is False
    assert failed.error == (
        "PR #1's head moved after the review at 1a2b3c4d: it is feedface now, so nothing merged. The work service "
        "merges only the head that was reviewed. Move the task back to QA (or send it back) for a review of the new "
        "head, then move it to Done again."
    )
    assert failed.pull_number == 1 and w.tasks.refusals == 0 and w.tasks.sent_back == 0
    assert (
        not any(call[0] == "merge" for call in w.world.calls) and w.sandbox.merges == []
    )
    record = await w.records.get(12)
    assert (record.pushed, record.failed) == (
        COMMIT,
        False,
    )  # still the head that was reviewed


async def test_a_retry_after_a_push_after_the_review_refuses_again():
    w = await setup()
    w.sandbox.commit = REBASED
    await entered_done(w)

    await w.service.land(12)
    await w.service.settled()

    failed = await w.landings.get(12)
    assert failed.status is LandingStatus.FAILED
    assert "head moved after the review at 1a2b3c4d" in failed.error
    assert not any(call[0] == "merge" for call in w.world.calls)
    assert (await w.records.get(12)).pushed == COMMIT


async def test_the_new_head_lands_once_the_task_went_through_qa_again():
    w = await setup()
    w.sandbox.commit = REBASED
    await entered_done(w)

    await through_qa(
        w
    )  # QA updates the pull request at the new head: that is the head reviewed now
    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED
    assert [call[-1] for call in w.world.calls if call[0] == "merge"] == [REBASED]
    assert (await w.records.get(12)).pushed == REBASED


async def test_a_push_during_qa_does_not_move_the_head_that_was_reviewed_when_the_pull_request_is_read():
    w = await setup()
    w.tasks.move("qa")
    w.world.push(BRANCH, REBASED)  # the agent pushes while the task is in QA
    w.sandbox.commit = REBASED

    await w.pulls.refresh()
    record = await w.records.get(12)
    assert (record.head_commit, record.pushed) == (REBASED, COMMIT)

    w.tasks.move("done")
    failed = await entered_done(w)
    assert "head moved after the review at 1a2b3c4d" in failed.error
    assert not any(call[0] == "merge" for call in w.world.calls)


def opens(w) -> int:
    """How many times the forge was asked to open or update a pull request."""
    return sum(1 for call in w.world.calls if call[0] == "open_or_update")


async def test_a_re_open_in_qa_keeps_the_head_that_was_reviewed_and_done_does_not_merge_the_new_one():
    w = await setup()
    w.tasks.move("qa")
    w.sandbox.commit = (
        REBASED  # the agent pushes after the review, while the task is still in QA
    )
    before = opens(w)

    record = await w.pulls.open(12)

    assert (record.number, record.pushed, record.failed) == (1, COMMIT, True)
    assert record.reason == (
        "PR #1's head moved after the review at 1a2b3c4d: it is feedface now, so nothing was opened or updated: a "
        "re-open keeps the head that was reviewed. Send the task back (or move it out of QA), then move it to QA "
        "again for a review of the new head."
    )
    assert opens(w) == before
    w.tasks.move("done")
    failed = await entered_done(w)
    assert (
        "PR #1's head moved after the review at 1a2b3c4d: it is feedface now"
        in failed.error
    )
    assert not any(call[0] == "merge" for call in w.world.calls)


async def test_a_retry_in_qa_keeps_the_head_that_was_reviewed():
    w = await setup()
    w.tasks.move("qa")
    w.sandbox.commit = REBASED
    before = opens(w)

    await w.pulls.retry(12)
    await w.pulls.settled()

    record = await w.records.get(12)
    assert (record.pushed, record.failed) == (COMMIT, True)
    assert "a re-open keeps the head that was reviewed" in record.reason
    assert opens(w) == before


async def test_a_re_open_in_qa_at_the_head_that_was_reviewed_updates_the_pull_request():
    w = await setup()
    w.tasks.move("qa")
    before = opens(w)

    record = await w.pulls.open(12)

    assert (record.number, record.pushed, record.failed) == (1, COMMIT, False)
    assert opens(w) == before + 1


@pytest.mark.parametrize(
    "unreviewed",
    [
        {"reviewed": None},  # the review read no head
        {
            "reviewed": None,
            "review_entered": False,
        },  # a pull request the work service follows, with no review
    ],
)
async def test_a_pull_request_with_no_head_that_was_reviewed_merges_nothing(unreviewed):
    w = await setup()
    record = await w.records.get(12)
    await w.records.save(dataclasses.replace(record, **unreviewed))

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert failed.error.startswith(
        "PR #1 has no head that was reviewed, so nothing merged. The work service merges only the head that was "
        "reviewed. Move the task back to QA"
    )
    assert (
        not any(call[0] == "merge" for call in w.world.calls) and w.sandbox.merges == []
    )


async def failed_open_at_qa(w):
    """The task enters QA, and the forge refuses to open its pull request: the record keeps the head QA read."""
    w.tasks.move("qa")
    w.world.refusal = "the forge is down"
    w.pulls.task_moved(12, "qa", "security")
    await w.pulls.settled()
    w.world.refusal = None
    record = await w.records.get(12)
    assert (record.number, record.pushed, record.pushed_head, record.failed) == (
        None,
        COMMIT,
        BRANCH,
        True,
    )


async def test_a_push_after_a_failed_open_at_qa_merges_nothing_and_opens_nothing():
    w = await setup(opened=False)
    await failed_open_at_qa(w)
    w.sandbox.commit = REBASED
    w.tasks.move("done")

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert failed.error.startswith(
        "The task's branch moved after the review at 1a2b3c4d: it is feedface now, so nothing merged."
    )
    assert opens(w) == 0 and not any(call[0] == "merge" for call in w.world.calls)
    assert w.sandbox.lands == []  # and no merge of the branch as it is now either


async def test_the_head_read_at_a_failed_open_lands_once_done_opens_its_pull_request():
    w = await setup(opened=False)
    await failed_open_at_qa(w)
    w.tasks.move("done")

    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED and landed.pull_number == 1
    assert [call[-1] for call in w.world.calls if call[0] == "merge"] == [COMMIT]


async def test_a_branch_put_back_onto_its_target_after_the_review_is_not_nothing_to_land():
    w = await setup()
    w.sandbox.nothing = EMPTY_AT  # the branch was reset to main after the review
    w.sandbox.commit = EMPTY_AT

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert (
        "PR #1's head moved after the review at 1a2b3c4d: it is be4e00be now"
        in failed.error
    )
    assert w.world.pull(1).state is PullState.OPEN  # not closed as empty
    assert w.sandbox.merges == [] and w.tasks.landed == []


async def test_a_branch_deleted_after_the_review_merges_nothing():
    w = await setup()
    real_push = w.sandbox.push

    async def gone(spec):
        if not spec.clean:
            return await real_push(spec)
        w.sandbox.pushes.append(spec)
        return PushResult(unpushed=f"The agent did not push {BRANCH}.")

    w.sandbox.push = gone

    failed = await entered_done(w)

    assert (
        "PR #1's head moved after the review at 1a2b3c4d: it is not on the forge now"
        in failed.error
    )
    assert (
        not any(call[0] == "merge" for call in w.world.calls) and w.sandbox.lands == []
    )


async def enters_qa(w):
    """The task enters QA: a new review starts."""
    w.tasks.move("qa")
    w.pulls.task_moved(12, "qa", "security")
    await w.pulls.settled()
    return await w.records.get(12)


def merges(w) -> list[str]:
    """The heads the forge was asked to merge."""
    return [call[-1] for call in w.world.calls if call[0] == "merge"]


async def test_a_branch_put_back_onto_its_target_before_qa_again_ends_as_nothing_to_land():
    w = await setup()  # PR #1 reviewed at COMMIT
    await emptied(
        w
    )  # the change went upstream: the builder put the branch back onto main
    w.sandbox.commit = EMPTY_AT

    entered = await enters_qa(w)
    assert (entered.review_entered, entered.reviewed) == (True, EMPTY_AT)
    w.tasks.move("done")
    landed = await entered_done(w)

    assert (landed.status, landed.error) == (LandingStatus.LANDED, None)
    assert w.tasks.written[0].startswith("Nothing to land:") and merges(w) == []


async def test_an_empty_branch_at_qa_then_a_push_merges_nothing():
    w = await setup(opened=False)
    await emptied(w)
    w.sandbox.commit = EMPTY_AT
    entered = await enters_qa(w)
    assert (entered.number, entered.reviewed) == (None, EMPTY_AT)
    w.sandbox.nothing, w.sandbox.commit = None, REBASED  # pushed after the review
    w.tasks.move("done")

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert failed.error.startswith(
        "The task's branch moved after the review at be4e00be: it is feedface now, so nothing merged."
    )
    assert opens(w) == 0 and merges(w) == [] and w.sandbox.lands == []


async def test_a_branch_missing_at_qa_then_a_push_merges_nothing_until_a_retry_in_qa_reads_it():
    w = await setup(opened=False)
    real_push = w.sandbox.push

    async def missing(spec):
        w.sandbox.pushes.append(spec)
        return PushResult(unpushed=f"The agent did not push {BRANCH}.")

    w.sandbox.push = missing
    entered = await enters_qa(w)
    assert (entered.review_entered, entered.reviewed) == (True, None)
    w.sandbox.push, w.sandbox.commit = real_push, REBASED  # pushed after the review
    w.tasks.move("done")

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert failed.error.startswith(
        "The task's pull request has no head that was reviewed, so nothing merged."
    )
    assert opens(w) == 0 and merges(w) == [] and w.sandbox.lands == []

    # The same stay in QA had read no head: a retry there reads one, and it is the head reviewed.
    w.tasks.move("qa")
    await w.pulls.retry(12)
    await w.pulls.settled()
    record = await w.records.get(12)
    assert (record.number, record.reviewed, record.failed) == (1, REBASED, False)
    w.tasks.move("done")
    assert (await entered_done(w)).status is LandingStatus.LANDED
    assert merges(w) == [REBASED]


async def test_a_push_step_that_failed_at_qa_merges_nothing_and_a_retry_there_opens_and_reviews_the_head():
    w = await setup()  # PR #1 reviewed at COMMIT
    w.sandbox.commit = REBASED  # the builder pushed more, then the task went back to QA
    w.sandbox.push_fails = SandboxUnreachable()

    entered = await enters_qa(w)

    assert (entered.number, entered.pushed, entered.failed) == (1, COMMIT, True)
    assert (entered.review_entered, entered.reviewed) == (True, None)
    w.sandbox.push_fails = None  # the sandbox answers again at Done
    w.tasks.move("done")
    failed = await entered_done(w)
    assert failed.error.startswith(
        "PR #1 has no head that was reviewed, so nothing merged."
    )
    assert merges(w) == []

    w.tasks.move("qa")
    before = opens(w)
    await w.pulls.retry(12)
    await w.pulls.settled()
    record = await w.records.get(12)
    assert (record.reviewed, record.pushed, record.failed) == (REBASED, REBASED, False)
    assert (
        opens(w) == before + 1
    )  # nobody saw it before: the retry updates the pull request for the review
    w.tasks.move("done")
    assert (await entered_done(w)).status is LandingStatus.LANDED
    assert merges(w) == [REBASED]


async def test_a_retry_with_no_lease_keeps_the_head_this_stay_in_qa_already_read():
    w = await setup(opened=False)
    await emptied(w)
    w.sandbox.commit = EMPTY_AT
    entered = await enters_qa(w)
    assert (entered.pushed, entered.reviewed) == (
        None,
        EMPTY_AT,
    )  # nothing pushed: no lease
    w.sandbox.nothing, w.sandbox.commit = None, REBASED

    await w.pulls.retry(12)
    await w.pulls.settled()

    record = await w.records.get(12)
    assert (record.number, record.pushed, record.reviewed, record.failed) == (
        None,
        None,
        EMPTY_AT,
        True,
    )
    assert "a re-open keeps the head that was reviewed" in record.reason
    assert opens(w) == 0


async def test_pull_requests_turned_off_after_a_failed_open_at_qa_merge_nothing():
    w = await setup(opened=False)
    await failed_open_at_qa(w)
    off = Projects(dataclasses.replace(WEB, pull_requests=False))
    w.service._projects = off
    w.pulls._projects = off
    w.tasks.move("done")

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert failed.error == (
        "Pull requests are off for web. The work service merges only the head that was reviewed, through its pull "
        "request: fix that, then Retry, or move the task to QA again."
    )
    assert w.sandbox.lands == [] and merges(w) == [] and opens(w) == 0


async def test_a_project_that_names_no_repository_after_a_failed_open_at_qa_merges_nothing():
    w = await setup(opened=False)
    await failed_open_at_qa(w)
    gone = Projects(dataclasses.replace(WEB, forge=None))
    w.service._projects = gone
    w.pulls._projects = gone
    w.tasks.move("done")

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert failed.error.startswith("web names no repository now, so nothing merged")
    assert w.sandbox.lands == [] and merges(w) == []


async def test_an_entry_into_qa_with_pull_requests_off_starts_no_review_and_lands_with_git():
    w = await setup(opened=False)
    await failed_open_at_qa(w)  # a review started, and read a head
    off = Projects(dataclasses.replace(WEB, pull_requests=False))
    w.service._projects = off
    w.pulls._projects = off

    entered = await enters_qa(w)  # pull requests are off now: no review there
    assert (entered.review_entered, entered.reviewed) == (False, None)
    w.tasks.move("done")
    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED and len(w.sandbox.lands) == 1


async def test_an_entry_into_qa_with_pull_requests_off_keeps_the_review_of_a_pull_request_it_follows():
    w = await setup()  # PR #1 reviewed at COMMIT
    off = Projects(dataclasses.replace(WEB, pull_requests=False))
    w.service._projects = off
    w.pulls._projects = off

    entered = await enters_qa(w)
    assert (entered.number, entered.reviewed) == (1, COMMIT)
    w.tasks.move("done")
    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED and merges(w) == [COMMIT]


async def test_a_push_the_sandbox_skipped_fails_the_landing_instead_of_merging_the_commit_pushed_before():
    w = await setup()
    real_push = w.sandbox.push

    async def skipped(spec):
        if not spec.clean:
            return await real_push(spec)
        w.sandbox.pushes.append(spec)
        return PushResult(
            commit=COMMIT, unpushed="`main` isn't on `origin`: nothing was pushed."
        )

    w.sandbox.push = skipped

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED and failed.git_refused is False
    assert (
        "`main` isn't on `origin`" in failed.error
        and "PR #1 would merge an older commit" in failed.error
    )
    assert failed.pull_number == 1
    assert (
        not any(call[0] == "merge" for call in w.world.calls) and w.sandbox.merges == []
    )
    assert (await w.records.get(12)).pushed == COMMIT  # still the commit pushed at QA


async def test_the_forge_slow_to_show_the_push_is_waited_for_a_moment_then_it_fails_for_a_retry():
    w = await setup()
    real_push = w.sandbox.push

    async def push_that_the_forge_does_not_see(spec):
        result = await real_push(spec)
        w.world.push(spec.branch, MERGED_COMMIT)  # the forge still shows another commit
        return result

    w.sandbox.push = push_that_the_forge_does_not_see

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED and "still shows" in failed.error
    assert (
        "not the 1a2b3c4d that was reviewed, so nothing merged. If the branch moved:"
        in failed.error
    )
    assert not any(call[0] == "merge" for call in w.world.calls)


async def test_a_checkout_with_changes_that_are_not_committed_is_a_git_refusal_the_agent_clears():
    w = await setup()
    w.sandbox.push_fails = GitRefused(
        "The task's checkout has changes that aren't committed: out.txt. Commit or remove them, then Retry."
    )

    failed = await entered_done(w)

    assert (failed.status, failed.git_refused, w.tasks.refusals) == (
        LandingStatus.FAILED,
        True,
        1,
    )
    assert "out.txt" in failed.error and failed.pull_number == 1
    assert w.sandbox.merges == []


async def test_a_value_of_a_secret_in_the_branch_sends_the_task_back_as_landing_does():
    w = await setup()
    w.sandbox.found = (SecretFound("STRIPE_KEY", "c0ffee000001", "app.py"),)

    landing = await entered_done(w)

    assert landing.status is LandingStatus.CONFLICT
    assert w.tasks.sent_back == 1
    assert (
        "commit c0ffee000001 holds the value of STRIPE_KEY in `app.py`"
        in w.tasks.written[0]
    )
    assert w.sandbox.merges == [] and not any(
        call[0] == "merge" for call in w.world.calls
    )


async def test_the_pull_request_is_merged_on_the_forge_even_when_the_local_target_could_not_move():
    note = (
        "main in the project's checkout is behind origin/main: main has commits the remote doesn't. Update it there "
        "yourself."
    )
    w = await setup(
        sandbox=Sandbox(
            InMemoryForges(),
            merge_result=MergedResult(MERGED_COMMIT, "0dd5", "origin/main", note),
        )
    )

    landed = await entered_done(w)

    assert (landed.status, landed.branch_note) == (LandingStatus.LANDED, note)
    assert w.heard.landed == [12]


async def test_a_checkout_that_cannot_come_up_to_date_after_the_merge_fails_the_landing_and_the_retry_runs_only_that():
    w = await setup()
    w.sandbox.merge_fails = GitRefused("origin can't be reached.")

    failed = await entered_done(w)

    assert (
        failed.status is LandingStatus.FAILED
        and "PR #1 is merged on the forge" in failed.error
    )
    assert (
        "origin can't be reached" in failed.error
        and "Retry finishes it" in failed.error
    )
    assert (await w.records.get(12)).state is PullState.MERGED
    w.sandbox.merge_fails = None
    await w.service.land(12)
    await w.service.settled()

    assert (await w.landings.get(12)).status is LandingStatus.LANDED
    assert (
        len([call for call in w.world.calls if call[0] == "merge"]) == 1
    )  # merged once


async def test_a_sandbox_that_does_not_answer_after_the_merge_fails_the_landing_and_the_retry_finishes_it():
    w = await setup()
    w.sandbox.merge_fails = SandboxUnreachable("no answer")

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED and failed.git_refused is False
    assert (
        failed.error
        == "PR #1 is merged on the forge, but the task's sandbox did not answer. Retry finishes it."
    )
    w.sandbox.merge_fails = None
    await w.service.land(12)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_a_new_branch_task_lands_and_pushes_as_today_over_what_qa_pushed_and_leaves_its_pull_request_open():
    w = await setup(
        opened=False,
        target="125-fix-login",
        new_branch=True,
        made_from="main",
        new_from="main",
    )
    build = dataclasses.replace(await w.runs.get("b1"), base="125-fix-login")
    await w.runs.save(build)
    w.tasks.move("qa")
    w.pulls.task_moved(12, "qa", "security")
    await w.pulls.settled()
    record = await w.records.get(12)
    assert (
        record.number == 1
        and record.pushed_head == "125-fix-login"
        and record.base == "main"
    )
    w.tasks.move("done")

    landed = await entered_done(w)

    [spec] = w.sandbox.lands
    assert (spec.new_branch, spec.base, spec.lease) == (True, "125-fix-login", COMMIT)
    assert spec.pin == COMMIT  # the head of the task's branch that QA read
    assert w.sandbox.merges == [] and not any(
        call[0] == "merge" for call in w.world.calls
    )
    assert landed.status is LandingStatus.LANDED and landed.pull_request == PR_1
    assert landed.pull_number == 1  # what the page needs to say it stays open
    left = await w.records.get(12)
    assert (left.state, left.reason) == (PullState.OPEN, LEFT_OPEN)


NEW = "125-fix-login"
REVIEW_AGAIN = (
    "The work service merges only the head that was reviewed. Move the task back to QA (or send it back) for a "
    "review of the new head, then move it to Done again."
)


async def new_branch_task(put=None, qa=True):
    """A task that lands on a new branch, made from main; its branch is at COMMIT when it enters QA (`qa`), where
    the new branch takes it (at `put`, a merge, else at COMMIT itself). Then it is moved to Done."""
    w = await setup(
        opened=False, target=NEW, new_branch=True, made_from="main", new_from="main"
    )
    await w.runs.save(dataclasses.replace(await w.runs.get("b1"), base=NEW))
    w.sandbox.put = put
    if qa:
        await enters_qa(w)
    w.tasks.move("done")
    return w


async def test_a_new_branch_task_with_a_push_after_qa_merges_nothing_and_lands_once_through_qa_again():
    w = await new_branch_task(put=MERGED_COMMIT)
    record = await w.records.get(12)
    assert (record.reviewed, record.reviewed_from) == (MERGED_COMMIT, COMMIT)
    w.sandbox.commit = REBASED  # pushed after the review

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert failed.error == (
        "The task's branch moved after the review at 1a2b3c4d: it is feedface now, so nothing merged. "
        + REVIEW_AGAIN
    )
    # Refused at the forge's read: nothing merged.
    assert [spec.pin for spec in w.sandbox.lands] == [COMMIT]
    assert w.tasks.landed == [] and w.heard.landed == []
    assert (await w.records.get(12)).reason != LEFT_OPEN

    # A Retry refuses again: the record keeps the head that was reviewed.
    await w.service.land(12)
    await w.service.settled()
    again = await w.landings.get(12)
    assert (again.status, again.error) == (LandingStatus.FAILED, failed.error)
    assert [spec.pin for spec in w.sandbox.lands] == [COMMIT, COMMIT]

    # Through QA again: the new head is the one reviewed, and Done lands it.
    await through_qa(w)
    assert (await w.records.get(12)).reviewed_from == REBASED
    landed = await entered_done(w)
    assert landed.status is LandingStatus.LANDED and landed.pull_number == 1
    assert w.sandbox.lands[-1].pin == REBASED
    assert w.tasks.landed == [12]


async def test_a_new_branch_task_whose_review_read_no_head_merges_nothing():
    w = await setup(
        opened=False, target=NEW, new_branch=True, made_from="main", new_from="main"
    )
    await w.runs.save(dataclasses.replace(await w.runs.get("b1"), base=NEW))
    w.sandbox.push_fails = SandboxUnreachable()
    entered = await enters_qa(w)
    assert (entered.review_entered, entered.reviewed, entered.reviewed_from) == (
        True,
        None,
        None,
    )
    w.sandbox.push_fails = None
    w.tasks.move("done")

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert failed.error == (
        "The task's pull request has no head that was reviewed, so nothing merged. "
        + REVIEW_AGAIN
    )
    assert w.sandbox.lands == []  # refused before the landing reads the forge


async def test_a_new_branch_task_that_never_entered_qa_lands_its_branch_at_its_head():
    w = await new_branch_task(qa=False)

    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED
    [spec] = w.sandbox.lands
    assert (spec.new_branch, spec.pin) == (True, None)


async def test_a_new_branch_task_whose_origin_is_not_known_starts_no_review_and_lands_its_branch():
    """No `made_from` and no `new_from`: QA can't open a pull request, so it starts no review, and Done lands the
    branch as it did before reviews (each entry into QA, the first and a later one)."""
    w = await setup(opened=False, target=NEW, new_branch=True)
    await w.runs.save(dataclasses.replace(await w.runs.get("b1"), base=NEW))

    for _ in range(2):
        entered = await enters_qa(w)
        assert entered.reason == (
            f"The work service doesn't know which branch {NEW} was made from: no pull request."
        )
        assert (entered.review_entered, entered.reviewed, entered.reviewed_from) == (
            False,
            None,
            None,
        )
        assert w.sandbox.pushes == []  # nothing read, nothing put on the new branch
    w.tasks.move("done")
    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED
    [spec] = w.sandbox.lands
    assert (spec.new_branch, spec.pin) == (True, None)


async def test_pull_requests_turned_off_after_qa_still_land_a_new_branch_task_only_at_the_head_reviewed():
    w = await new_branch_task()
    off = Projects(dataclasses.replace(WEB, pull_requests=False))
    w.service._projects = off
    w.pulls._projects = off
    w.sandbox.commit = REBASED

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert failed.error.startswith(
        "The task's branch moved after the review at 1a2b3c4d: it is feedface now, so nothing merged."
    )
    assert [spec.pin for spec in w.sandbox.lands] == [COMMIT]


async def test_a_project_without_a_forge_lands_with_git_as_always():
    w = await setup(project=dataclasses.replace(WEB, forge=None), opened=False)

    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED and landed.commit == "c0ffee"
    assert (
        len(w.sandbox.lands) == 1
        and w.sandbox.pushes == []
        and w.sandbox.merges == []
        and w.world.calls == []
    )


async def test_a_project_with_pull_requests_off_lands_with_git_unless_the_task_already_has_one():
    off = dataclasses.replace(WEB, pull_requests=False)
    plain = await setup(project=off, opened=False)
    kept = await setup(project=WEB)  # opened at QA while the switch was on
    kept_projects = Projects(off)
    kept.service._projects = kept_projects
    kept.pulls._projects = kept_projects

    assert (await entered_done(plain)).commit == "c0ffee"
    assert plain.sandbox.merges == [] and len(plain.sandbox.lands) == 1
    landed = await entered_done(kept)
    assert landed.commit == MERGED_COMMIT and kept.sandbox.lands == []
    assert kept.world.pinned(1) == COMMIT


async def test_a_subtask_lands_on_its_family_branch_with_git():
    w = await setup(
        parent_id=31,
        family_branch="work/31-family",
        base="work/31-family",
        opened=False,
    )
    w.tasks.parent = dataclasses.replace(
        w.tasks.task_info,
        id=31,
        parent_id=None,
        family_branch="work/31-family",
        base="main",
    )
    w.tasks.move("done")

    await entered_done(w)

    assert w.sandbox.merges == [] and w.world.calls == []


async def test_discarding_the_work_of_a_task_whose_landing_is_off_closes_its_open_pull_request_with_a_comment():
    w = await setup()
    w.tasks.choose_landing(False)
    await entered_done(w)

    await w.service.discard(12)
    await w.service.settled()
    landing = await w.landings.get(12)

    assert (
        landing.status is LandingStatus.DISCARDED
        and landing.branch_note == "PR #1 was closed on the forge."
    )
    assert w.world.pull(1).state is PullState.CLOSED
    assert w.world.comments(1) == [
        "Task #12: its work was discarded without landing, so this pull request is closed."
    ]


async def test_discarding_leaves_a_pull_request_it_cannot_close_open_and_says_so():
    w = await setup()
    w.tasks.choose_landing(False)
    await entered_done(w)
    w.world.refusal = "403 Forbidden"

    await w.service.discard(12)
    await w.service.settled()
    landing = await w.landings.get(12)

    assert landing.status is LandingStatus.DISCARDED
    assert landing.branch_note.startswith(
        "PR #1 stays open on the forge: 403 Forbidden"
    )
    assert landing.branch_note.endswith("Close it there.")


async def test_discarding_whose_pull_request_close_breaks_is_discarded_and_says_to_close_it():
    """The work is gone once git discarded it: an adapter failing while it closes the pull request can't undo that."""
    w = await setup()
    w.tasks.choose_landing(False)
    await entered_done(w)

    async def broken(forge, number, comment):
        raise RuntimeError("the adapter broke")

    w.world.close = broken

    await w.service.discard(12)
    await w.service.settled()
    landing = await w.landings.get(12)

    assert (landing.status, landing.branch_note) == (
        LandingStatus.DISCARDED,
        PULL_NOT_CLOSED,
    )


# An error no step names, on the pull request's way


async def broke(*args, **kwargs):
    raise RuntimeError("the adapter broke")


@pytest.mark.parametrize("where", ["forge-merge", "forge-read"])
async def test_an_error_no_step_names_fails_the_landing_for_a_retry_instead_of_leaving_it_landing(
    where,
):
    """The forge adapter failing in a way it doesn't say: the landing ends failed,
    heard, and a Retry lands it, not "It is landing already"."""
    w = await setup()
    target = {"forge-merge": (w.world, "merge"), "forge-read": (w.world, "pull_request")}[where]  # fmt: skip
    kept = getattr(*target)
    setattr(*target, broke)

    failed = await entered_done(w)

    assert (failed.status, failed.error, failed.git_refused) == (
        LandingStatus.FAILED,
        LAND_BROKE,
        False,
    )
    assert w.heard.failures == [failed] and w.tasks.refusals == 0
    setattr(*target, kept)
    await w.service.land(12)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_a_pull_request_record_saved_elsewhere_while_done_pushes_fails_the_landing_for_a_retry():
    w = await setup()
    opened = w.pulls.open_for_landing

    async def lost(task, approved):
        raise RunRefused(RECORD_LOST)

    w.pulls.open_for_landing = lost

    failed = await entered_done(w)

    assert (failed.status, failed.error, failed.git_refused) == (
        LandingStatus.FAILED,
        RECORD_LOST,
        False,
    )
    w.pulls.open_for_landing = opened
    await w.service.land(12)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


# Nothing to land

EMPTY_AT = "be4e00be4e00be4e00be4e00be4e00be4e00be4e"
NOTHING_NOTE = (
    f"Nothing to land: `{BRANCH}` had no commits ahead of `main`, so the work service finished it without landing; "
    "its checkout and branch are gone."
)


async def emptied(w, merge_result=None):
    """The branch has no commits ahead of main now; the sandbox cleans up as after a merge, and finds main at
    EMPTY_AT."""
    w.sandbox.nothing = EMPTY_AT
    w.sandbox.merge_result = merge_result or MergedResult(EMPTY_AT, None, "origin/main")


async def test_an_empty_branch_closes_its_open_pull_request_cleans_up_and_lands_as_nothing_to_land():
    w = await setup()
    qa_calls = len(w.world.calls)
    await emptied(w)

    landed = await entered_done(w)

    assert (landed.status, landed.commit, landed.onto, landed.pushed_to, landed.error) == (
        LandingStatus.LANDED, EMPTY_AT, EMPTY_AT, "origin/main", None
    )  # fmt: skip
    assert (landed.pull_number, landed.git_refused) == (1, False)
    assert (
        landed.branch_note
        == f"PR #1 was closed on the forge. origin/{BRANCH} is gone from the remote."
    )
    # The forge is never asked to open, update or merge anything: only to read and close the pull request.
    assert [call[0] for call in w.world.calls[qa_calls:]] == [
        "pull_request",
        "pull_request",
        "close",
    ]
    assert w.world.pull(1).state is PullState.CLOSED
    assert w.world.comments(1) == [
        "Task #12: its branch has no commits ahead of main, so there is nothing to merge."
    ]
    assert w.sandbox.merges == [
        MergedSpec(
            12,
            10,
            BRANCH,
            "main",
            head=BRANCH,
            merged=EMPTY_AT,
            lease=COMMIT,
            repository="acme/web",
        )
    ]
    assert w.sandbox.lands == []
    assert w.tasks.written == [f"{NOTHING_NOTE} {landed.branch_note}"]
    assert (w.heard.landed, w.tasks.landed, w.heard.failures) == ([12], [12], [])


async def test_a_failed_landing_whose_pull_request_the_forge_refused_is_finished_by_a_retry_and_its_pushed_branch_deleted():
    # The branch was pushed, then the forge refused the pull request ("No commits between main and …").
    w = await setup(opened=False)
    w.world.refusal = f"pull request create failed: GraphQL: No commits between main and {BRANCH} (createPullRequest)"

    failed = await entered_done(w)

    assert (
        failed.status is LandingStatus.FAILED and "No commits between" in failed.error
    )
    assert (await w.records.get(12)).pushed_head == BRANCH  # it is on the remote
    await emptied(w)  # a sandbox that checks first
    await w.service.land(12)
    await w.service.settled()
    landed = await w.landings.get(12)

    assert (landed.status, landed.commit, landed.onto) == (
        LandingStatus.LANDED,
        EMPTY_AT,
        EMPTY_AT,
    )
    assert w.sandbox.merges == [
        MergedSpec(
            12,
            10,
            BRANCH,
            "main",
            head=BRANCH,
            merged=EMPTY_AT,
            lease=COMMIT,
            repository="acme/web",
        )
    ]
    assert landed.branch_note == f"origin/{BRANCH} is gone from the remote."
    assert not any(call[0] == "close" for call in w.world.calls)
    assert w.tasks.written == [f"{NOTHING_NOTE} {landed.branch_note}"]


async def test_an_empty_branch_never_pushed_lands_with_nothing_on_the_remote_to_delete():
    w = await setup(opened=False)
    await emptied(w)

    landed = await entered_done(w)

    assert (landed.status, landed.branch_note, landed.pull_number) == (
        LandingStatus.LANDED,
        None,
        None,
    )
    assert w.sandbox.merges == [
        MergedSpec(12, 10, BRANCH, "main", merged=EMPTY_AT, repository="acme/web")
    ]
    assert w.world.calls == [] and w.tasks.written == [NOTHING_NOTE]


async def test_a_remote_branch_that_stayed_and_a_local_target_that_could_not_move_are_said():
    w = await setup()
    stayed = f"Couldn't delete origin/{BRANCH}: protected branch. main in the project's checkout is behind origin/main."
    await emptied(w, MergedResult(EMPTY_AT, None, "origin/main", stayed))

    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED
    assert landed.branch_note == f"PR #1 was closed on the forge. {stayed}"


async def test_a_checkout_that_cannot_be_cleaned_up_fails_the_landing_and_the_retry_finishes_it_without_closing_again():
    w = await setup()
    await emptied(w)
    w.sandbox.merge_fails = GitRefused("origin can't be reached.")

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED and failed.git_refused is False
    assert failed.error == (
        "Nothing to land, but its checkout couldn't be cleaned up: origin can't be reached. Retry finishes it."
    )
    assert w.world.pull(1).state is PullState.CLOSED and w.tasks.written == []
    w.sandbox.merge_fails = None
    await w.service.land(12)
    await w.service.settled()
    landed = await w.landings.get(12)

    # The pull request the work service closed for it doesn't stop the retry, as one closed by hand does.
    assert (landed.status, landed.commit) == (LandingStatus.LANDED, EMPTY_AT)
    assert len(w.world.comments(1)) == 1 and len(w.sandbox.merges) == 2
    assert w.tasks.written == [f"{NOTHING_NOTE} {landed.branch_note}"]


async def test_a_pull_request_closed_by_hand_still_stops_an_empty_branch_s_landing():
    w = await setup()
    await emptied(w)
    w.world.change_by_hand(1, PullState.CLOSED)

    failed = await entered_done(w)

    assert (failed.status, failed.error) == (LandingStatus.FAILED, CLOSED)
    assert done_pushes(w) == [] and w.sandbox.merges == []


async def test_a_branch_that_has_commits_again_after_its_pull_request_was_closed_for_nothing_gets_a_new_one_at_qa():
    w = await setup()
    await emptied(w)
    w.sandbox.merge_fails = GitRefused("origin can't be reached.")
    await entered_done(w)
    w.sandbox.nothing, w.sandbox.merge_fails = None, None
    w.sandbox.merge_result = MergedResult(MERGED_COMMIT, "0dd5", "origin/main")
    w.sandbox.commit = REBASED

    await w.service.land(12)  # a Retry: those commits were never reviewed
    await w.service.settled()
    refused = await w.landings.get(12)
    assert refused.status is LandingStatus.FAILED
    assert "head moved after the review" in refused.error
    assert not any(call[0] == "merge" for call in w.world.calls)

    await through_qa(w)  # QA opens a new pull request, at the new head
    landed = await entered_done(w)

    assert (landed.status, landed.commit, landed.pull_number) == (
        LandingStatus.LANDED,
        MERGED_COMMIT,
        2,
    )
    assert (
        w.world.pull(1).state is PullState.CLOSED
        and w.world.pull(2).state is PullState.MERGED
    )


async def test_a_remote_branch_someone_else_pushed_on_stays_and_the_note_says_so():
    w = await setup()
    stayed = (
        f"origin/{BRANCH} stays: it has commits the work service didn't push there."
    )
    await emptied(w, MergedResult(EMPTY_AT, None, "origin/main", stayed))

    landed = await entered_done(w)

    # Nothing merged it: the sandbox deletes it only while it is still the commit the work service pushed there.
    assert w.sandbox.merges[0].lease == COMMIT
    assert landed.branch_note == f"PR #1 was closed on the forge. {stayed}"
    assert "gone" not in landed.branch_note


async def test_the_clean_up_and_the_comment_use_the_branch_the_push_compared_against():
    w = await setup()
    await emptied(w)
    w.sandbox.target = "trunk"  # main tracks the remote's trunk

    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED and w.sandbox.merges[0].base == "main"
    assert w.world.comments(1) == [
        "Task #12: its branch has no commits ahead of trunk, so there is nothing to merge."
    ]


async def test_work_found_on_the_branch_after_the_pull_request_was_closed_says_so_and_removes_nothing():
    w = await setup()
    await emptied(w, MergedResult(unmerged="1 commit it didn't merge"))

    failed = await entered_done(w)

    assert failed.status is LandingStatus.FAILED
    assert failed.error == (
        "Nothing to land, but the branch has work now: 1 commit it didn't merge, so nothing was removed. PR #1 was "
        "closed as having nothing to merge: reopen it on the forge if it should merge that work. Retry."
    )


async def test_a_pull_request_reopened_after_the_work_service_closed_it_then_closed_by_hand_stops_the_retry():
    w = await setup()
    await emptied(w)
    w.sandbox.merge_fails = GitRefused("origin can't be reached.")
    await entered_done(w)
    assert (await w.records.get(12)).reason.startswith("Closed by the work service: ")

    await w.pulls.reopen(12)
    assert (
        await w.records.get(12)
    ).reason is None  # it reads as open: the work service's reason is gone
    w.world.change_by_hand(1, PullState.CLOSED)
    w.sandbox.merge_fails = None
    await w.service.land(12)
    await w.service.settled()
    failed = await w.landings.get(12)

    assert (failed.status, failed.error) == (LandingStatus.FAILED, CLOSED)


async def test_closing_keeps_its_reason_only_when_it_closed_the_pull_request():
    w = await setup()
    w.world.change_by_hand(1, PullState.CLOSED)

    said = await w.pulls.close(
        w.tasks.task_info,
        WEB,
        "Closing.",
        reason=CLOSED_EMPTY.format(branch="x", target="main"),
    )

    assert (
        said == "PR #1 was closed on the forge."
        and (await w.records.get(12)).reason is None
    )
    assert w.world.comments(1) == []


async def test_retrying_is_refused_while_the_landing_waits():
    w = await setup()
    w.world.set_checks(1, RUNNING)
    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.05)

    with pytest.raises(RunRefused, match="landing already"):
        await w.service.land(12)

    w.world.set_checks(1, PASSING)
    await w.service.settled()


async def test_a_branch_pushed_just_now_whose_checks_are_not_listed_yet_is_read_again_before_it_counts_as_having_none():
    w = await setup(opened=False)  # Done pushes the branch and opens its pull request
    reads = []
    real = w.world.pull_request

    async def pull_request(forge, number):
        reads.append(1)
        status = await real(forge, number)
        if len(reads) == 2:  # CI picks up the new commit a moment after the push
            w.world.set_checks(1, PASSING)
        return status

    w.world.pull_request = pull_request

    await entered_done(w)

    # Read after the push (no checks listed), then again: the checks showed up, passing.
    assert len(reads) >= 2
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


# One pull request, into the task's branch


async def test_a_base_changed_on_the_forge_fails_the_landing_and_nothing_is_merged_or_opened():
    w = await setup()
    w.world.change_base_by_hand(1, "release")

    failed = await entered_done(w)

    assert (failed.status, failed.error, failed.pull_number) == (
        LandingStatus.FAILED,
        MOVED,
        1,
    )
    # QA's open only.
    assert [
        call[0]
        for call in w.world.calls
        if call[0] in ("merge", "open_or_update", "set_base")
    ] == ["open_or_update"]
    assert w.sandbox.merges == [] and w.world.pull(1).base == "release"
    record = await w.records.get(12)
    assert (record.number, record.base, record.opened_base, record.reason, record.failed) == (
        1, "release", "main", MOVED, True
    )  # fmt: skip
    w.world.change_base_by_hand(1, "main")
    await w.service.land(12)
    await w.service.settled()
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_a_base_changed_on_the_forge_while_the_landing_waits_for_checks_fails_it_before_any_merge():
    w = await setup()
    w.world.set_checks(1, RUNNING)
    w.service.task_moved(12, "done", "security")
    await asyncio.sleep(0.05)

    w.world.change_base_by_hand(1, "release")
    w.world.set_checks(1, PASSING)
    await w.service.settled()
    failed = await w.landings.get(12)

    assert (failed.status, failed.error) == (LandingStatus.FAILED, MOVED)
    assert (
        not any(call[0] == "merge" for call in w.world.calls) and w.sandbox.merges == []
    )


async def test_a_pull_request_merged_by_hand_into_another_branch_fails_the_landing_and_leaves_the_checkouts_alone():
    w = await setup()
    w.world.change_base_by_hand(1, "release")
    w.world.change_by_hand(1, PullState.MERGED)

    failed = await entered_done(w)

    assert (failed.status, failed.error) == (
        LandingStatus.FAILED,
        MERGED_ELSEWHERE.format(number=1, now="release", base="main"),
    )
    assert w.sandbox.merges == [] and done_pushes(w) == []


# Reopen and retry


class ForgeRefusingReopens(InMemoryForges):
    """GitHub won't reopen a pull request whose branch was force-pushed after it was closed."""

    async def reopen(self, forge, number):
        self.calls.append(("reopen", forge, number))
        raise PullFailed(
            "Could not reopen: the head branch was force-pushed or recreated."
        )


async def failed_closed(w):
    w.world.change_by_hand(1, PullState.CLOSED)
    failed = await entered_done(w)
    assert (failed.status, failed.error) == (LandingStatus.FAILED, CLOSED)


async def test_reopen_and_retry_reopens_the_closed_pull_request_and_lands_the_task_through_it():
    w = await setup()
    await failed_closed(w)

    started = await w.service.land(12, reopen=True)
    await w.service.settled()

    assert started.status is LandingStatus.LANDING
    assert [call[0] for call in w.world.calls if call[0] in ("reopen", "merge")] == [
        "reopen",
        "merge",
    ]
    assert w.world.pinned(1) == COMMIT and len(w.sandbox.merges) == 1
    assert (await w.landings.get(12)).status is LandingStatus.LANDED


async def test_reopen_and_retry_lands_a_pull_request_reopened_on_the_forge_meanwhile_or_merged():
    opened = await setup()
    await failed_closed(opened)
    opened.world.change_by_hand(1, PullState.OPEN)  # someone reopened it on the forge
    merged = await setup()
    await failed_closed(merged)
    merged.world.change_by_hand(1, PullState.MERGED)

    for w in (opened, merged):
        await w.service.land(12, reopen=True)
        await w.service.settled()

        assert not any(call[0] == "reopen" for call in w.world.calls)
        assert (await w.landings.get(12)).status is LandingStatus.LANDED and len(
            w.sandbox.merges
        ) == 1


async def test_the_forge_refusing_to_reopen_is_refused_with_how_to_get_a_new_one_and_nothing_lands():
    w = await setup()
    w.world.__class__ = ForgeRefusingReopens
    await failed_closed(w)

    with pytest.raises(RunRefused) as refused:
        await w.service.land(12, reopen=True)
    await w.service.settled()

    assert str(refused.value) == (
        "The forge didn't reopen PR #1: Could not reopen: the head branch was force-pushed or recreated. Move the task "
        "back to QA to open a new one."
    )
    assert (
        await w.landings.get(12)
    ).status is LandingStatus.FAILED and w.sandbox.merges == []


async def test_reopen_and_retry_of_a_task_that_may_not_land_reopens_nothing():
    w = await setup()
    await failed_closed(w)
    w.tasks.move("qa")

    with pytest.raises(RunRefused, match="^Move the task to Done to land it.$"):
        await w.service.land(12, reopen=True)

    assert not any(call[0] == "reopen" for call in w.world.calls)


async def test_reopen_and_retry_without_a_pull_request_on_the_record_is_refused():
    w = await setup()
    await failed_closed(w)
    await w.records.delete(12)

    with pytest.raises(
        RunRefused,
        match="^#12 has no pull request the work service opened: there is nothing to reopen.$",
    ):
        await w.service.land(12, reopen=True)


async def test_reopen_and_retry_of_a_pull_request_the_forge_no_longer_has_says_how_to_open_a_new_one():
    w = await setup()
    await failed_closed(w)
    w.world.forget(1)

    with pytest.raises(RunRefused) as refused:
        await w.service.land(12, reopen=True)

    assert str(refused.value) == (
        "PR #1 isn't on the forge any more: there is nothing to reopen. Move the task back to QA to open a new one."
    )


async def test_a_hand_merge_into_the_branch_the_base_tracks_under_another_name_lands():
    """The forge's base is compared with the name it gave at the last push (`opened_base`), and the local branch only
    when that isn't known. A local main that tracks the remote's trunk still lands a pull request merged by hand."""
    sandbox = Sandbox(None)
    sandbox.remote_base = "trunk"
    w = await setup(sandbox=sandbox)
    assert ((await w.records.get(12)).opened_base, BUILD.base) == ("trunk", "main")
    w.world.change_by_hand(1, PullState.MERGED)

    landed = await entered_done(w)

    assert landed.status is LandingStatus.LANDED, landed.error
    assert len(w.sandbox.merges) == 1


async def test_reopen_and_retry_refused_for_an_agent_linked_by_hand_reopens_nothing():
    """The reopen comes after every refusal, so a refused landing leaves the pull request closed."""
    w = await setup()
    await failed_closed(w)
    linked = dataclasses.replace(
        BUILD,
        id="l1",
        role=Role.LANDS,
        status=RunStatus.RUNNING,
        session_id="your-session",
        origin=Origin.LINKED,
    )
    await w.runs.save(linked)

    with pytest.raises(
        RunRefused,
        match="^Only a landing agent the work service started can land the task",
    ):
        await w.service.land(12, "your-session", reopen=True)

    assert (
        not any(call[0] == "reopen" for call in w.world.calls)
        and w.world.pull(1).state is PullState.CLOSED
    )
