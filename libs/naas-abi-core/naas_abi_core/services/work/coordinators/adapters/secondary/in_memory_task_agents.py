import dataclasses

from naas_abi_core.services.work.board.domain.models import WORK
from naas_abi_core.services.work.coordinators.domain.models import (
    NOT_ITS_RUN,
    ActionRefused,
    ColumnView,
    CreatedTask,
    TaskView,
)

# The workflow a new task follows here: Standard's columns, of which a coordinator creates in the first three.
STANDARD = (
    ColumnView("incoming", "Incoming"),
    ColumnView("scoping", "Scoping", split=True),
    ColumnView("ready", "Ready"),
    ColumnView("in_progress", "In progress"),
    ColumnView("review", "Review"),
    ColumnView("security", "Security"),
    ColumnView("qa", "QA", pull_request=True),
    ColumnView("done", "Done", lands=True, final=True),
)
CREATES_IN = 3
ALLOWED = "Incoming, Scoping or Ready (incoming, scoping, ready)"


def _spelled(name: str) -> str:
    return " ".join(name.lower().replace("_", " ").replace("-", " ").split())


def _column(wanted: str | None) -> ColumnView:
    """The column a coordinator's new task goes to, as the board's `coordinator_column` finds it on Standard: Incoming
    by default, else one of the first three by id or label whatever separates its words."""
    text = (wanted or "").strip()
    if not text:
        return STANDARD[0]
    found = next(
        (c for c in STANDARD if _spelled(text) in (_spelled(c.id), _spelled(c.label))),
        None,
    )
    if found is None:
        raise ActionRefused(
            f"Standard has no column {text!r}: a coordinator creates tasks in {ALLOWED}."
        )
    if STANDARD.index(found) >= CREATES_IN:
        raise ActionRefused(
            f"A coordinator creates tasks in {ALLOWED} on Standard, not in {found.label}: the owner moves them on."
        )
    return found


