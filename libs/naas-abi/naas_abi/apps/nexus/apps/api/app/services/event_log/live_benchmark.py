"""API cost of live Activity: one store tail per process (SSE) vs incremental polling per viewer.

Real EventService over SQLite with a prefilled log, events written at RATE per second while
measuring. CPU is process time (all threads), so it counts the store, serialization and the
HTTP stack (TestClient); the poll route skips authentication, which favours polling.

The tail: ``LiveEventsHub`` with N viewers (each filtering and writing its SSE frames), net of
the writer alone. Polling: the CPU of one incremental read (the events after a seq, as a poll
every 2 s or 5 s would return at RATE) times the polls N viewers make per minute.

Run (prints JSON)::

    python -m naas_abi.apps.nexus.apps.api.app.services.event_log.live_benchmark
"""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

from fastapi import Depends, FastAPI, Query
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
    require_superadmin,
)
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import EventSQLiteAdapter
from naas_abi_core.services.event.benchmark import BenchEvent
from naas_abi_core.services.event.EventService import EventService

PREFILL = 50_000
RATE = 5  # events stored per second while measuring
SECONDS = 20
VIEWERS = (1, 10, 50)


def event(i: int) -> BenchEvent:
    return BenchEvent(
        user_id=f"usr_{i % 40}",
        actor_user_id=f"usr_{i % 40}",
        method="GET",
        ip="10.0.0.1",
        session_id=f"s{i % 300}",
    )


def build():
    db = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False).name
    service = EventService(adapter=EventSQLiteAdapter(db), bus=None)
    for i in range(PREFILL):
        service.publish(event(i))
    engine = SimpleNamespace(
        services=SimpleNamespace(
            events=service,
            events_available=lambda: True,
            triple_store=SimpleNamespace(query=lambda q: []),
        )
    )
    import naas_abi

    naas_abi.ABIModule.get_instance = classmethod(lambda cls: SimpleNamespace(engine=engine))
    return service, engine


class Writer:
    def __init__(self, service):
        self.service = service
        self.stop = threading.Event()
        self.n = 0

    def run(self):
        while not self.stop.is_set():
            self.service.publish(event(self.n))
            self.n += 1
            self.stop.wait(1 / RATE)

    def __enter__(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()


def poll_cost(service, engine) -> dict[str, float]:
    """CPU ms of one poll: today's full read, and incremental reads returning k events."""
    app = FastAPI()
    app.include_router(admin.router, prefix="/api/admin")

    @app.get("/bench/after")
    async def after(after_seq: int = Query(...), limit: int = 100, _=Depends(require_superadmin)):
        out = admin._serialized(service.query(since_seq=after_seq, limit=limit))
        await admin._attach_identities(engine, out)
        return out

    user = SimpleNamespace(id="u", is_superadmin=True)
    app.dependency_overrides[require_superadmin] = lambda: user
    client = TestClient(app)
    top = service.max_seq()

    def measure(url: str, runs: int = 60) -> float:
        client.get(url)  # warm
        samples = []
        for _ in range(runs):
            start = time.process_time()
            assert client.get(url).status_code == 200
            samples.append((time.process_time() - start) * 1000)
        return statistics.median(samples)

    return {
        "full_recent_100": measure("/api/admin/events/recent?limit=100"),
        "incremental_0": measure(f"/bench/after?after_seq={top}"),
        "incremental_10": measure(f"/bench/after?after_seq={top - 10}"),
        "incremental_25": measure(f"/bench/after?after_seq={top - 25}"),
    }


async def tail_run(service, engine, viewers: int) -> dict[str, float]:
    """CPU ms per minute of the tail with ``viewers`` streams, net of the writer alone."""
    hub = admin._build_live_hub(engine)
    stop = asyncio.Event()
    sent = 0

    async def viewer_task():
        nonlocal sent
        async with hub.subscribe({"actor_user_id": {"exists": True}}, "") as viewer:
            while not stop.is_set():
                try:
                    first = await asyncio.wait_for(viewer.get(), timeout=0.5)
                except TimeoutError:
                    continue
                batch = [first, *viewer.drain(99)]
                admin._sse({"type": "events", "events": batch, "dropped": viewer.dropped})
                sent += len(batch)

    tasks = [asyncio.create_task(viewer_task()) for _ in range(viewers)]
    await asyncio.sleep(0.2)
    start = time.process_time()
    reads = hub.reads
    await asyncio.sleep(SECONDS)
    cpu = time.process_time() - start
    reads = hub.reads - reads
    stop.set()
    await asyncio.gather(*tasks)
    return {
        "cpu_ms_per_min": cpu * 1000 * 60 / SECONDS,
        "reads_per_min": reads * 60 / SECONDS,
        "events_sent": sent,
    }


async def idle(seconds: float) -> float:
    start = time.process_time()
    await asyncio.sleep(seconds)
    return (time.process_time() - start) * 1000 * 60 / seconds


def main() -> None:
    t0 = time.time()
    service, engine = build()
    print(f"prefilled {PREFILL} events in {time.time() - t0:.0f} s", file=sys.stderr)
    poll = poll_cost(service, engine)
    with Writer(service):
        baseline = asyncio.run(idle(SECONDS))
        tails = {n: asyncio.run(tail_run(service, engine, n)) for n in VIEWERS}
    result = {
        "prefill": PREFILL,
        "rate_per_s": RATE,
        "poll_cpu_ms_per_request": poll,
        "writer_only_cpu_ms_per_min": baseline,
        "tail": {
            n: {**t, "net_cpu_ms_per_min": t["cpu_ms_per_min"] - baseline} for n, t in tails.items()
        },
        "polling_cpu_ms_per_min": {
            n: {
                "every_2s": n * 30 * poll["incremental_10"],
                "every_5s": n * 12 * poll["incremental_25"],
                "today_full_every_5s": n * 12 * poll["full_recent_100"],
            }
            for n in VIEWERS
        },
        "polling_reads_per_min": {n: {"every_2s": n * 30, "every_5s": n * 12} for n in VIEWERS},
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
