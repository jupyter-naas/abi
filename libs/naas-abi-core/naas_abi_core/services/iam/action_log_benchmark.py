"""What IAM's action log adds to an enforced call, in process (#1865).

    python -m naas_abi_core.services.iam.action_log_benchmark [calls]

One call is one boundary (``action_scope``, as a request or a NATS dispatch)
around one ``require``, on a bootstrapped IAM on the memory store, with the
effective policy cached as in serving. Two costs are measured:

- on the call: each case with the log off (not configured), then on (the
  default policy) with the flusher held back, so the call notes, settles and
  queues its record and nothing else runs: what a request's latency sees;
- off the call: what the flusher then spends per record, building the event
  and serializing it as ``append_many`` sends it: CPU of the same process,
  in batches, not on any request (storing it is the event log's, elsewhere).
"""

from __future__ import annotations

import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass

from naas_abi_core.engine.call_context import CallContext, use_call_context
from naas_abi_core.services.event.EventService import _serialized
from naas_abi_core.services.iam import action_log
from naas_abi_core.services.iam.action_log import ActionLogPolicy
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import (
    NEXUS,
    TRIPLE_STORE,
    IAMHarness,
    graph,
    statement,
)

ROUNDS = 5


@dataclass(frozen=True)
class Result:
    case: str
    off_us: float
    on_us: float

    @property
    def overhead_us(self) -> float:
        return self.on_us - self.off_us

    @property
    def overhead_pct(self) -> float:
        return 100.0 * self.overhead_us / self.off_us


def _world() -> tuple[IAMService, CallContext]:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(TRIPLE_STORE)
    iam._register_catalog(NEXUS)
    h = IAMHarness(iam)
    h.register()
    bob = h.user("bob")
    h.grant(
        bob.id,
        statement("Allow", ["triple_store:Query", "triple_store:Insert"], ["*"]),
        statement("Deny", ["triple_store:DropGraph"], ["*"]),
    )
    return iam, h.context(bob)


def _per_call_us(call: Callable[[], None], calls: int) -> float:
    """The median over ``ROUNDS`` of the mean time of one call, in µs."""
    for _ in range(min(calls, 1_000)):  # warm the caches
        call()
    rounds = []
    for _ in range(ROUNDS):
        started = time.perf_counter()
        for _ in range(calls):
            call()
        rounds.append((time.perf_counter() - started) / calls * 1e6)
    return statistics.median(rounds)


def run(calls: int = 20_000) -> list[Result]:
    iam, context = _world()
    target = graph("sales")

    def boundary(action: str) -> Callable[[], None]:
        def call() -> None:
            with action_log.action_scope():
                iam.require(action, target)

        return call

    def refused() -> None:
        with action_log.action_scope():
            try:
                iam.require("triple_store:DropGraph", target)
            except PermissionDeniedError:
                pass

    cases = {
        "allowed read (not recorded)": boundary("triple_store:Query"),
        "allowed write (recorded)": boundary("triple_store:Insert"),
        "denied (recorded)": refused,
    }
    results = []
    with use_call_context(context):
        for name, call in cases.items():
            action_log.close(timeout=0)
            off = _per_call_us(call, calls)
            log = action_log.configure(
                # Held back: every record is queued, none sent while measuring.
                ActionLogPolicy(
                    max_batch=10**9, interval_seconds=60.0, max_queue=10**9
                ),
                lambda batch: None,
            )
            assert log is not None
            try:
                on = _per_call_us(call, calls)
            finally:
                action_log.close(timeout=0)
            results.append(Result(name, off, on))
    return results


def flush_cost_us(records: int = 5_000) -> float:
    """The flusher's CPU per record: event built, then serialized."""
    iam, context = _world()
    log = action_log.configure(
        ActionLogPolicy(max_batch=10**9, interval_seconds=60.0, max_queue=10**9),
        lambda batch: None,
    )
    assert log is not None
    try:
        with use_call_context(context):
            for _ in range(records):
                with action_log.action_scope():
                    iam.require("triple_store:Insert", graph(f"g{_}"))
        queued = list(log._batcher._queue)  # the records, as the flusher takes them
    finally:
        action_log.close(timeout=0)
    action_log._events(queued[:10])  # warm
    started = time.perf_counter()
    for event in action_log._events(queued):
        _serialized(event)
    return (time.perf_counter() - started) / len(queued) * 1e6


def main(argv: list[str]) -> None:
    calls = int(argv[1]) if len(argv) > 1 else 20_000
    print(f"{calls} calls x {ROUNDS} rounds, median per call")
    print(f"{'case':<30} {'off µs':>8} {'on µs':>8} {'+µs':>7} {'+%':>6}")
    for r in run(calls):
        print(
            f"{r.case:<30} {r.off_us:>8.2f} {r.on_us:>8.2f} "
            f"{r.overhead_us:>7.2f} {r.overhead_pct:>5.1f}%"
        )
    print(f"flusher, per record (off the call): {flush_cost_us():.1f} µs")


if __name__ == "__main__":
    main(sys.argv)
