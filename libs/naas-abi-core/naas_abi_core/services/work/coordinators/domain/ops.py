"""What the `coordinator.*` operations do for a coordinator.

Only a live coordinator's own agent session gets an answer: the session gate finds the coordinator by the agent session
the call came from, and its scope comes from that coordinator alone. No argument names a coordinator, a project, a
workspace or a person to act as. Its scope is its person's tasks (`owner_id`) in its project, workspace or
organisation: every operation refuses another person's task, and a task of no one's, as outside its scope, and acts
only on its person's own agent sessions.

Reads run at once: `status` (its scope's tasks, their live sessions and the open waits), `show <task>` (a task of its
scope) and `log` (its own chat). `reply` puts its words in its chat; `send` (a workspace's
coordinator, or the organisation's) writes to a coordinator below it. A project's coordinator settles the tasks agents
filed for it: `proposals` lists its open ones, and `file`, `fold`, `subtask` and `drop` settle one, each logging a
`proposal` entry.

The waits it takes are acted on through the operations on a task of its scope and its agents, and these alone:
`session` reads an agent session's open request and latest events, `answer` answers that request (an option, or the
text of an answer), `tell` sends a message marked as the coordinator's, `remind`, `restart` (the column's agents after
a failed start) and `resume` (after its session ended) do what the web's buttons do, `note` and `add-subtask` write on
the board in its person's place, `move` moves a task the way agents may, and `escalate` hands a wait up. Each logs an
`action` entry in its chat with what it read or sent (`escalate`, an escalation). There is no generic call: a
coordinator never lands, merges, discards, deletes, changes settings, workflows or secrets, reaches the Master's
operations, or moves a task into a column that lands, is final or opens a pull request, and every operation refuses a
task outside its scope.

A project's or workspace's coordinator uses its scope's secrets as a task's agents do, through `secret.list` and
`secret.run` (`secret_ops.py`), never through `coordinator.*`, and never sees a value. Every write here (a reply, a
message, an answer, a note, a task, a reason) holding the value of a secret of its scope is refused, naming the secret,
and changes nothing: the organisation coordinator's, which uses none, are checked against every secret.

One exception resolves a stuck landing: `retry-landing` does what its person's Retry does, on a task in the column that
lands whose latest landing failed, with landing on, not held, archived or landing now; and `reopen-pr` reopens the pull
request the work service made for the task when it was closed on the forge without being merged. `land` itself stays
refused by name.

The organisation coordinator has its person's tasks in every project of every workspace of its organisation in its
scope, so each operation on a task takes a task of theirs in any of them. Its `status` is an overview (each coordinator, each project's counts), `status
<coordinator>` one scope as its coordinator sees it; its `send` writes to any workspace's or project's coordinator, and
`chat <coordinator>` reads any of its person's coordinators' chats, which no other coordinator may. It takes no wait first-hand: those
escalated to it it acts on as any coordinator does, and its `escalate` hands them to its person.

For what it may never do alone, a coordinator of any kind asks its person: `ask <task>` holds up to 3 steps (land, move
to any column, lift a hold, switch landing on or off) and its reason, logged as a `request` entry. Only its person
settles a request, in the web app, with the holders of the right to approve requests on the project when a step needs a
right its person doesn't hold (`RequestApprovers`): no operation approves or declines one.

When its operations and requests can't reach the fix, a coordinator of any kind asks its person for a Master of its own:
`master-ask` (a request of the kind `master`), then, once its person approved it and while that Master is live,
`master-send` sends it a message, and `master-status` shows it or the open request. A coordinator reaches a Master only
that way.

Every coordinator creates tasks with `new`, each within its scope: a project's coordinator in its own project, a
workspace's in any of its workspace's projects, the organisation coordinator in any project. A task is made at once,
never as a proposal, in the project's Incoming or a column left of the first that builds; its chat logs it, and the
project's coordinator, when another coordinator made it and it is on, wakes with a message naming it. A coordinator
creates at most `MAX_NEW_TASKS` in a rolling hour. Each create carries an idempotency key: the call's `key`, or one made
from the coordinator, the project, the title and the description, so a repeated call gets the task the first one made.

A thread's agent has an agent session of its own, which the gate maps to its coordinator and its thread. Every
operation from it acts as its coordinator, but anything that acts (on a task, its agents, a new task) is limited to the
thread's projects (`acting_place`); it reads whatever its coordinator may. `send` is a message, not an act on a task: it
reaches the coordinators its coordinator writes to, the receiving one acting on its own scope. What it does and says
goes in the thread's log, and `log` reads it. It gets `follow`, `unfollow` and `wrap-up` (with a summary), and is
refused, saying why, `thread-open`, the proposal operations and anything Master. Its `ask` is the
thread's: the request is logged in the thread, and its outcome wakes the thread.

New waits on the tasks a thread follows go to the thread: its `escalate` hands the waits of a task it holds to the
owner at once, logged in the thread, and its wrap-up is refused while it holds one. A coordinator's `status` names the
open thread that follows each task of its scope, so it leaves those tasks to that thread.

A coordinator's main session opens threads when its person's message asks it to: `thread-open` (a title, the opening,
its projects and tasks), on its own scope, opened by the coordinator; `threads` lists its threads (from a thread, its
siblings) and `thread <n>` reads one's log. Coordinators and their threads link tasks within their scope: `after <task>
<other>…` has the task start (or, `lands`, land) after the others, `drop` removes links, and `new … after` creates a
task already linked; the task must be one it acts on, the others ones it reads. Each is logged in its chat or thread,
and noted on the task naming who linked it."""

import json
import logging
from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from naas_abi_core.services.work.coordinators.domain.conversations import (
    ORGANISATION_SENDER,
    Conversations,
    message_text,
    sender_mark,
)
from naas_abi_core.services.work.coordinators.domain.coordinators import Coordinators
from naas_abi_core.services.work.coordinators.domain.masters import Masters
from naas_abi_core.services.work.coordinators.domain.models import (
    LOG_PAGE,
    MAX_ANSWER,
    MAX_SESSION_EVENTS,
    MAX_THREAD_PROJECTS,
    MAX_THREAD_TASKS,
    NOT_THEIRS,
    SECRETS_FORBIDDEN,
    SESSION_EVENTS,
    ActionRefused,
    CoordinatorKey,
    CoordinatorNotFound,
    CoordinatorSession,
    CoordinatorThread,
    CreatedTask,
    Forbidden,
    InvalidRequest,
    Kind,
    NotCoordinator,
    Opener,
    OutOfScope,
    Place,
    ScopeProject,
    SessionView,
    TaskView,
    key_text,
    project_key,
    whole_number,
)
from naas_abi_core.services.work.coordinators.domain.progress import (
    closest_first,
    read_left,
)
from naas_abi_core.services.work.coordinators.domain.proposals import Proposals
from naas_abi_core.services.work.coordinators.domain.requests import Requests
from naas_abi_core.services.work.coordinators.domain.routing import WaitRouting
from naas_abi_core.services.work.coordinators.domain.secret_guard import (
    SecretGuard,
    what_is_written,
    written,
)
from naas_abi_core.services.work.coordinators.domain.threads import (
    Threads,
    acting_place,
)
from naas_abi_core.services.work.coordinators.domain.views import (
    counts_json,
    entry_json,
    master_view_json,
    proposal_json,
    request_json,
    thread_json,
)
from naas_abi_core.services.work.coordinators.ports import (
    CoordinatorBoard,
    CoordinatorPlaces,
    TaskAgents,
)
from naas_abi_core.services.work.coordinators.progress_ports import TaskProgress
from naas_abi_core.services.work.coordinators.secret_ports import CoordinatorSecrets
from naas_abi_core.services.work.master.domain.fitting import encoded_size, fit_text
from naas_abi_core.services.work.waits.domain.models import Wait, WaitKind

log = logging.getLogger(__name__)

