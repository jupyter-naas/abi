"""Tests for Engine.shutdown() -- graceful teardown of whatever load()
started over NATS.

Constructs a bare ``Engine`` via ``__new__`` rather than the real
constructor: ``Engine()`` requires a fully valid ``EngineConfiguration``
(and its own pre-existing test fixture is broken -- see ``Engine_test.py``
and the dev log), which shutdown()'s own logic has no need of. Only the
two attributes shutdown() actually touches
(``_Engine__nats_primary_adapters``, set via its name-mangled attribute
since it's a private field) need to exist.
"""

from __future__ import annotations

import threading
import time
from unittest.mock import AsyncMock, MagicMock

from naas_abi_core.engine.Engine import Engine


def _bare_engine(primaries: list) -> Engine:
    engine = Engine.__new__(Engine)
    engine._Engine__nats_dependencies = None  # type: ignore[attr-defined]
    engine._Engine__nats_primary_adapters = primaries  # type: ignore[attr-defined]
    engine._Engine__nats_runtime_started = bool(primaries)  # type: ignore[attr-defined]
    engine._Engine__job_loader = None  # type: ignore[attr-defined]
    engine._Engine__action_log = None  # type: ignore[attr-defined]
    engine._Engine__ownership = None  # type: ignore[attr-defined]
    engine._Engine__serving_lock = threading.RLock()  # type: ignore[attr-defined]
    engine._Engine__job_loader_lock = threading.Lock()  # type: ignore[attr-defined]
    return engine


def test_shutdown_is_a_noop_when_nats_was_never_configured(monkeypatch):
    close = MagicMock()
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.close", close)
    engine = _bare_engine([])

    engine.shutdown()  # must not raise

    close.assert_not_called()


def test_shutdown_closes_configured_runtime_even_without_primaries(monkeypatch):
    close = MagicMock()
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.close", close)
    engine = _bare_engine([])
    engine._Engine__nats_runtime_started = True

    engine.shutdown()

    close.assert_called_once()


def test_shutdown_stops_every_started_primary_adapter(monkeypatch):
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    close = MagicMock()
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.close", close)

    primary_a = MagicMock()
    primary_a.stop = AsyncMock()
    primary_b = MagicMock()
    primary_b.stop = AsyncMock()
    engine = _bare_engine([primary_a, primary_b])

    engine.shutdown()

    assert run_coro.call_count == 2
    close.assert_called_once()
    # Cleared so a second call doesn't try to stop them again.
    assert engine._Engine__nats_primary_adapters == []  # type: ignore[attr-defined]


def test_shutdown_closes_the_shared_connection_after_stopping_primaries(monkeypatch):
    order: list[str] = []
    run_coro = MagicMock(
        side_effect=lambda coro, *a, **k: (order.append("stop_primary"), coro.close())
    )
    close = MagicMock(side_effect=lambda: order.append("close_connection"))
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.close", close)

    primary = MagicMock()
    primary.stop = AsyncMock()
    engine = _bare_engine([primary])

    engine.shutdown()

    assert order == ["stop_primary", "close_connection"]


def test_shutdown_is_safe_when_a_primary_fails_to_stop(monkeypatch):
    """A slow/broken primary must never block the rest of shutdown or
    crash the process on the way out."""

    def _boom(coro, *a, **k):
        coro.close()
        raise RuntimeError("connection already gone")

    run_coro = MagicMock(side_effect=_boom)
    close = MagicMock()
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.close", close)

    broken = MagicMock()
    broken.stop = AsyncMock()
    healthy = MagicMock()
    healthy.stop = AsyncMock()
    engine = _bare_engine([broken, healthy])

    engine.shutdown()  # must not raise

    assert run_coro.call_count == 2
    close.assert_called_once()


