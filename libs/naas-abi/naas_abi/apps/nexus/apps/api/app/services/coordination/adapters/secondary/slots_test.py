"""``SlotsPort``: the memory adapter and the key-value one held to one contract. Two
holders on one store stand in for two API processes: the limit holds across both."""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.kv_slots import (
    KeyValueSlots,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.memory_slots import (  # noqa: E501
    MemorySlots,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.port import SlotsPort
from naas_abi_core.services.keyvalue.adapters.secondary.PythonAdapter import PythonAdapter


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def memory() -> tuple[SlotsPort, SlotsPort, Callable[[float], None]]:
    clock = Clock()
    store = MemorySlots(clock=clock)

    def advance(seconds: float) -> None:
        clock.now += seconds

    return store, store, advance


def key_value() -> tuple[SlotsPort, SlotsPort, Callable[[float], None]]:
    # One KV store, two adapters on it: two processes on one Redis.
    kv = PythonAdapter()

    def advance(seconds: float) -> None:
        time.sleep(seconds)

    return KeyValueSlots(kv), KeyValueSlots(kv), advance


@pytest.fixture(params=[memory, key_value], ids=["memory", "key_value"])
def stores(request):  # noqa: ANN001, ANN201
    return request.param()


def test_a_pool_holds_its_size_across_processes(stores) -> None:  # noqa: ANN001
    first, second, _ = stores

    a = first.acquire("archive/server", 2, 60)
    b = second.acquire("archive/server", 2, 60)

    assert a is not None and b is not None
    assert first.acquire("archive/server", 2, 60) is None
    assert second.acquire("archive/server", 2, 60) is None
    assert first.held("archive/server", 2) == second.held("archive/server", 2) == 2
    second.release(a)  # either process gives back the lease it was handed
    assert first.acquire("archive/server", 2, 60) is not None


def test_pools_are_apart(stores) -> None:  # noqa: ANN001
    first, second, _ = stores

    assert first.acquire("archive/user/a", 1, 60) is not None
    assert second.acquire("archive/user/b", 1, 60) is not None
    assert second.acquire("archive/user/a", 1, 60) is None


def test_only_the_holder_releases(stores) -> None:  # noqa: ANN001
    first, second, advance = stores
    lease = first.acquire("pool", 1, 1)
    assert lease is not None
    advance(1.2)  # lapsed: another holder takes the slot
    other = second.acquire("pool", 1, 60)
    assert other is not None

    first.release(lease)  # the lapsed lease gives nothing back

    assert second.held("pool", 1) == 1
    assert first.renew(lease, 60) is False


def test_a_lease_lapses_unless_renewed(stores) -> None:  # noqa: ANN001
    first, second, advance = stores
    kept = first.acquire("pool", 2, 1)
    dropped = first.acquire("pool", 2, 1)
    assert kept is not None and dropped is not None

    advance(0.6)
    assert first.renew(kept, 1) is True
    advance(0.6)

    assert second.held("pool", 2) == 1  # a process that died frees its slot
    assert second.acquire("pool", 2, 60) is not None
    assert second.acquire("pool", 2, 60) is None


def test_releasing_twice_is_harmless(stores) -> None:  # noqa: ANN001
    first, _, _ = stores
    lease = first.acquire("pool", 1, 60)
    assert lease is not None

    first.release(lease)
    first.release(lease)

    assert first.held("pool", 1) == 0
