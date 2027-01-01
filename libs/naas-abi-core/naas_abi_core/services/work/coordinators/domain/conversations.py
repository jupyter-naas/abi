"""Each coordinator's conversation: its log, the messages it gets, and what it says back.

The log holds what was said to a coordinator (its person's messages, `you`; messages from its person's Master or from a
coordinator above it in its person's chain, `message`), what woke it otherwise (`woke`), what it says (`reply`), what it sent (`message` with a
recipient), what it did (`action`), and later what it hands up (`escalation`) and what it is asked to settle
(`proposal`). A message wakes its coordinator with the text sent to it, marked with whom it is from; it goes in once
the coordinator takes input, as any reason does. Only `reply` puts a coordinator's own words in its chat.

Messages only go down one person's chain: a person writes to their own coordinators alone, their Master to their own
coordinators alone, their organisation coordinator to any of their workspace's or project's coordinators, their
workspace's coordinator to their coordinators of its projects. Nothing reaches another person's coordinator.
A coordinator answers each message it gets with a reply; until it does, the message is one of its open items, which keep
it from stopping for being idle. Each new entry is heard at once (`on_entry`): nothing polls.

Each thread of a coordinator has a log of its own, read and marked read by `thread`: what is written there, its
agent's replies and what it did. `Threads` keeps them; what a thread's agent does through its operations goes in its log
(`thread` on `reply`, `action` and `send`)."""

import logging
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from naas_abi_core.services.work.coordinators.domain.coordinators import Coordinators
from naas_abi_core.services.work.coordinators.domain.models import (
    LOG_PAGE,
    MAX_LOG_PAGE,
    MAX_MESSAGE,
    CoordinatorKey,
    CoordinatorNotFound,
    CoordinatorSession,
    CoordinatorState,
    EntryKind,
    InvalidRequest,
    Kind,
    LogCounts,
    LogEntry,
    LostSession,
    MasterSender,
    NewEntry,
    OutOfScope,
    Place,
    StartRefused,
    project_key,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    CoordinatorRequest,
)
from naas_abi_core.services.work.coordinators.ports import (
    ConversationLog,
    CoordinatorPlaces,
    OpenItems,
)
from naas_abi_core.services.work.coordinators.proposal_ports import ProposalStore
from naas_abi_core.services.work.coordinators.request_ports import CoordinatorRequests

log = logging.getLogger(__name__)

PERSON = "your person"  # whose messages they are, when no name came with them
MASTER = "the Master"
MAX_AUTHOR = 100
DOWN_ONLY = (
    "Messages only go down your person's chain: from the organisation coordinator to any of their workspace's or "
    "project's coordinators, from a workspace's coordinator to their coordinators of its projects. A project's "
    "coordinator sends none. Say what needs someone else in your reply."
)
NOT_TO_ORGANISATION = (
    "Messages only go down: nothing sends to the organisation coordinator but your person and their Master. Name a "
    "workspace's or a project's coordinator."
)
NOT_YOUR_COORDINATOR = "A person writes to their own coordinators alone."
# How a message from the organisation coordinator is marked: "From the organisation coordinator:".
ORGANISATION_SENDER = "the organisation coordinator"
# The chat's line for a lost conversation. Only a sandbox known to be another one is said to be gone.
LOST_REPLACED = (
    "{who} lost its conversation: the sandbox of its agent session is gone, and a new, empty one took its place. Its "
    "agent no longer remembers what was said before (this chat keeps it), and files that were not pushed went with the "
    "old sandbox. A fresh session goes on, with its brief and what waits for it."
)
LOST_KEPT = (
    "{who} lost its conversation: its agent no longer finds it in the sandbox of its agent session. It no longer "
    "remembers what was said before (this chat keeps it). A fresh session goes on, with its brief and what waits for "
    "it. The old sandbox was not deleted, and files that were not pushed may still be in it: close the old session "
    "once you no longer need them."
)


