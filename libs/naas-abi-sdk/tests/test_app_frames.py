"""WebSocket frames pulled in batches over a real nats-server (app_frames).

One side holds a direction's frames (FrameSource), the other pulls them
(FrameReader), as Nexus and a module's app host do.
"""

import asyncio
import shutil
import socket
import subprocess
import time

import pytest
from naas_abi_proto.app.v1 import app_pb2 as pb

from naas_abi_sdk import app_frames
from naas_abi_sdk.app_frames import FrameReader, FrameSource, PeerGone, sendable_code
from naas_abi_sdk.transport import Transport

pytestmark = pytest.mark.skipif(
    shutil.which("nats-server") is None, reason="nats-server not installed"
)


def _start(tmp_path, *lines):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    command = ["nats-server", "-a", "127.0.0.1", "-p", str(port)]
    if lines:
        config = tmp_path / "nats.conf"
        config.write_text("\n".join(lines) + "\n")
        command += ["-c", str(config)]
    process = subprocess.Popen(
        command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    return process, f"nats://127.0.0.1:{port}"


@pytest.fixture
def broker(tmp_path):
    process, url = _start(tmp_path)
    yield url
    process.terminate()
    process.wait(timeout=5)


@pytest.fixture
def small_broker(tmp_path):
    """Messages of 64 KiB: a message of 200 KiB goes in parts."""
    process, url = _start(tmp_path, "max_payload: 65536")
    yield url
    process.terminate()
    process.wait(timeout=5)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(app_frames, "KEEPALIVE_SECONDS", 0.3)
    monkeypatch.setattr(app_frames, "LINGER_SECONDS", 0.5)
    monkeypatch.setattr(app_frames, "NO_RESPONDERS_SECONDS", 0.5)
    monkeypatch.setattr(app_frames, "PULL_TIMEOUT_SECONDS", 0.8)


async def _pair(url, **source):
    """A holder's connection and a reader's connection, and a started source."""
    holder, reader = Transport(url, "holder"), Transport(url, "reader")
    source = FrameSource(await holder.connect(), **source)
    await source.start()
    return holder, reader, source


async def _pull(nc, inbox, sequence, **fields):
    reply = await nc.request(
        inbox, pb.FramePull(sequence=sequence, **fields).SerializeToString(), timeout=3
    )
    return pb.FrameBatch.FromString(reply.data)


def test_a_pull_takes_every_queued_frame_in_one_batch(broker):
    async def scenario():
        holder, reader, source = await _pair(broker)
        try:
            for text in ("a", "b", "c"):
                await source.send(text.encode(), text=True)
            await source.send(b"\x00\x01")
            batch = await _pull(await reader.connect(), source.inbox, 0)
            assert [(f.text, f.data) for f in batch.frames] == [
                (True, b"a"),
                (True, b"b"),
                (True, b"c"),
                (False, b"\x00\x01"),
            ]
            assert batch.sequence == 0
        finally:
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_a_lost_reply_gets_the_same_batch_again(broker):
    async def scenario():
        holder, reader, source = await _pair(broker)
        nc = await reader.connect()
        try:
            await source.send(b"once")
            first = await _pull(nc, source.inbox, 0)
            await source.send(b"next")
            again = await _pull(nc, source.inbox, 0)  # the first reply was "lost"
            assert first == again and [f.data for f in again.frames] == [b"once"]
            after = await _pull(nc, source.inbox, 1)
            assert [f.data for f in after.frames] == [b"next"]
            skipped = await _pull(nc, source.inbox, 5)
            assert skipped.error.code == "INVALID_ARGUMENT"
        finally:
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_a_source_moves_to_another_connection_in_two_phases(broker):
    async def scenario():
        holder, reader, source = await _pair(
            broker, inbox="test.frames.move", queue="holders"
        )
        other = Transport(broker, "other")
        nc = await reader.connect()

        async def pulled(sequence):
            batch = await _pull(nc, source.inbox, sequence)
            return [f.data for f in batch.frames]

        try:
            old_connection = source.nc
            await source.send(b"a")
            assert await pulled(0) == [b"a"]
            # A move that fails after its first phase: the source stays.
            new_connection = await other.connect()
            subscription = await source.subscribe_on(new_connection)
            await new_connection.flush()
            await subscription.unsubscribe()
            assert source.nc is old_connection
            await source.send(b"b")
            assert await pulled(1) == [b"b"]
            # A move that completes: the old connection may go.
            subscription = await source.subscribe_on(new_connection)
            await new_connection.flush()
            left = source.switch(new_connection, subscription)
            assert source.nc is new_connection and left is not subscription
            await left.unsubscribe()
            await holder.close()
            await source.send(b"c")
            assert await pulled(2) == [b"c"]
            # A released source takes no subscription.
            await source.stop()
            assert await source.subscribe_on(new_connection) is None
        finally:
            await source.stop()
            await holder.close()
            await other.close()
            await reader.close()

    asyncio.run(scenario())


def test_an_idle_pull_is_answered_empty_after_the_keepalive(broker):
    async def scenario():
        holder, reader, source = await _pair(broker)
        try:
            started = time.monotonic()
            batch = await _pull(await reader.connect(), source.inbox, 0)
            waited = time.monotonic() - started
            assert (batch.sequence, list(batch.frames), batch.error.code) == (0, [], "")
            assert 0.2 < waited < 2
        finally:
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_messages_and_the_close_reach_the_reader(broker):
    async def scenario():
        holder, reader, source = await _pair(broker)
        frames = FrameReader(await reader.connect(), source.inbox)
        try:
            await source.send("héllo".encode(), text=True)
            await source.send(b"\xff\x00")
            await source.send(b"")
            source.send_close(4001, "bye")
            got = [await frames.receive() for _ in range(4)]
            assert [(m.text, m.data) for m in got[:3]] == [
                (True, "héllo".encode()),
                (False, b"\xff\x00"),
                (False, b""),
            ]
            assert (got[3].closed, got[3].code, got[3].reason) == (True, 4001, "bye")
            assert (await frames.receive()).closed  # the end stays
            await asyncio.wait_for(source.done.wait(), 2)
            with pytest.raises(PeerGone):
                await source.send(b"after the close")
        finally:
            await frames.stop()
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_a_large_message_goes_in_parts_and_comes_back_whole(small_broker):
    async def scenario():
        holder, reader, source = await _pair(small_broker)
        nc = await reader.connect()
        try:
            message = bytes(range(256)) * 800  # 200 KiB
            sending = asyncio.create_task(source.send(message))
            batch = await _pull(nc, source.inbox, 0)
            assert batch.frames[0].more and len(batch.frames[0].data) < 64 * 1024
            frames = FrameReader(nc, source.inbox)
            frames._sequence = 1  # the batch above is taken
            rest = await frames.receive()
            await sending
            assert batch.frames[0].data + rest.data == message
            await frames.stop()
        finally:
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_a_message_above_the_readers_limit_ends_with_1009(small_broker):
    async def scenario():
        holder, reader, source = await _pair(small_broker)
        frames = FrameReader(
            await reader.connect(), source.inbox, max_message_bytes=100 * 1024
        )
        try:
            await source.send(b"small")
            sending = asyncio.create_task(source.send(b"x" * (200 * 1024)))
            assert (await frames.receive()).data == b"small"
            end = await frames.receive()
            assert (end.closed, end.code, end.error) == (True, 1009, "TOO_LARGE")
            # The reader left: the holder hears of it, and its sender stops.
            await asyncio.wait_for(source.gone.wait(), 2)
            await asyncio.gather(sending, return_exceptions=True)
        finally:
            await frames.stop()
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_a_full_queue_stops_the_sender_until_the_reader_takes_frames(broker):
    async def scenario():
        holder, reader, source = await _pair(broker, queue_bytes=1000)
        try:
            await source.send(b"a" * 1000)  # fills the holder's queue
            blocked = asyncio.create_task(source.send(b"b" * 10))
            await asyncio.sleep(0.3)
            assert not blocked.done()
            await _pull(await reader.connect(), source.inbox, 0)
            await asyncio.wait_for(blocked, 2)
        finally:
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_a_reader_that_takes_nothing_stops_the_sender_and_stays_alive(broker):
    """The consumer does not read: the reader's queue fills, then the
    holder's, then the sender waits. The reader's holds keep the holder from
    taking it for gone."""

    async def scenario():
        holder, reader, source = await _pair(broker, queue_bytes=1000, idle_seconds=1.0)
        frames = FrameReader(await reader.connect(), source.inbox, queue_bytes=1000)
        frames.start()
        try:
            sent = 0

            async def sender():
                nonlocal sent
                while True:
                    await source.send(b"x" * 500)
                    sent += 1

            sending = asyncio.create_task(sender())
            await asyncio.sleep(2.5)  # past the holder's idle time
            assert not source.gone.is_set()
            assert not sending.done() and sent <= 6  # stopped by both queues
            stopped_at = sent
            for _ in range(10):
                assert (await frames.receive()).data == b"x" * 500
            await asyncio.sleep(0.3)
            assert sent > stopped_at
            sending.cancel()
            await asyncio.gather(sending, return_exceptions=True)
        finally:
            await frames.stop()
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_a_holder_with_no_pull_takes_its_reader_for_gone(broker):
    async def scenario():
        holder, reader, source = await _pair(broker, queue_bytes=10, idle_seconds=0.5)
        try:
            await source.send(b"x" * 10)
            with pytest.raises(PeerGone):
                await asyncio.wait_for(source.send(b"y"), 3)
            assert source.gone.is_set()
        finally:
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_a_reader_whose_holder_left_ends_with_1006(broker):
    async def scenario():
        holder, reader, source = await _pair(broker)
        frames = FrameReader(await reader.connect(), source.inbox)
        try:
            await source.send(b"first")
            assert (await frames.receive()).data == b"first"
            await source.stop()  # the holder's process is gone
            end = await asyncio.wait_for(frames.receive(), 5)
            assert (end.closed, end.code, end.error) == (True, 1006, "UNAVAILABLE")
        finally:
            await frames.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_a_reader_that_stops_tells_the_holder(broker):
    async def scenario():
        holder, reader, source = await _pair(broker)
        frames = FrameReader(await reader.connect(), source.inbox)
        frames.start()
        try:
            await asyncio.sleep(0.1)  # a pull waits at the holder
            await frames.stop()
            await asyncio.wait_for(source.gone.wait(), 2)
        finally:
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_an_abort_drops_the_queue_and_ends_with_an_error(broker):
    async def scenario():
        holder, reader, source = await _pair(broker)
        frames = FrameReader(await reader.connect(), source.inbox)
        try:
            await source.send(b"never read")
            source.abort("MODULE_UNAVAILABLE", "stopping")
            end = await frames.receive()
            assert (end.closed, end.code, end.error) == (
                True,
                1006,
                "MODULE_UNAVAILABLE",
            )
        finally:
            await frames.stop()
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_the_same_pull_again_takes_the_place_of_the_waiting_one(broker):
    """A reader whose connection reconnected sends its waiting pull again: the
    holder answers the new one, and no frame is lost."""

    async def scenario():
        holder, reader, source = await _pair(broker)
        nc = await reader.connect()
        try:
            payload = pb.FramePull(sequence=0).SerializeToString()
            lost = asyncio.create_task(nc.request(source.inbox, payload, timeout=1))
            await asyncio.sleep(0.1)
            again = asyncio.create_task(nc.request(source.inbox, payload, timeout=3))
            await asyncio.sleep(0.1)
            await source.send(b"kept")
            batch = pb.FrameBatch.FromString((await again).data)
            assert [f.data for f in batch.frames] == [b"kept"]
            assert isinstance(
                (await asyncio.gather(lost, return_exceptions=True))[0], Exception
            )
        finally:
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_a_reader_asks_again_at_once_after_its_connection_reconnects(broker):
    async def scenario():
        holder, reader, source = await _pair(broker)
        nc = await reader.connect()
        frames = FrameReader(nc, source.inbox)
        try:
            await source.send(b"before")
            assert (await frames.receive()).data == b"before"
            # The engine ends the reader's connection (an IAM change).
            await nc._process_op_err(ConnectionResetError("kicked"))
            for _ in range(100):
                if nc.stats["reconnects"] and nc.is_connected:
                    break
                await asyncio.sleep(0.05)
            await source.send(b"after")
            started = time.monotonic()
            assert (await asyncio.wait_for(frames.receive(), 5)).data == b"after"
            assert time.monotonic() - started < 2  # not after a pull timeout
        finally:
            await frames.stop()
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("code", "sent"),
    [(1000, 1000), (1005, 1000), (0, 1000), (1006, 1011), (1015, 1011), (4000, 4000)],
)
def test_only_sendable_close_codes_cross(code, sent):
    assert sendable_code(code) == sent


