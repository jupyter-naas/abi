"""`HostWaitFacts`: the platform's wait facts over every composed workspace. A workspace whose facts fail to read
gives its last ones, and never stops the others'."""

from dataclasses import dataclass

import pytest

from naas_abi_core.services.work.host import organisation_adapters
from naas_abi_core.services.work.host.organisation_adapters import HostWaitFacts
from naas_abi_core.services.work.waits.domain.models import Facts, ProjectFact

pytestmark = pytest.mark.anyio


@dataclass
class Work:
    workspace: str


class Readings:
    """Each workspace's facts, or the failure of their read."""

    def __init__(self) -> None:
        self.failing: set[str] = set()
        self.reads = 0

    def facts_of(self, work: Work) -> "Reading":
        return Reading(self, work.workspace)


@dataclass
class Reading:
    readings: Readings
    workspace: str

    async def facts(self) -> Facts:
        self.readings.reads += 1
        if self.workspace in self.readings.failing:
            raise RuntimeError("the board does not answer")
        project = 1 if self.workspace == "ws-1" else 2
        return Facts(projects=(ProjectFact(project, self.workspace),))


async def no_agents() -> list:
    return []


async def test_a_workspace_that_fails_gives_its_last_facts_and_the_others_go_on(
    monkeypatch,
):
    readings = Readings()
    monkeypatch.setattr(organisation_adapters, "wait_facts", readings.facts_of)
    workspaces = [Work("ws-1"), Work("ws-2")]
    facts = HostWaitFacts(lambda: workspaces, no_agents)  # type: ignore[arg-type,return-value]

    first = await facts.facts()
    assert [p.workspace_id for p in first.projects] == ["ws-1", "ws-2"]

    readings.failing.add("ws-2")
    kept = await facts.facts()
    assert [p.workspace_id for p in kept.projects] == ["ws-1", "ws-2"]


async def test_a_workspace_that_never_read_is_left_out(monkeypatch):
    readings = Readings()
    readings.failing.add("ws-2")
    monkeypatch.setattr(organisation_adapters, "wait_facts", readings.facts_of)
    facts = HostWaitFacts(lambda: [Work("ws-1"), Work("ws-2")], no_agents)  # type: ignore[arg-type,return-value]

    read = await facts.facts()
    assert [p.workspace_id for p in read.projects] == ["ws-1"]