# Each operation is `coordinator.<op>` in the operation table (`runs.domain.operations`).
OPS = (
    "status, show, log, chat, reply, send, proposals, file, fold, subtask, drop, session, answer, tell, remind, "
    "restart, resume, note, add-subtask, move, retry-landing, reopen-pr, new, after, escalate, ask, master-ask, "
    "master-send, master-status, thread-open, threads or thread"
)
THREAD_OPS = (
    "status, show, log, chat, reply, send, session, answer, tell, remind, restart, resume, note, add-subtask, move, "
    "retry-landing, reopen-pr, new, after, escalate, ask, threads, thread, follow, unfollow or wrap-up"
)
# From a thread's agent session: what a thread's agent never does, and why.
NO_MASTER_IN_THREAD = (
    "A thread doesn't ask for a Master or talk to one: your coordinator's Master is its main chat's. Say in your "
    "reply what needs one."
)
NOT_IN_THREAD = {
    "thread-open": "A thread never opens threads: there are no threads inside threads. Say in your reply what needs one.",
    "proposals": "Proposals stay with your coordinator's main chat: a thread doesn't settle them.",
    "master-ask": NO_MASTER_IN_THREAD,
    "master-send": NO_MASTER_IN_THREAD,
    "master-status": NO_MASTER_IN_THREAD,
}
NOT_IN_THREAD |= {
    op: NOT_IN_THREAD["proposals"] for op in ("file", "fold", "subtask", "drop")
}
THREAD_ONLY = "Only a thread's agent calls `coordinator_{tool}`: it follows tasks and wraps up its own thread."
NO_THREADS = "Threads aren't run here: say in your reply which thread I should open, and for what."
THREAD_USAGE = "thread takes a thread's number to read its log, like `coordinator_thread(thread=3)`."
# Wrapped-up and closed threads `threads` lists after the open ones, the latest ended first.
ENDED_LISTED = 10
# How many tasks one `after` or `new` with `after` links at once: a task comes after 10 at most.
MOST_LINKS = 10
AFTER_USAGE = "`coordinator_after` takes a task and the tasks it comes after, like `coordinator_after(task=55, others=[41])`."
# Tasks one coordinator creates in a rolling hour: enough for an owner dictating a list, few enough that a
# coordinator gone wrong can't flood the board.
MAX_NEW_TASKS = 20
NEW_TASKS_WINDOW = timedelta(hours=1)
MAX_KEY = 200  # a create's idempotency key, as the call gives it
NAME_A_PROJECT = "Name the project: workspace/project, its name, or project:<id|name>."
ORGANISATION_ONLY_CHAT = "Only the organisation coordinator reads other coordinators' chats: `coordinator_log` reads yours."
ORGANISATION_ONLY_STATUS = "Only the organisation coordinator reads another coordinator's scope: `coordinator_status` reads yours."
# What no coordinator ever does, whoever asks: each is refused by name, before anything is read.
FORBIDDEN = {
    "land": "Coordinators never land a task: ask your person with `coordinator_ask`.",
    "merge": "Coordinators never merge anything: merging is your person's.",
    "discard": "Coordinators never discard work: that is your person's.",
    "delete": "Coordinators never delete anything: that is your person's.",
    "archive": "Coordinators never archive tasks: that is your person's.",
    "settings": "Coordinators never change settings.",
    "workflow": "Coordinators never change workflows.",
    "workflows": "Coordinators never change workflows.",
    "secret": SECRETS_FORBIDDEN,
    "secrets": SECRETS_FORBIDDEN,
    "api": "Coordinators have no generic API call, and never reach the Master's operations: only their own.",
    "approve": "Only your person (or an approver they need) settles a request, in the work service's web app.",
    "decline": "Only your person (or an approver they need) settles a request, in the work service's web app.",
}
NOT_YOURS = "Only your person moves a task into {label}: it {does}."
# How much of an agent session's view an `action` entry keeps: the end of it, where the open request is.
SESSION_IN_LOG = 3_000
# How much of why a landing failed a `retry-landing` entry keeps, from its start and from its end: git's output can be
# long, and its reason is usually at the end.
ERROR_HEAD, ERROR_TAIL = 300, 1_200
# About what one answer carries, encoded.
BUDGET = 400_000
NOT_A_COORDINATOR = (
    "This agent session isn't a live coordinator's: the `coordinator_*` tools answer a coordinator's own session only, "
    "while it runs. An agent on a task uses its task's own operations, and a Master the `master_*` tools."
)
TASK = (
    "id",
    "project_id",
    "title",
    "stage",
    "parent_id",
    "target",
    "base",
    "family_branch",
    "landed",
    "held",
)
SESSION = (
    "id",
    "agent",
    "agent_label",
    "role",
    "status",
    "ahead",
    "session_id",
    "started_at",
    "error",
    "brief_unsent",
)