def test_a_pull_cut_by_a_reconnect_is_sent_again_and_its_answer_read():
    """No broker: the first request's reply is lost in a reconnect. The
    reader sends the pull again at once, and reads the second answer."""

    class Connection:
        def __init__(self):
            self.stats = {"reconnects": 0}
            self.sent = 0

        async def request(self, subject, payload, timeout):
            self.sent += 1
            if self.sent == 1:
                self.stats["reconnects"] += 1
                await asyncio.sleep(3600)  # its reply never comes
            batch = pb.FrameBatch(sequence=0, frames=[pb.WebSocketFrame(data=b"x")])
            return type("Msg", (), {"data": batch.SerializeToString()})()

    async def scenario():
        nc = Connection()
        reader = FrameReader(nc, "_INBOX.x")
        started = time.monotonic()
        batch = await reader._pull(pb.FramePull(sequence=0))
        assert [f.data for f in batch.frames] == [b"x"] and nc.sent == 2
        assert time.monotonic() - started < 2

    asyncio.run(scenario())


# -- ends and races ----------------------------------------------------------------


class _Connection:
    """No broker: what a FrameSource needs of a connection to hold frames."""

    max_payload = 32 * 1024  # parts of 16 KiB

    def new_inbox(self):
        return "_INBOX.test"


