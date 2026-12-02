"""The rules of subtasks: a task split into subtasks that come after one another. One level only: a subtask
has no subtasks. A subtask comes after siblings only, and the links never go round in a loop. Once the parent enters
its workflow's go column (In progress, on Standard), the work service releases its subtasks waiting in their workflow's first
column (Ready) whose predecessors have all landed, by wave then board order, while fewer than the parent's cap are in
flight.

A client that shows the board may follow the same rules, on each task's workflow: `subtask_cases.json` holds the cases
both must agree on."""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from naas_abi_core.services.work.board.domain.models import (
    Built,
    InvalidTask,
    Task,
    Workflow,
)

DEFAULT_PARALLEL = 3
MIN_PARALLEL = 1
MAX_PARALLEL = 10
MAX_SUBTASKS = 20


def not_a_parent(task: Task) -> str:
    """Why a subtask has no subtasks of its own: one level only."""
    return f"#{task.id} is a subtask of #{task.parent_id}: a subtask can't have subtasks of its own."


@dataclass(frozen=True)
class Adding:
    """What adding a subtask to a top-level task does, or why it can't: `back`, the task is in its go
    column or right of it, so it waits there for the subtask to land and then gets its final review again; `moves_to`,
    it was right of it, so the work service moves it into the go column; `stops`, its live sessions stop and are unlinked;
    `fixes_family`, the branch its build used becomes its family branch. A client that shows the board follows the same rules
    (`web/src/board/subtasks.ts`); `subtask_cases.json` holds the cases both must agree on."""

    error: str | None = None
    back: bool = False
    moves_to: str | None = None
    stops: bool = False
    fixes_family: bool = False


def adding(
    task: Task, workflow: Workflow, subtasks: int, built: Built | None = None
) -> Adding:
    """What adding a subtask to `task`, on `workflow`, does. `subtasks` is how many it has, `built` where its latest
    build worked (None: it never built), which only a task with no subtasks and no family branch yet needs. The
    refusals only the sandbox and the runs know of (a landing or discard running, a build cutting its checkout, a
    checkout that isn't a git repository) are the board's own."""
    if task.archived:
        return Adding(f"#{task.id} is archived: unarchive it first.")
    if task.parent_id is not None:
        return Adding(not_a_parent(task))
    if task.landed:
        return Adding(f"#{task.id} has landed: it takes no new subtasks.")
    column = workflow.column(task.stage)
    if column is not None and (column.lands or column.final):
        return Adding(
            f"#{task.id} is in {column.label}: it takes no new subtasks. Make a new task for more work."
        )
    if subtasks >= MAX_SUBTASKS:
        return Adding(
            f"A task splits into at most {MAX_SUBTASKS} subtasks; #{task.id} has {subtasks}."
        )
    go = (
        workflow.go
        if workflow.go is not None and workflow.column(workflow.go) is not None
        else None
    )
    back = (
        column is not None
        and go is not None
        and workflow.index(task.stage) >= workflow.index(go)
    )
    right = back and go is not None and workflow.index(task.stage) > workflow.index(go)
    fixes_family = False
    if task.family_branch is None:
        if subtasks and task.base is not None and right and go is not None:
            return Adding(
                f"#{task.id} was split before family branches, so its subtasks land straight on {task.base}: a subtask "
                f"added now would land there at once, ahead of its final review. Add it while #{task.id} is in "
                f"{workflow.label(go)} or before, or ask #{task.id}'s builder for the change instead."
            )
        if not subtasks and built is not None:
            if built.branch is None:
                return Adding(
                    f"#{task.id} was built in the project checkout, on no branch of its own: it can't take subtasks. "
                    "Send it back to its builder instead."
                )
            fixes_family = True
    return Adding(
        None, back, go if right else None, back and bool(task.agents), fixes_family
    )


@dataclass(frozen=True)
class Archiving:
    """Whether a task may be archived given its parent: `error`, why you can't archive it by hand, None when
    you can; `sweep`, whether the work service may archive it on its own. A client that shows the board follows the same rules
    (`web/src/board/subtasks.ts`); `subtask_cases.json` holds the cases both must agree on."""

    error: str | None = None
    sweep: bool = True


