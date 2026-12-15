"""The "Needs you" items of one organisation: what waits on a person, a coordinator's request and a Master's write
request, in the inbox of the people who answer it (category `needs_you`, through `Notifications`).

**Who gets them.**

- A wait on you (`On.YOU`: routing gave it to no coordinator, or it reached you from the top of your chain, by an
  escalation, the timeout, or a coordinator that is off or can't start) goes to its person (`Wait.person`: a run
  session's owner, a task's own wait's task owner). A wait on no person (a task's own wait on a task with no owner)
  goes to the holders of `work:ApproveRequest` on its project, else in the organisation (`RequestApprovers.holders`).
- A wait of an open request of a run session (`blocked`) has one item: the `agent_session` service's own, for the
  session's owner, unless the work service took it (`taken(session)`: when the request opened, a coordinator of the
  owner held the wait or would take it, so `agent_session` opened none). The work service then opens one when the wait
  reaches the person. With no answer from that hook (a restart since), a wait that a coordinator held (`holder`) is the
  work service's. A wait on no task (a coordinator's own session) is `agent_session`'s alone.
- A coordinator's open request (steps, or a Master of its own) and a Master's pending write request go to its person,
  and also to the request approvers of its project when a step needs a right the person doesn't hold
  (`approvers.Approvers`). The first answer settles it, and its key closes every recipient's item.

**Keys.** `work/<organisation>/wait/<n>` (`n` from the organisation's counter), `work/<organisation>/request/<id>` and
`work/<organisation>/master-request/<id>` (their ids count per organisation): a key is never used again. A wait that
goes to someone else (its task handed over) is another item, with another key.

**Text.** Fixed text alone: a task's number, a project's or workspace's name, a kind of wait, a request's number and its
steps as the coordinators' rules say them (a column's name from its workflow). Never a request's reason, an
escalation's reason, an agent's title or an API path: an agent wrote those, and a push shows the item on a lock screen.

**Life.** Each sync reads what should be open now (`waits_changed`, `requests_changed`, `masters_changed`, and once
every `every` seconds), closes the items that are no longer due by their keys, and opens the new ones. The items open
are kept (`NeedsYouStore`), so a restart closes those whose wait or request ended while it was down. An item is kept
before it is sent; one that the notification service did not take is sent again at the next sync (its key opens once);
one that did not close stays kept and is closed again at the next sync."""

import asyncio
import dataclasses
import logging
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from naas_abi_core.services.work.approvers import Approvers, RequestApprovers
from naas_abi_core.services.work.coordinators.domain.models import Kind
from naas_abi_core.services.work.coordinators.domain.request_models import (
    CoordinatorRequest,
    RequestKind,
)
from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    MasterRequest,
)
from naas_abi_core.services.work.needs_you.domain.models import Item, ItemPlace
from naas_abi_core.services.work.needs_you.ports import (
    CoordinatorRequestSource,
    ItemPlaces,
    MasterRequestSource,
    NeedsYouStore,
    Notifications,
)
from naas_abi_core.services.work.waits.domain.models import On, Wait, WaitKind

log = logging.getLogger(__name__)

EVERY = 30.0  # seconds between two syncs of everything, whatever changed
NOBODY_RETRY = timedelta(
    minutes=1
)  # a wait with no one to go to is looked at again after this
MAX_RECIPIENTS = 500  # the notification service's limit
APPROVERS = "approvers"  # whom a wait on no person goes to

WAITS = "waits"
REQUESTS = "requests"
MASTERS = "masters"
_WAIT, _REQUEST, _MASTER = "wait:", "request:", "master-request:"

# What each kind of wait is, as its item says it: fixed text.
WAIT_SAYS = {
    WaitKind.BLOCKED: "its agent waits at an open request",
    WaitKind.READY: "its agent finished its turn and the task waits for a move",
    WaitKind.HELD: "the task is held",
    WaitKind.LANDING: "its landing failed",
    WaitKind.START: "an agent failed to start",
    WaitKind.ENDED: "its agent session ended, with nothing in its place",
    WaitKind.VOTE: "a vote of its agents is missing",
    WaitKind.BACKGROUND: "its agent may be stuck on background work",
}


