"""WebSocket frames over NATS between Nexus and a module's app (abi.app.v1).

Each side holds the frames it sends (``FrameSource``) on a stream inbox of its
own, and the other side pulls them (``FrameReader``): one batch per pull, with
all the frames of the queue up to a byte limit. Nexus holds the browser's
frames and the module pulls them; the module holds the app's frames and Nexus
pulls them. The rules are those of the bodies (``app_streams.py``):

* sequence numbers, and the same batch again for a pull of the last sequence
  (a lost reply);
* a keepalive: a pull with nothing to take is answered empty after
  KEEPALIVE_SECONDS, and the reader asks again;
* "peer gone": the holder ends when no pull comes for IDLE_SECONDS, the reader
  when its pulls stay unanswered (PULL_RETRIES timeouts) or find nobody for
  NO_RESPONDERS_SECONDS;
* cancel: a reader that leaves tells the holder.

Flow control: the holder's queue is bounded (``queue_bytes``), and a sender
waits while it is full. The reader takes frames only while its own queue has
room; while it is full, it sends ``hold`` pulls, which tell the holder that it
is still there. A slow app thus stops Nexus, which stops reading the browser.

A socket stays open through a reconnect of either side's NATS connection (the
engine kicks a connection when IAM changes): the reader sends its pull again at
once after its own connection reconnects, and the holder answers the pull of
the same sequence in place of the one it waited with.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from dataclasses import dataclass
from typing import Any

from naas_abi_proto.app.v1 import app_pb2 as pb
from nats.errors import Error as NATSError
from nats.errors import NoRespondersError
from nats.errors import TimeoutError as NATSTimeoutError

from naas_abi_sdk.app_streams import chunk_bytes
from naas_abi_sdk.broker_flush import flush_to_broker
from naas_abi_sdk.messages import reply, reply_allowed, stream_inbox
from naas_abi_sdk.transport import RPCError

logger = logging.getLogger(__name__)

# A pull with nothing to take is answered empty after this.
KEEPALIVE_SECONDS = 5.0
PULL_TIMEOUT_SECONDS = KEEPALIVE_SECONDS + 5.0
# A pull that stays unanswered is sent again, this many times in a row.
PULL_RETRIES = 3
# The holder gives up when nobody pulled for this long (the reader is gone).
IDLE_SECONDS = 60.0
# A pull that finds no subscriber (the holder's connection reconnects) is sent
# again, for this long at most.
NO_RESPONDERS_SECONDS = 10.0
RETRY_DELAY_SECONDS = 0.25
# After the close of its direction, the holder answers a repeated pull for this
# long: past the reader's pull timeout.
LINGER_SECONDS = PULL_TIMEOUT_SECONDS + 5.0
# What a sender may queue before it waits, on each side.
QUEUE_BYTES = 1024 * 1024
# The largest message, unless a side sets its own.
MAX_MESSAGE_BYTES = 1024 * 1024

# Close codes (RFC 6455, section 7.4.1).
NORMAL = 1000
GOING_AWAY = 1001
NO_STATUS = 1005
ABNORMAL = 1006
POLICY = 1008
TOO_LARGE = 1009
INTERNAL_ERROR = 1011
RESTART = 1012
# Codes that are never sent in a close frame: they only report one.
UNSENDABLE = frozenset({NO_STATUS, ABNORMAL, 1015})


def sendable_code(code: int) -> int:
    """``code`` as a close frame may carry it: 1000 for none, 1011 for an
    abnormal end (1006), and the code itself otherwise."""
    if code == NO_STATUS or not code:
        return NORMAL
    if code in UNSENDABLE or not (1000 <= code <= 4999):
        return INTERNAL_ERROR
    return code


@dataclass(frozen=True)
class Received:
    """A whole message of the peer, or the end of its direction (``closed``).

    An end the peer did not send (it is gone, or a message was too large)
    has ``error``: the reason, for the logs."""

    data: bytes = b""
    text: bool = False
    closed: bool = False
    code: int = 0
    reason: str = ""
    error: str = ""


class PeerGone(Exception):
    """The reader of these frames cancelled or stopped pulling: stop sending."""


def _close_frame(code: int, reason: str) -> pb.WebSocketFrame:
    # A close reason is at most 123 bytes in a close frame (RFC 6455, 5.5).
    encoded = reason.encode()[:123].decode(errors="ignore")
    return pb.WebSocketFrame(close=True, close_code=code, close_reason=encoded)


def _final(batch: pb.FrameBatch | None) -> bool:
    """Whether ``batch`` ends its direction: an error, or a close frame."""
    if batch is None:
        return False
    if batch.HasField("error") and batch.error.code:
        return True
    return bool(batch.frames) and batch.frames[-1].close


class FrameSource:
    """Holds one direction's frames and answers pulls for them on its own inbox.

    ``send(data, text=)`` queues one message, in parts when it is larger than
    one NATS message; it waits while the queue holds ``queue_bytes`` or more
    and raises PeerGone once the reader is gone. ``send_close(code, reason)``
    queues the close, which ends the direction: it never waits for room.
    ``abort(code, message)`` drops what was not pulled yet and ends with an
    error at once. ``gone`` is set when the reader cancelled or stopped pulling
    for ``idle_seconds``; ``done`` when it took the end. ``pulled`` is true
    once a pull came. ``stop()`` releases the inbox.

    ``inbox``: a subject the caller names in place of a stream inbox of
    ``nc`` (the node of an enrolled machine holds its output on its own
    subtree, ending with a secret, so that it outlives a key rotation);
    ``queue`` subscribes in that queue group, and ``rebind(nc)`` moves the
    subscription to another connection of the same identity with no gap.
    """

    def __init__(
        self,
        nc: Any,
        *,
        idle_seconds: float | None = None,
        queue_bytes: int = QUEUE_BYTES,
        inbox: str | None = None,
        queue: str = "",
    ) -> None:
        self.nc = nc
        # A stream inbox: no one but the reader can name it.
        self.inbox = inbox or stream_inbox(nc)
        self._queue_group = queue
        self.idle_seconds = IDLE_SECONDS if idle_seconds is None else idle_seconds
        self.queue_bytes = queue_bytes
        self.gone = asyncio.Event()
        self.done = asyncio.Event()
        # A pull came: a reader is there (or was).
        self.pulled = False
        # A close or an error is queued: nothing more is sent.
        self.ended = False
        self._queue: deque[pb.WebSocketFrame] = deque()
        self._queued = 0
        self._failure: RPCError | None = None
        self._ready = asyncio.Event()  # something to take
        self._room = asyncio.Event()  # a sender may queue more
        self._room.set()
        self._sending = asyncio.Lock()  # the parts of one message stay together
        self._last: pb.FrameBatch | None = None
        self._subscription: Any = None
        self._watchdog: asyncio.Task | None = None
        self._serving: asyncio.Task | None = None
        self._serving_sequence = -1
        # The pull being served took its batch and only answers now: the
        # reader may already send the next one (a publish can wait for a flush).
        self._answering = False
        self._answers: set[asyncio.Task] = set()
        self._last_pull = 0.0

    async def start(self, *, watch: bool = True) -> None:
        """Answer pulls from now on. ``watch=False``: the idle clock starts
        only at ``watch()`` (Nexus's source waits for the app's accept, which
        may take longer than the idle time)."""
        self.touch()
        self._subscription = await self.nc.subscribe(
            self.inbox, queue=self._queue_group, cb=self._on_pull
        )
        await flush_to_broker(self.nc)
        if watch:
            self.watch()

    async def rebind(self, nc: Any) -> None:
        """Answer pulls on ``nc`` from now on: it subscribes there first, then
        leaves the old connection (a queue group keeps one answer per pull)."""
        subscription = await self.subscribe_on(nc)
        if subscription is not None:
            await flush_to_broker(nc)
        old = self.switch(nc, subscription)
        if old is not None:
            with contextlib.suppress(Exception):
                await old.unsubscribe()

    async def subscribe_on(self, nc: Any) -> Any:
        """The first half of a move to ``nc``: a subscription there, in the
        same queue group, next to the current one (which stays). None when the
        source is released. Flush ``nc`` before ``switch``; on a failed move,
        unsubscribe what this returned and the source stays as it was."""
        if self.gone.is_set() or self._subscription is None:
            return None
        return await nc.subscribe(self.inbox, queue=self._queue_group, cb=self._on_pull)

    def switch(self, nc: Any, subscription: Any) -> Any:
        """The second half: answer on ``nc`` with ``subscription`` (from
        ``subscribe_on``) from now on. It returns the subscription to leave,
        the old one (or the new one, when the source was released in between),
        for the caller to unsubscribe."""
        self.nc = nc
        if subscription is None:
            return None
        if self.gone.is_set() or self._subscription is None:
            return subscription
        old, self._subscription = self._subscription, subscription
        return old

    def watch(self) -> None:
        """Start the idle clock now: the reader is gone after ``idle_seconds``
        with no pull."""
        self.touch()
        if self._watchdog is None and not self.gone.is_set():
            self._watchdog = asyncio.create_task(self._watch())

    def touch(self) -> None:
        """Count now as a pull: the reader starts later than the source."""
        self._last_pull = asyncio.get_running_loop().time()

    @property
    def part_bytes(self) -> int:
        return chunk_bytes(getattr(self.nc, "max_payload", 1024 * 1024))

    async def send(self, data: bytes, *, text: bool = False) -> None:
        """Queue one message. A send cut off after a part of the message is
        queued (cancelled, or the reader gone) ends the direction with 1011:
        the reader drops the part, and never joins it with the next message."""
        size = self.part_bytes
        async with self._sending:
            if self.ended or self.gone.is_set():
                raise PeerGone()
            start, parts = 0, 0
            try:
                while True:
                    part = data[start : start + size]
                    start += size
                    more = start < len(data)
                    await self._wait_for_room()
                    if self.ended:
                        raise PeerGone()
                    self._push(pb.WebSocketFrame(text=text, data=part, more=more))
                    parts += 1
                    if not more:
                        return
            except BaseException:
                if parts:
                    self.send_close(INTERNAL_ERROR, "A message was cut off")
                raise

    def send_close(self, code: int, reason: str = "") -> None:
        """End this direction with a close, after the frames already queued."""
        if self.ended or self.gone.is_set():
            return
        self.ended = True
        self._push(_close_frame(sendable_code(code), reason))
        self._room.set()  # a sender waiting for room learns of the end

    def abort(self, code: str, message: str) -> None:
        """End with an error now, dropping the frames not pulled yet."""
        if self.ended and self._failure is not None:
            return
        if self.done.is_set() or self.gone.is_set():
            return
        self.ended = True
        self._queue.clear()
        self._queued = 0
        self._failure = RPCError(code, message)
        self._update()
        self._room.set()  # a sender waiting for room learns of the end

    async def settled(self) -> None:
        """Return once the reader took the end, or left."""
        done = asyncio.ensure_future(self.done.wait())
        gone = asyncio.ensure_future(self.gone.wait())
        try:
            await asyncio.wait({done, gone}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            done.cancel()
            gone.cancel()

    async def stop(self) -> None:
        self.gone.set()
        self._room.set()
        if self._watchdog is not None:
            self._watchdog.cancel()
            await asyncio.gather(self._watchdog, return_exceptions=True)
            self._watchdog = None
        for task in [self._serving, *self._answers]:
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        if self._subscription is not None:
            with contextlib.suppress(Exception):
                await self._subscription.unsubscribe()
            self._subscription = None

    def _push(self, frame: pb.WebSocketFrame) -> None:
        self._queue.append(frame)
        self._queued += len(frame.data)
        self._update()

    def _update(self) -> None:
        if self._queue or self._failure is not None:
            self._ready.set()
        else:
            self._ready.clear()
        if self._queued < self.queue_bytes or self.ended:
            self._room.set()
        else:
            self._room.clear()

    async def _wait_for_room(self) -> None:
        while not self._room.is_set() and not self.ended:
            room = asyncio.ensure_future(self._room.wait())
            gone = asyncio.ensure_future(self.gone.wait())
            try:
                await asyncio.wait({room, gone}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                room.cancel()
                gone.cancel()
            if self.gone.is_set():
                raise PeerGone()
        if self.gone.is_set():
            raise PeerGone()

    async def _watch(self) -> None:
        loop = asyncio.get_running_loop()
        while not self.gone.is_set():
            if self.done.is_set():
                await asyncio.sleep(LINGER_SECONDS)
                break
            if loop.time() - self._last_pull > self.idle_seconds:
                logger.info("Frame reader gone: no pull for %.0f s", self.idle_seconds)
                break
            await asyncio.sleep(min(1.0, self.idle_seconds / 4))
        self.gone.set()
        self._room.set()  # a waiting sender learns it at once
        if self._subscription is not None:
            with contextlib.suppress(Exception):
                await self._subscription.unsubscribe()
            self._subscription = None

    async def _on_pull(self, msg: Any) -> None:
        # One callback at a time per subscription: never wait here.
        self.touch()
        self.pulled = True
        try:
            pull = pb.FramePull.FromString(msg.data)
        except Exception:  # noqa: BLE001 - a malformed pull gets an error
            pull = None
        if pull is not None and pull.cancel:
            self.gone.set()  # needs no answer
            self._room.set()
            return None
        if not reply_allowed(msg.reply):
            return None  # answered on an inbox only
        if pull is None:
            return await self._answer(msg, _error("INVALID_ARGUMENT", "Bad pull"))
        if self._serving is not None and not self._serving.done() and self._answering:
            # It only answers: let it finish, and serve this one beside it.
            self._answers.add(self._serving)
            self._serving.add_done_callback(self._answers.discard)
            self._serving = None
        if self._serving is not None and not self._serving.done():
            if pull.sequence != self._serving_sequence:
                return await self._answer(
                    msg, _error("INVALID_ARGUMENT", "A pull is already waiting")
                )
            # The same pull again: the reader lost its wait (its connection
            # reconnected). This one takes its place.
            self._serving.cancel()
            await asyncio.gather(self._serving, return_exceptions=True)
        self._serving_sequence = pull.sequence
        self._answering = False
        self._serving = asyncio.create_task(self._serve(msg, pull))
        return None

    async def _serve(self, msg: Any, pull: pb.FramePull) -> None:
        last = self._last
        if last is not None and pull.sequence == last.sequence:
            return await self._answer_pull(msg, last)  # its reply was lost
        expected = 0 if last is None else last.sequence + 1
        if pull.sequence != expected or _final(last):
            return await self._answer_pull(
                msg, _error("INVALID_ARGUMENT", "Pull out of sequence")
            )
        if pull.hold and not self.ended:
            return await self._answer_pull(msg, pb.FrameBatch(sequence=pull.sequence))
        # A hold once the direction ended takes the frames (the close among
        # them): a reader with a full queue still learns of the end.
        if not self._ready.is_set():
            ready = asyncio.ensure_future(self._ready.wait())
            gone = asyncio.ensure_future(self.gone.wait())
            try:
                await asyncio.wait(
                    {ready, gone},
                    timeout=KEEPALIVE_SECONDS,
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                ready.cancel()
                gone.cancel()
        if self.gone.is_set():
            return None
        # From here to the answer nothing waits: a cancel cannot lose frames.
        batch = self._take(pull.sequence)
        if batch.frames or batch.HasField("error"):
            self._last = batch
            if _final(batch):
                self.done.set()
        await self._answer_pull(msg, batch)
        return None

    async def _answer_pull(self, msg: Any, batch: pb.FrameBatch) -> None:
        """The serving task's answer: from here it only answers, and the
        reader's next pull is in turn (a publish can wait for a flush)."""
        self._answering = True
        await self._answer(msg, batch)

    def _take(self, sequence: int) -> pb.FrameBatch:
        """The frames of the queue, up to one message's size; or the error."""
        batch = pb.FrameBatch(sequence=sequence)
        if self._failure is not None:
            batch.error.code = self._failure.code
            batch.error.message = self._failure.message
            return batch
        limit = self.part_bytes
        size = 0
        while self._queue:
            frame = self._queue[0]
            weight = frame.ByteSize() + 8
            if batch.frames and size + weight > limit:
                break
            self._queue.popleft()
            self._queued -= len(frame.data)
            batch.frames.append(frame)
            size += weight
        self._update()
        return batch

    async def _answer(self, msg: Any, batch: pb.FrameBatch) -> None:
        if msg.reply:
            try:
                # On the connection it holds now: one of the same identity
                # after a ``rebind``, when the pull came on the old one.
                await reply(msg, batch.SerializeToString(), client=self.nc)
            except Exception:
                # Kept as the last batch: the reader's retry gets it again.
                logger.debug("Could not answer a frame pull", exc_info=True)


