import io
from concurrent.futures import ThreadPoolExecutor

import pytest
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.tests.object_storage__secondary_adapter__generic_test import (
    ObjectStorageSecondaryAdapterContract,
)


def test_put_object_creates_nested_key_directories(tmp_path):
    adapter = ObjectStorageSecondaryAdapterFS(base_path=str(tmp_path / "storage"))
    adapter.put_object("signals/github/data", "jupyter-naas/repos/stamp.json", b"{}")
    assert (
        adapter.get_object("signals/github/data", "jupyter-naas/repos/stamp.json")
        == b"{}"
    )


def test_put_object_stream_writes_from_a_stream(tmp_path):
    adapter = ObjectStorageSecondaryAdapterFS(base_path=str(tmp_path / "storage"))
    payload = b"x" * (3 * 1024 * 1024)
    adapter.put_object_stream("objects", "big.bin", io.BytesIO(payload))
    assert adapter.get_object("objects", "big.bin") == payload


def test_put_object_stream_does_not_hold_the_storage_while_it_reads(tmp_path):
    """A long stream (a zip built as it is written) leaves the storage to the others."""
    adapter = ObjectStorageSecondaryAdapterFS(base_path=str(tmp_path / "storage"))
    adapter.put_object("objects", "other.txt", b"other")
    seen: list[bytes] = []

    class Slow(io.RawIOBase):
        def __init__(self) -> None:
            self.sent = False

        def readable(self) -> bool:
            return True

        def readinto(self, buffer) -> int:
            if self.sent:
                return 0
            # Another thread reads the storage while this stream is being written.
            with ThreadPoolExecutor(max_workers=1) as executor:
                seen.append(
                    executor.submit(adapter.get_object, "objects", "other.txt").result(
                        timeout=5
                    )
                )
            buffer[:4] = b"data"
            self.sent = True
            return 4

    adapter.put_object_stream("objects", "slow.bin", io.BufferedReader(Slow()))
    assert seen == [b"other"]
    assert adapter.get_object("objects", "slow.bin") == b"data"


def test_put_object_stream_that_fails_leaves_nothing_behind(tmp_path):
    adapter = ObjectStorageSecondaryAdapterFS(base_path=str(tmp_path / "storage"))

    class Broken(io.RawIOBase):
        def __init__(self) -> None:
            self.calls = 0

        def readable(self) -> bool:
            return True

        def readinto(self, buffer) -> int:
            self.calls += 1
            if self.calls > 1:
                raise OSError("the source went away")
            buffer[:4] = b"part"
            return 4

    with pytest.raises(OSError):
        adapter.put_object_stream("objects", "broken.bin", Broken())
    assert list((tmp_path / "storage" / "objects").iterdir()) == []


def test_persistence_across_restart(tmp_path):
    base_path = str(tmp_path / "storage")
    adapter = ObjectStorageSecondaryAdapterFS(base_path=base_path)
    adapter.put_object("objects", "k.txt", b"hello")

    restarted = ObjectStorageSecondaryAdapterFS(base_path=base_path)
    assert restarted.get_object("objects", "k.txt") == b"hello"


def test_atomic_concurrent_put(tmp_path):
    adapter = ObjectStorageSecondaryAdapterFS(base_path=str(tmp_path / "storage"))

    def _put(i: int) -> None:
        adapter.put_object("objects", "k.bin", f"value-{i}".encode())

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(_put, range(30)))

    data = adapter.get_object("objects", "k.bin")
    assert data.startswith(b"value-")


class TestObjectStorageSecondaryAdapterFS(ObjectStorageSecondaryAdapterContract):
    @pytest.fixture
    def adapter(self, tmp_path) -> ObjectStorageSecondaryAdapterFS:
        return ObjectStorageSecondaryAdapterFS(base_path=str(tmp_path / "storage"))