class CoordinatorOps:
    def __init__(
        self,
        coordinators: Coordinators,
        conversations: Conversations,
        places: CoordinatorPlaces,
        board: CoordinatorBoard,
        proposals: Proposals | None = None,
        tasks: TaskAgents | None = None,
        routing: WaitRouting | None = None,
        waits: Callable[[], Iterable[Wait]] = lambda: (),
        requests: Requests | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        masters: Masters | None = None,
        threads: Threads | None = None,
        secrets: CoordinatorSecrets | None = None,
        progress: TaskProgress | None = None,
    ) -> None:
        """Without `proposals`, a coordinator has none to settle. `tasks` and `routing`: the ops on task agents and
        escalations, none without them. `waits`: the open waits, to find the agent of a task that waits.
        `requests`: what it asks the owner for, nothing without them. `clock`: what the cap on new tasks counts by.
        `masters`: its own Master, none without them. `threads`: the coordinators' threads, whose agents' sessions it
        answers too. `secrets`: what its writes are checked against, nothing without them.
        `progress`: how close tasks are to Done, which orders `status`; board order without it."""
        self._progress = progress
        self._masters = masters
        self._threads = threads
        self._clock = clock
        self._guard = SecretGuard(secrets) if secrets is not None else None
        # When each coordinator created its latest tasks, oldest first, within the last window. Kept in memory: an
        # API restart frees the slots, which only a coordinator gone wrong would miss.
        self._created: dict[CoordinatorKey, deque[datetime]] = defaultdict(deque)
        self._proposals = proposals
        self._requests = requests
        self._coordinators = coordinators
        self._conversations = conversations
        self._places = places
        self._board = board
        self._tasks = tasks
        self._routing = routing
        self._waits = waits

    def serves(self, session_id: str) -> bool:
        """Whether the agent session is a live coordinator's (or a thread's): its `coordinator.*` calls come here."""
        return session_id in self._coordinators.live_sessions()

    async def handle(
        self, session_id: str, op: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        """`op` is the operation's verb, `coordinator.<op>` in the operation table."""
        if op in FORBIDDEN:
            raise Forbidden(FORBIDDEN[op])
        session = self._gate(session_id)
        try:
            place = await self._places.place(session.key)
        except LookupError:
            raise CoordinatorNotFound(
                f"Your {session.key.kind.value} is gone: you have nothing to coordinate."
            ) from None
        if self._guard is not None and (what := what_is_written(op)) is not None:
            # Before anything is read or written, from its main session or a thread's: a write holding a value of its
            # coordinator's scope changes nothing.
            await self._guard.check(place, what, written(args))
        if session.thread_id is not None:
            return await self._in_thread(
                await self._thread(session.thread_id), place, op, args
            )
        match op:
            case "follow" | "unfollow" | "wrap-up":
                raise OutOfScope(THREAD_ONLY.format(tool=op.replace("-", "_")))
            case "thread-open":
                return await self._open_thread(place, args)
        return await self._as(place, place, None, op, args)

    async def _thread(self, thread_id: int) -> CoordinatorThread:
        if self._threads is None:
            raise NotCoordinator(NOT_A_COORDINATOR)
        thread = await self._threads.get(thread_id)
        if not thread.is_open:
            raise InvalidRequest(
                f"Thread {thread.id} is {thread.status.value.replace('_', ' ')}: nothing more to do in it unless I write in it again."
            )
        return thread

    async def _in_thread(
        self, thread: CoordinatorThread, place: Place, op: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        """An operation from a thread's agent session: as its coordinator, acting on the thread's projects alone, logged in the
        thread."""
        assert self._threads is not None
        if op in NOT_IN_THREAD:
            raise OutOfScope(NOT_IN_THREAD[op])
        match op:
            case "follow":
                thread, entry = await self._threads.follow(thread, args.get("task"))
                return {
                    "thread": thread_json(await self._threads.view(thread)),
                    "entry": entry_json(entry) if entry else None,
                }
            case "unfollow":
                thread, entry = await self._threads.unfollow(thread, args.get("task"))
                return {
                    "thread": thread_json(await self._threads.view(thread)),
                    "entry": entry_json(entry),
                }
            case "wrap-up":
                thread, entry = await self._threads.wrap_up(thread, args.get("summary"))
                return {
                    "thread": thread_json(await self._threads.view(thread)),
                    "entry": entry_json(entry),
                }
            case "status":
                answer = await self._as(
                    place, acting_place(place, thread), thread.id, op, args
                )
                return {
                    **answer,
                    "thread": thread_json(await self._threads.view(thread)),
                }
            case "escalate" if self._routing is not None:
                # The waits this thread holds reach the owner at once, marked as its.
                task_id = _number(
                    args,
                    "task",
                    "`coordinator_escalate` takes a task number, like `coordinator_escalate(task=44, why=...)`",
                )
                await self._task_in_scope(acting_place(place, thread), task_id)
                to, count = await self._routing.escalate(
                    place, task_id, args.get("why"), thread
                )
                return {"to": to, "waits": count}
        try:
            return await self._as(
                place, acting_place(place, thread), thread.id, op, args
            )
        except InvalidRequest as error:
            if str(error).startswith("Unknown command"):
                raise InvalidRequest(
                    f"Unknown command {op!r}; use {THREAD_OPS}."
                ) from None
            raise

    async def _as(
        self,
        place: Place,
        acting: Place,
        thread: int | None,
        op: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        """`place` is what it reads (its coordinator's whole scope), `acting` what it acts on (a thread's projects alone),
        `thread` the thread whose log keeps what it does (None: the main chat)."""
        match op:
            case "status" if place.key.kind is Kind.ORGANISATION:
                target = args.get("coordinator")
                if target is None or not str(target).strip():
                    return await self._overview(place)
                found = await self._conversations.find(str(target), place.person)
                return await (
                    self._overview(place)
                    if found.key.kind is Kind.ORGANISATION
                    else self._status(found)
                )
            case "status" if str(args.get("coordinator") or "").strip():
                raise OutOfScope(ORGANISATION_ONLY_STATUS)
            case "status":
                return await self._status(place)
            case "chat":
                return await self._chat(place, args)
            case "show":
                return await self._show(place, args)
            case "log":
                return await self._log(place, args, thread)
            case "threads":
                return await self._threads_of(place, thread)
            case "thread":
                return await self._thread_log(place, args)
            case "reply":
                task_id = _task(args)
                if task_id is not None:
                    await self._task_in_scope(place, task_id)
                entry = await self._conversations.reply(
                    place.key, args.get("text") or "", task_id, thread
                )
                return {"entry": entry_json(entry)}
            case "send":
                entry, target = await self._conversations.send(
                    place,
                    str(args.get("project") or ""),
                    args.get("text") or "",
                    thread,
                )
                return {"entry": entry_json(entry), "to": target.label}
            case "proposals" | "file" | "fold" | "subtask" | "drop" if (
                self._proposals is not None
            ):
                return await self._proposal(self._proposals, place, op, args)
            case "escalate" if self._routing is not None:
                task_id = _number(
                    args,
                    "task",
                    "`coordinator_escalate` takes a task number, like `coordinator_escalate(task=44, why=...)`",
                )
                await self._task_in_scope(place, task_id)
                to, count = await self._routing.escalate(
                    place, task_id, args.get("why")
                )
                return {"to": to, "waits": count}
            case "ask" if self._requests is not None:
                request, replaced = await self._requests.ask(
                    acting,
                    args.get("task"),
                    args.get("steps"),
                    args.get("reason"),
                    thread,
                )
                return {
                    "request": request_json(request),
                    "replaced": replaced.id if replaced is not None else None,
                }
            case "master-ask" | "master-send" | "master-status" if (
                self._masters is not None
            ):
                return await self._master(self._masters, place, op, args)
            case "new" if self._tasks is not None:
                return await self._new(self._tasks, acting, args, thread, place)
            case "after" if self._tasks is not None:
                return await self._after(self._tasks, place, acting, args, thread)
            case (
                "session"
                | "answer"
                | "tell"
                | "remind"
                | "restart"
                | "resume"
                | "note"
                | "add-subtask"
                | "move"
                | "retry-landing"
                | "reopen-pr"
            ) if self._tasks is not None:
                return await self._act(self._tasks, acting, op, args, thread)
        raise InvalidRequest(f"Unknown command {op!r}; use {OPS}.")

    async def _proposal(
        self, proposals: Proposals, place: Place, op: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        """Its open proposals, or one settled. Each way to settle names the proposal and gives a reason."""
        number, reason = args.get("proposal"), args.get("reason")
        match op:
            case "proposals":
                return _fitted_list(
                    "proposals",
                    [proposal_json(p) for p in await proposals.open(place.key)],
                    BUDGET,
                )
            case "file":
                settled = await proposals.file(place, number, reason)
            case "fold":
                settled = await proposals.fold(place, number, args.get("task"), reason)
            case "subtask":
                settled = await proposals.subtask(
                    place, number, args.get("parent"), reason
                )
            case _:
                settled = await proposals.drop(place, number, reason)
        return {"proposal": proposal_json(settled)}

    # Its own Master

    async def _master(
        self, masters: Masters, place: Place, op: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        """`master-ask` asks the owner for one; `master-send` sends it a message while it is live; `master-status`
        shows it and the open request."""
        match op:
            case "master-ask":
                request, replaced = await masters.ask(
                    place, args.get("task"), args.get("reason")
                )
                return {
                    "request": request_json(request),
                    "replaced": replaced.id if replaced is not None else None,
                }
            case "master-send":
                return {
                    "entry": entry_json(await masters.send(place, args.get("text")))
                }
        master, open_request = await masters.status(place)
        return {
            "master": master_view_json(master) if master is not None else None,
            "request": request_json(open_request) if open_request is not None else None,
        }

    # Threads a coordinator opens when the owner asks

    def _threads_here(self) -> Threads:
        if self._threads is None:
            raise InvalidRequest(NO_THREADS)
        return self._threads

    async def _open_thread(self, place: Place, args: dict[str, Any]) -> dict[str, Any]:
        """A thread of its own, opened by it, on projects of its scope named as `new` names them and those of its tasks,
        following those tasks: its agent starts on the opening. Threads' refusals (the cap, a task another open thread
        follows, its coordinator off) are passed on as they are."""
        threads = self._threads_here()
        projects, tasks = args.get("projects") or [], args.get("tasks") or []
        if not isinstance(projects, list) or len(projects) > MAX_THREAD_PROJECTS:
            raise InvalidRequest(
                f"`projects` names up to {MAX_THREAD_PROJECTS} projects of your scope."
            )
        if not isinstance(tasks, list) or len(tasks) > MAX_THREAD_TASKS:
            raise InvalidRequest(
                f"`tasks` names up to {MAX_THREAD_TASKS} tasks of your scope."
            )
        ids = []
        for wanted in projects:
            _, project = await self._new_project(place, wanted, "open threads on")
            ids.append(project.id)
        for task_id in tasks:
            number = whole_number(
                task_id, "`tasks` takes task numbers, like `tasks=[44]`."
            )
            if self._tasks is not None:
                await self._view(self._tasks, place, number)
        opened = await threads.open(
            place.key,
            args.get("title"),
            args.get("text"),
            Opener(signed(place), coordinator=True),
            ids,
            tasks,
        )
        return {"thread": thread_json(await threads.view(opened))}

    async def _threads_of(self, place: Place, own: int | None) -> dict[str, Any]:
        """Its coordinator's threads: the open ones, then the latest wrapped up or closed (`ENDED_LISTED`), each with its
        projects, tasks, status and summary. From a thread (`own`), its siblings."""
        threads = self._threads_here()
        views = [
            v
            for v in await threads.listed(place.key, ended=ENDED_LISTED)
            if v.thread.id != own
        ]
        listed = _fitted_list("threads", [thread_json(v) for v in views], BUDGET)
        return {
            **listed,
            "older": max(0, await threads.ended_count(place.key) - ENDED_LISTED),
        }

    async def _thread_log(self, place: Place, args: dict[str, Any]) -> dict[str, Any]:
        """One of its coordinator's threads, and a page of its log, read-only."""
        threads = self._threads_here()
        number = whole_number(args.get("thread"), THREAD_USAGE)
        thread = thread_json(await threads.view(await threads.of(place.key, number)))
        return {
            "thread": thread,
            **await self._log(place, args, number, BUDGET - encoded_size(thread)),
        }

    # Links between tasks, set on the owner's behalf

    async def _after(
        self,
        tasks: TaskAgents,
        place: Place,
        acting: Place,
        args: dict[str, Any],
        thread: int | None,
    ) -> dict[str, Any]:
        """Links a task it acts on to come after tasks it reads (`lands`: land after them), or removes those links
        (`drop`). Each link is noted on the task, naming who linked it, and the whole logged in its chat or thread; a link
        already there of the same kind changes nothing, and is said without being logged again. A refusal stops at that
        task: what was linked before it stays, and is said."""
        task = await self._view(tasks, acting, _number(args, "task", AFTER_USAGE))
        others = _numbers(args.get("others"), AFTER_USAGE)
        drop, lands = args.get("drop") is True, args.get("lands") is True
        if drop and lands:
            raise InvalidRequest(
                "`drop` removes links, of either kind: it takes no `lands`."
            )
        views = {number: await self._view(tasks, place, number) for number in others}
        who = signed(place)
        done: list[int] = []
        missing: list[int] = []
        try:
            for number in others:
                if not drop:
                    (
                        done
                        if await tasks.link(task.id, number, lands, who)
                        else missing
                    ).append(number)
                elif await tasks.unlink(task.id, number, who):
                    done.append(number)
                else:
                    missing.append(number)
        except ActionRefused as refused:
            if not done:
                raise
            said = _linked(task, done, views, place, drop, lands)
            await self._conversations.action(place.key, said, task.id, thread)
            raise InvalidRequest(f"{said} Then: {refused}") from None
        if not done:
            raise InvalidRequest(
                _unchanged(task, missing, views, place, drop, lands, alone=True)
            )
        said = _linked(task, done, views, place, drop, lands)
        if missing:
            said += (
                f" {_unchanged(task, missing, views, place, drop, lands, alone=False)}"
            )
        entry = await self._conversations.action(place.key, said, task.id, thread)
        return {"entry": entry_json(entry), "done": said}

    async def _linkable(
        self, tasks: TaskAgents, place: Place, value: object
    ) -> dict[int, TaskView]:
        """The tasks a new task comes after (`new` with `after`), read before it is made: each in its scope, not archived and
        top-level. Raises InvalidRequest or OutOfScope, so a refusal makes no task."""
        if value is None or value == []:
            return {}
        found = {}
        for number in _numbers(value, "`after` takes task numbers, like `after=[41]`."):
            other = await self._view(tasks, place, number)
            if other.archived:
                raise InvalidRequest(f"#{number} is archived: a task comes after none.")
            if other.parent_id is not None:
                raise InvalidRequest(
                    f"#{number} is a subtask of #{other.parent_id}: have it come after #{other.parent_id} instead."
                )
            found[number] = other
        return found

    # Tasks a coordinator creates

    async def _new(
        self,
        tasks: TaskAgents,
        place: Place,
        args: dict[str, Any],
        thread: int | None = None,
        reads: Place | None = None,
    ) -> dict[str, Any]:
        """A task created at once in a project of its scope, logged in its chat with the task; the project's coordinator,
        when another made it and it is on, wakes with a message naming it. With `after`, it comes after those tasks of
        `reads` (its coordinator's whole scope; `place` when None), starting after them or, with `lands`, landing after
        them: a link refused once the task is made is said in the answer, never fails it."""
        workspace, project = await self._new_project(place, args.get("project"))
        title = args.get("title")
        if not isinstance(title, str) or not title.strip():
            raise InvalidRequest("A task needs a title: a first line `=== <title>`.")
        description = args.get("description") or ""
        if not isinstance(description, str):
            raise InvalidRequest("A task's description is text.")
        column = args.get("column")
        if column is not None and not isinstance(column, str):
            raise InvalidRequest("`column` names a column, by its id or label.")
        after = await self._linkable(tasks, reads or place, args.get("after"))
        lands = args.get("lands") is True
        if lands and not after:
            raise InvalidRequest(
                "`lands` goes with `after`: it makes those links lands-after."
            )
        key = _create_key(place, args.get("key"))
        named = f"{workspace}/{project.name}"
        if key is not None and (made := await tasks.made_with(key)) is not None:
            # A repeat: the task exists. It takes no slot of the cap, logs nothing and wakes no one again. The key holds
            # the coordinator's key, its person too: another person's coordinator never finds it.
            made_project, created = made
            if made_project != project.id:
                raise InvalidRequest(
                    f"`key` {args['key']!r} made #{created.task_id} in another project, not in {named}."
                )
            return {
                "entry": None,
                "done": f'#{created.task_id} "{created.title}" was created already with this key, in {created.column} of {named}.',
                "task_id": created.task_id,
                "column": created.column,
                "project": named,
                "told": None,
            }
        now = self._reserve(place.key)
        try:
            created = await tasks.new_task(
                project.id, title, description, column, signed(place), key, place.person
            )
        except BaseException:
            self._created[place.key].remove(now)  # a refused task takes no slot
            raise
        # The task exists from here on: whatever fails next is logged, never the op, or the coordinator would make it
        # again, taking a second slot of the cap.
        done = f'Created #{created.task_id} "{created.title}" in {created.column} of {named}.'
        linked, unlinked = await self._link_new(
            tasks, reads or place, created, after, lands
        )
        if linked:
            done += f" It {'lands' if lands else 'starts'} after {_named_tasks(linked, after, reads or place)}."
        if unlinked:
            done += f" Not linked: {unlinked}"
        try:
            entry = entry_json(
                await self._conversations.action(
                    place.key, done, created.task_id, thread
                )
            )
        except Exception:
            log.exception(
                "#%s was created, but %s's chat didn't log it",
                created.task_id,
                place.key,
            )
            entry = None
        return {
            "entry": entry,
            "done": done,
            "task_id": created.task_id,
            "column": created.column,
            "project": named,
            "told": await self._tell_project(place, project, created),
        }

    async def _link_new(
        self,
        tasks: TaskAgents,
        place: Place,
        created: CreatedTask,
        after: dict[int, TaskView],
        lands: bool,
    ) -> tuple[list[int], str | None]:
        """The new task linked to each of `after`, in order, until one is refused: those linked, and why the rest weren't."""
        linked: list[int] = []
        for number in after:
            try:
                await tasks.link(created.task_id, number, lands, signed(place))
            except ActionRefused as refused:
                rest = _named_tasks([n for n in after if n not in linked], after, place)
                return linked, f"{rest}: {refused}"
            except Exception:
                log.exception(
                    "#%s was created, but its link to #%s failed",
                    created.task_id,
                    number,
                )
                return (
                    linked,
                    f"#{number} and after: linking failed, see the API's log.",
                )
            linked.append(number)
        return linked, None

    async def _tell_project(
        self, place: Place, project: ScopeProject, created: CreatedTask
    ) -> str | None:
        """Wakes its person's coordinator of the project with the task another coordinator of theirs created there, when
        it is on: its label, or None when it made the task itself, is off, can't start, or the notice failed (logged)."""
        own = project_key(project.id, place.person)
        if place.key == own:
            return None
        marked = sender_mark(
            place
        )  # "From the organisation coordinator:", "From the coordinator of acme:"
        said = f'Added #{created.task_id} "{created.title}" in {created.column}.'
        try:
            if (
                await self._conversations.notify(
                    place, own, marked, said, created.task_id
                )
                is None
            ):
                return None
            return (await self._places.place(own)).label
        except Exception:
            log.exception(
                "#%s was created, but its project's coordinator wasn't told",
                created.task_id,
            )
            return None

    def _reserve(self, key: CoordinatorKey) -> datetime:
        """A slot of the coordinator's cap, taken now: when it is. Raises InvalidRequest, saying when the next one frees,
        once `MAX_NEW_TASKS` were taken within the window. No await: two at once can't both take the last slot."""
        now = self._clock()
        made = self._created[key]
        while made and made[0] <= now - NEW_TASKS_WINDOW:
            made.popleft()
        if len(made) >= MAX_NEW_TASKS:
            free = made[0] + NEW_TASKS_WINDOW
            minutes = max(1, -(-int((free - now).total_seconds()) // 60))
            raise InvalidRequest(
                f"You created {len(made)} tasks in the last hour, the most a coordinator creates in an hour: the next one "
                f"can be made at {free.astimezone(UTC):%H:%M} UTC, in {minutes} minute{'s' if minutes != 1 else ''}."
            )
        made.append(now)
        return now

    async def _new_project(
        self, place: Place, wanted: object, does: str = "create tasks in"
    ) -> tuple[str, ScopeProject]:
        """The project a new task goes to (or a thread works on), with its workspace's name: the one `wanted` names
        (`workspace/project`, a project's name or id, `project:<id|name>`), among the coordinator's own projects first; a
        project's coordinator's own when it names none. `does` says what it may do in its projects, in a refusal. Raises
        InvalidRequest (none, unknown, several in scope answer to it) or OutOfScope."""
        text = str(wanted if wanted is not None else "").strip()
        if not text:
            if place.key.kind is Kind.PROJECT and len(place.projects) == 1:
                return place.workspace, place.projects[0]
            raise InvalidRequest(NAME_A_PROJECT)
        return await named_project(self._places, place, text, does)

    # The ops on a task and its agents

    async def _act(
        self,
        tasks: TaskAgents,
        place: Place,
        op: str,
        args: dict[str, Any],
        thread: int | None = None,
    ) -> dict[str, Any]:
        task = await self._view(
            tasks,
            place,
            _number(
                args,
                "task",
                f"`coordinator_{op.replace('-', '_')}` takes a task number, like "
                f"`coordinator_{op.replace('-', '_')}(task=44)`",
            ),
        )
        project = next(p.name for p in place.projects if p.id == task.project_id)
        if op == "session":
            return await self._session(tasks, place, task, args, thread)
        if task.archived:
            raise InvalidRequest(f"#{task.id} is archived: it takes no changes.")
        match op:
            case "answer":
                request_id = _request_id(args, task.id)
                answer = message_text(args.get("answer"), MAX_ANSWER)
                agent, session_id = self._agent(task, args, place.person)
                await tasks.answer(session_id, request_id, answer)
                done = f"Answered request {request_id} of #{task.id}'s {agent} ({session_id}):\n\n{answer}"
            case "tell":
                text = message_text(args.get("text"))
                agent, session_id = self._agent(task, args, place.person)
                sender = (
                    ORGANISATION_SENDER
                    if place.key.kind is Kind.ORGANISATION
                    else f"the {project} coordinator"
                )
                sent = await tasks.tell(session_id, f"From {sender}:\n\n{text}")
                waits = (
                    ""
                    if sent
                    else " (not sent: it waits for an answer to its open request)"
                )
                done = f"Told #{task.id}'s {agent} ({session_id}){waits}:\n\n{text}"
            case "remind":
                session = _one(
                    _pick(
                        task,
                        args,
                        lambda s: (
                            s.live
                            and s.session_id is not None
                            and s.owner == place.person
                        ),
                    ),
                    task,
                    "live agent of your person's to remind",
                )
                await tasks.remind(task.id, session.id)
                done = f"Reminded #{task.id}'s {session.label}."
            case "retry-landing":
                _check_retry(task)
                await tasks.retry_landing(task.id)
                error = _shortened(task.landing_error or "no reason was kept", task.id)
                done = f"Retried the landing of #{task.id}, which had failed: {error}"
            case "reopen-pr":
                if task.landing in ("discarding", "discarded"):
                    # Discarding is your person's: so is undoing one. The service refuses it too, under its lock.
                    raise Forbidden(
                        f"#{task.id}'s work was discarded: its pull request stays closed."
                    )
                number = await tasks.reopen_pull(task.id)
                done = f"Reopened PR #{number} of #{task.id} on the forge."
                entry = await self._conversations.action(
                    place.key, done, task.id, thread
                )
                # A retry is what goes on only for a landing that failed and may be retried (`_check_retry`).
                return {
                    "entry": entry_json(entry),
                    "done": done,
                    "retry": _retryable(task),
                }
            case "restart" | "resume" if task.held:
                # A manual start or resume lifts a hold (the web's buttons): only its person does that.
                raise Forbidden(
                    f"#{task.id} is held, a hold only your person lifts: {task.held}"
                )
            case "restart":
                failed = _pick(
                    task,
                    args,
                    lambda s: (
                        s.status == "failed"
                        and s.column == task.stage
                        and s.owner == place.person
                    ),
                    latest=True,
                )
                if not failed or any(s.live for s in task.sessions):
                    raise InvalidRequest(
                        f"Nothing of #{task.id} failed to start in {task.label(task.stage)}: restart is for a failed start."
                    )
                for session in failed:
                    await tasks.restart(task.id, session.agent)
                done = f"Started #{task.id}'s {', '.join(s.label for s in failed)} again after a failed start."
            case "resume":
                ended = _pick(task, args, lambda s: s.column == task.stage, latest=True)
                ended = [s for s in ended if not s.live and s.status != "failed"]
                if ended and all(s.origin != "started" for s in ended):
                    # An agent session a person linked by hand and closed is theirs to open again, as a Stop is.
                    raise Forbidden(
                        f"#{task.id}'s {', '.join(s.label for s in ended)} ran in an agent session linked by hand: "
                        "only your person opens it again."
                    )
                session = _one(
                    [
                        s
                        for s in ended
                        if s.origin == "started" and s.owner == place.person
                    ],
                    task,
                    "ended session of your person's to resume",
                )
                await tasks.resume(task.id, session.id)
                done = f"Resumed #{task.id}'s {session.label}."
            case "note":
                body = message_text(args.get("text"))
                await tasks.note(task.id, "coordinator", body)
                done = f"Noted on #{task.id}:\n\n{body}"
            case "add-subtask":
                title, description = (
                    _title(args.get("title")),
                    str(args.get("description") or ""),
                )
                after = _after(args.get("after"))
                added = await tasks.subtask(
                    task.id, title, description, after, signed(place)
                )
                done = f'Added #{added} "{title}" as a subtask of #{task.id}.'
            case _:
                column = self._target(task, args.get("column"))
                await tasks.move(task.id, column, task.stage, signed(place))
                done = f"Moved #{task.id} from {task.label(task.stage)} to {task.label(column)}."
        entry = await self._conversations.action(place.key, done, task.id, thread)
        return {"entry": entry_json(entry), "done": done}

    async def _view(self, tasks: TaskAgents, place: Place, task_id: int) -> TaskView:
        """The task, when it is in its scope. Raises InvalidRequest when there is none, OutOfScope when it is another
        project's."""
        task = await tasks.task(task_id)
        if task is None:
            raise InvalidRequest(f"No task #{task_id}.")
        if task.project_id not in {p.id for p in place.projects}:
            raise OutOfScope(f"#{task_id} is in a project outside your scope.")
        if not place.owns(task.owner_id):
            raise OutOfScope(NOT_THEIRS.format(task=task_id))
        return task

    async def _session(
        self,
        tasks: TaskAgents,
        place: Place,
        task: TaskView,
        args: dict[str, Any],
        thread: int | None = None,
    ) -> dict[str, Any]:
        """The agent session of the task's agent: its open request and its latest `events`, logged in its chat."""
        events = args.get("events", SESSION_EVENTS)
        if (
            isinstance(events, bool)
            or not isinstance(events, int)
            or not 1 <= events <= MAX_SESSION_EVENTS
        ):
            raise InvalidRequest(
                f"`events` is a number of events, 1 to {MAX_SESSION_EVENTS}."
            )
        agent, session_id = self._agent(task, args, place.person)
        text = (await tasks.session(session_id, events)).strip("\n")
        shown = text if len(text) <= SESSION_IN_LOG else "…" + text[-SESSION_IN_LOG:]
        entry = await self._conversations.action(
            place.key,
            f"Read the agent session of #{task.id}'s {agent} ({session_id}):\n\n{shown}",
            task.id,
            thread,
        )
        return {
            "entry": entry_json(entry),
            "agent": agent,
            "session_id": session_id,
            "text": text,
        }

    def _agent(
        self, task: TaskView, args: dict[str, Any], person: str
    ) -> tuple[str, str]:
        """The agent of the task an operation acts on: its label and agent session, one of `person`'s own sessions. The
        one named by `agent` (its id, label or session), else the one whose wait is open (blocked first), else its only
        live one. Another person's agent session, or one whose owner isn't known, is none of them."""
        agents: list[tuple[str, str]] = []
        for session in task.sessions:
            if (
                session.live
                and session.session_id is not None
                and session.status != "waiting"  # its session runs no agent
            ):
                agents.append((session.label, session.session_id))
        for session_id in task.linked:
            if all(s != session_id for _, s in agents):
                agents.append(("agent you linked", session_id))
        coordinators = self._coordinators.live_sessions()
        agents = [
            a
            for a in agents
            if a[1] not in coordinators and task.session_owner(a[1]) == person
        ]
        wanted = str(args.get("agent") or "").strip()
        if wanted:
            ids = {s.session_id: s.agent for s in task.sessions if s.live}
            found = [
                a
                for a in agents
                if wanted.lower()
                in (a[0].lower(), a[1].lower(), str(ids.get(a[1], "")).lower())
            ]
            if len(found) != 1:
                raise InvalidRequest(
                    f"#{task.id} has no single agent {wanted!r}: {_names(agents)}."
                )
            return found[0]
        waiting = sorted(
            (
                w
                for w in self._waits()
                if w.task_id == task.id and w.session_id is not None
            ),
            key=lambda w: w.kind is not WaitKind.BLOCKED,
        )
        for wait in waiting:
            if (
                found_one := next((a for a in agents if a[1] == wait.session_id), None)
            ) is not None:
                return found_one
        if len(agents) == 1:
            return agents[0]
        if not agents:
            raise InvalidRequest(f"#{task.id} has no live agent.")
        raise InvalidRequest(
            f"#{task.id} has several live agents: name one with `agent` ({_names(agents)})."
        )

    @staticmethod
    def _target(task: TaskView, wanted: object) -> str:
        """The column a `move` goes to: one agents may move the task to from where it is, and never one that lands, is
        final or opens a pull request."""
        text = str(wanted or "").strip()
        column = task.column(text) or next(
            (c for c in task.columns if c.label.lower() == text.lower()), None
        )
        if column is None:
            raise InvalidRequest(
                f"#{task.id}'s workflow has no column {text!r}: {', '.join(c.id for c in task.columns)}."
            )
        for flag, does in (
            ("lands", "lands the task"),
            ("final", "is final"),
            ("pull_request", "opens a pull request"),
        ):
            if getattr(column, flag):
                raise Forbidden(NOT_YOURS.format(label=column.label, does=does))
        if column.id not in task.moves:
            allowed = ", ".join(task.moves) or "nowhere"
            raise InvalidRequest(
                f"Agents may move #{task.id} from {task.label(task.stage)} to {allowed}, not to {column.label}."
            )
        return column.id

    def _gate(self, session_id: str) -> CoordinatorSession:
        session = self._coordinators.live_sessions().get(session_id)
        if session is None:
            raise NotCoordinator(NOT_A_COORDINATOR)
        return session

    async def _status(self, place: Place) -> dict[str, Any]:
        """Its scope's tasks (its person's, in its projects), each with its live sessions, the open thread that follows
        it (`thread`: that thread takes its new waits and hears of it) and its columns left before Done (`to_done`), and
        the open waits of those tasks and of its person's agents on no task: both closest to Done first (ties in board
        order, waits on no task last), so a cut drops the tasks farthest from it."""
        board = await self._board.board()
        names = {p.id: p.name for p in place.projects}
        tasks = [
            t
            for t in board.tasks
            if t.get("project_id") in names and place.owns(t.get("owner_id"))
        ]
        ids = {t["id"] for t in tasks}
        following = await self._threads.following() if self._threads is not None else {}
        left = await self._left(ids)
        listed = [
            {
                **{k: t[k] for k in TASK if k in t},
                "to_done": left.get(t["id"]),
                "project": names[t["project_id"]],
                "sessions": [
                    {k: s[k] for k in SESSION if k in s}
                    for s in board.sessions.get(t["id"], [])
                    # One that waits for a free place to resume keeps when it ended.
                    if not s.get("ended_at") or s.get("status") == "waiting"
                ],
                "thread": (
                    {"id": thread.id, "title": thread.title}
                    if (thread := following.get(t["id"])) is not None
                    else None
                ),
            }
            for t in tasks
        ]
        listed = closest_first(listed, lambda t: t["id"], left)
        waits = [
            w
            for w in board.waits
            if w.get("task_id") in ids
            or (
                w.get("task_id") is None
                and w.get("project_id") in names
                and w.get("person") == place.person
            )
        ]
        waits = closest_first(waits, lambda w: w.get("task_id"), left)
        scope = {
            "label": place.label,
            "kind": place.key.kind.value,
            "projects": [
                {"id": p.id, "name": p.name, "workspace": p.workspace}
                for p in place.projects
            ],
        }
        return {
            "scope": scope,
            "waits": waits,
            **_fitted_list(
                "tasks", listed, BUDGET - encoded_size(waits) - encoded_size(scope)
            ),
        }

    async def _overview(self, place: Place) -> dict[str, Any]:
        """The organisation coordinator's `status`, of its person's chain alone: each of its person's coordinators, on or
        off, live or asleep, its counts and the waits it holds; each project with its person's tasks per column and their
        open waits; and `waits`, the open waits escalated to the organisation coordinator itself, on it or gone on to its
        person, whole as a project's `status` gives them, closest to Done first. The board is grouped in one pass, and
        every name comes from the organisation's own place."""
        board = await self._board.board()
        stages: dict[Any, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        theirs: set[Any] = set()
        for task in board.tasks:
            if not place.owns(task.get("owner_id")):
                continue
            theirs.add(task.get("id"))
            stages[task.get("project_id")][str(task.get("stage"))] += 1
        waits: dict[Any, list[dict[str, Any]]] = defaultdict(list)
        held: dict[tuple[Any, Any], list[dict[str, Any]]] = defaultdict(list)
        mine: list[dict[str, Any]] = []
        for wait in board.waits:
            if wait.get("task_id") not in theirs and not (
                wait.get("task_id") is None and wait.get("person") == place.person
            ):
                continue
            waits[wait.get("project_id")].append(wait)
            holder = wait.get("held_by") or {}
            if holder.get("person", place.person) != place.person:
                continue
            if (holder.get("kind"), holder.get("id")) == (
                place.key.kind.value,
                place.key.id,
            ):
                mine.append(wait)
            if wait.get("on") == "coordinator" and holder:
                held[(holder.get("kind"), holder.get("id"))].append(
                    {
                        "id": wait.get("id"),
                        "task_id": wait.get("task_id"),
                        "kind": wait.get("kind"),
                    }
                )
        coordinators = [
            {
                "name": place.coordinator_name(state.key) or str(state.key),
                "label": state.label,
                "kind": state.key.kind.value,
                "id": state.key.id,
                "enabled": state.enabled,
                "live": state.live,
                "starting": state.starting,
                "error": state.error,
                "counts": counts_json(counts),
                "holds": held[(state.key.kind.value, state.key.id)],
            }
            for state, counts in await self._conversations.overview(place.person)
            if state.key != place.key
        ]
        projects = [
            {
                "id": project.id,
                "name": project.name,
                "workspace": project.workspace,
                "tasks": sum(stages[project.id].values()),
                "stages": dict(stages[project.id]),
                "waits": len(waits[project.id]),
                "on_you": sum(
                    1 for w in waits[project.id] if w.get("on", "you") == "you"
                ),
            }
            for project in place.projects
        ]
        escalated = {w["task_id"] for w in mine if w.get("task_id") is not None}
        mine = closest_first(
            mine, lambda w: w.get("task_id"), await self._left(escalated)
        )
        scope = {
            "label": place.label,
            "kind": place.key.kind.value,
            "workspaces": [c.name for c in place.workspaces],
        }
        listed = _fitted_list(
            "coordinators", coordinators, BUDGET // 2 - encoded_size(mine)
        )
        rest = _fitted_list(
            "projects",
            projects,
            BUDGET - encoded_size(mine) - encoded_size(listed) - encoded_size(scope),
        )
        return {
            "scope": scope,
            "waits": mine,
            **listed,
            **rest,
            "truncated": listed["truncated"] or rest["truncated"],
        }

    async def _left(self, task_ids: set[int]) -> dict[int, int]:
        """Each task's columns left before Done: none known without `progress`, or when it can't be read."""
        return await read_left(
            self._progress, task_ids, "`status` lists them in board order"
        )

    async def _chat(self, place: Place, args: dict[str, Any]) -> dict[str, Any]:
        """Another coordinator's chat of its person's chain, a page at a time: the organisation coordinator's alone."""
        if place.key.kind is not Kind.ORGANISATION:
            raise OutOfScope(ORGANISATION_ONLY_CHAT)
        target = await self._conversations.find(
            str(args.get("coordinator") or ""), place.person
        )
        entries, more = await self._conversations.page(
            target.key, args.get("before"), args.get("limit", LOG_PAGE)
        )
        listed = _fitted_list(
            "entries", [entry_json(e) for e in entries], BUDGET, newest=True
        )
        return {
            "coordinator": target.label,
            **listed,
            "more": more or listed["truncated"],
        }

    async def _show(self, place: Place, args: dict[str, Any]) -> dict[str, Any]:
        task_id = _number(
            args,
            "task",
            "`coordinator_show` takes a task number, like `coordinator_show(task=44)`",
        )
        return _fitted("task", await self._task_in_scope(place, task_id))

    async def _task_in_scope(self, place: Place, task_id: int) -> dict[str, Any]:
        """The task whole. Raises InvalidRequest when there is none, OutOfScope when it is another project's or another
        person's."""
        whole = await self._board.task(task_id)
        if whole is None:
            raise InvalidRequest(f"No task #{task_id}.")
        task = whole.get("task") or {}
        if task.get("project_id") not in {p.id for p in place.projects}:
            raise OutOfScope(f"#{task_id} is in a project outside your scope.")
        if not place.owns(task.get("owner_id")):
            raise OutOfScope(NOT_THEIRS.format(task=task_id))
        return whole

    async def _log(
        self,
        place: Place,
        args: dict[str, Any],
        thread: int | None = None,
        budget: int = BUDGET,
    ) -> dict[str, Any]:
        before = args.get("before")
        limit = args.get("limit", LOG_PAGE)
        entries, more = await self._conversations.page(place.key, before, limit, thread)
        listed = _fitted_list(
            "entries", [entry_json(e) for e in entries], budget, newest=True
        )
        return {**listed, "more": more or listed["truncated"]}


async def named_project(
    places: CoordinatorPlaces, place: Place, text: str, doing: str
) -> tuple[str, ScopeProject]:
    """The project `text` names (`workspace/project`, a project's name or id, `project:<id|name>`) in the
    coordinator's scope, with its workspace's name. Raises InvalidRequest (unknown, or several in scope answer to it) or
    OutOfScope (another's), saying what the coordinator `doing` ("create tasks in"): its projects."""
    every = [
        (found.workspace, found.projects[0])
        for found in await places.places(place.person)
        if found.key.kind is Kind.PROJECT and found.projects
    ]
    matches = [(c, p) for c, p in every if _names_project(text, c, p)]
    scope = {p.id for p in place.projects}
    mine = [(c, p) for c, p in matches if p.id in scope]
    if len(mine) == 1:
        return mine[0]
    if mine:
        names = ", ".join(sorted(f"{c}/{p.name}" for c, p in mine))
        raise InvalidRequest(
            f"Several projects answer to {text!r}: {names}. Name one as workspace/project."
        )
    yours = (
        ", ".join(sorted(f"{c}/{p.name}" for c, p in every if p.id in scope)) or "none"
    )
    if matches:
        names = ", ".join(sorted(f"{c}/{p.name}" for c, p in matches))
        raise OutOfScope(f"{names} is outside your scope: you {doing} {yours}.")
    raise InvalidRequest(f"No project {text!r}: you {doing} {yours}.")


def _create_key(place: Place, given: object) -> str | None:
    """A create's idempotency key, from the call's `key`: a repeated call with the same key gets the task the first one
    made. None without one: two calls that ask for the same task make two. Raises InvalidRequest for a key not text."""
    if given is None:
        return None
    if not isinstance(given, str) or not given.strip() or len(given) > MAX_KEY:
        raise InvalidRequest(
            f"`key` is the call's idempotency key: text, up to {MAX_KEY} characters."
        )
    return f"coordinator:{key_text(place.key)}:{given.strip()}"


def _number(args: dict[str, Any], name: str, usage: str) -> int:
    return whole_number(args.get(name), usage)


MAX_REQUEST_ID = 200


def _request_id(args: dict[str, Any], task_id: int) -> str:
    """The request an answer is for, as `coordinator_session` shows it: an answer never goes to a request the
    coordinator did not read. Raises InvalidRequest."""
    value = args.get("request")
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_REQUEST_ID:
        raise InvalidRequest(
            "`coordinator_answer` takes the request you answer, as `coordinator_session` shows it, like "
            f"`coordinator_answer(task={task_id}, request=..., answer=...)`."
        )
    return value.strip()


def _numbers(value: object, usage: str) -> list[int]:
    """1 to `MOST_LINKS` task numbers, each once, in order. Raises InvalidRequest."""
    if not isinstance(value, list) or not value or len(value) > MOST_LINKS:
        raise InvalidRequest(f"{usage} Up to {MOST_LINKS} tasks at once.")
    numbers: list[int] = []
    for item in value:
        number = whole_number(item, usage)
        if number not in numbers:
            numbers.append(number)
    return numbers


def _named_tasks(
    numbers: Iterable[int], views: dict[int, TaskView], place: Place
) -> str:
    """'#N (acme/api)', '#N (acme/api) and #M (globex/docs)': each task with its project."""
    names = {p.id: f"{p.workspace or place.workspace}/{p.name}" for p in place.projects}
    said = [
        f"#{n} ({names[views[n].project_id]})"
        if n in views and views[n].project_id in names
        else f"#{n}"
        for n in numbers
    ]
    return said[0] if len(said) == 1 else f"{', '.join(said[:-1])} and {said[-1]}"


def _linked(
    task: TaskView,
    done: list[int],
    views: dict[int, TaskView],
    place: Place,
    drop: bool,
    lands: bool,
) -> str:
    """What an `after` did, as its chat logs it."""
    named = _named_tasks(done, views, place)
    if drop:
        return f"Removed the links that had #{task.id} come after {named}."
    return f"Linked #{task.id} to {'land' if lands else 'start'} after {named}."


def _unchanged(
    task: TaskView,
    numbers: list[int],
    views: dict[int, TaskView],
    place: Place,
    drop: bool,
    lands: bool,
    *,
    alone: bool,
) -> str:
    """What an `after` left as it was: links it had no link to remove, or that were there already, of the same kind.
    `alone`: nothing else changed, so it is the whole answer."""
    named = _named_tasks(numbers, views, place)
    if drop:
        return (
            f"#{task.id} doesn't come after {named}: no link to remove."
            if alone
            else f"It didn't come after {named}."
        )
    what = f"{'lands' if lands else 'starts'} after {named}"
    return (
        f"#{task.id} already {what}: nothing changed."
        if alone
        else f"It already {what}."
    )


def _names_project(text: str, workspace: str, project: ScopeProject) -> bool:
    """Whether `text` names the project: `project:<id|name>`, `workspace/project`, its id, or its name."""
    kind, colon, rest = text.partition(":")
    if colon and kind.strip().lower() == Kind.PROJECT.value:
        rest = rest.strip()
        return project.id == int(rest) if _digits(rest) else _same(project.name, rest)
    if "/" in text:
        wanted_workspace, _, name = text.partition("/")
        return _same(workspace, wanted_workspace) and _same(project.name, name)
    return project.id == int(text) if _digits(text) else _same(project.name, text)


def _digits(text: str) -> bool:
    """0 to 9 only: `str.isdigit` takes "²" and "٣" too, which `int` refuses."""
    return text.isascii() and text.isdigit()


def _same(a: str, b: str) -> bool:
    return a.strip().lower() == b.strip().lower()


def signed(place: Place) -> str:
    """How the board names a coordinator acting in its person's place: "The acme/web coordinator", "The acme
    coordinator", "The organisation coordinator"."""
    if place.key.kind is Kind.ORGANISATION:
        return "The organisation coordinator"
    return f"The {place.label.removeprefix('Coordinator · ')} coordinator"


def _retryable(task: TaskView) -> bool:
    try:
        _check_retry(task)
    except (Forbidden, InvalidRequest):
        return False
    return True


def _shortened(error: str, task_id: int) -> str:
    """Why a landing failed, as a chat entry keeps it: whole, or its start and its end."""
    if len(error) <= ERROR_HEAD + ERROR_TAIL:
        return error
    return f"{error[:ERROR_HEAD]} … (cut short: `coordinator_show(task={task_id})` has it whole) … {error[-ERROR_TAIL:]}"


def _check_retry(task: TaskView) -> None:
    """A landing a coordinator may retry: the task in the column that lands, its latest landing failed, its
    landing on, not held and not landing now. Raises Forbidden or InvalidRequest, saying why."""
    if task.held:
        # The person's Retry lands a held task: only they decide to go on past the landing refusal limit.
        raise Forbidden(
            f"#{task.id} is held, a hold only your person lifts: {task.held}"
        )
    lands_in = next((c for c in task.columns if c.lands), None)
    if lands_in is None:
        raise InvalidRequest(
            f"#{task.id}'s workflow has no column that lands: nothing lands it."
        )
    if task.stage != lands_in.id:
        raise InvalidRequest(
            f"#{task.id} is in {task.label(task.stage)}, not {lands_in.label}: only a task in the column that lands has "
            "its landing retried."
        )
    if not task.lands:
        raise Forbidden(f"Landing is off for #{task.id}: that switch is your person's.")
    if task.landing in ("landing", "discarding"):
        raise InvalidRequest(f"#{task.id} is {task.landing} now: wait for it to end.")
    if task.landing != "failed":
        why = (
            f"its latest landing is {task.landing.replace('_', ' ')}"
            if task.landing
            else "it never tried to land"
        )
        raise InvalidRequest(
            f"#{task.id}'s landing didn't fail ({why}): retry-landing is for a landing that failed."
        )


def _title(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidRequest("A subtask needs a title: a first line `=== <title>`.")
    return value.strip()


def _after(value: object) -> tuple[int, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(
        isinstance(v, bool) or not isinstance(v, int) for v in value
    ):
        raise InvalidRequest("`after` lists task numbers.")
    return tuple(value)


def _pick(
    task: TaskView,
    args: dict[str, Any],
    keep: Callable[[SessionView], bool],
    latest: bool = False,
) -> list[SessionView]:
    """The task's sessions `keep` keeps, of the agent named by `agent` (its id, label or session) alone when it is
    given: with `latest`, each agent's newest session, when `keep` keeps it. The newest are found before the name
    applies: the session of an agent's earlier run names nothing."""
    sessions = list(task.sessions)
    if latest:
        newest: dict[str, SessionView] = {}
        for session in sessions:  # newest first
            newest.setdefault(session.agent, session)
        sessions = list(newest.values())
    wanted = str(args.get("agent") or "").strip().lower()
    if wanted:
        sessions = [
            s
            for s in sessions
            if wanted
            in (s.agent.lower(), s.label.lower(), (s.session_id or "").lower())
        ]
    return [s for s in sessions if keep(s)]


def _one(sessions: list[SessionView], task: TaskView, what: str) -> SessionView:
    if len(sessions) == 1:
        return sessions[0]
    if not sessions:
        raise InvalidRequest(f"#{task.id} has no {what}.")
    raise InvalidRequest(
        f"#{task.id} has several: name one with `agent` ({', '.join(s.label for s in sessions)})."
    )


def _names(agents: list[tuple[str, str]]) -> str:
    return (
        ", ".join(f"{label} ({session_id})" for label, session_id in agents)
        or "none live"
    )


def _task(args: dict[str, Any]) -> int | None:
    value = args.get("task")
    if value is None:
        return None
    return _number(args, "task", "`task` takes a task number")


def _fitted_list(
    key: str, items: list[Any], budget: int, newest: bool = False
) -> dict[str, Any]:
    """As many items as fit in `budget`: the first ones, or the last ones when `newest`."""
    kept, size = [], 0
    for item in reversed(items) if newest else items:
        size += encoded_size(item) + 2
        if size > budget:
            break
        kept.append(item)
    if newest:
        kept.reverse()
    return {key: kept, "truncated": len(kept) < len(items)}


def _fitted(key: str, value: Any) -> dict[str, Any]:
    """`value` whole when it fits in one answer, else its JSON cut short."""
    if encoded_size(value) <= BUDGET:
        return {key: value, "truncated": False}
    kept, _ = fit_text(json.dumps(value, indent=2), BUDGET - 100)
    return {key: kept + "\n… (cut short)", "truncated": True}
