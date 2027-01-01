"""The stage engine: what starts an agent at a stage, what it is told, and what moves a task on.

Each task follows its own workflow: as it moves, its columns' agents start, stop and resume. An agent runs in an agent
session of the `agent_session` service, which the engine starts, prompts, resumes, cancels and stops through the `Runs`
port. A run records one session of one agent on one task, for one column.

What the engine follows:

- the board: a task created, moved, approved, archived, deleted or halted, its workflow changed, its links lifted, an
  agent session linked or unlinked by hand (the `task_*`, `links_lifted`, `workflow_changed`, `agent_*` listeners);
- landings: a landing started, refused by git, or turned off (`landing_*`);
- the agent sessions: a turn ended, a request opened, a session ended (`session_changed`, the `RunEvents` port).

A run that starts with a move of its task (you start an agent of the next column from a column waiting for you) is
written by the stage-change protocol (`store.ops`): the board calls back between the move's events and its card
(`TaskSource.begin`'s `in_flight`), the run is written create-only with the move's op, then marked real once the card is
saved. The engine reads runs by the rule for readers (`is_real_run`), and `adopt` sweeps the others at start.

A start or a resume that finds no free place waits in one queue for every workspace (`places.StartQueue`, `Run.wait`)
and begins by itself: `try_place` makes every check, and the brief, again. Only a full engine makes a start wait: one
that fails for another reason says it. While starts wait, a new one goes behind them. Nothing starts once the wait is
over (`_over`): a first start leaves no run, and a resume goes back to the ended run it was.

Within one process, a task's starts and resumes are decided one at a time (`_task_lock`), and a waiting run is tried or
ended by one at a time (`_try_lock`, taken before the task's lock); runs are saved by CAS.
"""

import asyncio
import contextlib
import contextvars
import dataclasses
import logging
import uuid
import weakref
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.branches import branch_name
from naas_abi_core.services.work.runs.domain.briefs import (
    NEW_FINDINGS,
    PUSH_ASK,
    SHORT,
    Changes,
    FailedLanding,
    Family,
    TaskBrief,
    back_note,
    build_brief,
    claimed,
    columns_of,
    ending_rule,
    final_again,
    final_review_brief,
    landing_brief,
    landing_note,
    links_context,
    parent_context,
    pull_request_text,
    qa_brief,
    qa_family_where,
    qa_leaving_note,
    qa_resume_note,
    reminder_note,
    resumed_note,
    review_brief,
    round_head,
    scoping_brief,
    since_round,
    subtask_context,
    summary_again,
    workflow_note,
)
from naas_abi_core.services.work.runs.domain.builds import (
    build_to_land,
    cut_from,
    lands_on_new_branch,
    parent_family_branch,
)
from naas_abi_core.services.work.runs.domain.changes_place import (
    changes_place,
    remote_for,
)
from naas_abi_core.services.work.runs.domain.family import family_of, unlanded
from naas_abi_core.services.work.runs.domain.models import (
    NO_WORKFLOW,
    Availability,
    By,
    Caller,
    ChangesPlace,
    Column,
    DefaultBranchUnknown,
    FileInfo,
    Kept,
    LandingStatus,
    NoDefaultBranch,
    NoPlace,
    NotAsked,
    NoteInfo,
    OfferNotRead,
    Origin,
    PlaceWait,
    ProjectInfo,
    Role,
    Run,
    RunChanged,
    RunEnd,
    RunNotFound,
    RunRefused,
    RunStatus,
    SecretInfo,
    SessionBlocked,
    SessionFailed,
    SessionStart,
    SessionStarted,
    SessionState,
    SessionUnavailable,
    StageAgent,
    StageRecipe,
    Start,
    StopDue,
    StopKind,
    TaskInfo,
    TaskLanding,
    Tell,
    TellKind,
    Workflow,
    WorkToPush,
    availability,
    is_real_run,
)
from naas_abi_core.services.work.runs.domain.moves import Stay, lower_first
from naas_abi_core.services.work.runs.domain.places import StartQueue, Tried
from naas_abi_core.services.work.runs.domain.providers import (
    AgentPreset,
    provider_of,
    same_agent,
)
from naas_abi_core.services.work.runs.domain.recipes import with_choice
from naas_abi_core.services.work.runs.ports import (
    Acting,
    BranchHeads,
    Clearance,
    DefaultBranches,
    LandingRepository,
    ProjectSource,
    PullRequestRepository,
    RecipeSource,
    RoundRecords,
    RunAudit,
    RunRepository,
    Runs,
    SecretSource,
    TaskSource,
)
from naas_abi_core.services.work.store.ops import (
    op_document_id,
    stage_op,
    stage_op_parts,
)

log = logging.getLogger(__name__)

ARCHIVED = "This task is archived: unarchive it first."
UPDATE_ATTEMPTS = 10  # CAS attempts of a change to one run
NOT_STARTED = "Its agent did not start."
CLOSED = "Its session is closed for good, and its sandbox is gone: start a new one."
PERSON_LEFT = "Its person has no role in this workspace any more."
NO_ANSWER = "The agent session service did not answer."
ASKER_NOT_READ = "The work service could not read who asks for this start, so it started no agent: try again."
CALLER_NOT_READ = "The work service could not read the rights of who asked for this start, so it started no agent: start it again."
NO_WAIT_FOR_A_KEY = (
    "There is no free place, and a start that a limited key asks for does not wait for one: start it again, or ask for "
    "it with your own sign-in."
)
NOT_RECORDED = "The work service could not record this start, so it started no agent: start it again."
BUILT_ANEW = (
    "The project names a repository now. The last build has no clone of it, so a new one starts from the repository. What "
    "the last one made is only in its sandbox and in the task's files."
)
# How long a round's head is read on the forge before the builder is told without it.
ROUND_HEAD_SECONDS = 20.0
NO_DEFAULT_BRANCH = (
    "The project names no branch, and the default branch of {repository} is not known: {why} Start the build again, or "
    "choose a branch in the project's settings."
)
# How long an agent leaving its column may end its turn (a helper's wind-down included) before it is cancelled.
STOP_WAIT = 120.0
# The states of a session whose agent is working: a turn in progress, or the session coming up.
BUSY = (SessionState.STARTING, SessionState.RESUMING, SessionState.RUNNING)
_NOT_READY = {
    Availability.GONE: "Its agent session is gone.",
    Availability.WORKING: "Its agent is working: it may still move the task.",
    Availability.BLOCKED: "Its agent waits for an answer to a request.",
    Availability.UNKNOWN: "Its agent session is still coming up.",
}


class _NotNow(RunRefused):
    """A stop refused for now: the session is still starting, or another stop of it is in flight. An automatic stop
    stays due (`stop_due`)."""


class _LeftColumn(RunRefused):
    """An agent the work service was about to start as its task entered its column: the task moved on before its start
    ran, and leaving the column stopped what was there. Nothing starts, and no failed session says so."""


class _ForgeNotRead(RunRefused):
    """The forge gave no answer that decides where a build starts: one that waits for a place goes on waiting."""


class _AlreadySaid(RunRefused):
    """A start refused once its run was written: that run has failed with the reason, so no other one says it."""


@dataclasses.dataclass(frozen=True)
class _Checked:
    """What a start's checks worked out, for the run to be made from."""

    task: TaskInfo
    project: ProjectInfo
    agent: StageAgent
    column: Column
    recipe: StageRecipe
    preset: AgentPreset
    sessions: list[Run]
    failed: tuple[Run, TaskLanding] | None
    qa: "_QaPlace | None"


@dataclasses.dataclass(frozen=True)
class _Resuming:
    """A resume about to be asked for: its run, what its session is told, the run as it had ended, and its wait if it
    finds no free place."""

    run: Run
    note: str
    ended: Run
    wait: PlaceWait
    workspace_id: str | None


@dataclasses.dataclass(frozen=True)
class _QaPlace:
    """Where a helper (a reviewer you start by hand, like Standard's QA helper) checks a task's result, and what its
    brief says about it."""

    where: str
    branch: str | None = None
    base: str | None = None
    whole_job: bool = (
        False  # a parent's subtasks, landed on the branch the whole job lands on
    )
    base_remote: str | None = None
    fetched: str = ""  # what a resumed helper does first, with a clone of its own


