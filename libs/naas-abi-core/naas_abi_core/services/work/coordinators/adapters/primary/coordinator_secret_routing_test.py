import pytest

from naas_abi_core.services.work.board.domain.models import InvalidTask
from naas_abi_core.services.work.board.ports import AgentTaskHandler
from naas_abi_core.services.work.coordinators.adapters.primary.coordinator_secret_routing import (
    ONLY_WORKSPACES_NAME_A_PROJECT,
    CoordinatorSecretRouting,
)
from naas_abi_core.services.work.coordinators.domain.coordinators_test import (
    ACME,
    ORG,
    WEB,
)
from naas_abi_core.services.work.coordinators.domain.secret_models import (
    ORGANISATION_NO_SECRETS,
)
from naas_abi_core.services.work.coordinators.domain.secret_ops_test import Vault

pytestmark = pytest.mark.anyio


class TaskOps:
    """What a task's agents' requests reach: every one it got."""

    def __init__(self) -> None:
        self.got: list[tuple] = []

    async def handle(self, session_id, op, args):
        self.got.append((session_id, op, args))
        return {"id": 44, "secrets": []}


@pytest.fixture
async def routed():
    vault = Vault()
    tasks = TaskOps()
    yield vault, tasks, CoordinatorSecretRouting(tasks, vault.secret_ops)
    await vault.coordinators.close()


async def test_the_routing_is_an_agent_task_handler(routed):
    _, _, routing = routed

    handler: AgentTaskHandler = routing  # mypy checks it takes the board's place
    assert handler is routing


async def test_a_coordinator_s_session_reaches_the_coordinators_secret_ops(routed):
    vault, tasks, routing = routed
    session = await vault.live(WEB)

    listed = await routing.handle(session, "secrets", {})
    values = await routing.handle(
        session, "secret_values", {"names": ["TOKEN"], "command": ["true"]}
    )

    assert listed["scope"] == "acme/web"
    assert values["values"] == {"TOKEN": "web_token_value"}
    assert tasks.got == []


async def test_a_workspace_s_coordinator_names_a_project(routed):
    vault, _, routing = routed
    session = await vault.live(ACME)

    assert (await routing.handle(session, "secrets", {"project": "api"}))[
        "scope"
    ] == "acme/api"


async def test_a_coordinator_s_refusals_come_back_as_the_board_s(routed):
    vault, _, routing = routed
    session = await vault.live(ORG)

    with pytest.raises(InvalidTask) as refused:
        await routing.handle(session, "secrets", {})

    assert str(refused.value) == ORGANISATION_NO_SECRETS


async def test_a_task_agent_s_session_and_any_other_go_where_they_went(routed):
    vault, tasks, routing = routed
    await vault.live(WEB)

    await routing.handle("a7", "secrets", {})
    await routing.handle("a7", "secret_values", {"names": ["TOKEN"]})
    await routing.handle("a9", "show", {})

    assert [(s, op) for s, op, _ in tasks.got] == [
        ("a7", "secrets"),
        ("a7", "secret_values"),
        ("a9", "show"),
    ]


async def test_a_coordinator_s_other_ops_go_where_they_went(routed):
    vault, tasks, routing = routed
    session = await vault.live(WEB)

    await routing.handle(session, "show", {})

    assert tasks.got == [(session, "show", {})]


@pytest.mark.parametrize("op", ["secrets", "secret_values"])
async def test_a_task_agent_naming_a_project_is_refused(routed, op):
    _, tasks, routing = routed

    with pytest.raises(InvalidTask) as refused:
        await routing.handle(
            "a7", op, {"project": "api", "names": ["TOKEN"], "command": ["true"]}
        )

    assert str(refused.value) == ONLY_WORKSPACES_NAME_A_PROJECT
    assert tasks.got == []
