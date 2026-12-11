"""The live requests hub (#1916): one tail while someone watches, by time, each request once."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from naas_abi.apps.nexus.apps.api.app.services.activity_log.live_requests import (
    LiveRequestsHub,
)

T0 = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)


class Log:
    """The request log the tail reads (``requests_since`` rows), and the reads it was asked."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.reads: list[datetime] = []
        self.fail = False
        self.seq: dict[str, int] = {}

    def add(self, actor: str, seconds: float, path: str = "/api/things") -> None:
        self.seq[actor] = self.seq.get(actor, 0) + 1
        self.rows.append(
            {
                "id": f"{actor}/{self.seq[actor]}",
                "actor": actor,
                "seq": self.seq[actor],
                "at": (T0 + timedelta(seconds=seconds)).isoformat(),
                "method": "GET",
                "path": path,
                "status": 200,
                "correlation_id": None,
                "trace_id": None,
            }
        )

    def read_since(self, since: datetime, limit: int) -> list[dict]:
        self.reads.append(since)
        if self.fail:
            raise RuntimeError("log down")
        rows = [r for r in self.rows if datetime.fromisoformat(r["at"]) >= since]
        return sorted(rows, key=lambda r: (r["at"], r["actor"], r["seq"]))[:limit]


async def settle(rounds: int = 5) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0.01)


def hub_of(log: Log, **kwargs) -> LiveRequestsHub:
    return LiveRequestsHub(log.read_since, now=lambda: T0, interval=0.005, **kwargs)


def test_the_tail_runs_only_while_someone_watches_and_from_now_on():
    async def run() -> None:
        log = Log()
        log.add("usr_a", -5)  # before the page opened: it read it
        hub = hub_of(log)
        await settle()
        assert log.reads == [] and not hub.running

        async with hub.subscribe() as viewer:
            assert hub.running and viewer.start == T0
            log.add("usr_a", 1)
            first = await asyncio.wait_for(viewer.get(), 1)
            assert first["id"] == "usr_a/2"
        assert not hub.running
        reads = len(log.reads)
        await settle()
        assert len(log.reads) == reads

    asyncio.run(run())


def test_each_request_is_sent_once_and_a_slow_one_recorded_late_still_arrives():
    async def run() -> None:
        log = Log()
        hub = hub_of(log)
        async with hub.subscribe() as viewer:
            log.add("usr_a", 10)
            await settle()
            assert [r["id"] for r in viewer.drain(10)] == ["usr_a/1"]
            # A request that arrived before the newest one seen, recorded once answered.
            log.add("svc", 4)
            await settle()
            assert [r["id"] for r in viewer.drain(10)] == ["svc/1"]
            await settle()
            assert viewer.drain(10) == []  # read again in the lookback, never sent twice
        # Every read went back to the start: within the lookback of the newest request seen.
        assert set(log.reads) == {T0}

    asyncio.run(run())


def test_one_read_serves_every_viewer_each_with_its_actor_and_search():
    async def run() -> None:
        log = Log()
        hub = hub_of(log)
        async with hub.subscribe() as everything, hub.subscribe("usr_a") as mine:
            async with hub.subscribe("", "files") as files:
                log.add("usr_a", 1)
                log.add("svc", 2, path="/api/files")
                await settle()
                assert [r["id"] for r in everything.drain(10)] == ["usr_a/1", "svc/1"]
                assert [r["id"] for r in mine.drain(10)] == ["usr_a/1"]
                assert [r["id"] for r in files.drain(10)] == ["svc/1"]

    asyncio.run(run())


def test_a_full_page_is_followed_at_once_and_a_failed_read_is_tried_again():
    async def run() -> None:
        log = Log()
        hub = hub_of(log, batch=2)
        async with hub.subscribe() as viewer:
            log.fail = True
            await settle()
            log.fail = False
            for n in range(5):
                log.add("usr_a", 1 + n)
            await settle()
            assert len(viewer.drain(10)) == 5

    asyncio.run(run())


def test_a_slow_viewer_loses_its_oldest_requests():
    async def run() -> None:
        log = Log()
        hub = hub_of(log, max_queue=2)
        async with hub.subscribe() as viewer:
            for n in range(4):
                log.add("usr_a", 1 + n)
            await settle()
            assert [r["seq"] for r in viewer.drain(10)] == [3, 4]
            assert viewer.dropped == 2

    asyncio.run(run())


def test_the_lookback_forgets_what_it_sent_once_out_of_reach():
    async def run() -> None:
        log = Log()
        hub = hub_of(log, lookback=timedelta(seconds=5))
        async with hub.subscribe() as viewer:
            log.add("usr_a", 1)
            await settle()
            log.add("usr_a", 100)
            await settle()
            assert [r["seq"] for r in viewer.drain(10)] == [1, 2]
            assert set(hub._sent) == {"usr_a/2"}

    asyncio.run(run())