def _pull_msg(sequence, **fields):
    return type(
        "Msg",
        (),
        {
            "data": pb.FramePull(sequence=sequence, **fields).SerializeToString(),
            "reply": f"_INBOX.reader.{sequence}",
        },
    )()


def test_the_next_pull_is_served_while_the_last_answer_is_still_sent(monkeypatch):
    """A publish can wait for a flush: the reader got batch 0 and asks for 1
    before the holder's task for 0 is done. It is in turn, not refused."""
    answers: list[pb.FrameBatch] = []
    flushed = asyncio.Event()

    async def slow_reply(msg, data, client=None):
        answers.append(pb.FrameBatch.FromString(data))
        if len(answers) == 1:
            await flushed.wait()  # the first publish waits for a flush

    monkeypatch.setattr(app_frames, "reply", slow_reply)

    async def scenario():
        source = FrameSource(_Connection())
        await source.send(b"first")
        await source._on_pull(_pull_msg(0))
        await asyncio.sleep(0.05)
        assert [f.data for f in answers[0].frames] == [b"first"]
        await source.send(b"second")
        await source._on_pull(_pull_msg(1))
        await asyncio.sleep(0.05)
        assert answers[1].error.code == ""
        assert [f.data for f in answers[1].frames] == [b"second"]
        flushed.set()
        await source.stop()

    asyncio.run(scenario())


