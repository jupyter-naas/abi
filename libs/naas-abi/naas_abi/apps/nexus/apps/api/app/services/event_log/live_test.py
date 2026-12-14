"""The live hub: one tail while someone watches, each viewer its own filter."""

from __future__ import annotations

import asyncio

from naas_abi.apps.nexus.apps.api.app.services.event_log.live import LiveEventsHub, keeps

KV = "http://ontology.naas.ai/abi/keyvalue/KeyValueSet"
BUS = "http://ontology.naas.ai/abi/bus/BusError"


class Log:
    """A store the tail reads: events by seq, and the reads it was asked."""

    def __init__(self, stored: int = 0) -> None:
        self.events: list[dict] = []
        self.reads: list[tuple[int, int]] = []
        self.fail = False
        for _ in range(stored):
            self.add()

    def add(self, event_type: str = KV, **fields) -> None:
        seq = len(self.events) + 1
        self.events.append({"_uri": f"urn:e{seq}", "_class_uri": event_type, "_seq": seq, **fields})

    def read_after(self, seq: int, limit: int) -> list[dict]:
        self.reads.append((seq, limit))
        if self.fail:
            raise RuntimeError("store down")
        return [e for e in self.events if e["_seq"] > seq][:limit]

    def max_seq(self) -> int:
        return len(self.events)


async def settle(hub: LiveEventsHub, rounds: int = 5) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0.01)


def hub_of(log: Log, **kwargs) -> LiveEventsHub:
    return LiveEventsHub(log.read_after, log.max_seq, interval=0.005, **kwargs)


def test_the_tail_runs_only_while_someone_watches_and_from_now_on():
    async def run() -> None:
        log = Log(stored=3)
        hub = hub_of(log)
        await settle(hub)
        assert log.reads == [] and not hub.running

        async with hub.subscribe() as viewer:
            assert hub.running and viewer.start_seq == 3
            log.add()
            first = await asyncio.wait_for(viewer.get(), 1)
            assert first["_seq"] == 4  # not the three stored before
        assert not hub.running
        reads = len(log.reads)
        await settle(hub)
        assert len(log.reads) == reads  # stopped with the last viewer

    asyncio.run(run())


def test_one_read_serves_every_viewer_each_with_its_filter():
    async def run() -> None:
        log = Log()
        hub = hub_of(log)
        actor_a = {"actor_user_id": "usr_a"}
        async with hub.subscribe() as everything, hub.subscribe(actor_a) as mine:
            async with hub.subscribe({"$type": {"prefix": BUS[:-8]}}, "boom") as errors:
                log.add(actor_user_id="usr_a")
                log.add(BUS, actor_user_id="usr_b", message="Boom")
                log.add(actor_user_id="usr_b")
                await settle(hub)
                assert [e["_seq"] for e in everything.drain(10)] == [1, 2, 3]
                assert [e["_seq"] for e in mine.drain(10)] == [1]
                assert [e["_seq"] for e in errors.drain(10)] == [2]
        # Three viewers, one tail: each tick is one read, whatever the number of viewers.
        assert hub.reads == len(log.reads)

    asyncio.run(run())


def test_a_full_page_is_followed_at_once_and_a_failed_read_is_retried():
    async def run() -> None:
        log = Log()
        hub = LiveEventsHub(log.read_after, log.max_seq, interval=0.005, batch=2)
        async with hub.subscribe() as viewer:
            for _ in range(5):
                log.add()
            await settle(hub)
            assert [e["_seq"] for e in viewer.drain(10)] == [1, 2, 3, 4, 5]
            log.fail = True
            await settle(hub)
            log.fail = False
            log.add()
            assert (await asyncio.wait_for(viewer.get(), 1))["_seq"] == 6
            assert hub.reads >= 4 and hub.events_read == 6

    asyncio.run(run())


def test_a_slow_viewer_loses_its_oldest_events():
    async def run() -> None:
        log = Log()
        hub = hub_of(log, max_queue=2)
        async with hub.subscribe() as viewer:
            for _ in range(5):
                log.add()
            await settle(hub)
            assert [e["_seq"] for e in viewer.drain(10)] == [4, 5]
            assert viewer.dropped == 3

    asyncio.run(run())


def test_the_search_reads_the_events_own_fields_case_blind():
    event = {
        "_uri": "urn:e1",
        "_class_uri": KV,
        "_seq": 1,
        "_identity": {"x": "hidden"},
        "key": "Alpha",
    }
    assert keeps(event, None, "alpha")
    assert not keeps(event, None, "hidden")
    assert keeps(event, {"$type": KV}, "")
    assert not keeps(event, {"key": "beta"}, "")