def archiving(
    task: Task, parent: Task | None, parent_workflow: Workflow | None = None
) -> Archiving:
    """A subtask stays on the board until its parent is done, so the parent's panel and progress keep counting it: the
    parent is done in a final column of its workflow `parent_workflow`, or archived, or gone (`parent` None). Until then
    nothing archives it, you or the work service; it leaves with its parent. With its parent in a final column, you can archive
    it, and the work service still doesn't: it leaves with its parent. Once its parent is archived or gone, it follows the usual
    rules. The landing rules, which only the sandbox knows, are the board's own."""
    if task.parent_id is None or parent is None or parent.archived:
        return Archiving()
    assert parent_workflow is not None, "a parent on the board follows a workflow"
    column = parent_workflow.column(parent.stage)
    if column is not None and column.final:
        return Archiving(sweep=False)
    return Archiving(archive_with(task.id, parent.id, parent_workflow), False)


def archive_with(task_id: int, parent_id: int, parent_workflow: Workflow) -> str:
    """Why a subtask can't be archived while its parent is outside a final column, worded as `_archive` words them."""
    finals = " or ".join(
        column.label for column in parent_workflow.columns if column.final
    )
    return f"#{task_id} is a subtask of #{parent_id}, which isn't in {finals} yet: it is archived with #{parent_id}."


def check_parallel(value: int) -> int:
    if not MIN_PARALLEL <= value <= MAX_PARALLEL:
        raise InvalidTask(
            f"A parent runs {MIN_PARALLEL} to {MAX_PARALLEL} subtasks at once."
        )
    return value


def in_flight(stage: str, landed: bool, workflow: Workflow, parent: Workflow) -> bool:
    """A subtask holds a slot from the moment it enters its workflow's start column (In progress, on Standard
    subtasks), or one right of it, until it has landed: `landed` already says it sits in its workflow's landing column
    with its branch landed, final or not. On a workflow without a start column (one a subtask fell back to), it holds
    one from the column after the first, Incoming left out: a subtask there sits where a new task starts. A held subtask keeps its slot. One from before workflows, in a column its
    workflow lacks, counts where its parent's workflow `parent` puts that column: from the go column on, it holds a slot
    (QA), and before it, not (Scoping)."""
    if workflow.column(stage) is None:
        return parent.index(stage) >= parent.index(parent.go or parent.first)
    start = (
        workflow.index(workflow.start)
        if workflow.start is not None
        else workflow.index(workflow.first) + 1
    )
    return workflow.index(stage) >= start and not landed


def loop(links: Mapping[int, Iterable[int]]) -> list[int] | None:
    """A way round, if the links have one: each node comes after the next, back to the first. None without one. Nodes
    and their links are walked in ascending order, so the same links give the same loop."""
    graph = {node: sorted(set(after)) for node, after in links.items()}
    state: dict[int, int] = {}  # 1: being walked, 2: done
    path: list[int] = []

    def walk(node: int) -> list[int] | None:
        state[node] = 1
        path.append(node)
        for after in graph.get(node, ()):
            if state.get(after) == 1:
                return path[path.index(after) :] + [after]
            if after not in state and (found := walk(after)):
                return found
        path.pop()
        state[node] = 2
        return None

    for node in sorted(graph):
        if node not in state and (found := walk(node)):
            return found
    return None


def _way(path: Sequence[int]) -> str:
    """'#C comes after #B, which comes after #A', with the task numbers."""
    first, *rest = path
    return f"#{first} comes after " + ", which comes after ".join(
        f"#{node}" for node in rest
    )


def _route(
    links: Mapping[int, Iterable[int]], start: int, goal: int
) -> list[int] | None:
    """The shortest way from `start` to `goal` along the links (each node comes after the next), smallest ids first."""
    previous: dict[int, int | None] = {start: None}
    queue = [start]
    while queue:
        node = queue.pop(0)
        if node == goal:
            way = [node]
            step = previous[node]
            while step is not None:
                way.append(step)
                step = previous[step]
            return way[::-1]
        for after in sorted(set(links.get(node, ()))):
            if after not in previous:
                previous[after] = node
                queue.append(after)
    return None