@pytest.mark.parametrize("end", ["close", "abort"])
def test_a_close_or_an_abort_releases_a_sender_that_waits_for_room(end):
    async def scenario():
        source = FrameSource(_Connection(), queue_bytes=10)
        await source.send(b"x" * 10)  # the queue is full
        blocked = asyncio.create_task(source.send(b"y"))
        await asyncio.sleep(0.05)
        assert not blocked.done()
        if end == "close":
            source.send_close(1012, "restarting")
        else:
            source.abort("MODULE_UNAVAILABLE", "stopping")
        with pytest.raises(PeerGone):
            await asyncio.wait_for(blocked, 1)
        await source.stop()

    asyncio.run(scenario())


def test_a_send_cancelled_after_a_part_ends_the_direction_and_drops_the_part():
    async def scenario():
        source = FrameSource(_Connection(), queue_bytes=16 * 1024)
        await source.send(b"whole")
        sending = asyncio.create_task(source.send(b"p" * (40 * 1024)))
        await asyncio.sleep(0.05)  # one part queued, the next waits for room
        sending.cancel()
        await asyncio.gather(sending, return_exceptions=True)
        assert source.ended
        frames, sequence = [], 0
        while source._queue:
            frames += list(source._take(sequence).frames)
            sequence += 1
        assert frames[0].data == b"whole"
        assert frames[1].more and frames[-1].close
        assert (frames[-1].close_code, frames[-1].close_reason) == (
            1011,
            "A message was cut off",
        )
        await source.stop()

    asyncio.run(scenario())