def test_shutdown_can_be_called_more_than_once(monkeypatch):
    run_coro = MagicMock(side_effect=lambda coro, *a, **k: coro.close())
    close = MagicMock()
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.close", close)

    primary = MagicMock()
    primary.stop = AsyncMock()
    engine = _bare_engine([primary])

    engine.shutdown()
    engine.shutdown()  # must not re-stop anything or raise

    assert run_coro.call_count == 1
    close.assert_called_once()


def test_shutdown_stops_module_jobs_before_the_nats_primaries(monkeypatch):
    order: list[str] = []
    run_coro = MagicMock(
        side_effect=lambda coro, *a, **k: (order.append("stop_primary"), coro.close())
    )
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.run_coro", run_coro)
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.close", MagicMock())
    primary = MagicMock()
    primary.stop = AsyncMock()
    jobs = MagicMock()
    jobs.stop = MagicMock(side_effect=lambda: order.append("stop_jobs"))
    engine = _bare_engine([primary])
    engine._Engine__job_loader = jobs  # type: ignore[attr-defined]

    engine.shutdown()
    engine.shutdown()

    assert order == ["stop_jobs", "stop_primary"]


def _engine_with_document_services(adapter, bus, poll_interval=0.1) -> Engine:
    engine = _bare_engine([])
    services = MagicMock()
    services.document_available.return_value = True
    services.bus_available.return_value = True
    services.document.adapter = adapter
    services.bus = bus
    engine._Engine__services = services  # type: ignore[attr-defined]
    configuration = MagicMock()
    configuration.services.document.outbox_poll_interval = poll_interval
    engine._Engine__configuration = configuration  # type: ignore[attr-defined]
    return engine


def test_the_outbox_relay_runs_where_the_storage_adapter_is_and_stops_at_shutdown(
    tmp_path,
):
    from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
        DocumentSecondaryAdapterSQLite,
    )
    from naas_abi_core.services.document.DocumentPort import (
        CollectionSpec,
        Event,
        Put,
    )

    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    bus = MagicMock()
    engine = _engine_with_document_services(adapter, bus)
    try:
        engine._Engine__start_outbox_relay()  # type: ignore[attr-defined]
        relay = engine._Engine__outbox_relay  # type: ignore[attr-defined]
        assert relay is not None
        adapter.ensure_collection(
            "module", CollectionSpec(name="tasks", partition_key="project")
        )
        adapter.batch(
            "module", "a", [Put("tasks", "t1", {"project": "a"})], [Event("created")]
        )
        deadline = time.monotonic() + 5
        while not bus.publish.called and time.monotonic() < deadline:
            time.sleep(0.01)
        assert bus.publish.call_args.args[:2] == ("abi.document.outbox.module", "a")
        engine.shutdown()
        assert engine._Engine__outbox_relay is None  # type: ignore[attr-defined]
        assert not relay.holds_lease
    finally:
        adapter.close()


def test_a_client_engine_runs_no_outbox_relay():
    from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterNATSClient import (
        DocumentSecondaryAdapterNATSClient,
    )

    remote = MagicMock(spec=DocumentSecondaryAdapterNATSClient)
    engine = _engine_with_document_services(remote, MagicMock())
    engine._Engine__start_outbox_relay()  # type: ignore[attr-defined]
    assert engine._Engine__outbox_relay is None  # type: ignore[attr-defined]


def test_a_long_outbox_poll_interval_gets_a_lease_long_enough(tmp_path):
    """Every poll interval the configuration accepts (up to 60 s) starts the
    relay: its lease is 10 s, or three poll intervals when longer."""
    from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
        DocumentSecondaryAdapterSQLite,
    )

    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    try:
        for poll_interval, lease in ((1.0, 10.0), (5.0, 15.0), (60.0, 180.0)):
            engine = _engine_with_document_services(adapter, MagicMock(), poll_interval)
            engine._Engine__start_outbox_relay()  # type: ignore[attr-defined]
            relay = engine._Engine__outbox_relay  # type: ignore[attr-defined]
            assert relay._lease_seconds == lease
            engine.shutdown()
    finally:
        adapter.close()