class RunService:
    """The sessions of every task of a board: starts agents in agent sessions, stops and resumes them, and follows what
    the `agent_session` service reports about them."""

    def __init__(
        self,
        tasks: TaskSource,
        projects: ProjectSource,
        sessions: Runs,
        runs: RunRepository,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
        stop_wait: float = STOP_WAIT,
        poll: float = 1.0,
        wake_wait: float = 20.0,
        recipes: RecipeSource | None = None,
        landings: LandingRepository | None = None,
        pulls: PullRequestRepository | None = None,
        secrets: SecretSource | None = None,
        profiles: Mapping[str, str] | None = None,
        rounds: RoundRecords | None = None,
        heads: BranchHeads | None = None,
        defaults: DefaultBranches | None = None,
        places: StartQueue | None = None,
        acting: Acting | None = None,
        audit: RunAudit | None = None,
        clearance: Clearance | None = None,
    ) -> None:
        """Each task follows its own workflow: its columns' agents start, stop and resume as it moves. A session
        leaving its column is stopped once its agent's turn ends, `stop_wait` seconds at most. `recipes` say what each
        agent runs on each project (its own recipe without them). `landings` say why each task's landing failed: its
        landing agent works on that (none start without them). `secrets` are what the project's agents may use, named
        in their briefs: every agent's but the landing agent's. `profiles`: the engine's map from agent providers to
        `agent_session` profiles, which tells the provider of a recipe's profile (`claude-code` is Claude's).
        `rounds` are the board's review rounds, and `heads` the forge's branches: a task sent back to its builder gets
        the head of its branch then recorded on its round, and told to its builder and to its reviewers next round
        (without them, briefs name no round's head). `defaults`: the forge's default branches, where a build of a
        project that names no branch starts (without them, its sandbox chooses, and no base is recorded). `places`: the
        queue of the starts that wait for a free place, one for every workspace of the host (one of its own without
        it). `acting`: whom each start is for, so that one that waited acts for that person, with their rights then.
        `audit`: the record of each start that took place (`_audited`). `clearance`: whether a start that waited may
        still take place, asked before each of its tries (without it, only the start itself is checked)."""
        self._clearance = clearance
        self._rounds = rounds
        self._heads = heads
        self._defaults = defaults
        self._tasks = tasks
        self._projects = projects
        self._sessions = sessions
        self._runs = runs
        self._clock = clock
        self._new_id = new_id
        self._stop_wait = stop_wait
        self._poll = poll
        self._wake_wait = wake_wait
        self._recipes = recipes
        self._profiles: Mapping[str, str] = dict(profiles or {})
        self._landings = landings
        self._pulls = pulls
        self._secrets = secrets
        self._places = places if places is not None else StartQueue()
        self._acting = acting
        self._audit = audit
        # The runs that wait for a place, one try or end of each at a time.
        self._tries: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._listeners: list[Callable[[], None]] = []
        self._pending: set[asyncio.Task] = set()
        self._task_locks: dict[int, asyncio.Lock] = {}
        self._stopping: set[str] = set()
        self._retrying: set[str] = (
            set()
        )  # runs whose automatic stop the follow-up tries again now
        # One read and change of a session's state at a time (`report`), with how many wait for it.
        self._reading: dict[str, tuple[asyncio.Lock, int]] = {}
        self._reminding: set[str] = set()
        # Runs that know their session, which the board doesn't link to their task yet (`_went_live`).
        self._linking: set[str] = set()
        self._leaving: dict[
            tuple[int, str], int
        ] = {}  # a task's column whose sessions stop as the task left it
        # Agents of that column whose task came back meanwhile: what each one is told once its last stay's session stopped.
        self._returned: dict[tuple[int, str], dict[str, Tell]] = {}

        # The sessions that ended by themselves (an idle stop) and may go on with their run, with their task: whoever
        # follows the sessions reports a change of one of them too (`report`).
        self.away: dict[str, int] = {}
        # The runs whose return was interrupted (a write failed, the call was cancelled), by id, each as it had ended:
        # maybe live with no agent on the task. The next report or tool call goes on with it, or it ends again.
        self._half_back: dict[str, Run] = {}
        self._on_back: Callable[[int, str], None] = lambda task_id, session_id: None

    def on_change(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def on_back(self, listener: Callable[[int, str], None]) -> None:
        """`listener(task_id, session_id)`: a session that had ended goes on with its run, live again."""
        self._on_back = listener

    async def sessions(self, task_id: int) -> list[Run]:
        """The task's sessions, newest first, as readers take them: a run of a stage change only once real."""
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return []
        return await self._sessions_of(task)

    async def project_sessions(self, project_id: int) -> dict[int, list[Run]]:
        """Every session of the project's tasks, by task, newest first: for showing only."""
        return (await self._project_runs(project_id))[1]

    async def sessions_of(
        self, project_ids: Iterable[int], stage_ops: Mapping[int, Iterable[str]]
    ) -> dict[int, list[Run]]:
        """`project_sessions` of several projects, for a caller that has read their tasks: `stage_ops` has each task's,
        by task. The tasks are not read again."""
        read = await asyncio.gather(
            *(self._runs.of_project(project_id) for project_id in project_ids)
        )
        grouped: dict[int, list[Run]] = {}
        for run in (run for runs in read for run in runs):
            if is_real_run(run, stage_ops.get(run.task_id, ())):
                grouped.setdefault(run.task_id, []).append(run)
        return grouped

    async def _project_runs(
        self, project_id: int
    ) -> tuple[dict[int, TaskInfo], dict[int, list[Run]]]:
        """The project's tasks on the board, and every session of its tasks, by task, newest first."""
        tasks = {task.id: task for task in await self._tasks.tasks_in(project_id)}
        grouped: dict[int, list[Run]] = {}
        for run in await self._runs.of_project(project_id):
            task = tasks.get(run.task_id)
            if run.real or (task is not None and is_real_run(run, task.stage_ops)):
                grouped.setdefault(run.task_id, []).append(run)
        return tasks, grouped

    async def task_of(self, run_id: str) -> int | None:
        """The task a session works for, None for no such session: a session's routes are its task's."""
        run = await self._runs.get(run_id)
        return run.task_id if run is not None else None

    async def settled(self) -> None:
        """Waits for work in flight (tests, shutdown). Not for the queue of waiting starts, which the host settles."""
        # Only unfinished tasks: gathering finished ones completes at once, without letting their callbacks run.
        while pending := [task for task in self._pending if not task.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    # Starting

    async def start(
        self,
        task_id: int,
        agent: str,
        *,
        lift_hold: bool = True,
        by: Actor | None = None,
        expect_stage: str | None = None,
        approves: bool = False,
    ) -> Run:
        """Checks the session of `agent`, an agent of the task's workflow, can work, then starts it in the background.
        Raises RunRefused. Started by you, a held task is yours again; `lift_hold=False` (a coordinator) refuses a held
        task instead, since only the owner lifts a hold. `by`: who started it, whose move it is when the task leaves a
        column waiting for you. `expect_stage`: the stage the caller decided on; RunChanged when the task is in another
        one now (the move the start makes leaves from the stage read here). `approves`: that move approves a stage, as
        its record says."""
        return await self._start(
            task_id,
            agent,
            manual=True,
            lift_hold=lift_hold,
            by=by,
            expect_stage=expect_stage,
            approves=approves,
        )

    async def _start(
        self,
        task_id: int,
        agent_id: str,
        recipe: StageRecipe | None = None,
        *,
        manual: bool = False,
        lift_hold: bool = True,
        by: Actor | None = None,
        in_column: str | None = None,
        expect_stage: str | None = None,
        approves: bool = False,
    ) -> Run:
        """`in_column`: a start the work service decided on as the task entered that column, which it no longer does
        once the task left it (`_LeftColumn`). `expect_stage`: see `start`."""
        async with self._task_lock(task_id):
            c = await self._checked_start(
                task_id, agent_id, recipe, lift_hold=lift_hold
            )
            if expect_stage is not None and c.task.stage != expect_stage:
                raise RunChanged(
                    f"#{task_id} is in {c.task.workflow.label(c.task.stage)} now, not "
                    f"{c.task.workflow.label(expect_stage)}: read it again."
                )
            if in_column is not None and c.task.stage != in_column:
                raise _LeftColumn(
                    f"#{task_id} left {c.task.workflow.label(in_column)} before its agent started."
                )
            task, project, agent, column = c.task, c.project, c.agent, c.column
            run = Run(
                self._run_id(task.id),
                task.id,
                task.project_id,
                agent.role,
                c.preset,
                RunStatus.STARTING,
                self._clock(),
                column.id,
                agent.id,
                secret_keys=(),
            )
            run, spec = await self._spec(
                run, task, project, c.recipe, c.sessions, c.failed, c.qa
            )
            asked, stage = run.started_at, task.stage
            if manual and _waits_before(task, run.column):
                # Started from a column waiting for you (Ready): the task moves into the run's column, and the run is
                # written with the move. The agent works on the stay that begins with it.
                run, asked = await self._begin(
                    run, task, by, lift_hold=lift_hold, approves=approves
                )
                stage = run.column
            else:
                run = await self._save(run)
                if manual:
                    await self._accept_manual(run, task, lift_hold=lift_hold)
            if spec.branch and run.role is Role.BUILDS:
                # Saved, the build holds the task's branch until it records where it was cut from: read only now, any
                # change of branch is in, or refused.
                try:
                    spec = await self._cut_from(run, project, spec)
                except LookupError:
                    await self._fail(run.id, "The task is gone.")
                    raise
                except RunRefused as refusal:
                    await self._fail(run.id, str(refusal))
                    raise _AlreadySaid(str(refusal)) from refusal
        wait = PlaceWait(asked, stage, entry=in_column is not None)
        self._spawn(self._open(run, spec, asked, wait))
        return run

    async def _checked_start(
        self,
        task_id: int,
        agent_id: str,
        recipe: StageRecipe | None,
        lift_hold: bool = True,
        ignoring: str | None = None,
    ) -> _Checked:
        """Every refusal of a start, with what it worked out, under the task's lock. `lift_hold=False`: a held task is
        refused. `ignoring`: the waiting run the start is for, no other session of the task."""
        task = await self._tasks.task(task_id)
        if task.archived:
            raise RunRefused(ARCHIVED)
        if not lift_hold:
            _check_not_held(task)
        workflow = task.workflow
        agent, column = workflow.agent(agent_id), workflow.column_of(agent_id)
        if agent is None or column is None:
            raise RunRefused(
                f"#{task.id} follows {workflow.name or 'no workflow'}, which has no agent {str(agent_id)!r}."
            )
        _check_not_waiting(task, column.id)
        project = await self._projects.project(task.project_id)
        if recipe is None:
            recipe = await self._recipe(task, agent)
        sessions = [r for r in await self._sessions_of(task) if r.id != ignoring]
        self._check_agent_is_free(sessions, agent.id, agent_name(agent))
        failed = (
            await self._failed_landing(task, sessions)
            if agent.role is Role.LANDS
            else None
        )
        # Where a helper checks the result, worked out once: refused early, with the reason.
        qa = (
            await self._qa_place(task, sessions, column.id, project)
            if agent.helps
            else None
        )
        if agent.role is Role.BUILDS:
            await self._check_build(task)
        return _Checked(
            task, project, agent, column, recipe, recipe.preset, sessions, failed, qa
        )

    async def _check_build(self, task: TaskInfo) -> None:
        """Refuses the builder of a task whose subtasks have not all landed, or whose new branch has no name."""
        if waiting := await self._subtasks_waiting(task):
            total = len(task.subtasks)
            raise RunRefused(
                f"#{task.id} is split into subtasks: its builder starts once they have all landed "
                f"({total - len(waiting)} of {total} so far)."
            )
        if task.new_branch and not _on_family_branch(task):
            _check_named(task)

    async def _cut_from(
        self, run: Run, project: ProjectInfo, spec: SessionStart
    ) -> SessionStart:
        """The build, with the branch it cuts the task's branch from, read once it holds the task's branch, and whether
        that is the base its builds were cut from. Its sandbox must build on the branch the task chose then, not on the
        one it had chosen when the build was asked for. Raises RunRefused when it can't, LookupError when the task is
        gone: the caller ends the run."""
        task = await self._tasks.task(run.task_id)
        family: str | None = None
        parent: TaskInfo | None = None
        if task.parent_id is not None:
            # Its branch is cut from its family branch, itself cut from where the parent lands.
            family = await self._tasks.fix_family_branch(task.id)
            if family is not None:
                parent = await self._tasks.task(task.parent_id)
        source = parent or task
        # With no branch chosen, the project's default, chosen as a target is; without one either, the forge's.
        base = source.base or source.target or project.default_branch
        fixed = source.base is not None
        base_remote = source.base_remote if fixed else None
        if source.new_branch:
            _check_named(source)
        new_from = (
            (source.made_from or source.new_from or project.default_branch)
            if source.new_branch
            else None
        )
        if base is None:
            base = await self._forge_default(project)
        elif source.new_branch and new_from is None:
            new_from = await self._forge_default(project)
        return dataclasses.replace(
            spec,
            base=base,
            base_fixed=fixed,
            base_remote=base_remote,
            family=family,
            parent_id=parent.id if parent is not None else None,
            new_branch=source.new_branch,
            new_from=new_from,
        )

    async def _forge_default(self, project: ProjectInfo) -> str | None:
        """The default branch of the project's repository, as the forge says it now: the build records it, so the task
        lands there whatever the default becomes. None: no repository, or no forge to ask. Raises RunRefused,
        `_ForgeNotRead` when the forge may say it later."""
        if self._defaults is None or project.forge is None:
            return None
        repository = project.forge.repository
        try:
            return await self._defaults.default_branch(repository)
        except DefaultBranchUnknown as unknown:
            why = NO_DEFAULT_BRANCH.format(repository=repository, why=unknown)
            if isinstance(unknown, NoDefaultBranch):
                raise RunRefused(why) from unknown
            raise _ForgeNotRead(why) from unknown

    async def _begin(
        self,
        run: Run,
        task: TaskInfo,
        by: Actor | None,
        *,
        lift_hold: bool,
        approves: bool = False,
    ) -> tuple[Run, datetime]:
        """You started an agent of the next column while the task waits for you (Ready): the task moves there, and the
        run is written with the move by the stage-change protocol, then marked real. A held task is yours again. Says
        when the task entered the run's column."""
        if not lift_hold:
            _check_not_held(task)
        # The runs the attempts of the move wrote, by id, in the order written. A repeat of an attempt (the same
        # card version and op) finds its run and adds nothing.
        written: dict[str, Run] = {}

        async def in_flight(version: int, op: str) -> None:
            # Each attempt of the move writes its own run, create-only: one an earlier attempt left is an orphan.
            attempt = dataclasses.replace(
                run,
                id=op_document_id(task.id, version, op, "run"),
                op=op,
                task_version=version,
                real=False,
                version=0,
            )
            try:
                saved = await self._runs.save(attempt)
            except RunChanged:
                there = await self._runs.get(attempt.id)
                if there is None or there.op != op:
                    raise
                saved = there
            written.setdefault(saved.id, saved)

        try:
            entered = await self._tasks.begin(
                task.id, task.stage, run.column, by, in_flight
            )
        except Exception as error:
            # The card may be saved already (a later step of the move failed): then the move happened, and the run
            # its card names is the start's. Only the runs no card names are orphans.
            named = await self._named(task.id, written.values())
            for orphan in written.values():
                if named is None or orphan.id != named.id:
                    await self._runs.delete(orphan.id)
            self._changed()
            if named is None:
                if isinstance(error, ValueError):
                    raise RunRefused(str(error)) from error
                raise
            log.warning(
                "task %s moved into %s, but its move then failed: %s",
                task.id,
                run.column,
                error,
            )
            moved = await self._tasks.task(task.id)
            entered = moved.stage_since or self._clock()
        else:
            if not written:
                raise RunRefused(
                    f"#{task.id} did not move into {task.workflow.label(run.column)}."
                )
            named = (
                await self._named(task.id, written.values())
                or list(written.values())[-1]
            )
            for orphan in written.values():
                if orphan.id != named.id:
                    await self._runs.delete(orphan.id)
        self._audited(
            "start_move",
            named,
            source=task.stage,
            target=run.column,
            approves=approves,
        )
        started = await self._update(
            named.id, lambda r: dataclasses.replace(r, real=True)
        )
        if task.held and lift_hold:
            try:
                await self._tasks.take_over(task.id)
            except Exception as error:
                # As `_accept_manual`: the run never starts, so it fails, and holds nothing.
                why = str(error)
                await self._update(
                    started.id,
                    lambda r: dataclasses.replace(
                        r, status=RunStatus.FAILED, error=why
                    ),
                )
                if isinstance(error, ValueError):
                    raise RunRefused(why) from error
                raise
        return started, entered

    async def _named(self, task_id: int, runs: Iterable[Run]) -> Run | None:
        """The run of these whose `<op>@<task_version>` is in the task's card, read now; None when no card names one
        (or the task is gone)."""
        try:
            card = await self._tasks.task(task_id)
        except LookupError:
            return None
        return next(
            (
                r
                for r in runs
                if r.op is not None
                and r.task_version is not None
                and stage_op(r.op, r.task_version) in card.stage_ops
            ),
            None,
        )

    async def _accept_manual(
        self,
        run: Run,
        task: TaskInfo,
        ended: Run | None = None,
        *,
        lift_hold: bool = True,
    ) -> None:
        """You started or resumed `run`, every check passed, and the task stays where it is: a held task is yours again,
        so the work service starts the next columns' agents by itself. `lift_hold=False` (a coordinator's start or
        resume, refused on a held task before this): a hold is never lifted here."""
        try:
            if not lift_hold:
                _check_not_held(task)
            if task.held and lift_hold:
                await self._tasks.take_over(task.id)
        except Exception as error:
            why = str(error)
            if ended is not None:
                await self._update(run.id, lambda r: _back_to(r, ended))
            else:
                await self._update(
                    run.id,
                    lambda r: dataclasses.replace(
                        r, status=RunStatus.FAILED, error=why
                    ),
                )
            if isinstance(error, ValueError):
                raise RunRefused(str(error)) from error
            raise

    async def _recipe(self, task: TaskInfo, agent: StageAgent) -> StageRecipe:
        """What the agent runs on the task: its recipe, the project's own for it, and the task's choice."""
        choice = task.choices.get(agent.id)
        if self._recipes is None:
            return with_choice(agent.recipe, choice)
        return await self._recipes.recipe_for(task.project_id, agent, choice)

    def _check_agent_is_free(
        self, sessions: list[Run], agent: str, name: str, ignoring: str | None = None
    ) -> None:
        live = next(
            (r for r in sessions if r.live and r.agent == agent and r.id != ignoring),
            None,
        )
        if live is not None and live.origin is Origin.LINKED:
            raise RunRefused(
                f"An agent you linked is this task's live {name} session. Stop or unlink it first."
            )
        if live is not None and live.shown is RunStatus.WAITING:
            raise RunRefused(
                f"This task's {name} waits for a free place already: it starts by itself."
            )
        if live is not None:
            raise RunRefused(
                f"This task already has a live {name} session. Stop it first."
            )

    async def _failed_landing(
        self, task: TaskInfo, sessions: list[Run]
    ) -> tuple[Run, TaskLanding]:
        """The build the landing agent works on, and the landing that failed. Raises RunRefused when there is none."""
        if not task.workflow.lands_in(task.stage):
            landing_column = task.workflow.landing
            where = (
                landing_column.label if landing_column else "the column that lands it"
            )
            raise RunRefused(
                f"Move the task to {where} first: its agent clears the way when landing fails."
            )
        if not task.lands:
            raise RunRefused("Landing is off for this task.")
        build = build_to_land(sessions) or _family_work(task, sessions)
        if build is None:
            raise RunRefused(
                "Nothing to land: the work service never built this task on a branch."
            )
        landing = await self._landings.get(task.id) if self._landings else None
        if landing is None or landing.status is not LandingStatus.FAILED:
            status = landing and landing.status
            if status is LandingStatus.LANDING:
                raise RunRefused("It is landing already.")
            if status is LandingStatus.LANDED:
                raise RunRefused("It has landed already.")
            raise RunRefused(
                "Its landing hasn't failed: there is nothing for an agent to clear."
            )
        return build, landing

    async def _spec(
        self,
        run: Run,
        task: TaskInfo,
        project: ProjectInfo,
        recipe: StageRecipe,
        sessions: list[Run],
        failed: tuple[Run, TaskLanding] | None = None,
        qa: _QaPlace | None = None,
    ) -> tuple[Run, SessionStart]:
        """The session about to start, with the branch it works on, and what the agent session service needs to start
        it. A landing agent works on `failed`: the build that lands, and its landing that failed. A helper works where
        `qa` says."""
        brief_of = TaskBrief(
            task.id,
            task.title,
            task.description,
            project.workspace,
            project.name,
            project.instructions,
            tuple(await self._tasks.files(task.id)),
            # The landing agent only clears git: it gets no secrets, and hears of none.
            tuple(await self._secrets_of(task.project_id))
            if task.workflow.gives_secrets(run.column, task.stage)
            else (),
            task.summary,
            task.workflow_open,
        )
        notes = await self._tasks.notes(task.id)
        family = await self._family(task, project)
        context = _context(family, task)
        clone = _clones(project)
        agent = task.workflow.agent(run.agent)
        stay = Stay(
            task.workflow,
            run.column,
            subtask=task.parent_id is not None,
            agent_id=run.agent,
            clone=clone,
        )
        branch: str | None = None
        base: str | None = None
        if run.role is Role.PLANS:
            brief = scoping_brief(brief_of, stay, recipe.prompt)
        elif run.role is Role.LANDS:
            assert failed is not None
            build, landing = failed
            onto = landing.base or build.base
            # A subtask lands on its family branch, which tracks no remote.
            family_of_task = (
                task.parent_id
                if task.parent_id is not None and onto and onto == task.family_branch
                else None
            )
            # A new branch the task made tracks no remote until its first push.
            new = lands_on_new_branch(task, onto)
            what = FailedLanding(
                build.branch or "",
                onto,
                landing.error or "",
                family_of_task,
                new,
                landing.pull_number,
                remote=None if new else remote_for(onto, build, task),
            )
            brief = landing_brief(
                brief_of,
                what,
                dataclasses.replace(stay, branch=True),
                notes,
                recipe.prompt,
            )
            branch, base = build.branch, what.base
            run = dataclasses.replace(run, branch=branch, base=base)
        elif agent is not None and agent.helps:
            assert qa is not None
            here = dataclasses.replace(stay, branch=qa.branch is not None)
            pull = pull_request_text(
                await self._pulls.get(task.id) if self._pulls else None
            )
            brief = qa_brief(
                brief_of,
                qa.where,
                here,
                notes,
                recipe.prompt,
                family="" if qa.whole_job else context,
                pull=pull,
            )
            branch, base = qa.branch, qa.base
            run = dataclasses.replace(
                run, branch=qa.branch, base=qa.base, base_remote=qa.base_remote
            )
        elif (
            run.role is Role.REVIEWS
            and (own := parent_family_branch(task))
            and _build_of(sessions) is None
        ):
            # A parent's reviewers until it has a build of its own: the whole job on its family branch.
            opened = _opened(task, sessions)
            cut = (opened.base if opened else None) or task.base
            if family is not None:
                whole = dataclasses.replace(stay, whole_job=True, branch=True)
                brief = final_review_brief(
                    brief_of, family, whole, notes, recipe.prompt
                )
            else:
                # Its subtasks were deleted once they landed: the whole job is still on its family branch.
                changes = Changes(
                    own,
                    task.base,
                    family=True,
                    remote=task.base_remote,
                    clone=clone,
                    cut_from=await self._cut_on_forge(task, project),
                )
                brief = review_brief(
                    brief_of,
                    changes,
                    dataclasses.replace(stay, branch=True),
                    notes,
                    recipe.prompt,
                )
            branch, base = own, cut
            run = dataclasses.replace(
                run, branch=own, base=cut, base_remote=remote_for(cut, opened, task)
            )
        elif (
            run.role is Role.REVIEWS
            and family is not None
            and task.subtasks
            and _build_of(sessions) is None
        ):
            # Before family branches: a parent's final review reads every subtask's landed work on its base.
            whole = dataclasses.replace(stay, whole_job=True)
            brief = final_review_brief(brief_of, family, whole, notes, recipe.prompt)
        elif run.role is Role.REVIEWS:
            # Reviewers read the build on its branch, in the task's sandbox.
            latest = _build_of(sessions)
            remote = remote_for(latest.base, latest, task) if latest else None
            changes = Changes(
                latest.branch if latest else None,
                latest.base if latest else None,
                remote=remote,
                clone=clone,
                cut_from=await self._cut_on_forge(task, project),
            )
            here = dataclasses.replace(stay, branch=changes.branch is not None)
            brief = review_brief(
                brief_of, changes, here, notes, recipe.prompt, family=context
            )
            branch, base = changes.branch, changes.base
            run = dataclasses.replace(
                run,
                branch=changes.branch,
                base=changes.base,
                base_remote=changes.remote,
            )
        else:
            # A parent builds on its family branch, where its final review read the whole job.
            branch = parent_family_branch(task) or branch_name(task.id, task.title)
            brief = build_brief(
                brief_of,
                branch,
                stay,
                notes,
                recipe.prompt,
                family=_context(family, task, building=True),
                head=await self._round_head(task, branch),
            )
            run = dataclasses.replace(run, branch=branch)
        return run, SessionStart(
            run_id=run.id,
            workspace_id=project.workspace_id,
            project_id=task.project_id,
            task_id=task.id,
            agent=run.agent,
            phase=run.phase,
            preset=run.preset,
            label=_label_of(task),
            stage_label=task.workflow.label(run.column),
            agent_label=agent.label if agent else run.agent,
            brief=brief,
            branch=branch,
            base=base,
            cut_from=tuple(
                point for point in await self._cut_on_forge(task, project) if point
            )
            if branch and clone and run.role is not Role.BUILDS
            else (),
            setup=project.setup if branch else "",
        )

    async def _open(
        self, run: Run, spec: SessionStart, asked: datetime, wait: PlaceWait
    ) -> Tried:
        """Starts the run's agent session, in the call context of whom it starts for. `wait`: its wait if there is no
        free place, the one it has when this is a try from the queue (`Run.wait`). `asked`: the stay its agent works on
        began by then."""
        trying = run.wait is not None
        spec = dataclasses.replace(
            spec,
            run_id=run.id,
            asker=wait.asker,
            ask_right=trying and not wait.entry,
        )
        if not trying and self._others_wait():
            return await self._wait(run, wait, spec.workspace_id)
        if trying and (held := await self._not_cleared(run.task_id)) is not None:
            tried = await self._waits_again(run, wait, held, spec.workspace_id)
            if tried is not None:
                return tried
            await self._fail(run.id, str(held), asked)
            return Tried.FAILED
        if not await self._record_recipient(run, spec, asked):
            return Tried.UNREAD if trying else Tried.FAILED
        try:
            started = await self._sessions.start(spec)
        except SessionFailed as error:
            tried = await self._waits_again(run, wait, error, spec.workspace_id)
            if tried is not None:
                return tried
            reason = str(error)
            builds = bool(spec.branch) and run.role is Role.BUILDS
            made_a_sandbox = bool(error.base or error.family_base or error.made_from)
            if builds and made_a_sandbox:
                try:
                    await self._record_base(run.task_id, *_left_behind(error, spec))
                except ValueError as refusal:
                    reason = str(refusal)
            cut, cut_remote = (
                (error.base, error.base_remote if error.base else None)
                if builds
                else (run.base, run.base_remote)
            )
            # When it was asked for: it failed during the stay that began by then, and holds up its column's votes.
            await self._update(
                run.id,
                lambda r: dataclasses.replace(
                    r,
                    status=RunStatus.FAILED,
                    error=reason,
                    asked_at=asked,
                    base=cut,
                    base_remote=cut_remote,
                    # Refused before an agent ran: nothing was given, nothing cloned. One that cut a branch had a
                    # sandbox.
                    secret_keys=r.secret_keys if made_a_sandbox else (),
                    cloned=made_a_sandbox,
                ),
            )
            return Tried.FAILED
        except Exception:
            # Its result is not known (a timeout, say): a session may run, with what the run recorded it could get.
            log.exception("could not start the agent session of %s", run.id)
            await self._update(
                run.id,
                lambda r: dataclasses.replace(
                    r,
                    status=RunStatus.FAILED,
                    error=NO_ANSWER,
                    asked_at=asked,
                ),
            )
            return Tried.FAILED
        self._audited("start_run", run, session=started.session_id)
        base, base_remote = run.base, run.base_remote
        if spec.branch and run.role is Role.BUILDS:
            # The branch its sandbox cut the task's branch from, recorded while the build still holds it.
            base, base_remote = started.base, started.base_remote
            if base or started.family_base:
                try:
                    await self._record_base(
                        run.task_id,
                        base,
                        started.family_base,
                        started.made_from,
                        base_remote,
                        started.family_base_remote,
                    )
                except ValueError as refusal:
                    # The session already runs. Stop it, keeping the base it was actually cut from.
                    await self._update(
                        run.id,
                        lambda r: dataclasses.replace(
                            r,
                            status=RunStatus.RUNNING,
                            session_id=started.session_id,
                            base=base,
                            base_remote=base_remote,
                        ),
                    )
                    await self._reject_base(run.id, str(refusal))
                    return Tried.FAILED
        self._linking.add(run.id)
        try:
            live = await self._update(
                run.id,
                lambda r: dataclasses.replace(
                    r,
                    status=RunStatus.NEEDS_YOU
                    if started.waiting
                    else RunStatus.RUNNING,
                    session_id=started.session_id,
                    base=base,
                    base_remote=base_remote,
                    asked_at=asked,
                    secret_keys=started.secret_keys
                    if started.secret_keys is not None
                    else r.secret_keys,
                    cloned=started.cloned,
                ),
            )
            await self._went_live(live, asked, wait.stage if wait.entry else None)
        finally:
            self._linking.discard(run.id)
        await self._catch_up(live)
        return Tried.STARTED

    async def _record_recipient(
        self, run: Run, spec: SessionStart, asked: datetime
    ) -> bool:
        """Records on the run whom its session starts for, the secrets it could give them and whether it would clone a
        repository, just before the start call: record first, then start, so a start whose result is never known (a
        timeout, a restart) keeps the keys its session may have got and the clone it may have made, and a right, a
        profile or a repository changed later takes none from the landing. Whether it is recorded: if not, no start
        call is made, and the run fails, or keeps its position in the queue."""
        try:
            to = await self._sessions.recipient(spec)
            await self._update(
                run.id,
                lambda r: dataclasses.replace(
                    r,
                    person=to.person,
                    secret_keys=to.secret_keys,
                    wait=dataclasses.replace(r.wait, calling=True) if r.wait else None,
                    cloned=to.clones,
                ),
            )
            return True
        except Exception:
            log.exception("could not record whom %s starts for", run.id)
        if run.wait is not None:
            await self._wait(run, run.wait)
            return False
        try:
            await self._update(
                run.id,
                lambda r: dataclasses.replace(
                    r,
                    status=RunStatus.FAILED,
                    error=NOT_RECORDED,
                    asked_at=asked,
                    secret_keys=(),
                ),
            )
        except Exception:
            # Left as it is: `adopt` fails it at the next start of the work service.
            log.exception("could not fail %s, which was not started", run.id)
        return False

    async def _catch_up(self, run: Run) -> None:
        """What the agent session service reported while the run did not name its session yet (it was starting or
        resuming) is read now, once."""
        assert run.session_id is not None
        try:
            await self.report(run.task_id, run.session_id)
        except Exception:
            log.exception("could not read the state of %s", run.id)

    async def _record_base(
        self,
        task_id: int,
        base: str | None,
        family_base: str | None = None,
        made_from: str | None = None,
        base_remote: str | None = None,
        family_base_remote: str | None = None,
    ) -> None:
        """The task lands where its branch was cut from: its branch can't change any more. A subtask's family branch
        was cut from `family_base`, where its parent lands the whole job. A new branch was made from `made_from`. The
        remote branches they were cut from instead go with them."""
        try:
            await self._tasks.record_base(
                task_id, base, family_base, made_from, base_remote, family_base_remote
            )
        except LookupError:
            pass  # the task was deleted while its agent was starting: stopping the agent follows

    async def _reject_base(
        self, run_id: str, reason: str, retried: StopDue | None = None
    ) -> None:
        """Stops the run and fails it with `reason`. `retried`: the follow-up's try of this stop (`stop_due`), which
        does nothing once the run ended or holds another due."""
        run = await self._get(run_id)
        if retried is not None and (not run.live or run.stop_due != retried):
            return
        stopped: Run | None = None
        if run.live and run.status is not RunStatus.STARTING and run.session_id:
            try:
                stopped = await self._stop(run_id, reason)
            except (RunRefused, RunNotFound, SessionUnavailable) as error:
                # Keep the live run tracked if its session can't be stopped; one that no agent here could stop (or
                # that is stopping now) fails once the follow-up stops it (`stop_due`). A refusal is not tried again.
                why = f"{reason} {error}"
                later = isinstance(error, (SessionUnavailable, _NotNow))
                due = StopDue(StopKind.BASE, reason) if later else None

                def kept(r: Run) -> Run:
                    if not r.live or (retried is not None and r.stop_due != retried):
                        return r  # it ended, or its due changed, meanwhile
                    return dataclasses.replace(r, error=why, stop_due=due)

                await self._update(run_id, kept)
                return

        def failed(r: Run) -> Run:
            if stopped is not None and r.ended_at == stopped.ended_at:
                return dataclasses.replace(r, status=RunStatus.FAILED, error=reason)
            if not r.live:
                return r  # it ended meanwhile: its own end stays
            return dataclasses.replace(
                r,
                status=RunStatus.FAILED,
                error=reason,
                ended_at=self._clock(),
                stop_due=None,
            )

        await self._update(run_id, failed)

    async def _went_live(
        self, run: Run, asked: datetime, in_column: str | None = None
    ) -> None:
        """A session this process started or resumed, `asked` for then: link it to its task for its column's stay. It
        changes the task only if the task has stayed in that stage since then. One the work service started as its task
        entered `in_column` ends at once if the task left that column meanwhile."""
        assert run.session_id is not None
        try:
            await self._tasks.link_agent(
                run.task_id, run.session_id, run.column, asked, run.agent
            )
        except LookupError:
            # The task was deleted or archived while its agent was starting.
            await self._stop_quietly(
                run.id, await self._why_gone(run.task_id), StopKind.GONE
            )
            return
        except ValueError:
            log.warning("agent session %s is linked to another task", run.session_id)
        # The task left the column while its agent was starting: leaving stopped what was live then, and waits for an
        # agent's first turn before it stops one, so this one ends now.
        if in_column is None:
            return
        try:
            task = await self._tasks.task(run.task_id)
        except LookupError:
            return
        if task.stage != in_column:
            await self._stop_quietly(
                run.id,
                f"the task left {task.workflow.label(in_column)} while its agent was starting",
            )

    # Waiting for a free place (`places.Waiter`)

    def place_free(self) -> None:
        """An agent gave its place back, or may have: the starts that wait are tried."""
        self._places.poke()

    def board_changed(self) -> None:
        """A task or a link changed: a start that waits may have nothing to start any more."""
        self._places.look()

    def _others_wait(self) -> bool:
        """Whether a start made now goes behind others, with no try of its own. One for no person is tried: it is
        refused, saying why. One that can't wait (`Acting.caller`) is tried in its own call too."""
        return self._places.size > 0 and (
            self._acting is None
            or (self._acting.who() is not None and self._acting.caller() is not None)
        )

    async def _not_cleared(self, task_id: int) -> SessionFailed | None:
        """Before each try from the queue: its person may still use Work and start agents here, and agents may start at
        all. None: it may. Else what the start itself would raise: SessionFailed (it may not, so the run fails with the
        reason), NotAsked (not read), SessionUnavailable (all agents are stopped): the last two keep its position."""
        if self._clearance is None:
            return None
        answer = await self._clearance.start(task_id)
        if answer.refused is not None:
            return SessionFailed(answer.refused)
        if answer.held is not None:
            return (NotAsked if answer.unread else SessionUnavailable)(answer.held)
        return None

    async def _waits_again(
        self,
        run: Run,
        wait: PlaceWait,
        error: SessionFailed,
        workspace_id: str | None,
    ) -> Tried | None:
        """After a refused start or resume: the run waits when there is no free place. A try from the queue keeps its
        position too when the service does not serve now, when it could not read the offer of this run's workspace, or
        when the work service made no call. None: it failed."""
        trying = run.wait is not None
        if isinstance(error, NoPlace):
            return await self._wait(run, wait, workspace_id)
        if trying and isinstance(error, (NotAsked, OfferNotRead)):
            log.warning("did not start %s yet: %s", run.id, error)
            await self._wait(run, wait)
            return Tried.UNREAD
        if trying and isinstance(error, SessionUnavailable):
            await self._wait(run, wait)
            return Tried.UNAVAILABLE
        return None

    async def _wait(
        self, run: Run, wait: PlaceWait, workspace_id: str | None = None
    ) -> Tried:
        """The run waits in the queue, at the position of `wait`: with no session, branch or secret for a first start,
        which has none; with what its session got for a resume. One that joins the queue now is in the call of whom it
        waits for: it keeps who asks (`workspace_id`: the task's)."""
        trying = run.wait is not None
        if not trying:
            caller = self._acting.caller() if self._acting is not None else Caller()
            if caller is None:
                # Its key's limits end with this call: made later, the start would have all the rights of its person.
                await self._not_queued(run, wait, NO_WAIT_FOR_A_KEY)
                return Tried.FAILED
            wait = dataclasses.replace(wait, caller=caller)
        if not trying and workspace_id is not None:
            try:
                asker = await self._sessions.asker(workspace_id, run.project_id)
            except Exception:
                # Never in the queue for nobody: it could then start on another key.
                log.exception("could not read who asks for %s", run.id)
                await self._not_queued(run, wait, ASKER_NOT_READ)
                return Tried.FAILED
            wait = dataclasses.replace(wait, asker=asker)
        person = (
            run.person
            if trying or self._acting is None
            else self._acting.who() or run.person
        )
        ahead = self._places.ahead(run.id)
        if ahead is None:
            ahead = self._places.behind(wait.since)

        def waiting(r: Run) -> Run:
            if trying and r.wait is None:
                return r  # it started, or ended, all the same
            waits = dataclasses.replace(
                r,
                status=RunStatus.WAITING,
                person=person,
                wait=dataclasses.replace(wait, ahead=ahead, calling=False),
            )
            if r.session_id is not None:
                return waits
            return dataclasses.replace(
                waits,
                branch=None,
                base=None,
                base_remote=None,
                secret_keys=(),
                cloned=None,
            )

        waits = await self._update(run.id, waiting)
        if waits.wait is not None:
            self._places.join(run.id, wait.since, self)
        return Tried.NO_PLACE

    async def _not_queued(self, run: Run, wait: PlaceWait, reason: str) -> None:
        """A start or a resume that found no place and can't wait for one either: it failed, and says why."""

        def failed(r: Run) -> Run:
            if wait.end is not None:
                why = f"Couldn't resume it: {lower_first(reason)}"
                return dataclasses.replace(_back_to(r, wait.end), error=why)
            return dataclasses.replace(
                r,
                status=RunStatus.FAILED,
                error=reason,
                asked_at=wait.since,
                secret_keys=(),
                cloned=False,
            )

        await self._update(run.id, failed)

    def ahead_changed(self, run_id: str) -> None:
        self._spawn(self._record_ahead(run_id))

    async def _record_ahead(self, run_id: str) -> None:
        """How many starts are ahead of the run, as the queue is when it is saved: the boards hear the save."""

        def placed(r: Run) -> Run:
            ahead = self._places.ahead(run_id)
            if r.wait is None or ahead is None:
                return r
            return dataclasses.replace(r, wait=dataclasses.replace(r.wait, ahead=ahead))

        with contextlib.suppress(RunNotFound, RunChanged):
            await self._update(run_id, placed)

    def _try_lock(self, run_id: str) -> asyncio.Lock:
        lock = self._tries.get(run_id)
        if lock is None:
            lock = self._tries[run_id] = asyncio.Lock()
        return lock

    async def end_if_over(self, run_id: str) -> bool:
        async with self._try_lock(run_id):
            run = await self._runs.get(run_id)
            if run is None or run.wait is None:
                return True
            return await self._ended_as_over(run, run.wait)

    async def _ended_as_over(self, run: Run, wait: PlaceWait) -> bool:
        if not await self._over(run, wait):
            return False
        log.info("%s does not wait for a place any more: nothing is to start", run.id)
        await self._end_wait(run, "its start was not needed any more")
        return True

    async def _over(self, run: Run, wait: PlaceWait) -> bool:
        """Whether a start that waits has nothing to start any more: what would have refused it, or stopped it, had it
        run. Raises when the board can't be read: that decides nothing. A resume by hand is checked by its try, as one
        with no wait is: what refuses it gives its reason (`_check_resume`)."""
        try:
            task = await self._tasks.task(run.task_id)
        except LookupError:
            return True
        if (
            run.stop_due is not None  # asked for while its first call was in flight
            or task.archived
            or task.held
            or task.project_id != run.project_id
            or task.stage != wait.stage
            or (task.stage_since is not None and task.stage_since > wait.since)
        ):
            return True
        if wait.end is not None and not wait.entry:
            return False
        column = task.workflow.column_of(run.agent)
        if column is None or column.id != run.column:
            return True
        if task.starts_after and _builds_in(task.workflow, run.column):
            return True
        if run.role is Role.BUILDS and await self._subtasks_waiting(task):
            return True
        # An agent you linked by hand keeps the task: nothing starts by itself beside it.
        return wait.entry and any(
            r.live and r.origin is Origin.LINKED for r in await self._sessions_of(task)
        )

    async def _end_wait(self, run: Run, reason: str) -> Run:
        """The wait ends and nothing starts: a first start leaves no run, a resume is the ended run it was. Call it
        with the run's `_try_lock`."""
        assert run.wait is not None
        if (end := run.wait.end) is not None:
            ended = await self._update(
                run.id, lambda r: _back_to(r, end) if r.wait is not None else r
            )
        else:
            await self._runs.delete(run.id)
            self._changed()
            ended = dataclasses.replace(
                run,
                status=RunStatus.STOPPED,
                ended_at=self._clock(),
                end_reason=reason,
                wait=None,
            )
        self._places.leave(run.id)
        return ended

    async def try_place(self, run_id: str) -> Tried:
        async with self._try_lock(run_id):
            run = await self._runs.get(run_id)
            if run is None or run.wait is None:
                return Tried.OVER
            if self._acting is not None and run.wait.caller is None:
                log.error("the caller of %s was not read: it does not start", run_id)
                await self._not_queued(run, run.wait, CALLER_NOT_READ)
                return Tried.FAILED
            try:
                acting = await asyncio.to_thread(
                    self._acting_for, run.person, run.wait.caller
                )
                with acting:
                    if run.wait.end is None:
                        return await self._try_start(run, run.wait)
                    return await self._try_resume(run, run.wait, run.wait.end)
            except Exception:
                log.exception("could not try %s: it keeps its position", run_id)
                await self._wait(run, run.wait)
                now = await self._runs.get(run_id)
                return Tried.UNREAD if now is not None and now.wait else Tried.OVER

    def _acting_for(
        self, person: str | None, caller: Caller | None
    ) -> AbstractContextManager[object]:
        if self._acting is None or person is None:
            return contextlib.nullcontext()
        return self._acting.acting_for(person, caller)

    async def _try_start(self, run: Run, wait: PlaceWait) -> Tried:
        """A first start that waited, made again from the task as it is now: its checks, its recipe and its brief."""
        asked = self._clock()
        async with self._task_lock(run.task_id):
            if await self._ended_as_over(run, wait):
                return Tried.OVER
            try:
                c = await self._checked_start(
                    run.task_id, run.agent, None, lift_hold=False, ignoring=run.id
                )
                made, spec = await self._spec(
                    dataclasses.replace(run, role=c.agent.role, preset=c.preset),
                    c.task,
                    c.project,
                    c.recipe,
                    c.sessions,
                    c.failed,
                    c.qa,
                )
                starting = await self._update(
                    run.id,
                    lambda r: dataclasses.replace(
                        r,
                        status=RunStatus.STARTING,
                        role=made.role,
                        preset=made.preset,
                        branch=made.branch,
                        base=made.base,
                        base_remote=made.base_remote,
                    ),
                )
                if spec.branch and starting.role is Role.BUILDS:
                    spec = await self._cut_from(starting, c.project, spec)
            except _ForgeNotRead as unread:
                log.warning("did not start %s yet: %s", run.id, unread)
                await self._wait(run, wait)
                return Tried.UNREAD
            except RunRefused as refusal:
                await self._fail(run.id, str(refusal), asked)
                return Tried.FAILED
        return await self._open(starting, spec, asked, wait)

    async def _try_resume(self, run: Run, wait: PlaceWait, end: RunEnd) -> Tried:
        """A resume that waited. One that the work service made by itself and that can't take place any more, or fails,
        gives a new start, as it does with no wait: the new start has the position of the resume, and the ended run
        says why only when its session was asked and refused."""
        asked, ended = self._clock(), _back_to(run, end)
        instead: AgentPreset | None = None
        no_clone = False
        async with self._task_lock(run.task_id):
            if await self._ended_as_over(run, wait):
                return Tried.OVER
            try:
                if wait.entry:
                    task = await self._tasks.task(run.task_id)
                    agent = task.workflow.agent(run.agent)
                    assert agent is not None  # `_over` found it
                    instead = (await self._recipe(task, agent)).preset
                    others = [
                        r for r in await self._sessions_of(task) if r.id != run.id
                    ]
                    no_clone = await self._lacks_its_clone(ended, task)
                    if no_clone or not self._goes_on(
                        ended, agent, instead, others, task
                    ):
                        raise RunRefused("its agent or its work changed meanwhile.")
                task, project, helper_note = await self._check_resume(
                    ended, ignoring=run.id
                )
            except RunRefused as refusal:
                if instead is not None:
                    log.info("a new agent starts instead of %s: %s", run.id, refusal)
                    await self._update(run.id, lambda r: _back_to(r, end))
                    if no_clone and run.role is Role.BUILDS:
                        await self._say_built_anew(run.task_id)
                    await self._start_instead(run, wait, instead)
                    return Tried.FAILED
                why = f"Couldn't resume it: {refusal}"
                await self._update(
                    run.id, lambda r: dataclasses.replace(_back_to(r, end), error=why)
                )
                return Tried.FAILED
            note = (
                helper_note
                if helper_note is not None
                else await self._told(wait.tell, ended, task)
            )
            resuming = await self._update(
                run.id,
                lambda r: dataclasses.replace(
                    r,
                    status=RunStatus.STARTING,
                    wait=dataclasses.replace(wait, ahead=r.ahead or 0, calling=True),
                ),
            )
        tried = await self._relaunch(
            _Resuming(resuming, note, ended, wait, project.workspace_id), asked
        )
        if tried is Tried.FAILED and instead is not None:
            await self._start_instead(run, wait, instead)
        return tried

    async def _start_instead(
        self, run: Run, wait: PlaceWait, preset: AgentPreset
    ) -> None:
        """A first start of the agent, at the position of its resume that did not take place."""
        ahead = self._places.behind(wait.since) - 1  # the resume leaves the queue
        started = await self._save(
            Run(
                self._run_id(run.task_id),
                run.task_id,
                run.project_id,
                run.role,
                preset,
                RunStatus.WAITING,
                self._clock(),
                run.column,
                run.agent,
                secret_keys=(),
                person=run.person,
                wait=PlaceWait(
                    wait.since,
                    wait.stage,
                    wait.entry,
                    max(ahead, 0),
                    asker=wait.asker,
                    caller=wait.caller,
                ),
            )
        )
        self._places.join(started.id, wait.since, self)

    async def _start_or_record(
        self, task_id: int, agent: StageAgent, column: str, recipe: StageRecipe
    ) -> None:
        try:
            await self._start(task_id, agent.id, recipe, in_column=column)
        except _LeftColumn as moved_on:
            log.info("%s", moved_on)
        except _AlreadySaid as refusal:
            log.info("no agent started for task %s: %s", task_id, refusal)
        except RunRefused as refusal:
            await self._record_refusal(task_id, agent, column, recipe, refusal)
        except Exception:
            log.exception("could not start an agent for task %s", task_id)

    async def _record_refusal(
        self,
        task_id: int,
        agent: StageAgent,
        column: str,
        recipe: StageRecipe,
        refusal: RunRefused,
    ) -> None:
        task = await self._tasks.task(task_id)
        run = Run(
            self._run_id(task_id),
            task_id,
            task.project_id,
            agent.role,
            recipe.preset,
            RunStatus.FAILED,
            self._clock(),
            column,
            agent.id,
            error=str(refusal),
            secret_keys=(),
        )
        await self._save(run)

    # Stopping

    async def stop(self, run_id: str) -> Run:
        """Ends a live session, keeping its history: its agent gives its place back at once. A run that waits for a
        place stops waiting: a first start is then gone, a resume is the ended run it was; no agent was stopped, so
        only the other stop is recorded (`_audited`). Raises RunRefused, RunNotFound."""
        return await self._stop(run_id, "you stopped it", audited=True)

    async def _stop(self, run_id: str, reason: str, *, audited: bool = False) -> Run:
        run = await self._get(run_id)
        if run.wait is not None:
            # A try in progress ends first: it may have started the agent, which then stops as any other.
            async with self._try_lock(run_id):
                run = await self._get(run_id)
                if run.wait is not None:
                    return await self._end_wait(run, reason)
        if not run.live:
            raise RunRefused("This session has already ended.")
        if run.status is RunStatus.STARTING or run.session_id is None:
            raise _NotNow("This session is still starting: stop it once it runs.")
        if run_id in self._stopping:
            raise _NotNow("This session is already stopping.")
        self._stopping.add(run_id)
        try:
            try:
                await self._sessions.stop(run.session_id)
            except SessionUnavailable:
                raise  # nothing was done: the caller tries again
            except SessionFailed as error:
                problem = f"Couldn't stop it: {error}"
                await self._update(
                    run_id, lambda r: dataclasses.replace(r, error=problem)
                )
                raise RunRefused(problem) from error
            stopped = await self._update(
                run_id,
                lambda r: dataclasses.replace(
                    r,
                    status=RunStatus.STOPPED,
                    ended_at=self._clock(),
                    end_reason=reason,
                    error=None,
                    stop_due=None,
                ),
            )
        finally:
            self._stopping.discard(run_id)
        if audited:
            self._audited("stop_run", stopped, session=stopped.session_id)
        self.place_free()
        await self._unlink(stopped)
        return stopped

    async def _stop_quietly(
        self,
        run_id: str,
        reason: str,
        kind: StopKind = StopKind.COLUMN,
        *,
        stamp: str | None = None,
        retried: StopDue | None = None,
    ) -> None:
        """Automatic stops: a refusal is kept on the session, which stays live, and is not tried again. A stop that
        cannot be done now (no agent runs here, the session is still starting, another stop of it is in flight) keeps
        the run as it is, and the follow-up tries it again while it is due (`stop_due`, with the task as it was when
        the stop was decided: `stamp`, else as it is now). `retried`: the due that the follow-up tries again, the only
        one a refusal clears."""

        async def due() -> StopDue:
            at = stamp if stamp is not None else await self._stamp_of(run_id)
            return StopDue(kind, reason, at)

        try:
            await self._stop(run_id, reason)
        except _NotNow as not_now:
            log.info("did not stop %s yet (%s): %s", run_id, reason, not_now)
            await self._keep_due(run_id, await due(), retried)
        except (RunRefused, RunNotFound) as refusal:
            log.info("did not stop %s: %s", run_id, refusal)
            if retried is not None:
                await self._forget_stop(run_id, retried)
        except SessionUnavailable as unavailable:
            log.warning("could not stop %s (%s): %s", run_id, reason, unavailable)
            problem = f"Couldn't stop it: {unavailable}"
            await self._keep_due(run_id, await due(), retried, problem)

    async def _keep_due(
        self,
        run_id: str,
        due: StopDue,
        retried: StopDue | None,
        problem: str | None = None,
    ) -> None:
        """The live run keeps `due` (and says `problem`), unless the due that was tried again (`retried`) changed."""

        def kept(r: Run) -> Run:
            if not r.live or (retried is not None and r.stop_due != retried):
                return r  # it ended, or its due changed, meanwhile
            return dataclasses.replace(
                r, stop_due=due, error=r.error if problem is None else problem
            )

        try:
            await self._update(run_id, kept)
        except (RunNotFound, RunChanged):
            pass  # gone, or changed past the attempts: the log keeps it

    async def _forget_stop(self, run_id: str, due: StopDue) -> None:
        """The run keeps going: `due` is no longer due (a newer one stays)."""
        try:
            await self._update(
                run_id,
                lambda r: (
                    dataclasses.replace(r, stop_due=None) if r.stop_due == due else r
                ),
            )
        except (RunNotFound, RunChanged):
            pass

    async def _task_exists(self, task_id: int) -> bool:
        try:
            await self._tasks.task(task_id)
        except LookupError:
            return False
        return True

    async def _stamp_of(self, run_id: str) -> str:
        run = await self._runs.get(run_id)
        if run is None:
            return ""
        try:
            return task_stamp(await self._tasks.task(run.task_id))
        except LookupError:
            return ""

    async def _still_due(self, run: Run, due: StopDue) -> bool:
        """Whether the automatic stop that could not be done is due still: its task is gone, archived, or off the
        run's board; a base refusal always is; a stop of a column's stay is, while the run is out of its task's column
        (or its agent out of the column's agents), or the task has not changed since (`task_stamp`)."""
        try:
            task = await self._tasks.task(run.task_id)
        except LookupError:
            return True
        if due.kind is StopKind.BASE:
            return True
        if due.kind is StopKind.GONE:
            return task.archived or task.project_id != run.project_id
        return _column_stop_due(run, due, task)

    async def _retry_stop(self, run: Run, due: StopDue) -> None:
        """The follow-up's try of an automatic stop that could not be done, ended as that stop ends it: a base
        refusal fails the run, a column's stay waits for its agent's turn (`_stop_once_done`), and a deleted task's
        run stops as the delete stops it."""
        try:
            if not await self._still_due(run, due):
                log.info("%s no longer stops: %s", run.id, due.reason)
                await self._forget_stop(run.id, due)
            elif due.kind is StopKind.BASE:
                await self._reject_base(run.id, due.reason, retried=due)
            elif due.kind is StopKind.GONE:
                await self._stop_quietly(run.id, due.reason, StopKind.GONE, retried=due)
            elif not await self._task_exists(run.task_id):
                await self._stop_quietly(
                    run.id,
                    await self._why_gone(run.task_id),
                    StopKind.GONE,
                    retried=due,
                )
            elif await self._stop_once_done(
                run.id,
                run.task_id,
                due.reason,
                lambda task: not _column_stop_due(run, due, task),
                retried=due,
            ):
                await self._forget_stop(
                    run.id, due
                )  # the task changed while its agent finished
        except Exception:
            log.exception("could not stop %s again", run.id)
        finally:
            self._retrying.discard(run.id)

    async def _unlink(self, run: Run) -> None:
        if run.session_id is None:
            return
        try:
            await self._tasks.unlink_agent(run.task_id, run.session_id)
        except LookupError:
            pass  # its task is gone

    # Reminding

    async def remind(self, run_id: str) -> Run:
        """Prompts a reviewer whose turn ended on its report once, to move or approve its task. Never automatic: a turn
        that ended can't tell a finished agent from one waiting on background work. Raises RunRefused, RunNotFound."""
        run = await self._get(run_id)
        if run_id in self._reminding:
            raise RunRefused("A reminder is already on its way to this agent.")
        self._reminding.add(run_id)
        try:
            text = await self._reminder(run)
            assert run.session_id is not None
            try:
                await self._sessions.prompt(run.session_id, text)
            except SessionBlocked as blocked:
                raise RunRefused(_NOT_READY[Availability.BLOCKED]) from blocked
            except SessionFailed as failed:
                raise RunRefused(f"Couldn't remind it: {failed}") from failed
            return await self._update(
                run_id, lambda r: dataclasses.replace(r, reminded_at=self._clock())
            )
        finally:
            self._reminding.discard(run_id)

    async def _reminder(self, run: Run) -> str:
        """The reminder for a session that may get one; RunRefused says why not."""
        if not run.live:
            raise RunRefused("This session has ended.")
        if run.shown is RunStatus.WAITING:
            raise RunRefused("This session waits for a free place.")
        if run.status is RunStatus.STARTING or run.session_id is None:
            raise RunRefused("This session is still starting.")
        if run.status is RunStatus.NEEDS_YOU:
            raise RunRefused(
                "Its agent is waiting for you at a request: answer it first."
            )
        if run.origin is Origin.LINKED:
            raise RunRefused(
                "You linked this agent yourself: the work service reminds only the agents it started."
            )
        try:
            task = await self._tasks.task(run.task_id)
        except LookupError as gone:
            raise RunRefused("The task is gone.") from gone
        if task.archived:
            raise RunRefused(ARCHIVED)
        agent = task.workflow.agent(run.agent)
        if agent is None:
            raise RunRefused("Its workflow no longer has this agent.")
        name = agent_name(agent)
        if agent.helps:
            raise RunRefused(f"{name} works with you.")
        if agent.start is not Start.ON_ENTRY:
            raise RunRefused(f"{name} was started by hand: it works with you.")
        if agent.role is not Role.REVIEWS:
            raise RunRefused(f"{name} doesn't review.")
        if task.stage != run.column:
            raise RunRefused(
                f"The task is in {task.workflow.label(task.stage)} now, not {task.workflow.label(run.column)}."
            )
        if task.held:
            raise RunRefused(f"The task is held: {task.held}")
        stay = Stay(
            task.workflow,
            run.column,
            subtask=task.parent_id is not None,
            agent_id=agent.id,
        )
        if not (text := reminder_note(task.id, stay)):
            raise RunRefused(f"{name} has no moves of its own from {stay.here}.")
        if agent.id in task.votes:
            raise RunRefused(f"{name} already voted in this stay.")
        state = availability(await self._sessions.state(run.session_id))
        if state is not Availability.READY:
            raise RunRefused(_NOT_READY[state])
        return text

    # Resuming

    async def resume(
        self, run_id: str, *, lift_hold: bool = True, by: Actor | None = None
    ) -> Run:
        """Picks an ended session's conversation up again. Raises RunRefused, RunNotFound. A landing agent hears why
        landing failed; an agent whose task leaves a column waiting for you (Ready) hears its new notes; any other
        session hears what it missed (see `_missed`). Resumed by you, a held task is yours again; `lift_hold=False` (a
        coordinator) refuses a held task instead."""
        resuming = await self._prepare_resume(
            run_id, manual=True, lift_hold=lift_hold, by=by
        )
        self._spawn(self._relaunch(resuming, resuming.wait.since))
        return resuming.run

    async def _landing_note(self, ended: Run) -> str:
        """Why the task's landing failed, and the notes written since the landing session ended. Empty without a
        failed landing: resuming it is refused then."""
        landing = await self._landings.get(ended.task_id) if self._landings else None
        if landing is None or landing.status is not LandingStatus.FAILED:
            return ""
        notes, _ = await self._since(ended.task_id, ended.ended_at)
        return landing_note(ended.task_id, landing.error or "", notes)

    async def resume_blocker(self, run: Run, ignoring: str | None = None) -> str | None:
        """Why an ended session can't be resumed right now, or None. `ignoring`: as for a start's checks."""
        if run.status is RunStatus.FAILED:
            return "This session failed to start."
        if over := _over_for_good(run):
            return over
        provider = provider_of(run.preset.provider, self._profiles)
        if provider is None:
            return f"The work service can't resume {run.preset.provider} agents."
        if not provider.resumes:
            return f"{provider.label} can't resume sessions."
        if not run.session_id:
            return "Its agent session never started."
        try:
            self._check_agent_is_free(
                await self._task_runs(run.task_id),
                run.agent,
                await self._name_of(run),
                ignoring,
            )
        except RunRefused as refusal:
            return str(refusal)
        return None

    async def _name_of(self, run: Run) -> str:
        """How refusals name the session's agent: by its label in its task's workflow, as long as it has it."""
        try:
            agent = (await self._tasks.task(run.task_id)).workflow.agent(run.agent)
        except LookupError:
            agent = None
        return agent_name(agent) if agent else f"{run.agent or run.column} agent"

    async def _check_resume(
        self, ended: Run, ignoring: str | None = None
    ) -> tuple[TaskInfo, ProjectInfo, str | None]:
        """Every refusal of a resume, with the task and project it read, and a helper's note (where the result is, and
        what it missed; None for an agent that doesn't help). Call it under the task's lock."""
        if blocker := await self.resume_blocker(ended, ignoring):
            raise RunRefused(blocker)
        task = await self._tasks.task(ended.task_id)
        if task.archived:
            raise RunRefused(ARCHIVED)
        _check_not_waiting(task, ended.column)
        project = await self._projects.project(task.project_id)
        agent = task.workflow.agent(ended.agent)
        helps = agent is not None and agent.helps
        if ended.role is Role.LANDS:
            await self._failed_landing(task, await self._sessions_of(task))
        return (
            task,
            project,
            await self._qa_resume(ended, task, project) if helps else None,
        )

    async def _prepare_resume(
        self,
        run_id: str,
        tell: Tell | None = None,
        *,
        manual: bool = False,
        lift_hold: bool = True,
        by: Actor | None = None,
        in_column: str | None = None,
    ) -> _Resuming:
        """The session marked as resuming, told what `tell` says: by default, what a resume of yours tells it (see
        `resume`). `in_column`: a resume the work service decided on as the task entered that column, which it no longer does once the task left it
        (`_LeftColumn`)."""
        task_id = (await self._get(run_id)).task_id
        async with self._task_lock(task_id):
            ended = await self._get(run_id)
            if ended.live:
                raise RunRefused("This session is live already.")
            task, project, helper_note = await self._check_resume(ended)
            if not lift_hold:
                _check_not_held(task)
            if in_column is not None and task.stage != in_column:
                raise _LeftColumn(
                    f"#{task_id} left {task.workflow.label(in_column)} before its agent resumed."
                )
            stage = task.stage
            if tell is None and _waits_before(task, ended.column):
                stage = ended.column  # the resume moves the task there
                tell = Tell(TellKind.BACK, stage, task.stage, task.stage_since)
            elif tell is None:
                lands = ended.role is Role.LANDS
                tell = Tell(TellKind.LANDING if lands else TellKind.MISSED)
            # A helper hears where the result is.
            note = (
                helper_note
                if helper_note is not None
                else await self._told(tell, ended, task)
            )
            resuming = await self._update(
                run_id,
                lambda r: dataclasses.replace(
                    # It keeps when it stopped until it runs again: a restart meanwhile leaves it stopped then (`adopt`).
                    r,
                    status=RunStatus.STARTING,
                    end_reason=None,
                    error=None,
                    reminded_at=None,
                    stop_due=None,
                ),
            )
            if manual:
                await self._resume_manual(
                    resuming, task, ended, by, lift_hold=lift_hold
                )
        wait = PlaceWait(
            self._clock(),
            stage,
            entry=in_column is not None,
            tell=tell,
            end=_end_of(ended),
        )
        return _Resuming(resuming, note, ended, wait, project.workspace_id)

    async def _told(self, tell: Tell | None, ended: Run, task: TaskInfo) -> str:
        """The text of what a resumed session is told, as the task is now."""
        if tell is None or tell.kind is TellKind.MISSED:
            return await self._missed(ended, task)
        if tell.kind is TellKind.LANDING:
            return await self._landing_note(ended)
        if tell.kind is TellKind.WORKFLOW:
            return workflow_note(
                task.id, task.workflow, task.workflow.label(ended.column)
            )
        return await self._back_note(ended, tell.stage, tell.previous, tell.since)

    async def _resume_manual(
        self,
        run: Run,
        task: TaskInfo,
        ended: Run,
        by: Actor | None,
        *,
        lift_hold: bool,
    ) -> None:
        """You resumed a session of the column after the one the task waits for you in (Ready): the task moves into
        its column. A held task is yours again. A refusal puts the session back as it ended."""
        try:
            if not lift_hold:
                _check_not_held(task)
            if _waits_before(task, run.column):
                await self._tasks.begin(task.id, task.stage, run.column, by)
                self._audited("start_move", run, source=task.stage, target=run.column)
            if task.held and lift_hold:
                await self._tasks.take_over(task.id)
        except Exception as error:
            await self._update(run.id, lambda r: _back_to(r, ended))
            if isinstance(error, ValueError):
                raise RunRefused(str(error)) from error
            raise

    async def _missed(self, ended: Run, task: TaskInfo) -> str:
        """What a session you resume is told about the time it was stopped. Back in its column since then, its task came
        back to it: it hears so as an automatic resume would, and a reviewer reads the changes again. Otherwise, the
        notes written and the files attached since it stopped, if any."""
        since = ended.ended_at
        if since is None:
            return ""
        column, label = ended.column, task.workflow.label
        notes, files = await self._since(task.id, since)
        secrets = await self._secrets_since(ended, since)
        if (
            task.stage == column
            and task.stage_since is not None
            and task.stage_since > since
        ):
            again = await self._again(ended)
            return resumed_note(
                task.id,
                label(column),
                notes,
                files,
                came_back=True,
                again=again,
                secrets=secrets,
                flow=columns_of(task.workflow),
            )
        return resumed_note(
            task.id,
            label(task.stage),
            notes,
            files,
            own_stage=task.stage == column,
            secrets=secrets,
            flow=columns_of(task.workflow),
        )

    async def _relaunch(self, resuming: _Resuming, asked: datetime) -> Tried:
        """Resumes the run's session, in the call context of whom it goes on for. `asked`: the stay its agent works on
        began by then."""
        run, ended, wait = resuming.run, resuming.ended, resuming.wait
        assert run.session_id is not None
        if run.wait is None and self._others_wait() and self._its_own(ended):
            return await self._wait(run, wait, resuming.workspace_id)
        try:
            if run.wait is not None and (held := await self._not_cleared(run.task_id)):
                raise held
            resumed = await self._sessions.resume(
                run.session_id,
                resuming.note,
                task_id=run.task_id,
                asker=wait.asker,
                ask_right=run.wait is not None and not wait.entry,
            )
        except Exception as error:
            if isinstance(error, SessionFailed):
                tried = await self._waits_again(run, wait, error, resuming.workspace_id)
                if tried is not None:
                    return tried
            else:
                log.exception("could not resume the agent session of %s", run.id)
            reason = str(error) if isinstance(error, SessionFailed) else "no answer"
            # It stays the ended session it was, and can be tried again.
            await self._update(
                run.id,
                lambda r: dataclasses.replace(
                    _back_to(r, ended), error=f"Couldn't resume it: {reason}"
                ),
            )
            return Tried.FAILED
        self._audited("resume_run", run, session=resumed.session_id)
        self._linking.add(run.id)
        try:
            live = await self._update(
                run.id,
                lambda r: dataclasses.replace(
                    r,
                    status=RunStatus.NEEDS_YOU
                    if resumed.waiting
                    else RunStatus.RUNNING,
                    session_id=resumed.session_id,
                    ended_at=None,
                    asked_at=asked,
                ),
            )
            await self._went_live(live, asked, wait.stage if wait.entry else None)
        finally:
            self._linking.discard(run.id)
        await self._catch_up(live)
        return Tried.STARTED

    def _its_own(self, ended: Run) -> bool:
        """Whether the caller is whom the session started for, as far as the run knows: only they resume it. Anyone
        else's resume is not put in the queue: it is refused at once."""
        if self._acting is None or ended.person is None:
            return True
        return self._acting.who() == ended.person

    def _anothers(self, run: Run) -> bool:
        """Whether the current call is for another person than the one the run's session started for: that session takes
        no prompt from it, so none is tried."""
        who = self._acting.who() if self._acting is not None else None
        return who is not None and run.person is not None and who != run.person

    # Following the board

    def task_created(self, task_id: int) -> None:
        self._spawn(self._start_created(task_id))

    async def _start_created(self, task_id: int) -> None:
        """The agents of the column a task is created in that start on entry start, unless it was created with an
        agent linked."""
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return
        if task.held or task.agents:
            return
        tell = Tell(TellKind.BACK, task.stage)
        await self._each(
            task_id, {agent.id: tell for agent in _on_entry(task.workflow, task.stage)}
        )

    def task_moved(
        self,
        task_id: int,
        stage: str,
        previous: str,
        since: datetime | None = None,
        entered: datetime | None = None,
    ) -> None:
        """Leaving a column stops the sessions the work service started for it. Entering a column resumes the latest
        session of each of its agents that start on entry, or starts a new one, unless the task is held. A resumed agent
        reads the notes written since the task entered `previous`, at `since`. `entered`: when it entered `stage` (its
        `stage_since` there), which names the review round the move opened; None: the move's round gets no head."""
        if stage == previous:
            return
        # Counted at once: coming back before its sessions stopped waits for them (see `_resume_or_start`).
        key = (task_id, previous)
        self._leaving[key] = self._leaving.get(key, 0) + 1
        self._spawn(self._stop_on_leaving(task_id, previous, stage))
        self._spawn(self._enter(task_id, stage, previous, since, entered))

    async def _enter(
        self,
        task_id: int,
        stage: str,
        previous: str,
        since: datetime | None,
        entered: datetime | None = None,
    ) -> None:
        """A split task's builder starts only when it comes back from its final review, every subtask landed: until
        then, the subtasks build, and the conductor sends it to that review."""
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return
        workflow = task.workflow
        sent_back = _sent_back(workflow, previous, stage)
        if (
            sent_back
            and workflow.column(stage) is not None
            and any(a.role is Role.BUILDS for a in workflow.agents_in(stage))
        ):
            await self._record_round_head(task, previous, stage, entered)
        agents = []
        for agent in _on_entry(workflow, stage):
            if (
                agent.role is Role.BUILDS
                and task.subtasks
                and (not sent_back or await self._subtasks_waiting(task))
            ):
                continue
            agents.append(agent.id)
        # Side by side, each in a session of its own: one resuming doesn't hold the others back.
        await self._each(
            task_id, dict.fromkeys(agents, Tell(TellKind.BACK, stage, previous, since))
        )

    def links_lifted(self, task_id: int) -> None:
        """The last link that held the task's build lifted: the agents of its column that start on entry start, as if
        it had just entered it, unless it is held; a split task's subtasks build first, as ever."""
        self._spawn(self._lifted(task_id))

    async def _lifted(self, task_id: int) -> None:
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return
        if not task.archived:
            await self._enter(task_id, task.stage, task.stage, task.stage_since)

    def workflow_changed(self, task_id: int, moved: bool) -> None:
        """The task follows another workflow. One that entered the new workflow's first column `moved`, and
        `task_moved` follows it. One that kept its column keeps the sessions of the agents the column has in the new
        workflow too, by id (a Scoping agent that switched its own task carries on), and stops the others; the agents
        the column gains start on entry, unless the task is held."""
        if not moved:
            self._spawn(self._follow_workflow(task_id))

    async def _follow_workflow(self, task_id: int) -> None:
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return
        workflow, column = task.workflow, task.stage
        kept = {agent.id for agent in workflow.agents_in(column)}
        await self._stop_where(
            task_id,
            lambda run: run.column == column and run.agent not in kept,
            f"the task moved to {workflow.name}",
        )
        tell = Tell(TellKind.WORKFLOW)
        await self._each(
            task_id, {agent.id: tell for agent in _on_entry(workflow, column)}
        )

    def task_approved(self, task_id: int, agent: str) -> None:
        """`agent` approved the task: the approving edge moved it on, and leaving its column ends its session; or it is
        held where it was, and its session ends all the same, once its turn ends."""
        self._spawn(self._approved(task_id, agent))

    async def _approved(self, task_id: int, agent: str) -> None:
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return
        column = task.workflow.column_of(agent)
        if column is not None and task.stage == column.id:
            await self._stop_where(
                task_id, lambda run: run.agent == agent, "it approved the task"
            )

    # Following landings

    def landing_started(self, task_id: int) -> None:
        """The task is about to land (it entered the column that lands, you retried, or its landing agent asked for it):
        its landing sessions end once their turn ends, so landing can use the branch."""
        self._spawn(self._stop_where(task_id, _lands, "the task is landing again"))

    def landing_failed(self, landing: TaskLanding) -> None:
        """git refused to land the task: the agents of the column that lands which start on a landing refusal clear the
        way. Each new refusal resumes the latest session of each with the reason, as entering a column does. Failures a
        Retry fixes (no answer, an agent still on the branch, a restart) start nothing."""
        if landing.git_refused:
            self._spawn(self._clear_the_way(landing))

    async def _clear_the_way(self, landing: TaskLanding) -> None:
        try:
            task = await self._tasks.task(landing.task_id)
        except LookupError:
            return
        if not task.workflow.lands_in(task.stage) or task.archived or not task.lands:
            return  # moved on or archived meanwhile, or you turned landing off
        agents = [
            agent.id
            for agent in task.workflow.agents_in(task.stage)
            if agent.start is Start.ON_LANDING_REFUSAL
        ]
        await self._each(task.id, dict.fromkeys(agents, Tell(TellKind.LANDING)))

    def landing_chosen(self, task_id: int, lands: bool) -> None:
        """You turned the task's landing off: its landing sessions end once their turn ends, as leaving the column that
        lands does, unless you turn it back on before."""
        if not lands:
            self._spawn(
                self._stop_where(
                    task_id, _lands, "landing was turned off", lambda task: task.lands
                )
            )

    def task_deleted(self, task_id: int) -> None:
        self._spawn(self._end_sessions(task_id, "the task was deleted"))

    def task_archived(self, task_id: int) -> None:
        """Like deleting it: the sessions the work service started stop, and agents you linked go on with no task."""
        self._spawn(self._end_sessions(task_id, "the task was archived"))

    def task_halted(self, task_id: int) -> None:
        """A subtask was added to the task while it stays in its go column, and it waits for the subtask to land: the
        sessions the work service started for it stop, once their turn ends, and the board unlinks them. A task that
        moved back loses its column's sessions the usual way (`task_moved`)."""
        self._spawn(
            self._stop_where(
                task_id, lambda run: True, "a subtask was added to the task"
            )
        )

    def agent_linked(self, task_id: int, session_id: str, by_hand: bool = True) -> None:
        """An agent linked to the task. One the work service linked (not `by_hand`) is a session it started, and its run
        records it already: that run may even have ended by now (the task left its column as the agent started), and
        a run of a session linked by hand made from it would keep the next column's agents from starting."""
        if by_hand:
            self._spawn(self._record_link(task_id, session_id))

    def agent_unlinked(self, task_id: int, session_id: str) -> None:
        self._spawn(self._forget_link(task_id, session_id))

    async def _stop_on_leaving(self, task_id: int, left: str, to: str) -> None:
        """A task back in the column before its sessions stopped is in a new stay: those sessions can't change it
        anymore, so they stop all the same, and the stay gets sessions of its own, told what entering it says. A helper
        first stops what it started (see `_wind_down`). The wind-down and the stop share one deadline, `stop_wait`
        seconds from now: each session that leaves is stopped by then, at most one `poll` and its cancel later, however
        long its agent keeps its turn (the landing waits that long for them). `task_moved` counted the leaving."""
        key = (task_id, left)
        deadline = asyncio.get_running_loop().time() + self._stop_wait
        try:
            try:
                workflow = (await self._tasks.task(task_id)).workflow
            except LookupError:
                workflow = NO_WORKFLOW  # deleted: its sessions stop all the same
            if helpers := {
                agent.id for agent in workflow.agents_in(left) if agent.helps
            }:
                try:
                    await self._wind_down(
                        task_id,
                        helpers,
                        workflow.label(left),
                        workflow.label(to),
                        deadline,
                    )
                except Exception:
                    log.exception(
                        "could not wind the helper of task %s down: stopping it as it is",
                        task_id,
                    )
            await self._stop_where(
                task_id,
                lambda run: run.column == left,
                f"the task left {workflow.label(left)}",
                deadline=deadline,
            )
        finally:
            async with self._task_lock(
                task_id
            ):  # `_resume_or_start` looks at the sessions with it held
                self._leaving[key] -= 1
                if not self._leaving[key]:
                    del self._leaving[key]
                notes = None if key in self._leaving else self._returned.pop(key, None)
        await self._each(task_id, notes or {})

    async def _wind_down(
        self, task_id: int, helpers: set[str], left: str, to: str, deadline: float
    ) -> None:
        """The task left a helper's column (QA), for Done maybe, where landing takes its branch: each live helper the
        work service started is asked to stop what it started there (servers, containers), and the engine waits until
        it has, until `deadline` at most (the loop's time), before ending its session: the stop that follows has the
        same deadline, and cancels a turn still running then. It has `wake_wait` seconds to take the note, and may stop
        at a request meanwhile: that waits for you too. One that can't take the note (waiting, gone, its turn still
        running) is stopped as it is, by the same deadline, and how it ended says so."""
        running = [
            r
            for r in await self._task_runs(task_id)
            if r.live
            and r.agent in helpers
            and r.origin is Origin.STARTED
            and r.session_id
            # One that waits for a place runs no agent: a prompt would start it.
            and r.status not in (RunStatus.STARTING, RunStatus.WAITING)
        ]
        await asyncio.gather(
            *(self._wind_down_one(run, left, to, deadline) for run in running)
        )

    async def _wind_down_one(
        self, run: Run, left: str, to: str, deadline: float
    ) -> None:
        assert run.session_id is not None
        if self._anothers(run):
            # Only its person prompts it: asked by who moved the task, it is refused, and logged as a denial.
            reason = f"the task left {left}, and only its person can ask it to stop what it started"
            await self._stop_once_done(run.id, run.task_id, reason, deadline=deadline)
            return
        try:
            await self._sessions.prompt(
                run.session_id, qa_leaving_note(run.task_id, left, to)
            )
        except SessionFailed as error:
            reason = f"the task left {left}, and it couldn't be asked to stop what it started ({str(error).rstrip('.')})"
            await self._stop_once_done(run.id, run.task_id, reason, deadline=deadline)
            return
        loop = asyncio.get_running_loop()
        asked = loop.time()
        took_it = False
        while loop.time() < deadline:
            current = await self._runs.get(run.id)
            if current is None or not current.live:
                return
            try:
                state = await self._sessions.state(run.session_id)
            except SessionUnavailable:
                # No telling whether it took the note: it gets its time, as a busy agent does.
                await asyncio.sleep(self._poll)
                continue
            if state in (SessionState.RUNNING, SessionState.WAITING):
                took_it = True
            elif took_it or loop.time() >= asked + self._wake_wait:
                return
            await asyncio.sleep(self._poll)

    async def _stop_where(
        self,
        task_id: int,
        which: Callable[[Run], bool],
        reason: str,
        keep: Callable[[TaskInfo], bool] = lambda task: False,
        deadline: float | None = None,
    ) -> None:
        """Stops the task's live sessions the work service started that `which` picks, each once its agent's turn ends
        (see `_stop_once_done`), by `deadline` if given. Agents you linked go on."""
        sessions = [
            r
            for r in await self._task_runs(task_id)
            if r.live and r.origin is Origin.STARTED and which(r)
        ]
        await asyncio.gather(
            *(
                self._stop_once_done(r.id, task_id, reason, keep, deadline=deadline)
                for r in sessions
            )
        )

    async def _stop_once_done(
        self,
        run_id: str,
        task_id: int,
        reason: str,
        keep: Callable[[TaskInfo], bool] = lambda task: False,
        retried: StopDue | None = None,
        deadline: float | None = None,
    ) -> bool:
        """An agent that moved or approved its own task is still writing its reply: let it finish, up to `stop_wait`,
        or until `deadline` (the loop's time) when the caller gives one. It stays if `keep` says so of its task by
        then: whether it did. A stop that cannot be done then is due with the task as it was when the stop was decided
        (now). `retried`: the follow-up's try of a due stop."""
        try:
            stamp = task_stamp(await self._tasks.task(task_id))
        except LookupError:
            stamp = ""
        loop = asyncio.get_running_loop()
        if deadline is None:
            deadline = loop.time() + self._stop_wait
        while loop.time() < deadline:
            run = await self._runs.get(run_id)
            if run is None or not run.live:
                return False
            if not await self._busy(run):
                break
            await asyncio.sleep(self._poll)
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return False  # deleting the task stops it
        if keep(task):
            return True  # you turned its landing back on meanwhile
        await self._stop_quietly(run_id, reason, stamp=stamp, retried=retried)
        return False

    async def _busy(self, run: Run) -> bool:
        if run.status is RunStatus.WAITING:
            return False  # no agent runs
        if run.status is RunStatus.STARTING or run.session_id is None:
            return True
        try:
            return await self._sessions.state(run.session_id) in BUSY
        except SessionUnavailable:
            return True  # no telling: it gets its time, as a busy agent does

    async def _back_note(
        self, latest: Run, stage: str, previous: str, since: datetime | None
    ) -> str:
        """What a session resumed on entering `stage` from `previous` is told: the notes written and the files attached
        since `since`."""
        workflow = (await self._tasks.task(latest.task_id)).workflow
        notes, files = await self._since(latest.task_id, since)
        secrets = await self._secrets_since(latest, since)
        sent_back = _sent_back(workflow, previous, stage)
        again = await self._again(latest)
        return back_note(
            latest.task_id,
            workflow.label(stage),
            workflow.label(previous),
            sent_back,
            notes,
            again,
            files,
            secrets,
            columns_of(workflow),
        )

    async def _since(
        self, task_id: int, since: datetime | None
    ) -> tuple[list[NoteInfo], list[FileInfo]]:
        """The notes written and the files attached since `since` (all of them without it)."""
        notes = [
            n
            for n in await self._tasks.notes(task_id)
            if since is None or n.created_at >= since
        ]
        files = [
            f
            for f in await self._tasks.files(task_id)
            if since is None or f.added_at >= since
        ]
        return notes, files

    async def _secrets_of(self, project_id: int) -> list[SecretInfo]:
        return (
            await self._secrets.secrets(project_id) if self._secrets is not None else []
        )

    async def _secrets_since(
        self, run: Run, since: datetime | None
    ) -> list[SecretInfo]:
        """The secrets of its task's project added since `since` (all of them without it): none where it gets none."""
        task = await self._tasks.task(run.task_id)
        if not task.workflow.gives_secrets(run.column, task.stage):
            return []
        return [
            s
            for s in await self._secrets_of(task.project_id)
            if since is None or s.added_at >= since
        ]

    async def _round_branch(
        self, task: TaskInfo, branch: str | None = None
    ) -> tuple[str, str] | None:
        """The repository and the branch of the task's work: `branch`, else its build's, or its opened family's. None
        without one."""
        project = await self._projects.project(task.project_id)
        if project.forge is None:
            return None  # no repository to read it in
        if branch is None:
            sessions = await self._sessions_of(task)
            build = _build_of(sessions)
            opened = _opened(task, sessions)
            branch = (build.branch if build else None) or (
                opened.branch if opened else None
            )
        if branch is None:
            return None  # never built on a branch
        return project.forge.repository, branch

    async def _record_round_head(
        self, task: TaskInfo, previous: str, stage: str, entered: datetime | None
    ) -> None:
        """The head of the task's branch on the forge, read as the mover and recorded on the round its move from
        `previous` into `stage` at `entered` opened (never on a later round between the same columns, which a slow read
        could meet): what its builder and its next reviewers are told. Nothing when it can't be read (no repository,
        no branch yet, the forge refuses or does not answer in `ROUND_HEAD_SECONDS`): the round has no head, and its
        briefs name none."""
        if self._rounds is None or self._heads is None or entered is None:
            return
        try:
            where = await self._round_branch(task)
            if where is None:
                return
            head = await asyncio.wait_for(self._heads.head(*where), ROUND_HEAD_SECONDS)
            if head:
                await self._rounds.record_head(task.id, previous, stage, entered, head)
        except LookupError:
            return  # no task
        except Exception:  # the builder starts without it
            log.warning(
                "work: the head of task %s's branch was not read for its round",
                task.id,
                exc_info=True,
            )

    async def _round_head(
        self, task: TaskInfo, branch: str | None = None
    ) -> str | None:
        """The head of the task's latest round, while the task's branch (`branch`, else its build's) still holds it:
        None without a round or a head, and for a branch rebased or made again since (a new build after its work was
        discarded), whose diff since that head is not the round's."""
        if self._rounds is None or self._heads is None:
            return None
        try:
            head = await self._rounds.latest_head(task.id)
            if head is None:
                return None
            where = await self._round_branch(task, branch)
            if where is None:
                return None
            holds = await asyncio.wait_for(
                self._heads.holds(*where, head), ROUND_HEAD_SECONDS
            )
            return head if holds else None
        except Exception:  # a brief goes without it
            log.warning(
                "work: the head of task %s's latest round was not read",
                task.id,
                exc_info=True,
            )
            return None

    async def _again(self, latest: Run) -> str:
        """What a reviewer resumed on work that came back does: read the changes again, with the summary as it stands,
        and note this round's findings. A builder updates the summary to match its work. Nothing for the other agents,
        helpers included."""
        if latest.role not in (Role.BUILDS, Role.REVIEWS):
            return ""
        task = await self._tasks.task(latest.task_id)
        project = await self._projects.project(task.project_id)
        clone = latest.branch is not None and _clones(project)
        if latest.role is Role.BUILDS:
            head = await self._round_head(task, latest.branch)
            push = f"{PUSH_ASK} " if clone else ""
            return f"{push}{summary_again(task.summary)}{round_head(head)}"
        if (agent := task.workflow.agent(latest.agent)) is not None and agent.helps:
            return ""
        # A parent's final review: its subtasks' work, on its family branch until it has a build of its own, or before
        # family branches, on its base.
        on_family = latest.branch is not None and latest.branch == parent_family_branch(
            task
        )
        whole = on_family and _build_of(await self._sessions_of(task)) is None
        family = None
        if task.subtasks and (latest.branch is None or whole):
            # Where the whole job lands, with no branch chosen for it: the project's default.
            family = await self._family(task, project)
        findings = f"{NEW_FINDINGS} {ending_rule(Stay(task.workflow, latest.column, agent_id=latest.agent))}"
        since = since_round(await self._round_head(task, latest.branch))
        changes = Changes(
            latest.branch,
            latest.base,
            family=whole,
            remote=remote_for(latest.base, latest, task),
            clone=clone,
            cut_from=await self._cut_on_forge(task, project),
        )
        # Its clone is as it left it: the builder pushed since.
        first = f"{fetched} " if (fetched := changes.fetched()) else ""
        if family is not None:
            return f"{first}{final_again(family)}{since}{claimed(task.summary)}\n\n{findings}"
        return f"{first}Read its changes again: {lower_first(changes.how_to_see())}{since}{claimed(task.summary)}\n\n{findings}"

    async def _each(self, task_id: int, tells: Mapping[str, Tell]) -> None:
        """`_resume_or_start` for each agent, side by side, each told its own."""
        await asyncio.gather(
            *(
                self._resume_or_start(task_id, agent, tell)
                for agent, tell in tells.items()
            )
        )

    def _goes_on(
        self,
        latest: Run,
        agent: StageAgent,
        preset: AgentPreset,
        sessions: list[Run],
        task: TaskInfo,
    ) -> bool:
        """Whether the agent's last session is resumed rather than a new one started: it runs what the recipe resolves
        to (`preset`), and reads the task's latest build."""
        return same_agent(latest.preset, preset, self._profiles) and (
            agent.helps or _reads_the_latest_build(latest, sessions, task)
        )

    async def _resume_or_start(self, task_id: int, agent_id: str, tell: Tell) -> None:
        """Resumes the agent's latest session the work service started, if what it runs is still what its recipe
        resolves to, telling it `tell`; or starts a new one, also when its sandbox has no clone of the repository that
        the project names since (a session gets one only when it starts, and could push nothing). One that finds no free
        place waits. Nothing while the task is held, or while an agent you linked or a session of that agent is live."""
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return
        if task.held:
            return  # sent back too often, or its landing refused too often: it waits for you
        agent, column = task.workflow.agent(agent_id), task.workflow.column_of(agent_id)
        if agent is None or column is None:
            return  # its workflow no longer has it
        if task.starts_after and _builds_in(task.workflow, column.id):
            return  # it comes after a task that hasn't landed: its build column stays without agents until then
        recipe = await self._recipe(task, agent)
        async with self._task_lock(task_id):
            sessions = await self._sessions_of(task)
            if any(r.live and r.origin is Origin.LINKED for r in sessions):
                return  # an agent you linked by hand keeps the task
            if any(r.live and r.agent == agent_id for r in sessions):
                if (task_id, column.id) in self._leaving:
                    # Once the session of its last stay has stopped.
                    self._returned.setdefault((task_id, column.id), {})[agent_id] = tell
                return
            if agent.helps and (task_id, column.id) in self._leaving:
                # Its last stay may still be winding down: it starts afresh once that stay is wound up.
                self._returned.setdefault((task_id, column.id), {})[agent_id] = tell
                return
        latest = next(
            (
                r
                for r in sessions
                if r.agent == agent_id
                and r.origin is Origin.STARTED
                and not r.live
                and r.status is not RunStatus.FAILED
                and r.session_id
            ),
            None,
        )
        if latest is not None and _over_for_good(latest) is not None:
            latest = None  # its session never resumes: a new one starts
        no_clone = latest is not None and await self._lacks_its_clone(latest, task)
        if latest is not None and self._anothers(latest):
            latest = None  # only its person resumes it: a new one starts, for who moved the task
        if (
            latest is not None
            and not no_clone
            and self._goes_on(latest, agent, recipe.preset, sessions, task)
        ):
            try:
                resuming = await self._prepare_resume(
                    latest.id, tell, in_column=column.id
                )
            except _LeftColumn as moved_on:
                log.info("%s", moved_on)
                return
            except RunRefused as refusal:
                log.info(
                    "starting a new %s session for task %s: %s",
                    agent.label,
                    task_id,
                    refusal,
                )
            else:
                tried = await self._relaunch(resuming, resuming.wait.since)
                if tried is not Tried.FAILED:
                    return
        if no_clone and agent.role is Role.BUILDS:
            await self._say_built_anew(task_id)
        await self._start_or_record(task_id, agent, column.id, recipe)

    async def _lacks_its_clone(self, run: Run, task: TaskInfo) -> bool:
        """Whether the run's session works on a branch with no clone, and the project names a repository now."""
        if run.branch is None or run.cloned is not False:
            return False
        return _clones(await self._projects.project(task.project_id))

    async def _say_built_anew(self, task_id: int) -> None:
        """Said once, before the new build starts: its brief has the note. Advisory: the build starts without it."""
        try:
            if all(
                note.body != BUILT_ANEW for note in await self._tasks.notes(task_id)
            ):
                await self._tasks.add_note(task_id, BUILT_ANEW)
        except Exception:
            log.exception("could not note that #%s is built anew", task_id)

    async def _end_sessions(self, task_id: int, reason: str) -> None:
        """The task left the board, deleted or archived."""
        for run in await self._runs.of_task(task_id):
            if not run.live:
                continue
            if run.origin is Origin.LINKED:
                await self._forget(run)  # your own agent goes on, with no task
            elif (
                run.status is not RunStatus.STARTING or run.wait is not None
            ):  # a start in flight is stopped once it runs
                await self._stop_quietly(run.id, reason, StopKind.GONE)

    async def _why_gone(self, task_id: int) -> str:
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return "the task was deleted"
        return "the task was archived" if task.archived else "the task left the board"

    async def _record_link(self, task_id: int, session_id: str) -> None:
        """An agent session you linked by hand becomes a session of its task."""
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return
        known = await self._live_in(task_id, session_id)
        if known is not None:
            return  # the work service linked its own session
        # It works for the column the task is in, as its agent would: in a column without one (Ready), as the next one's.
        standing = task.workflow.standing_for(task.stage)
        run = Run(
            self._run_id(task_id),
            task_id,
            task.project_id,
            standing.role if standing else Role.BUILDS,
            AgentPreset("unknown"),
            RunStatus.RUNNING,
            self._clock(),
            task.stage,
            standing.id if standing else "",
            origin=Origin.LINKED,
            session_id=session_id,
        )
        await self._save(run)

    async def _forget_link(self, task_id: int, session_id: str) -> None:
        """Unlinking an agent you linked by hand detaches it: it was a wrong link, not history."""
        run = await self._live_in(task_id, session_id)
        if run is not None and run.origin is Origin.LINKED:
            await self._forget(run)

    async def _forget(self, run: Run) -> None:
        await self._runs.delete(run.id)
        self._changed()

    # Sessions that close for good (`domain.closing`)

    async def close_session(
        self, run_id: str, still: Callable[[], Awaitable[bool]]
    ) -> bool:
        """Closes the session of an ended run, and its sandbox with it: it never resumes. Whether nothing is left to
        close. `still`: asked under the task's lock, so that no resume of the run starts between the answer and the
        close. An agent still live ends first: False. Raises SessionFailed when the close did, with nothing recorded:
        it is asked again."""
        run = await self._get(run_id)
        async with self._task_lock(run.task_id):
            run = await self._get(run_id)
            if not run.closes:
                return True
            if run.live:
                return False
            if not await still():
                return True
            assert run.session_id is not None
            await self._sessions.close(run.session_id)
            await self._update(
                run_id,
                lambda r: dataclasses.replace(r, closed_at=self._clock(), kept=None),
            )
        self.away.pop(run.session_id, None)
        return True

    async def note_kept(self, run_id: str, kept: Kept | None) -> Run:
        """What the last look into the run's sandbox found."""
        return await self._update(run_id, lambda r: dataclasses.replace(r, kept=kept))

    async def name_person(self, run_id: str, person: str) -> Run:
        """Whom the session of a run runs for, when the run was stored before that was recorded."""
        return await self._update(
            run_id,
            lambda r: dataclasses.replace(r, person=person) if r.person is None else r,
        )

    async def person_left(self, run_id: str) -> Run:
        """The run's person has no role left in the workspace: it never starts or resumes again for them."""
        run = await self._get(run_id)
        async with self._task_lock(run.task_id):  # a resume that starts now is seen
            left = await self._update(
                run_id,
                lambda r: (
                    r
                    if r.left_at is not None
                    else dataclasses.replace(r, left_at=self._clock(), stripped=False)
                ),
            )
        if left.session_id is not None:
            self.away.pop(left.session_id, None)
        return left

    async def person_back(self, run_id: str) -> Run:
        """They have a role again: the run is theirs as it was, and its next resume gives its sandbox their keys."""
        return await self._update(
            run_id, lambda r: dataclasses.replace(r, left_at=None, stripped=False)
        )

    async def stop_for_good(self, run_id: str, reason: str) -> bool:
        """Stops the agent of a run whose person left, whatever it does. Whether it is not live any more."""
        try:
            await self._stop(run_id, reason)
        except RunNotFound:
            return True  # a first start that waited: it is gone
        except (RunRefused, SessionFailed) as refusal:
            log.info("did not stop %s yet (%s): %s", run_id, reason, refusal)
            run = await self._runs.get(run_id)
            return run is None or not run.live
        return True

    async def stripped(self, run_id: str) -> Run:
        """The run's sandbox holds no key, login or git token of its person any more."""
        return await self._update(
            run_id,
            lambda r: (
                dataclasses.replace(r, stripped=True) if r.left_at is not None else r
            ),
        )

    async def not_taken(self, run_id: str, why: str | None) -> Run:
        """Why a take-over of the run's work did not end; None: one starts, or ended. The page of the task hears it."""
        return await self._update(
            run_id, lambda r: dataclasses.replace(r, not_taken=why)
        )

    async def to_strip(self, run_id: str) -> Run:
        """The run's sandbox may hold a credential again: the next check of its person takes it away."""
        return await self._update(
            run_id, lambda r: dataclasses.replace(r, stripped=False)
        )

    async def work_saved(self, run_id: str, where: str) -> Run:
        """All that the run's sandbox held was saved elsewhere: a take-over."""
        return await self._update(
            run_id, lambda r: dataclasses.replace(r, saved=where, not_taken=None)
        )

    async def mark_real(self, task_id: int, entries: Sequence[str]) -> None:
        """Marks real the runs of these `stage_ops` entries (`<op>@<version>`) of the task: the board calls it before an
        entry leaves its card's `stage_ops`, so a reader still takes the run as real once its card no longer names it.
        Safe to repeat."""
        wanted = {stage_op_parts(entry) for entry in entries}
        for run in await self._runs.of_task(task_id):
            if not run.real and (run.op, run.task_version) in wanted:
                await self._update(run.id, lambda r: dataclasses.replace(r, real=True))

    # Following the agent sessions (the `RunEvents` port)

    async def session_changed(
        self, task_id: int, session_id: str, state: SessionState
    ) -> None:
        """What the `agent_session` service reports about a session of the task: a request opened (it waits for you), a
        turn started or ended (it runs), or the session ended (its run exited). A session that ended by itself and runs
        again goes on with its run (`_come_back`). The same report twice gives the same result. A run that starts or
        resumes takes its state from that call's answer, not from a report."""
        run = await self._live_in(task_id, session_id)
        if run is not None and (
            run.id in self._stopping
            or run.status in (RunStatus.STARTING, RunStatus.WAITING)
        ):
            return
        if not state.ended and (run is None or run.id in self._half_back):
            await self._come_back(task_id, session_id, state)
            return
        if run is None:
            return
        if state.ended:
            await self._exited(run, state)
            return
        await self._update(run.id, lambda r: _as_reported(r, session_id, state))

    async def report(self, task_id: int, session_id: str) -> None:
        """The session's state changed: reads it now and acts on it (`session_changed`). One read and change of a
        session at a time, so that a change is never made from a state older than the one the last change read."""
        lock, waiting = self._reading.get(session_id, (asyncio.Lock(), 0))
        self._reading[session_id] = (lock, waiting + 1)
        try:
            async with lock:
                state = await self._sessions.state(session_id)
                if state is not None:
                    await self.session_changed(task_id, session_id, state)
        finally:
            lock, waiting = self._reading[session_id]
            if waiting == 1:
                del self._reading[session_id]
            else:
                self._reading[session_id] = (lock, waiting - 1)

    async def follow_up(self, project_id: int) -> dict[str, int]:
        """Reads again the state of each live session of the project's tasks, and acts on it as on a report
        (`session_changed`): a report that never came is late, not lost. An automatic stop that could not be done
        (`stop_due`) is tried again in the background, if it is still due (`_retry_stop`). The live sessions, by id,
        with their task's id: all of them, also when the read or the change of one failed (logged; the next one tries
        again). It also puts right which sessions may come back (`away`), without a read of them."""
        live: dict[str, int] = {}
        known = set(self.away)
        tasks, grouped = await self._project_runs(project_id)
        self._put_right_away(project_id, known, tasks, grouped)
        for task_id, runs in grouped.items():
            for run in runs:
                if not run.live or run.session_id is None:
                    continue
                if run.status is RunStatus.WAITING:
                    continue  # its session runs no agent
                if run.status is RunStatus.STARTING:
                    live[run.session_id] = task_id
                    continue
                live[run.session_id] = task_id
                if run.stop_due is not None and run.id not in self._retrying:
                    self._retrying.add(run.id)
                    self._spawn(self._retry_stop(run, run.stop_due))
                try:
                    await self.report(task_id, run.session_id)
                except Exception:
                    log.exception("could not follow up the agent session of %s", run.id)
        return live

    async def _exited(self, run: Run, state: SessionState) -> None:
        """The session ended by itself. A session is `FAILED` only when its agent never started: its run failed, and says
        why. A resume that failed, or that found no login or key it may run on, leaves its session stopped: its run
        ended, says why, and can be resumed again."""
        assert run.session_id is not None
        failed = state is SessionState.FAILED
        why = await self._sessions.failure(run.session_id)
        reason = why.reason if why is not None else None
        not_resumed = not failed and why is not None and why.not_resumed

        def ended(r: Run) -> Run:
            if not r.live or r.session_id != run.session_id:
                return r
            if failed:
                return dataclasses.replace(
                    r,
                    status=RunStatus.FAILED,
                    ended_at=self._clock(),
                    error=reason or NOT_STARTED,
                    stop_due=None,
                )
            return dataclasses.replace(
                r,
                status=RunStatus.EXITED,
                ended_at=self._clock(),
                end_reason="its agent session ended",
                error=f"Couldn't resume it: {lower_first(reason or NOT_STARTED)}"
                if not_resumed
                else None,
            )

        self.place_free()
        status = (await self._update(run.id, ended)).status
        if status in (RunStatus.EXITED, RunStatus.FAILED):
            await self._unlink(run)
        if status is RunStatus.EXITED:
            self.away[run.session_id] = run.task_id

    # A session that comes back

    def _put_right_away(
        self,
        project_id: int,
        known: set[str],
        tasks: Mapping[int, TaskInfo],
        grouped: Mapping[int, list[Run]],
    ) -> None:
        """`away`, for one project, from a read of its runs: a session that ended meanwhile (not in `known`) stays. One
        whose agent could not start just now (a subtask to land, `_refused_now`) stays too: its next report then finds
        what changed since, and `_come_back` decides."""
        may = {
            run.session_id: task_id
            for task_id, runs in grouped.items()
            if (task := tasks.get(task_id)) is not None
            for run in runs
            if run.session_id
            and run.status is RunStatus.EXITED
            and _why_not_back(run, task, runs) is None
        }
        read = {run.session_id for runs in grouped.values() for run in runs}
        for session_id in known & read - may.keys():
            self.away.pop(session_id, None)
        self.away.update(may)

    async def _come_back(
        self, task_id: int, session_id: str, state: SessionState
    ) -> None:
        """Its person answered in a session that had ended by itself: its agent goes on, with its conversation, so its
        run is live again and its task has it again, for the stay it was started for. Not when that stay is over or
        another agent took its place (`_why_not_back`), nor when a start or a resume of it would be refused now
        (`_refused_now`): the session then goes on with no task. Its person prompted it, so a hold on the task does
        not matter here: the board keeps a held task where it is. Interrupted, by an error or a cancel, it is undone,
        or done by the next report or tool call, whichever comes first (`_half_back`)."""
        async with self._task_lock(task_id):
            try:
                task = await self._tasks.task(task_id)
            except LookupError:
                self.away.pop(session_id, None)
                return
            sessions = await self._sessions_of(task)
            run = next((r for r in sessions if r.session_id == session_id), None)
            if run is None or (run.live and run.id not in self._half_back):
                return
            ended = self._as_ended(run)
            if _why_not_back(ended, task, sessions) is not None:
                self.away.pop(session_id, None)
            if await self._why_not_now(ended, task, sessions) is not None:
                if run.live:
                    await self._end_again(ended)
                return
            self._linking.add(ended.id)
            self._half_back[ended.id] = ended
            try:
                back = await self._update(
                    ended.id,
                    lambda r: (
                        dataclasses.replace(
                            r,
                            status=RunStatus.NEEDS_YOU
                            if state is SessionState.WAITING
                            else RunStatus.RUNNING,
                            ended_at=None,
                            end_reason=None,
                            error=None,
                            reminded_at=None,
                            stop_due=None,
                        )
                        if r.status is RunStatus.EXITED
                        else _as_reported(r, session_id, state)
                    ),
                )
                if not back.live or not await self._link_back(back, ended):
                    await self._end_again(ended)
                    return
            except BaseException:  # a cancel too: the call's own limit
                self._spawn(self._undo_return(ended))
                raise
            finally:
                self._linking.discard(ended.id)
            self._half_back.pop(ended.id, None)
            self.away.pop(session_id, None)
        # Its person started it again with their message: the report that says so is the work service's.
        with self._acting_for(run.person, None):
            self._audited("resume_run", run, session=session_id)
        self._on_back(task_id, session_id)

    def _as_ended(self, run: Run) -> Run:
        """The run as it had ended, also while a return of it is half done. One that ended since has no such return."""
        if run.live:
            return self._half_back.get(run.id, run)
        self._half_back.pop(run.id, None)
        return run

    async def _link_back(self, run: Run, ended: Run) -> bool:
        """Links a run's session to its task again, for the stay it was asked for. False when it may not go on after
        all: the task changed while the run came back (what then stops the live runs may have missed this one), is off
        its board, or the session has another task by now."""
        assert run.session_id is not None
        try:
            await self._tasks.link_agent(
                run.task_id, run.session_id, run.column, _asked(run), run.agent
            )
            task = await self._tasks.task(run.task_id)
        except (LookupError, ValueError) as refused:
            log.info("could not link %s back to its task: %s", run.id, refused)
            return False
        return (
            await self._why_not_now(ended, task, await self._sessions_of(task)) is None
        )

    async def _end_again(self, ended: Run) -> None:
        """A run that does not come back after all: its task has no agent of it, and it is as it had ended."""
        await self._unlink(ended)
        try:
            await self._update(
                ended.id,
                lambda r: (
                    _back_to(r, ended)
                    if r.live and r.session_id == ended.session_id
                    else r
                ),
            )
        except RunNotFound:
            pass  # deleted with its task
        self._half_back.pop(ended.id, None)

    async def _undo_return(self, ended: Run) -> None:
        """A return of the run was interrupted: it ends again, unless a later report or call brought it back. When that
        fails too, the next report or call goes on with it."""
        async with self._task_lock(ended.task_id):
            if ended.id not in self._half_back:
                return
            try:
                await self._end_again(ended)
            except Exception:
                log.warning(
                    "the interrupted return of %s was not undone",
                    ended.id,
                    exc_info=True,
                )

    async def _why_not_now(
        self, ended: Run, task: TaskInfo, sessions: list[Run]
    ) -> str | None:
        """Why an agent whose run ended may not go on with its task now, in words for the agent; None when it may."""
        if (why := _why_not_back(ended, task, sessions)) is not None:
            return why
        if (refused := await self._refused_now(ended, task, sessions)) is not None:
            return f"You stopped, and you can't go on with #{task.id} now: {lower_first(refused)} Tell your person."
        return None

    async def _refused_now(
        self, ended: Run, task: TaskInfo, sessions: list[Run]
    ) -> str | None:
        """What a start or a resume of the run's agent would be refused for now, for what its task waits for or has: the
        same checks (`_checked_start`, `_check_resume`). None when it would not be."""
        agent = task.workflow.agent(ended.agent)
        try:
            _check_not_waiting(task, ended.column)
            if ended.role is Role.BUILDS:
                await self._check_build(task)
            if ended.role is Role.LANDS:
                await self._failed_landing(task, sessions)
            if agent is not None and agent.helps:
                project = await self._projects.project(task.project_id)
                await self._qa_again(ended, task, sessions, project)
        except RunRefused as refused:
            return str(refused)
        return None

    async def bring_back(self, session_id: str) -> None:
        """A live agent session asks for its task and has none: if its run may go on, it does now, also when no report
        of its return came. Raises SessionUnavailable when its state can't be read."""
        if (task_id := self.away.get(session_id)) is not None:
            await self.report(task_id, session_id)

    async def why_no_task(
        self, project_id: int, session_id: str
    ) -> tuple[int, str] | None:
        """Why a live agent session has no task any more: the task it worked on, and the reason in words for the agent.
        None for one that no run of the project knows, and for one whose run goes on (now, if it only just came back).
        Raises SessionUnavailable as `bring_back` does."""
        run = next(
            (
                r
                for r in await self._runs.of_project(project_id)
                if r.session_id == session_id and r.status is not RunStatus.STARTING
            ),
            None,
        )
        if run is None:
            return None
        try:
            task = await self._tasks.task(run.task_id)
        except LookupError:
            return None
        sessions = await self._sessions_of(task)
        if run.live and run.id not in self._half_back:
            return None
        if not any(r.id == run.id for r in sessions):
            return None
        ended = self._as_ended(run)
        if (why := await self._why_not_now(ended, task, sessions)) is not None:
            return task.id, why
        await self.report(task.id, session_id)
        return None

    # Starting up

    async def adopt(self) -> None:
        """Makes the board and the sessions agree after a restart, project by project. A run left STARTING by a stop of
        the process becomes FAILED (a start) or STOPPED (a resume, which keeps its conversation); one that waited for a
        place waits again, at its position, unless its start call was made. A run of a stage change
        that its task's card names is marked real; one its card doesn't name is deleted (at start nothing is in flight:
        one engine writes the runs of a board). The live sessions of a task
        archived or deleted before the stop had ended them end now, as they would have."""

        def interrupted(r: Run) -> Run:
            if r.status is not RunStatus.STARTING:
                return r
            if r.wait is not None and r.wait.end is not None:
                r = _back_to(r, r.wait.end)
            # A resume keeps its conversation; only a fresh start has no conversation to retry.
            if r.session_id:
                return dataclasses.replace(
                    r,
                    status=RunStatus.STOPPED,
                    # When it stopped: the notes since then are still news to it.
                    ended_at=r.ended_at or self._clock(),
                    end_reason="the work service restarted while it was resuming",
                    error="The work service restarted while it was resuming.",
                )
            return dataclasses.replace(
                r,
                status=RunStatus.FAILED,
                error="The work service restarted while it was starting.",
            )

        off_the_board: set[int] = set()
        waiting: list[tuple[Run, PlaceWait]] = []
        for project_id in await self._tasks.project_ids():
            tasks = {task.id: task for task in await self._tasks.tasks_in(project_id)}
            for run in await self._runs.live_of_project(project_id):
                task = tasks.get(run.task_id)
                if not run.real:
                    if task is not None and is_real_run(run, task.stage_ops):
                        run = await self._update(
                            run.id, lambda r: dataclasses.replace(r, real=True)
                        )
                    else:
                        # An orphan: its move never saved. At start nothing is in flight, whatever the card's version:
                        # one engine writes the runs of a board.
                        await self._runs.delete(run.id)
                        self._changed()
                        continue
                if run.wait is not None and not run.wait.calling:
                    if task is None:
                        off_the_board.add(run.task_id)
                    else:
                        waiting.append((run, run.wait))
                elif run.status is RunStatus.STARTING:
                    await self._update(run.id, interrupted)
                elif task is None:
                    off_the_board.add(run.task_id)
                elif run.session_id and run.session_id not in task.agents:
                    # It works on the stay it was asked for: it changes the task only if the task has stayed in that
                    # stage since.
                    asked = run.asked_at or run.started_at
                    try:
                        await self._tasks.link_agent(
                            run.task_id, run.session_id, run.column, asked, run.agent
                        )
                    except (LookupError, ValueError) as refused:
                        log.info(
                            "could not link %s back to task %s: %s",
                            run.id,
                            run.task_id,
                            refused,
                        )
            for task in tasks.values():
                for session_id in task.agents:
                    known = await self._live_in(task.id, session_id)
                    if known is None:
                        await self._record_link(task.id, session_id)
        for run, wait in sorted(waiting, key=lambda waits: waits[1].since):
            await self._wait(run, wait)
        for task_id in off_the_board:
            self._spawn(self._end_sessions(task_id, await self._why_gone(task_id)))

    # Where the result is

    async def _qa_again(
        self, ended: Run, task: TaskInfo, sessions: list[Run], project: ProjectInfo
    ) -> _QaPlace:
        """Where the task's result is, for a helper that goes on. Raises RunRefused when it is not where it checked it."""
        place = await self._qa_place(task, sessions, ended.column, project)
        if ended.branch != place.branch:
            raise RunRefused(
                f"This {task.workflow.label(ended.column)} session checked the result somewhere else: start a new one where it is now."
            )
        return place

    async def _qa_place(
        self, task: TaskInfo, sessions: list[Run], column: str, project: ProjectInfo
    ) -> _QaPlace:
        """Where the task's result is, for a helper of `column`: its latest build's branch, or, for a parent without a
        build of its own, its family branch; before family branches, the base its subtasks landed on. Raises
        RunRefused with why there is none."""
        clone = _clones(project)
        if task.stage != column:
            raise RunRefused(
                f"Move the task to {task.workflow.label(column)} first: its helper checks the result there."
            )
        if task.landed:
            raise RunRefused(
                "It has landed already: its work is on the branch it landed on."
            )
        build = _build_of(sessions)
        cut = await self._cut_on_forge(task, project)
        if build is None and (own := parent_family_branch(task)):
            # The whole job is on its family branch.
            if unlanded(await self._family(task)):
                raise RunRefused(
                    "Not every subtask has landed: the whole job isn't there to check yet."
                )
            opened = _opened(task, sessions)
            base = (opened.base if opened else None) or task.base
            remote = remote_for(base, opened, task)
            changes = Changes(
                own,
                base,
                family=True,
                remote=remote,
                clone=clone,
                cut_from=cut,
            )
            return _QaPlace(
                changes.how_to_see(),
                branch=own,
                base=base,
                base_remote=remote,
                fetched=changes.fetched(),
            )
        if build is None and task.subtasks:
            family = await self._family(task)
            if family is None or unlanded(family):
                raise RunRefused(
                    "Not every subtask has landed: the whole job isn't there to check yet."
                )
            return _QaPlace(qa_family_where(family), base=family.base, whole_job=True)
        if build is None or not build.branch:
            raise RunRefused(
                "Nothing to check: the work service never built this task, so it doesn't know where its result is."
            )
        landing = await self._landings.get(task.id) if self._landings else None
        if (
            landing is not None
            and landing.status is LandingStatus.DISCARDED
            and build.started_at <= landing.started_at
        ):
            raise RunRefused("Its work was discarded: there is nothing left to check.")
        remote = remote_for(build.base, build, task)
        changes = Changes(
            build.branch, build.base, remote=remote, clone=clone, cut_from=cut
        )
        return _QaPlace(
            changes.how_to_see(),
            branch=build.branch,
            base=build.base,
            base_remote=remote,
            fetched=changes.fetched(),
        )

    async def changes_place(self, task_id: int) -> ChangesPlace:
        """Where the task's changes are: on the branch and against the branches that its reviewers are told. Raises
        LookupError for an unknown task, NoChanges when there are none."""
        task = await self._tasks.task(task_id)
        project = await self._projects.project(task.project_id)
        sessions = await self._sessions_of(task)
        landing = await self._landings.get(task_id) if self._landings else None
        return changes_place(
            task,
            _build_of(sessions),
            _opened(task, sessions),
            landing,
            await self._cut_on_forge(task, project),
        )

    async def came_back_to_build(self, task_id: int, previous: str, stage: str) -> bool:
        """Whether a move of the task from the column `previous` into `stage` went back to a column that builds, as its
        workflow is now: the move asked about, whatever column the task is in by now."""
        workflow = (await self._tasks.task(task_id)).workflow
        return _sent_back(workflow, previous, stage) and any(
            a.role is Role.BUILDS for a in workflow.agents_in(stage)
        )

    async def _qa_resume(self, ended: Run, task: TaskInfo, project: ProjectInfo) -> str:
        """A helper resumes only where the task's result is now: a parent that got a build of its own since, or a
        build on another branch, gets a new one. What it is told: where the result is, and the notes written and the
        files attached since it stopped. Raises RunRefused."""
        place = await self._qa_again(
            ended, task, await self._sessions_of(task), project
        )
        notes, files = await self._since(task.id, ended.ended_at)
        secrets = await self._secrets_since(ended, ended.ended_at)
        here, flow = task.workflow.label(ended.column), columns_of(task.workflow)
        pull = pull_request_text(
            await self._pulls.get(task.id) if self._pulls else None
        )
        where = f"{place.fetched} {place.where}".lstrip()
        return qa_resume_note(task.id, here, where, notes, files, secrets, flow, pull)

    async def rebase(self, task_ids: Iterable[int], old: str, new: str) -> None:
        """The tasks' work lands on `new` instead of `old` now: their sessions cut from, or working from, `old` say
        `new`, so their briefs, reviews, landing and the next start read it."""
        for run in await self._runs.of_tasks(task_ids):
            if run.base == old:
                # The remote branch of the old base goes too: their work is compared with `new` as it is.
                await self._update(
                    run.id,
                    lambda r: (
                        dataclasses.replace(r, base=new, base_remote=None)
                        if r.base == old
                        else r
                    ),
                )

    # Families

    async def _family(
        self, task: TaskInfo, project: ProjectInfo | None = None
    ) -> Family | None:
        """`project`: the task's, for where the whole job lands with no branch chosen for it and whether its agents
        have clones, which only briefs read: whoever only asks what hasn't landed needs none."""
        if task.parent_id is None and not task.subtasks:
            return None
        return await family_of(
            task,
            self._tasks,
            self._runs,
            self._landings,
            project.default_branch if project else None,
            project is not None and _clones(project),
        )

    async def _cut_on_forge(
        self, task: TaskInfo, project: ProjectInfo
    ) -> tuple[str | None, ...]:
        """The branches of the project's repository the task's work was cut from, the first one it has."""
        parent: TaskInfo | None = None
        if task.parent_id is not None:
            with contextlib.suppress(LookupError):  # deleted meanwhile
                parent = await self._tasks.task(task.parent_id)
        return cut_from(task, parent, project.default_branch)

    async def _subtasks_waiting(self, task: TaskInfo) -> list:
        """The task's subtasks that haven't landed yet; none for a task with no subtasks."""
        return unlanded(await self._family(task)) if task.subtasks else []

    # Plumbing

    async def _sessions_of(self, task: TaskInfo) -> list[Run]:
        """The task's runs, newest first, by the rule for readers."""
        return [
            r
            for r in await self._runs.of_task(task.id)
            if is_real_run(r, task.stage_ops)
        ]

    async def _task_runs(self, task_id: int) -> list[Run]:
        """`_sessions_of` for a task read by its id; every run of a task that is gone."""
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return await self._runs.of_task(task_id)
        return await self._sessions_of(task)

    # The work a build moves on with

    async def work_to_push(
        self, task_id: int, session_id: str, stage: str | None
    ) -> WorkToPush | None:
        """What the forge must have before the agent of `session_id` moves its task on to `stage` (None: approves it),
        since the next agents and the landing read the branch there. None when nothing is to check: it is no build
        the work service started on a branch, it sends the task back or takes no edge of agents (the board says so),
        or the project has no repository."""
        if self._heads is None:
            return None
        task = await self._tasks.task(task_id)
        run = await self._live_in(task_id, session_id)
        if (
            run is None
            or run.origin is not Origin.STARTED
            or run.role is not Role.BUILDS
            or run.branch is None
            or run.column != task.stage
        ):
            return None
        if stage is not None and task.workflow.column(stage) is not None:
            edge = task.workflow.edge(task.stage, stage)
            if edge is None or edge.by is not By.AGENTS or task.workflow.backward(edge):
                return None
        project = await self._projects.project(task.project_id)
        if project.forge is None:
            return None
        return WorkToPush(
            task_id, project.forge.repository, run.branch, task.stage_since
        )

    async def check_pushed(
        self,
        work: WorkToPush,
        head: str | None,
        listed: Callable[[], bool] = lambda: True,
    ) -> None:
        """Refuses the move (RunRefused, saying what to do) when the forge lacks the branch, or the branch lacks
        `head`, the commit the agent's clone is on. What can't be read decides nothing: the move goes on, and a note
        of the work service says so to the next agents, once a stay. `head` None: the clone was not read. `listed`, asked
        in a worker thread when the forge's list lacks the branch: False when that list hides it from the caller, so
        its absence says nothing."""
        assert self._heads is not None
        repository, branch = work.repository, work.branch
        push = (
            f"Commit your work, push it (`git push -u origin HEAD:{branch}`; add `--force-with-lease` after a rebase), "
            "then move the task again."
        )
        try:
            async with asyncio.timeout(ROUND_HEAD_SECONDS):
                there = await self._heads.head(repository, branch)
                holds = (
                    there is not None
                    and head is not None
                    and await self._heads.holds(repository, branch, head)
                )
        except Exception:
            log.warning(
                "work: whether %s of %s is pushed was not read",
                branch,
                repository,
                exc_info=True,
            )
            await self._unchecked(work, "the forge could not be read")
            return
        if there is None:
            try:
                sees = await asyncio.to_thread(listed)
            except Exception:
                log.warning(
                    "work: the right to list %s was not read", branch, exc_info=True
                )
                await self._unchecked(work, "the right to list it could not be read")
                return
            if not sees:
                await self._unchecked(
                    work, "the session's owner may not list that branch on the forge"
                )
                return
        if there is None:
            raise RunRefused(
                f"{repository} has no branch {branch}: the next agents and the landing read your work there, not in "
                f"your checkout. {push}"
            )
        if head is None:
            await self._unchecked(work, "the agent's checkout could not be read")
        elif not holds:
            raise RunRefused(
                f"The branch {branch} of {repository} does not have {head[:SHORT]}, the commit your checkout is on: the "
                f"next agents and the landing read your work there, not in your checkout. {push}"
            )

    async def _unchecked(self, work: WorkToPush, why: str) -> None:
        body = (
            f"The work service could not check that the build pushed all its work to {work.branch}: {why}. "
            "If that branch lacks work the summary names, send the task back."
        )
        for note in await self._tasks.notes(work.task_id):
            if note.body == body and (
                work.since is None or note.created_at >= work.since
            ):
                return  # told already in this stay
        await self._tasks.add_note(work.task_id, body)

    async def may_be_starting(self, project_id: int, session_id: str) -> bool:
        """Whether the agent session may be one a run of the project is starting or resuming: its agent has its brief
        before the run knows its session and links it to the task (`_went_live`). A run that works on without its link
        (it was unlinked by hand, or the task has another agent) is not starting: nothing links it later."""
        return any(
            run.session_id in (None, session_id)
            and (run.status is RunStatus.STARTING or run.id in self._linking)
            for run in await self._runs.live_of_project(project_id)
        )

    async def _live_in(self, task_id: int, session_id: str) -> Run | None:
        """The task's live run of an agent session."""
        return next(
            (
                r
                for r in await self._runs.of_task(task_id)
                if r.live and r.session_id == session_id
            ),
            None,
        )

    async def _get(self, run_id: str) -> Run:
        if (run := await self._runs.get(run_id)) is None:
            raise RunNotFound(run_id)
        return run

    def _task_lock(self, task_id: int) -> asyncio.Lock:
        return self._task_locks.setdefault(task_id, asyncio.Lock())

    async def _update(self, run_id: str, change: Callable[[Run], Run]) -> Run:
        """Changes a session from its latest saved state, by CAS: a change saved in between is read, and `change` runs
        again on it."""
        for _ in range(UPDATE_ATTEMPTS):
            run = await self._get(run_id)
            changed = change(run)
            if run.wait is not None and changed.status not in (
                RunStatus.WAITING,
                RunStatus.STARTING,
            ):
                # It waits no more. A failed start says when: it was asked for long before.
                late = changed.status is RunStatus.FAILED and changed.ended_at is None
                changed = dataclasses.replace(
                    changed,
                    wait=None,
                    ended_at=self._clock() if late else changed.ended_at,
                )
            if changed == run:
                return run
            try:
                saved = await self._runs.save(changed)
            except RunChanged:
                continue
            self._changed()
            return saved
        raise RunChanged(
            f"The session {run_id} changed {UPDATE_ATTEMPTS} times while it was saved: try again."
        )

    async def _fail(
        self, run_id: str, error: str, asked: datetime | None = None
    ) -> None:
        """A start refused before its start call."""
        await self._update(
            run_id,
            lambda r: dataclasses.replace(
                r, status=RunStatus.FAILED, error=error, asked_at=asked or r.asked_at
            ),
        )

    def _run_id(self, task_id: int) -> str:
        """It names its task, so that the boards that show the task hear each change of the run."""
        return f"{task_id}:{self._new_id()}"

    def _audited(self, operation: str, run: Run, **ids: object) -> None:
        """Records what took place on the run, in the call context of who caused it. At once in a worker thread: a slow
        event store never holds the run up, and a cancel of the call never loses the record."""
        if self._audit is None:
            return
        ids = {"project": run.project_id, "task": run.task_id, "run": run.id, **ids}
        self._spawn(
            asyncio.get_running_loop().run_in_executor(
                None, contextvars.copy_context().run, self._audit, operation, ids
            )
        )

    def _spawn(self, work: Awaitable[object]) -> None:
        task = asyncio.ensure_future(work)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _save(self, run: Run) -> Run:
        saved = await self._runs.save(run)
        self._changed()
        return saved

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()


def _label_of(task: TaskInfo) -> str:
    """The title of the task's agent sessions: its number and its whole title (at most 200 characters)."""
    return f"#{task.id} {task.title}"


def _clones(project: ProjectInfo) -> bool:
    """Whether a session on a branch of the project's tasks gets a clone of its repository: none without one."""
    return project.forge is not None


def _context(family: Family | None, task: TaskInfo, building: bool = False) -> str:
    """What a subtask's or a parent's builder and reviewers are told about the rest of the family, and every task's agents
    about the tasks it is linked to."""
    links = links_context(task.linked, task.linked_before)
    if family is None:
        return links
    told = (
        subtask_context(family, task.id)
        if task.parent_id is not None
        else parent_context(family, building)
    )
    return f"{told}\n\n{links}" if links else told


def _left_behind(
    error: SessionFailed, spec: SessionStart
) -> tuple[str | None, str | None, str | None, str | None, str | None]:
    """What a failed build left in its sandbox, to record as the task's base, its family's and where its new branch
    was made from, then the remote branches the first two were cut from. A build that made the new branch, then failed
    before cutting anything from it, fixes its name all the same: renamed before the retry, the made branch would stay
    for good."""
    base, family_base = error.base, error.family_base
    base_remote = error.base_remote if base else None
    family_remote = error.family_base_remote if family_base else None
    if error.made_from and not (base or family_base):
        if spec.family:
            family_base = (
                spec.base
            )  # the family branch is cut from the new branch, where the whole job lands
        else:
            base = spec.base
    return base, family_base, error.made_from, base_remote, family_remote


def _asked(run: Run) -> datetime:
    """When the run was asked for: the stay of its task it works for."""
    return run.asked_at or run.started_at


def _same_stay(run: Run, task: TaskInfo) -> bool:
    """Whether the task is still in the stay the run was asked for: as the board checks an agent's changes."""
    return run.column == task.stage and (
        task.stage_since is None or _asked(run) >= task.stage_since
    )


def _over_for_good(run: Run) -> str | None:
    """Why a run's session never resumes (`domain.closing`), or None."""
    if run.closed_at is not None or run.saved is not None:
        return CLOSED
    if run.left_at is not None:
        return PERSON_LEFT
    return None


def _why_not_back(run: Run, task: TaskInfo, sessions: Sequence[Run]) -> str | None:
    """Why an agent whose run ended has no task any more, in words for the agent; None when it has: its session ended by
    itself, its task is still in the same stay on a workflow with this agent, and no other agent took its place.
    `sessions`: the task's."""
    start = "Tell your person: to go on, they start an agent on the task."
    label = task.workflow.label
    if over := _over_for_good(run):
        return f"{over} You no longer work on #{task.id}."
    if task.archived:
        return f"#{task.id} is archived: you no longer work on it."
    if task.landed:
        return f"#{task.id} landed: you no longer work on it."
    if run.column != task.stage:
        return (
            f"#{task.id} left {label(run.column)} while you were stopped, and it is in {label(task.stage)} now: you no "
            f"longer work on it. {start}"
        )
    if not _same_stay(run, task):
        return (
            f"#{task.id} left {label(run.column)} and came back while you were stopped: you no longer work on it. "
            f"{start}"
        )
    if run.agent and run.agent not in {
        agent.id for agent in task.workflow.agents_in(task.stage)
    }:
        return (
            f"#{task.id} follows {task.workflow.name or 'no workflow'} now, which has no {run.agent!r} agent in "
            f"{label(task.stage)}: you no longer work on it. {start}"
        )
    if run.status is not RunStatus.EXITED:
        return f"Your run on #{task.id} was stopped: you no longer work on it. {start}"
    if any(
        other.id != run.id
        and (
            # One linked by hand before this run worked beside it.
            (
                other.live
                and other.origin is Origin.LINKED
                and _asked(other) > _asked(run)
            )
            or (
                other.agent == run.agent
                and (other.live or (other.session_id and _asked(other) > _asked(run)))
            )
        )
        for other in sessions
    ):
        return (
            f"Another agent took your place on #{task.id} while you were stopped: you no longer work on it. Tell your "
            "person to go on with that one."
        )
    return None


def _end_of(ended: Run) -> RunEnd:
    return RunEnd(
        ended.status,
        ended.ended_at,
        ended.end_reason,
        ended.reminded_at,
        ended.error,
        ended.asked_at,
        ended.person,
    )


def _back_to(run: Run, ended: Run | RunEnd) -> Run:
    """The run as it was before a resume: ended as it had ended."""
    return dataclasses.replace(
        run,
        status=ended.status,
        ended_at=ended.ended_at,
        end_reason=ended.end_reason,
        reminded_at=ended.reminded_at,
        error=ended.error,
        asked_at=ended.asked_at,
        person=ended.person,
        stop_due=None,
        wait=None,
    )


def _family_work(task: TaskInfo, sessions: list[Run]) -> Run | None:
    """A parent's work to land when it has no build of its own: the latest session on its family branch, where its
    subtasks landed."""
    if (family := parent_family_branch(task)) is None:
        return None
    return next((r for r in sessions if r.branch == family), None)


def _build_of(sessions: list[Run]) -> Run | None:
    """The task's latest build session that worked on a branch: where its reviewers read the changes."""
    return build_to_land(sessions)


def _reads_the_latest_build(reviewer: Run, sessions: list[Run], task: TaskInfo) -> bool:
    """Whether a reviewer's session reads the branch of the task's latest build, so it may be resumed. A parent's final
    review read its subtasks on its base; once the parent has a build of its own, its reviewers start afresh on its
    branch. A parent with a family branch has its family branch from its final review on, where its builder works too.
    Other roles always may."""
    if reviewer.role is not Role.REVIEWS:
        return True
    build = _build_of(sessions)
    return reviewer.branch == (build.branch if build else parent_family_branch(task))


def _opened(task: TaskInfo, sessions: list[Run]) -> Run | None:
    """The latest session on a parent's family branch: its final reviewer opened it, and its builder and the reviewers
    after them work there."""
    family = parent_family_branch(task)
    return next((r for r in sessions if family and r.branch == family), None)


def _check_named(task: TaskInfo) -> None:
    """A new branch with no name would land on the branch it is cut from."""
    if not task.target:
        owner = task.parent_id if task.parent_id is not None else task.id
        raise RunRefused(
            f"#{owner}'s new branch has no name: name it in its Landing section, then start the build."
        )


def _on_family_branch(task: TaskInfo) -> bool:
    """A subtask that builds on its family branch: every one, but those of a family whose subtasks were cut from the
    parent's base before family branches, which keep landing there."""
    return task.parent_id is not None and (
        task.family_branch is not None or task.base is None
    )


def _lands(run: Run) -> bool:
    return run.role is Role.LANDS


def task_stamp(task: TaskInfo) -> str:
    """What the automatic stops of a column's stay read of a task: one that differs later is a task that changed
    since (moved, landing turned on or off, held, archived, another workflow)."""
    since = task.stage_since.isoformat() if task.stage_since else ""
    return "|".join(
        (
            task.stage,
            since,
            str(task.lands),
            task.held or "",
            str(task.archived),
            str(task.workflow.id),
        )
    )


def _column_stop_due(run: Run, due: StopDue, task: TaskInfo) -> bool:
    """A stop of a column's stay is due while the run is out of its task's column, or its agent out of that column's
    agents, or the task has not changed since the stop was asked (a task back in its column keeps its run)."""
    if task.archived or task.stage != run.column:
        return True
    if run.agent and run.agent not in {
        a.id for a in task.workflow.agents_in(task.stage)
    }:
        return True
    return task_stamp(task) == due.stamp


def _on_entry(workflow: Workflow, column: str) -> list[StageAgent]:
    """The agents that start when a task enters the column."""
    return [
        agent for agent in workflow.agents_in(column) if agent.start is Start.ON_ENTRY
    ]


def _check_not_waiting(task: TaskInfo, column: str) -> None:
    """Refuses an agent of a column where the task builds, started or resumed, while a starts-after link holds the task:
    its build starts by itself once the other task lands."""
    if task.starts_after and _builds_in(task.workflow, column):
        raise RunRefused(
            f"#{task.id} {lower_first(task.starts_after)}: its build starts by itself then. Remove the link to start it now."
        )


def _builds_in(workflow: Workflow, column: str) -> bool:
    """Whether the column is one where the task builds (a builder is among its agents): while a task's starts-after links
    hold it, no agent of that column starts."""
    return any(agent.role is Role.BUILDS for agent in workflow.agents_in(column))


def _waits_before(task: TaskInfo, column: str) -> bool:
    """Whether the task waits for you in a column without agents (Ready) from which an edge leads to `column`: starting
    one of that column's agents yourself moves it there."""
    workflow = task.workflow
    return (
        task.stage != column
        and workflow.column(task.stage) is not None
        and not workflow.agents_in(task.stage)
        and workflow.edge(task.stage, column) is not None
    )


def agent_name(agent: StageAgent) -> str:
    """How refusals name an agent, by its label: "Review agent", "QA helper"."""
    return (
        agent.label
        if agent.label.lower().endswith(("agent", "helper"))
        else f"{agent.label} agent"
    )


def _as_reported(run: Run, session_id: str, state: SessionState) -> Run:
    """A live session, updated from its state as the agent session service reports it."""
    if not run.live or run.session_id != session_id:
        return run
    if state is SessionState.WAITING and run.status is not RunStatus.STARTING:
        return dataclasses.replace(run, status=RunStatus.NEEDS_YOU)
    if run.status is RunStatus.NEEDS_YOU and state in (
        SessionState.RUNNING,
        SessionState.IDLE,
        SessionState.READY,
    ):
        return dataclasses.replace(
            run, status=RunStatus.RUNNING
        )  # its request was answered
    return run


def _sent_back(workflow: Workflow, previous: str, stage: str) -> bool:
    """Whether a task entering `stage` from `previous` went back, left on its workflow. One that came from a column its
    workflow lacks went nowhere back."""
    return workflow.column(previous) is not None and workflow.index(
        previous
    ) > workflow.index(stage)


def _check_not_held(task: TaskInfo) -> None:
    """Refuses a held task to whoever may not lift its hold (a coordinator): only the owner does."""
    if task.held:
        raise RunRefused(
            f"#{task.id} is held, a hold only the owner lifts: {task.held}"
        )


__all__ = ["RunService", "SessionStarted", "agent_name"]
