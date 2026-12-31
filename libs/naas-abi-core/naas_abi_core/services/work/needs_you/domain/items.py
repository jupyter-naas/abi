"""The "Needs you" items of one organisation: what waits on a person, a coordinator's request and a Master's write
request, in the inbox of the people who answer it (category `needs_you`, through `Notifications`).

**Who gets them.**

- A wait on you (`On.YOU`: routing gave it to no coordinator, or it reached you from the top of your chain, by an
  escalation, the timeout, or a coordinator that is off or can't start) goes to its person (`Wait.person`: a run
  session's owner, a task's own wait's task owner). A wait on no person (a task's own wait on a task with no owner),
  or on a person with no role left where it is (`member`: in its workspace, or org-wide; read once a sync), goes to
  the holders of `work:ApproveRequest` on its project, else in the organisation (`RequestApprovers.holders`): nothing
  goes to a person who left. A role not read keeps the last answer read (none yet: the person), so a read error moves
  no item.
- A wait for the landing of a task (`_FOR_LANDING`: its approval into the column that lands, or a failed landing) goes
  to its person alone when they may land it. When they may not, it goes to them and to each member who sees the task
  and may land it (`RequestApprovers.able`): the right to merge into its repository, or the approval of the stage for
  a project with no repository. Rights not read keep the recipients it had (none yet: the person).
- A wait of open requests of a run session (`blocked`) has one item. It is the work service's when the work service
  took the wait of each open request as it opened (`Wait.taken`: the agent sessions recorded it with each request, and
  opened no item for any); the work service then opens one when the wait reaches the person. Else it is the
  `agent_session` service's own: one of its open requests has an item there. A wait on no task (a coordinator's own
  session) is `agent_session`'s alone.
- A coordinator's open request (steps, or a Master of its own) and a Master's pending write request go to its person,
  and also to the request approvers of its project when a step needs a right the person doesn't hold
  (`approvers.Approvers`). The first answer settles it, and its key closes every recipient's item.
- The recipients are read again at each sync. A new one gets the open item (a `notify` of its key again, which adds
  them and pushes nothing to the others). One that no longer answers it loses it: its key closes for all, and the item
  opens again under a new key for the others.

**Keys.** `work/<organisation>/wait/<n>` (`n` from the organisation's counter), `work/<organisation>/request/<id>` and
`work/<organisation>/master-request/<id>` (their ids count per organisation), and `.../<id>/<n>` for a request's item
opened again: a key is never used again. A wait that goes to someone else (its task handed over) is another item, with
another key.

**Text.** Fixed text alone: a task's number, a project's or workspace's name, a kind of wait, a request's number and its
steps as the coordinators' rules say them (a column's name from its workflow). Never a request's reason, an
escalation's reason, an agent's title or an API path: an agent wrote those, and a push shows the item on a lock screen.

**Life.** Each sync reads what should be open now (`waits_changed`, `requests_changed`, `masters_changed`, and once
every `every` seconds), closes the items that are no longer due by their keys, updates the others, and opens the new
ones. The items open are kept (`NeedsYouStore`), so a restart closes those whose wait or request ended while it was
down. An item is kept before it is sent; one that the notification service did not take is sent again at the next sync
(its key opens once); one that did not close stays kept and is closed again at the next sync. Each item is synced
alone: one that fails (a read of its approvers, its place, the store, the inbox) is logged with its ref and tried
again at the next sync, and the others go on. After `close`, nothing starts a sync."""

import asyncio
import dataclasses
import logging
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from naas_abi_core.services.work.approvers import (
    LAND,
    Approvers,
    RequestApprovers,
    lacking,
)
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
    LandingGates,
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

# The waits that an approval of the task where it is may end: its agents are done there.
_FOR_LANDING = (WaitKind.READY, WaitKind.VOTE, WaitKind.ENDED, WaitKind.LANDING)
NOT_THEIRS = "Its person may not land it: it also went to the people who may."


@dataclasses.dataclass(frozen=True)
class Draft:
    """What an item says and whom it goes to now, before it has a key."""

    recipients: tuple[str, ...]
    title: str
    body: str
    link: str
    container: str | None = None

    def same(self, item: Item) -> bool:
        return (
            self.recipients,
            self.title,
            self.body,
            self.link,
            self.container,
        ) == (item.recipients, item.title, item.body, item.link, item.container)


