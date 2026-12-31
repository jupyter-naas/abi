"""Ports of the board domain. Adapters in `adapters/`, shared tests in `adapters/contracts/`.

The board of a workspace reads each collection project by project: no port reads every task of the platform. Task ids
are unique on the platform, so a task, a note's task or a link's other task is named by its id alone."""

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Protocol, runtime_checkable

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.board.domain.models import (
    AgentChoice,
    AgentLink,
    AgentSecret,
    Built,
    EventKind,
    FiledAtOnce,
    FileUpload,
    LineComment,
    NoteKind,
    ProposedTask,
    Retarget,
    Retargeted,
    SecretMasks,
    SubtaskDraft,
    Task,
    TaskEvent,
    TaskFile,
    TaskLink,
    TaskNote,
    TaskWork,
    Upload,
    Workflow,
    WorkflowSettings,
)


class TaskRepository(Protocol):
    """Tasks, each with the version it was read at (`Task.version`). A save refuses a task changed since it was read
    (`TaskChanged`), and so does a save of a task whose family is being changed by another writer. Saving several tasks
    of one family (a parent and its subtasks) shows them all changed at once, or none: a reader never sees half of it."""

    async def add(
        self,
        project_id: int,
        title: str,
        description: str,
        links: tuple[str, ...],
        stage: str,
        rank: float,
        now: datetime,
        agent: AgentLink | None = None,
        choices: Mapping[str, AgentChoice] | None = None,
        *,
        target: str | None = None,
        lands: bool = True,
        workflow_id: int | None = None,
        new_branch: bool = False,
        new_from: str | None = None,
        schedule_id: int | None = None,
        scheduled_for: datetime | None = None,
        from_task_id: int | None = None,
        owner_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> Task:
        """`new_branch`: `target` names a branch the task makes from `new_from` when its build starts. `schedule_id` and
        `scheduled_for`: the schedule that made it, and the due time it was made for (unique together). `from_task_id`:
        the task whose agent made it, kept once that task is deleted. `owner_id`: the principal it belongs to.
        `idempotency_key`: the work that made it. Raises TaskExists with the task made already with that key, or by that
        schedule for that due time, and InvalidTask when the agent works on another task."""
        ...

    async def add_subtasks(
        self,
        parent: Task,
        drafts: Sequence[SubtaskDraft],
        stage: str,
        ranks: Sequence[float],
        now: datetime,
        replacing: Sequence[int] = (),
        workflow_id: int | None = None,
        owner_id: str | None = None,
    ) -> list[Task]:
        """Deletes the tasks `replacing`, then adds the drafts as subtasks of `parent`, owned by `owner_id`, in its
        project, on `workflow_id`, in `stage` at `ranks`, each after the existing siblings it names and the drafts it
        points to: all of it, or nothing, for every reader. Raises TaskNotFound when a draft comes after a task that
        doesn't exist."""
        ...

    async def save_many(
        self, tasks: Sequence[Task], op: str | None = None
    ) -> list[Task]:
        """Saves all of them, or none, and returns them as saved, with their new versions. With `op`, each one's
        `<op>@<version read>` goes into its `stage_ops`: the history events written for the change with that op are real
        from then on. Raises TaskChanged when one was saved since it was read (`won` names the stage op saved in
        between, if one was), TaskNotFound when one is gone, InvalidTask when an agent it takes works on another task."""
        ...

    async def get(self, task_id: int) -> Task | None: ...

    async def of_agent(self, agent: AgentLink) -> Task | None:
        """The task the agent is linked to, archived or not (an agent is linked to one at most), without reading the
        others."""
        ...

    async def of_project(self, project_id: int) -> list[Task]:
        """Every task of the project, archived ones included."""
        ...

    async def last_rank(
        self, project_id: int, stage: str, but: Sequence[int] = ()
    ) -> float | None:
        """The highest rank among the project's tasks on the board in that column, whatever their workflow, without
        the tasks `but`; None for no such task. Archived ones don't count."""
        ...

    async def of_family(self, task_id: int) -> list[Task]:
        """The task and its subtasks, archived ones included, without reading the rest of its project; [] for a task
        that does not exist."""
        ...

    async def made_by(self, schedule_id: int, scheduled_for: datetime) -> Task | None:
        """The task the schedule made for that due time, archived or not, or None."""
        ...

    async def with_key(self, idempotency_key: str) -> Task | None:
        """The task made with that idempotency key, archived or not, or None."""
        ...

    async def delete(self, task_id: int) -> None: ...

    async def delete_many(self, task_ids: Sequence[int]) -> None:
        """Deletes them all, subtasks before their parent. The tasks that came after them don't anymore."""
        ...


class TaskNoteRepository(Protocol):
    async def add(
        self,
        project_id: int,
        task_id: int,
        author: str,
        kind: NoteKind,
        body: str,
        now: datetime,
        from_task_id: int | None = None,
        comments: Sequence[LineComment] = (),
        by: Actor | None = None,
        key: str | None = None,
    ) -> TaskNote:
        """The note with its `comments`, kept in the order given, or none of them. `by`: the person who wrote a note
        signed "you". `key`: the idempotency key of the call that writes it (`of_key` finds it)."""
        ...

    async def of_key(self, task_id: int, key: str) -> TaskNote | None:
        """The task's note written with this idempotency key, if any."""
        ...

    async def of_task(self, task_id: int) -> list[TaskNote]:
        """Oldest first."""
        ...

    async def of_project(self, project_id: int) -> list[TaskNote]:
        """Every note of the project's tasks, oldest first."""
        ...

    async def delete_task(self, task_id: int) -> None:
        """Forgets every note of the task."""
        ...


class TaskEventRepository(Protocol):
    """Each task's history: its moves, edits, archives and landings by hand, with who made them. Adapters in
    `adapters/secondary/`, shared tests in `adapters/contracts/task_event_repository_contract.py`.

    An event written with a change of its task (`TaskEvent.op`) is created once: writing it again for the same op and
    task version keeps the one stored. Reads give every stored event, in flight and orphans included: the board keeps
    the real ones (see `TaskEvent`)."""

    async def add(
        self,
        project_id: int,
        task_id: int,
        kind: EventKind,
        author: str,
        at: datetime,
        by: Actor | None = None,
        source: str | None = None,
        target: str | None = None,
        field: str | None = None,
    ) -> TaskEvent:
        """An event recorded on its own, real at once, after every event of the task before it."""
        ...

    async def add_many(self, events: Sequence[TaskEvent]) -> list[TaskEvent]:
        """Each event as stored (their own ids are ignored), in order. An event with an op is created once per op, task
        version and place in `events`: the one stored already is returned for it, unmarked real until `mark_real`."""
        ...

    async def mark_real(self, task_id: int, entries: Sequence[str]) -> None:
        """Marks real the events of the task written for these `<op>@<version>` entries: safe to repeat."""
        ...

    async def of_task(self, task_id: int) -> list[TaskEvent]:
        """Oldest first."""
        ...

    async def of_tasks(self, task_ids: Collection[int]) -> list[TaskEvent]:
        """The events of those tasks only, oldest first: the board's, without reading every archived task's."""
        ...

    async def of_op(self, task_id: int, op: str) -> list[TaskEvent]:
        """The task's events written for the change `op`, at any task version, oldest first."""
        ...

    async def set_head(self, task_id: int, event_id: str, head: str) -> bool:
        """Records the head commit of the round the event opened (`TaskEvent.head`), once: False, and nothing
        changes, for an event that is gone, of another task, or that has a head already."""
        ...

    async def unsettled(self, project_id: int) -> list[TaskEvent]:
        """The project's events not marked real yet, oldest first: what the sweep looks at."""
        ...

    async def delete(self, task_id: int, event_ids: Sequence[str]) -> None:
        """Forgets these events of the task; nothing for one that is gone."""
        ...

    async def delete_task(self, task_id: int) -> None:
        """Forgets every event of the task."""
        ...


class TaskFileRepository(Protocol):
    """The files attached to tasks, with their contents. Adapters in `adapters/secondary/`, shared tests in
    `adapters/contracts/task_file_repository_contract.py`."""

    async def add(
        self,
        project_id: int,
        task_id: int,
        uploads: Sequence[FileUpload],
        now: datetime,
        by: str,
    ) -> list[TaskFile]:
        """Stores every upload under the name it has (the board cleaned it), or none of them."""
        ...

    async def of_task(self, task_id: int) -> list[TaskFile]:
        """In the order they were added."""
        ...

    async def of_project(self, project_id: int) -> list[TaskFile]:
        """Every file of the project's tasks, in the order they were added: never their contents."""
        ...

    async def get(self, file_id: int) -> TaskFile | None:
        """One file's metadata, or None for a file that doesn't exist."""
        ...

    async def read(
        self, file_id: int, offset: int = 0, size: int | None = None
    ) -> bytes | None:
        """The file's contents from `offset`, `size` bytes at most (all of the rest without it); empty past its end.
        None for a file that doesn't exist."""
        ...

    async def delete(self, file_id: int) -> None:
        """Forgets the file and its contents; nothing for a file that doesn't exist."""
        ...

    async def delete_task(self, task_id: int) -> None:
        """Forgets every file of the task."""
        ...

    # Agents' uploads: their chunks wait next to the files' contents, never in memory, until they commit.

    async def stage(self, upload: Upload) -> None:
        """Keeps the upload, with room for each of its files' declared bytes and none received yet."""
        ...

    async def upload(self, upload_id: str) -> Upload | None:
        """The upload, with how much of each file was received; None for one that doesn't exist (any more)."""
        ...

    async def uploads(self, agent: AgentLink) -> list[Upload]:
        """The uploads the agent started, oldest first."""
        ...

    async def idle_uploads(
        self, project_id: int, since: datetime | None = None
    ) -> list[Upload]:
        """The project's uploads untouched since `since`, oldest first; every one of them without it."""
        ...

    async def write_chunk(
        self, upload_id: str, index: int, offset: int, data: bytes, now: datetime
    ) -> bool:
        """Stages `data` in file `index` of the upload at `offset`, which must be where that file's received bytes end,
        with the file's declared size left for it, and marks the upload touched `now`. False, with nothing written, when
        they aren't, or for an upload or a file that doesn't exist."""
        ...

    async def read_staged(
        self, upload_id: str, index: int, offset: int, size: int
    ) -> bytes | None:
        """`size` bytes at most of what file `index` of the upload received, from `offset`; empty past it. None for an
        upload or a file that doesn't exist."""
        ...

    async def commit(
        self,
        upload_id: str,
        task_id: int,
        names: Sequence[str],
        replacing: Sequence[int],
        now: datetime,
        by: str,
    ) -> list[TaskFile] | None:
        """Forgets the files `replacing`, adds each file of the upload to the task under the name `names` gives it, in
        order, with its staged bytes, and drops the upload, which goes last: a commit stopped half way can be repeated.
        None, with nothing changed, for an upload that doesn't exist (any more)."""
        ...

    async def drop(self, upload_id: str) -> None:
        """Forgets the upload and what it staged; nothing for one that doesn't exist."""
        ...


class ArchiveRules(Protocol):
    """What archiving needs to know about a task's landing. The board knows nothing of landings itself."""

    async def refusal(self, task_id: int) -> str | None:
        """Why you can't archive the task right now (its landing is still running), or None."""
        ...

    async def auto_archivable(self, task_id: int) -> bool:
        """Whether the work service may archive the task by itself: it is `finished`, and its sandbox and files are not
        the only copy of its work (it finished in a project with no repository): a person archives that one."""
        ...

    async def finished(self, task_id: int) -> bool:
        """Whether nothing of the task's work waits: it landed, had nothing to land, or its work was discarded. Such a
        subtask leaves with its parent when a person archives that one."""
        ...


class TargetRules(Protocol):
    """What choosing a task's branch needs to know about its builds. The board knows nothing of builds itself."""

    async def refusal(self, task_id: int) -> str | None:
        """Why the task's branch can't change right now (its build is cutting its checkout from it), or None."""
        ...

    async def refusals(
        self, task_ids: Iterable[int], project_ids: Iterable[int]
    ) -> dict[int, str]:
        """`refusal` for each of these tasks, by id, in one read of each of `project_ids`, their projects: only the
        tasks refused are in it."""
        ...

    async def landing(self, task_id: int) -> str | None:
        """Why the task's branch can't change right now because its work is landing, about to land, or being
        discarded, or None."""
        ...

    async def landed(self, task_id: int) -> bool:
        """Whether its latest landing landed: true from the moment it is recorded, before the board hears it."""
        ...

    async def built(self, task_id: int) -> Built | None:
        """Where the task's latest build worked: `Built(branch)` for a checkout of its own, on `branch`; `Built()` for
        the project's checkout; None for a task never built, or whose build never cut its checkout. A task that built on
        a branch takes subtasks from then on: that branch becomes its family branch."""
        ...


class Retargets(Protocol):
    """How a started task's work moves onto another branch to land on: what holds its repository checks that the work
    can land there and remembers it, and its sessions follow once the board saved it. The board knows nothing of git,
    nor of sessions. Adapters in `adapters/secondary/`, shared tests in `adapters/contracts/retargets_contract.py`."""

    async def check(self, change: Retarget) -> Retargeted:
        """Asks what holds the task's repository: the branch must hold where each of its work branches started, and what
        its subtasks landed; a branch only a remote has gets a local one, and with `create` a new one is made. Then its
        work branches remember the new branch. Raises InvalidTask with the reason, or that it did not answer."""
        ...

    async def undo(self, change: Retarget, done: Retargeted) -> None:
        """Puts back what `check` wrote, for a change the board refused after it. Never raises."""
        ...

    async def record(self, change: Retarget, done: Retargeted) -> None:
        """The board is saving the change, under its lock: the task's sessions say they land on `done.base`, so their
        briefs, reviews and next landing read it. Takes no lock that anything holds while waiting for the board."""
        ...

    async def follow(self, change: Retarget, done: Retargeted) -> None:
        """The board saved the change and let go of its lock: the task's latest landing that didn't land says
        `done.base`, so its landing agent and the Done box read it."""
        ...


class ColumnSessions(Protocol):
    """Which agents of a task's column the work service started during its stay there, as the runs domain records their
    sessions (through an adapter): what the votes of several agents per column wait for. Adapters in
    `adapters/secondary/`, shared tests in `adapters/contracts/column_sessions_contract.py`."""

    async def started(self, task: Task) -> dict[str, bool]:
        """The agents started for the task's column (`task.stage`) since the task entered it (`task.stage_since`), by
        agent id: whether each one's session is live (starting, running or waiting at a prompt). One whose session failed
        to start, exited or was stopped isn't. An agent still live from an earlier stay counts as live until it stops.
        Agents you linked by hand aren't counted."""
        ...

    async def started_of(self, tasks: Sequence[Task]) -> dict[int, dict[str, bool]]:
        """`started` for each of these tasks, by id, in one read."""
        ...


class BoardSettings(Protocol):
    """The board settings of one workspace."""

    async def load(self) -> WorkflowSettings:
        """The workspace's saved settings; the platform's defaults until it saves any; the built-in defaults until the
        platform saves its own."""
        ...

    async def save(self, settings: WorkflowSettings) -> WorkflowSettings:
        """Saves the workspace's settings, and returns them with their new version. Raises SettingsChanged when they
        were saved since `settings` was read (`settings.version`; 0 saves over whatever is stored)."""
        ...

    async def save_defaults(self, settings: WorkflowSettings) -> None:
        """Saves the platform's defaults, which every workspace without settings of its own reads."""
        ...


class WorkflowSource(Protocol):
    """The workflows tasks follow, as the board runs them: the workflows domain's, through an adapter. Adapters in
    `adapters/secondary/`, shared tests in `adapters/contracts/workflow_source_contract.py`."""

    async def workflows(self) -> list[Workflow]:
        """Every workflow, oldest first."""
        ...

    async def project_workflow(self, project_id: int) -> int | None:
        """The workflow the project's new tasks follow; None for a project that has none yet."""
        ...

    async def standard(self) -> Workflow | None:
        """Standard, whose send-back limit the board's settings show: the workflow editor sets each workflow's own.
        None before it is seeded."""
        ...

    async def standard_family(self) -> frozenset[int]:
        """The ids of the workflows seeded from Standard: Standard, its copies, and the subtask workflows they name.
        Empty before seeding."""
        ...


class ProjectDirectory(Protocol):
    """What the board needs to know about projects: the board is the board of one workspace."""

    async def ids(self) -> list[int]:
        """The ids of the board's projects: the projects of its workspace."""
        ...

    async def exists(self, project_id: int) -> bool:
        """Whether the project is one of the board's."""
        ...

    async def is_git(self, project_id: int) -> bool:
        """Whether the project's repository is a git repository, as what holds it says. Raises ConnectionError, saying
        why, when it doesn't answer."""
        ...


class Landings(Protocol):
    """Landing a task's branch, for `work task land` (the runs domain, through an adapter). Adapters in
    `adapters/secondary/`, shared tests in `adapters/contracts/landings_contract.py`."""

    async def land(self, task_id: int, agent: AgentLink) -> None:
        """`agent` asks to land its task again, in the background. Raises InvalidTask with the reason it can't (an
        agent you linked by hand can't), TaskNotFound for an unknown task."""
        ...


class LandingStatus(Protocol):
    """Where tasks' work stands, as the runs domain records it (through an adapter): each one's build branch, its
    latest landing, and whether it landed. Adapters in `adapters/secondary/`, shared tests in
    `adapters/contracts/landing_status_contract.py`."""

    async def of(
        self, tasks: Sequence[Task], lands: Mapping[int, str | None]
    ) -> dict[int, TaskWork]:
        """Each task's work, by id. `lands` holds the column that lands on each task's workflow (Done, on Standard), by
        task id: None for a workflow whose tasks never land. A task in that column has landed once its branch landed, or
        when it had nothing to land: it was never built on a branch of its own, and no landing was tried."""
        ...


class ProjectSecrets(Protocol):
    """The values of the secrets a project's agents get, as the secrets domain resolves them (through an adapter): what
    the board refuses in an agent's description, note or plan. Adapters in `adapters/secondary/`, shared tests in
    `adapters/contracts/project_secrets_contract.py`."""

    async def masks(self, project_id: int) -> list[SecretMasks]:
        """Each secret the project's agents get, one per name, with the strings that count as its value. Empty for a
        project without secrets or one that doesn't exist. A secret that can't be opened is left out, and logged by
        name: no agent can get it now."""
        ...


class AgentTaskHandler(Protocol):
    async def handle(self, session_id: str, op: str, args: dict) -> dict: ...


class AgentTaskServer(Protocol):
    """The service side of `work task`: requests from agents' sessions."""

    async def serve_agent_tasks(self, handler: AgentTaskHandler) -> None: ...


class AgentTaskClient(Protocol):
    """The agent side: forwards `work task` requests of one agent session. Raises TaskError kinds."""

    async def request(self, op: str, args: dict) -> dict: ...


class TaskSecrets(Protocol):
    """The secrets a project's agents may use, from the secrets domain (through an adapter). Adapters in
    `adapters/secondary/`, shared tests in `adapters/contracts/task_secrets_contract.py`. No message holds a value."""

    async def available(self, project_id: int) -> list[AgentSecret]:
        """One secret per name, by name, without values: none for a project unknown to the secrets domain."""
        ...

    async def values(self, project_id: int, names: Sequence[str]) -> dict[str, str]:
        """The values of the named secrets, in the order asked, and no others. Raises InvalidTask naming the names the
        project doesn't have and those it has, or why a value can't be handed out."""
        ...

    async def record_use(
        self,
        project_id: int,
        names: Sequence[str],
        task_id: int,
        stage: str,
        session_id: str,
    ) -> None:
        """One use of each named secret, by that task in that stage, from that agent session. Raises InvalidTask."""
        ...


@runtime_checkable
class TaskProposals(Protocol):
    """Where an agent's `work task new` goes when the project coordinator of its session's owner is on: a proposal that
    coordinator settles, filing it in Incoming, folding it into a task, making it a subtask or dropping it."""

    async def made_from(self, origin_id: int) -> int:
        """Proposals made from that task that became no task of their own: the cap of tasks from one task counts them."""
        ...

    async def propose(self, draft: ProposedTask) -> int | None:
        """Keeps it for the project coordinator of its session's owner when that coordinator is on: its number. None
        when it is off, or the session has no owner: nothing is kept, and the board files the task as before."""
        ...

    async def hand_over(self, proposal_id: int) -> FiledAtOnce | None:
        """Puts it in the coordinator's chat and wakes the coordinator with it. When the coordinator can't start, files it
        in Incoming at once and says so."""
        ...


class TaskLinks(Protocol):
    """The links of tasks that come after other tasks, across projects and workspaces: one per pair of tasks, with its
    kind, and when the other was seen to land. A task's own links are kept together, at most `MAX_TASK_LINKS`. Adapters
    in `adapters/secondary/`, shared tests in `adapters/contracts/task_links_contract.py`."""

    async def of_project(self, project_id: int) -> list[TaskLink]:
        """The links of the project's tasks to the tasks they come after, by task then by the task it comes after."""
        ...

    async def to_project(self, project_id: int) -> list[TaskLink]:
        """The links of tasks of any project to the project's tasks, by task then by the task it comes after."""
        ...

    async def of_task(self, task_id: int) -> list[TaskLink]:
        """The links of the tasks `task_id` comes after, by their number."""
        ...

    async def to_task(self, other_id: int) -> list[TaskLink]:
        """The links of the tasks that come after `other_id`, of any project, by their number."""
        ...

    async def touching(self, task_id: int) -> list[TaskLink]:
        """The links of `task_id` either way: those of the tasks it comes after, then those of the tasks that come after
        it, by task then by the task it comes after."""
        ...

    async def put(
        self, link: TaskLink, project_id: int, other_project_id: int
    ) -> TaskLink:
        """Adds the link of a task of `project_id` to a task of `other_project_id`, or replaces the one between the same
        two tasks (another kind). Raises InvalidTask when the task comes after `MAX_TASK_LINKS` others already."""
        ...

    async def remove(self, task_id: int, other_id: int) -> TaskLink | None:
        """Removes the link, and returns it; None when there was none."""
        ...

    async def mark_landed(self, other_id: int, at: datetime) -> list[TaskLink]:
        """Records that `other_id` landed, at `at`, on each link to it that didn't know yet: those links, as they are now.
        The others stay as they were."""
        ...

    async def cut(self, other_id: int) -> list[TaskLink]:
        """Removes every link to `other_id` (it left without landing), and returns them."""
        ...

    async def delete_task(self, task_id: int) -> None:
        """Removes the links of the tasks `task_id` comes after: the task is deleted."""
        ...


class ProjectLabels(Protocol):
    """How a task's project is named next to its number: "acme / web", its workspace and itself, read from the
    projects domain through an adapter. Adapters in `adapters/secondary/`, shared tests in
    `adapters/contracts/project_labels_contract.py`."""

    async def labels(self) -> dict[int, str]:
        """The label of every project the board knows, by project id."""
        ...
