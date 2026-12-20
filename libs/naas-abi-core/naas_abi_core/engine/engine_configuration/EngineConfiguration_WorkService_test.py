"""``services.work``: off unless configured; served by the process that serves, and stopped before the lease goes."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock

import pytest
from naas_abi_core.engine.Engine import Engine
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ServicesConfiguration,
)
from naas_abi_core.engine.engine_configuration.EngineConfiguration_WorkService import (
    WorkServiceConfiguration,
)
from naas_abi_core.services.work.WorkPorts import WorkUnavailable
from naas_abi_core.services.work.WorkService import WorkService


def test_the_service_is_off_unless_configured():
    assert ServicesConfiguration().work is None
    assert ServicesConfiguration().local_backends(["work"]) == {}


def test_a_configured_service_waits_for_its_start(tmp_path):
    configuration = ServicesConfiguration(
        work={"lease_seconds": 12, "sweep_seconds": 60},
        document={
            "document_adapter": {
                "adapter": "sqlite",
                "config": {"path": str(tmp_path / "documents.sqlite")},
            }
        },
    )
    assert configuration.work is not None
    service = configuration.work.load()
    assert isinstance(service, WorkService)
    assert not service.serving
    with pytest.raises(WorkUnavailable):
        service.list_projects("ws-1")
    assert "documents.sqlite" in configuration.local_backends(["work"])["work"]


def test_its_lease_and_its_sweep_are_checked():
    with pytest.raises(ValueError):
        WorkServiceConfiguration(lease_seconds=1)
    with pytest.raises(ValueError, match="sixth"):
        WorkServiceConfiguration(lease_seconds=60, sweep_seconds=5)
    with pytest.raises(ValueError):
        WorkServiceConfiguration(leases=3)  # type: ignore[call-arg]


def test_claude_names_its_built_in_profile_unless_configured():
    # Standard's agents name the provider `claude`: with no map, its built-in profile `claude-code`.
    assert WorkServiceConfiguration().profiles == {"claude": "claude-code"}
    assert WorkServiceConfiguration(profiles={"codex": "codex"}).profiles == {
        "claude": "claude-code",
        "codex": "codex",
    }
    assert WorkServiceConfiguration(profiles={"claude": "mine"}).profiles == {
        "claude": "mine"
    }


def _bare_engine(nats: object) -> Engine:
    engine = Engine.__new__(Engine)
    engine._Engine__configuration = MagicMock(nats=nats)  # type: ignore[attr-defined]
    engine._Engine__instance_id = "engine-1"  # type: ignore[attr-defined]
    engine._Engine__nats_dependencies = None  # type: ignore[attr-defined]
    services = MagicMock()
    services.work_available.return_value = True
    engine._Engine__services = services  # type: ignore[attr-defined]
    return engine


def test_without_nats_the_serving_process_serves_it():
    engine = _bare_engine(nats=None)
    engine.serve_work()
    engine.services.work.start.assert_called_once_with("engine-1", job_ticks=False)


def test_with_nats_the_engine_lease_decides():
    engine = _bare_engine(nats=MagicMock())
    engine.serve_work()
    engine.services.work.start.assert_not_called()


def test_shutdown_releases_the_work_lease_before_the_engine_lease():
    calls: list[str] = []
    engine = Engine.__new__(Engine)
    engine._Engine__nats_dependencies = None  # type: ignore[attr-defined]
    engine._Engine__nats_primary_adapters = []  # type: ignore[attr-defined]
    engine._Engine__nats_runtime_started = False  # type: ignore[attr-defined]
    engine._Engine__job_loader = None  # type: ignore[attr-defined]
    engine._Engine__job_loader_lock = threading.Lock()  # type: ignore[attr-defined]
    engine._Engine__serving_lock = threading.RLock()  # type: ignore[attr-defined]
    ownership = MagicMock()
    ownership.release.side_effect = lambda: calls.append("release")
    engine._Engine__ownership = ownership  # type: ignore[attr-defined]
    services = MagicMock()
    services.agent_session_available.return_value = False
    services.work_available.return_value = True
    services.work.stop.side_effect = lambda: calls.append("work.stop")
    engine._Engine__services = services  # type: ignore[attr-defined]

    engine.shutdown()

    assert calls == ["work.stop", "release"]


def test_the_coordinators_and_the_masters_profiles_reach_the_service():
    assert WorkServiceConfiguration().coordinator_profile is None
    configured = WorkServiceConfiguration(
        coordinator_profile="coordinator", master_profile="master"
    )
    service = configured.load()
    assert (service._coordinator_profile, service._master_profile) == (
        "coordinator",
        "master",
    )
    with pytest.raises(ValueError):
        WorkServiceConfiguration(coordinator_profile="")


def _agent_profiles(coordinator_tools: list[str]) -> dict:
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
        CLAUDE_CODE,
    )

    def profile(id_: str, tools: list[str]) -> dict:
        return {
            "id": id_,
            "program": "claude-code",
            "model": "claude-sonnet-5",
            "tools": tools,
            "secrets": {"model_key": "ANTHROPIC_API_KEY"},
        }

    return {
        "transport": {"adapter": "in_memory"},
        "programs": [CLAUDE_CODE],
        "profiles": [
            profile("coordinator", coordinator_tools),
            profile("master", ["master", "ask"]),
            profile("plain", ["ask"]),
        ],
    }


def test_the_work_agents_profiles_name_their_tool_groups_when_built_in():
    """A built-in profile the work names for its coordinators or Masters names the matching tool group; one the
    configuration does not hold (served by another engine) is not checked here."""
    work = {"coordinator_profile": "coordinator", "master_profile": "master"}
    configured = ServicesConfiguration(
        work=work, agent_session=_agent_profiles(["coordinator", "ask"])
    )
    assert configured.work is not None
    with pytest.raises(
        ValueError, match="coordinator_profile: the profile 'coordinator'"
    ):
        ServicesConfiguration(work=work, agent_session=_agent_profiles(["ask"]))
    with pytest.raises(ValueError, match="master_profile: the profile 'plain'"):
        ServicesConfiguration(
            work={**work, "master_profile": "plain"},
            agent_session=_agent_profiles(["coordinator", "ask"]),
        )
    assert (
        ServicesConfiguration(work={**work, "master_profile": "elsewhere"}).work
        is not None
    )