@dataclasses.dataclass(frozen=True)
class _Want:
    """An item due now: how to read its draft, its kind of key, and its number (None: one from the counter)."""

    draft: Callable[[], Awaitable[Draft | None]]
    kind: str
    number: int | None = None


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
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        every: float = EVERY,
        member: Callable[[str, str | None], bool] | None = None,
        landing: LandingGates | None = None,
    ) -> None:
        """`approvers`: who approves requests on a project, for a wait on no person (None: no item for it).
        `requests`, `master`: the open coordinators' requests and the Masters' pending ones (None: none).
        `member(person, workspace)`: whether they have a role in that workspace or org-wide, from a worker thread
        (None: everyone has). `landing`: what the landing of a waiting task needs (None: its person has it)."""
        self._member = member
        self._landing = landing
        self._roles: dict[tuple[str, str | None], bool] = {}  # the last answers read
        self._organisation = organisation
        self._notifications = notifications
        self._store = store
        self._places = places
        self._approvers = approvers
        self._requests = requests
        self._master = master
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
        self._closed = False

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
        self._closed = True  # the listeners may still call: nothing starts a sync now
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

    def requests_changed(self) -> None:
        self._poke(REQUESTS)

    def masters_changed(self) -> None:
        self._poke(MASTERS)

    def _poke(self, group: str) -> None:
        if self._closed:
            return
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
        wanted: dict[str, _Want] = {}
        roles: dict[tuple[str, str | None], bool] = {}
        for wait in self._waits:
            who = self._who(wait)
            if who is None:
                continue
            if who != APPROVERS and not await self._has_role(
                who, wait.workspace_id, roles
            ):
                who = APPROVERS  # its person left: those who answer requests on its project get it
            ref = f"{_WAIT}{wait.id}@{wait.began.astimezone(UTC).isoformat()}:{who}"
            wanted[ref] = _Want(_bound(self._wait_item, ref, wait, who), "wait")
        self._nobody = {ref: at for ref, at in self._nobody.items() if ref in wanted}
        await self._bring(_WAIT, wanted)

    async def _sync_requests(self) -> None:
        if self._requests is None:
            return
        wanted = {
            f"{_REQUEST}{request.id}": _Want(
                _bound(self._request_item, request), "request", request.id
            )
            for request in await self._requests.open()
        }
        await self._bring(_REQUEST, wanted)

    async def _sync_masters(self) -> None:
        if self._master is None:
            return
        wanted = {
            f"{_MASTER}{request.id}": _Want(
                _bound(self._master_item, request), "master-request", request.id
            )
            for request in await self._master.pending()
        }
        await self._bring(_MASTER, wanted)

    async def _bring(self, prefix: str, wanted: dict[str, _Want]) -> None:
        """Closes the items of `prefix` that are not wanted, then brings each wanted one up to date: each alone, so
        that one that fails stops none of the others."""
        for ref, item in list(self._open.items()):
            if ref.startswith(prefix) and ref not in wanted:
                await self._alone(ref, self._close(item))
        for ref, want in wanted.items():
            await self._alone(ref, self._bring_one(ref, want))

    async def _alone(self, ref: str, work: Awaitable[None]) -> None:
        try:
            await work
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - tried again at the next sync
            log.warning(
                "work: the Needs you item %s was not brought up to date (%s)",
                ref,
                type(exc).__name__,
            )

    async def _bring_one(self, ref: str, want: _Want) -> None:
        """Opens the item, updates its text or recipients, or opens it again under a new key when someone lost it; then
        sends it if the notification service has not taken it."""
        draft = await want.draft()
        kept = self._open.get(ref)
        if kept is None:
            if draft is None:
                return
            item = _item(ref, await self._new_key(want, again=False), draft)
        elif draft is None or draft.same(kept):
            item = kept  # as it is (no one to send it to now: it stays as it was)
        elif set(kept.recipients) - set(draft.recipients):
            # A recipient no longer answers it: its key closes for all, and it opens again for the others.
            if not await self._notifications.close(kept.key):
                return  # tried again at the next sync
            item = _item(ref, await self._new_key(want, again=True), draft)
        else:
            # New recipients, or new text: the same key, sent again (no push to those who had it).
            item = _item(ref, kept.key, draft)
        if item is not kept:
            await self._store.save(item)  # kept first: a restart closes it, sent or not
            self._open[ref] = item
        if not item.notified and await self._notifications.notify(item):
            item = dataclasses.replace(item, notified=True)
            await self._store.save(item)
            self._open[ref] = item

    async def _new_key(self, want: _Want, *, again: bool) -> str:
        if want.number is None:
            return self._key(want.kind, await self._store.next_number())
        key = self._key(want.kind, want.number)
        return f"{key}/{await self._store.next_number()}" if again else key

    async def _close(self, item: Item) -> None:
        if await self._notifications.close(item.key):
            await self._store.remove(item.ref)
            self._open.pop(item.ref, None)

    # Waits

    async def _has_role(
        self,
        person: str,
        workspace: str | None,
        roles: dict[tuple[str, str | None], bool],
    ) -> bool:
        """Whether `person` has a role in `workspace` or org-wide, read once a sync (`roles`). Not read: the last
        answer read (none yet: they have it), so a read error moves no item."""
        if self._member is None:
            return True
        place = (person, workspace)
        if place not in roles:
            try:
                roles[place] = self._roles[place] = await asyncio.to_thread(
                    self._member, person, workspace
                )
            except Exception:
                log.exception(
                    "needs you: the role of %s in %s was not read", person, workspace
                )
                roles[place] = self._roles.get(place, True)
        return roles[place]

    def _who(self, wait: Wait) -> str | None:
        """Whom a wait's item goes to: its person, `APPROVERS` for a wait on no person, or None for no item of the
        work service's."""
        if wait.on is not On.YOU or wait.task_id is None or wait.coordinator:
            return None
        if wait.kind is WaitKind.BLOCKED and not wait.taken:
            return None  # an open request of its session has the agent_session service's own item
        return wait.person if wait.person is not None else APPROVERS

    async def _wait_item(self, ref: str, wait: Wait, who: str) -> Draft | None:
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
            others = await self._landers(ref, wait, who)
            recipients = tuple(sorted({who, *others}))
        place = await self._place(wait.project_id, wait.workspace_id)
        body = wait_body(wait, place.name if place else "")
        if who != APPROVERS and len(recipients) > 1:
            body = f"{body}\n{NOT_THEIRS}"
        return Draft(
            recipients,
            f"Task {wait.task_id} waits on you",
            body,
            self._link(wait.workspace_id, wait.task_id),
            place.container if place else None,
        )

    async def _landers(self, ref: str, wait: Wait, who: str) -> tuple[str, ...]:
        """Who else gets the wait of `who`'s task: those who may land it, when it waits for that and `who` may not.
        Not read: those who have it now, so a read error takes it from nobody, and never keeps it from `who`."""
        task_id, project_id = wait.task_id, wait.project_id
        if (
            self._approvers is None
            or self._landing is None
            or task_id is None
            or project_id is None
            or wait.kind not in _FOR_LANDING
        ):
            return ()
        try:
            steps = (
                (LAND,)
                if wait.kind is WaitKind.LANDING
                else await self._landing.landing_steps(task_id)
            )
            # With no step, nothing lands from where the task is: `who` lacks nothing.
            if await lacking(self._approvers, who, project_id, steps, task_id) is None:
                return ()
            able = await self._approvers.able(project_id, steps, task_id)
        except Exception as exc:  # noqa: BLE001 - read again at the next sync
            log.warning(
                "work: who may land task %s was not read (%s)",
                task_id,
                type(exc).__name__,
            )
            kept = self._open.get(ref)
            return kept.recipients if kept is not None else ()
        return tuple(sorted(able - {who}))[: MAX_RECIPIENTS - 1]

    async def _holders(self, project_id: int | None) -> tuple[str, ...]:
        if self._approvers is None:
            return ()
        holders = await self._approvers.holders(project_id)
        if not holders and project_id is not None:
            holders = await self._approvers.holders(None)
        return _recipients(holders)

    # Requests

    async def _request_item(self, request: CoordinatorRequest) -> Draft | None:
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
        return Draft(
            _recipients(_answering(approvers)),
            title,
            f"{name}: {said}." if name else f"{said[0].upper()}{said[1:]}.",
            self._panel(place.workspace_id if place else None, "request", request.id),
            place.container if place else None,
        )

    async def _master_item(self, request: MasterRequest) -> Draft | None:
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
        return Draft(
            _recipients(_answering(approvers)),
            f"Master request {request.id} waits for an answer",
            f"{name}: {said}." if name else f"{said[0].upper()}{said[1:]}.",
            self._panel(
                place.workspace_id if place else None, "master-request", request.id
            ),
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

    @staticmethod
    def _link(workspace_id: str | None, task_id: int | None) -> str:
        """The item's place in the web app: its task on the board, else the board of its own workspace, else the home
        page (an item of no workspace: every recipient can open it, and the item names what waits)."""
        if workspace_id is None:
            return "/"
        board = f"/workspace/{quote(workspace_id, safe='')}/work"
        return board if task_id is None else f"{board}/tasks/{task_id}"

    @staticmethod
    def _panel(workspace_id: str | None, kind: str, number: int) -> str:
        """A request's place in the web app: the coordinators panel of its workspace, open on it
        (`?request=<id>`, `?master-request=<id>`), else the home page (a request of no workspace)."""
        if workspace_id is None:
            return "/"
        return f"/workspace/{quote(workspace_id, safe='')}/work/coordinators?{kind}={int(number)}"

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


def _item(ref: str, key: str, draft: Draft) -> Item:
    return Item(
        ref,
        key,
        draft.recipients,
        draft.title,
        draft.body,
        draft.link,
        draft.container,
    )


def _bound(
    make: Callable[..., Awaitable[Draft | None]], *args: object
) -> Callable[[], Awaitable[Draft | None]]:
    async def bound() -> Draft | None:
        return await make(*args)

    return bound
