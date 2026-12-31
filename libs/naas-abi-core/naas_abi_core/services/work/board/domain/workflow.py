"""The workflow's rules, read from the task's own workflow: where agents may move the task they work on, who signs
their notes, which moves need a note first, when a task is approved, and when the work service stops sending it round. You move
tasks to any column of their workflow."""

from collections.abc import Iterable, Mapping

from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    Ballot,
    By,
    Column,
    Edge,
    InvalidTask,
    NoteKind,
    Task,
    TaskNote,
    Workflow,
)


def landing_columns(workflows: Mapping[int, Workflow]) -> dict[int, str | None]:
    """The column that lands on each task's workflow, from the workflows by task id (`TaskBoard.workflows_of`): what
    `LandingStatus.of` takes. None for a workflow whose tasks never land."""
    return {task_id: workflow.landing for task_id, workflow in workflows.items()}


def crosses_a_gate(
    workflow: Workflow, source: str, target: str, *, lands: bool = False
) -> bool:
    """Whether a move from `source` to `target` is an approval: it goes over an edge of `you` whose source is at or
    after the workflow's first column that builds, forward. An edge of `you` before the build (Ready to In progress,
    on Standard) starts the work: it approves nothing. It needs `work:ApproveStage` as well as `work:MoveTask`: a person's
    move, a run start that moves the task, and each request step that moves it (`approvers.APPROVE`).

    `lands`: the move lands the task in its repository. The gates into the column that lands ask for nothing then: the
    right to land stands for that approval (`landing_rules`). Any other gate on the way still counts."""
    if workflow.column(source) is None or workflow.column(target) is None:
        return False
    builds = [i for i, column in enumerate(workflow.columns) if column.builds]
    first_build = builds[0] if builds else 0
    start, end = workflow.index(source), workflow.index(target)
    for edge in workflow.edges:
        if lands and edge.target == workflow.landing:
            continue
        if (
            edge.by is By.YOU
            and workflow.column(edge.source) is not None
            and workflow.column(edge.target) is not None
        ):
            gate_from, gate_to = (
                workflow.index(edge.source),
                workflow.index(edge.target),
            )
            if first_build <= gate_from and start <= gate_from < gate_to <= end:
                return True
    return False


def creates_past_a_gate(workflow: Workflow, stage: str) -> bool:
    """Whether a task made in `stage` is approved by that: a move there from the first column would cross a gate, or the
    column lands. A task made in the column that lands went through nothing, whatever edges lead there."""
    return stage == workflow.landing or crosses_a_gate(workflow, workflow.first, stage)


def agents_land_alone(workflow: Workflow) -> bool:
    """Whether agents can take a task from its build to the column that lands with no approval of yours on the way (as
    Standard subtasks do, whose tasks land on their family's branch): over their own edges, from the last column that
    builds or one before it; from any column in a workflow where none builds."""
    if workflow.landing is None:
        return False
    builds = [i for i, column in enumerate(workflow.columns) if column.builds]
    before = workflow.columns[: builds[-1] + 1] if builds else workflow.columns
    todo = [column.id for column in before if column.id != workflow.landing]
    seen = set(todo)
    while todo:
        for target in agent_moves(workflow, todo.pop()):
            if target == workflow.landing:
                return True
            if target not in seen:
                seen.add(target)
                todo.append(target)
    return False


def agent_may_choose(current: Workflow, new: Workflow) -> bool:
    """Whether an agent may put its task, on `current`, on `new`: not when that takes your approval away."""
    return agents_land_alone(current) or not agents_land_alone(new)


def approvals(
    workflow: Workflow, column: str, target: str | None = None
) -> tuple[str, ...]:
    """The columns an approval moves a task to from `column`: over the edges that wait for you there (`target`: only the
    one to that column)."""
    return tuple(
        edge.target
        for edge in workflow.edges
        if edge.source == column
        and edge.by is By.YOU
        and (target is None or edge.target == target)
    )


def agent_moves(workflow: Workflow, column: str) -> tuple[str, ...]:
    """The columns agents may move a task to from `column`, in the order the workflow lists its edges."""
    return tuple(
        edge.target for edge in workflow.edges_from(column) if edge.by is By.AGENTS
    )


def your_moves(workflow: Workflow, column: str) -> tuple[str, ...]:
    """The columns only you move a task to from `column`: the workflow waits for you there."""
    return tuple(
        edge.target for edge in workflow.edges_from(column) if edge.by is By.YOU
    )


def _allowed(workflow: Workflow, column: str) -> str:
    return " or ".join(agent_moves(workflow, column)) or "nowhere"


