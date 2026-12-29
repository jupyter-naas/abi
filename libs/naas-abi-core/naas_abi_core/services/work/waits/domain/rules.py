"""What waits on someone now, from the board and the agent sessions: the inbox rules. `wait_cases.json` holds the cases
the rules must agree with: change a rule, change its cases, and add a case.

An agent session idle behind work it still runs in the background works for `BACKGROUND_PATIENCE` after its turn
ended, and after that waits on you as `background` where it would have been ready. An agent is idle as soon as its
agent session says so.

A task waiting on its links to other tasks (`after_hold`) waits on no one: its build or its landing goes on by itself
once they lift.

Two of the inbox's items are no task's wait, and stay out: the Master's requests and the Master's own session."""

from collections.abc import Iterable
from datetime import datetime
from typing import Protocol, TypeVar

from naas_abi_core.services.work.waits.domain.models import (
    BACKGROUND_PATIENCE,
    AgentFact,
    Facts,
    LandingFact,
    RunFact,
    TaskFact,
    Wait,
    WaitKind,
)


def open_waits(facts: Facts, now: datetime) -> list[Wait]:
    """Every wait at `now`, by id: the agents' first, then each task's own, as the inbox finds them."""
    waits = [
        wait
        for agent in facts.agents
        if (wait := _agent_wait(agent, facts, now)) is not None
    ]
    for task in facts.tasks:
        waits.extend(_task_waits(task, facts))
    return sorted(waits, key=lambda wait: wait.id)


def working_tasks(facts: Facts, now: datetime) -> set[int]:
    """The tasks on the board with at least one of their agents working at `now`, an agent working in the background
    included: an agent belongs to a task through a live run on its agent session or a link, as the inbox places it.
    The Master's and coordinators' sessions work for no task."""
    working = set()
    for agent in facts.agents:
        if _status(agent, now) != "working" or agent.master or agent.coordinator:
            continue
        task, _ = _workplace(agent, facts)
        if task is not None:
            working.add(task.id)
    return working


def next_change(facts: Facts, now: datetime) -> datetime | None:
    """When the rules give something else with the same facts: the first agent working in the background whose
    patience runs out after `now`. None: nothing changes by itself."""
    flips = [
        agent.since + BACKGROUND_PATIENCE
        for agent in facts.agents
        if _working_in_background(agent, now)
    ]
    return min(flips, default=None)


def workspace_of(project_id: int | None, facts: Facts) -> str | None:
    project = next((p for p in facts.projects if p.id == project_id), None)
    return project.workspace_id if project else None


# Agents.


def _rests_on_background(agent: AgentFact) -> bool:
    return agent.status == "idle" and bool(agent.background)


def _working_in_background(agent: AgentFact, now: datetime) -> bool:
    return _rests_on_background(agent) and now - agent.since < BACKGROUND_PATIENCE


def _waited_on_background(agent: AgentFact, now: datetime) -> bool:
    return _rests_on_background(agent) and now - agent.since >= BACKGROUND_PATIENCE


def _status(agent: AgentFact, now: datetime) -> str:
    """Its status as the board reads it: working while it works in the background, else as its session says."""
    return "working" if _working_in_background(agent, now) else agent.status


def _agent_wait(agent: AgentFact, facts: Facts, now: datetime) -> Wait | None:
    if agent.master:
        return None
    task, run = _workplace(agent, facts)
    status = _status(agent, now)
    if status == "blocked":
        kind = WaitKind.BLOCKED
    elif status == "idle" and task is not None and _finished(task, run, agent, facts):
        # Behind background work that outlived the patience: a shell that may be hung, not a turn done.
        kind = (
            WaitKind.BACKGROUND if _waited_on_background(agent, now) else WaitKind.READY
        )
    else:
        return None
    workspace_id: str | None
    if agent.coordinator_of is not None:
        # A coordinator's own wait is its place's: a project's, a workspace's, or none for the organisation's.
        of_kind, of_id = agent.coordinator_of
        project_id = of_id if of_kind == "project" and isinstance(of_id, int) else None
        if project_id is not None:
            workspace_id = workspace_of(project_id, facts)
        else:
            workspace_id = (
                of_id if of_kind == "workspace" and isinstance(of_id, str) else None
            )
    else:
        project_id = task.project_id if task else agent.project_id
        workspace_id = workspace_of(project_id, facts)
    return Wait(
        f"agent:{agent.key}",
        kind,
        task.id if task else None,
        project_id,
        workspace_id,
        agent.since,
        agent.session_id,
        coordinator=agent.coordinator,
        split=task is not None and task.workflow.splits_in(task.stage),
        # An agent's wait is on its session's owner, whoever's task it works on.
        person=agent.owner,
        task_owner=task.owner_id if task else None,
        taken=agent.taken and kind is WaitKind.BLOCKED,
    )


