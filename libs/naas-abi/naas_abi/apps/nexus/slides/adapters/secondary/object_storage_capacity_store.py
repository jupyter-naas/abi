"""``CapacityStorePort`` on the platform's object storage: a theme's capacities,
measured once for every replica of the Nexus API (#2201).

    store = ObjectStorageCapacityStore(engine.services.object_storage)
    capacities = capacities_for_theme(theme, store=store)

One ``<key>.json`` per measurement under ``naas_abi/nexus/slides/capacities``, read
through a memory copy, so a process asks the storage once per key. Read-through: the
memory copy, then the storage, then ``capacities_for_theme`` measures and writes.

- **As the API itself.** A measurement is the platform's derived data, the same for
  every workspace with the same fonts, never a person's file: it is read and written
  as the service account ``api`` (``as_service_account``), whoever's save needed it.
- **No lock.** Two replicas that miss the same key at once both measure it and both
  write the same value (``port.CapacityStorePort``): the second write changes nothing.
- **Fail open.** A read that fails (a missing object, an unreachable storage, a value
  that is not JSON) is a miss, measured again; a write that fails is logged and the
  memory copy still serves this process.
"""

from __future__ import annotations

import contextlib
import json
import logging
from collections.abc import Iterator, Mapping
from typing import Any, Protocol

from naas_abi.apps.nexus.slides.port import CapacityStorePort
from naas_abi.apps.nexus.slides.theme_capacities import (
    MemoryCapacityStore,
    capacity_key,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions

logger = logging.getLogger(__name__)

DEFAULT_PREFIX = "naas_abi/nexus/slides/capacities"
SERVICE_ACCOUNT = "api"


class ObjectStorage(Protocol):
    """What this store uses of ``ObjectStorageService``."""

    def get_object(self, prefix: str, key: str) -> bytes: ...

    def put_object(self, prefix: str, key: str, content: bytes) -> None: ...


class ObjectStorageCapacityStore(CapacityStorePort):
    def __init__(
        self,
        storage: ObjectStorage,
        prefix: str = DEFAULT_PREFIX,
        *,
        account: str | None = SERVICE_ACCOUNT,
    ) -> None:
        self.storage = storage
        self.prefix = prefix.strip("/")
        self.account = account
        self._memory = MemoryCapacityStore()

    @contextlib.contextmanager
    def _as_account(self) -> Iterator[None]:
        if self.account is None:
            yield
            return
        from naas_abi_core.engine.call_context import as_service_account

        with as_service_account(self.account):
            yield

    def get(self, key: str) -> dict[str, Any] | None:
        name = f"{capacity_key(key)}.json"
        found = self._memory.get(key)
        if found is not None:
            return found
        try:
            with self._as_account():
                raw = self.storage.get_object(self.prefix, name)
            data = json.loads(raw.decode("utf-8"))
        except Exceptions.ObjectNotFound:
            return None
        except Exception as error:  # noqa: BLE001 - a miss: measured again
            logger.warning("Slides capacities: cannot read %s: %s", name, error)
            return None
        if not isinstance(data, dict):
            return None
        self._memory.put(key, data)
        return data

    def put(self, key: str, measured: Mapping[str, Any]) -> None:
        name = f"{capacity_key(key)}.json"
        self._memory.put(key, measured)
        content = (json.dumps(dict(measured), indent=2) + "\n").encode("utf-8")
        try:
            with self._as_account():
                self.storage.put_object(self.prefix, name, content)
        except Exception as error:  # noqa: BLE001 - the memory copy still serves
            logger.warning("Slides capacities: cannot write %s: %s", name, error)