def check_column(workflow: Workflow, column: str) -> Column:
    """A column of the task's workflow: any other is refused, naming its columns."""
    if (found := workflow.column(column)) is None:
        ids = ", ".join(c.id for c in workflow.columns)
        raise InvalidTask(
            f"{workflow.name} has no column {column!r}: its columns are {ids}."
        )
    return found


def check_agent_writes(task: Task, agent: AgentLink, workflow: Workflow) -> None:
    """An agent changes its task only during the stay it was linked for: the column it was linked for, since the task
    last entered it (security review). A builder that hands its task to Review can't then pass it on or
    approve it; a session that outlived its stay can't act on the next one. Reading stays allowed."""
    stay = task.stays.get(agent)
    if (
        stay is not None
        and stay.stage == task.stage
        and (task.stage_since is None or stay.since >= task.stage_since)
    ):
        return
    if stay is None:
        raise InvalidTask(
            f"#{task.id} takes no changes from this agent. `task_show` still prints it."
        )
    here = workflow.label(task.stage)
    if stay.stage != task.stage:
        raise InvalidTask(
            f"You worked on #{task.id} in {workflow.label(stay.stage)}, and it is in {here} now: it takes no more "
            "changes from you. `task_show` still prints it."
        )
    raise InvalidTask(
        f"#{task.id} came back to {here} after you were linked to it: it takes no more changes from you. "
        "`task_show` still prints it."
    )


def _may(workflow: Workflow, column: str) -> str:
    """Where agents may move a task from `column`, as a sentence without its full stop: the approving moves apart, since
    `task_approve` takes them."""
    edges = [edge for edge in workflow.edges_from(column) if edge.by is By.AGENTS]
    plain = " or ".join(edge.target for edge in edges if not edge.approves)
    approving = " or ".join(edge.target for edge in edges if edge.approves)
    here = workflow.label(column)
    if not edges:
        return f"Agents can't move a task out of {here}"
    if not plain:
        return f"Agents may move a task from {here} only by approving it, which moves it to {approving}"
    approve = f", or approve it, which moves it to {approving}" if approving else ""
    return f"Agents may move a task from {here} only to {plain}{approve}"


def onward(workflow: Workflow, target: str, standard: Workflow | None) -> str:
    """The column an agent means by `target`, on a workflow of Standard's family (`standard`, None for any other). A
    column of Standard that the task's workflow dropped (a copy for a project that turned an agent off) stands for
    the next column of Standard the workflow keeps, as the copy's edges do: agents briefed before briefs followed each
    task's workflow (subtask 4) name Standard's columns. Any other target is itself: on a workflow of your own,
    Standard's columns mean nothing."""
    if (
        workflow.column(target) is not None
        or standard is None
        or standard.column(target) is None
    ):
        return target
    later = (column.id for column in standard.columns[standard.index(target) :])
    return next(
        (column for column in later if workflow.column(column) is not None), target
    )


def agent_edge(workflow: Workflow, column: str, target: str) -> Edge:
    """The edge an agent takes to move a task from `column` to `target`: one agents take. A refusal names where agents
    may move it instead, and says when only you move it there."""
    check_column(workflow, target)
    edge = workflow.edge(column, target)
    if edge is not None and edge.by is By.AGENTS:
        return edge
    if edge is not None:
        raise InvalidTask(
            f"{_may(workflow, column)}: I move it to {workflow.label(target)} myself."
        )
    raise InvalidTask(f"{_may(workflow, column)}.")


def approving_edge(workflow: Workflow, column: str) -> Edge:
    """The edge `task_approve` takes from `column`: its only approving one, which agents take."""
    edges = [edge for edge in workflow.edges_from(column) if edge.approves]
    here = workflow.label(column)
    if not edges:
        approvers = [
            workflow.label(c.id)
            for c in workflow.columns
            if any(e.approves and e.by is By.AGENTS for e in workflow.edges_from(c.id))
        ]
        who = (
            f"Only the {' or '.join(approvers)} agent approves tasks."
            if approvers
            else f"Agents don't approve tasks on {workflow.name}."
        )
        raise InvalidTask(
            f"{who} This one is in {here}, where agents may move it to {_allowed(workflow, column)}."
        )
    if len(edges) > 1:
        targets = " or ".join(edge.target for edge in edges)
        raise InvalidTask(
            f"{here} approves on more than one move, to {targets}: run `task_move` with the one you mean."
        )
    [edge] = edges
    if edge.by is By.YOU:
        raise InvalidTask(
            f"I approve tasks in {here} myself, by moving them to {workflow.label(edge.target)}."
        )
    return edge


