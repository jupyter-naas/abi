"""Coordination starts on the engine's bus and key-value store, as the platform
module sees them (#1888): through its own services proxy, with the services it
declares."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from naas_abi.apps.nexus.apps.api.app.services.coordination import runtime
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.bus_broadcast import (  # noqa: E501
    BusBroadcast,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.kv_slots import (  # noqa: E501
    KeyValueSlots,
)
from naas_abi_core.engine.EngineProxy import EngineProxy
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.bus.BusService import BusService
from naas_abi_core.services.keyvalue.KeyValueService import KeyValueService


class _Engine:
    def __init__(self, services: IEngine.Services) -> None:
        self.services = services
        self.modules: dict[str, object] = {}


@pytest.fixture
def stopped() -> Iterator[None]:
    runtime.stop_coordination()
    yield
    runtime.stop_coordination()


def _platform_services(services: IEngine.Services) -> object:
    """What ``ABIModule.get_instance().engine.services`` is: the platform
    module's proxy, limited to the services it declares."""
    from naas_abi import ABIModule

    return EngineProxy(
        engine=_Engine(services),  # type: ignore[arg-type]
        module_name="naas_abi",
        module_dependencies=ABIModule.dependencies,
    ).services


def test_the_platform_module_declares_the_bus_and_the_key_value_store() -> None:
    from naas_abi import ABIModule

    assert BusService in ABIModule.dependencies.services
    assert KeyValueService in ABIModule.dependencies.services


def test_coordination_shares_through_the_engines_bus_and_store(stopped) -> None:
    kv_adapter = MagicMock()
    services = _platform_services(
        IEngine.Services(bus=BusService(MagicMock()), kv=KeyValueService(kv_adapter))
    )

    runtime.start_coordination(engine_services=services, database=MagicMock())

    assert runtime.shared()
    assert isinstance(runtime.broadcast(), BusBroadcast)
    assert isinstance(runtime.slots(), KeyValueSlots)


def test_coordination_stays_in_this_process_without_them(stopped) -> None:
    services = _platform_services(IEngine.Services())

    runtime.start_coordination(engine_services=services, database=MagicMock())

    assert not runtime.shared()
    assert not isinstance(runtime.slots(), KeyValueSlots)