def check_after(
    parent_id: int,
    task_id: int,
    after: Iterable[int],
    family: Mapping[int, Iterable[int]],
) -> tuple[int, ...]:
    """The siblings `task_id` comes after, sorted and without repeats. `family` holds every subtask of the parent with
    what it comes after now. Refuses itself, a task outside the family and a link that closes a loop, with the reason."""
    links = {node: tuple(siblings) for node, siblings in family.items()}
    wanted = sorted(set(after))
    for other in wanted:
        if other == task_id:
            raise InvalidTask(f"#{task_id} can't come after itself.")
        if other not in links:
            raise InvalidTask(
                f"#{other} isn't a subtask of #{parent_id}: a subtask comes after its siblings only."
            )
    links[task_id] = ()
    for other in wanted:
        if way := way_round(links, task_id, other):
            raise InvalidTask(f"#{task_id} can't come after #{other}: {way}.")
        links[task_id] += (other,)
    return tuple(wanted)


def way_round(
    links: Mapping[int, Iterable[int]], task_id: int, other: int
) -> str | None:
    """Linking `task_id` after `other` closes a loop when `other` already comes after `task_id`, one way or another: that
    way round, in words ("#C comes after #B, which comes after #A"). None when it closes none. `links` holds what each
    node comes after now. The links across projects say it as subtasks do."""
    way = _route(links, other, task_id)
    return _way(way) if way else None


def waves(subtasks: Sequence[Task]) -> dict[int, int]:
    """Each subtask's wave: 1 without predecessors, else one more than its latest predecessor's. Links to tasks that
    left the family don't count."""
    ids = {t.id for t in subtasks}
    after = {t.id: [other for other in t.after if other in ids] for t in subtasks}
    found: dict[int, int] = {}

    def wave(node: int, seen: frozenset[int]) -> int:
        if node in found:
            return found[node]
        before = [
            other for other in after[node] if other not in seen
        ]  # a loop in bad data stops here
        found[node] = 1 + max(
            (wave(other, seen | {node}) for other in before), default=0
        )
        return found[node]

    return {t.id: wave(t.id, frozenset()) for t in subtasks}


@dataclass(frozen=True)
class Wait:
    """Why a subtask waiting in its workflow's first column hasn't been released: its predecessors haven't all landed
    (`after`, those that haven't), the parent isn't in its go column (`go`), or the parent's cap is reached (`slot`)."""

    kind: str
    ids: tuple[int, ...] = ()
    in_flight: int = 0
    cap: int = 0

    def text(self, parent_id: int) -> str:
        if self.kind == "after":
            return "waits for " + ", ".join(f"#{id}" for id in self.ids)
        if self.kind == "go":
            return f"waits for #{parent_id} to start"
        return f"waits for a slot ({self.in_flight}/{self.cap})"


@dataclass(frozen=True)
class Release:
    start: list[int]  # the subtasks to release now, in order
    waits: dict[int, Wait]  # why each other subtask in its first column waits
    in_flight: int  # subtasks in flight before these are released


def release(
    parent: Task,
    subtasks: Sequence[Task],
    landed: Collection[int],
    workflows: Mapping[int, Workflow],
) -> Release:
    """Which of the parent's subtasks waiting in their workflow's first column are released now, and why the others
    wait. `landed` holds the subtasks that landed; `workflows` the workflow of the parent and of each subtask, by task
    id. Only a parent in its workflow's go column releases any: moving it elsewhere pauses its subtasks, and those in
    flight carry on. A parent whose workflow has no go column releases none, and a subtask whose workflow has no start
    column (one that fell back to the default workflow) is never released: it takes no slot and has no wait."""
    ids = {t.id for t in subtasks}
    top = workflows[parent.id]
    flying = sum(
        in_flight(t.stage, t.id in landed, workflows[t.id], top) for t in subtasks
    )
    go = top.go
    order = waves(subtasks)
    waits: dict[int, Wait] = {}
    free: list[Task] = []
    for t in subtasks:
        if t.stage != workflows[t.id].first or workflows[t.id].start is None:
            continue
        pending = tuple(
            sorted(other for other in t.after if other in ids and other not in landed)
        )
        if pending:
            waits[t.id] = Wait("after", pending, flying, parent.parallel)
        elif go is None or parent.stage != go:
            waits[t.id] = Wait("go", (), flying, parent.parallel)
        else:
            free.append(t)
    free.sort(key=lambda t: (order[t.id], t.rank, t.id))
    start = [t.id for t in free[: max(0, parent.parallel - flying)]]
    for t in free[len(start) :]:
        waits[t.id] = Wait("slot", (), flying + len(start), parent.parallel)
    return Release(start, dict(sorted(waits.items())), flying)