def check_agent_land(workflow: Workflow, column: str) -> None:
    """Only the agent of the column that lands asks the work service to land its task again."""
    if (found := workflow.column(column)) is not None and found.lands:
        return
    landing = next((c for c in workflow.columns if c.lands), None)
    who = (
        f"Only the {landing.label} agent lands tasks."
        if landing
        else f"Tasks on {workflow.name} never land."
    )
    raise InvalidTask(
        f"{who} This one is in {workflow.label(column)}, where agents may move it to {_allowed(workflow, column)}."
    )


def split_columns(workflow: Workflow) -> str:
    """The labels of the columns tasks split in, for a refusal: "Scoping", "Scoping or Design"; empty for none."""
    return " or ".join(column.label for column in workflow.columns if column.split)


def author_in(workflow: Workflow, column: str) -> str:
    """Who signs the notes an agent writes in `column`: its agent's id, or "agent" in a column without one."""
    found = workflow.column(column)
    return found.agents[0].id if found and found.agents else "agent"


def agent_of(task: Task, agent: AgentLink, workflow: Workflow) -> str:
    """The agent of the workflow a linked agent acts as: the one the work service started it as. One you linked by hand, or one
    linked before several agents per column, acts as the agent of the task's column, its first one."""
    stay = task.stays.get(agent)
    return (
        stay.agent
        if stay is not None and stay.agent
        else author_in(workflow, task.stage)
    )


def family_signer(task: Task, agent: AgentLink, workflow: Workflow) -> str:
    """Who signs the notes a subtask's session adds to its siblings and its parent: the agent it acts as on its
    own task, whichever column the task moved on to since. One you linked by hand, or linked before several agents per
    column, acts as the first agent of the column it was linked for."""
    stay = task.stays.get(agent)
    if stay is None:
        return author_in(workflow, task.stage)
    return stay.agent or author_in(workflow, stay.stage)


def check_note(
    task: Task,
    workflow: Workflow,
    edge: Edge,
    notes: Iterable[TaskNote],
    author: str | None = None,
) -> None:
    """An edge with `note` takes a note from the moving agent, `author` (the column's first agent without it), since
    the task entered its column: a reviewer sending work back says what to change. Each agent of a
    column with several writes its own, and one removed from the column since it started may still send work back
    with its own. A note another task's session added never counts, whoever signed it."""
    author, since = author or author_in(workflow, task.stage), task.stage_since
    if not edge.note or (
        since is not None
        and any(
            n.kind is NoteKind.NOTE
            and n.from_task_id is None
            and n.author == author
            and (
                n.body.strip() or n.comments
            )  # a note of comments only is findings too
            and n.created_at >= since
            for n in notes
        )
    ):
        return
    here = workflow.label(task.stage)
    if workflow.backward(edge):
        raise InvalidTask(
            "Write your findings before sending the task back: you haven't added a note since it entered "
            f"{here}. Add one saying what needs changing with `task_note`, then run "
            f"`task_move` to {edge.target} again."
        )
    raise InvalidTask(
        f"Write a note before moving the task on: you haven't added one since it entered {here}. Add one with "
        f"`task_note`, then run `task_move` to {edge.target} again."
    )


def build_column(workflow: Workflow, stage: str) -> Column:
    """The column a task in `stage` goes back to when you send it back with a review: the first one whose agent
    builds. InvalidTask when the workflow has none, or `stage` isn't after it or is a final column: there is nowhere
    back to go."""
    build = next((column for column in workflow.columns if column.builds), None)
    if build is None:
        raise InvalidTask(
            f"{workflow.name} has no column whose agent builds: there is nowhere to send the task back to."
        )
    here = workflow.column(stage)
    if here is None or workflow.index(stage) <= workflow.index(build.id):
        raise InvalidTask(
            f"The task is in {workflow.label(stage)}, not after {build.label}: there is nothing to send back. "
            "Post the comments without sending it back."
        )
    if here.final:
        raise InvalidTask(
            f"The task is in {here.label}, where it is finished: move it yourself if it needs work."
        )
    return build


def taken(task: Task, workflow: Workflow, edge: Edge) -> dict:
    """What an agent taking `edge` changes in the task's counts: the edge's own, and a backward move counts toward the
    workflow's send-back limit."""
    key = (edge.source, edge.target)
    return {
        "send_backs": task.send_backs + workflow.backward(edge),
        "edge_counts": {**task.edge_counts, key: task.edge_counts.get(key, 0) + 1},
    }


def voters(workflow: Workflow, column: str) -> tuple[str, ...]:
    """The agents of `column` that vote on its forward moves: all but the one that lands, which clears the way for a
    landing and moves the task on its own."""
    found = workflow.column(column)
    return found.voters if found else ()