def _workplace(
    agent: AgentFact, facts: Facts
) -> tuple[TaskFact | None, RunFact | None]:
    """The task the agent works on, through its newest live run on its agent session or a link, and that run when it
    is the task's. A coordinator's session is none's: it is never ready."""
    if agent.coordinator:
        return None, None
    live = [run for run in _all_sessions(facts) if run.live and _on_session(run, agent)]
    run = max(live, key=lambda r: r.started_at, default=None)
    task = _task(run.task_id, facts) if run else None
    if task is None:
        task = next((t for t in facts.tasks if agent.session_id in t.agents), None)
    own = (
        run if task is not None and run is not None and run.task_id == task.id else None
    )
    return task, own


def _finished(
    task: TaskFact, run: RunFact | None, agent: AgentFact, facts: Facts
) -> bool:
    """Done for now while its task waits for you: not still starting or waiting for a free place, not in a final column, not linked without a run
    (the work service never saw it work there)."""
    if (
        run is None
        or run.status in ("waiting", "starting")
        or task.workflow.is_final(task.stage)
    ):
        return False
    return _finished_agent_needs_human(agent, facts)


def _finished_agent_needs_human(agent: AgentFact, facts: Facts) -> bool:
    on_session = [run for run in _all_sessions(facts) if _on_session(run, agent)]
    run = max(on_session, key=lambda r: r.started_at, default=None)
    if run is None:
        return True
    task = _task(run.task_id, facts)
    if task is None:
        return True
    if _handed_to_landing(run, task, facts.landings.get(task.id)):
        return False
    if task.held is not None:
        return True
    if task.stage == run.column:
        return not _waits_on_others(task, run.agent)
    if task.workflow.is_final(task.stage):
        return False
    return not task.workflow.starts_on_entry(task.stage)


def _handed_to_landing(
    run: RunFact, task: TaskFact, landing: LandingFact | None
) -> bool:
    return (
        run.role == "lands"
        and task.held is None
        and landing is not None
        and landing.status in ("landing", "landed")
    )


def _waits_on_others(task: TaskFact, agent_id: str) -> bool:
    ballot = task.ballot
    if ballot is None:
        return False
    return agent_id in ballot.votes and bool(ballot.waiting) and not ballot.blocked


# Tasks.


def _task_waits(task: TaskFact, facts: Facts) -> list[Wait]:
    """The task's own waits. In a final column only a failed landing waits for you. A held task has waited since the
    latest thing that happened to it in this column."""
    sessions = facts.sessions.get(task.id, ())
    landing = facts.landings.get(task.id)
    workflow = task.workflow
    workspace = workspace_of(task.project_id, facts)
    split = workflow.splits_in(task.stage)
    waits: list[Wait] = []

    def add(kind: WaitKind, since: datetime, suffix: str = "") -> None:
        waits.append(
            Wait(
                f"task:{task.id}:{kind.value}{suffix}",
                kind,
                task.id,
                task.project_id,
                workspace,
                since,
                split=split,
                # A task's own wait is on its owner.
                person=task.owner_id,
                task_owner=task.owner_id,
            )
        )

    def ended(runs: Iterable[RunFact]) -> datetime:
        return max(
            [task.stage_since, *(run.ended_at or run.started_at for run in runs)]
        )

    # A landing its links hold lands by itself once they lift: one that failed before waits on no one.
    if (
        landing is not None
        and workflow.lands_in(task.stage)
        and landing.status == "failed"
        and task.after_hold != "lands"
    ):
        add(WaitKind.LANDING, landing.ended_at or landing.started_at)
    if workflow.is_final(task.stage):
        return waits
    if task.held:
        since = ended(run for run in sessions if not run.live)
        add(
            WaitKind.HELD,
            max(since, landing.ended_at) if landing and landing.ended_at else since,
        )
    if (failed := _failed_start(task, sessions)) is not None:
        add(WaitKind.START, failed.ended_at or failed.started_at)
    if task.ballot is not None and task.ballot.blocked:
        add(
            WaitKind.VOTE,
            ended(run for run in sessions if run.agent in task.ballot.blocked),
        )
    said = any(
        wait.kind in (WaitKind.LANDING, WaitKind.START, WaitKind.VOTE) for wait in waits
    )
    if not said and (exited := _exited(task, sessions, facts)) is not None:
        add(WaitKind.ENDED, exited.ended_at or exited.started_at)
    return waits


