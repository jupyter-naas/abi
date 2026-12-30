"""Ports of the coordinators domain. Adapters in `adapters/`, shared tests in `adapters/contracts/`."""

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from naas_abi_core.services.work.coordinators.domain.models import (
    BoardView,
    CoordinatorConfig,
    CoordinatorKey,
    CoordinatorLaunch,
    CoordinatorSession,
    CoordinatorSettings,
    CoordinatorThread,
    CreatedTask,
    EntryKind,
    Launched,
    LogEntry,
    LogTally,
    NewEntry,
    NewThread,
    Place,
    Reason,
    Recipe,
    RoutedWait,
    SeenAgent,
    TaskMark,
    TaskView,
)


@runtime_checkable
class CoordinatorSessions(Protocol):
    """One session per coordinator's main chat, and one per thread. Shared tests in
    `adapters/contracts/coordinator_sessions_contract.py`."""

    async def get(
        self, key: CoordinatorKey, thread: int | None = None
    ) -> CoordinatorSession | None:
        """Its main session (`thread` None) or one thread's. None before it ever started."""
        ...

    async def all(self) -> list[CoordinatorSession]:
        """Every one, threads' included, by key, the main session before its threads', threads by id."""
        ...

    async def save(self, session: CoordinatorSession) -> None:
        """Replaces the one of its key and thread: one at a time."""
        ...


@runtime_checkable
class CoordinatorSettingsStore(Protocol):
    """Settings -> Coordinators, and each coordinator's own. Shared tests in
    `adapters/contracts/coordinator_settings_contract.py`."""

    async def settings(self) -> CoordinatorSettings:
        """The defaults before anything was chosen."""
        ...

    async def save_settings(
        self, settings: CoordinatorSettings, if_version: int | None = None
    ) -> None:
        """With `if_version`, only over that stored version (0: none stored yet), else raises SettingsChanged."""
        ...

    async def config(self, key: CoordinatorKey) -> CoordinatorConfig:
        """Switched off, inheriting the default recipe, before anything was chosen."""
        ...

    async def configs(self) -> list[CoordinatorConfig]:
        """Every coordinator anything was chosen for, by key."""
        ...

    async def save_config(
        self, config: CoordinatorConfig, if_version: int | None = None
    ) -> None:
        """With `if_version`, only over that stored version (0: none stored yet), else raises SettingsChanged."""
        ...


@runtime_checkable
class CoordinatorReasons(Protocol):
    """What woke each coordinator, waiting to be sent to it, oldest first. Shared tests in
    `adapters/contracts/coordinator_reasons_contract.py`. A thread's wait apart from its coordinator's main session's."""

    async def add(
        self,
        key: CoordinatorKey,
        text: str,
        thread: int | None = None,
        task_id: int | None = None,
        message: bool = False,
    ) -> Reason:
        """Keeps the task it is about and whether it is a message: what picks the next one to go in."""
        ...

    async def pending(
        self, key: CoordinatorKey, thread: int | None = None
    ) -> list[Reason]:
        """Its main session's reasons (`thread` None), or one thread's, oldest first."""
        ...

    async def counts(self) -> dict[CoordinatorKey, int]:
        """How many reasons each coordinator's main session has waiting, in one read: none, not listed."""
        ...

    async def remove(self, reason_id: int) -> None:
        """Gone already is fine."""
        ...

    async def clear(self, key: CoordinatorKey, thread: int | None = None) -> None:
        """Drops every reason of its main session (`thread` None) or of one thread: switched off, stopped, ended."""
        ...


@runtime_checkable
class CoordinatorPlaces(Protocol):
    """Projects and workspaces of one organisation, as coordinators cover them: a place is the same for every person,
    and each person's coordinator of it has it with its own key. Shared tests in
    `adapters/contracts/coordinator_places_contract.py`."""

    @property
    def organisation_id(self) -> str:
        """The one organisation these places are in."""
        ...

    async def place(self, key: CoordinatorKey) -> Place:
        """The place of `key`, holding `key` itself (its person too). Raises LookupError for an unknown project or
        workspace, or another organisation."""
        ...

    async def places(self, person: str) -> list[Place]:
        """The organisation coordinator's, every workspace's, then every project's, each keyed for `person`. The
        organisation's leaves its instructions out (empty): only `place(organisation)`, which a start reads, holds
        them."""
        ...


