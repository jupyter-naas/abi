"""The ports of the coordinators, the waits and the Masters over the boards of every workspace of an organisation.

A board is one workspace's (`WorkspaceWork`), and its joining adapters (`BoardTaskAgents`, `BoardRequestTasks`,
`BoardProposalTasks`, `BoardQuietTasks`, `BoardTaskProgress`, `BoardWaitFacts`, `CatalogProjects`) read and act on
one board. One `Coordinators` serves one organisation: the adapters here give each call to the board of the task, the
project or the run session it names, in that organisation alone (a task of another organisation is no task here),
and read every board of the organisation for a call that spans them.

`Scope` is what they read of the host: the organisation's composed workspaces, the workspace of a task, of a project
and of a run session (the sessions of runs the host follows). Ids are platform-wide, so the board of an id is found
by its stored document.
"""

from __future__ import annotations

import asyncio
import functools
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.approvers import LAND, approve_right
from naas_abi_core.services.work.board.domain.models import (
    AfterKind,
    Task,
    TaskNotFound,
    Workflow,
)
from naas_abi_core.services.work.board.domain.workflow import (
    approvals,
    creates_past_a_gate,
    crosses_a_gate,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.board_proposal_tasks import (
    BoardProposalTasks,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.board_quiet_tasks import (
    BoardQuietTasks,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.board_request_tasks import (
    BoardRequestTasks,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.board_task_agents import (
    BoardTaskAgents,
    SessionRequests,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.board_task_progress import (
    BoardTaskProgress,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    NOT_THEIR_RIGHT,
    ActionRefused,
    CreatedTask,
    TaskView,
)
from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    Proposal,
    ProposalRefused,
)
from naas_abi_core.services.work.coordinators.domain.quiet_models import QuietTask
from naas_abi_core.services.work.coordinators.domain.request_models import (
    RequestTask,
    Step,
    StepKind,
    step_rights,
)
from naas_abi_core.services.work.coordinators.ports import ActionRights
from naas_abi_core.services.work.host.composition import WorkspaceWork
from naas_abi_core.services.work.host.landing_rules import (
    landable,
    landing_target,
    lands_on_entering,
)
from naas_abi_core.services.work.runs.adapters.secondary.sources import (
    CatalogProjects,
)
from naas_abi_core.services.work.runs.domain.models import (
    ProjectInfo,
    Run,
)
from naas_abi_core.services.work.runs.ports import Runs
from naas_abi_core.services.work.store.documents import one_view
from naas_abi_core.services.work.waits.adapters.secondary.board_wait_facts import (
    BoardWaitFacts,
)
from naas_abi_core.services.work.waits.domain.models import (
    AgentFact,
    Facts,
    ProjectPlace,
)

log = logging.getLogger(__name__)

NO_SESSION = "No agent session {session} of a task here."
NO_LANDING = "Tasks don't land here: the engine has no `source_control` service."
# A coordinator's own retry of a landing, or reopen of a pull request: its account never holds `work:LandTask`, whoever
# its person is (`iam/agent_accounts.NEVER_ACTIONS`), so a landing goes through a request and its approver.
LAND_BY_REQUEST = (
    "You may not {what} yourself (work:LandTask): a coordinator's account never lands, whoever its person is. Ask "
    "your person with a request that has a `land` step (`coordinator_ask`): the one who approves it lands the task, "
    "with their own right."
)


class Scope(Protocol):
    """What the organisation's adapters read of the host."""

    @property
    def organisation(self) -> str: ...

    async def workspaces(self) -> list[WorkspaceWork]:
        """The organisation's composed workspaces, by id."""
        ...

    def composed(self) -> list[str]:
        """The ids of the organisation's composed workspaces, from any thread."""
        ...

    async def of_task(self, task_id: int) -> WorkspaceWork | None:
        """The organisation's workspace whose board holds the task; None for no task, or one of another
        organisation."""
        ...

    async def of_project(self, project_id: int) -> WorkspaceWork | None:
        """The organisation's workspace of the project; None as `of_task`."""
        ...

    async def of_session(self, session_id: str) -> tuple[WorkspaceWork, int] | None:
        """The organisation's workspace and the task of a run's agent session the host follows; None else."""
        ...


@dataclass(frozen=True)
class AgentSessionsBinding:
    """What a board's coordinator adapters reach of the agent sessions: `runs`, the run sessions' `Runs` (a prompt is
    the caller's); `requests`, a session's open request and its answer (as the caller); `owners`, whose each session
    is (as the work service's account). None: not on this host (the coordinators act on no agent session)."""

    runs: Runs
    requests: SessionRequests | None = None
    owners: Callable[[set[str]], Awaitable[dict[str, str]]] | None = None
    owner: Callable[[str], Awaitable[str | None]] | None = None


async def _refuse_land(
    task_id: int, *, expect: str, unchanged_since: datetime | None
) -> object:
    raise ActionRefused(NO_LANDING)


def _land(work: WorkspaceWork) -> Any:
    """How an approved request lands a task: the workspace's landing service, in the approver's call (each forge call
    is theirs, as the work service's `Acting` makes it); refused without one (no `source_control`)."""
    return work.landing.land if work.landing is not None else _refuse_land


def _landable(work: WorkspaceWork) -> Callable[[Any], Awaitable[bool]]:
    """Whether a task would land on entering the column that lands, as its person's own move reads it."""

    async def check(task: Any) -> bool:
        return await landable(work, task) is not None

    return check


def _may_merge(
    work: WorkspaceWork, merge_rights: Callable[[str | None, int | None], str | None]
) -> Callable[[int, str | None], Awaitable[None]]:
    """Refuses a request's step that lands the task (a `land` step: `column` None; or a move into the column that
    lands it) when its approver, in whose call it runs, may not merge into the task's repository: before the step
    changes anything, as the person's own move and Land refuse up front (`WorkService._require_merge`)."""

    async def check(task_id: int, column: str | None) -> None:
        if work.landing is None:
            return
        try:
            task = await work.board.task(task_id)
        except TaskNotFound:
            return  # the step says so
        if column is None:
            lands: tuple[str | None, int | None] | None = await landing_target(
                work, task
            )
        else:
            workflow = await work.board.workflow_of(task)
            found = next(
                (
                    c.id
                    for c in workflow.columns
                    if c.id == column or c.label.lower() == column.strip().lower()
                ),
                column,
            )
            lands = await lands_on_entering(work, task, workflow, found)
        if lands is None or lands[0] is None:
            return
        # IAM reads who asks from the call's context: the worker thread runs in a copy of it.
        why = await asyncio.to_thread(merge_rights, *lands)
        if why is not None:
            raise ActionRefused(why)

    return check


Audit = Callable[[str, dict[str, Any]], None]


async def _audited(audit: Audit | None, operation: str, ids: dict[str, Any]) -> None:
    """The audit event of a write done (`WorkService._audit`): in a worker thread, with the call's context, never on
    the loop. A cancel of the call never loses the event of its write: `to_thread` gives it to a worker before its
    first wait, and a cancel does not stop a worker that has started."""
    if audit is not None:
        await asyncio.to_thread(audit, operation, ids)


def _joined(work: WorkspaceWork, name: str, make: Callable[[], Any]) -> Any:
    """One adapter of each kind per workspace composition: made at its first use."""
    if name not in work.joined:
        work.joined[name] = make()
    return work.joined[name]


def task_agents(work: WorkspaceWork, sessions: AgentSessionsBinding) -> BoardTaskAgents:
    async def landing(task_id: int) -> Any:
        return None if work.landings is None else await work.landings.get(task_id)

    return _joined(
        work,
        "task_agents",
        lambda: BoardTaskAgents(
            work.board,
            work.workflows.workflow,
            work.runs.sessions,
            landing,
            work.runs,
            sessions.runs,
            requests=sessions.requests,
            # The person's Retry and the task's pull request: checked for `work:LandTask` on the person's own right
            # (`CheckedTaskAgents`); refused without a landing service.
            landings=work.landing,
            pulls=work.pulls,
            order=work.order,
            session_owners=sessions.owners,
        ),
    )


class OrganisationTaskAgents:
    """`coordinators.TaskAgents` over the organisation's boards."""

    def __init__(self, scope: Scope, sessions: AgentSessionsBinding) -> None:
        self._scope = scope
        self._sessions = sessions

    async def _of_task(self, task_id: int) -> BoardTaskAgents:
        work = await self._scope.of_task(task_id)
        if work is None:
            raise ActionRefused(f"No task #{task_id}.")
        return task_agents(work, self._sessions)

    async def _of_session(self, session_id: str) -> BoardTaskAgents:
        found = await self._scope.of_session(session_id)
        if found is None:
            raise ActionRefused(NO_SESSION.format(session=session_id))
        return task_agents(found[0], self._sessions)

    async def task(self, task_id: int) -> TaskView | None:
        work = await self._scope.of_task(task_id)
        if work is None:
            return None
        return await task_agents(work, self._sessions).task(task_id)

    async def session(self, session_id: str, events: int) -> str:
        return await (await self._of_session(session_id)).session(session_id, events)

    async def answer(self, session_id: str, request_id: str, answer: str) -> None:
        await (await self._of_session(session_id)).answer(
            session_id, request_id, answer
        )

    async def tell(self, session_id: str, text: str) -> bool:
        return await (await self._of_session(session_id)).tell(session_id, text)

    async def remind(self, task_id: int, run_id: str) -> None:
        await (await self._of_task(task_id)).remind(task_id, run_id)

    async def restart(self, task_id: int, agent: str) -> None:
        await (await self._of_task(task_id)).restart(task_id, agent)

    async def resume(self, task_id: int, run_id: str) -> None:
        # The board from the task: the host follows live sessions alone, and forgets an ended one at the next sweep.
        await (await self._of_task(task_id)).resume(task_id, run_id)

    async def note(self, task_id: int, author: str, body: str) -> None:
        await (await self._of_task(task_id)).note(task_id, author, body)

    async def subtask(
        self,
        parent_id: int,
        title: str,
        description: str,
        after: tuple[int, ...],
        who: str,
    ) -> int:
        return await (await self._of_task(parent_id)).subtask(
            parent_id, title, description, after, who
        )

    async def move(self, task_id: int, column: str, expect: str, who: str) -> None:
        await (await self._of_task(task_id)).move(task_id, column, expect, who)

    async def new_task(
        self,
        project_id: int,
        title: str,
        description: str,
        column: str | None,
        who: str,
        idempotency_key: str | None = None,
        owner: str | None = None,
    ) -> CreatedTask:
        work = await self._scope.of_project(project_id)
        if work is None:
            raise ActionRefused(f"No project {project_id}.")
        return await task_agents(work, self._sessions).new_task(
            project_id, title, description, column, who, idempotency_key, owner
        )

    async def made_with(self, idempotency_key: str) -> tuple[int, CreatedTask] | None:
        for work in await self._scope.workspaces():
            found = await task_agents(work, self._sessions).made_with(idempotency_key)
            if found is not None:
                return found
        return None

    async def retry_landing(self, task_id: int) -> None:
        await (await self._of_task(task_id)).retry_landing(task_id)

    async def reopen_pull(self, task_id: int) -> int:
        return await (await self._of_task(task_id)).reopen_pull(task_id)

    async def link(self, task_id: int, other_id: int, lands: bool, who: str) -> bool:
        return await (await self._of_task(task_id)).link(task_id, other_id, lands, who)

    async def unlink(self, task_id: int, other_id: int, who: str) -> bool:
        return await (await self._of_task(task_id)).unlink(task_id, other_id, who)


class CheckedTaskAgents(OrganisationTaskAgents):
    """The task agents of a coordinator's ops: each write its op makes on a task (a move, a create, a subtask, a run
    start, a resume or a reminder, a note, a link, a landing or a pull request opened again) is first checked as its
    person's own action would be
    (`ActionRights`, in the call's context: the agent's account for its person). A refusal says which right; a task
    that is not found is left to the op, which says so."""

    def __init__(
        self,
        scope: Scope,
        sessions: AgentSessionsBinding,
        rights: ActionRights,
        *,
        audit: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        """`audit(operation, ids)`: the audit event of each write once done (`coordinator_<write>`). Not of a start or a
        resume: the run service records those once the agent runs (`RunService._audited`)."""
        super().__init__(scope, sessions)
        self._rights = rights
        self._audit_event = audit

    async def _audit(self, write: str, **ids: Any) -> None:
        """The audit event of a write done: its ids, never its text."""
        await _audited(self._audit_event, f"coordinator_{write}", ids)

    async def _check(
        self,
        action: str,
        what: str,
        *,
        task_id: int | None = None,
        project_id: int | None = None,
        new: bool = False,
    ) -> None:
        """`new`: a task made in the task's project (a subtask), checked on that project's new task (`work:task/-`),
        as a person's own create is."""
        if project_id is None and task_id is not None:
            work = await self._scope.of_task(task_id)
            if work is None:
                return
            try:
                project_id = (await work.board.task(task_id)).project_id
            except TaskNotFound:
                return
        if project_id is None:
            return
        if not await self._rights.may(action, project_id, None if new else task_id):
            raise ActionRefused(NOT_THEIR_RIGHT.format(what=what, action=action))

    async def remind(self, task_id: int, run_id: str) -> None:
        await self._check("StartRun", f"remind an agent of #{task_id}", task_id=task_id)
        await super().remind(task_id, run_id)
        await self._audit("remind", task=task_id, run=run_id)

    async def restart(self, task_id: int, agent: str) -> None:
        await self._check("StartRun", f"start an agent on #{task_id}", task_id=task_id)
        await super().restart(task_id, agent)

    async def resume(self, task_id: int, run_id: str) -> None:
        await self._check("StartRun", f"resume an agent of #{task_id}", task_id=task_id)
        await super().resume(task_id, run_id)

    async def note(self, task_id: int, author: str, body: str) -> None:
        await self._check("AddNote", f"add a note to #{task_id}", task_id=task_id)
        await super().note(task_id, author, body)
        await self._audit("note", task=task_id)

    async def subtask(
        self,
        parent_id: int,
        title: str,
        description: str,
        after: tuple[int, ...],
        who: str,
    ) -> int:
        await self._check(
            "CreateTask", f"make a subtask of #{parent_id}", task_id=parent_id, new=True
        )
        made = await super().subtask(parent_id, title, description, after, who)
        await self._audit("subtask", task=made, other=parent_id)
        return made

    async def move(self, task_id: int, column: str, expect: str, who: str) -> None:
        await self._check("MoveTask", f"move #{task_id}", task_id=task_id)
        await super().move(task_id, column, expect, who)
        await self._audit("move", task=task_id, source=expect, target=column)

    async def retry_landing(self, task_id: int) -> None:
        await self._check_land(f"land #{task_id}", task_id)
        await super().retry_landing(task_id)
        await self._audit("retry_landing", task=task_id)

    async def reopen_pull(self, task_id: int) -> int:
        await self._check_land(f"open a pull request again for #{task_id}", task_id)
        number = await super().reopen_pull(task_id)
        await self._audit("reopen_pull", task=task_id)
        return number

    async def _check_land(self, what: str, task_id: int) -> None:
        """`LandTask`, as its person's own Retry or reopen: the coordinator's account never holds it, so with IAM this
        refuses, and says to ask a request with a `land` step."""
        try:
            await self._check("LandTask", what, task_id=task_id)
        except ActionRefused:
            raise ActionRefused(LAND_BY_REQUEST.format(what=what)) from None

    async def new_task(
        self,
        project_id: int,
        title: str,
        description: str,
        column: str | None,
        who: str,
        idempotency_key: str | None = None,
        owner: str | None = None,
    ) -> CreatedTask:
        await self._check(
            "CreateTask", "make a task in the project", project_id=project_id
        )
        created = await super().new_task(
            project_id, title, description, column, who, idempotency_key, owner
        )
        await self._audit("new_task", project=project_id, task=created.task_id)
        return created

    async def link(self, task_id: int, other_id: int, lands: bool, who: str) -> bool:
        await self._check("LinkTasks", f"link #{task_id}", task_id=task_id)
        # As the person's own link (`WorkService.link_tasks`): they read the other task too.
        await self._check("GetTask", f"read #{other_id}", task_id=other_id)
        linked = await super().link(task_id, other_id, lands, who)
        if linked:  # False: the link was already there, nothing changed
            await self._audit(
                "link",
                task=task_id,
                other=other_id,
                kind=AfterKind.LANDS.value if lands else AfterKind.STARTS.value,
            )
        return linked

    async def unlink(self, task_id: int, other_id: int, who: str) -> bool:
        await self._check("LinkTasks", f"unlink #{task_id}", task_id=task_id)
        unlinked = await super().unlink(task_id, other_id, who)
        if unlinked:  # False: there was no link, nothing changed
            await self._audit("unlink", task=task_id, other=other_id)
        return unlinked


class OrganisationRequestTasks:
    """`coordinators.RequestTasks` over the organisation's boards. A land is refused without a landing service.
    `merge_rights(repository, number)`: why the caller may not merge into that repository, None when they may (None:
    no check, no IAM here); asked in the approver's call before a step that lands."""

    def __init__(
        self,
        scope: Scope,
        merge_rights: Callable[[str | None, int | None], str | None] | None = None,
        *,
        audit: Audit | None = None,
    ) -> None:
        """`audit(operation, ids)`: the audit event of each step once done (`request_<step>`), in its approver's call."""
        self._scope = scope
        self._merge_rights = merge_rights
        self._audit = audit

    async def _of(self, task_id: int) -> BoardRequestTasks:
        work = await self._scope.of_task(task_id)
        if work is None:
            raise ActionRefused(f"No task #{task_id}.")
        merge_rights = self._merge_rights
        return _joined(
            work,
            "request_tasks",
            lambda: BoardRequestTasks(
                work.board,
                _land(work),
                _landable(work),
                _may_merge(work, merge_rights) if merge_rights is not None else None,
            ),
        )

    async def task(self, task_id: int) -> RequestTask | None:
        work = await self._scope.of_task(task_id)
        if work is None:
            return None
        return await (await self._of(task_id)).task(task_id)

    async def land(
        self,
        task_id: int,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        await (await self._of(task_id)).land(task_id, expect, unchanged_since, by)
        await _audited(self._audit, "request_land", {"task": task_id})

    async def move(
        self,
        task_id: int,
        column: str,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        tasks = await self._of(task_id)
        # Read before the move, which only takes place from `expect`.
        before = await tasks.task(task_id)
        await tasks.move(task_id, column, expect, unchanged_since, by)
        await _audited(
            self._audit,
            "request_move",
            {
                "task": task_id,
                "source": expect,
                "target": column,
                "approves": approve_right(column)
                in step_rights(Step(StepKind.MOVE, column), expect, before),
            },
        )

    async def lift_hold(
        self,
        task_id: int,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        await (await self._of(task_id)).lift_hold(task_id, expect, unchanged_since, by)
        await _audited(self._audit, "request_lift_hold", {"task": task_id})

    async def choose_landing(
        self,
        task_id: int,
        lands: bool,
        expect: str,
        unchanged_since: datetime | None,
        by: Actor | None = None,
    ) -> None:
        await (await self._of(task_id)).choose_landing(
            task_id, lands, expect, unchanged_since, by
        )
        await _audited(self._audit, "request_choose_landing", {"task": task_id})

    async def note(self, task_id: int, body: str) -> None:
        await (await self._of(task_id)).note(task_id, body)


class OrganisationStageGates:
    """`master.StageGates` over the organisation's boards: the board's own rule of a move that approves a stage
    (`workflow.crosses_a_gate`), on the task's own workflow, where it is now."""

    def __init__(self, scope: Scope) -> None:
        self._scope = scope

    async def gate(
        self, task_id: int, *, stage: str | None = None, agent: str | None = None
    ) -> str | None:
        found = await self._task(task_id)
        if found is None:
            return None
        work, task, workflow = found
        target = stage if stage is not None else _column_of(workflow, agent)
        if target is None:
            return None
        lands = await lands_on_entering(work, task, workflow, target) is not None
        crosses = crosses_a_gate(workflow, task.stage, target, lands=lands)
        return target if crosses else None

    async def approval(self, task_id: int, stage: str | None = None) -> str | None:
        found = await self._task(task_id)
        if found is None:
            return None
        _, task, workflow = found
        targets = approvals(workflow, task.stage, stage)
        return targets[0] if len(targets) == 1 else None

    async def lands(
        self, task_id: int, *, stage: str | None = None, agent: str | None = None
    ) -> str | None:
        found = await self._task(task_id)
        if found is None:
            return None
        work, task, workflow = found
        target = stage if stage is not None else _column_of(workflow, agent)
        if target is None:
            return None
        place = await lands_on_entering(work, task, workflow, target)
        return target if place is not None else None

    async def landing_steps(self, task_id: int) -> tuple[str, ...]:
        """`needs_you.LandingGates`: read once, on the task's own workflow, where it is now."""
        found = await self._task(task_id)
        if found is None:
            return ()
        work, task, workflow = found
        target = workflow.landing
        if target is None or not approvals(workflow, task.stage, target):
            return ()
        if await lands_on_entering(work, task, workflow, target) is not None:
            return (f"move:{target}", LAND)
        if crosses_a_gate(workflow, task.stage, target):
            return (f"move:{target}", approve_right(target))
        return ()

    async def _task(self, task_id: int) -> tuple[WorkspaceWork, Task, Workflow] | None:
        work = await self._scope.of_task(task_id)
        if work is None:
            return None
        try:
            task = await work.board.task(task_id)
        except TaskNotFound:
            return None
        return work, task, await work.board.workflow_of(task)

    async def create_gate(
        self, project_id: int, stage: str, workflow_id: int | None = None
    ) -> str | None:
        work = await self._scope.of_project(project_id)
        if work is None:
            return None
        # The workflow a new task follows, as the create reads it (`WorkService.create_task`): the one named, else the
        # project's.
        workflow = await work.board.new_workflow(project_id, workflow_id)
        return stage if creates_past_a_gate(workflow, stage) else None


def _column_of(workflow: Workflow, agent: str | None) -> str | None:
    """The column of the workflow's agent of that id, which a start of it moves the task to."""
    return next(
        (c.id for c in workflow.columns if any(a.id == agent for a in c.agents)), None
    )


class OrganisationProposalTasks:
    """`coordinators.ProposalTasks` over the organisation's boards. `audit(operation, ids)`: the audit event of each
    write a settled proposal makes, once done (`proposal_file`, `proposal_subtask`, `proposal_note`): ids, never a
    title, a description or a note's text."""

    def __init__(self, scope: Scope, *, audit: Audit | None = None) -> None:
        self._scope = scope
        self._audit = audit

    def _board(self, work: WorkspaceWork) -> BoardProposalTasks:
        return _joined(
            work,
            "proposal_tasks",
            lambda: BoardProposalTasks(work.board, self._scope.organisation),
        )

    async def _of_task(self, task_id: int) -> BoardProposalTasks | None:
        work = await self._scope.of_task(task_id)
        return None if work is None else self._board(work)

    async def _of_project(self, project_id: int) -> BoardProposalTasks:
        work = await self._scope.of_project(project_id)
        if work is None:
            raise ProposalRefused(f"No project {project_id}.")
        return self._board(work)

    async def project_of(self, task_id: int) -> int | None:
        board = await self._of_task(task_id)
        return None if board is None else await board.project_of(task_id)

    async def owner_of(self, task_id: int) -> str | None:
        board = await self._of_task(task_id)
        return None if board is None else await board.owner_of(task_id)

    async def file(self, proposal: Proposal, author: str, note: str) -> tuple[int, str]:
        task_id, column = await (await self._of_project(proposal.project_id)).file(
            proposal, author, note
        )
        await _audited(
            self._audit,
            "proposal_file",
            _proposal_ids(proposal, project=proposal.project_id, task=task_id),
        )
        return task_id, column

    async def subtask(self, proposal: Proposal, parent_id: int, note: str) -> int:
        added = await (await self._of_project(proposal.project_id)).subtask(
            proposal, parent_id, note
        )
        await _audited(
            self._audit,
            "proposal_subtask",
            _proposal_ids(
                proposal, project=proposal.project_id, task=added, other=parent_id
            ),
        )
        return added

    async def note(self, task_id: int, author: str, body: str) -> None:
        board = await self._of_task(task_id)
        if board is None:
            raise ProposalRefused(f"#{task_id} is gone or archived.")
        await board.note(task_id, author, body)
        await _audited(self._audit, "proposal_note", {"task": task_id})


def _proposal_ids(proposal: Proposal, **ids: Any) -> dict[str, Any]:
    """A settled proposal's write: its ids, the proposal's, and the person whose agent proposed it."""
    return {**ids, "proposal": proposal.id, "person": proposal.person or None}


class OrganisationQuietTasks:
    """`coordinators.QuietTasks` over the organisation's boards: each project asked of its workspace's."""

    def __init__(self, scope: Scope) -> None:
        self._scope = scope

    async def tasks(self, project_ids: Iterable[int]) -> dict[int, list[QuietTask]]:
        by_work: dict[int, tuple[WorkspaceWork, list[int]]] = {}
        for project_id in project_ids:
            work = await self._scope.of_project(project_id)
            if work is not None:
                by_work.setdefault(id(work), (work, []))[1].append(project_id)
        found: dict[int, list[QuietTask]] = {}
        for work, ids in by_work.values():
            board = _joined(
                work,
                "quiet_tasks",
                functools.partial(
                    BoardQuietTasks, work.board, work.order.starts_waiting
                ),
            )
            found.update(await board.tasks(ids))
        return found


class OrganisationTaskProgress:
    """`coordinators.TaskProgress` over the organisation's boards."""

    def __init__(self, scope: Scope) -> None:
        self._scope = scope

    async def columns_left(self, task_ids: Iterable[int]) -> dict[int, int]:
        by_work: dict[int, tuple[WorkspaceWork, list[int]]] = {}
        for task_id in task_ids:
            work = await self._scope.of_task(task_id)
            if work is not None:
                by_work.setdefault(id(work), (work, []))[1].append(task_id)
        found: dict[int, int] = {}
        for work, ids in by_work.values():
            board = _joined(
                work, "progress", functools.partial(BoardTaskProgress, work.board)
            )
            found.update(await board.columns_left(ids))
        return found


class OrganisationProjects:
    """`runs.ProjectSource` over the organisation's workspaces: the Masters' projects. LookupError for a project of
    none of them."""

    def __init__(self, scope: Scope) -> None:
        self._scope = scope

    async def project(self, project_id: int) -> ProjectInfo:
        work = await self._scope.of_project(project_id)
        if work is None:
            raise LookupError(project_id)
        source = _joined(
            work, "projects", lambda: CatalogProjects(work.projects, work.workspace)
        )
        info: ProjectInfo = await source.project(project_id)
        return info


# The waits: the facts of every composed workspace.


def wait_facts(work: WorkspaceWork) -> BoardWaitFacts:
    """The facts of one workspace's board, its runs, landings, workflows and projects; no agent session (the host
    gives every live one once)."""

    async def sessions() -> Mapping[int, list[Run]]:
        found: dict[int, list[Run]] = {}
        for project_id in await work.board.project_ids():
            found.update(await work.runs.project_sessions(project_id))
        return found

    async def landings() -> list[Any]:
        found: list[Any] = []
        if work.landings is None:
            return found
        for project_id in await work.board.project_ids():
            found.extend(await work.landings.of_project(project_id))
        return found

    async def none() -> Iterable[AgentFact]:
        return ()

    return _joined(
        work,
        "wait_facts",
        lambda: BoardWaitFacts(
            work.board,
            sessions,
            landings,
            work.workflows.workflows,
            work.projects.projects,
            none,
            work.order.after_holds,
        ),
    )


class HostWaitFacts:
    """`waits.WaitFacts` of the platform: the facts of every composed workspace, and the live agent sessions
    (`agents`) once. A workspace whose facts fail to read gives its last ones read (none before its first read): one
    workspace never stops the waits of the others, nor closes its own open waits."""

    def __init__(
        self,
        workspaces: Callable[[], list[WorkspaceWork]],
        agents: Callable[[], Awaitable[Iterable[AgentFact]]],
    ) -> None:
        self._workspaces = workspaces
        self._agents = agents
        self._last: dict[str, Facts] = {}

    async def facts(self) -> Facts:
        tasks: list[Any] = []
        sessions: dict[int, Any] = {}
        landings: dict[int, Any] = {}
        projects: list[Any] = []
        composed = self._workspaces()
        for work in composed:
            try:
                with one_view():
                    facts = await wait_facts(work).facts()
                self._last[work.workspace] = facts
            except Exception:
                log.exception(
                    "work: the waits of workspace %s were not read: its last ones count",
                    work.workspace,
                )
                if (last := self._last.get(work.workspace)) is None:
                    continue
                facts = last
            tasks.extend(facts.tasks)
            sessions.update(facts.sessions)
            landings.update(facts.landings)
            projects.extend(facts.projects)
        for gone in set(self._last) - {work.workspace for work in composed}:
            del self._last[gone]
        return Facts(
            tuple(await self._agents()),
            tuple(tasks),
            sessions,
            landings,
            tuple(projects),
        )


class HostProjectPlaces:
    """`waits.ProjectPlaces`: every composed workspace's projects, named. The caller filters what its viewer sees."""

    def __init__(
        self,
        workspaces: Callable[[], list[WorkspaceWork]],
        workspace_name: Callable[[str], str] = lambda workspace: workspace,
    ) -> None:
        self._workspaces = workspaces
        self._workspace_name = workspace_name

    async def projects(self) -> list[ProjectPlace]:
        places: list[ProjectPlace] = []
        for work in self._workspaces():
            name = self._workspace_name(work.workspace)
            for project in await work.projects.projects():
                places.append(
                    ProjectPlace(project.id, project.name, work.workspace, name)
                )
        return sorted(places, key=lambda place: place.id)


def by_organisation(
    items: Iterable[Any], organisation_of: Callable[[Any], str | None]
) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = defaultdict(list)
    for item in items:
        if (organisation := organisation_of(item)) is not None:
            grouped[organisation].append(item)
    return dict(grouped)
