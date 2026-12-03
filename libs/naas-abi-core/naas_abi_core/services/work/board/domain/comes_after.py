"""The rules of tasks that come after other tasks, across projects.

A job across several git repos is one task per repo, and their order matters: a library lands before the code that uses
it, a client after its API. A top-level task holds links to other top-level tasks, of any project or workspace, its own
included. Each link has a kind:

- **starts after** (the default, as subtasks' `after`): its build doesn't start until the other has landed. Moved into a
  column where it builds (In progress, on Standard) before then, it stays there without agents, and its subtasks wait
  with it. Its build starts by itself once the last such link lands.
- **lands after**: it builds and is reviewed as usual, and its landing waits in the column that lands until the other
  has landed. On a task whose landing is off, it holds nothing. Its landing waits for its starts-after links too: a task
  someone moved past its build by hand still comes after them.

"Landed" means the other task landed (for a parent, its whole job), or reached its final column with its landing off.
A task comes after 10 others at most, never itself, never a subtask, and never in a loop, whatever the projects: a link
that would close one is refused with the way round, as subtasks' `check_after` says it.

A held task waits on no one: no inbox row, no coordinator wake, no time in the waiting KPI. Its `held` stays None.

These are the pure rules; `TaskOrder` (task_order.py) keeps the links and follows the board."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from naas_abi_core.services.work.board.domain.models import (
    MAX_TASK_LINKS,
    AfterHold,
    AfterKind,
    AfterState,
    InvalidTask,
    LinkView,
    Task,
    TaskLink,
    Workflow,
)
from naas_abi_core.services.work.board.domain.subtasks import way_round

KINDS = ", ".join(kind.value for kind in AfterKind)


def parse_kind(value: str | None) -> AfterKind:
    """A link's kind from its name: `starts` (the default, for None) or `lands`. Raises InvalidTask."""
    if value is None:
        return AfterKind.STARTS
    try:
        return AfterKind(value.strip().lower())
    except ValueError:
        raise InvalidTask(f"A link is one of {KINDS}, not {value!r}.") from None


def check_link(task: Task, other: Task, links: Sequence[TaskLink]) -> None:
    """Refuses linking `task` to come after `other`, with the reason: a subtask on either side, itself, an archived task,
    an 11th link, or a loop. `links` holds every link there is now. Linking again to the same task, to change its kind,
    is no new link."""
    if task.id == other.id:
        raise InvalidTask(f"#{task.id} can't come after itself.")
    if task.parent_id is not None:
        raise InvalidTask(
            f"#{task.id} is a subtask of #{task.parent_id}: link #{task.parent_id} instead, and its subtasks wait with it. "
            "A subtask comes after its siblings only (`after`)."
        )
    if other.parent_id is not None:
        raise InvalidTask(
            f"#{other.id} is a subtask of #{other.parent_id}: link #{task.id} to come after #{other.parent_id}, whose whole "
            "job lands once each of its subtasks has."
        )
    if task.archived:
        raise InvalidTask(f"#{task.id} is archived: unarchive it first.")
    if other.archived:
        raise InvalidTask(
            f"#{other.id} is archived: a task comes after tasks on the board."
        )
    own = [
        link.other_id
        for link in links
        if link.task_id == task.id and link.other_id != other.id
    ]
    if len(own) >= MAX_TASK_LINKS:
        raise InvalidTask(
            f"#{task.id} comes after {len(own)} tasks already, the most it may: remove a link first."
        )
    graph: dict[int, list[int]] = {}
    for link in links:
        if (link.task_id, link.other_id) != (task.id, other.id):
            graph.setdefault(link.task_id, []).append(link.other_id)
    if way := way_round(graph, task.id, other.id):
        raise InvalidTask(f"#{task.id} can't come after #{other.id}: {way}.")


def builds_in(workflow: Workflow, stage: str) -> bool:
    """Whether `stage` is where the task's build runs, or waits to: a column with a builder (In progress, on Standard), or
    the column a parent's subtasks go from."""
    column = workflow.column(stage)
    return column is not None and (column.builds or stage == workflow.go)


def is_done(task: Task, workflow: Workflow, landed_work: bool) -> bool:
    """Whether the task counts as landed for those that come after it: it landed (`landed_work`: its work landed, or it had
    nothing to land, as `LandingStatus` says), or it is in its final column with its landing off, or on a workflow that
    never lands (no column that lands), which counts the same."""
    if task.landed or landed_work:
        return True
    column = workflow.column(task.stage)
    never_lands = not task.lands or workflow.landing is None
    return never_lands and column is not None and column.final


def pending(
    links: Iterable[TaskLink], kind: AfterKind | None = None
) -> tuple[int, ...]:
    """The tasks not landed yet among `links`, of `kind` (any kind for None), sorted."""
    return tuple(
        sorted(
            link.other_id
            for link in links
            if not link.landed and (kind is None or link.kind is kind)
        )
    )


def named(ids: Sequence[int], labels: Mapping[int, str | None]) -> str:
    """Each task by its number with its project when known, '#N (acme / web)', joined as a sentence does."""
    each = [
        f"#{task_id} ({labels[task_id]})" if labels.get(task_id) else f"#{task_id}"
        for task_id in ids
    ]
    return each[0] if len(each) == 1 else ", ".join(each[:-1]) + f" and {each[-1]}"


