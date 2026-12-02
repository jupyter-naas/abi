"""Behaviour is covered by the contracts in adapters/contracts; this pins each adapter to the port it implements."""

import pytest

from naas_abi_core.services.work.master.adapters.secondary.document_master_sessions import (
    DocumentMasterSessions,
)
from naas_abi_core.services.work.master.adapters.secondary.document_master_settings import (
    DocumentMasterSettings,
)
from naas_abi_core.services.work.master.adapters.secondary.document_request_log import (
    DocumentRequestLog,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_agent_launcher import (
    InMemoryAgentLauncher,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_api_dispatcher import (
    InMemoryApiDispatcher,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_board import (
    InMemoryMasterBoard,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_coordinators import (
    InMemoryMasterCoordinators,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_events import (
    InMemoryMasterEvents,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_git import (
    InMemoryMasterGit,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_models import (
    InMemoryMasterModels,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_projects import (
    InMemoryMasterProjects,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_sessions import (
    InMemoryMasterSessions,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_settings import (
    InMemoryMasterSettings,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_request_log import (
    InMemoryRequestLog,
)
from naas_abi_core.services.work.master.adapters.secondary.route_master_board import (
    RouteMasterBoard,
)
from naas_abi_core.services.work.master.adapters.secondary.runs_agent_launcher import (
    RunsAgentLauncher,
)
from naas_abi_core.services.work.master.adapters.secondary.runs_master_projects import (
    RunsMasterProjects,
)
from naas_abi_core.services.work.master.ports import (
    AgentLauncher,
    ApiDispatcher,
    MasterBoard,
    MasterCoordinators,
    MasterEvents,
    MasterGit,
    MasterModels,
    MasterProjects,
    MasterSessions,
    MasterSettingsStore,
    RequestLog,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("adapter", "port"),
    [
        (lambda store: InMemoryMasterSessions(), MasterSessions),
        (lambda store: DocumentMasterSessions(store, "o1"), MasterSessions),
        (lambda store: InMemoryMasterSettings(), MasterSettingsStore),
        (lambda store: DocumentMasterSettings(store, "o1"), MasterSettingsStore),
        (lambda store: InMemoryRequestLog(), RequestLog),
        (lambda store: DocumentRequestLog(store, "o1"), RequestLog),
        (lambda store: InMemoryMasterEvents(), MasterEvents),
        (lambda store: InMemoryMasterProjects(), MasterProjects),
        (lambda store: RunsMasterProjects(None), MasterProjects),  # type: ignore[arg-type]
        (lambda store: InMemoryMasterModels(), MasterModels),
        (lambda store: InMemoryAgentLauncher(), AgentLauncher),
        (lambda store: RunsAgentLauncher(InMemoryRuns(), None), AgentLauncher),  # type: ignore[arg-type]
        (lambda store: InMemoryApiDispatcher(), ApiDispatcher),
        (lambda store: InMemoryMasterBoard([], []), MasterBoard),
        (lambda store: RouteMasterBoard(InMemoryApiDispatcher()), MasterBoard),
        (lambda store: InMemoryMasterGit(), MasterGit),
        (lambda store: InMemoryMasterCoordinators(), MasterCoordinators),
    ],
)
def test_each_adapter_implements_its_port(adapter, port):
    assert isinstance(adapter(None), port)
