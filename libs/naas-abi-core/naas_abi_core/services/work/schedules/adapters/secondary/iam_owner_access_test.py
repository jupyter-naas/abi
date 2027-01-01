import itertools
from types import SimpleNamespace

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.names import resource_name
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness
from naas_abi_core.services.work.iam_catalog import CATALOG, SERVICE, TASK
from naas_abi_core.services.work.schedules.adapters.contracts.owner_access_contract import (
    OwnerAccessContract,
)
from naas_abi_core.services.work.schedules.adapters.secondary.iam_owner_access import (
    IAMOwnerAccess,
    owner_principal,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def h() -> IAMHarness:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(NEXUS)
    iam._register_catalog(CATALOG)
    return IAMHarness(iam)


def new_task(h: IAMHarness):
    def name(project_id: int, workspace: str | None) -> str | None:
        container = h.iam.container(SERVICE, "project", str(project_id))
        return (
            None
            if container is None
            else resource_name(SERVICE, TASK, "-", container=container)
        )

    return name


class _Named:
    """The contract names its principals (`user:2`); IAM gives them ids of its own."""

    def __init__(self, owners: IAMOwnerAccess, ids: dict[str, str]) -> None:
        self._owners, self._ids = owners, ids

    async def works_on(self, principal_id: str, project_id: int) -> bool:
        return await self._owners.works_on(
            self._ids.get(principal_id, principal_id), project_id
        )


class TestIAMOwnerAccess(OwnerAccessContract):
    @pytest.fixture
    def world(self, h):
        workspace = h.register("ws-1")
        ids: dict[str, str] = {}
        attached: dict[str, str] = {}
        projects = itertools.count(10)

        async def share(principal_id: str) -> int:
            record = h.user(principal_id.replace(":", "-"))
            ids[principal_id] = record.id
            project = next(projects)
            with as_service_account("engine"):
                h.iam.register_container(
                    SERVICE, "project", str(project), parent=workspace
                )
            h.attach("builtin.member", record.id, workspace)
            attached[principal_id] = workspace
            return project

        async def unshare(principal_id: str, project_id: int) -> None:
            with as_service_account("engine"):
                h.iam.detach_policy(
                    "builtin.member", ids[principal_id], attached[principal_id]
                )

        return (
            _Named(IAMOwnerAccess(h.iam.authorizer, new_task(h)), ids),
            share,
            unshare,
        )


async def test_a_viewer_does_not_work_on_a_project_and_an_admin_does(h):
    workspace = h.register("ws-1")
    with as_service_account("engine"):
        h.iam.register_container(SERVICE, "project", "7", parent=workspace)
    viewer, admin = h.user("viewer"), h.user("admin")
    h.attach("builtin.viewer", viewer.id, workspace)
    h.attach("builtin.admin", admin.id, workspace)
    owners = IAMOwnerAccess(h.iam.authorizer, new_task(h))

    assert not await owners.works_on(viewer.id, 7)
    assert await owners.works_on(admin.id, 7)
    assert not await owners.works_on("usr_nobody", 7)


async def test_an_owner_without_the_feature_does_not_work_on_a_project(h):
    """`feature`: a person also needs the switch of the feature; a service account, which has no feature, does not."""
    workspace = h.register("ws-1")
    with as_service_account("engine"):
        h.iam.register_container(SERVICE, "project", "7", parent=workspace)
    admin = h.user("admin")
    h.attach("builtin.admin", admin.id, workspace)
    asked: list[tuple[str, str]] = []

    class Denied:
        """IAM, where no one may use the feature."""

        def check(self, context, action, resource):
            if action == "nexus:UseFeature":
                asked.append((context.principal.id, resource))
                return SimpleNamespace(allowed=False)
            if context.principal.kind == "service_account":
                return SimpleNamespace(allowed=True)
            return h.iam.authorizer.check(context, action, resource)

    owners = IAMOwnerAccess(
        Denied(), new_task(h), feature=lambda project, where: f"{where}/feature"
    ).in_workspace("abi:ws")
    assert not await owners.works_on(admin.id, 7)
    assert asked == [(admin.id, "abi:ws/feature")]
    assert await owners.works_on("module/acme", 7)
    assert await IAMOwnerAccess(Denied(), new_task(h)).works_on(admin.id, 7)


def test_an_owner_id_names_a_user_unless_it_is_a_service_account_s():
    accounts = frozenset({"engine"})
    assert owner_principal("usr_01abc", accounts).kind == "user"
    assert owner_principal("user-42", accounts).kind == "user"
    assert owner_principal("sa_01abc", accounts).kind == "service_account"
    assert owner_principal("engine", accounts).name == "engine"
    assert owner_principal("module/p/notes", accounts).kind == "service_account"
