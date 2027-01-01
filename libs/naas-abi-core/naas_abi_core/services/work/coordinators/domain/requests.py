"""Requests a coordinator's person approves.

A coordinator may ask its person for what it may never do alone, from its main session or one of its threads:
`coordinator_ask(task, steps, reason)` holds 1 to `MAX_STEPS` steps on one task of its scope (its person's), run in order
once approved: `land`, `move:<column>`, `lift-hold`, `landing:on`, `landing:off`. Its reason holds its diagnosis and
what each step will do. Its chat logs the request as a `request` entry, which its person hasn't read until they open
the chat.

Who settles a request comes from `RequestApprovers` (`work.approvers`), asked per step: its person, and the project's
request approvers too when a step needs a right the person doesn't hold; then only those approve it. They settle it
from the web app (`approve`, `decline`, with who they are as `by`, which the request records): no op of a coordinator,
and no route the Master's `api` reaches, does. On Approve, a task gone, archived, handed over to another person, or
moved or changed since it was asked makes the request `stale`, and nothing runs. Otherwise each step runs as its
approver, through their own path, never as the coordinator, in order, and the first refusal stops the rest: the request ends `failed`, saying why and which steps ran. Either way the task gets a note, the chat a `request`
entry with how it ended as fields, and the coordinator wakes with the outcome. A request whose task is archived or
deleted meanwhile goes stale on the 30 s tick. A thread's request keeps its entries in the thread's log, and its outcome
wakes the thread; one that can't take it any more (wrapped up, closed) leaves it to the coordinator's main session.

One open request per task: asking again replaces the coordinator's own open one there (`replaced`). At most
`MAX_OPEN_REQUESTS` open per coordinator. An open request is its approvers' to settle, not the coordinator's: it is no
open item, so a coordinator doesn't stay up waiting for its person.

A coordinator of any kind may ask for a Master of its own: `coordinator_master_ask(reason, task?)`, its
diagnosis and what it needs the Master for as its reason. Such a request (kind `master`) has no steps and names a task
only when given one; it counts toward `MAX_OPEN_REQUESTS`, and takes no part in the one-per-task rule. Each coordinator
has one open Master request or one Master, live or starting: asking again replaces its open one, and asking while its
Master runs is refused. Approve starts the Master (`CoordinatorMasters.start`): a start refused before anything starts
leaves the request open and says why, so it can be fixed and approved again; otherwise it ends `approved`, and its Master
starts. Its task moving changes nothing: a Master's request goes stale only once its coordinator is
switched off, found on Approve or by the tick.

A settled request owes follow-ups (`FollowUp`): the task's note of an approved request's steps, the chat's `request`
entry, and its coordinator's wake. They are kept with the settle, each marked once done; the tick's sweep (`sweep`) runs
those a stop left owed, once `FOLLOW_UP_LEASE` has passed since the settle. Each runs at least once."""

import asyncio
import logging
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.approvers import (
    LACKS,
    Approvers,
    RequestApprovers,
    approvers_of,
    lacking,
    right_named,
)
from naas_abi_core.services.work.coordinators.domain.conversations import (
    Conversations,
    your_master,
)
from naas_abi_core.services.work.coordinators.domain.coordinators import Coordinators
from naas_abi_core.services.work.coordinators.domain.models import (
    NOT_THEIRS,
    ActionRefused,
    CoordinatorError,
    CoordinatorKey,
    CoordinatorNotFound,
    EntryKind,
    InvalidRequest,
    Kind,
    NewEntry,
    OutOfScope,
    Place,
    RequestOutcome,
    whole_number,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    MASTER_IDLE_MINUTES,
    MAX_DECLINE_REASON,
    MAX_OPEN_REQUESTS,
    MAX_REQUEST_REASON,
    MAX_STEPS,
    STEPS,
    ChangedMeanwhile,
    CoordinatorRequest,
    FollowUp,
    RequestDraft,
    RequestKind,
    RequestNotFound,
    RequestRefused,
    RequestState,
    RequestTask,
    RightsUnread,
    Step,
    StepKind,
    parse_step,
    rights,
    says,
    step_rights,
)
from naas_abi_core.services.work.coordinators.ports import CoordinatorPlaces
from naas_abi_core.services.work.coordinators.request_ports import (
    CoordinatorMasters,
    CoordinatorRequests,
    RequestTasks,
)

log = logging.getLogger(__name__)

TICK_SECONDS = 30.0
FOLLOW_UP_LEASE = 60.0  # seconds after a settle before the sweep runs what it still owes: an approval in flight runs its own
PREFIX = "Coordinator · "  # how a project's or workspace's label starts
USAGE = '`coordinator_ask` takes a task number and 1 to {n} steps, like `coordinator_ask(task=44, steps=["landing:off", "move:done"], reason=...)`.'
MASTER_USAGE = (
    "`task` takes a task number, like `coordinator_master_ask(task=44, reason=...)`."
)
SEND = "coordinator_master_send"
MASTER_ASK = "coordinator_master_ask"
STATUS = "coordinator_master_status"
NO_MASTERS = "This work service starts no Master for a coordinator."
# How a settled request reads, in the chat (`entry`) and in what wakes its coordinator (`wake`).
ENDED = {
    RequestState.APPROVED: "approved",
    RequestState.DECLINED: "declined",
    RequestState.FAILED: "approved (and failed)",
    RequestState.STALE: "stale",
    RequestState.REPLACED: "replaced",
}


STEPS_REASON = "your diagnosis and what each step will do"
MASTER_REASON = "your diagnosis, which the Master starts from, and what you need it for"


def reason_text(text: object, what: str = STEPS_REASON) -> str:
    """Why a coordinator asks: `what` the reason holds (a Master's: `MASTER_REASON`). Trimmed, not empty, within
    MAX_REQUEST_REASON."""
    if not isinstance(text, str) or not text.strip():
        raise InvalidRequest(
            f"Give your reason as the text: {what}, which your person reads before answering."
        )
    text = text.strip()
    if len(text) > MAX_REQUEST_REASON:
        raise InvalidRequest(
            f"That reason is {len(text):,} characters: keep it under {MAX_REQUEST_REASON:,}."
        )
    return text