class InMemoryTaskAgents:
    """Tasks as given, each act recorded in `done` as `(op, *args)`. `sessions`: what each agent session shows (its
    open request and latest events), by agent session id; `refuse` makes an op (by name) refuse with that reason;
    `closed_pulls` the pull request closed on the forge of each task, by number. The projects are those of its tasks
    and `projects`; their new tasks follow Standard, and get ids from 1001."""

    def __init__(
        self,
        tasks: list[TaskView] | None = None,
        sessions: dict[str, str] | None = None,
        projects: tuple[int, ...] = (),
    ) -> None:
        self.tasks = {task.id: task for task in tasks or []}
        self.projects = {task.project_id for task in self.tasks.values()} | set(
            projects
        )
        self.sessions = dict(sessions or {})
        self.refuse: dict[str, str] = {}
        self.done: list[tuple] = []
        self.notes: dict[int, list[tuple[str, str]]] = {}
        self.closed_pulls: dict[
            int, int
        ] = {}  # by task, its pull request closed on the forge
        self.links: dict[
            int, dict[int, bool]
        ] = {}  # by task, the tasks it comes after: lands-after or not
        self.created: dict[str, CreatedTask] = {}  # by idempotency key
        self._next = 1000

    async def task(self, task_id: int) -> TaskView | None:
        return self.tasks.get(task_id)

    async def session(self, session_id: str, events: int) -> str:
        self._check("session")
        if session_id not in self.sessions:
            raise ActionRefused(f"No agent session {session_id} any more.")
        return "\n".join(self.sessions[session_id].splitlines()[-events:])

    async def answer(self, session_id: str, request_id: str, answer: str) -> None:
        self._act("answer", session_id, request_id, answer)

    async def tell(self, session_id: str, text: str) -> bool:
        self._act("tell", session_id, text)
        return True

    async def remind(self, task_id: int, run_id: str) -> None:
        self._act("remind", task_id, self._run(task_id, run_id))

    async def restart(self, task_id: int, agent: str) -> None:
        self._act("restart", self._task(task_id).id, agent)

    async def resume(self, task_id: int, run_id: str) -> None:
        self._act("resume", task_id, self._run(task_id, run_id))

    async def note(self, task_id: int, author: str, body: str) -> None:
        self._act("note", self._task(task_id).id, author, body)
        self.notes.setdefault(task_id, []).append((author, body))

    async def subtask(
        self,
        parent_id: int,
        title: str,
        description: str,
        after: tuple[int, ...],
        who: str,
    ) -> int:
        self._act("subtask", self._task(parent_id).id, title, description, after, who)
        self._next += 1
        return self._next

    async def move(self, task_id: int, column: str, expect: str, who: str) -> None:
        task = self._task(task_id)
        if task.stage != expect:
            raise ActionRefused(f"#{task_id} is no longer in {task.label(expect)}.")
        target = task.column(column)
        if (
            column not in task.moves
            or target is None
            or target.lands
            or target.final
            or target.pull_request
        ):
            raise ActionRefused(f"Agents may not move #{task_id} to {column}.")
        self._act("move", task_id, column, expect, who)
        self.tasks[task_id] = dataclasses.replace(task, stage=column, moves=())

    async def retry_landing(self, task_id: int) -> None:
        task = self._task(task_id)
        column = task.column(task.stage)
        if task.held:
            raise ActionRefused(
                f"#{task_id} is held, a hold only the owner lifts: {task.held}"
            )
        if (
            column is None
            or not column.lands
            or not task.lands
            or task.landing in ("landing", "landed", "discarding", "discarded")
        ):
            raise ActionRefused(f"#{task_id} doesn't land now.")
        self._act("retry_landing", task_id)
        self.tasks[task_id] = dataclasses.replace(
            task, landing="landing", landing_error=None
        )

    async def reopen_pull(self, task_id: int) -> int:
        self._task(task_id)
        if task_id not in self.closed_pulls:
            raise ActionRefused(
                f"#{task_id} has no pull request closed on the forge to reopen."
            )
        self._act("reopen_pull", task_id)
        return self.closed_pulls.pop(task_id)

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
        self._check("new_task")
        if idempotency_key is not None and idempotency_key in self.created:
            made = self.created[idempotency_key]
            if self.tasks[made.task_id].project_id != project_id:
                raise ActionRefused(
                    f"That key made #{made.task_id}, a task of another project."
                )
            return made
        if project_id not in self.projects:
            raise ActionRefused(f"No project {project_id}.")
        if not title.strip():
            raise ActionRefused("A title needs at least one character.")
        found = _column(column)
        self._act("new_task", project_id, title.strip(), description, found.id, who)
        self._next += 1
        self.tasks[self._next] = TaskView(
            self._next, project_id, title.strip(), found.id, STANDARD, owner_id=owner
        )
        self.notes[self._next] = [
            ("coordinator", f"Added by {who[:1].lower()}{who[1:]}.")
        ]
        created = CreatedTask(self._next, title.strip(), found.label)
        if idempotency_key is not None:
            self.created[idempotency_key] = created
        return created

    async def made_with(self, idempotency_key: str) -> tuple[int, CreatedTask] | None:
        made = self.created.get(idempotency_key)
        if made is None:
            return None
        view = self.tasks[made.task_id]
        column = next((c for c in STANDARD if c.id == view.column), None)
        label = column.label if column is not None else made.column
        return view.project_id, CreatedTask(made.task_id, made.title, label)

    async def link(self, task_id: int, other_id: int, lands: bool, who: str) -> bool:
        """Links as `TaskOrder.add` does, refusing what its rules refuse most often: itself, a subtask, an archived or
        unknown task, an 11th link, and a loop (without the way round)."""
        task, other = self._task(task_id), self._task(other_id)
        if task.id == other.id:
            raise ActionRefused(f"#{task.id} can't come after itself.")
        for side in (task, other):
            if side.parent_id is not None:
                raise ActionRefused(
                    f"#{side.id} is a subtask of #{side.parent_id}: link #{side.parent_id} instead."
                )
            if side.archived:
                raise ActionRefused(f"#{side.id} is archived.")
        mine = self.links.setdefault(task.id, {})
        if mine.get(other.id) is lands:
            return False  # the same link already: nothing changes, nothing is noted, as `TaskOrder.link` does
        if other.id not in mine and len(mine) >= 10:
            raise ActionRefused(
                f"#{task.id} comes after 10 tasks already, the most a task comes after."
            )
        if self._after(other.id, task.id):
            raise ActionRefused(
                f"#{task.id} can't come after #{other.id}: #{other.id} comes after #{task.id}."
            )
        self._act("link", task.id, other.id, lands, who)
        mine[other.id] = lands
        what = "land after" if lands else "come after"
        self.notes.setdefault(task.id, []).append(
            (WORK, f"{who} linked #{task.id} to {what} #{other.id}.")
        )
        return True

    async def unlink(self, task_id: int, other_id: int, who: str) -> bool:
        task = self._task(task_id)
        if other_id not in self.links.get(task.id, {}):
            return False
        self._act("unlink", task.id, other_id, who)
        del self.links[task.id][other_id]
        self.notes.setdefault(task.id, []).append(
            (
                WORK,
                f"{who} removed the link that had #{task.id} come after #{other_id}.",
            )
        )
        return True

    def _after(self, task_id: int, other_id: int) -> bool:
        """Whether `task_id` comes after `other_id`, through any links."""
        seen, todo = set(), [task_id]
        while todo:
            current = todo.pop()
            if current == other_id:
                return True
            if current not in seen:
                seen.add(current)
                todo.extend(self.links.get(current, {}))
        return False

    def _task(self, task_id: int) -> TaskView:
        if task_id not in self.tasks:
            raise ActionRefused(f"No task #{task_id}.")
        return self.tasks[task_id]

    def _run(self, task_id: int, run_id: str) -> str:
        if all(session.id != run_id for session in self._task(task_id).sessions):
            raise ActionRefused(NOT_ITS_RUN.format(run=run_id, task=task_id))
        return run_id

    def _check(self, op: str) -> None:
        if op in self.refuse:
            raise ActionRefused(self.refuse[op])

    def _act(self, op: str, *args) -> None:
        self._check(op)
        self.done.append((op, *args))