async def unanswered(
    entries: ConversationLog, key: CoordinatorKey, thread: int | None = None
) -> int:
    """The messages said to a coordinator (or in one of its threads) since its last reply there: a reply answers
    every message before it."""
    return await entries.addressed(
        key, await entries.last(key, EntryKind.REPLY, thread), thread
    )


def message_text(text: object, limit: int = MAX_MESSAGE) -> str:
    """A message or a reply, as kept: trimmed, not empty, within `limit` (a message to a coordinator's Master has
    its own). Raises InvalidRequest."""
    if not isinstance(text, str) or not text.strip():
        raise InvalidRequest("Say something: the message is empty.")
    text = text.strip()
    if len(text) > limit:
        raise InvalidRequest(
            f"That is {len(text):,} characters: keep a message under {limit:,}."
        )
    return text


def sender_mark(place: Place) -> str:
    """How a message from a coordinator is marked to another, as the briefs name it (`SENDERS`): "From the
    organisation coordinator:", "From the coordinator of <workspace>:"."""
    if place.key.kind is Kind.ORGANISATION:
        return ORGANISATION_SENDER
    if place.key.kind is Kind.WORKSPACE:
        return f"the coordinator of {place.workspace}"
    return f"the {place.label.removeprefix('Coordinator · ')} coordinator"  # a project's never writes to another


def your_master(request_id: int | None) -> str:
    """How a coordinator's Master is named to it, in its chat and in what it is sent: "your Master (request 12)"."""
    return (
        "your Master" if request_id is None else f"your Master (request {request_id})"
    )


def master_author(by: MasterSender | None, to: CoordinatorKey) -> str:
    """How a Master's message is marked to a coordinator: "the Master" for its person's, "your Master (request 12)" from
    its own Master, "the Master of Coordinator · acme/web (request 12)" from another coordinator's."""
    if by is None:
        return MASTER
    if by.key == to:
        return your_master(by.request_id)
    request = f" (request {by.request_id})" if by.request_id is not None else ""
    return f"the Master of {by.label or by.key}{request}"


def author_name(author: str | None) -> str:
    """Who wrote a message, as kept: one line, within MAX_AUTHOR, its person when nobody is named. A thread's the
    same way as a main chat's."""
    return " ".join((author or "").split())[:MAX_AUTHOR] or PERSON


def from_sender(sender: str, text: str) -> str:
    """What is sent to a coordinator's agent for a message, or to a thread's agent."""
    return f"From {sender}:\n\n{text}"


