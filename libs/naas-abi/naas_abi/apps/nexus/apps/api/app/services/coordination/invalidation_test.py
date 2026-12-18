"""Caches dropped in every process (#1795): two ``CacheInvalidation`` on one shared
broadcast stand in for two API processes."""

from __future__ import annotations

import threading

from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.local_broadcast import (  # noqa: E501
    LocalBroadcast,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.invalidation import (
    CHANNEL_PREFIX,
    CacheInvalidation,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.port import BroadcastPort


class Cache:
    """A process's cache: workspace -> value."""

    def __init__(self, invalidation: CacheInvalidation) -> None:
        self.entries = {"ws-1": "a", "ws-2": "b"}
        invalidation.on("iam.workspace", self.drop)

    def drop(self, key: str | None) -> None:
        if key is None:
            self.entries.clear()
        else:
            self.entries.pop(key, None)


def two_processes() -> tuple[CacheInvalidation, Cache, CacheInvalidation, Cache]:
    bus = LocalBroadcast()
    first, second = CacheInvalidation(bus), CacheInvalidation(bus)
    return first, Cache(first), second, Cache(second)


def test_a_write_in_one_process_drops_the_other_process_cache() -> None:
    first, first_cache, _, second_cache = two_processes()

    first.invalidate("iam.workspace", "ws-1")

    assert first_cache.entries == {"ws-2": "b"}
    assert second_cache.entries == {"ws-2": "b"}


def test_everything_is_dropped_with_no_key() -> None:
    first, first_cache, _, second_cache = two_processes()

    first.invalidate("iam.workspace")

    assert first_cache.entries == {}
    assert second_cache.entries == {}


def test_telling_others_leaves_this_process_as_it_is() -> None:
    first, first_cache, _, second_cache = two_processes()

    first.tell_others("iam.workspace", "ws-2")

    assert first_cache.entries == {"ws-1": "a", "ws-2": "b"}
    assert second_cache.entries == {"ws-1": "a"}


def test_a_process_runs_its_own_drop_once() -> None:
    bus = LocalBroadcast()
    invalidation = CacheInvalidation(bus)
    calls: list[str | None] = []
    invalidation.on("graph.generation", calls.append)

    invalidation.invalidate("graph.generation", "g")

    assert calls == ["g"]  # its own message, heard back, is ignored


def test_other_channels_are_left_alone() -> None:
    first, _, second, second_cache = two_processes()
    other: list[str | None] = []
    second.on("iam.offers", other.append)

    first.invalidate("iam.offers")

    assert other == [None]
    assert second_cache.entries == {"ws-1": "a", "ws-2": "b"}


def test_without_a_bus_only_this_process_drops() -> None:
    # No bus configured: each process is on its own (one process, tests).
    first, second = CacheInvalidation(), CacheInvalidation()
    first_cache, second_cache = Cache(first), Cache(second)

    first.invalidate("iam.workspace", "ws-1")

    assert first_cache.entries == {"ws-2": "b"}
    assert second_cache.entries == {"ws-1": "a", "ws-2": "b"}


def test_attaching_a_bus_carries_the_channels_registered_before() -> None:
    first, second = CacheInvalidation(), CacheInvalidation()
    first_cache, second_cache = Cache(first), Cache(second)
    bus = LocalBroadcast()

    first.attach(bus)
    second.attach(bus)
    first.invalidate("iam.workspace", "ws-2")

    assert second_cache.entries == {"ws-1": "a"}
    assert first_cache.entries == {"ws-1": "a"}


def test_a_failing_drop_does_not_keep_the_others_stale() -> None:
    first, _, second, second_cache = two_processes()

    def broken(_key: str | None) -> None:
        raise RuntimeError("boom")

    second.on("iam.workspace", broken)
    Cache(second)  # registered after the broken one

    first.invalidate("iam.workspace", "ws-1")

    assert second_cache.entries == {"ws-2": "b"}


class FailingBroadcast(BroadcastPort):
    def __init__(self) -> None:
        self.subscribed: list[str] = []

    def publish(self, channel: str, payload: bytes) -> None:
        raise ConnectionError("broker down")

    def subscribe(self, channel: str, handler) -> None:  # noqa: ANN001
        self.subscribed.append(channel)

    def close(self) -> None:
        pass


class InlineExecutor:
    def submit(self, fn, *args):  # noqa: ANN001, ANN202
        fn(*args)


def test_a_lost_message_never_fails_the_write() -> None:
    broadcast = FailingBroadcast()
    invalidation = CacheInvalidation(broadcast, sender=InlineExecutor())  # type: ignore[arg-type]
    cache = Cache(invalidation)

    invalidation.invalidate("iam.workspace", "ws-1")

    assert cache.entries == {"ws-2": "b"}
    assert broadcast.subscribed == [CHANNEL_PREFIX + "iam.workspace"]


def test_sending_on_a_bus_does_not_block_the_caller() -> None:
    release = threading.Event()
    sent = threading.Event()

    class SlowBroadcast(LocalBroadcast):
        def publish(self, channel: str, payload: bytes) -> None:
            release.wait(5)
            sent.set()

    invalidation = CacheInvalidation(SlowBroadcast())
    invalidation.attach(SlowBroadcast())
    cache = Cache(invalidation)

    invalidation.invalidate("iam.workspace", "ws-1")  # returns while the send waits

    assert cache.entries == {"ws-2": "b"}
    assert not sent.is_set()
    release.set()
    assert sent.wait(5)


def test_an_unreadable_message_is_ignored() -> None:
    bus = LocalBroadcast()
    invalidation = CacheInvalidation(bus)
    cache = Cache(invalidation)

    bus.publish(CHANNEL_PREFIX + "iam.workspace", b"not json")

    assert cache.entries == {"ws-1": "a", "ws-2": "b"}
