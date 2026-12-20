"""A coordinator's Master.

A coordinator asks its person for a Master of its own with `coordinator_master_ask` (`Requests.ask_master`); once
it is approved (by its person, or an approver when its person lacks the right), a fresh Master starts for it (`CoordinatorMasters.start`), in an agent session through the `Runs`
port. While it is live, `send` sends the coordinator's words to it as a prompt, marked as the coordinator's ("From the
acme/web coordinator:"), and its chat logs them as a `message` to its Master. The Master answers with
`master_coordinator_send`, which reaches the coordinator marked "From your Master (request N):"
(`Conversations.from_master`). `status` shows its Master and its open Master request.

Its Master's life reaches its chat as `master` entries with fields (`MasterNews`): started, didn't start (why), finished
(its outcome), stopped idle, stopped by its person, gone. Each ending wakes the coordinator saying how it ended, the
outcome when it finished; a coordinator switched off isn't woken, which is logged. Its Master runs on until it finishes,
goes idle or is stopped, whatever its coordinator does."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from naas_abi_core.services.work.coordinators.domain.conversations import (
    Conversations,
    message_text,
    sender_mark,
    your_master,
)
from naas_abi_core.services.work.coordinators.domain.coordinators import Coordinators
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorError,
    CoordinatorKey,
    EntryKind,
    LogEntry,
    MasterNews,
    NewEntry,
    NotDelivered,
    Place,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    MASTER_IDLE_MINUTES,
    MAX_MASTER_MESSAGE,
    CoordinatorRequest,
    MasterView,
    NoMaster,
)
from naas_abi_core.services.work.coordinators.domain.requests import (
    MASTER_ASK,
    Requests,
)
from naas_abi_core.services.work.coordinators.request_ports import CoordinatorMasters

log = logging.getLogger(__name__)

STATUS = "coordinator_master_status"
# How each life reads in its coordinator's chat, which its person reads, and in what wakes the coordinator (`None`: it
# isn't woken). `{its}`/`{your}` name its Master, `{detail}` is its outcome or why.
STARTED, FAILED, FINISHED, IDLE, STOPPED, GONE = (
    "started",
    "failed",
    "finished",
    "idle",
    "stopped",
    "gone",
)
ENTRIES = {
    STARTED: "{Its} runs.",
    FAILED: "{Its} didn't start: {detail}",
    FINISHED: "{Its} finished: {detail}",
    IDLE: f"{{Its}} stopped after {MASTER_IDLE_MINUTES} minutes idle, with none of its writes waiting for your person.",
    STOPPED: "Its person stopped {its}.",
    GONE: "{Its} is gone: its agent session closed outside the work service.",
}
AGAIN = f"Ask again with `{MASTER_ASK}` if you still need one."
WAKES = {
    FAILED: f"{{Your}} didn't start: {{detail}} {AGAIN}",
    FINISHED: "{Your} finished. Its outcome:\n\n{detail}",
    IDLE: (
        f"{{Your}} stopped after {MASTER_IDLE_MINUTES} minutes with nothing to do and none of its writes waiting for your "
        f"person. {AGAIN}"
    ),
    STOPPED: f"Your person stopped {{your}}. {AGAIN}",
    GONE: f"{{Your}} is gone: its agent session closed outside the work service. It no longer runs. {AGAIN}",
}


def _its(request_id: int | None) -> str:
    return "its Master" if request_id is None else f"its Master (request {request_id})"


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


class Masters:
    def __init__(
        self,
        requests: Requests,
        masters: CoordinatorMasters,
        conversations: Conversations,
        coordinators: Coordinators,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._requests = requests
        self._masters = masters
        self._conversations = conversations
        self._coordinators = coordinators
        self._clock = clock

    # A coordinator's commands

    async def ask(
        self, place: Place, task_id: object, reason: object
    ) -> tuple[CoordinatorRequest, CoordinatorRequest | None]:
        """Asks its person for a Master of its own: see `Requests.ask_master`."""
        return await self._requests.ask_master(place, task_id, reason)

    async def send(self, place: Place, text: object) -> LogEntry:
        """Sends its words to its live Master as a prompt, marked as its own, and logs them in its chat as a message to
        its Master. Raises InvalidRequest (empty, too long), NoMaster (none live: starting, ended or never asked) or
        NotDelivered (the agent session service didn't take it, or its Master waits at a request and took nothing:
        nothing is logged)."""
        text = message_text(text, MAX_MASTER_MESSAGE)
        master = await self._masters.master(place.key)
        if master is None or not master.live:
            raise NoMaster(
                _no_master(master, await self._requests.master_request(place.key))
            )
        if not await self._masters.tell(
            place.key, f"From {sender_mark(place)}:\n\n{text}"
        ):
            raise NotDelivered(
                "Not sent: your Master waits at a request and took nothing. Your chat doesn't log it. Send it again once "
                "its request is answered."
            )
        entry = NewEntry(
            place.key,
            EntryKind.MESSAGE,
            text,
            self._clock(),
            recipient=your_master(master.request_id),
        )
        return await self._conversations.add(entry)

    async def status(
        self, place: Place
    ) -> tuple[MasterView | None, CoordinatorRequest | None]:
        """Its Master (live, starting, or how the last one ended) and its open Master request, either or both None."""
        return await self._masters.master(
            place.key
        ), await self._requests.master_request(place.key)

    # Its Master's life, as the master domain tells it

    async def told(
        self, key: CoordinatorKey, request_id: int | None, life: str, detail: str | None
    ) -> None:
        """Logs its Master's news in its chat, and wakes it with an ending. `starting` says nothing: the approved request's
        entry and wake said it already. Raises nothing: a failure is logged."""
        if life not in ENTRIES:
            return
        names = {
            "its": _its(request_id),
            "Its": _cap(_its(request_id)),
            "your": your_master(request_id),
            "Your": _cap(your_master(request_id)),
            "detail": (detail or "").strip() or "no reason given.",
        }
        news = MasterNews(
            request_id, life, (detail or "").strip(), by_you=life == STOPPED
        )
        # Under its coordinator's Master lock: the approval that started it is logged, and its wake queued, first.
        async with self._requests.master_lock(key):
            try:
                await self._conversations.add(
                    NewEntry(
                        key,
                        EntryKind.MASTER,
                        ENTRIES[life].format(**names),
                        self._clock(),
                        master=news,
                    )
                )
            except Exception:
                log.exception(
                    "%s's Master is %s, but its chat didn't log it", key, life
                )
            if life in WAKES:
                text = WAKES[life].format(**names)
                self._requests.wake_after(
                    key, lambda: self._wake(key, text, life), f"its Master {life}"
                )

    async def _wake(self, key: CoordinatorKey, text: str, life: str) -> None:
        try:
            if not (await self._coordinators.state(key)).enabled:
                log.info(
                    "%s's Master is %s: its coordinator is switched off, so it isn't woken",
                    key,
                    life,
                )
                return
            # Never a message: its request's outcome, queued first by `wake_after`, must go in before its Master's
            # news, which a message would overtake.
            await self._coordinators.wake(key, text)
        except CoordinatorError as refused:
            log.info(
                "%s's Master is %s: its coordinator wasn't woken: %s",
                key,
                life,
                refused,
            )
        except Exception:
            log.exception("waking %s about its Master failed", key)

    async def settled(self) -> None:
        """Until every coordinator woken about its Master has its reason (tests wait on it)."""
        await self._requests.settled()

    async def close(self) -> None:
        """Its wakes are the requests' (`Requests.wake_after`): `Requests.close` cancels them."""


def _no_master(master: MasterView | None, request: CoordinatorRequest | None) -> str:
    """Why `send` has no Master to send to, and what to do."""
    if master is not None and master.starting:
        return f"{_cap(your_master(master.request_id))} is starting: send once `{STATUS}` says it is live."
    if request is not None:
        return f"You have no Master yet: your request {request.id} waits for your person's answer."
    ended = (
        f" {_cap(your_master(master.request_id))} ended ({master.ended})."
        if master is not None and master.ended
        else ""
    )
    return f"You have no Master running.{ended} Ask your person for one with `{MASTER_ASK}`, your diagnosis as `reason`."