def lands_agent(workflow: Workflow, column: str, agent: str) -> bool:
    found = workflow.column(column)
    return found is not None and any(a.id == agent and a.lands for a in found.agents)


def counted(
    workflow: Workflow, column: str, votes: Mapping[str, str]
) -> dict[str, str]:
    """The votes that count: those of the column's voting agents as the workflow has them now, an agent removed since
    it voted having no say. A column without one counts none: its agents' moves go at once (see `TaskBoard.agent_take`),
    and the votes of the agents removed from it are left over."""
    order = voters(workflow, column)
    return {agent: target for agent, target in votes.items() if agent in order}


def tally(
    workflow: Workflow,
    column: str,
    votes: Mapping[str, str],
    started: Mapping[str, bool],
) -> Ballot:
    """Where the votes of `column`'s agents stand: `votes` by agent id, and `started`, whether each agent started
    during the task's stay is live, by agent id. An agent never started (one you start by hand, until you do) has no
    say; one that failed or exited without voting blocks the move. The agent that lands never votes (see `counted`)."""
    order = list(voters(workflow, column))
    votes = counted(workflow, column, votes)
    pending = sorted(
        (agent for agent in started if agent in order and agent not in votes),
        key=order.index,
    )
    return Ballot(
        votes,
        waiting=tuple(agent for agent in pending if started[agent]),
        blocked=tuple(agent for agent in pending if not started[agent]),
    )


def disagreement(task: Task, workflow: Workflow) -> str | None:
    """How the agents of the task's column disagree, each column they voted for with who voted for it: "Review →
    Security (code), Review → Docs (docs)". None while they agree."""
    votes = counted(workflow, task.stage, task.votes)
    if len(set(votes.values())) < 2:
        return None
    order = voters(workflow, task.stage)
    by_target: dict[str, list[str]] = {}
    for agent in sorted(votes, key=order.index):
        by_target.setdefault(votes[agent], []).append(agent)
    here = workflow.label(task.stage)
    return ", ".join(
        f"{here} → {workflow.label(target)} ({', '.join(agents)})"
        for target, agents in by_target.items()
    )


def stays_held(task: Task, workflow: Workflow, edge: Edge) -> bool:
    """Whether an agent taking `edge` leaves the task where it is, because it is held: a held task keeps an approval
    without moving on, and never enters the column that lands, since landing can't be undone. Its other moves, back to
    its builder or out of the landing column, go through."""
    target = workflow.column(edge.target)
    return (edge.approves or (target is not None and target.lands)) and hold_reason(
        task, workflow
    ) is not None


def approved(task: Task, notes: Iterable[TaskNote]) -> bool:
    """An approval since the task last entered a column with a builds agent: work sent back since needs approving
    again. A task keeps its approval in the columns after."""
    since = task.in_progress_since
    return any(
        n.kind is NoteKind.APPROVAL and (since is None or n.created_at >= since)
        for n in notes
    )


LIFT = "read the notes, then move it by hand, or start or resume one of its agents yourself. Either lifts the hold."


def _times(count: int) -> str:
    return f"{count} {'time' if count == 1 else 'times'}"


def hold_reason(task: Task, workflow: Workflow) -> str | None:
    """Why the work service no longer starts agents on the task by itself, or None: agents moved it back the workflow's
    `send_back_limit` times in all, took an edge as often as its `limit` allows, or git refused as many landings as the
    landing column's `landing_refusal_limit`, or the agents of its column voted for different columns, or its pull
    request was merged on the forge while it was in a column it doesn't land from. It lasts until you move
    the task by hand, or start or resume one of its agents yourself."""
    if task.merged_pull is not None:
        where = (
            f" while the task was in {workflow.label(task.merged_pull_in)}"
            if task.merged_pull_in
            else ""
        )
        return f"PR #{task.merged_pull} was merged on the forge{where}. The work service stopped starting agents on it: {LIFT}"
    if task.disputed and (votes := disagreement(task, workflow)):
        return f"Agents disagree: {votes}. The work service stopped starting agents on it: {LIFT}"
    if task.send_backs >= workflow.send_back_limit:
        targets = {
            edge.target
            for edge in workflow.edges
            if edge.by is By.AGENTS and workflow.backward(edge)
        }
        to = f" to {workflow.label(next(iter(targets)))}" if len(targets) == 1 else ""
        return f"Sent back{to} {_times(task.send_backs)}. The work service stopped starting agents on it: {LIFT}"
    for edge in workflow.edges:
        count = task.edge_counts.get((edge.source, edge.target), 0)
        if edge.limit is not None and count >= edge.limit:
            return (
                f"Moved from {workflow.label(edge.source)} to {workflow.label(edge.target)} {_times(count)}, as often as "
                f"that move allows. The work service stopped starting agents on it: {LIFT}"
            )
    landing = next((column for column in workflow.columns if column.lands), None)
    if landing is not None and task.landing_refusals >= landing.landing_refusal_limit:
        return (
            f"Landing failed {_times(task.landing_refusals)}. The work service stopped starting agents on it: read why it failed "
            "and the notes, then Retry, or lift the hold: start or resume one of its agents yourself, or move it by hand."
        )
    return None