def _error(code: str, message: str) -> pb.FrameBatch:
    batch = pb.FrameBatch()
    batch.error.code, batch.error.message = code, message
    return batch


class FrameReader:
    """Pulls the frames held at ``inbox`` ahead of its consumer, into a queue
    of ``queue_bytes`` at most, and joins their parts into messages.

    ``receive()`` returns the next ``Received``. The last one is ``closed``:
    the peer's close, or an end with ``error`` (code 1006 when the peer is
    gone, 1009 for a message above ``max_message_bytes``). ``stop()`` ends the
    pulls and tells the holder, unless it took the close already.
    """

    def __init__(
        self,
        nc: Any,
        inbox: str,
        *,
        max_message_bytes: int = MAX_MESSAGE_BYTES,
        queue_bytes: int = QUEUE_BYTES,
        timeout: float | None = None,
    ) -> None:
        self.nc, self.inbox = nc, inbox
        self.max_message_bytes = max_message_bytes
        self.queue_bytes = queue_bytes
        self.timeout = timeout or PULL_TIMEOUT_SECONDS
        self._messages: deque[Received] = deque()
        self._held = 0
        self._arrived = asyncio.Event()
        self._taken = asyncio.Event()
        # Set once the end is delivered (the peer's close, or an error end).
        self.ended = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._finished = False  # the holder took our cancel or sent its end
        # A hold brought frames: the holder's direction ended, take it all now.
        self._ending = False
        self._sequence = 0

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def receive(self) -> Received:
        self.start()
        while not self._messages:
            self._arrived.clear()
            await self._arrived.wait()
        message = self._messages[0]
        if not message.closed:
            self._messages.popleft()
            self._held -= len(message.data)
            self._taken.set()
        return message  # an end stays: every later call returns it too

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if not self._finished:
            self._finished = True
            await cancel_frames(self.nc, self.inbox)

    def _deliver(self, message: Received) -> None:
        self._messages.append(message)
        self._held += len(message.data)
        self._arrived.set()
        if message.closed:
            self.ended.set()

    async def _run(self) -> None:
        parts: list[bytes] = []
        size = 0
        cancelled = False
        try:
            while True:
                batch = await self._wait_for_room()
                if batch is None:
                    batch = await self._pull(pb.FramePull(sequence=self._sequence))
                if not batch.frames:
                    continue  # keepalive: nothing new yet
                self._sequence += 1
                for frame in batch.frames:
                    if frame.close:
                        self._finished = True
                        self._deliver(
                            Received(
                                closed=True,
                                code=frame.close_code or NO_STATUS,
                                reason=frame.close_reason,
                            )
                        )
                        return
                    size += len(frame.data)
                    if size > self.max_message_bytes:
                        self._deliver(
                            Received(
                                closed=True,
                                code=TOO_LARGE,
                                reason="Message too large",
                                error="TOO_LARGE",
                            )
                        )
                        return
                    parts.append(frame.data)
                    if not frame.more:
                        self._deliver(Received(b"".join(parts), text=frame.text))
                        parts, size = [], 0
        except RPCError as exc:
            if exc.code == "UNAVAILABLE":
                self._finished = True  # nobody to tell
            self._deliver(
                Received(closed=True, code=ABNORMAL, reason=str(exc), error=exc.code)
            )
        except asyncio.CancelledError:
            cancelled = True  # stop() tells the holder
            raise
        except Exception as exc:  # a bad batch ends the socket
            logger.warning("Frame reader failed", exc_info=True)
            self._deliver(
                Received(
                    closed=True, code=ABNORMAL, reason="Bad frames", error=str(exc)
                )
            )
        finally:
            if not self._finished and not cancelled:
                self._finished = True
                await cancel_frames(self.nc, self.inbox)

    async def _wait_for_room(self) -> pb.FrameBatch | None:
        """Wait while the consumer holds ``queue_bytes``; tell the holder that
        this reader is still there every KEEPALIVE_SECONDS. A hold answered
        with frames (the holder's direction ended) returns them: the end
        reaches the consumer whatever it holds."""
        while self._held >= self.queue_bytes:
            if not self._ending:
                self._taken.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._taken.wait(), KEEPALIVE_SECONDS)
                    continue
            batch = await self._pull(pb.FramePull(sequence=self._sequence, hold=True))
            if batch.frames:
                # The holder's direction ended: hold again at once until the
                # close comes, a batch at a time.
                self._ending = True
                return batch
        return None

    async def _pull(self, pull: pb.FramePull) -> pb.FrameBatch:
        """One answered pull: sent again after a timeout, after this side's
        connection reconnected, and while the holder's has no subscriber."""
        loop = asyncio.get_running_loop()
        payload = pull.SerializeToString()
        timeouts = 0
        unreachable_since: float | None = None
        while True:
            stats = getattr(self.nc, "stats", None) or {}
            reconnects = stats.get("reconnects", 0)
            request = asyncio.ensure_future(
                self.nc.request(self.inbox, payload, timeout=self.timeout)
            )
            try:
                while True:
                    finished, _ = await asyncio.wait({request}, timeout=0.25)
                    if finished:
                        break
                    stats = getattr(self.nc, "stats", None) or {}
                    if stats.get("reconnects", 0) != reconnects:
                        # Its reply may be lost: ask again now. A cancelled
                        # task is done only once it ran again: wait for it.
                        request.cancel()
                        await asyncio.gather(request, return_exceptions=True)
                        break
            except BaseException:
                request.cancel()
                await asyncio.gather(request, return_exceptions=True)
                raise
            if request.cancelled():
                continue  # else it was answered meanwhile: its answer counts
            try:
                msg = request.result()
            except (NATSTimeoutError, asyncio.TimeoutError):
                timeouts += 1
                if timeouts >= PULL_RETRIES:
                    raise RPCError(
                        "DEADLINE_EXCEEDED", "The peer stopped answering"
                    ) from None
                continue
            except (NoRespondersError, NATSError):
                # No subscriber (the holder reconnects), or this connection
                # cannot send now (it reconnects): ask again for a while.
                now = loop.time()
                unreachable_since = unreachable_since or now
                if now - unreachable_since >= NO_RESPONDERS_SECONDS:
                    raise RPCError("UNAVAILABLE", "The peer is gone") from None
                await asyncio.sleep(RETRY_DELAY_SECONDS)
                continue
            batch = pb.FrameBatch.FromString(msg.data)
            if batch.HasField("error") and batch.error.code:
                self._finished = True
                raise RPCError(batch.error.code, batch.error.message)
            if batch.sequence != pull.sequence:
                raise RPCError("INVALID_ARGUMENT", "Frame batch out of sequence")
            return batch


_cancels: set[asyncio.Task] = set()


async def cancel_frames(nc: Any, inbox: str) -> None:
    """Tell the holder of the frames at ``inbox`` that its reader left. The
    send runs in a task of its own: a reader leaves on cancellation, and the
    send must not be cancelled with it."""
    task = asyncio.ensure_future(_publish_cancel(nc, inbox))
    _cancels.add(task)
    task.add_done_callback(_cancels.discard)
    await asyncio.shield(task)


async def _publish_cancel(nc: Any, inbox: str) -> None:
    with contextlib.suppress(Exception):
        await nc.publish(inbox, pb.FramePull(cancel=True).SerializeToString())
        await nc.flush(timeout=1)
