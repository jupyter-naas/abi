"""What `master.*` does for the Masters, and the answers to their requests.

Only a live Master's own agent session gets an answer: a person's own Master's, or a coordinator's, and each request
records which Master asked. Each Master acts for one person (its key's), on that person's tasks alone: `tasks` lists
theirs, and `show`, `git` on a task and an `api` path that names a task refuse another person's task, or a task of no
one's, as not in its scope; its `coordinator` list, log and send reach that person's coordinators alone. A Master
waits on its own requests only, and a coordinator's Master ends with `finish`, which hands its coordinator its outcome.
Reads run at once. Every write is a request: it waits for its person to approve or deny it in the web app (or one of
the project's request approvers, when a step needs a right its person doesn't hold: `work.approvers`), and runs only
once approved, as its approver. The Master's side waits about 90 s for the answer, then hands back the
request's id to wait again; a request nobody answered expires after 30 min.

One write needs no approval: the Master's instructions to a coordinator (`master_coordinator_send`), since a coordinator
only ever acts within its own limits. They go in its chat as the Master's.

More than one process may answer: a decision is saved only on the version it was read at (`RequestLog.save`), so a
request is approved, denied or expires once, and a wait looks at its request again every `poll` seconds. The process
that approves a request runs it and holds it while it runs (`MasterRequest.running_until`, renewed every quarter of
`lease`): a start (`adopt`) and the expiry loop stop only an approved request whose hold went past, whose process is
gone, never one that another process still runs."""

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.approvers import (
    LACKS,
    LAND,
    Approvers,
    RequestApprovers,
    approve_right,
    approvers_of,
    lacking,
    right_named,
)
from naas_abi_core.services.work.master.domain.agent import MasterAgent
from naas_abi_core.services.work.master.domain.fitting import encoded_size, fit_text
from naas_abi_core.services.work.master.domain.git_policy import (
    READ_CONFIG,
    is_read,
    read_argv,
    redact,
    refusal,
)
from naas_abi_core.services.work.master.domain.models import (
    MAX_BODY,
    MAX_WHY,
    RUN_LEASE,
    WAIT,
    Action,
    ApiAction,
    GitAction,
    GitResult,
    GitRun,
    InvalidRequest,
    MasterError,
    MasterRequest,
    MasterSession,
    NotMaster,
    NotMine,
    Outcome,
    Place,
    RequestChanged,
    RequestNotFound,
    RequestState,
    RightsUnread,
)
from naas_abi_core.services.work.master.domain.routes import check_route, route_of
from naas_abi_core.services.work.master.domain.views import (
    git_json,
    place_json,
    reply_json,
    request_json,
)
from naas_abi_core.services.work.master.ports import (
    ApiDispatcher,
    MasterBoard,
    MasterCoordinators,
    MasterGit,
    MasterSessions,
    RequestLog,
    StageGates,
)

log = logging.getLogger(__name__)

OPS = "tasks, show, api, git, wait, coordinator or finish"
COORDINATOR_ACTIONS = "list, log or send"
NO_COORDINATORS = "This work service has no coordinators."
# About what one answer carries, encoded.
BUDGET = 400_000
# What a request keeps of what it did: with its body, a `wait` still fits in one answer.
OUTPUT = 300_000
EXPIRE_EVERY = 30.0
POLL = 2.0
STOPPED = "The work service stopped while this request ran: check what it did before asking again."
NOT_THEIRS = "Task {task} is not your person's task: it is not in its scope."
HANDED_OVER = "Task {task} is no longer {person}'s: the write didn't run. Ask again on a task of theirs."
# Each matches a route as `route_of` gives it, never the raw path: `/api/work/%74asks/44` is task 44's.
# A route names a task by the segment after `tasks`: the Master reaches it only for its person's task. That segment is
# ASCII digits alone (`TASK_ID`): the API reads `+46`, `46.0`, `4_6` or ` 46` as task 46 too, so any other form is
# refused, for every method (`_tasks_named`).
TASK_ID = re.compile(r"[0-9]+")
# A task's create, on its project (`POST /api/work/projects/3/tasks`), as the API routes it.
PROJECT_TASKS = re.compile(r"/api/work/projects/([0-9]+)/tasks")
NOT_A_TASK_ID = "{route} names a task by {segment!r}: name it by its number alone, like /api/work/tasks/44."
# A board: read, it holds its person's tasks alone.
BOARD_PATH = re.compile(r"^/api/(?:work/)?(?:workspaces/[^/]+/)?board$")
# Any other read that holds tasks of everyone (a list of tasks, a project's tasks, the board's changes): refused.
# `tasks` (and `show`) read its person's.
OTHER_TASKS = re.compile(r"(?:^|/)(?:tasks|changes)(?:/|$)")
NOT_A_TASK_READ = (
    "{route} reads tasks of everyone: read your person's with `master_tasks`, `master_show(id)`, "
    "`GET /api/work/board` or `GET /api/work/tasks/<id>`."
)