class Conversations:
    def __init__(
        self,
        entries: ConversationLog,
        coordinators: Coordinators,
        places: CoordinatorPlaces,
        items: OpenItems,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        proposals: ProposalStore | None = None,
        requests: CoordinatorRequests | None = None,
    ) -> None:
        """`items`: what each coordinator still has to do, the same as `coordinators` keeps it awake for. `proposals`:
        the tasks agents filed for them, whose open ones each chat counts (none without them). `requests`: what
        they asked their person for, whose open ones each chat counts too, though they are their person's to settle
        and no open item of theirs."""
        self._proposals = proposals
        self._requests = requests
        self._entries = entries
        self._coordinators = coordinators
        self._places = places
        self._items = items
        self._clock = clock
        self._listeners: list[Callable[[LogEntry | None], None]] = []

    def on_entry(
        self, listener: Callable[[LogEntry | None], None]
    ) -> Callable[[], None]:
        """Hears each entry as it is added, of any coordinator, and None when a person read a chat (its counts changed),
        until the function it gives back is called."""
        self._listeners.append(listener)

        def stop() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return stop

    # Reading

    async def page(
        self,
        key: CoordinatorKey,
        before: int | None = None,
        limit: int = LOG_PAGE,
        thread: int | None = None,
    ) -> tuple[list[LogEntry], bool]:
        """Its newest `limit` entries before the entry `before` (the newest, when None), oldest first, and whether older
        ones remain: of its main chat, or of one of its threads. Raises CoordinatorNotFound or InvalidRequest."""
        await self._place(key)
        limit = _limit(limit)
        if before is not None and (
            isinstance(before, bool) or not isinstance(before, int) or before < 1
        ):
            raise InvalidRequest("`before` is an entry's id.")
        entries = await self._entries.page(key, before, limit + 1, thread)
        return entries[-limit:], len(entries) > limit

    async def since(
        self,
        key: CoordinatorKey,
        after: int,
        limit: int = MAX_LOG_PAGE,
        thread: int | None = None,
    ) -> list[LogEntry]:
        """Its entries after the entry `after`, oldest first: what a chat opened at `after` missed."""
        return await self._entries.after(key, max(after, 0), _limit(limit), thread)

    async def counts(self, key: CoordinatorKey) -> LogCounts:
        """What its person hasn't read in its chat (and the escalations among it), what it still has to do, its open
        proposals, and its open requests."""
        tally = (await self._entries.tallies([key]))[key]
        proposals = (
            (await self._proposals.open_counts([key]))[key]
            if self._proposals is not None
            else 0
        )
        requests = (
            (await self._requests.open_counts([key]))[key]
            if self._requests is not None
            else 0
        )
        return LogCounts(
            tally.unread,
            tally.escalations,
            await self._items.count(key),
            proposals,
            requests,
        )

    async def read_mark(self, key: CoordinatorKey, thread: int | None = None) -> int:
        """The newest entry its person has read, of its main chat or of one of its threads; 0 before any read."""
        return await self._entries.read_up_to(key, thread)

    async def mark_read(self, key: CoordinatorKey, up_to: int, by: str) -> LogCounts:
        """Its person (`by`, always given) read its chat up to the entry `up_to`, never past its newest: what comes later
        stays unread. Raises OutOfScope for another person, CoordinatorNotFound or InvalidRequest."""
        if by != key.person:
            raise OutOfScope(NOT_YOUR_COORDINATOR)
        await self.mark_read_in(key, up_to)
        return await self.counts(key)

    async def mark_read_in(
        self, key: CoordinatorKey, up_to: int, thread: int | None = None
    ) -> None:
        """Its main chat, or one of its threads, read up to the entry `up_to`, never past its newest. It checks no person:
        `mark_read` and `Threads.mark_read` checked it. Raises CoordinatorNotFound or InvalidRequest."""
        await self._place(key)
        if isinstance(up_to, bool) or not isinstance(up_to, int) or up_to < 0:
            raise InvalidRequest("`up_to` is an entry's id.")
        newest = await self._entries.page(key, None, 1, thread)
        await self._entries.mark_read(
            key, min(up_to, newest[0].id if newest else 0), thread
        )
        self._tell(None)

    async def overview(
        self, person: str, open_requests: Sequence[CoordinatorRequest] | None = None
    ) -> list[tuple[CoordinatorState, LogCounts]]:
        """Every coordinator of the person's chain with its counts: their organisation coordinator, workspaces', then
        projects'. Each count is read once for all of them: every board build shows them. `open_requests`: the open
        requests the caller read already, counted here rather than read again."""
        states = await self._coordinators.states(person)
        keys = [state.key for state in states]
        tallies = await self._entries.tallies(keys)
        # Each read once for all of them: the open items take the proposals' counts read here.
        proposals = (
            await self._proposals.open_counts(keys)
            if self._proposals is not None
            else None
        )
        items = await self._items.count_all(keys, proposals, tallies)
        proposals = proposals or {}
        if open_requests is not None:
            requests: dict[CoordinatorKey, int] = Counter(r.key for r in open_requests)
        else:
            requests = (
                await self._requests.open_counts(keys)
                if self._requests is not None
                else {}
            )
        return [
            (
                state,
                LogCounts(
                    tallies[state.key].unread,
                    tallies[state.key].escalations,
                    items.get(state.key, 0),
                    proposals.get(state.key, 0),
                    requests.get(state.key, 0),
                ),
            )
            for state in states
        ]

    # Writing to a coordinator

    async def message(
        self,
        key: CoordinatorKey,
        author: str,
        text: str,
        by: str,
        in_person: bool = True,
    ) -> LogEntry:
        """A message from its person (`by`, their principal id; `author`, their name): kept with its author, and sent to
        the coordinator, marked "From <author>:", once it takes input (it starts if need be). Written `in_person` (not by
        an agent or a key acting for them), it starts it after a failed start too. Raises OutOfScope (another
        person's coordinator), StartRefused (off, can't start: nothing is kept), CoordinatorNotFound or
        InvalidRequest."""
        if by != key.person:
            raise OutOfScope(NOT_YOUR_COORDINATOR)
        text = message_text(text)
        author = author_name(author)
        await self._coordinators.wake(
            key, from_sender(author, text), message=True, again=in_person
        )
        return await self.add(
            NewEntry(key, EntryKind.YOU, text, self._clock(), author=author)
        )

    async def wake(
        self,
        key: CoordinatorKey,
        reason: str,
        task_id: int | None = None,
        message: bool = False,
        again: bool = False,
    ) -> CoordinatorState:
        """The work service's wake: a wait (about `task_id`), a quiet project, what routing hands it. What woke it goes
        in its log too. It checks no person, as no person calls it: its callers wake the coordinator a wait or a project
        of its person's chain goes to. A person wakes their coordinator by writing to it (`message`, which checks them),
        or with its Wake (`again`, checked by its caller): either starts it again after a failed session. Raises as
        `Coordinators.wake`."""
        state = await self._coordinators.wake(key, reason, task_id, message, again)
        await self.add(
            NewEntry(
                key, EntryKind.WOKE, reason.strip(), self._clock(), task_id=task_id
            )
        )
        return state

    async def wake_thread(
        self, key: CoordinatorKey, thread: int, reason: str, task_id: int | None = None
    ) -> LogEntry | None:
        """A wait on a task the thread follows, or news of one: its agent wakes with it, and its log keeps it as a
        `woke` entry about the task. Raises as `Coordinators.wake_thread`: then nothing is kept. Once its agent has it,
        a log that can't be written is logged, never raised (None): the wake went in, and its caller mustn't hand the
        wait to someone else too."""
        await self._coordinators.wake_thread(key, thread, reason, task_id)
        try:
            return await self.add(
                NewEntry(
                    key,
                    EntryKind.WOKE,
                    reason.strip(),
                    self._clock(),
                    task_id=task_id,
                    thread_id=thread,
                )
            )
        except Exception:
            log.exception(
                "thread %s was woken, but its log didn't keep what woke it", thread
            )
            return None

    async def from_master(
        self,
        key: CoordinatorKey,
        text: str,
        by: MasterSender | None = None,
        person: str | None = None,
    ) -> LogEntry:
        """A Master's instructions: no approval, since a coordinator only acts within its limits. Its chat shows them,
        and they are sent to it, as the sender's (`master_author`): its person's own Master's (`person`), or a
        coordinator's Master's (`by`). A Master writes to its own person's coordinators alone. Raises OutOfScope, or as
        `message`."""
        if (by.key.person if by is not None else person) != key.person:
            raise OutOfScope(
                "A Master writes to the coordinators of its own person alone."
            )
        text = message_text(text)
        author = master_author(by, key)
        await self._coordinators.wake(key, from_sender(author, text), message=True)
        return await self.add(
            NewEntry(key, EntryKind.MESSAGE, text, self._clock(), author=author)
        )

    async def send(
        self, sender: Place, target: str, text: str, thread: int | None = None
    ) -> tuple[LogEntry, Place]:
        """A workspace's coordinator writes to its person's coordinator of one of its projects (by id or name), and the
        organisation coordinator to any of its person's workspace's or project's coordinators (named as the Master names
        them, `find`), which wakes with it. Both chats keep it: the sender's own copy goes in its `thread`'s log when one
        of its threads' agents sent it. Raises OutOfScope (a project's coordinator, another workspace's project, the
        organisation coordinator as the target), StartRefused (the target off), InvalidRequest."""
        if sender.key.kind is Kind.ORGANISATION:
            text = message_text(text)
            found = await self.find(target, sender.person)
            if found.key.kind is Kind.ORGANISATION:
                raise OutOfScope(NOT_TO_ORGANISATION)
            return await self._sent(sender, found, sender_mark(sender), text, thread)
        if sender.key.kind is not Kind.WORKSPACE:
            raise OutOfScope(DOWN_ONLY)
        text = message_text(text)
        found = await self._place(
            project_key(_scope_project(sender, target), sender.person)
        )
        return await self._sent(sender, found, sender_mark(sender), text, thread)

    async def _sent(
        self,
        sender: Place,
        target: Place,
        marked: str,
        text: str,
        thread: int | None = None,
    ) -> tuple[LogEntry, Place]:
        await self._coordinators.wake(
            target.key, from_sender(marked, text), message=True
        )
        now = self._clock()
        await self.add(
            NewEntry(target.key, EntryKind.MESSAGE, text, now, author=sender.label)
        )
        sent = NewEntry(
            sender.key,
            EntryKind.MESSAGE,
            text,
            now,
            recipient=target.label,
            thread_id=thread,
        )
        return await self.add(sent), target

    async def notify(
        self,
        sender: Place,
        key: CoordinatorKey,
        marked: str,
        text: str,
        task_id: int | None = None,
    ) -> LogEntry | None:
        """Tells a coordinator what another did in its scope (a task it created there): a message in its chat, from
        the sender, about `task_id`, that wakes it, sent marked "From <marked>:". Only one that is on hears it: None
        when it is off or can't start, which never fails what the sender did. The sender's own chat logs what it did.
        Raises OutOfScope for another person's coordinator: nothing goes across chains."""
        if key.person != sender.person:
            raise OutOfScope(NOT_YOUR_COORDINATOR)
        text = message_text(text)
        try:
            if not (await self._coordinators.state(key)).enabled:
                return None
            await self._coordinators.wake(
                key, from_sender(marked, text), task_id, message=True
            )
        except (StartRefused, CoordinatorNotFound) as refused:
            # Never its text: a person's message stays in their own chat.
            log.info("%s wasn't told what it was sent: %s", key, refused)
            return None
        entry = NewEntry(
            key,
            EntryKind.MESSAGE,
            text,
            self._clock(),
            author=sender.label,
            task_id=task_id,
        )
        return await self.add(entry)

    # What a coordinator writes

    async def reply(
        self,
        key: CoordinatorKey,
        text: str,
        task_id: int | None = None,
        thread: int | None = None,
    ) -> LogEntry:
        """Its words in its chat, or a thread's agent's in its thread: it answers every message said to it
        before."""
        entry = NewEntry(
            key,
            EntryKind.REPLY,
            message_text(text),
            self._clock(),
            task_id=task_id,
            thread_id=thread,
        )
        return await self.add(entry)

    async def action(
        self,
        key: CoordinatorKey,
        text: str,
        task_id: int | None = None,
        thread: int | None = None,
    ) -> LogEntry:
        """Something it did through one of its operations (each operation that changes something calls it): in its main
        chat, or a thread's log for its agent's."""
        return await self.add(
            NewEntry(
                key,
                EntryKind.ACTION,
                text,
                self._clock(),
                task_id=task_id,
                thread_id=thread,
            )
        )

    async def lost(self, session: CoordinatorSession, replaced: bool) -> LogEntry:
        """Its agent session lost its conversation (`Coordinators.on_lost`): one line in that chat, which stays once the
        fresh session runs. It says what was lost, and never more than is known of the sandbox."""
        who = "This thread's agent" if session.thread_id else "This coordinator"
        return await self.add(
            NewEntry(
                session.key,
                EntryKind.LOST,
                (LOST_REPLACED if replaced else LOST_KEPT).format(who=who),
                self._clock(),
                thread_id=session.thread_id,
                lost=LostSession(session.session_id or "", replaced),
            )
        )

    async def add(self, entry: NewEntry) -> LogEntry:
        kept = await self._entries.add(entry)
        self._tell(kept)
        return kept

    # Finding one

    async def find(self, target: str, person: str) -> Place:
        """One of the person's coordinators by what the Master calls it: a workspace's or project's name,
        `workspace/project`, or `workspace:<id|name>` and `project:<id|name>`. A bare `organisation` always names the organisation coordinator: a
        workspace or project called "organisation" is then `workspace:organisation`, `project:organisation` or
        `workspace/organisation`. Raises InvalidRequest when none or several match."""
        text = (target or "").strip()
        if not text:
            raise InvalidRequest(
                "Name the coordinator: a workspace, a project, or workspace/project."
            )
        places = await self._places.places(person)
        organisation = next(
            (p for p in places if p.key.kind is Kind.ORGANISATION), None
        )
        if _same(text, Kind.ORGANISATION.value) and organisation is not None:
            return organisation
        kind, _, rest = text.partition(":")
        if rest and kind.strip().lower() in (Kind.WORKSPACE.value, Kind.PROJECT.value):
            wanted = Kind(kind.strip().lower())
            found = [
                p
                for p in places
                if p.key.kind is wanted and _named(p, rest.strip(), by_id=True)
            ]
        elif "/" in text:
            workspace, _, project = text.partition("/")
            found = [
                p
                for p in places
                if p.project is not None
                and _same(p.workspace, workspace)
                and _same(p.project, project)
            ]
        else:
            found = [p for p in places if _named(p, text, by_id=False)]
        if len(found) == 1:
            return found[0]
        if not found:
            names = ", ".join(coordinator_name(p) for p in places) or "none"
            raise InvalidRequest(f"No coordinator {text!r}. Coordinators: {names}.")
        raise InvalidRequest(
            f"Several coordinators answer to {text!r}: {', '.join(coordinator_name(p) for p in found)}. Name one of them that way."
        )

    async def name(self, key: CoordinatorKey) -> str:
        """How the Master names it: `workspace:acme`, `acme/web`, `organisation`, as `find` takes it back."""
        return coordinator_name(await self._place(key))

    # Helpers

    async def _place(self, key: CoordinatorKey) -> Place:
        try:
            return await self._places.place(key)
        except LookupError:
            raise CoordinatorNotFound(
                f"There is no {key.kind.value} {key.id}."
            ) from None

    def _tell(self, entry: LogEntry | None) -> None:
        """Each listener hears the entry added, or None when only a count changed (a read)."""
        for listener in list(self._listeners):
            try:
                listener(entry)
            except Exception:
                log.exception("a conversation listener failed")