@runtime_checkable
class CoordinatorModels(Protocol):
    """Recipes checked as stage recipes are, against what the workspace offers. Shared tests in
    `adapters/contracts/coordinator_models_contract.py`."""

    async def check_recipe(self, recipe: Recipe) -> Recipe:
        """The recipe as the work service keeps it. Raises InvalidRequest unless the provider takes that effort and the
        offer lists the model."""
        ...

    def label(self, provider: str) -> str:
        """How the work service names a provider (Claude)."""
        ...


@runtime_checkable
class CoordinatorLauncher(Protocol):
    """Starts, stops and prompts coordinators' agent sessions, and tells their state: the `Runs` port binds it
    (`RunsCoordinatorLauncher`). Shared tests in `adapters/contracts/coordinator_launcher_contract.py`."""

    async def launch(self, launch: CoordinatorLaunch) -> Launched:
        """Starts its agent session, or resumes `launch.resume`; a fresh one gets its brief as its first prompt. A repeat
        with the same `run_id` gives the same session. Raises StartRefused when the service refuses or fails."""
        ...

    async def stop(self, session_id: str) -> None:
        """Stops its agent session for good: its conversation stays, for a resume. Gone already is fine. Raises
        StartRefused when the service doesn't answer."""
        ...

    async def close_session(self, session_id: str) -> bool:
        """Ends its agent session for good, for a coordinator whose person has no role left: its agent and its sandbox
        stop, and it never resumes. Whether it closed one still open (a session the service stopped when idle is still
        open: its sandbox stays for a resume). Closed or gone already is fine (False). Raises StartRefused when the
        service doesn't answer or refuses."""
        ...

    async def brief(self, session_id: str, text: str) -> bool:
        """Sends `text` as a prompt. False when the session waits at a request and took nothing. Raises NotDelivered
        when the service doesn't take it."""
        ...

    async def seen(self, session_id: str) -> SeenAgent | None:
        """Its state as last reported; None for a session the service doesn't know."""
        ...


@runtime_checkable
class OpenItems(Protocol):
    """What a coordinator still has to do: messages it hasn't answered, waits it holds and proposals. A coordinator with
    any never stops for being idle. Shared tests in `adapters/contracts/open_items_contract.py`."""

    async def count(self, key: CoordinatorKey) -> int: ...

    async def count_thread(self, key: CoordinatorKey, thread: int) -> int:
        """What one of its threads still has to do: my messages there since its agent's last reply, and the waits it
        holds."""
        ...

    async def count_all(
        self,
        keys: list[CoordinatorKey],
        proposals: Mapping[CoordinatorKey, int] | None = None,
        tallies: dict[CoordinatorKey, LogTally] | None = None,
    ) -> dict[CoordinatorKey, int]:
        """`count` of each, read at once: what every board build shows. `proposals` (their open proposals) and
        `tallies` (their log tallies): what the caller read already, so nothing is read twice; read here when None."""
        ...


@runtime_checkable
class RoutedWaits(Protocol):
    """The waits put on coordinators, by wait id, kept across restarts. Shared tests in
    `adapters/contracts/routed_waits_contract.py`."""

    async def all(self) -> list[RoutedWait]:
        """Every one, by wait id."""
        ...

    async def save(self, routed: RoutedWait) -> None:
        """Replaces the one of its wait id."""
        ...

    async def remove(self, wait_ids: list[str]) -> None:
        """Gone already is fine."""
        ...


@runtime_checkable
class ActionRights(Protocol):
    """Whether the call may do a work action as its person's own action would be checked: the coordinator's agent's
    call runs as its account for its person, so IAM checks the account's narrow policy and the person's own rights. On
    the task's own resource (`task_id`), or on a new task of the project (a create)."""

    async def may(
        self, action: str, project_id: int, task_id: int | None = None
    ) -> bool:
        """`action`: the work action's name (`MoveTask`, `CreateTask`, `StartRun`, `AddNote`, `LinkTasks`)."""
        ...


