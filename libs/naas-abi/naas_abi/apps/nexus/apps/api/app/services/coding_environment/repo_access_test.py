"""``repo_access``: what the workspace owns, and what already exists is placed once."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from naas_abi.apps.nexus.apps.api.app.models import (
    CodingEnvironmentModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import repo_access
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import (
    code_iam,
    kernel_services,
    place_repo,
    principal_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    org_of,
    workspace_container,
    workspace_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.placements import (
    SOURCES,
    place_many,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.engine.call_context import as_service_account


class _Rows:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def all(self) -> list[tuple]:
        return list(self._rows)


class _Db:
    """The rows the placement sources read: the workspaces' default repository and
    the coding environments (``(id, workspace, user, repo)``)."""

    def __init__(
        self,
        defaults: list[tuple[str, str]] = (),
        environments: list[tuple[str, str, str, str | None]] = (),
    ) -> None:
        self.defaults = list(defaults)
        self.environments = list(environments)

    async def execute(self, statement: object) -> _Rows:
        descriptions = statement.column_descriptions  # type: ignore[attr-defined]
        entity = descriptions[0]["entity"]
        if entity is WorkspaceModel:
            return _Rows(self.defaults)
        assert entity is CodingEnvironmentModel
        if len(descriptions) == 2:
            return _Rows([(ws, repo) for _, ws, _, repo in self.environments if repo])
        return _Rows([(env, ws, user) for env, ws, user, _ in self.environments])


@pytest.fixture
def nexus() -> Iterator[NexusIam]:
    with code_iam() as world:
        yield world


def _placed(nexus: NexusIam, service: str, key: str) -> tuple[str, str]:
    """``(org, workspace)`` of the container a resource is placed in, ``-`` for none."""
    container = nexus.iam.resolve_placement(service, key)
    return org_of(container) or "-", workspace_of(container) or "-"


def test_the_sources_are_registered_for_the_startup() -> None:
    assert repo_access.workspace_repositories in SOURCES
    assert repo_access.workspace_environments in SOURCES


@pytest.mark.asyncio
async def test_a_repository_a_workspace_recorded_is_placed_in_it(nexus: NexusIam) -> None:
    _, repos = kernel_services(nexus)
    place_repo(nexus, repos, "abi/lib", None)
    place_repo(nexus, repos, "abi/docs", None)
    db = _Db(
        defaults=[("ws-1", "abi/lib")],
        environments=[("env-1", "ws-2", "member", "abi/docs")],
    )
    found = await repo_access.workspace_repositories(db)
    assert await place_many(found) == 4
    assert _placed(nexus, "source_control", "abi%2Flib") == ("org-1", "ws-1")
    # Its branches and proposals take the repository's placement.
    assert _placed(nexus, "source_control", "abi%2Flib/main") == ("org-1", "ws-1")
    assert _placed(nexus, "source_control", "abi%2Fdocs") == ("org-1", "ws-2")


@pytest.mark.asyncio
async def test_a_repository_claimed_by_two_workspaces_is_left_on_the_platform(
    nexus: NexusIam,
) -> None:
    _, repos = kernel_services(nexus)
    place_repo(nexus, repos, "abi/lib", None)
    db = _Db(defaults=[("ws-1", "abi/lib"), ("ws-2", "ABI/Lib")])
    assert await repo_access.workspace_repositories(db) == []


@pytest.mark.asyncio
async def test_a_repository_already_placed_is_never_moved(nexus: NexusIam) -> None:
    _, repos = kernel_services(nexus)
    place_repo(nexus, repos, "abi/theirs", "ws-2")
    db = _Db(defaults=[("ws-1", "abi/theirs")])
    assert await repo_access.workspace_repositories(db) == []
    assert _placed(nexus, "source_control", "abi%2Ftheirs") == ("org-1", "ws-2")


@pytest.mark.asyncio
async def test_the_shared_repository_and_odd_ids_belong_to_no_workspace(nexus: NexusIam) -> None:
    db = _Db(
        defaults=[
            ("ws-1", repo_access.settings.coding_repo_id.upper()),
            ("ws-1", "not a repo"),
            ("ws-1", "../escape/x"),
        ],
        environments=[("env-1", "ws-1", "member", "no-owner")],
    )
    assert await repo_access.workspace_repositories(db) == []


@pytest.mark.asyncio
async def test_an_environment_is_placed_in_the_workspace_it_was_provisioned_for(
    nexus: NexusIam,
) -> None:
    db = _Db(
        environments=[
            ("env-1", "ws-1", "member", None),
            ("env-2", "ws-2", "other", None),
        ]
    )
    assert await place_many(await repo_access.workspace_environments(db)) == 2
    member, other = principal_of(nexus, "member"), principal_of(nexus, "other")
    assert _placed(nexus, "coding_environment", f"{member}/env-1") == ("org-1", "ws-1")
    assert _placed(nexus, "coding_environment", f"{other}/env-2") == ("org-1", "ws-2")


@pytest.mark.asyncio
async def test_an_environment_placed_elsewhere_stays_there(nexus: NexusIam) -> None:
    member = principal_of(nexus, "member")
    with as_service_account("engine"):
        nexus.iam.put_placement(
            "coding_environment", f"{member}/env-1", workspace_container("org-1", "ws-2")
        )
    db = _Db(environments=[("env-1", "ws-1", "member", None)])
    assert await repo_access.workspace_environments(db) == []


# -- B9: a request's ref on the shared repository is an existing branch or a full id --

SHARED = "abi/monorepo"
FULL_ID = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def shared_sc(monkeypatch: pytest.MonkeyPatch):
    from naas_abi.apps.nexus.apps.api.app.core.config import settings
    from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
        InMemoryAdapter,
    )
    from naas_abi_core.services.source_control.SourceControlService import (
        SourceControlService,
    )

    monkeypatch.setattr(settings, "coding_repo_id", SHARED)
    sc = SourceControlService(InMemoryAdapter())
    sc.ensure_repo(owner="abi", name="monorepo")
    sc.ensure_repo(owner="abi", name="theirs")
    for branch in ("feature/x", "changes/new-api", "documents/ws-1/ours", "documents/ws-2/secret"):
        sc.create_branch(repo_id=SHARED, name=branch, from_ref="main")
    return sc


@pytest.mark.parametrize(
    "ref",
    [
        "refs/pull/3/head",
        "pull/3/head",
        "pull/3",
        "refs/pull/3/merge",
        "notes/commits",
        "refs/for/main",
        "ORIG_HEAD",
        "refs/remotes/origin/pull/1/head",
        "refs/remotes/origin/main",
        "Pull/1/head",
        "Main",
        "0123456",
        "0123456789abcdef",
        "no-such-branch",
        "refs/tags/v1",
        "documents/ws-2/secret",
        "refs/heads/documents/ws-2/secret",
        "heads/documents/ws-2/secret",
    ],
)
def test_on_the_shared_repository_a_request_ref_that_is_no_branch_of_the_workspace_is_refused(
    shared_sc, ref: str
) -> None:
    """Only an existing branch (by its exact name; the office branches of the
    request's workspace among them) or a full commit id is served: a pull
    request's ref, a pseudo-ref, a guessed short id, another case, a name
    that does not exist are not."""
    with pytest.raises(repo_access.RefNotServed):
        repo_access.served_ref(shared_sc, SHARED, ref, "ws-1")
    # Another repository is the workspace's own: every ref of it goes on.
    assert repo_access.served_ref(shared_sc, "abi/theirs", ref, "ws-1") == ref


@pytest.mark.parametrize(
    "ref, served",
    [
        ("main", "main"),
        ("refs/heads/main", "main"),
        ("heads/feature/x", "feature/x"),
        ("feature/x", "feature/x"),
        ("changes/new-api", "changes/new-api"),
        ("refs/heads/changes/new-api", "changes/new-api"),
        ("documents/ws-1/ours", "documents/ws-1/ours"),
        (FULL_ID, FULL_ID),
        (None, None),
    ],
)
def test_on_the_shared_repository_a_branch_or_a_full_commit_id_is_served(
    shared_sc, ref: str | None, served: str | None
) -> None:
    """A branch is read at its commit (``served_ref``) and named by its name
    (``served_branch``); a full commit id is read as it is."""
    if served is None or served == FULL_ID:
        assert repo_access.served_ref(shared_sc, SHARED, ref, "ws-1") == served
        return
    commit = shared_sc.adapter.get_branch(repo_id=SHARED, name=served).commit_sha
    assert repo_access.served_ref(shared_sc, SHARED, ref, "ws-1") == commit
    assert repo_access.served_branch(shared_sc, SHARED, ref, "ws-1") == served


@pytest.mark.parametrize(
    "name, foreign",
    [
        ("changes/new-api", False),
        ("notes/x", False),
        ("documents/ws-1/ours", False),
        ("documents/ws-2/secret", True),
        ("documents/legacy", True),
        # A case-insensitive file system (local git on macOS) reads one ref for
        # both spellings: the check ignores case too.
        ("Documents/ws-2/secret", True),
        ("SHEETS/WS-2/secret", True),
        ("Documents/WS-1/ours", False),
    ],
)
def test_a_branch_name_the_forge_gives_gets_the_office_check_only(
    shared_sc, name: str, foreign: bool
) -> None:
    assert repo_access.foreign_office_branch(SHARED, name, "ws-1") is foreign


# -- review round 9: the lookup, the names passed on --------------------------------


def test_a_branch_after_the_first_page_of_the_forge_is_served(monkeypatch) -> None:
    """Forgejo lists branches a page at a time: the lookup reads the one
    branch by its name, and the listing reads every page."""
    from naas_abi.apps.nexus.apps.api.app.core.config import settings
    from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
        ForgejoAdapter,
    )
    from naas_abi_core.services.source_control.SourceControlService import (
        SourceControlService,
    )

    monkeypatch.setattr(settings, "coding_repo_id", SHARED)
    last = {"name": "documents/ws-1/late", "commit": {"id": "b" * 40}}
    pages = {1: [{"name": f"b{i}", "commit": {"id": "a" * 40}} for i in range(50)], 2: [last]}

    class Response:
        def __init__(self, status: int, payload) -> None:
            self.status_code, self._payload = status, payload
            self.text, self.content = "", b"{}"

        def json(self):
            return self._payload

    class Forgejo:
        def request(self, method, url, headers=None, json=None, timeout=None):
            if "/branches?" in url:
                return Response(200, pages.get(int(url.rsplit("page=", 1)[1]), []))
            if url.endswith("/branches/documents/ws-1/late"):
                return Response(200, last)
            return Response(404, {"message": "not found"})

    sc = SourceControlService(
        ForgejoAdapter(base_url="https://forge.example.com", admin_token="t", session=Forgejo())
    )
    assert repo_access.served_ref(sc, SHARED, "documents/ws-1/late", "ws-1") == "b" * 40
    assert (
        repo_access.served_branch(sc, SHARED, "documents/ws-1/late", "ws-1")
        == "documents/ws-1/late"
    )
    assert "documents/ws-1/late" in {b.name for b in sc.adapter.list_branches(repo_id=SHARED)}


def test_the_lookup_runs_as_the_platform_and_lists_nothing(shared_sc, monkeypatch) -> None:
    """The route's own guard decided the read: the lookup needs no
    ``ListBranches`` of the caller (``GetFile`` alone reads a file)."""
    from naas_abi_core.engine.call_context import current_call_context

    seen: list[str] = []
    real = shared_sc.adapter.get_branch

    def get_branch(**kwargs):
        seen.append(current_call_context().principal.id)
        return real(**kwargs)

    def list_branches(**kwargs):
        raise AssertionError("the lookup lists no branches")

    monkeypatch.setattr(shared_sc.adapter, "get_branch", get_branch)
    monkeypatch.setattr(shared_sc.adapter, "list_branches", list_branches)
    repo_access.served_ref(shared_sc, SHARED, "feature/x", "ws-1")
    assert seen == ["api"]


def test_a_branch_is_read_at_its_commit_and_named_by_its_name(shared_sc) -> None:
    sha = shared_sc.adapter.get_branch(repo_id=SHARED, name="feature/x").commit_sha
    for ref in ("feature/x", "refs/heads/feature/x", "heads/feature/x"):
        assert repo_access.served_ref(shared_sc, SHARED, ref, "ws-1") == sha
        assert repo_access.served_branch(shared_sc, SHARED, ref, "ws-1") == "feature/x"
    # A proposal's end, a checkout: a branch, never a commit id.
    with pytest.raises(repo_access.RefNotServed):
        repo_access.served_branch(shared_sc, SHARED, FULL_ID, "ws-1")
    # An upper-case full id is the same commit.
    assert repo_access.served_ref(shared_sc, SHARED, FULL_ID.upper(), "ws-1") == FULL_ID


@pytest.mark.parametrize(
    "name, deleted",
    [
        ("feature/x", "feature/x"),
        ("refs/heads/feature/x", "feature/x"),
        ("documents/ws-1/ours", "documents/ws-1/ours"),
        (FULL_ID, FULL_ID),
    ],
)
def test_a_branch_to_delete_is_named_by_its_name(name: str, deleted: str, shared_sc) -> None:
    assert repo_access.requested_branch(SHARED, name, "ws-1") == deleted


@pytest.mark.parametrize(
    "name", ["documents/ws-2/secret", "refs/heads/documents/ws-2/secret", "refs/pull/1/head"]
)
def test_no_branch_of_another_workspace_or_other_ref_is_deleted(name: str, shared_sc) -> None:
    with pytest.raises(repo_access.RefNotServed):
        repo_access.requested_branch(SHARED, name, "ws-1")
