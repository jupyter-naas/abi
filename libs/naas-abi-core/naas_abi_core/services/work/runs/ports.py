"""Ports of runs: the stored runs, briefs, project recipes, landings and pull request records; the agent sessions the
stage engine starts (`Runs`); and what runs read of the board, the projects, the secrets and the workspace's offer.
Adapters in `adapters/`, shared tests in `adapters/contracts/`. Landing's ports: what carries out a landing (`Lands`,
`Retargeting`) and the forge's pull requests (`Forges`), on `source_control`; the scan for secret values (`SecretScan`)
and the issues they read. The git ports (`Landing`, `BaseUpdates`, `RetargetGit`) are for `Lander` and `Retargeter`,
which nothing binds: landing is forge only."""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.runs.domain.models import (
    Asker,
    BaseFollow,
    BaseUpdate,
    BranchPush,
    Brief,
    Caller,
    Checkout,
    Cleared,
    CommitChange,
    DiscardResult,
    DiscardSpec,
    FileInfo,
    ForgeFound,
    ForgeInfo,
    LandResult,
    LandSpec,
    Look,
    MergedResult,
    MergedSpec,
    MovedIn,
    NoteInfo,
    OfferedModel,
    ProjectInfo,
    PullRequestRecord,
    PullStatus,
    PushResult,
    PushSpec,
    Recipient,
    RetargetResult,
    RetargetSpec,
    Run,
    SecretInfo,
    SessionFailure,
    SessionStart,
    SessionStarted,
    SessionState,
    StageAgent,
    StageOverride,
    StageRecipe,
    Taken,
    Taker,
    TaskInfo,
    TaskLanding,
    Workflow,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

# Called by the board while a task moves, after the move's events and before its card: with the task's card version as
# it was read and the move's op id. The stage engine writes the run that starts with the move there.
InFlight = Callable[[int, str], Awaitable[None]]


class Runs(Protocol):
    """The agent sessions of runs: the stage engine starts, prompts, resumes, cancels and stops an agent session here.
    The `agent_session` service's client binds it; `InMemoryRuns` is for tests. Shared tests in
    `adapters/contracts/runs_contract.py`."""

    async def start(self, spec: SessionStart) -> SessionStarted:
        """Starts an agent session for the run, in its task's sandbox, and gives it its brief as its first prompt. A
        repeat with the same `run_id` gives the same session. Raises SessionFailed only when no agent was launched (or
        with the branch its sandbox cut): any other exception says nothing of the result. `NoPlace`: the engine runs as
        many live agents as it may, and no session was made. `NotAsked`: what the start needs could not be read."""
        ...

    async def recipient(self, spec: SessionStart) -> Recipient:
        """Whom `start(spec)`, called now in the same call context, starts a session for, and the names of the secrets
        it could give them. The stage engine records it before it calls `start`. Starts nothing. Keys it can't read are
        None, not an error."""
        ...

    async def asker(self, workspace_id: str, project_id: int) -> Asker | None:
        """Who makes this call, for a start in the project that has to wait: None when an agent of a task on the
        organisation's key does, or no one. The start or the resume made later gives it back, and runs on the login or
        the key that this call would have run on: never on another key in place of a login that is gone. Raises when
        it can't tell: a start that waits for nobody could run on another key."""
        ...

    def follows(self, session_id: str) -> AbstractContextManager[None]:
        """A block that makes a change for the agent of this session (its call with its session key): the starts and
        resumes that follow from it, at once or in the background, are asked for by the person whose login that session
        runs on, and run on that login, never on another key in its place. Nothing changes for a session on the
        organisation's key. No login and no person is named here: the session's own record has them."""
        ...

    async def resume(
        self,
        session_id: str,
        prompt: str,
        task_id: int | None = None,
        effort: str | None = None,
        asker: Asker | None = None,
        ask_right: bool = False,
    ) -> SessionStarted:
        """Starts the ended session's agent again with its conversation, then prompts it with `prompt` (none when
        empty). `task_id`: the task of the run it resumes, so that its reports are followed again. `effort`: the
        session's from now on (empty: its profile's own, as at a start with none; None: the one it has).
        `asker`: who asked for it, when it waited. `ask_right`: as `SessionStart.ask_right`. Raises
        SessionFailed; `NoPlace` when the engine runs as many live agents as it may: the session is as it was."""
        ...

    async def prompt(self, session_id: str, text: str) -> None:
        """Sends one prompt to a live session. Raises SessionBlocked while it waits for an answer to a request,
        SessionFailed when it can't take it."""
        ...

    async def cancel(self, session_id: str) -> None:
        """Ends the turn in progress; the session stays open. Raises SessionFailed."""
        ...

    async def stop(self, session_id: str) -> None:
        """Ends the session's agent, and its turn in progress: its place is free once this returns. The session keeps
        its history and its sandbox, and a resume starts its agent again. Stopping a session that ended does nothing.
        Raises SessionFailed."""
        ...

    async def close(self, session_id: str) -> bool:
        """Closes the session for good: its agent stops, its waits close and its sandbox is removed; it never resumes.
        Whether it closed one still open: a session that `stop` ended is open still, its sandbox kept. Raises
        SessionFailed, and closed nothing, when it can't tell which session it is or the close fails."""
        ...

    async def state(self, session_id: str) -> SessionState | None:
        """The session's state as last reported; None for a session it doesn't know. Raises SessionUnavailable when it
        cannot tell (the service does not answer, or refuses the read)."""
        ...

    async def taken(self, session_id: str) -> bool:
        """Whether the work service took the wait of every open request of the session as it opened: the agent session
        service recorded it with each request, and opened no "Needs you" item for any (`Session.taken_requests`).
        False with no open request, or for a session it doesn't know. Raises SessionUnavailable as `state` does."""
        ...

    async def failure(self, session_id: str) -> SessionFailure | None:
        """Why the session's agent did not start, or did not go on: its last error, with its code. None when it gave
        none since its agent last ran, or when it can't be read."""
        ...


class RunSandboxes(Protocol):
    """The sandboxes of the runs' sessions, as the work service looks into them once a task is finished or a person
    left: with its own rights, never the person's. `host/run_sandboxes.py` binds it on `coding_environment`. A
    sandbox's content is its person's: nothing in it is trusted. Each method raises SandboxUnread when it can't tell."""

    async def owner(self, session_id: str) -> str:
        """The person whose session it is: their principal id."""
        ...

    async def exists(self, session_id: str) -> bool:
        """Whether the session has a sandbox, running or not."""
        ...

    async def look(self, session_id: str) -> Look:
        """What the session's sandbox holds that is not on the forge: files not committed, and commits not pushed; with
        no clone, whatever its work folder holds."""
        ...

    async def strip(self, session_id: str) -> None:
        """Takes each key, login and git token away from the sandbox, which stays. Returns only once none is left; safe
        to repeat."""
        ...

    async def save_on_branch(
        self, session_id: str, branch: str, taker: Taker, message: str
    ) -> Taken:
        """Saves the work of the clone, files not committed too, on `branch` at the forge, as the taker, and reads it
        there again. It never replaces what the branch has. Raises TakeOverRefused, and PushUnsafe when the push would
        put the taker's credential beside programs of the sandbox's person: nothing was done then."""
        ...

    async def save_as_bundle(
        self,
        session_id: str,
        branch: str,
        bases: Sequence[str],
        taker: Taker,
        message: str,
        when: datetime,
        limit: int,
    ) -> Taken:
        """The same work of the clone, for one whose work can't be pushed safely: a git bundle of `limit` bytes at
        most, with `branch` at the commit that `save_on_branch` would push, dated `when`. It leaves out the commits
        that the forge has, on `branch` or on one of `bases` (branches of the forge). `archive` is None when the forge
        has all of it. Nothing of it is on the forge after. Raises TakeOverRefused."""
        ...

    async def save_as_archive(self, session_id: str, limit: int) -> Taken:
        """The work folder of a sandbox, for one with no clone, as a `tar.gz` of `limit` bytes at most: without the agent's own
        folders (its settings, its chat, its logins). Raises TakeOverRefused."""
        ...


@runtime_checkable
class SessionCloser(Protocol):
    """The work agents' sessions (`AgentSessionAgents`) close too: a Master no longer its person's to run (they left)
    has its agent and its sandbox stopped for good."""

    async def close(self, session_id: str) -> bool:
        """Closes the session: its agent stops, its waits close and its sandbox is removed; it never resumes. Whether
        it closed one still open, as the agent session service reads it: one it stopped when idle (`state` reads it
        `CLOSED`) is still open, its sandbox kept for a resume. One closed already, or gone, is nothing to close
        (False). Raises SessionFailed."""
        ...


@runtime_checkable
class SessionFailures(Protocol):
    """Why an agent session ended: it failed (its agent never started, for example no login of its person can run it),
    or it stopped on an error (a resume that failed, an agent that exited), as the agent session service said it. The
    work agents' launchers read it, so a coordinator or a Master that cannot go on shows why."""

    async def failure(self, session_id: str) -> SessionFailure | None:
        """Its last error since its agent was last up; None when there is none: an idle stop, a close, a session that
        runs. Raises SessionUnavailable when it can't be read, which decides nothing: the next look reads again."""
        ...


class RunRepository(Protocol):
    """The runs of tasks, read by task or by project: never every run of the platform."""

    async def save(self, run: Run) -> Run:
        """Writes the run as read at `run.version` (0: a new run, create-only) and returns it with its new version.
        Raises RunChanged when it was saved since, or exists already for a new one."""
        ...

    async def get(self, run_id: str) -> Run | None: ...

    async def delete(self, run_id: str) -> None:
        """Deleting a run that is gone does nothing."""
        ...

    async def of_task(self, task_id: int) -> list[Run]:
        """Newest first."""
        ...

    async def of_tasks(self, task_ids: Iterable[int]) -> list[Run]:
        """The runs of each of these tasks, newest first, in one read."""
        ...

    async def of_project(self, project_id: int) -> list[Run]:
        """The runs of the project's tasks, newest first."""
        ...

    async def live_of_project(self, project_id: int) -> list[Run]:
        """The project's runs that are live: starting, running, or stopped at a request (`NEEDS_YOU`)."""
        ...


class LandingRepository(Protocol):
    """Each task's latest landing, in its project: read by task or by project, never every landing of the platform."""

    async def save(self, landing: TaskLanding) -> TaskLanding:
        """Writes the task's landing by CAS on `landing.version` (0: create-only) and gives it back at its new version.
        A task keeps its latest one. Raises LandingChanged when the stored one is at another version."""
        ...

    async def get(self, task_id: int) -> TaskLanding | None: ...

    async def of_project(self, project_id: int) -> list[TaskLanding]:
        """The landings of the project's tasks, archived ones included."""
        ...

    async def delete(self, task_id: int) -> None:
        """Forgets the task's landing; one gone is fine."""
        ...


class PullRequestRepository(Protocol):
    """Each task's pull request record, in its project: read by task or by project."""

    async def save(self, record: PullRequestRecord) -> PullRequestRecord:
        """Writes the task's record by CAS on `record.version` (0: create-only) and gives it back at its new version.
        Raises PullRequestChanged when the stored one is at another version."""
        ...

    async def get(self, task_id: int) -> PullRequestRecord | None: ...

    async def of_project(self, project_id: int) -> list[PullRequestRecord]:
        """The records of the project's tasks, by task id."""
        ...

    async def open_of_project(self, project_id: int) -> list[PullRequestRecord]:
        """The project's records whose pull request is open: what the refresh reads."""
        ...

    async def delete(self, task_id: int) -> None:
        """Forgets the task's record; one gone is fine."""
        ...


class RecipeRepository(Protocol):
    """What each project runs instead of its workflow agents' recipes: one document per project, written by CAS."""

    async def overrides(self, project_id: int) -> dict[str, StageOverride]:
        """The project's overrides, by agent id."""
        ...

    async def save_override(
        self, project_id: int, agent: str, override: StageOverride
    ) -> None:
        """Inherit forgets the project's override for that agent. Two saves at once both keep their change."""
        ...


class BriefRepository(Protocol):
    """One brief per agent session of a task: saving replaces that session's previous one. Read by task or by
    project."""

    async def save(self, brief: Brief) -> Brief:
        """Writes the brief as read at `brief.version` (0: whatever is stored) and returns it with its new version.
        Raises RunChanged when it was saved since."""
        ...

    async def of_task(self, task_id: int) -> list[Brief]:
        """Oldest first."""
        ...

    async def waiting(self, project_id: int) -> list[Brief]:
        """The project's briefs waiting for their agent's turn to end, oldest first."""
        ...

    async def sending(self, project_id: int) -> list[Brief]:
        """The project's briefs being sent, oldest first: the ones a stopped process left, which fail at start."""
        ...


class TaskSource(Protocol):
    """The tasks runs are for (the board, through an adapter)."""

    async def task(self, task_id: int) -> TaskInfo:
        """Any task, archived or not, with its effective family target and base. Raises LookupError."""
        ...

    async def project_ids(self) -> list[int]:
        """The projects of the board, for what is read project by project (`adopt`)."""
        ...

    async def tasks_in(self, project_id: int) -> list[TaskInfo]:
        """The project's tasks on the board, archived ones aside."""
        ...

    async def archived_in(self, project_id: int) -> list[TaskInfo]:
        """The project's archived tasks."""
        ...

    async def begin(
        self,
        task_id: int,
        waiting: str,
        column: str,
        by: Actor | None = None,
        in_flight: InFlight | None = None,
    ) -> datetime:
        """Moves a task waiting for you in `waiting` (Ready) into `column`, as a manual start of one of its agents:
        when it entered it. `in_flight` writes the run that starts with the move, by the stage-change protocol. Raises
        ValueError when the task left `waiting`."""
        ...

    async def take_over(self, task_id: int) -> None:
        """You started or resumed one of a held task's agents: the counts that held it reset."""
        ...

    async def link_agent(
        self,
        task_id: int,
        session_id: str,
        stage: str | None = None,
        since: datetime | None = None,
        agent: str | None = None,
    ) -> None:
        """Links an agent session to the task, for `stage`, asked for at `since`, as the workflow's agent `agent`.
        Raises LookupError for a task deleted or archived, ValueError for a session linked to another task."""
        ...

    async def unlink_agent(self, task_id: int, session_id: str) -> None: ...

    async def notes(self, task_id: int) -> list[NoteInfo]: ...

    async def files(self, task_id: int) -> list[FileInfo]: ...

    async def add_note(self, task_id: int, body: str) -> None:
        """A note signed by the work service."""
        ...

    async def record_base(
        self,
        task_id: int,
        base: str | None,
        family_base: str | None = None,
        made_from: str | None = None,
        base_remote: str | None = None,
        family_base_remote: str | None = None,
    ) -> None:
        """The task lands where its work was cut from: its branch can't change any more. Raises ValueError when that
        is not the branch its family lands on, LookupError for a task gone."""
        ...

    async def fix_family_branch(self, task_id: int) -> str | None:
        """A subtask's family branch, named once its first build starts: None for a family without one."""
        ...

    async def send_back(self, task_id: int, column: str) -> None:
        """Moves the task back to `column` as a system move: what stopped its landing goes back to its builder. Raises
        LookupError for a task deleted or archived."""
        ...

    async def land_merged(
        self,
        task_id: int,
        column: str,
        expect: str,
        entered: datetime | None,
        note: str,
    ) -> None:
        """Its pull request was merged on the forge by hand: the note, then a system move to `column` (the one that
        lands), only while the task is still in `expect`, which it entered at `entered`. Raises ValueError when it moved
        meanwhile, LookupError for a task deleted or archived."""
        ...

    async def conflict_back(
        self,
        task_id: int,
        column: str,
        expect: str,
        entered: datetime | None,
        note: str,
    ) -> None:
        """Its pull request conflicts with its base: the note, then a system move back to its builder's `column`, only
        while the task is still in `expect`, entered at `entered`. Raises as `land_merged`."""
        ...

    async def hold_merged(
        self,
        task_id: int,
        number: int,
        note: str,
        expect: str,
        entered: datetime | None,
    ) -> None:
        """Its pull request `number` was merged on the forge by hand while the task was in a column it doesn't land
        from: the note, and a hold where it is. Raises as `land_merged`."""
        ...

    async def landing_refused(self, task_id: int) -> None:
        """git refused the task's landing: counted on the task until it lands or changes stage. Raises LookupError."""
        ...

    async def task_landed(self, task_id: int) -> None:
        """The task's branch landed. Raises LookupError for a task deleted."""
        ...

    async def moved_in(self, task_id: int) -> MovedIn | None:
        """The newest move of the task into the column it is in, as its history says, with the person who made it and
        the head of its branch they approved; None when none is recorded. A task that lands once its links lift lands for that person, when nothing landed it
        since and the link was there before. Raises LookupError."""
        ...


class RoundRecords(Protocol):
    """The review rounds of the board's tasks (`board.TaskBoard.rounds`): a move that sent a task back into a column
    that builds. The stage engine records the head of the task's branch on each one, and tells it in briefs."""

    async def record_head(
        self, task_id: int, source: str, target: str, at: datetime, head: str
    ) -> bool:
        """On the round whose move from `source` to `target` the task made at `at` (its `stage_since` there): False
        when there is no such round, or it has a head."""
        ...

    async def latest_head(self, task_id: int) -> str | None:
        """The head of the task's latest round: None when it has no round, or its latest has no head."""
        ...


class BranchHeads(Protocol):
    """The head commit of a branch on the forge: `source_control`, as the caller of the work operation."""

    async def head(self, repository: str, branch: str) -> str | None:
        """None when the repository has no such branch (the agent never pushed it). Raises when the forge does not
        answer, or the caller may not read the repository."""
        ...

    async def holds(self, repository: str, branch: str, commit: str) -> bool:
        """Whether `branch` holds `commit` (the commit is the branch's head or one of its ancestors): False when the
        branch was rebased or made again since, is gone, or the forge no longer has the commit. Raises as `head`."""
        ...


class DefaultBranches(Protocol):
    """Which branch of a repository is the default one, as its forge says it now."""

    async def default_branch(self, repository: str) -> str:
        """Its name; the repository has that branch. Raises `NoDefaultBranch` when the forge answers that there is
        none, `DefaultBranchUnknown` when it gives no answer that decides (none in time, or a refusal)."""
        ...


class WorkflowSource(Protocol):
    """The workflows tasks follow, as runs read them: the workflows domain's, through an adapter. Shared tests in
    `adapters/contracts/workflow_source_contract.py`."""

    async def workflow(self, workflow_id: int) -> Workflow:
        """Raises LookupError for an unknown workflow."""
        ...


class ProjectSource(Protocol):
    async def project(self, project_id: int) -> ProjectInfo: ...


class RecipeSource(Protocol):
    async def recipe_for(
        self, project_id: int, agent: StageAgent, choice: AgentPreset | None = None
    ) -> StageRecipe:
        """What `agent` runs on the project's tasks: its recipe, the project's own for it, then the task's `choice`."""
        ...


class SecretSource(Protocol):
    """The secrets the agents of a project may use, by name: never their values."""

    async def secrets(self, project_id: int) -> list[SecretInfo]: ...


class OfferedModels(Protocol):
    """The models the workspace's offer gives its agents. The offer readers bind it; `InMemoryOfferedModels` is for
    tests."""

    async def models(
        self, workspace_id: str | None, provider: str
    ) -> tuple[OfferedModel, ...] | None:
        """The provider's models offered in the workspace; None when the offer doesn't list them (any model goes)."""
        ...


# Landing: what lands a task's branch, the forge ports it calls, and what it reads.


class Lands(Protocol):
    """What carries out a task's landing. Bound on `source_control` (`SourceControlLands`, forge only: the agent pushed
    the branch, and the forge merges it); `InMemoryLands` is for tests. `Lander`, over the git ports, is not bound.
    The landing services call it. Shared tests in `adapters/contracts/lands_contract.py`."""

    async def land(self, spec: LandSpec) -> LandResult:
        """Raises GitRefused (the landing agent can clear the way: a branch it did not push), LandingFailed,
        SandboxUnreachable, and HeadNotReviewed when the branch is not at `spec.pin`."""
        ...

    async def head(self, repository: str, branch: str) -> str | None:
        """The head of `branch` there now (`LandSpec.approved`); "" when it has no such branch, None when this adapter
        doesn't read one. Raises LandingFailed when it is not read."""
        ...

    async def discard(self, spec: DiscardSpec) -> DiscardResult:
        """Raises LandingFailed, SandboxUnreachable."""
        ...

    async def push(self, spec: PushSpec) -> PushResult:
        """Raises GitRefused, LandingFailed, SandboxUnreachable, and HeadNotReviewed when a branch with work is not at
        `spec.pin`."""
        ...

    async def merged(self, spec: MergedSpec) -> MergedResult:
        """Raises GitRefused, LandingFailed, SandboxUnreachable."""
        ...


class Retargeting(Protocol):
    """What checks that a started task's work can land on another branch, and remembers it. Bound on `source_control`
    (`SourceControlRetargeting`: the branch must be in the repository, or is made there); `Retargeter`, over the
    `RetargetGit` port, is not bound."""

    async def retarget(self, spec: RetargetSpec) -> RetargetResult:
        """Raises RetargetRefused with the reason, and what `RetargetGit` raises: SandboxUnreachable, GitRefused and
        LandingFailed."""
        ...


class Landing(Protocol):
    """git, as `Lander` uses it: in the task's checkout (`Checkout(project, task)`) and in the project's checkout
    (`Checkout(project)`). Every step is safe to run again. Not bound: landing is forge only (`Lands` on
    `source_control`). `InMemoryLanding` is for tests. Each method raises SandboxUnreachable when the sandbox does not
    answer."""

    async def tracks(self, project: Checkout, base: str) -> tuple[str, str] | None:
        """The remote and the branch on it that `base` tracks (`("origin", "main")`); None when it tracks none."""
        ...

    async def mark_landing(
        self, project: Checkout, branch: str, upstream: str, onto: str, commit: str
    ) -> None:
        """Records on `branch` that it lands on `upstream` from `onto` as `commit`, before the push: a landing that
        went through unheard is found landed (`landed_before`)."""
        ...

    async def push_landed(
        self, checkout: Checkout, remote: str, branch: str, source: str = "HEAD"
    ) -> None:
        """Pushes `source` to `branch` on `remote`, from `checkout`, so the project's pre-push hook runs on what
        lands. Raises GitRefused when the remote rejects it."""
        ...

    async def follow(self, project: Checkout, base: str, commit: str) -> BaseFollow:
        """Brings `base` of the project's checkout to `commit` when git can; what kept it when it can't. Raises
        LandingFailed when git fails."""
        ...

    async def current_branch(self, repo: Checkout) -> str | None:
        """The branch checked out there; None on a detached HEAD."""
        ...

    async def uncommitted(self, checkout: Checkout) -> tuple[str, ...]:
        """The files the task's checkout changed and did not commit. Raises WorkGone when it is gone."""
        ...

    async def rebase(self, checkout: Checkout, base: str) -> tuple[str, ...]:
        """Rebases the checked-out branch onto `base`; the files in conflict, after aborting, or () once rebased."""
        ...

    async def head(self, repo: Checkout, ref: str) -> str:
        """The commit `ref` points at. Raises GitRefused when there is no such ref."""
        ...

    async def fast_forward(self, project: Checkout, base: str, branch: str) -> str:
        """Fast-forwards `base`, checked out in the project's checkout, to `branch`: its new head."""
        ...

    async def fast_forward_branch(
        self, project: Checkout, base: str, branch: str
    ) -> str:
        """Fast-forwards `base`, not checked out there, to `branch`, leaving the checkout as it is: its new head."""
        ...

    async def checked_out_in(
        self, project: Checkout, branch: str, checkout: Checkout
    ) -> bool:
        """Whether `checkout` has `branch` checked out."""
        ...

    async def in_the_way(self, checkout: Checkout, branch: str) -> tuple[str, ...]:
        """The uncommitted files of `checkout` a fast-forward to `branch` would overwrite."""
        ...

    async def fast_forward_in(self, checkout: Checkout, branch: str) -> str:
        """Fast-forwards the branch checked out in `checkout` to `branch`: its new head."""
        ...

    async def commit_of(self, repo: Checkout, branch: str) -> str:
        """The commit `branch` points at. Raises GitRefused when it is gone."""
        ...

    async def move_back(
        self, repo: Checkout, branch: str, landed: str, before: str
    ) -> None:
        """Puts `branch` back at `before`, while it is still at `landed`."""
        ...

    async def push(self, project: Checkout, base: str) -> str | None:
        """Pushes `base` to the remote branch it tracks: that branch, or None when it tracks none."""
        ...

    async def push_new(
        self,
        project: Checkout,
        branch: str,
        made_from: str | None,
        lease: str | None = None,
    ) -> BranchPush:
        """Pushes a new branch the task made with an upstream, for a pull request: where it went and the link the
        remote printed, or why it stays (no remote). With `lease`, with `--force-with-lease` against that commit."""
        ...

    async def push_target(
        self, project: Checkout, start: str
    ) -> tuple[str, str] | None:
        """Where a pull request into `start` goes: the remote and the branch on it (`start` tracks it, else `origin`);
        None when the project has no remote."""
        ...

    async def remote_has(self, project: Checkout, remote: str, branch: str) -> bool:
        """Whether `remote` has `branch`, as last fetched."""
        ...

    async def ahead(
        self, repo: Checkout, branch: str, refs: tuple[str, ...]
    ) -> tuple[int, str | None]:
        """How many commits of `branch` none of `refs` holds, counted against the first ref that exists; with none
        ahead, the commit of the ref that holds the whole branch."""
        ...

    async def push_branch(
        self,
        project: Checkout,
        remote: str,
        branch: str,
        head: str,
        lease: str | None,
    ) -> str:
        """Pushes `branch` to `head` on `remote`, with an upstream the first time and with `--force-with-lease` against
        `lease`: the commit pushed. Raises GitRefused when the remote rejects it."""
        ...

    async def fetch_target(
        self,
        project: Checkout,
        remote: str,
        branch: str,
        timeout: float | None = None,
    ) -> str:
        """Fetches `branch` of `remote`: its commit. Raises GitRefused, and GitTimedOut past `timeout` seconds."""
        ...

    async def bring_up(self, project: Checkout, base: str, ref: str) -> str:
        """Fast-forwards `base` to `ref`, checked out or not: its new head. Raises GitRefused when it can't."""
        ...

    async def merged_range(
        self, project: Checkout, ref: str, branch: str
    ) -> tuple[str | None, str | None]:
        """Where a rebase merge put the branch's commits on `ref`: the commit before them and the last."""
        ...

    async def unmerged_work(
        self,
        project: Checkout,
        checkout: Checkout,
        branch: str,
        merged: str | None,
    ) -> str | None:
        """What `branch` or the task's checkout holds that the commit `merged` doesn't; None when nothing."""
        ...

    async def clean_up_merged(
        self, project: Checkout, checkout: Checkout, branch: str
    ) -> None:
        """Removes the task's checkout and `branch` after its pull request merged."""
        ...

    async def delete_remote_branch(
        self,
        project: Checkout,
        remote: str,
        head: str,
        lease: str | None = None,
    ) -> str | None:
        """Deletes `head` on `remote`, while it is still at `lease` when given: why it stayed, or None."""
        ...

    async def pushed_new(self, project: Checkout, branch: str) -> BranchPush | None:
        """What a new branch kept of its latest push; None when it kept nothing."""
        ...

    async def drop_new_branch(self, project: Checkout, branch: str) -> str | None:
        """Deletes a new branch the task made when it holds nothing the branch it was made from lacks; why it stays,
        or None."""
        ...

    async def clean_up(
        self, project: Checkout, checkout: Checkout, branch: str, base: str
    ) -> None:
        """Removes the task's checkout and `branch` once `base` holds it. Raises NotLanded when `branch` holds commits
        `base` lacks, LandingFailed when git fails."""
        ...

    async def discard(self, project: Checkout, checkout: Checkout, branch: str) -> None:
        """Removes the task's checkout, uncommitted files included, and `branch`, for good."""
        ...

    async def landed_before(
        self, project: Checkout, branch: str, base: str
    ) -> LandResult | None:
        """A landing of `branch` that `base`'s history (or the branch's mark) records: one that went through unheard.
        None when there is none."""
        ...

    def changes(
        self, repo: Checkout, base: str, branch: str
    ) -> AsyncIterator[CommitChange]:
        """What each commit of `base..branch` brings, oldest first: what the secret scan reads."""
        ...

    async def open_checkout(
        self, project: Checkout, checkout: Checkout, branch: str
    ) -> None:
        """Opens the task's checkout on `branch` when it has none. Raises WorkGone when `branch` is gone."""
        ...


class BaseUpdates(Protocol):
    """Brings a branch of a checkout up to date with the remote branch it tracks, before `Lander` lands on it. Not
    bound: landing is forge only. `InMemoryBaseUpdates` is for tests."""

    async def bring_up_to_date(self, repo: Checkout, target: str) -> BaseUpdate:
        """Fetches the remote branch `target` tracks, and fast-forwards `target` to it when it can. Never moves a
        branch with commits of its own."""
        ...


class RetargetGit(Protocol):
    """git, as `Retargeter` uses it for a change of a started task's branch, in the project's checkout. Not bound:
    `Retargeting` is bound on `source_control`. `InMemoryRetargetGit` is for tests.

    Each method raises SandboxUnreachable when the project's checkout does not answer, and GitRefused or LandingFailed
    (`WorkGone`, `GitTimedOut`) with git's reason when git refuses or fails. Nothing else: `RetargetService` gives the
    board each of these as RetargetRefused, which the board's `Retargets` port says as InvalidTask."""

    async def remotes(self, repo: Checkout) -> tuple[str, ...]: ...

    async def has_branch(self, repo: Checkout, branch: str) -> bool: ...

    async def has_remote_branch(self, repo: Checkout, name: str) -> bool:
        """Whether `name` (`origin/release`) is a remote branch there."""
        ...

    async def track(self, repo: Checkout, branch: str, remote_branch: str) -> str:
        """Makes `branch`, tracking `remote_branch`: its commit."""
        ...

    async def create_branch(self, repo: Checkout, branch: str, start: str) -> str:
        """Makes `branch` at `start`, tracking nothing: its commit."""
        ...

    async def delete_branch(self, repo: Checkout, branch: str, commit: str) -> None:
        """Deletes `branch` while it is still at `commit`."""
        ...

    async def merge_base(self, repo: Checkout, branch: str, other: str) -> str | None:
        """Where `branch` and `other` meet; None when they share no commit."""
        ...

    async def holds(self, repo: Checkout, branch: str, commit: str) -> bool:
        """Whether `commit` is in `branch`'s history."""
        ...

    async def cut_from(self, repo: Checkout, branch: str) -> str | None:
        """The base `branch` remembers (`branch.<branch>.work-base`)."""
        ...

    async def cut_remote(self, repo: Checkout, branch: str) -> str | None:
        """The remote branch of its base `branch` remembers it was cut from."""
        ...

    async def remember_base(
        self,
        repo: Checkout,
        branch: str,
        base: str,
        remote: str | None = None,
    ) -> None:
        """`branch` remembers `base` as its base, and `remote` as the remote branch it was cut from (none: forgets
        it)."""
        ...


class SecretScan(Protocol):
    """Which secrets of a project's agents have their value in a text: the secret service scans, and answers by name. No
    secret value enters the work service. `SecretServiceScan` binds it; `InMemorySecretScan` is for tests. Shared tests
    in `adapters/contracts/secret_scan_contract.py`."""

    async def held(
        self, project_id: int, texts: Sequence[str], branch: str | None = None
    ) -> tuple[str, ...]:
        """The names of the secrets given to the project's agents whose value is in one of `texts`, each once; () for a
        project without secrets. `branch`: the branch the texts come from: only the secrets of the agents that worked
        on it count (`SecretServiceScan` with `RunSecretKeys`). Raises SecretsUnopened, by name, when it can't scan some
        of them."""
        ...


class TaskIssues(Protocol):
    """Which issue a task was made from, as the issue sources record it."""

    async def closes(self, task_id: int, repository: str) -> int | None:
        """The number of the issue of `repository` (a `source_control` id) the task was made from; None when it
        wasn't."""
        ...


class Forges(Protocol):
    """The pull requests of a project's repository. Bound on `source_control` (`SourceControlForges`), each call as the
    caller of the work operation (its `CallContext`); `InMemoryForges` is for tests. No token: `source_control` holds
    each forge's login. Raises PullUnreachable when the forge does not answer, PullGone for a pull request that isn't
    there, PullFailed with the forge's reason otherwise. Shared tests in `adapters/contracts/forges_contract.py`."""

    async def detect(self, project: ProjectInfo) -> ForgeFound:
        """The repository the project's tasks land in, or why there is none."""
        ...

    async def open_or_update(
        self, forge: ForgeInfo, head: str, base: str, title: str, body: str
    ) -> PullStatus:
        """The open pull request from `head` into `base`, its title and body updated when they changed, or a new
        one."""
        ...

    async def pull_request(self, forge: ForgeInfo, number: int) -> PullStatus: ...

    async def merge(
        self, forge: ForgeInfo, number: int, head_commit: str, base: str
    ) -> None:
        """Merges it into `base`, pinned to `head_commit`. Raises PullHeadChanged when its head is another commit,
        PullFailed when it goes into another branch, PullConflict, PullChecksFailed too."""
        ...

    async def close(self, forge: ForgeInfo, number: int, comment: str | None) -> None:
        """Closes it with `comment`; one closed already is fine."""
        ...

    async def reopen(self, forge: ForgeInfo, number: int) -> None:
        """Reopens one closed without being merged."""
        ...

    async def set_base(self, forge: ForgeInfo, number: int, base: str) -> None:
        """Changes the branch an open one merges into."""
        ...


class Acting(Protocol):
    """Whom a landing acts for. Each step of a landing is the person's: the caller of the move or of the Retry that
    started it. A landing that waits for the checks of its pull request when the work service stops goes on at its
    next start for the same person. The domain keeps the person's id only; the host knows how to act for them."""

    def who(self) -> str | None:
        """The person the current call acts for (a principal id); None for no person (the engine, an account)."""
        ...

    def acting_for(
        self, person: str, caller: Caller | None = None
    ) -> AbstractContextManager[object]:
        """A block in which each call acts for `person`, as their own calls do. With `caller`, no more than what the call
        it names may do: the rights of its account limit it too. It may read IAM before the block: call it in a worker
        thread then, and enter the block after."""
        ...

    def caller(self) -> Caller | None:
        """What limits the current call besides its person, to make it later with the same limits. None: a call that can't
        be made later, as the key or the token that makes it allows only some of its person's actions."""
        ...


class Clearance(Protocol):
    """Asked again right before each act that waited, in the call context of whom it acts for (`IAMClearance`). Each
    one never raises: what can't be read holds the act (`Cleared.unread`), and refuses nothing."""

    async def agents(self) -> Cleared:
        """Whether agents may start at all: held while a platform administrator stopped them all."""
        ...

    async def start(self, task_id: int) -> Cleared:
        """A start, or a resume, that waited in the queue."""
        ...

    async def merge(self, task_id: int) -> Cleared:
        """The merge of the task's branch, asked right before the forge merges it."""
        ...


# What records an operation that took place on a run, by its ids: never raises, called in a worker thread.
RunAudit = Callable[[str, dict[str, Any]], None]


class LandingWait(Protocol):
    """A landing that waits (for the checks of its pull request, or for its merge to be allowed): what it tells the
    landing while it waits."""

    async def waiting(self, number: int | None, url: str | None, text: str) -> bool:
        """It waits, saying `text` (`number`, `url`: of its pull request, if it has one): False when the landing ended meanwhile (the task left the column)."""
        ...

    async def resume(self) -> bool:
        """It goes on after a wait: False when the landing ended meanwhile."""
        ...