@runtime_checkable
class TaskAgents(Protocol):
    """A task and its agents, as coordinators' operations act on them: only these acts exist, each one the task's owner
    can do. `task` gives the task's owner (`TaskView.owner_id`) and each run's session owner (`SessionView.owner`): the
    operations act only on a task of the coordinator's person, and on that person's own agent sessions.
    Each raises ActionRefused, saying why, when the work service or the agent session service refuses. Shared tests in
    `adapters/contracts/task_agents_contract.py`."""

    async def task(self, task_id: int) -> TaskView | None:
        """None when there is no such task."""
        ...

    async def session(self, session_id: str, events: int) -> str:
        """The agent session's open request, if any, and its latest `events` events, as text."""
        ...

    async def answer(self, session_id: str, request_id: str, answer: str) -> None:
        """Answers the agent session's open request `request_id` (as `session` gives it), as its owner's answer in the
        web app does. Refused (ActionRefused) when that request is not open any more."""
        ...

    async def tell(self, session_id: str, text: str) -> bool:
        """Sends `text` to the agent as a prompt. False when it waits at a request and took nothing."""
        ...

    async def remind(self, task_id: int, run_id: str) -> None:
        """Reminds the live agent of the run `run_id` (`SessionView.id`, never its agent session's id) of the task.
        Refused for an unknown task, and for a run that is not one of its runs."""
        ...

    async def restart(self, task_id: int, agent: str) -> None:
        """Starts the agent of the task's column again, as the web's Start does."""
        ...

    async def resume(self, task_id: int, run_id: str) -> None:
        """Picks up again the ended run `run_id` (`SessionView.id`, never its agent session's id) of the task. Refused
        as `remind` is, and for a held task: only its owner lifts a hold."""
        ...

    async def note(self, task_id: int, author: str, body: str) -> None: ...

    async def subtask(
        self,
        parent_id: int,
        title: str,
        description: str,
        after: tuple[int, ...],
        who: str,
    ) -> int:
        """A subtask added in your place, its id."""
        ...

    async def move(self, task_id: int, column: str, expect: str, who: str) -> None:
        """Moves the task still in `expect` along an edge agents take (`TaskBoard.steer`)."""
        ...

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
        """A task created at once in the project, never as a proposal: in its workflow's Incoming, or in `column` (an
        id or label) left of the first column whose agent builds, where it starts as yours would. It gets a note signed
        coordinator naming `who` ("The organisation coordinator"). It is `owner`'s, the coordinator's person (None: the
        project's first owner's). A repeat with the same `idempotency_key` gives the task the first one made. Refused, saying why, for an unknown project, a workflow with no Incoming when no column
        is named, or a column further on (`TaskBoard.coordinator_create_task`)."""
        ...

    async def made_with(self, idempotency_key: str) -> tuple[int, CreatedTask] | None:
        """The project and the task that a `new_task` with that key made, in the column it is in now, or None."""
        ...

    async def retry_landing(self, task_id: int) -> None:
        """Lands the task again, in the background, as your Retry does, except that a held task is refused: only you
        lift a hold. A failure counts toward the landing refusal limit as yours does."""
        ...

    async def reopen_pull(self, task_id: int) -> int:
        """Reopens the pull request the work service made for the task, closed on the forge without being merged: its
        number."""
        ...

    async def link(self, task_id: int, other_id: int, lands: bool, who: str) -> bool:
        """Links `task_id` to come after `other_id`: it starts after it, or with `lands`, lands after it; linking again
        with the other kind changes the link. A note signed `work` on the task names `who` ("The organisation
        coordinator linked 55 to come after 41 (acme / web)."). Whether anything changed: False for the same link of the
        same kind, which notes nothing. Refused, saying why: itself, a subtask on either side, an archived task, an 11th
        link, a loop (with the way round), an unknown task, a link that would hold a build already running or a landing
        under way."""
        ...

    async def unlink(self, task_id: int, other_id: int, who: str) -> bool:
        """Removes the link that has `task_id` come after `other_id`, noted as `link` is: False when there was none."""
        ...