def test_a_reader_whose_queue_is_full_still_gets_the_close(broker):
    """The consumer reads nothing; the holder ends its direction. The
    reader's next hold takes the close: the end comes after what is queued."""

    async def scenario():
        holder, reader, source = await _pair(broker)
        frames = FrameReader(await reader.connect(), source.inbox, queue_bytes=1000)
        frames.start()
        try:
            for n in range(3):
                await source.send(bytes([n]) * 600)
            await asyncio.sleep(0.5)  # the reader is full after two messages
            source.send_close(1001, "tab closed")
            await asyncio.wait_for(frames.ended.wait(), 3)
            got = [await frames.receive() for _ in range(4)]
            assert [len(m.data) for m in got[:3]] == [600, 600, 600]
            assert (got[3].closed, got[3].code) == (True, 1001)
        finally:
            await frames.stop()
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_a_lost_reply_sent_again_does_not_block_the_next_pull(monkeypatch):
    """The reader asks for batch 0 again (its reply was lost in a reconnect);
    the holder sends it again, and that publish waits for a flush. The
    reader's next pull is in turn, not refused."""
    answers: list[pb.FrameBatch] = []
    flushed = asyncio.Event()

    async def slow_reply(msg, data, client=None):
        answers.append(pb.FrameBatch.FromString(data))
        if len(answers) == 2:
            await flushed.wait()  # the second answer (batch 0 again) waits

    monkeypatch.setattr(app_frames, "reply", slow_reply)

    async def scenario():
        source = FrameSource(_Connection())
        await source.send(b"first")
        await source._on_pull(_pull_msg(0))
        await asyncio.sleep(0.05)
        await source._on_pull(_pull_msg(0))  # the same pull again
        await asyncio.sleep(0.05)
        assert [f.data for f in answers[1].frames] == [b"first"]
        await source.send(b"second")
        await source._on_pull(_pull_msg(1))
        await asyncio.sleep(0.05)
        assert answers[2].error.code == ""
        assert [f.data for f in answers[2].frames] == [b"second"]
        flushed.set()
        await source.stop()

    asyncio.run(scenario())


def test_a_full_reader_takes_a_large_queue_and_its_close_well_within_15_s(
    broker, monkeypatch
):
    """Messages of 300 KiB, the real keepalive (5 s): the reader is full,
    the holder holds 900 KiB more, then the close. The reader holds once,
    then takes the rest and the close at once, not one batch per keepalive."""
    monkeypatch.setattr(app_frames, "KEEPALIVE_SECONDS", 5.0)
    monkeypatch.setattr(app_frames, "PULL_TIMEOUT_SECONDS", 10.0)
    size = 300 * 1024

    async def scenario():
        holder, reader, source = await _pair(broker)
        frames = FrameReader(await reader.connect(), source.inbox, queue_bytes=size)
        frames.start()
        try:
            for n in range(4):  # one in the reader, 900 KiB at the holder
                await source.send(bytes([n]) * size)
            await asyncio.sleep(0.5)
            started = time.monotonic()
            source.send_close(1000, "done")
            await asyncio.wait_for(frames.ended.wait(), 15)
            assert time.monotonic() - started < 7  # one keepalive, then at once
            got = [await frames.receive() for _ in range(5)]
            assert [len(m.data) for m in got[:4]] == [size] * 4
            assert (got[4].closed, got[4].code) == (True, 1000)
        finally:
            await frames.stop()
            await source.stop()
            await holder.close()
            await reader.close()

    asyncio.run(scenario())


def test_an_explicit_idle_time_is_kept_and_none_is_the_default():
    async def scenario():
        assert FrameSource(_Connection(), idle_seconds=0).idle_seconds == 0
        assert FrameSource(_Connection()).idle_seconds == app_frames.IDLE_SECONDS

    asyncio.run(scenario())