def decline_text(text: object) -> str | None:
    """Why it was declined, if they said: trimmed, None when empty, within MAX_DECLINE_REASON."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise InvalidRequest("A reason is text.")
    text = text.strip()
    if len(text) > MAX_DECLINE_REASON:
        raise InvalidRequest(
            f"That reason is {len(text):,} characters: keep it under {MAX_DECLINE_REASON:,}."
        )
    return text or None


class Requests:
    def __init__(
        self,
        store: CoordinatorRequests,
        coordinators: Coordinators,
        conversations: Conversations,
        places: CoordinatorPlaces,
        tasks: RequestTasks,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        every: float = TICK_SECONDS,
        masters: CoordinatorMasters | None = None,
        approvers: RequestApprovers | None = None,
        rights: Callable[[CoordinatorKey], Awaitable[str | None]] | None = None,
    ) -> None:
        """`masters`: the coordinators' Masters, which an approved Master's request starts. Without them, no
        coordinator asks for one. `approvers`: the rights each step needs; without them, its person alone settles a
        request, and may do each step. `rights(key)`: why its coordinator may no longer act for its person (its person
        left, lost the right, or their account can't act), None while it may: checked again at each approval, so a
        request of a person who lost their role is never run (None: never asked)."""
        self._masters = masters
        self._rights = rights
        self._approvers = approvers
        self._store = store
        self._coordinators = coordinators
        self._conversations = conversations
        self._places = places
        self._tasks = tasks
        self._clock = clock
        self._every = every
        # One request asked or settled at a time on a task: Approve checks and runs its steps under its task's lock, so a
        # second click, a decline, an ask or the tick can't settle the same request meanwhile. A slow landing holds up only
        # its own task. Asks also take `_asking` (after their task's, never the other way), so the cap counts what is open.
        # A Master's request goes by its coordinator's lock instead, as its one-at-a-time rule is its coordinator's.
        self._locks: weakref.WeakValueDictionary[tuple, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._asking = asyncio.Lock()
        self._loop: asyncio.Task | None = None
        self._waking: set[asyncio.Task] = set()
        self._last_wake: dict[
            CoordinatorKey, asyncio.Task
        ] = {}  # each coordinator's latest wake: the next waits on it
        self._following: set[int] = (
            set()
        )  # requests whose follow-ups this process runs now: the sweep leaves them
        self._listeners: list[Callable[[], None]] = []

    def on_change(self, listener: Callable[[], None]) -> None:
        """Hears each request kept open (asked, or asked again in place of another) and each one settled."""
        self._listeners.append(listener)

    def _changed(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                log.exception("a listener of the requests failed")

    # Reading

    async def get(self, request_id: int) -> CoordinatorRequest:
        found = await self._store.get(request_id)
        if found is None:
            raise RequestNotFound(f"There is no request {request_id}.")
        return found

    async def open(self, key: CoordinatorKey | None = None) -> list[CoordinatorRequest]:
        return await self._store.open(key)

    async def last_settled(
        self, keys: Sequence[CoordinatorKey], limit: int
    ) -> list[CoordinatorRequest]:
        """The `limit` requests of these coordinators settled last, the last settled first."""
        return await self._store.settled(keys, limit)

    async def open_counts(
        self, keys: list[CoordinatorKey]
    ) -> dict[CoordinatorKey, int]:
        return await self._store.open_counts(keys)

    # Asking, by a coordinator

    async def ask(
        self,
        place: Place,
        task_id: object,
        steps: object,
        reason: object,
        thread: int | None = None,
    ) -> tuple[CoordinatorRequest, CoordinatorRequest | None]:
        """Keeps the request, open, and logs it in the coordinator's chat, or in its `thread` that asked it: it,
        and the coordinator's open request on the same task it replaced, if any. Raises InvalidRequest (a step unknown,
        none or too many, no reason, a task gone, archived or without that column), Forbidden (a step no request holds), OutOfScope (a task of another project) or
        RequestRefused (another coordinator's request open on the task, too many open)."""
        number = whole_number(task_id, USAGE.format(n=MAX_STEPS))
        parsed = _steps(steps)
        why = reason_text(reason)
        async with self._lock(("task", number)), self._asking:
            # Read under the lock: an Approve in flight on the task finishes first, so the request keeps the task as it
            # is after it, not a column and change already gone.
            task = await self._tasks.task(number)
            if task is None:
                raise InvalidRequest(f"No task #{number}.")
            if task.project_id not in {p.id for p in place.projects}:
                raise OutOfScope(f"#{number} is in a project outside your scope.")
            if not place.owns(task.owner_id):
                raise OutOfScope(NOT_THEIRS.format(task=number))
            if task.archived:
                raise InvalidRequest(f"#{number} is archived: it takes no changes.")
            resolved = tuple(_resolve(task, kind, column) for kind, column in parsed)
            _no_racing_land(task, resolved)
            opened = await self._store.open()
            here = [
                r for r in opened if r.task_id == number and not r.for_master
            ]  # a Master's takes no part
            others = [r for r in here if r.key != place.key]
            if others:
                raise RequestRefused(
                    f"#{number} has request {others[0].id} of another coordinator open: one open request per task. "
                    "It is settled first."
                )
            # One chat's request replaces only its own: another chat of the same coordinator, its main session or
            # one of its threads, waits for the outcome of its own, which a replacement would never bring it.
            elsewhere = [r for r in here if r.thread_id != thread]
            if elsewhere:
                raise RequestRefused(
                    f"#{number} has request {elsewhere[0].id} open from {_chat(elsewhere[0].thread_id)}: one open request "
                    "per task. Your person settles it first."
                )
            replaced = here[0] if here else None
            mine = [r for r in opened if r.key == place.key and r is not replaced]
            if len(mine) >= MAX_OPEN_REQUESTS:
                raise RequestRefused(
                    f"You have {len(mine)} requests open, as many as a coordinator may: your person settles some first."
                )
            draft = RequestDraft(
                place.key,
                number,
                resolved,
                why,
                task.stage,
                task.changed_at,
                thread_id=thread,
            )
            await self._settleable(
                place.person,
                task.project_id,
                rights(resolved, task.stage, task),
                task.id,
            )
            request, replaced = await self._keep(draft, replaced)
        if replaced is not None:
            await self._log(
                replaced,
                f"Request {replaced.id} on #{number} was replaced by request {request.id}.",
            )
        await self._log(request, f"Asks to {request.says} on #{number}: {why}")
        return request, replaced

    async def ask_master(
        self, place: Place, task_id: object, reason: object
    ) -> tuple[CoordinatorRequest, CoordinatorRequest | None]:
        """A Master of its own, kept open and logged in the coordinator's chat: it, and the coordinator's open
        Master request it replaced, if any. Raises InvalidRequest (no reason, a task gone or archived), OutOfScope (a task
        of another project) or RequestRefused (its Master runs, too many open)."""
        masters = self._masters_or_refuse()
        number = None if task_id is None else whole_number(task_id, MASTER_USAGE)
        why = reason_text(reason, MASTER_REASON)
        async with self._lock(("master", place.key)):
            task = None
            if number is not None:
                task = await self._tasks.task(number)
                if task is None:
                    raise InvalidRequest(f"No task #{number}.")
                if task.project_id not in {p.id for p in place.projects}:
                    raise OutOfScope(f"#{number} is in a project outside your scope.")
                if not place.owns(task.owner_id):
                    raise OutOfScope(NOT_THEIRS.format(task=number))
                if task.archived:
                    raise InvalidRequest(
                        f"#{number} is archived: name a task on the board, or none."
                    )
            master = await masters.master(place.key)
            if master is not None and master.running:
                raise RequestRefused(
                    f"Y{your_master(master.request_id)[1:]} is {'live' if master.live else 'starting'}: one Master "
                    f"at a time. Talk to it with `{SEND}`."
                )
            async with self._asking:
                mine = await self._store.open(place.key)
                replaced = next((r for r in mine if r.for_master), None)
                others = [r for r in mine if r is not replaced]
                if len(others) >= MAX_OPEN_REQUESTS:
                    raise RequestRefused(
                        f"You have {len(others)} requests open, as many as a coordinator may: your person settles some first."
                    )
                draft = RequestDraft(
                    place.key,
                    number,
                    (),
                    why,
                    task.stage if task else None,
                    None,
                    RequestKind.MASTER,
                )
                await self._settleable(
                    place.person,
                    task.project_id
                    if task is not None
                    else (
                        place.key.project_id if place.key.kind is Kind.PROJECT else None
                    ),
                    ("master",),
                )
                request, replaced = await self._keep(draft, replaced)
        if replaced is not None:
            await self._log(
                replaced,
                f"Request {replaced.id} for a Master was replaced by request {request.id}.",
            )
        about = f" about #{request.task_id}" if request.task_id is not None else ""
        await self._log(request, f"Asks for a Master of its own{about}: {why}")
        return request, replaced

    async def _keep(
        self, draft: RequestDraft, replaced: CoordinatorRequest | None
    ) -> tuple[CoordinatorRequest, CoordinatorRequest | None]:
        """Keeps the draft, open: a request asked again settles the one it replaces first, by CAS on its open state, then
        keeps the new one (`CoordinatorRequests.replace`), so a task never has two open. The new one, and the one it
        replaced as settled (as it was read, when it was settled already)."""
        now = self._clock()
        if replaced is None:
            kept = await self._store.add(draft, now)
            self._changed()
            return kept, None
        request, settled = await self._store.replace(replaced.id, draft, now)
        self._changed()
        return request, settled or replaced

    async def master_request(self, key: CoordinatorKey) -> CoordinatorRequest | None:
        """The coordinator's open Master request, if any."""
        return next((r for r in await self._store.open(key) if r.for_master), None)

    def _masters_or_refuse(self) -> CoordinatorMasters:
        if self._masters is None:
            raise RequestRefused(NO_MASTERS)
        return self._masters

    # Settling, by its person or an approver

    async def approvers(self, request: CoordinatorRequest) -> Approvers:
        """Who may settle the request: its person, and the project's request approvers when a step needs a right the
        person doesn't hold (a move over a gate needs `approve:<column>` too, as the person's own move does). Without
        `approvers`, its person alone."""
        if self._approvers is None:
            return Approvers(request.person)
        task = await self._task_of(request)
        needed = (
            rights(request.steps, request.stage, task)
            if request.stage is not None and not request.for_master
            else request.step_names
        )
        return await approvers_of(
            self._approvers,
            request.person,
            self._project(request, task),
            needed,
            request.task_id,
        )

    async def project_of(self, request: CoordinatorRequest) -> int | None:
        """The project a request is on: its task's, else its project coordinator's; None for one of a workspace or
        organisation coordinator on no task (the organisation's approvers answer it)."""
        return self._project(request, await self._task_of(request))

    async def _task_of(self, request: CoordinatorRequest) -> RequestTask | None:
        if request.task_id is None:
            return None
        return await self._tasks.task(request.task_id)

    @staticmethod
    def _project(request: CoordinatorRequest, task: RequestTask | None) -> int | None:
        if task is not None:
            return task.project_id
        return request.key.project_id if request.key.kind is Kind.PROJECT else None

    async def _settleable(
        self,
        person: str,
        project_id: int | None,
        steps: tuple[str, ...],
        task_id: int | None = None,
    ) -> None:
        """Raises RequestRefused when nobody could approve a request of `person`'s with those steps on the project
        (on its task, when it names one)."""
        if self._approvers is None:
            return
        why = (
            await approvers_of(self._approvers, person, project_id, steps, task_id)
        ).nobody
        if why is not None:
            raise RequestRefused(why)

    async def _may(self, request: CoordinatorRequest, by: Actor, approve: bool) -> None:
        """Raises RequestRefused, saying why, when `by` may not settle it that way."""
        why = (await self.approvers(request)).refusal(request.id, by.id, approve)
        if why is not None:
            raise RequestRefused(why)

    async def approve(self, request_id: int, *, by: Actor) -> CoordinatorRequest:
        """Runs its steps in order, each as `by`'s own (the approver's, never the coordinator's), unless its task is
        gone, archived, handed over to another person, or moved or changed since it was asked (`stale`, nothing runs).
        The first refusal stops the rest (`failed`). The request as it ended. `by`: who approved it, which the request
        records and the chat entry, the coordinator's wake text and the task's note name. Raises RequestNotFound, or
        RequestRefused when `by` may not approve it (`approvers`) or once it is settled already.

        A Master's request starts its Master instead: see `_approve_master`."""
        async with self._lock_of(await self.get(request_id)):
            request = await self._open(request_id)
            await self._may(request, by, approve=True)
            gone = await self._not_acting(request.key)
            if gone is not None:
                # Its person may no longer have it act for them: nothing runs, whoever approves.
                settled = await self._settle(request, RequestState.STALE, gone, 0, by)
                await self._ended(settled)
                return settled
            if request.for_master:
                # Logged and its wake queued under its coordinator's lock, which its Master's life waits on
                # (`master_lock`): a start that fails, or runs, at once is told after "approved", never before.
                settled = await self._approve_master(request, by)
                await self._ended(settled, by_you=by.id == settled.person)
                return settled
            settled = await self._approve_steps(request, by)
        await self._ended(settled, by_you=by.id == settled.person)
        return settled

    async def _approve_steps(
        self, request: CoordinatorRequest, by: Actor | None = None
    ) -> CoordinatorRequest:
        """Under its task's lock: its steps run, as `by`'s, unless it went stale."""
        assert request.task_id is not None
        task = await self._tasks.task(request.task_id)
        stale = _stale(request, task)
        if stale is not None:
            return await self._settle(request, RequestState.STALE, stale, 0, by)
        assert task is not None
        done, changed, refused = await self._run(request, task, by)
        if refused is None:
            return await self._settle(
                request,
                RequestState.APPROVED,
                _sentence("; ".join(done)),
                len(done),
                by,
                noted=True,
            )
        if refused.stale and not changed:
            # Moved or changed between the check and its first change: nothing changed, as for any stale one.
            return await self._settle(request, RequestState.STALE, refused.why, 0, by)
        return await self._settle(
            request,
            RequestState.FAILED,
            _failed(request, done, refused),
            len(done),
            by,
            noted=True,
        )

    async def decline(
        self, request_id: int, reason: object = None, *, by: Actor
    ) -> CoordinatorRequest:
        """Nothing runs: the coordinator wakes with the reason of whoever declined (`by`, named in its chat and its
        wake text), if they gave one. Raises RequestNotFound, RequestRefused when `by` may not decline it or once it
        is settled already, InvalidRequest for an overlong reason."""
        why = decline_text(reason)
        async with self._lock_of(await self.get(request_id)):
            request = await self._open(request_id)
            await self._may(request, by, approve=False)
            settled = await self._settle(
                request, RequestState.DECLINED, why or "", 0, by
            )
        await self._ended(settled, by_you=by.id == settled.person)
        return settled

    async def _approve_master(
        self, request: CoordinatorRequest, by: Actor | None = None
    ) -> CoordinatorRequest:
        """Under its coordinator's lock: starts the coordinator's Master, unless the coordinator was switched off or is
        gone (`stale`). The request as it ended. A start refused before anything starts leaves the request open and
        raises StartRefused with why, to fix (Settings → Master) and approve again. It starts for `by`, who approved
        it."""
        masters = self._masters_or_refuse()
        stale = await self._coordinator_off(request.key)
        if stale is not None:
            return await self._settle(request, RequestState.STALE, stale, 0, by)
        place = await self._places.place(request.key)
        await masters.start(place, request.id, request.reason, by=by)
        return await self._settle(
            request, RequestState.APPROVED, "A Master is starting for it.", 0, by
        )

    async def _coordinator_off(self, key: CoordinatorKey) -> str | None:
        """Why a Master's request can't be approved any more: its coordinator switched off, halted, or gone. None
        otherwise."""
        if (halted := self._coordinators.halted(key)) is not None:
            return _halted(halted)
        try:
            state = await self._coordinators.state(key)
        except CoordinatorNotFound:
            return "its coordinator is gone"
        return None if state.enabled else "its coordinator was switched off"

    async def _not_acting(self, key: CoordinatorKey) -> str | None:
        """Why no request of this coordinator may run any more: it is halted (`Coordinators.halt`), or its person may
        no longer have it act for them (`rights`, asked now). None while it may. Raises RightsUnread when the right
        can't be read: nothing is decided then."""
        if (halted := self._coordinators.halted(key)) is not None:
            return _halted(halted)
        if self._rights is None:
            return None
        try:
            why = await self._rights(key)
        except Exception as fault:
            # A read error decides nothing: the request stays open, and the next approval asks again.
            log.exception("the right of %s was not read at an approval", key)
            raise RightsUnread(
                "The right of its coordinator's person could not be read now, so nothing changed and the request is "
                "still open: approve it again later."
            ) from fault
        return None if why is None else _halted(why)

    async def stale_of(self, key: CoordinatorKey, why: str) -> int:
        """Each open request of a coordinator that may no longer act for its person goes stale, with `why`: nothing of
        it runs, and its "Needs you" item closes. The number settled here."""
        count = 0
        for request in await self._store.open(key):
            try:
                async with self._lock_of(request):
                    current = await self._store.get(request.id)
                    if current is None or current.state is not RequestState.OPEN:
                        continue
                    settled = await self._settle(
                        current, RequestState.STALE, _halted(why), 0
                    )
                await self._ended(settled)
                count += 1
            except Exception:
                log.exception(
                    "request %s did not go stale with its coordinator", request.id
                )
        return count

    def master_lock(self, key: CoordinatorKey):
        """The lock of a coordinator's Master requests: its Master's life is told under it too (`Masters.told`),
        so it reaches the chat and the coordinator after the approval that started it."""
        return self._lock(("master", key))

    def _lock_of(self, request: CoordinatorRequest):
        """Its task's lock, or its coordinator's for a Master's request."""
        return self._lock(
            ("master", request.key) if request.for_master else ("task", request.task_id)
        )

    @asynccontextmanager
    async def _lock(self, name: tuple) -> AsyncIterator[None]:
        """The lock of requests on one task, or of one coordinator's Master requests. It lives while someone holds or
        waits on it."""
        lock = self._locks.get(name)
        if lock is None:
            lock = self._locks[name] = asyncio.Lock()
        async with lock:
            yield

    async def _open(self, request_id: int) -> CoordinatorRequest:
        request = await self.get(request_id)
        if request.state is not RequestState.OPEN:
            raise RequestRefused(
                f"Request {request.id} was {ENDED[request.state]} already."
            )
        return request

    async def _run(
        self, request: CoordinatorRequest, task: RequestTask, by: Actor | None = None
    ) -> tuple[list[str], bool, "Refusal | None"]:
        """Each step in order, as its approver's own (`by`), through their own paths: what came of each that ran, whether any changed the task,
        and the first that didn't run (which stops the rest).

        Each change is checked and made in one operation, under the board's lock (the landing's, for `land`): the first
        expects the task in the column it was asked in and saved last when it was asked, each later one in the column the
        steps left it in. A task that moved or changed in between refuses the step with nothing changed. Any other error
        of a step ends the request too, with what ran: an approver's click never leaves it open with half its steps
        done."""
        assert (
            request.task_id is not None and request.stage is not None
        )  # a request of steps
        task_id = request.task_id
        done: list[str] = []
        changed = False
        expect: str = request.stage
        since = request.changed_at
        current: RequestTask | None = task
        for index, step in enumerate(request.steps):
            try:
                if index:
                    current = await self._tasks.task(task_id)
                if current is None:
                    return (
                        done,
                        changed,
                        Refusal(index, f"#{task_id} is gone", stale=True),
                    )
                if current.stage != expect:
                    return (
                        done,
                        changed,
                        Refusal(index, _moved(current, expect), stale=True),
                    )
                if (lacked := await self._lacking(current, step, by)) is not None:
                    return done, changed, Refusal(index, lacked)
                said, changes = await self._step(current, step, expect, since, by)
            except ChangedMeanwhile:
                return (
                    done,
                    changed,
                    Refusal(
                        index,
                        await self._meanwhile(task_id, expect, since),
                        stale=True,
                    ),
                )
            except ActionRefused as refused:
                return done, changed, Refusal(index, _clause(refused))
            except Exception as error:
                log.exception("step %s of request %s failed", index + 1, request.id)
                return (
                    done,
                    changed,
                    Refusal(
                        index, _clause(error) or type(error).__name__, how="failed"
                    ),
                )
            done.append(said)
            if changes:
                changed = True
                # From here on the task is as the steps left it: only its column is expected, since their own effects
                # (agents starting in a column it entered, a landing kept) may save it again.
                expect = (
                    step.column
                    if step.kind is StepKind.MOVE and step.column is not None
                    else expect
                )
                since = None
        return done, changed, None

    async def _lacking(
        self, task: RequestTask, step: Step, by: Actor | None
    ) -> str | None:
        """Why the approver may not run `step` now, None when they may: each right it needs from where the task is,
        checked for them as it runs, as their own action would be. A right lost since the approval stops it."""
        if by is None or self._approvers is None:
            return None
        right = await lacking(
            self._approvers,
            by.id,
            task.project_id,
            step_rights(step, task.stage, task),
            task.id,
        )
        return (
            None
            if right is None
            else LACKS.format(who=by.name or by.id, right=right_named(right))
        )

    async def _step(
        self,
        task: RequestTask,
        step: Step,
        expect: str,
        since: datetime | None,
        by: Actor | None = None,
    ) -> tuple[str, bool]:
        """One step: what came of it, and whether it changed anything. A step with nothing to do runs nothing. Raises
        ChangedMeanwhile, ActionRefused."""
        match step.kind:
            case StepKind.LAND:
                await self._tasks.land(task.id, expect, since, by=by)
                return "landing started", True
            case StepKind.MOVE:
                assert step.column is not None
                if task.stage == step.column:
                    return f"it was in {task.label(step.column)} already", False
                await self._tasks.move(task.id, step.column, expect, since, by=by)
                return (
                    f"moved it from {task.label(task.stage)} to {task.label(step.column)}",
                    True,
                )
            case StepKind.LIFT_HOLD:
                if task.held is None:
                    return "nothing held it", False
                await self._tasks.lift_hold(task.id, expect, since, by=by)
                return "lifted its hold", True
        lands = step.kind is StepKind.LANDING_ON
        if task.lands is lands:
            return f"landing was {'on' if lands else 'off'} already", False
        await self._tasks.choose_landing(task.id, lands, expect, since, by=by)
        return f"turned landing {'on' if lands else 'off'}", True

    async def _meanwhile(
        self, task_id: int, expect: str, since: datetime | None
    ) -> str:
        """What changed between the check and the step, read again."""
        try:
            task = await self._tasks.task(task_id)
        except Exception:
            log.exception("reading #%s again failed", task_id)
            task = None
        if task is None:
            return f"#{task_id} is gone"
        if task.archived:
            return f"#{task_id} was archived"
        if task.stage != expect:
            return _moved(task, expect)
        return _changed(task)

    async def _settle(
        self,
        request: CoordinatorRequest,
        state: RequestState,
        outcome: str,
        ran: int,
        by: Actor | None = None,
        noted: bool = False,
    ) -> CoordinatorRequest:
        """Settles it, with the follow-ups it owes kept in the same write: the chat's entry and the wake, and the task's
        note with `noted` (its steps were approved). `by`: who settled it, None for the work service."""
        follow_ups = (
            (FollowUp.NOTE, FollowUp.ENTRY, FollowUp.WAKE)
            if noted
            else (FollowUp.ENTRY, FollowUp.WAKE)
        )
        self._following.add(request.id)
        settled = await self._store.settle(
            request.id, state, self._clock(), outcome, ran, follow_ups, by
        )
        assert settled is not None  # under its task's lock, nothing else settles it
        self._changed()
        return settled

    async def _note(self, request: CoordinatorRequest) -> None:
        """The task's note: who approved it from the coordinator's request, and what came of it."""
        try:
            who = await self._who(request.key)
            body = f"{_settler(request.settled_by)} approved {who}'s request {request.id} ({request.says}): {request.outcome}"
            if request.reason:
                body += f"\n\nIts reason: {request.reason}"
            assert request.task_id is not None
            await self._tasks.note(request.task_id, body)
            await self._followed(request, FollowUp.NOTE)
        except Exception:
            log.exception("no note on #%s for request %s", request.task_id, request.id)

    async def _followed(self, request: CoordinatorRequest, follow_up: FollowUp) -> None:
        try:
            await self._store.followed(request.id, follow_up)
        except Exception:
            log.exception(
                "request %s: its %s isn't marked done, so the sweep runs it again",
                request.id,
                follow_up,
            )

    async def _ended(self, request: CoordinatorRequest, by_you: bool = False) -> None:
        """What a settled request owes, in order: the task's note, the chat's entry, and the coordinator woken with the
        outcome. None fails what was settled. The wake runs in the background: starting a coordinator that slept waits on
        its agent session, and its approver's click doesn't. An entry of its person's own click (`by_you`) isn't news to them:
        it doesn't count as unread. Each names who settled it."""
        self._following.add(request.id)
        settler = _speaker(request)
        if FollowUp.NOTE in request.follow_ups:
            await self._note(request)
        if FollowUp.ENTRY in request.follow_ups:
            try:
                await self._log(request, _entry_text(request, settler), by_you)
                await self._followed(request, FollowUp.ENTRY)
            except Exception:
                log.exception("request %s isn't in its coordinator's chat", request.id)
        if FollowUp.WAKE not in request.follow_ups:
            self._following.discard(request.id)
            return

        async def wake() -> None:
            try:
                await self._wake(request, by_you, settler)
                await self._followed(request, FollowUp.WAKE)
            finally:
                self._following.discard(request.id)

        self.wake_after(request.key, wake, f"request {request.id}")

    async def sweep(self) -> None:
        """Runs what settled requests still owe (`FollowUp`) once `FOLLOW_UP_LEASE` has passed since their settle: what a
        stop between the settle and its follow-ups left. A request whose follow-ups this process runs now is left to
        them."""
        cutoff = self._clock() - timedelta(seconds=FOLLOW_UP_LEASE)
        for request in await self._store.owed():
            if (
                request.id in self._following
                or request.settled_at is None
                or request.settled_at > cutoff
            ):
                continue
            try:
                # The approver's click, unless the work service settled it (a stale request found by the tick).
                by_you = (
                    request.settled_by is not None
                    or request.state is not RequestState.STALE
                )
                await self._ended(request, by_you)
            except Exception:
                log.exception("running what request %s owes failed", request.id)

    def wake_after(
        self, key: CoordinatorKey, wake: Callable[[], Awaitable[None]], what: str
    ) -> None:
        """Runs `wake` in the background once the coordinator's wakes queued before it are done, so its reasons go in
        the order they were settled: a request's outcome, then its Master's life."""
        before = self._last_wake.get(key)

        async def after() -> None:
            if before is not None:
                await asyncio.gather(before, return_exceptions=True)
            try:
                await wake()
            except Exception:
                log.exception("waking %s about %s failed", key, what)

        waking = self._last_wake[key] = asyncio.create_task(after())
        self._waking.add(waking)
        waking.add_done_callback(self._waking.discard)
        waking.add_done_callback(
            lambda done: (
                self._last_wake.pop(key, None)
                if self._last_wake.get(key) is done
                else None
            )
        )

    async def _wake(
        self,
        request: CoordinatorRequest,
        by_you: bool = False,
        settler: str = "Your person",
    ) -> None:
        """Its coordinator wakes with the outcome; a thread's request wakes that thread, or, when it can't take it
        (wrapped up, closed, its agent unable to start), the coordinator's main session, told which thread asked, its
        main chat logging the outcome too, so it sits where that session acts on it. A coordinator switched off isn't
        woken, nor are its threads, which is logged: waking it would only show it refused as off."""
        try:
            if self._coordinators.halted(request.key) is not None:
                log.info(
                    "request %s: its coordinator is halted, so it isn't woken",
                    request.id,
                )
                return
            if not (await self._coordinators.state(request.key)).enabled:
                log.info(
                    "request %s: its coordinator is switched off, so it isn't woken",
                    request.id,
                )
                return
            if request.thread_id is not None:
                try:
                    await self._coordinators.wake_thread(
                        request.key,
                        request.thread_id,
                        _wake_text(request, settler),
                        request.task_id,
                    )
                    return
                except CoordinatorError as refused:
                    log.info(
                        "request %s: its thread %s wasn't woken: %s",
                        request.id,
                        request.thread_id,
                        refused,
                    )
                asked = f"Thread {request.thread_id} asked this, and can't take its outcome now."
                try:
                    await self._log(
                        request,
                        f"{asked} {_entry_text(request, settler)}",
                        by_you,
                        in_thread=False,
                    )
                except Exception:
                    log.exception(
                        "request %s's outcome isn't in its coordinator's main chat",
                        request.id,
                    )
                await self._coordinators.wake(
                    request.key,
                    f"{asked} {_wake_text(request, settler)}",
                    request.task_id,
                )
                return
            await self._coordinators.wake(
                request.key, _wake_text(request, settler), request.task_id
            )
        except CoordinatorError as refused:
            log.info(
                "request %s: its coordinator wasn't woken: %s", request.id, refused
            )
        except Exception:
            log.exception("waking the coordinator of request %s failed", request.id)

    async def settled(self) -> None:
        """Until every coordinator woken with an outcome has its reason (tests wait on it)."""
        # Only the tasks not done yet: a done one leaves `_waking` in a callback, which runs only once this yields.
        while pending := [task for task in self._waking if not task.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    async def _log(
        self,
        request: CoordinatorRequest,
        text: str,
        by_you: bool = False,
        in_thread: bool = True,
    ) -> None:
        """In the chat that asked it: its thread's, or, with `in_thread` False, the main chat."""
        # Asked: its reason. Settled: what came of it, why it was declined (empty: no reason given) or went stale.
        detail = (
            request.reason
            if request.state is RequestState.OPEN
            else request.outcome or ""
        )
        steps = tuple(str(s) for s in request.steps)
        outcome = RequestOutcome(
            request.id,
            steps,
            request.state.value,
            request.ran,
            detail,
            by_you,
            request.kind.value,
        )
        await self._conversations.add(
            NewEntry(
                request.key,
                EntryKind.REQUEST,
                text,
                self._clock(),
                task_id=request.task_id,
                request=outcome,
                thread_id=request.thread_id if in_thread else None,
            )
        )

    async def _who(self, key: CoordinatorKey) -> str:
        """How notes name the coordinator: "the acme/web coordinator", or by its label when it has no "Coordinator · "
        one ("the organisation coordinator")."""
        try:
            place = await self._places.place(key)
        except LookupError:
            return f"the coordinator of {key}"
        label = place.label
        if label.startswith(PREFIX):
            return f"the {label.removeprefix(PREFIX)} coordinator"
        return f"the {label[:1].lower()}{label[1:]}"

    # Settling, by the work service

    async def tick(self) -> None:
        """An open request whose task was archived or deleted goes stale, each request of a halted coordinator, and a
        Master's request whose coordinator was switched off. Then the sweep runs what settled requests still owe."""
        try:
            await self.sweep()
        except Exception:
            log.exception("sweeping the requests' follow-ups failed")
        halted: set[CoordinatorKey] = set()
        for request in await self._store.open():
            why = self._coordinators.halted(request.key)
            if why is not None:
                if request.key not in halted:
                    halted.add(request.key)
                    await self.stale_of(request.key, why)
                continue
            if request.for_master:
                await self._tick_master(request)
                continue
            assert request.task_id is not None
            try:
                task = await self._tasks.task(request.task_id)
                if task is not None and not task.archived:
                    continue
                async with self._lock(("task", request.task_id)):
                    current = await self._store.get(request.id)
                    if current is None or current.state is not RequestState.OPEN:
                        continue
                    # Read again under the lock: a task unarchived meanwhile keeps its request open.
                    task = await self._tasks.task(request.task_id)
                    if task is not None and not task.archived:
                        continue
                    settled = await self._settle(
                        current, RequestState.STALE, _gone(request.task_id, task), 0
                    )
                await self._ended(settled)
            except Exception:
                log.exception("looking at request %s failed", request.id)

    async def _tick_master(self, request: CoordinatorRequest) -> None:
        try:
            if await self._coordinator_off(request.key) is None:
                return
            async with self._lock_of(request):
                current = await self._store.get(request.id)
                if current is None or current.state is not RequestState.OPEN:
                    return
                stale = await self._coordinator_off(
                    request.key
                )  # read again: switched back on meanwhile, it stays open
                if stale is None:
                    return
                settled = await self._settle(current, RequestState.STALE, stale, 0)
            await self._ended(settled)
        except Exception:
            log.exception("looking at request %s failed", request.id)

    # Running

    async def start(self) -> None:
        """Looks at every open request every `every` seconds until `close`."""
        if self._loop is None:
            self._loop = asyncio.create_task(self._run_loop())

    async def _run_loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("looking at the requests failed")
            await asyncio.sleep(self._every)

    async def close(self) -> None:
        tasks = [*self._waking, *([self._loop] if self._loop is not None else [])]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._loop = None


def _chat(thread_id: int | None) -> str:
    """The chat of a coordinator that asked a request, as a refusal names it."""
    return "your main session" if thread_id is None else f"thread {thread_id}"


def _steps(value: object) -> list[tuple[StepKind, str | None]]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, Sequence) or not 1 <= len(value) <= MAX_STEPS:
        raise InvalidRequest(
            f"A request holds 1 to {MAX_STEPS} steps, each one of {STEPS}, in the order they run."
        )
    return [parse_step(step) for step in value]


def _resolve(task: RequestTask, kind: StepKind, column: str | None) -> Step:
    if kind is not StepKind.MOVE:
        return Step(kind)
    assert column is not None
    found = task.column(column)
    if found is None:
        raise InvalidRequest(
            f"#{task.id}'s workflow has no column {column!r}: {', '.join(c.id for c in task.columns)}."
        )
    return Step(kind, found.id, found.label)


@dataclass(frozen=True)
class Refusal:
    """The step that didn't run (its index), why, and whether its task moved or changed meanwhile (`stale`)."""

    index: int
    why: str
    stale: bool = False
    how: str = "was refused"


def _no_racing_land(task: RequestTask, steps: tuple[Step, ...]) -> None:
    """Refuses `land` after a move into the column that lands while landing is on: entering that column lands the task
    by itself, and a `land` would race that landing (or be refused as landing already)."""
    stage, lands, lands_itself = task.stage, task.lands, False
    landing = {c.id for c in task.columns if c.lands}
    for step in steps:
        match step.kind:
            case StepKind.MOVE if step.column is not None and step.column != stage:
                stage = step.column
                lands_itself = stage in landing and lands
            case StepKind.LANDING_ON:
                lands = True
            case StepKind.LANDING_OFF:
                lands, lands_itself = False, False
            case StepKind.LAND if lands_itself:
                raise InvalidRequest(
                    f"Moving #{task.id} into {task.label(stage)} with landing on lands it by itself: drop the `land` step, "
                    "which would race that landing."
                )


def _moved(task: RequestTask, expect: str) -> str:
    return f"#{task.id} moved from {task.label(expect)} to {task.label(task.stage)} since it was asked"


def _changed(task: RequestTask) -> str:
    changed = task.changed_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return f"#{task.id} changed since it was asked (its last change: {changed})"


def _clause(error: Exception) -> str:
    return str(error).strip().rstrip(".")


def _gone(task_id: int, task: RequestTask | None) -> str:
    return f"#{task_id} is gone" if task is None else f"#{task_id} was archived"


def _stale(request: CoordinatorRequest, task: RequestTask | None) -> str | None:
    """Why the request can't run as asked, or None: its task gone, archived, handed over to another person, moved, or
    changed since."""
    assert request.task_id is not None and request.stage is not None
    if task is None or task.archived:
        return _gone(request.task_id, task)
    if task.owner_id != request.person:
        return f"#{task.id} was handed over to another person"
    if task.stage != request.stage:
        return _moved(task, request.stage)
    if task.changed_at != request.changed_at:
        return _changed(task)
    return None


def _failed(request: CoordinatorRequest, done: list[str], refused: Refusal) -> str:
    step = request.steps[refused.index]
    ran = f"Ran: {'; '.join(done)}." if done else "Nothing ran."
    rest = request.steps[refused.index + 1 :]
    left = f" Not run: {says(rest)}." if rest else ""
    how = "wasn't run" if refused.stale else refused.how
    return f"Step {refused.index + 1} ({step.words}) {how}: {refused.why}. {ran}{left}"


def _sentence(text: str) -> str:
    return (text[:1].upper() + text[1:] + ".") if text else ""


def _head(request: CoordinatorRequest, whose: str) -> str:
    """How a request is named: "Request 3 on #<task> (turn landing off)", or "your request 12 for a Master about
    #<task>"."""
    if request.for_master:
        about = f" about #{request.task_id}" if request.task_id is not None else ""
        return f"{whose} {request.id} for a Master{about}"
    return f"{whose} {request.id} on #{request.task_id} ({request.says})"


def _declined(request: CoordinatorRequest) -> str:
    return f": {request.outcome}" if request.outcome else ", giving no reason."


def _nothing(request: CoordinatorRequest) -> str:
    return "No Master started." if request.for_master else "Nothing ran."


def _settler(by: Actor | None) -> str:
    """Who settled a request, as its texts name them: the person who did, else "Your person"."""
    return by.name if by is not None else "Your person"


def _speaker(request: CoordinatorRequest) -> str:
    """Who settled a request, as its coordinator's chat and wake text name them: "Your person" when its person did
    (or no one named did), else the approver's name."""
    by = request.settled_by
    return "Your person" if by is None or by.id == request.person else by.name


def _lower(settler: str) -> str:
    return "your person" if settler == "Your person" else settler


def _entry_text(request: CoordinatorRequest, settler: str = "Your person") -> str:
    """How a settled request reads in its coordinator's chat, of either kind, naming who settled it."""
    head = _head(request, "Request")
    who = _lower(settler)
    match request.state:
        case RequestState.APPROVED:
            return f"{head}: {who} approved it. {request.outcome}"
        case RequestState.FAILED:
            return f"{head}: {who} approved it, and it failed. {request.outcome}"
        case RequestState.DECLINED:
            return f"{head}: {who} declined it{_declined(request)}"
    return f"{head} went stale: {request.outcome}. {_nothing(request)}"


def _wake_text(request: CoordinatorRequest, settler: str = "Your person") -> str:
    """What wakes its coordinator once its request ended, of either kind, naming who settled it: an approved
    Master's request says how to talk to its Master."""
    head = _head(request, "your request")
    match request.state:
        case RequestState.APPROVED:
            said = f"{settler} approved {head}. {request.outcome}"
            return f"{said} {_talking(request)}" if request.for_master else said
        case RequestState.FAILED:
            return f"{settler} approved {head}, and it failed. {request.outcome}"
        case RequestState.DECLINED:
            return f"{settler} declined {head}{_declined(request)}"
    again = (
        f"Ask again with `{MASTER_ASK}` if it is still needed."
        if request.for_master
        else "Ask again if it is still needed."
    )
    return f"{head[0].upper()}{head[1:]} went stale: {request.outcome}. {_nothing(request)} {again}"


def _talking(request: CoordinatorRequest) -> str:
    """How a coordinator talks to the Master its approved request started."""
    return (
        f'It is briefed with your reason and writes to you, marked "From {your_master(request.id)}:". Talk to it with '
        f"`{SEND}` once `{STATUS}` says it is live. Every write it "
        f"makes waits for your person's approval too. It ends with its outcome, which reaches you, after "
        f"{MASTER_IDLE_MINUTES} minutes idle, or when your person stops it: you're told which."
    )


def _halted(why: str) -> str:
    """The outcome of a request whose coordinator may no longer act for its person (`why`: a halt's reason, "It
    stopped: ...", or the reason the check gives)."""
    why = why.removeprefix("It stopped: ").rstrip(".")
    return f"its coordinator stopped acting for its person: {why}"