def _cut(text: str, budget: int = OUTPUT) -> str:
    kept, cut = fit_text(text, budget - 100)
    return kept + "\n… (cut short)" if cut else kept


def _fitted_tasks(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """As many tasks as fit in one answer, and whether the rest was left out."""
    kept: list[dict[str, Any]] = []
    size = 0
    for task in tasks:
        size += encoded_size(task) + 2
        if size > BUDGET:
            return {"tasks": kept, "truncated": True}
        kept.append(task)
    return {"tasks": kept, "truncated": False}


def _fitted_log(chat: dict[str, Any]) -> dict[str, Any]:
    """A coordinator's chat with its newest entries that fit in one answer; `more` when older ones were left out."""
    kept, size = [], 0
    for entry in reversed(chat["entries"]):
        size += encoded_size(entry) + 2
        if size > BUDGET:
            break
        kept.append(entry)
    kept.reverse()
    return {
        **chat,
        "entries": kept,
        "more": chat["more"] or len(kept) < len(chat["entries"]),
    }


def _fitted(key: str, value: Any) -> dict[str, Any]:
    """`value` whole when it fits in one answer, else its JSON cut short."""
    if encoded_size(value) <= BUDGET:
        return {key: value, "truncated": False}
    text = value if isinstance(value, str) else json.dumps(value, indent=2)
    return {key: _cut(text, BUDGET), "truncated": True}


def _redacted(argv: tuple[str, ...], result: GitResult) -> GitResult:
    """What git printed with the credentials it keeps hidden."""
    stdout = redact(argv, result.stdout, result.truncated)
    stderr = redact(argv, result.stderr, result.truncated)
    hidden = result.redacted or stdout != result.stdout or stderr != result.stderr
    return replace(result, stdout=stdout, stderr=stderr, redacted=hidden)


class Master:
    def __init__(
        self,
        sessions: MasterSessions,
        requests: RequestLog,
        api: ApiDispatcher,
        board: MasterBoard,
        git: MasterGit,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        wait: float = WAIT,
        coordinators: MasterCoordinators | None = None,
        agents: MasterAgent | None = None,
        poll: float = POLL,
        lease: timedelta = RUN_LEASE,
        approvers: RequestApprovers | None = None,
        gates: StageGates | None = None,
        gone: Callable[[MasterRequest], Awaitable[str | None]] | None = None,
    ) -> None:
        """`wait` is how long a write waits for an admin's answer before handing back its id. `coordinators`: what
        `master_coordinator_*` reaches (none: it is refused). `agents`: the Masters' lives, which `finish` ends (none: it
        is refused). `poll`: how often a wait reads its request again, for an answer another process gave. `lease`: how long this
        process holds a request it runs; it renews the hold every quarter of it. `approvers`: the rights a request needs;
        without them, its Master's person alone answers a request. `gates`: whether a move or a run start approves a
        stage, which needs `approve:<column>` too (none: no write is read as one). `gone(request)`: why its Master no
        longer acts for its person (they have no role left, its coordinator is halted), None while it does: such a
        request is denied, at an approval and by `close_gone` (none: never asked)."""
        self._gone = gone
        self._sessions = sessions
        self._requests = requests
        self._api = api
        self._board = board
        self._git = git
        self._clock = clock
        self._wait = wait
        self._coordinators = coordinators
        self._agents = agents
        self._poll = poll
        self._lease = lease
        self._approvers = approvers
        self._gates = gates
        self._answered: dict[int, asyncio.Event] = {}
        self._closing = False
        self._listeners: list[Callable[[], None]] = []

    def on_change(self, listener: Callable[[], None]) -> None:
        """Hears each request asked, answered, expired or finished."""
        self._listeners.append(listener)

    # The Master's side

    async def handle(
        self, session_id: str, op: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        """`session_id`: the agent session that asks, as the agent session service knows it."""
        asker = await self._gate(session_id)
        match op:
            case "tasks":
                person = asker.key.person
                return _fitted_tasks(
                    [
                        task
                        for task in await self._board.tasks(_optional(args, "project"))
                        if task.get("owner_id") == person
                    ]
                )
            case "show":
                task_id = _number(
                    args,
                    "id",
                    "`master_show` takes a task number, like `master_show(id=44)`",
                )
                return _fitted("task", await self._own_task(task_id, asker))
            case "api":
                return await self._api_call(args, asker)
            case "git":
                return await self._git_run(args, asker)
            case "wait":
                request_id = _number(args, "id", "wait takes a request's id")
                if not (await self._get(request_id)).asked_by(asker):
                    raise RequestNotFound(
                        f"Request {request_id} is another Master's: wait for your own requests."
                    )
                return {"request": request_json(await self.wait(request_id))}
            case "coordinator":
                return await self._coordinator(args, asker)
            case "finish":
                return await self._finish(args, asker)
        raise InvalidRequest(f"Unknown command {op!r}; use {OPS}.")

    async def _finish(
        self, args: dict[str, Any], asker: MasterSession
    ) -> dict[str, Any]:
        """A coordinator's Master is done: its outcome reaches its coordinator, and its agent session stops."""
        if self._agents is None:
            raise InvalidRequest("This work service can't end a Master with finish.")
        finished = await self._agents.finish(asker.key, args.get("outcome"))
        log.info("the Master of %s finished", finished.label)
        return {
            "finished": {
                "coordinator": finished.label,
                "request_id": finished.request_id,
            }
        }

    async def _coordinator(
        self, args: dict[str, Any], asker: MasterSession
    ) -> dict[str, Any]:
        """Reads every coordinator of its person and its chat; `send` gives one instructions, at once, with no request,
        marked as from whichever Master sent them (`asker`): a coordinator's Master's reach its own coordinator as its
        Master's. Another person's coordinators are out of its reach."""
        if self._coordinators is None:
            raise InvalidRequest(NO_COORDINATORS)
        person = asker.key.person
        action = args.get("action")
        if action == "list":
            return {"coordinators": await self._coordinators.overview(person)}
        if action not in ("log", "send"):
            raise InvalidRequest(f"coordinator takes {COORDINATOR_ACTIONS}.")
        target = args.get("target")
        if not isinstance(target, str) or not target.strip():
            raise InvalidRequest(
                "Name the coordinator: a workspace, a project, or workspace/project."
            )
        if action == "send":
            text = args.get("text")
            if not isinstance(text, str):
                raise InvalidRequest(
                    "`master_coordinator_send` takes the instructions as `text`."
                )
            sent = await self._coordinators.send(target, text, asker)  # its person's
            log.info("the Master wrote to %s", sent["coordinator"])
            return {"sent": sent}
        before = args.get("before")
        if before is not None:
            before = _number(args, "before", "before takes an entry's id")
        limit = args.get("limit", 50)
        if (
            not isinstance(limit, int)
            or isinstance(limit, bool)
            or not 1 <= limit <= 200
        ):
            raise InvalidRequest("limit takes 1 to 200 entries.")
        return {
            "log": _fitted_log(
                await self._coordinators.log(target, before, limit, person)
            )
        }

    async def _gate(self, session_id: str) -> MasterSession:
        """The live Master whose own agent session asks: a person's own, or a coordinator's."""
        sessions = [session for session in await self._sessions.all() if session.live]
        if not sessions:
            raise NotMaster(
                "No Master is running: the `master_*` tools answer a Master's own agent session only, while it runs. A person "
                "starts their own Master from the web app."
            )
        for session in sessions:
            if session.session_id is not None and session.session_id == session_id:
                return session
        raise NotMaster(
            "This agent session isn't a Master's: the `master_*` tools answer a Master's own agent session only. An "
            "agent on a task uses its task's own operations, a coordinator the `coordinator_*` tools."
        )

    async def _api_call(
        self, args: dict[str, Any], asker: MasterSession
    ) -> dict[str, Any]:
        method, path = args.get("method"), args.get("path")
        if not isinstance(method, str) or not isinstance(path, str):
            raise InvalidRequest(
                '`master_api` takes a method and a path, like `master_api(method="GET", path="/api/work/board")`.'
            )
        method, path = check_route(method, path)
        route = route_of(path)
        if named := _tasks_named(path):
            for task_id in named:
                await self._own_task(task_id, asker)
        elif (
            method == "GET"
            and not BOARD_PATH.match(route)
            and OTHER_TASKS.search(route)
        ):
            raise InvalidRequest(NOT_A_TASK_READ.format(route=route))
        if method == "GET":
            reply = await self._api.call(method, path)
            if BOARD_PATH.match(route) and reply.status == 200:
                reply = replace(reply, body=_their_board(reply.body, asker.key.person))
            fitted = _fitted("body", reply.body)
            return {
                "reply": {
                    **reply_json(reply),
                    "body": fitted["body"],
                    "truncated": reply.truncated or fitted["truncated"],
                }
            }
        body = args.get("body")
        try:
            # NaN, Infinity and numbers past a double aren't JSON: kept, they would break every page's board stream.
            # An integer past a double's range reads as Infinity in the browser: refused like it.
            if _beyond_a_double(body):
                raise ValueError
            encoded = json.dumps(body, allow_nan=False)
        except ValueError:
            raise InvalidRequest(
                "A body holds JSON numbers only: NaN, Infinity and numbers too big for a double are refused."
            ) from None
        if len(encoded) > MAX_BODY:
            raise InvalidRequest(f"A body holds at most {MAX_BODY} characters of JSON.")
        why = _why(args)
        if why is None:
            raise InvalidRequest(
                f"{method} {path} writes: ask for it with a why, and an admin approves or denies it."
            )
        return await self._ask(ApiAction(method, path, body), why, asker)

    async def _git_run(
        self, args: dict[str, Any], asker: MasterSession
    ) -> dict[str, Any]:
        argv = args.get("argv")
        if not isinstance(argv, list) or (why := refusal(argv)):
            raise InvalidRequest(why or "git takes its arguments as a list.")
        place = await self._place(args, asker)
        if is_read(argv):
            read = read_argv(argv)
            result = await self._git.run(
                place, GitRun(read, read=True, config=READ_CONFIG)
            )
            return {
                "git": git_json(_redacted(read, result)),
                "place": place_json(place),
            }
        why = _why(args)
        if why is None:
            raise InvalidRequest(
                f"`git {argv[0]}` isn't in the read-only set: ask for it with a why, and an admin approves or denies it."
            )
        return await self._ask(GitAction(place, tuple(argv)), why, asker)

    async def _own_task(self, task_id: int, asker: MasterSession) -> dict[str, Any]:
        """The task whole, when it is the asking Master's person's. Raises NotMine, not in its scope, for another
        person's task or a task of no one's."""
        whole = await self._board.show(task_id)
        task = _task_of(whole)
        if task.get("owner_id") != asker.key.person:
            raise NotMine(NOT_THEIRS.format(task=task_id))
        return whole

    async def _place(self, args: dict[str, Any], asker: MasterSession) -> Place:
        task, project = args.get("task"), args.get("project")
        if (task is None) == (project is None):
            raise InvalidRequest(
                "Say where git runs: a task (its sandbox) or a project, by its id or name (its checkout)."
            )
        if task is not None:
            task_id = _number(
                args, "task", "`task` takes a task number, like `task=44`"
            )
            await self._own_task(task_id, asker)
            return await self._board.task_place(task_id)
        if not isinstance(project, str | int) or isinstance(project, bool):
            raise InvalidRequest("project takes a project's id or name.")
        # A checkout is the clone in the asking Master's own sandbox.
        place = await self._board.project_place(str(project))
        return replace(place, session_id=asker.session_id)

    async def _ask(
        self, action: Action, why: str, asker: MasterSession
    ) -> dict[str, Any]:
        draft = MasterRequest(
            0,
            action,
            why,
            self._clock(),
            master=asker.key,
            master_label=asker.label,
            master_run=asker.run_id,
        )
        if (nobody := (await self.approvers(draft)).nobody) is not None:
            raise InvalidRequest(nobody)
        request = await self._requests.add(draft)
        log.info(
            "the Master (%s) asks for request %s (%s)",
            asker.key,
            request.id,
            request.kind.value,
        )
        self._changed()
        return {"request": request_json(await self.wait(request.id))}

    async def wait(
        self, request_id: int, timeout: float | None = None
    ) -> MasterRequest:
        """The request once answered and run, or still pending after `timeout` (the wait set up front)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + (self._wait if timeout is None else timeout)
        while True:
            # Before reading where it stands: an answer that comes during the read sets it.
            event = self._answered.setdefault(request_id, asyncio.Event())
            try:
                request = await self._expire_if_due(await self._get(request_id))
            except RequestNotFound:
                self._answered.pop(request_id, None)
                raise
            remaining = deadline - loop.time()
            if request.settled:
                self._answered.pop(request_id, None)
                return request
            if remaining <= 0 or self._closing:
                return request
            if request.state is RequestState.PENDING:
                remaining = min(
                    remaining,
                    max((request.expires_at - self._clock()).total_seconds(), 0) + 0.01,
                )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(event.wait(), min(remaining, self._poll))

    # The answering side: its person, or a request approver

    async def approvers(self, request: MasterRequest) -> Approvers:
        """Who may answer the request: its Master's person, and the project's request approvers when the write needs a
        right that person doesn't hold. Without `approvers`, its person alone."""
        person = request.master.person
        if self._approvers is None:
            return Approvers(person)
        return await approvers_of(
            self._approvers,
            person,
            await self.project_of(request),
            await self._rights(request),
            _task_of_write(request),
        )

    async def _rights(self, request: MasterRequest) -> tuple[str, ...]:
        """The rights the write needs, as its person's own call would: its step (`api:<METHOD> <path>`,
        `git:<command>`), and `approve:<column>` for a move, a run start or a create that approves a stage. A gate
        that can't be read now counts as one: the approvers settle it, and the write's own call checks it again.

        A move, an approval or a run start that lands the task needs the right to land (`land`) in place of the
        approval."""
        step = _step(request)
        match request.action:
            case ApiAction(method, path, body) if (
                self._gates is not None and method.upper() == "POST"
            ):
                landing = await self._landing(self._gates, path, body)
                if landing is not None:
                    if _ending(path) == "approve":
                        step = f"move:{landing}"  # not `work:ApproveStage`
                    gate = await self._stage_gate(self._gates, path, {"stage": landing})
                    beside = () if gate is None else (approve_right(gate),)
                    return (step, *beside, LAND)
                gate = await self._stage_gate(self._gates, path, body)
                if gate is not None:
                    return (step, approve_right(gate))
        return (step,)

    @staticmethod
    async def _landing(gates: StageGates, path: str, body: Any) -> str | None:
        """The column a POST moves a task to when that lands it: by a move, an approval, or a run start. None else, and
        when it can't be read now: the write then needs the approval, which an administrator holds."""
        body = body if isinstance(body, dict) else {}
        named = _tasks_named(path, refuse=False)
        ending = _ending(path)
        if not named or ending not in ("move", "approve", "runs"):
            return None
        stage = body.get("stage") or body.get("column")
        target = None if stage is None else str(stage)
        try:
            if ending == "runs":
                agent = body.get("agent")
                if agent is None:
                    return None
                return await gates.lands(named[0], agent=str(agent))
            if ending == "approve":
                target = await gates.approval(named[0], target)
            if target is not None:
                return await gates.lands(named[0], stage=target)
        except asyncio.CancelledError:
            raise
        except (
            Exception
        ):  # one request's landing never fails another's list or approval
            log.warning(
                "Whether a Master's write to %s lands a task can't be read",
                route_of(path),
                exc_info=True,
            )
        return None

    @staticmethod
    async def _stage_gate(gates: StageGates, path: str, body: Any) -> str | None:
        """The column a POST approves, read as the API reads its body (`str(...)`): a move (`stage` or `column`), an
        approval of a named `stage`, a run start (`agent`), a create on a project (`stage`, in the workflow `workflow_id` names, else the project's). None
        when it approves none."""
        body = body if isinstance(body, dict) else {}
        stage = body.get("stage") or body.get("column")  # as the API's move reads it
        agent = body.get("agent")
        route = route_of(path)
        created = PROJECT_TASKS.fullmatch(route)
        named = _tasks_named(path, refuse=False)
        ending = _ending(path)
        try:
            if created is not None and stage is not None:
                workflow = body.get("workflow_id")
                return await gates.create_gate(
                    int(created.group(1)),
                    str(stage),
                    None if workflow is None else int(workflow),
                )
            if named and ending in ("move", "approve") and stage is not None:
                return await gates.gate(named[0], stage=str(stage))
            if named and ending == "runs" and agent is not None:
                return await gates.gate(named[0], agent=str(agent))
        except asyncio.CancelledError:
            raise
        except Exception:  # one request's gate never fails another's list or approval
            log.warning(
                "The gate of a Master's write to %s can't be read: approvers settle it",
                route,
                exc_info=True,
            )
            return str(stage if stage is not None else agent)
        return None

    async def _lacking(self, request: MasterRequest, by: Actor | None) -> str | None:
        """Why the approver may not run the write now, None when they may: each right it needs, checked for them as it
        runs. A right lost since the approval stops it."""
        if by is None or self._approvers is None:
            return None
        right = await lacking(
            self._approvers,
            by.id,
            await self.project_of(request),
            await self._rights(request),
            _task_of_write(request),
        )
        return (
            None
            if right is None
            else LACKS.format(who=by.name or by.id, right=right_named(right))
        )

    async def project_of(self, request: MasterRequest) -> int | None:
        """The project a write is on: its git place's, the project a create names, the task its API path names, else
        none (the organisation)."""
        match request.action:
            case GitAction(place, _):
                return place.project_id
            case ApiAction(_, path, _) if (
                created := PROJECT_TASKS.fullmatch(route_of(path))
            ) is not None:
                return int(created.group(1))
            case ApiAction(_, path, _) if named := _tasks_named(path, refuse=False):
                try:
                    whole = await self._board.show(named[0])
                except MasterError:
                    return None
                task = _task_of(whole)
                project = task.get("project_id")
                return project if isinstance(project, int) else None
        return None

    async def _handed_over(self, request: MasterRequest) -> str | None:
        """Why the request's write may no longer run: a task it names is not its Master's person's now (or is gone).
        None when it names no task, or each is still theirs. Raises RightsUnread when a task can't be read."""
        match request.action:
            case GitAction(place, _):
                named: tuple[int, ...] = (
                    (place.task_id,) if place.task_id is not None else ()
                )
            case ApiAction(_, path, _):
                try:
                    named = _tasks_named(path)
                except InvalidRequest as refused:
                    return str(
                        refused
                    )  # never asked so: a request kept before the rule
            case _:
                named = ()
        for task_id in named:
            try:
                owner = _task_of(await self._board.show(task_id)).get("owner_id")
            except InvalidRequest:
                owner = None  # no such task: not its person's
            except MasterError as fault:
                # A read error (the work API did not answer) decides nothing: the request stays pending.
                raise RightsUnread(
                    f"Request {request.id}: task {task_id} could not be read now, so nothing changed and it is still "
                    "pending: approve it again later."
                ) from fault
            if owner != request.master.person:
                return HANDED_OVER.format(task=task_id, person=request.master.person)
        return None

    async def _may(self, request: MasterRequest, by: Actor, approve: bool) -> None:
        why = (await self.approvers(request)).refusal(request.id, by.id, approve)
        if why is not None:
            raise InvalidRequest(why)

    async def pending(self) -> list[MasterRequest]:
        await self.expire_due()
        return await self._requests.pending()

    async def latest(self, limit: int = 50) -> list[MasterRequest]:
        await self.expire_due()
        return await self._requests.latest(limit)

    async def overview(
        self, limit: int = 50, person: str | None = None
    ) -> tuple[list[MasterRequest], list[MasterRequest]]:
        """The pending requests and the latest ones without their output, with what fell due expired once: what every
        open page gets on each change. With `person`, the latest are that person's Masters' alone (the limit counts
        theirs)."""
        await self.expire_due()
        pending = await self._requests.pending()
        if person is not None:
            return pending, await self._requests.latest_of(person, limit, outputs=False)
        return pending, await self._requests.latest(limit, outputs=False)

    async def request(self, request_id: int) -> MasterRequest:
        return await self._expire_if_due(await self._get(request_id))

    async def approve(
        self, request_id: int, comment: str | None = None, *, by: Actor
    ) -> MasterRequest:
        """Runs the request, an `api` call as `by` who approves it, and records what it did and who approved it.
        Raises InvalidRequest when `by` may not approve it (`approvers`), or once it was answered or expired. A write on
        a task that is no longer its person's (handed over since it was asked) never runs: it is denied, and says why."""
        asked = await self._get(request_id)
        await self._may(asked, by, approve=True)
        if (
            gone := await self._gone_now(asked) or await self._handed_over(asked)
        ) is not None:
            log.info("request %s: %s", request_id, gone)
            request = await self._decide(request_id, RequestState.DENIED, gone, by)
            self._settle(request.id)
            return request
        request = await self._decide(request_id, RequestState.APPROVED, comment, by)
        request, outcome = await self._run_held(request, by)
        request = await self._save_outcome(request, outcome)
        log.info(
            "request %s ran%s",
            request.id,
            f": {outcome.error}" if outcome.error else "",
        )
        self._settle(request.id)
        return request

    async def _gone_now(self, request: MasterRequest) -> str | None:
        """`gone`, asked at an approval. A read error decides nothing: RightsUnread, and the request stays pending."""
        if self._gone is None:
            return None
        try:
            return await self._gone(request)
        except Exception as fault:
            log.exception(
                "request %s: whether its Master acts for its person was not read",
                request.id,
            )
            raise RightsUnread(
                f"Request {request.id}: whether its Master still acts for its person could not be read now, so "
                "nothing changed and it is still pending: approve it again later."
            ) from fault

    async def close_gone(self) -> int:
        """Each pending request whose Master no longer acts for its person (`gone`) is denied with why, by the work
        service: nothing of it runs, and its "Needs you" item closes. The number denied here. A request whose `gone`
        can't be read stays pending (a read error decides nothing): the next check asks again."""
        if self._gone is None:
            return 0
        count = 0
        for request in await self.pending():
            try:
                why = await self._gone(request)
                if why is None:
                    continue
                denied = await self._decide(request.id, RequestState.DENIED, why)
            except InvalidRequest:
                continue  # answered or expired meanwhile
            except Exception:
                log.exception(
                    "request %s was not closed for its gone person", request.id
                )
                continue
            self._settle(denied.id)
            count += 1
        return count

    async def deny(
        self, request_id: int, comment: str | None = None, *, by: Actor
    ) -> MasterRequest:
        """`by`: who denied it: its person, or an approver who could approve it. Raises InvalidRequest when they may
        not."""
        await self._may(await self._get(request_id), by, approve=False)
        request = await self._decide(request_id, RequestState.DENIED, comment, by)
        self._settle(request.id)
        return request

    async def _decide(
        self,
        request_id: int,
        state: RequestState,
        comment: str | None,
        by: Actor | None = None,
    ) -> MasterRequest:
        """Saved on the version it was read at: of two answers at once, one wins and the other reads it answered."""
        comment = (comment or "").strip() or None
        while True:
            request = await self._expire(await self._get(request_id))
            if request.state is not RequestState.PENDING:
                raise InvalidRequest(
                    f"Request {request_id} is {request.state.value} already: it can't be answered again."
                )
            decided = request.decided(state, comment, self._clock(), by)
            if state is RequestState.APPROVED:
                decided = replace(decided, running_until=self._clock() + self._lease)
            try:
                request = await self._requests.save(decided)
            except RequestChanged:
                continue  # read it again: answered or expired since
            break
        self._changed()
        return request

    async def _run_held(
        self, request: MasterRequest, by: Actor | None
    ) -> tuple[MasterRequest, Outcome]:
        """Runs the request and renews this process's hold on it meanwhile. Gives the request as last saved."""
        held = [request]
        done = asyncio.Event()

        async def renew() -> None:
            while True:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(done.wait(), self._lease.total_seconds() / 4)
                    return
                try:
                    held[0] = await self._requests.save(
                        replace(held[0], running_until=self._clock() + self._lease)
                    )
                except RequestChanged:
                    log.warning(
                        "request %s was saved by another process as it ran: its hold is not renewed",
                        request.id,
                    )
                    return
                except Exception:
                    log.exception("renewing the hold on request %s failed", request.id)

        renewing = asyncio.create_task(renew())
        try:
            outcome = await self._run(request, by)
        finally:
            done.set()
            await renewing
        return held[0], outcome

    async def _save_outcome(
        self, request: MasterRequest, outcome: Outcome
    ) -> MasterRequest:
        """Records what the request did, also when this process lost its hold as it ran: another process stopped it
        (`stop_abandoned`), or a renewal of the hold was written but gave no answer. The action ran, so its outcome is
        saved on the request as it is read again, and replaces the STOPPED that another process recorded. Only this
        process ran it: an approval runs once."""
        while True:
            try:
                return await self._requests.save(
                    request.finished(outcome, self._clock())
                )
            except RequestChanged:
                log.warning(
                    "request %s was saved by another process as it ran: its outcome is saved on the latest version",
                    request.id,
                )
                request = await self._get(request.id)

    async def _run(self, request: MasterRequest, by: Actor | None) -> Outcome:
        action = request.action
        try:
            if (lacked := await self._lacking(request, by)) is not None:
                return Outcome(error=f"{lacked}: it did not run.")
            match action:
                case ApiAction(method, path, body):
                    reply = await self._api.call(method, path, body, as_actor=by)
                    text = (
                        reply.body
                        if isinstance(reply.body, str)
                        else json.dumps(reply.body, indent=2)
                    )
                    return Outcome(
                        output=_cut(text) if reply.body is not None else None,
                        status=reply.status,
                    )
                case GitAction(place, argv):
                    result = _redacted(
                        argv, await self._git.run(place, GitRun(argv), by=by)
                    )
                    output = result.stdout + (
                        f"\n{result.stderr}"
                        if result.stdout and result.stderr
                        else result.stderr
                    )
                    error = (
                        "git was stopped: it ran out of time."
                        if result.timed_out
                        else None
                    )
                    return Outcome(
                        output=_cut(output) or None, code=result.code, error=error
                    )
        except MasterError as error:
            return Outcome(error=str(error))
        except Exception as error:
            log.exception("request %s failed", request.id)
            return Outcome(error=f"Unexpected failure: {error}")
        raise AssertionError(action)

    # Time

    def close(self) -> None:
        """As the work service stops: the Master waiting for an answer hears its request still pending, to wait again
        once the service is back. The request stays pending."""
        self._closing = True
        for event in self._answered.values():
            event.set()

    async def adopt(self) -> None:
        """As the work service starts: what went past its expiry while it was down expires, and an approved request
        whose process stopped in the middle of it says so. An approved request that another process still holds goes on
        running there. The others stay pending, and run only once approved."""
        await self.expire_due()
        await self.stop_abandoned()

    async def stop_abandoned(self) -> None:
        """An approved request that no process holds any longer (`MasterRequest.abandoned`) finishes as stopped."""
        for request in await self._requests.unfinished():
            if not request.abandoned(self._clock()):
                continue
            with contextlib.suppress(
                RequestChanged
            ):  # another process finished it or renewed its hold since
                await self._requests.save(
                    request.finished(Outcome(error=STOPPED), self._clock())
                )
                self._changed()

    async def expire_due(self) -> None:
        for request in await self._requests.pending():
            await self._expire_if_due(request)

    async def keep_expiring(self, every: float = EXPIRE_EVERY) -> None:
        """Expires requests as they fall due, and stops the approved ones whose process is gone, so open pages hear
        of it."""
        while True:
            await asyncio.sleep(every)
            try:
                await self.expire_due()
                await self.stop_abandoned()
            except Exception:
                log.exception("expiring the Master's requests failed")

    async def _expire_if_due(self, request: MasterRequest) -> MasterRequest:
        if (
            request.state is not RequestState.PENDING
            or self._clock() < request.expires_at
        ):
            return request
        return await self._expire(request)

    async def _expire(self, request: MasterRequest) -> MasterRequest:
        """Saved on the version it was read at: when an answer came first, that answer stands."""
        while (
            request.state is RequestState.PENDING
            and self._clock() >= request.expires_at
        ):
            try:
                request = await self._requests.save(
                    request.decided(RequestState.EXPIRED, None, self._clock())
                )
            except RequestChanged:
                request = await self._get(request.id)
                continue
            log.info("request %s expired unanswered", request.id)
            self._settle(request.id)
        return request

    async def _get(self, request_id: int) -> MasterRequest:
        request = await self._requests.get(request_id)
        if request is None:
            raise RequestNotFound(f"No request {request_id}.")
        return request

    def _settle(self, request_id: int) -> None:
        if event := self._answered.pop(request_id, None):
            event.set()
        self._changed()

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()


def _step(request: MasterRequest) -> str:
    """The write as the approvers are asked about it: `api:<METHOD> <path>` or `git:<command>`."""
    match request.action:
        case ApiAction(method, path, _):
            return f"api:{method} {path.partition('?')[0]}"
        case GitAction(_, argv):
            return f"git:{argv[0] if argv else ''}"
    return request.kind.value


def _ending(path: str) -> str:
    """The last segment of the route an API path reaches: `move`, `approve`, `land`."""
    return route_of(path).rsplit("/", 1)[-1]


def _task_of_write(request: MasterRequest) -> int | None:
    """The task a write is on, whose own resource its rights are checked on: its git place's, else the first its API
    path names; None for a write on no task."""
    match request.action:
        case GitAction(place, _):
            return place.task_id
        case ApiAction(_, path, _):
            named = _tasks_named(path, refuse=False)
            return named[0] if named else None
    return None


def _tasks_named(path: str, refuse: bool = True) -> tuple[int, ...]:
    """Each task an API path names, read on the route it reaches: the segment after each `tasks` segment. Raises
    InvalidRequest for one not named by ASCII digits alone (`+46`, `46.0`, `4_6`, ` 46`), which the API would read
    as a task number too; without `refuse`, such a segment names none."""
    route = route_of(path)
    segments = route.split("/")
    named = []
    for at, segment in enumerate(segments[:-1]):
        if segment != "tasks":
            continue
        following = segments[at + 1]
        if TASK_ID.fullmatch(following):
            named.append(int(following))
        elif refuse:
            raise InvalidRequest(NOT_A_TASK_ID.format(route=route, segment=following))
    return tuple(named)


def _their_board(body: Any, person: str) -> Any:
    """The board as one person's Master reads it: their tasks alone, with their tasks' states, sessions and waits."""
    if not isinstance(body, dict) or not isinstance(body.get("tasks"), list):
        return body
    tasks = [
        t for t in body["tasks"] if isinstance(t, dict) and t.get("owner_id") == person
    ]
    ids = {t.get("id") for t in tasks}
    kept: dict[str, Any] = {**body, "tasks": tasks}
    if isinstance(body.get("states"), list):
        kept["states"] = [
            s for s in body["states"] if isinstance(s, dict) and s.get("task_id") in ids
        ]
    if isinstance(body.get("sessions"), dict):
        kept["sessions"] = {
            k: v for k, v in body["sessions"].items() if _number_of(k) in ids
        }
    if isinstance(body.get("waits"), list):
        kept["waits"] = [
            w
            for w in body["waits"]
            if isinstance(w, dict)
            and (
                w.get("task_id") in ids
                or (w.get("task_id") is None and w.get("person") == person)
            )
        ]
    for name in ("archived",):
        if isinstance(body.get(name), list):
            kept[name] = [
                t
                for t in body[name]
                if isinstance(t, dict) and t.get("owner_id") == person
            ]
    return kept


def _task_of(whole: dict[str, Any]) -> dict[str, Any]:
    """The task of what `show` gives: its `task`, else itself."""
    task = whole.get("task")
    return task if isinstance(task, dict) else whole


def _number_of(text: Any) -> int | None:
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _optional(args: dict[str, Any], name: str) -> str | None:
    value = args.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise InvalidRequest(f"{name} takes a name or an id.")
    return str(value)


def _number(args: dict[str, Any], name: str, message: str) -> int:
    value = args.get(name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise InvalidRequest(f"{message}.")
    return value


def _why(args: dict[str, Any]) -> str | None:
    """The reason a write gives the admin; None when it gives none."""
    why = args.get("why")
    if why is None or (isinstance(why, str) and not why.strip()):
        return None
    if not isinstance(why, str) or len(why) > MAX_WHY:
        raise InvalidRequest(f"why takes a reason of at most {MAX_WHY} characters.")
    return why.strip()


def _beyond_a_double(value: Any) -> bool:
    """Whether a JSON value holds an integer too big for a double, which no browser reads as itself."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        try:
            float(value)
        except OverflowError:
            return True
        return False
    if isinstance(value, dict):
        return any(_beyond_a_double(item) for item in value.values())
    if isinstance(value, list):
        return any(_beyond_a_double(item) for item in value)
    return False
