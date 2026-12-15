"""`ProfileSecretKeys`: the keys of the secrets of the agent profiles a project's runs started, by name; a profile not
read stops the scan by its name."""

from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.profile_secret_keys import (
    ProfileSecretKeys,
)
from naas_abi_core.services.work.runs.domain.models import (
    Role,
    Run,
    RunStatus,
    SecretsUnopened,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def run(run_id: str, project_id: int, provider: str) -> Run:
    return Run(
        run_id,
        1,
        project_id,
        Role.BUILDS,
        AgentPreset(provider),
        RunStatus.STOPPED,
        T0,
        "in_progress",
        "build",
    )


async def runs_of(*found: Run) -> InMemoryRunRepository:
    runs = InMemoryRunRepository()
    for one in found:
        await runs.save(one)
    return runs


async def test_the_keys_of_the_profiles_a_project_s_runs_started():
    runs = await runs_of(
        run("a", 1, "claude"),
        run("b", 1, "codex"),
        run("c", 1, "claude"),
        run("d", 2, "pi"),
    )
    profiles = {
        "claude-code": {"anthropic": "ANTHROPIC_KEY", "gh": "GH_TOKEN"},
        "codex": {"openai": "OPENAI_KEY", "gh": "GH_TOKEN"},
        "pi": {"x": "OTHER_KEY"},
    }
    read: list[str] = []

    def secrets_of(profile: str):
        read.append(profile)
        return profiles.get(profile)

    keys = ProfileSecretKeys(
        runs,
        lambda provider: {"claude": "claude-code"}.get(provider, provider),
        secrets_of,
    )
    assert sorted(await keys(1)) == ["ANTHROPIC_KEY", "GH_TOKEN", "OPENAI_KEY"]
    assert sorted(read) == ["claude-code", "codex"]
    assert await keys(3) == ()


async def test_a_profile_not_read_stops_the_scan_by_its_name():
    runs = await runs_of(run("a", 1, "claude"), run("b", 1, "gone"))
    keys = ProfileSecretKeys(
        runs,
        lambda provider: provider,
        lambda p: {"k": "KEY"} if p == "claude" else None,
    )
    with pytest.raises(SecretsUnopened) as refused:
        await keys(1)
    assert refused.value.names == ("the secrets of agent profile gone",)
