"""Measured capacities on the platform's object storage (#2201): one replica
measures, every other reads; as the API itself; a failing storage costs a
measurement, never a save."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from naas_abi.apps.nexus.slides.adapters.secondary.object_storage_capacity_store import (
    DEFAULT_PREFIX,
    ObjectStorageCapacityStore,
)
from naas_abi.apps.nexus.slides.testing import MeasuringBrowser
from naas_abi.apps.nexus.slides.theme_capacities import capacities_for_theme
from naas_abi.apps.nexus.slides.themes import builtin_theme
from naas_abi_core.engine.call_context import current_call_context
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)

MEASURED = {"theme": "org-1", "fingerprint": "f", "slots": {"one-column": {"body": 1}}}


def _other_sizes() -> Any:
    """A brand on other sizes than the built-in themes': measured, never committed."""
    theme = builtin_theme("default").model_copy(update={"id": "org-1", "name": "Acme"})
    scale = theme.type_scale.model_copy(update={"body_pt": 18, "lead_pt": 20})
    return theme.model_copy(update={"type_scale": scale})


def _storage(tmp_path: Path) -> ObjectStorageService:
    return ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path)))


def test_one_replica_measures_and_the_others_read(tmp_path: Path) -> None:
    storage = _storage(tmp_path)
    theme = _other_sizes()
    first = MeasuringBrowser({"one-column": {"body": 400}})
    capacities_for_theme(
        theme, store=ObjectStorageCapacityStore(storage), browser=first
    )
    assert first.runs == 1
    (stored,) = storage.list_objects(DEFAULT_PREFIX)
    assert stored.endswith(".json")

    # Another replica: its own process, the same storage.
    second = MeasuringBrowser({})
    capacities = capacities_for_theme(
        theme, store=ObjectStorageCapacityStore(storage), browser=second
    )
    assert capacities.of("one-column", "body") == 400
    assert second.runs == 0


def test_a_process_asks_the_storage_once_per_key(tmp_path: Path) -> None:
    calls: list[str] = []
    storage = _storage(tmp_path)

    class Counting:
        def get_object(self, prefix: str, key: str) -> bytes:
            calls.append(key)
            return storage.get_object(prefix, key)

        def put_object(self, prefix: str, key: str, content: bytes) -> None:
            storage.put_object(prefix, key, content)

    ObjectStorageCapacityStore(storage).put("abc-def", MEASURED)
    store = ObjectStorageCapacityStore(Counting())
    assert store.get("abc-def") == MEASURED
    assert store.get("abc-def") == MEASURED
    assert calls == ["abc-def.json"]
    assert store.get("abc-123") is None


def test_it_reads_and_writes_as_the_api_service_account() -> None:
    seen: list[Any] = []

    class Recording:
        def get_object(self, prefix: str, key: str) -> bytes:
            seen.append(current_call_context().principal)
            return json.dumps(MEASURED).encode()

        def put_object(self, prefix: str, key: str, content: bytes) -> None:
            seen.append(current_call_context().principal)

    store = ObjectStorageCapacityStore(Recording())
    store.put("abc", MEASURED)
    ObjectStorageCapacityStore(Recording()).get("abc")
    assert [(p.kind, p.name or p.id) for p in seen] == [("service_account", "api")] * 2


def test_a_failing_storage_is_a_miss_and_a_lost_write(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Broken:
        def get_object(self, prefix: str, key: str) -> bytes:
            raise ConnectionError("storage unreachable")

        def put_object(self, prefix: str, key: str, content: bytes) -> None:
            raise ConnectionError("storage unreachable")

    store = ObjectStorageCapacityStore(Broken())
    assert store.get("abc") is None
    store.put("abc", MEASURED)
    # The memory copy still serves this process.
    assert store.get("abc") == MEASURED
    assert "cannot read abc.json" in caplog.text
    assert "cannot write abc.json" in caplog.text


def test_a_value_that_is_not_a_measurement_is_a_miss(tmp_path: Path) -> None:
    storage = _storage(tmp_path)
    storage.put_object(DEFAULT_PREFIX, "abc.json", b"not json")
    storage.put_object(DEFAULT_PREFIX, "def.json", b"[1, 2]")
    store = ObjectStorageCapacityStore(storage)
    assert store.get("abc") is None
    assert store.get("def") is None


@pytest.mark.parametrize("key", ["../x", "a/b", "", "a--b", "-a", "a.json"])
def test_a_key_is_a_name_never_a_path(tmp_path: Path, key: str) -> None:
    store = ObjectStorageCapacityStore(_storage(tmp_path))
    with pytest.raises(ValueError):
        store.get(key)
    with pytest.raises(ValueError):
        store.put(key, MEASURED)