@runtime_checkable
class ConversationLog(Protocol):
    """Each coordinator's conversation log, and how far its person read it. Each of its threads has a log of its own,
    apart from the main chat: every read takes `thread` (None, the main chat). Shared tests in
    `adapters/contracts/conversation_log_contract.py`."""

    async def add(self, entry: NewEntry) -> LogEntry:
        """Keeps it, with an id higher than any before, across every coordinator and thread."""
        ...

    async def page(
        self,
        key: CoordinatorKey,
        before: int | None,
        limit: int,
        thread: int | None = None,
    ) -> list[LogEntry]:
        """Its newest `limit` entries with an id below `before` (all, when None), oldest first."""
        ...

    async def after(
        self, key: CoordinatorKey, after: int, limit: int, thread: int | None = None
    ) -> list[LogEntry]:
        """Its oldest `limit` entries with an id above `after`, oldest first."""
        ...

    async def count(
        self,
        key: CoordinatorKey,
        after: int,
        kinds: frozenset[EntryKind],
        thread: int | None = None,
    ) -> int:
        """How many of its entries of those kinds have an id above `after`."""
        ...

    async def addressed(
        self, key: CoordinatorKey, after: int, thread: int | None = None
    ) -> int:
        """How many entries said to it (`NewEntry.addressed`: its person's, a message it got) have an id above `after`."""
        ...

    async def last(
        self, key: CoordinatorKey, kind: EntryKind, thread: int | None = None
    ) -> int:
        """The id of its latest entry of that kind, 0 when there is none."""
        ...

    async def read_up_to(self, key: CoordinatorKey, thread: int | None = None) -> int:
        """The id of the last entry its person read in its chat, 0 before they read any."""
        ...

    async def thread_tallies(
        self, threads: list[tuple[CoordinatorKey, int]]
    ) -> dict[int, LogTally]:
        """Each thread's tally, by thread id, read at once (what every board build shows), as `tallies` counts a main
        chat."""
        ...

    async def tallies(
        self, keys: list[CoordinatorKey]
    ) -> dict[CoordinatorKey, LogTally]:
        """Each coordinator's tally, read at once (what every board build shows): the same counts as `count` after its
        read mark with `UNREAD_KINDS` and with escalations alone, and `addressed` after its last reply."""
        ...

    async def mark_read(
        self, key: CoordinatorKey, entry_id: int, thread: int | None = None
    ) -> None:
        """Its person read its chat up to `entry_id`: an older mark never moves it back."""
        ...


@runtime_checkable
class CoordinatorThreads(Protocol):
    """Every coordinator's threads, kept across restarts. Shared tests in
    `adapters/contracts/coordinator_threads_contract.py`."""

    async def add(self, thread: NewThread) -> CoordinatorThread:
        """Keeps it, open, with an id higher than any before, across every coordinator."""
        ...

    async def get(self, thread_id: int) -> CoordinatorThread | None:
        """None when there is no such thread."""
        ...

    async def of(self, key: CoordinatorKey) -> list[CoordinatorThread]:
        """Every thread of a coordinator, whatever its status, by id."""
        ...

    async def opened(self) -> list[CoordinatorThread]:
        """Every open thread, of every coordinator, by id."""
        ...

    async def unclosed(self) -> list[CoordinatorThread]:
        """Every thread open or wrapped up (one that may open again), of every coordinator, by id."""
        ...

    async def listed(self, ended: int) -> list[CoordinatorThread]:
        """What the board shows: every open thread, and each coordinator's `ended` threads wrapped up or closed last (by
        `ended_at`, then id), by id."""
        ...

    async def save(self, thread: CoordinatorThread) -> None:
        """Replaces the one of its id."""
        ...


@runtime_checkable
class TaskMarks(Protocol):
    """What each open thread last heard of each task it follows, kept across restarts, so a change wakes it once. Shared
    tests in `adapters/contracts/task_marks_contract.py`."""

    async def all(self) -> list[TaskMark]:
        """Every one, by thread then task."""
        ...

    async def save(self, mark: TaskMark) -> None:
        """Replaces the one of its thread and task."""
        ...

    async def remove(self, keys: list[tuple[int, int]]) -> None:
        """Each `(thread_id, task_id)`'s. Gone already is fine."""
        ...


@runtime_checkable
class CoordinatorBoard(Protocol):
    """The board as coordinators read it, through the work API. Shared tests in
    `adapters/contracts/coordinator_board_contract.py`."""

    async def board(self) -> BoardView:
        """Every task on the board (not archived), every session of each, and the open waits."""
        ...

    async def task(self, task_id: int) -> dict[str, Any] | None:
        """One task as the work API gives it (`task`, `sessions`, ...), archived or not; None when there is none."""
        ...