def _limit(limit: int) -> int:
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_LOG_PAGE
    ):
        raise InvalidRequest(f"A page holds 1 to {MAX_LOG_PAGE} entries.")
    return limit


def _scope_project(place: Place, wanted: object) -> int:
    """One of its projects, by id or name. Raises OutOfScope for any other."""
    text = str(wanted if wanted is not None else "").strip()
    found = [
        p
        for p in place.projects
        if (text.isdigit() and p.id == int(text)) or _same(p.name, text)
    ]
    if len(found) != 1:
        names = ", ".join(f"{p.name} ({p.id})" for p in place.projects) or "none"
        raise OutOfScope(f"{text or 'That'} isn't one of your projects: {names}.")
    return found[0].id


def _same(a: str, b: str) -> bool:
    return a.strip().lower() == b.strip().lower()


def _named(place: Place, text: str, by_id: bool) -> bool:
    if by_id and place.key.kind is Kind.PROJECT and text.isdigit():
        return place.key.id == int(text)
    if by_id and place.key.kind is Kind.WORKSPACE and place.key.id == text:
        return True
    if place.key.kind is Kind.ORGANISATION:
        return False  # only `organisation`, which `find` takes first, names it
    return _same(place.project if place.project is not None else place.workspace, text)


def coordinator_name(place: Place) -> str:
    """How the Master names it back: `workspace:acme`, `acme/web`, `organisation`."""
    if place.key.kind is Kind.ORGANISATION:
        return Kind.ORGANISATION.value
    return (
        f"{place.workspace}/{place.project}"
        if place.project is not None
        else f"workspace:{place.workspace}"
    )
