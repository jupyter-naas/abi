import pytest

from naas_abi_core.services.work.protection.adapters.contracts.landing_branches_contract import (
    LandingBranchesContract,
)
from naas_abi_core.services.work.protection.adapters.secondary.document_landing_branches import (
    LANDING_BRANCHES,
    DocumentLandingBranches,
    lands_on,
)
from naas_abi_core.services.work.protection.domain.models import LandingBranch

pytestmark = pytest.mark.anyio


class TestDocumentLandingBranches(LandingBranchesContract):
    @pytest.fixture
    def records(self, work_store):
        return DocumentLandingBranches(work_store, "ws-1")


async def test_records_live_in_their_workspace(work_store):
    one = DocumentLandingBranches(work_store, "ws-1")
    other = DocumentLandingBranches(work_store, "ws-2")
    await one.save(LandingBranch(1, "acme/web", "main", "main"))
    await other.save(LandingBranch(2, "acme/web", "release", "release"))

    assert [r.project_id for r in await one.all()] == [1]
    assert await other.of_project(1) == []
    [stored] = await work_store.all(LANDING_BRANCHES, [("project", "eq", 2)])
    assert stored.data["workspace"] == "ws-2"


async def test_tasks_land_on_the_branches_of_every_workspace(work_store):
    await DocumentLandingBranches(work_store, "ws-1").save(
        LandingBranch(1, "acme/web", "main", "main")
    )
    await DocumentLandingBranches(work_store, "ws-2").save(
        LandingBranch(2, "Acme/Web", "release", "release")
    )

    for branch in ("main", "release"):
        assert lands_on(work_store, "acme/web", branch)
        assert lands_on(work_store, "ACME/web", branch)  # ids ignore the case
    assert not lands_on(work_store, "acme/web", "work/1-fix")
    assert not lands_on(work_store, "github:acme/web", "main")  # another forge
    assert not lands_on(work_store, "acme/api", "main")


async def test_every_branch_may_be_the_default_one_until_the_forge_names_it(work_store):
    records = DocumentLandingBranches(work_store, "ws-1")
    saved = await records.save(LandingBranch(1, "acme/web"))
    assert lands_on(work_store, "acme/web", "anything")

    await records.delete(saved)
    await records.save(LandingBranch(1, "acme/web", branch="trunk"))
    assert lands_on(work_store, "acme/web", "trunk")
    assert not lands_on(work_store, "acme/web", "anything")