def _failed_start(task: TaskFact, sessions: tuple[RunFact, ...]) -> RunFact | None:
    """Its latest run, when it was a start for the column it is in and it failed, and nothing on it is live. A task
    whose build its links hold starts by itself once they lift: nothing failed waits on you meanwhile."""
    if (
        not task.workflow.has_agents(task.stage)
        or task.workflow.is_final(task.stage)
        or task.after_hold == "starts"
    ):
        return None
    latest = sessions[0] if sessions else None
    if latest is None or latest.status != "failed" or latest.column != task.stage:
        return None
    return None if any(run.live for run in sessions) else latest


def _exited(
    task: TaskFact, sessions: tuple[RunFact, ...], facts: Facts
) -> RunFact | None:
    """Its latest run in the column it is in that isn't a helper's (`exited_worker`), when its agent session ended
    there (closed, failed, the service restarted) and nothing took its place: no run live, no linked agent session the
    service reports. Only a run the work service started that does the task's work: a helper that exited leaves nothing
    undone, and an agent session you linked by hand is yours to close, as a Stop is. Not on a task held, or held by its
    links (it starts by itself once they lift), nor in a final column. A run from an earlier visit to the column, ended
    before the task came back, is not this visit's. The caller adds it only when the task gives no failed landing,
    failed start or missing vote: those say it already."""
    workflow = task.workflow
    if (
        not workflow.has_agents(task.stage)
        or workflow.is_final(task.stage)
        or task.held
        or task.after_hold == "starts"
    ):
        return None
    linked = any(agent.session_id in task.agents for agent in facts.agents)
    if linked or any(run.live for run in sessions):
        return None
    latest = exited_worker(sessions, task.stage)
    if latest is None:
        return None
    return (
        latest if (latest.ended_at or latest.started_at) >= task.stage_since else None
    )


class WorkerSession(Protocol):
    @property
    def column(self) -> str: ...

    @property
    def role(self) -> str: ...

    @property
    def status(self) -> str: ...

    @property
    def origin(self) -> str: ...


S = TypeVar("S", bound=WorkerSession)


def exited_worker(sessions: Iterable[S], column: str) -> S | None:
    """The newest run in `column` (runs newest first) that does the task's work, not a helper's, when its agent exited
    there and the work service started it. A helper the owner started beside the column's worker can be newer: a
    restart of the agent session service ends both, and the worker's exit is the one that leaves work undone. A newer
    worker run that stopped or failed gives none. The rule (`_exited`) and the coordinators' routing (the wake's agent,
    the inbox line) both pick it here."""
    latest = next(
        (run for run in sessions if run.column == column and run.role != "helps"), None
    )
    if latest is None or latest.status != "exited" or latest.origin != "started":
        return None
    return latest


# Shared.


def _all_sessions(facts: Facts) -> list[RunFact]:
    return [run for runs in facts.sessions.values() for run in runs]


def _on_session(run: RunFact, agent: AgentFact) -> bool:
    return run.session_id is not None and run.session_id == agent.session_id


def _task(task_id: int, facts: Facts) -> TaskFact | None:
    return next((task for task in facts.tasks if task.id == task_id), None)