# The workflow a task follows


def has_agent(workflow: Workflow, agent: str) -> bool:
    """Whether some column of the workflow has the agent with that id."""
    return any(a.id == agent for column in workflow.columns for a in column.agents)


def starts(workflow: Workflow, column: str) -> bool:
    """Whether entering `column` starts a task for good: it has a builds agent, or it lands."""
    found = workflow.column(column)
    return found is not None and (found.builds or found.lands)


def started(task: Task, workflow: Workflow) -> bool:
    """Whether the task started: it entered a column that builds or lands, or was created in one, or sits in one now (a
    task from before `started_at` built if `in_progress_since` says so)."""
    return (
        task.started_at is not None
        or task.in_progress_since is not None
        or task.landed
        or starts(workflow, task.stage)
    )


def workflow_fixed(
    task: Task, workflow: Workflow, subtasks: Workflow | None, has_subtasks: bool
) -> str | None:
    """Why the task's workflow can't change any more, or None while it can: it is archived, a subtask (it follows its
    parent workflow's subtask workflow), has subtasks (its workflow names theirs, `subtasks`), or started: it entered a
    column that builds or lands. Scoping may have run by then, so scoping can still decide the workflow."""
    if task.archived:
        return f"#{task.id} is archived: unarchive it first."
    if task.parent_id is not None:
        return f"#{task.id} is a subtask: it follows {workflow.name}, its parent workflow's subtask workflow."
    if has_subtasks:
        names = f"{subtasks.name}" if subtasks is not None else "the subtask workflow"
        return f"#{task.id} has subtasks, which follow {names}: delete them first."
    if started(task, workflow):
        return f"#{task.id} has started: it entered a column that builds or lands, so it keeps following {workflow.name}."
    return None


def coordinator_columns(workflow: Workflow) -> tuple[Column, ...]:
    """The columns a coordinator creates a task in: those left of the first column whose agent builds (Incoming,
    Scoping and Ready on Standard), and left of any column that lands, is final or opens a pull request, which no
    coordinator moves a task into."""
    columns = workflow.columns
    stop = next(
        (
            i
            for i, c in enumerate(columns)
            if c.builds or c.lands or c.final or c.pull_request
        ),
        len(columns),
    )
    return columns[:stop]


def coordinator_column(workflow: Workflow, wanted: str | None) -> Column:
    """The column a coordinator's new task goes to: its Incoming, found by its flag, unless `wanted` names another
    of `coordinator_columns`, by id or label, whatever separates its words (`in-progress` is In progress), `incoming`
    always naming its Incoming. Raises InvalidTask naming the columns allowed."""
    allowed = coordinator_columns(workflow)
    ids = ", ".join(c.id for c in allowed)
    named = f"{_listed([c.label for c in allowed])} ({ids})" if allowed else "no column"
    text = (wanted or "").strip()
    if not text:
        if workflow.incoming is None or workflow.incoming not in allowed:
            raise InvalidTask(
                f"{workflow.name} has no Incoming column: name the column with --column ({ids or 'none'})."
            )
        return workflow.incoming
    found = workflow.column(text) or next(
        (
            c
            for c in workflow.columns
            if _spelled(text) in (_spelled(c.id), _spelled(c.label))
        ),
        None,
    )
    if found is None and _spelled(text) == "incoming":
        found = (
            workflow.incoming
        )  # whatever its id and label: a migrated workflow can call it `incoming_2`
    if found is None:
        raise InvalidTask(
            f"{workflow.name} has no column {text!r}: a coordinator creates tasks in {named}."
        )
    if found not in allowed:
        raise InvalidTask(
            f"A coordinator creates tasks in {named} on {workflow.name}, not in {found.label}: the owner moves them on."
        )
    return found


def _spelled(name: str) -> str:
    """A column's name as compared: lowercase, its words separated by one space, whether by `_`, `-` or spaces."""
    return " ".join(name.lower().replace("_", " ").replace("-", " ").split())


def _listed(names: list[str]) -> str:
    """ "A", "A or B", "A, B or C"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"
