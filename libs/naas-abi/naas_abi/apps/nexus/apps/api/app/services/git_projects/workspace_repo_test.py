"""The workspace's Code repository: found, or made on first use, and the workspace's alone."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import repo_access
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import (
    code_iam,
    kernel_services,
    place_repo,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects import workspace_repo
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_of, workspace_of
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.engine.call_context import as_service_account
from sqlalchemy import select


@pytest.fixture
def nexus() -> Iterator[NexusIam]:
    with code_iam() as world:
        yield world


async def _workspaces(nexus_db, **defaults: str | None) -> None:
    async with nexus_db() as session:
        for workspace in ("ws-1", "ws-2"):
            session.add(
                WorkspaceModel(
                    id=workspace,
                    name=workspace,
                    slug=f"team-{workspace}",
                    owner_id="owner",
                    organization_id="org-1",
                    coding_default_repo_id=defaults.get(workspace.replace("-", "_")),
                )
            )
        await session.commit()


async def _default(nexus_db, workspace: str) -> str | None:
    async with nexus_db() as session:
        row = (
            await session.execute(select(WorkspaceModel).where(WorkspaceModel.id == workspace))
        ).scalar_one()
        return row.coding_default_repo_id


def _placed(nexus: NexusIam, repo_id: str) -> tuple[str | None, str | None]:
    with as_service_account("api"):
        container = nexus.iam.resolve_placement(
            "source_control", repo_access.canonical_repo_id(repo_id)
        )
    return org_of(container), workspace_of(container)


@pytest.mark.asyncio
async def test_the_first_use_makes_the_workspace_repo_and_records_it(nexus, nexus_db) -> None:
    _, sc = kernel_services(nexus)
    await _workspaces(nexus_db)
    async with nexus_db() as db:
        assert await workspace_repo.find_workspace_repo(db, sc, "ws-1") is None
    with as_service_account("api"):
        assert sc.list_repos() == []  # a read makes nothing

    async with nexus_db() as db:
        repo_id = await workspace_repo.ensure_workspace_repo(db, sc, "ws-1")
    assert repo_id == "abi/team-ws-1"
    assert _placed(nexus, repo_id) == ("org-1", "ws-1")
    assert await _default(nexus_db, "ws-1") == repo_id
    async with nexus_db() as db:
        assert await workspace_repo.ensure_workspace_repo(db, sc, "ws-1") == repo_id
        assert await workspace_repo.find_workspace_repo(db, sc, "ws-1") == repo_id
        assert await workspace_repo.find_workspace_repo(db, sc, "ws-2") is None


@pytest.mark.asyncio
async def test_a_second_workspace_cannot_reach_the_repo(nexus, nexus_db) -> None:
    """The repository is the workspace's in IAM: another workspace's routes find it
    neither as their own nor through the code section's check."""
    _, sc = kernel_services(nexus)
    await _workspaces(nexus_db)
    async with nexus_db() as db:
        repo_id = await workspace_repo.ensure_workspace_repo(db, sc, "ws-1")
    with as_service_account("api"):
        assert repo_access.belongs_to_workspace(nexus.iam, repo_id, "ws-1")
        assert not repo_access.belongs_to_workspace(nexus.iam, repo_id, "ws-2")
        with pytest.raises(repo_access.RepoNotInWorkspace):
            repo_access.authorize_repo(nexus.iam, repo_id, "ws-2", write=False)
    async with nexus_db() as db:
        other = await workspace_repo.ensure_workspace_repo(db, sc, "ws-2")
    assert other == "abi/team-ws-2"
    assert other != repo_id


@pytest.mark.asyncio
async def test_a_default_repo_placed_in_the_workspace_is_used_as_is(nexus, nexus_db) -> None:
    _, sc = kernel_services(nexus)
    place_repo(nexus, sc, "abi/ours", "ws-1")
    await _workspaces(nexus_db, ws_1="abi/ours")
    async with nexus_db() as db:
        assert await workspace_repo.ensure_workspace_repo(db, sc, "ws-1") == "abi/ours"
    assert {f"{r.owner}/{r.name}" for r in sc.list_repos()} == {"abi/ours"}


@pytest.mark.asyncio
async def test_the_shared_repo_is_never_a_workspace_repo(nexus, nexus_db) -> None:
    """A workspace whose default is the deployment's shared repository (the
    platform's) gets a repository of its own; its default is left as it was."""
    _, sc = kernel_services(nexus)
    shared = repo_access.settings.coding_repo_id
    place_repo(nexus, sc, shared, None)
    await _workspaces(nexus_db, ws_1=shared)
    async with nexus_db() as db:
        repo_id = await workspace_repo.ensure_workspace_repo(db, sc, "ws-1")
    assert repo_id == "abi/team-ws-1"
    assert _placed(nexus, repo_id) == ("org-1", "ws-1")
    assert await _default(nexus_db, "ws-1") == shared


@pytest.mark.asyncio
async def test_a_name_another_workspace_holds_is_not_taken_over(nexus, nexus_db) -> None:
    _, sc = kernel_services(nexus)
    place_repo(nexus, sc, "abi/team-ws-1", "ws-2")
    await _workspaces(nexus_db)
    async with nexus_db() as db:
        repo_id = await workspace_repo.ensure_workspace_repo(db, sc, "ws-1")
    assert repo_id.startswith("abi/team-ws-1-")
    assert _placed(nexus, repo_id) == ("org-1", "ws-1")
    assert _placed(nexus, "abi/team-ws-1") == ("org-1", "ws-2")


@pytest.mark.asyncio
async def test_without_a_database_row_the_repo_is_named_after_the_workspace_id(nexus) -> None:
    _, sc = kernel_services(nexus)
    repo_id = await workspace_repo.ensure_workspace_repo(None, sc, "ws-1")
    assert repo_id == "abi/ws-1"
    assert await workspace_repo.find_workspace_repo(None, sc, "ws-1") == repo_id
