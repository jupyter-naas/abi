"""Behaviour is covered by the contracts in adapters/contracts; this pins each adapter to the port it implements."""

from typing import Any, cast

import pytest

from naas_abi_core.services.work.waits.adapters.secondary.board_wait_facts import (
    BoardWaitFacts,
)
from naas_abi_core.services.work.waits.adapters.secondary.document_wait_history import (
    DocumentWaitHistory,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_project_places import (
    InMemoryProjectPlaces,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_wait_facts import (
    InMemoryWaitFacts,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_wait_history import (
    InMemoryWaitHistory,
)
from naas_abi_core.services.work.waits.ports import (
    ProjectPlaces,
    WaitFacts,
    WaitHistory,
)

pytestmark = pytest.mark.anyio


def test_every_adapter_implements_its_port():
    unused = cast(Any, object())
    pairs = [
        (InMemoryWaitHistory(), WaitHistory),
        (DocumentWaitHistory(unused), WaitHistory),
        (InMemoryWaitFacts(), WaitFacts),
        (BoardWaitFacts(unused, unused, unused, unused, unused, unused), WaitFacts),
        (InMemoryProjectPlaces(), ProjectPlaces),
    ]

    for adapter, port in pairs:
        assert isinstance(adapter, port), type(adapter).__name__