def _unknown(session_id: str) -> bool | None:
    return None


class NeedsYou:
    def __init__(
        self,
        organisation: str,
        notifications: Notifications,
        store: NeedsYouStore,
        places: ItemPlaces,
        *,
        approvers: RequestApprovers | None = None,
        requests: CoordinatorRequestSource | None = None,
        master: MasterRequestSource | None = None,
        taken: Callable[[str], bool | None] = _unknown,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        every: float = EVERY,
    ) -> None:
        """`approvers`: who approves requests on a project, for a wait on no person (None: no item for it).
        `requests`, `master`: the open coordinators' requests and the Masters' pending ones (None: none).
        `taken(session_id)`: whether the work service took the wait of the session's open request from the
        `agent_session` service (None: not asked since the start)."""
        self._organisation = organisation
        self._notifications = notifications
        self._store = store
        self._places = places
        self._approvers = approvers
        self._requests = requests
        self._master = master
        self._taken = taken
        self._clock = clock
        self._every = every
        self._open: dict[str, Item] = {}
        self._adopted = False
        self._waits: list[Wait] | None = (
            None  # the organisation's open waits as last heard: None before any
        )
        self._nobody: dict[
            str, datetime
        ] = {}  # waits with no one to go to, when last looked at
        self._dirty: set[str] = set()
        self._worker: asyncio.Task[None] | None = None
        self._loop: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    @property
    def items(self) -> list[Item]:
        """The items open now, by key."""
        return sorted(self._open.values(), key=lambda item: item.key)

    # Life

    async def adopt(self) -> None:
        """Reads the items a stopped process left open: the next syncs close those no longer due."""
        self._open = {item.ref: item for item in await self._store.all()}
        self._adopted = True

    async def start(self) -> None:
        """Syncs everything now, then every `every` seconds, until `close`."""
        if self._loop is None:
            self._loop = asyncio.get_running_loop().create_task(self._every_while())

    async def close(self) -> None:
        tasks = [task for task in (self._loop, self._worker) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._loop = self._worker = None

    async def settled(self) -> None:
        """Waits for the syncs asked for: for tests."""
        while (worker := self._worker) is not None and not worker.done():
            await asyncio.gather(worker, return_exceptions=True)

    # What changed

    def waits_changed(self, waits: Iterable[Wait]) -> None:
        """The organisation's open waits, routed (`Wait.on`, `holder`)."""
        self._waits = list(waits)
        self._poke(WAITS)

    def taken_changed(self) -> None:
        """The hook answered for a session: its wait may be the work service's now."""
        self._poke(WAITS)

    def requests_changed(self) -> None:
        self._poke(REQUESTS)

    def masters_changed(self) -> None:
        self._poke(MASTERS)

    def _poke(self, group: str) -> None:
        self._dirty.add(group)
        if self._worker is None or self._worker.done():
            try:
                self._worker = asyncio.get_running_loop().create_task(self._work())
            except RuntimeError:
                pass  # no loop: the next sync on the loop does it

    async def _every_while(self) -> None:
        while True:
            self._poke(WAITS)
            self._poke(REQUESTS)
            self._poke(MASTERS)
            await asyncio.sleep(self._every)

    async def _work(self) -> None:
        while self._dirty:
            groups, self._dirty = self._dirty, set()
            await self.sync(*groups)

    # Syncing

    async def sync(self, *groups: str) -> None:
        """Brings the items of `groups` (all by default) up to date. Never raises: a failure is logged, and the next
        sync tries again."""
        if not self._adopted:
            return
        async with self._lock:
            for group, sync in (
                (WAITS, self._sync_waits),
                (REQUESTS, self._sync_requests),
                (MASTERS, self._sync_masters),
            ):
                if groups and group not in groups:
                    continue
                try:
                    await sync()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception(
                        "work: the Needs you items of %s (%s) were not brought up to date",
                        self._organisation,
                        group,
                    )

    async def _sync_waits(self) -> None:
        if self._waits is None:
            return
        wanted: dict[str, Callable[[], Awaitable[Item | None]]] = {}
        for wait in self._waits:
            who = self._who(wait)
            if who is None:
                continue
            ref = f"{_WAIT}{wait.id}@{wait.began.astimezone(UTC).isoformat()}:{who}"
            wanted[ref] = _bound(self._wait_item, ref, wait, who)
        self._nobody = {ref: at for ref, at in self._nobody.items() if ref in wanted}
        await self._bring(_WAIT, wanted)

    async def _sync_requests(self) -> None:
        if self._requests is None:
            return
        wanted = {
            f"{_REQUEST}{request.id}": _bound(self._request_item, request)
            for request in await self._requests.open()
        }
        await self._bring(_REQUEST, wanted)

    async def _sync_masters(self) -> None:
        if self._master is None:
            return
        wanted = {
            f"{_MASTER}{request.id}": _bound(self._master_item, request)
            for request in await self._master.pending()
        }
        await self._bring(_MASTER, wanted)

    async def _bring(
        self, prefix: str, wanted: dict[str, Callable[[], Awaitable[Item | None]]]
    ) -> None:
        """Closes the items of `prefix` that are not wanted, then opens each wanted one that is not open."""
        for ref, item in list(self._open.items()):
            if ref.startswith(prefix) and ref not in wanted:
                await self._close(item)
        for ref, make in wanted.items():
            kept = self._open.get(ref)
            if kept is None:
                kept = await make()
                if kept is None:
                    continue
                # Kept first: a restart closes it, sent or not.
                await self._store.save(kept)
                self._open[ref] = kept
            item = kept
            if not item.notified and await self._notifications.notify(item):
                item = dataclasses.replace(item, notified=True)
                await self._store.save(item)
                self._open[ref] = item

    async def _close(self, item: Item) -> None:
        if await self._notifications.close(item.key):
            await self._store.remove(item.ref)
            self._open.pop(item.ref, None)

    # Waits

    def _who(self, wait: Wait) -> str | None:
        """Whom a wait's item goes to: its person, `APPROVERS` for a wait on no person, or None for no item of the
        work service's."""
        if wait.on is not On.YOU or wait.task_id is None or wait.coordinator:
            return None
        if wait.kind is WaitKind.BLOCKED and wait.session_id is not None:
            taken = self._taken(wait.session_id)
            if not (taken if taken is not None else wait.holder is not None):
                return None  # the agent_session service's own item
        return wait.person if wait.person is not None else APPROVERS

    async def _wait_item(self, ref: str, wait: Wait, who: str) -> Item | None:
        assert wait.task_id is not None
        if who == APPROVERS:
            now = self._clock()
            if (
                seen := self._nobody.get(ref)
            ) is not None and now - seen < NOBODY_RETRY:
                return None
            recipients = await self._holders(wait.project_id)
            if not recipients:
                self._nobody[ref] = now
                return None
        else:
            recipients = (who,)
        place = await self._place(wait.project_id, wait.workspace_id)
        number = await self._store.next_number()
        return Item(
            ref,
            self._key("wait", number),
            recipients,
            f"Task {wait.task_id} waits on you",
            wait_body(wait, place.name if place else ""),
            await self._link(wait.workspace_id, wait.task_id),
            place.container if place else None,
        )

    async def _holders(self, project_id: int | None) -> tuple[str, ...]:
        if self._approvers is None:
            return ()
        holders = await self._approvers.holders(project_id)
        if not holders and project_id is not None:
            holders = await self._approvers.holders(None)
        return _recipients(holders)

    # Requests

    async def _request_item(self, request: CoordinatorRequest) -> Item | None:
        assert self._requests is not None
        approvers = await self._requests.approvers(request)
        project_id = await self._requests.project_of(request)
        workspace_id = (
            str(request.key.id) if request.key.kind is Kind.WORKSPACE else None
        )
        place = await self._place(project_id, workspace_id)
        name = place.name if place else ""
        if request.kind is RequestKind.MASTER:
            title = f"Request {request.id} for a Master waits for an answer"
            said = "a coordinator asks for a Master of its own"
        else:
            title = (
                f"Request {request.id} on task {request.task_id} waits for an answer"
            )
            said = f"a coordinator asks to {request.says}"
        return Item(
            f"{_REQUEST}{request.id}",
            self._key("request", request.id),
            _recipients(_answering(approvers)),
            title,
            f"{name}: {said}." if name else f"{said[0].upper()}{said[1:]}.",
            await self._link(place.workspace_id if place else None, request.task_id),
            place.container if place else None,
        )

    async def _master_item(self, request: MasterRequest) -> Item | None:
        assert self._master is not None
        approvers = await self._master.approvers(request)
        project_id = await self._master.project_of(request)
        place = await self._place(project_id, None)
        name = place.name if place else ""
        said = (
            "a Master asks to make an API call"
            if isinstance(request.action, ApiAction)
            else "a Master asks to run a git command"
        )
        return Item(
            f"{_MASTER}{request.id}",
            self._key("master-request", request.id),
            _recipients(_answering(approvers)),
            f"Master request {request.id} waits for an answer",
            f"{name}: {said}." if name else f"{said[0].upper()}{said[1:]}.",
            await self._link(place.workspace_id if place else None, None),
            place.container if place else None,
        )

    # Places

    async def _place(
        self, project_id: int | None, workspace_id: str | None
    ) -> ItemPlace | None:
        if project_id is not None:
            if (place := await self._places.project(project_id)) is not None:
                return place
        if workspace_id is not None:
            return await self._places.workspace(workspace_id)
        return None

    async def _link(self, workspace_id: str | None, task_id: int | None) -> str:
        """The item's place in the web app: its task on the board, else the board of its workspace."""
        workspace = workspace_id or await self._places.first_workspace()
        if workspace is None:
            return "/"
        board = f"/workspace/{quote(workspace, safe='')}/work"
        return board if task_id is None else f"{board}/tasks/{task_id}"

    def _key(self, kind: str, number: int) -> str:
        return f"work/{self._organisation}/{kind}/{number}"


def wait_body(wait: Wait, project: str) -> str:
    """What a wait's item says: its project, the kind of wait, and how it reached you. Fixed text alone: an
    escalation's reason and a thread's title (in `escalated_by`) are the agent's."""
    said = WAIT_SAYS.get(wait.kind, "it waits on someone")
    lines = [f"{project}: {said}." if project else f"{said[0].upper()}{said[1:]}."]
    if wait.timed_out:  # an escalation before it does not change why it reached you
        lines.append("It waited on your coordinators for too long.")
    elif wait.escalated_by is not None:
        lines.append("Your coordinator escalated it to you.")
    elif wait.holder is not None:
        lines.append("Your coordinator could not hold it.")
    return "\n".join(lines)


def _answering(approvers: Approvers) -> frozenset[str]:
    """Who gets a request's item: its person, who may decline it at least, and the request approvers too when a step
    needs a right the person doesn't hold."""
    if approvers.needs:
        return frozenset({approvers.person, *approvers.others})
    return frozenset({approvers.person})


def _recipients(people: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(set(people)))[:MAX_RECIPIENTS]


def _bound(
    make: Callable[..., Awaitable[Item | None]], *args: object
) -> Callable[[], Awaitable[Item | None]]:
    async def bound() -> Item | None:
        return await make(*args)

    return bound