def hold_of(
    task: Task,
    workflow: Workflow,
    links: Sequence[TaskLink],
    labels: Mapping[int, str | None],
    done: bool = False,
) -> AfterHold | None:
    """What holds `task` where it is now, its `links` being the ones it comes after: its build, in a column where it builds,
    while a starts-after link hasn't landed; its landing, in the column that lands, while any link hasn't, unless its
    landing is off or it is `done` already. None otherwise. `labels` name each other task's project."""
    if task.parent_id is not None or task.archived:
        return None
    if workflow.landing is not None and task.stage == workflow.landing:
        if not task.lands or done or not (ids := pending(links)):
            return None
        return AfterHold(AfterKind.LANDS, ids, hold_text(AfterKind.LANDS, ids, labels))
    if builds_in(workflow, task.stage) and (ids := pending(links, AfterKind.STARTS)):
        return AfterHold(
            AfterKind.STARTS, ids, hold_text(AfterKind.STARTS, ids, labels)
        )
    return None


def starts_text(ids: Sequence[int], labels: Mapping[int, str | None]) -> str:
    return f"Waits for {named(ids, labels)} to land"


def lands_text(ids: Sequence[int], labels: Mapping[int, str | None]) -> str:
    return f"Lands after {named(ids, labels)}"


def off_text(task: Task, links: Sequence[TaskLink]) -> str | None:
    """Why the task's lands-after links hold nothing: its landing is off. None otherwise."""
    if task.lands or not pending(links, AfterKind.LANDS):
        return None
    return "Landing is off for this task: its lands-after links hold nothing."


def lift_note(other: int, why: str, lifted: AfterKind | None) -> str:
    """The note on a waiting task when a task it comes after landed (`why` = "landed"), reached its final column with its
    landing off ("done") or on a workflow that never lands ("final"), or was deleted or archived without landing
    ("deleted", "archived"), which cuts the link. `lifted`: what that lets go, when it was the last link holding it."""
    said = {
        "landed": f"#{other} landed",
        "done": f"#{other} is done, with its landing off",
        "final": f"#{other} is done, on a workflow that never lands",
        "deleted": f"#{other} was deleted without landing, which cuts the link to it",
        "archived": f"#{other} was archived without landing, which cuts the link to it",
    }[why]
    if lifted is AfterKind.STARTS:
        return f"{said}: the build starts."
    if lifted is AfterKind.LANDS:
        return f"{said}: it lands now."
    return f"{said}."


def link_note(who: str, task_id: int, other: int, kind: AfterKind) -> str:
    """The note on a task someone linked on your behalf: 'The organisation coordinator linked #N to come after #M.' The other
    task by its number alone: a note is kept once for every reader of the task, some of whom may not see the
    other's project."""
    what = "come after" if kind is AfterKind.STARTS else "land after"
    return f"{who} linked #{task_id} to {what} #{other}."


def unlink_note(who: str, task_id: int, other: int) -> str:
    return f"{who} removed the link that had #{task_id} come after #{other}."


def hold_text(
    kind: AfterKind, ids: Sequence[int], labels: Mapping[int, str | None]
) -> str:
    """What holds a task, naming each task it waits for with its project where `labels` has one ("Waits for #N
    (acme / web) to land"), by its number alone otherwise: the one wording for every reader."""
    return (
        starts_text(ids, labels)
        if kind is AfterKind.STARTS
        else lands_text(ids, labels)
    )


def after_json(after: AfterState) -> dict[str, Any]:
    """A task's links to tasks of any project: the tasks it comes after (`comes_after`), those that come after
    it (`followed_by`), each with its kind, whether it landed, and its title and project (null for a task you can't see);
    what holds it now (`after_hold`: its build, `starts`, or its landing, `lands`, with the tasks it waits for and the
    card's mark), and why its lands-after links hold nothing (`after_off`)."""
    return {
        "comes_after": [link_json(link) for link in after.links],
        "followed_by": [link_json(link) for link in after.before],
        "after_hold": (
            {
                "kind": after.hold.kind.value,
                "ids": list(after.hold.ids),
                "text": after.hold.text,
            }
            if after.hold
            else None
        ),
        "after_off": after.off,
    }


def link_json(link: LinkView) -> dict[str, Any]:
    """`project_id`, the other task's project, is what a reader's board narrows its title and project by."""
    return {
        "id": link.other_id,
        "kind": link.kind.value,
        "landed": link.landed,
        "title": link.title,
        "project": link.project,
        "project_id": link.project_id,
    }


def link_seen(link: dict[str, Any], sees: Callable[[int], bool]) -> dict[str, Any]:
    """A link (as `link_json` gives it) as a reader may read it: a task in a project they don't see keeps its
    number, kind and whether it landed, never its title or project."""
    if link["project_id"] is not None and sees(link["project_id"]):
        return link
    return {**link, "title": None, "project": None, "project_id": None}


def links_seen(entry: dict[str, Any], sees: Callable[[int], bool]) -> dict[str, Any]:
    """A task (or `after_json`) with each of its links as the reader may read it, and what holds it written again from
    the projects they see: a task they can't see by its number alone ("Waits for #N to land")."""
    if not entry.get("comes_after") and not entry.get("followed_by"):
        return entry
    comes_after = [link_seen(link, sees) for link in entry.get("comes_after", [])]
    hold = entry.get("after_hold")
    if hold is not None:
        labels = {link["id"]: link["project"] for link in comes_after}
        hold = {**hold, "text": hold_text(AfterKind(hold["kind"]), hold["ids"], labels)}
    return {
        **entry,
        "comes_after": comes_after,
        "followed_by": [link_seen(link, sees) for link in entry.get("followed_by", [])],
        **({"after_hold": hold} if "after_hold" in entry else {}),
    }
