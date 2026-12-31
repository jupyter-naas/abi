"""The repository routes of Code, driven through the real router with a real IAM.

Roles are IAM's (``code_iam``: ``ws-1`` with an owner, an admin, a member and a
viewer, ``ws-2`` for the others); the kernel services are wired with the same
IAM, so a repository is reachable only once placed in the workspace the caller
holds a role in.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary import (
    coding_environment__primary_adapter__guard as guard_api,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary import (
    coding_environment__primary_adapter__repositories as repos_api,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import (
    AsUser,
    code_iam,
    kernel_services,
    place_repo,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMService import LEGACY_NEXUS_ISSUER
from naas_abi_core.services.iam.names import encode_segment
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from naas_abi_core.services.source_control.SourceControlService import repo_key

pytestmark = pytest.mark.usefixtures("engine_iam")

WS = "ws-1"
WS_CONTAINER = workspace_container("org-1", WS)
MONOREPO = "abi/monorepo"


class _FakeResult:
    def __init__(self, obj: object = None) -> None:
        self._obj = obj

    def scalar_one_or_none(self) -> object:
        return self._obj


class _FakeSession:
    """Minimal AsyncSession stand-in: one in-memory workspace row."""

    def __init__(self, workspace: object) -> None:
        self._workspace = workspace

    def add(self, _obj: object) -> None:
        return None

    async def execute(self, *_args: object, **_kwargs: object) -> _FakeResult:
        return _FakeResult(obj=self._workspace)

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


class Client:
    """A TestClient of the router; ``as_user`` picks who signs in."""

    def __init__(self, nexus: NexusIam) -> None:
        self.nexus = nexus
        self.iam = nexus.iam
        self.environments, self.source_control = kernel_services(nexus)
        place_repo(nexus, self.source_control, MONOREPO, WS)
        self._holder = {"user": "member"}
        app = FastAPI()
        app.include_router(repos_api.router, prefix="/coding-environments")
        app.add_middleware(AsUser, nexus=nexus, holder=self._holder)
        app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
            id=self._holder["user"],
            email=f"{self._holder['user']}@example.com",
            name=self._holder["user"].title(),
        )
        app.dependency_overrides[repos_api._get_source_control_service] = lambda: (
            self.source_control
        )
        app.dependency_overrides[guard_api.get_iam] = lambda: self.iam
        session = _FakeSession(
            SimpleNamespace(id=WS, coding_default_repo_id=None, organization_id="org-1")
        )

        async def _fake_db():
            yield session

        app.dependency_overrides[get_db] = _fake_db
        self.http = TestClient(app)

    def as_user(self, user_id: str) -> Client:
        self._holder["user"] = user_id
        return self

    def get(self, path: str, **kwargs):
        return self.http.get(f"/coding-environments{path}", **kwargs)

    def post(self, path: str, **kwargs):
        return self.http.post(f"/coding-environments{path}", **kwargs)

    def put(self, path: str, **kwargs):
        return self.http.put(f"/coding-environments{path}", **kwargs)

    def delete(self, path: str, **kwargs):
        return self.http.delete(f"/coding-environments{path}", **kwargs)

    def collaborators(self, repo_id: str) -> dict:
        adapter = self.source_control.adapter
        return adapter._repos[repo_id].get("collaborators", {})  # type: ignore[attr-defined]


@pytest.fixture
def client() -> Iterator[Client]:
    with code_iam() as nexus:
        yield Client(nexus)


def _query(**extra: str) -> dict[str, str]:
    return {"workspace_id": WS, **extra}


# --- the routes, as a member of the workspace --------------------------------------


def test_list_branches(client: Client) -> None:
    resp = client.get("/branches", params=_query())
    assert resp.status_code == 200, resp.text
    assert "main" in [b["name"] for b in resp.json()]


def test_branch_crud(client: Client) -> None:
    resp = client.post(
        "/branches", json={"workspace_id": WS, "name": "feature/x", "source_branch": "main"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["name"] == "feature/x"

    def names() -> list[str]:
        return [b["name"] for b in client.get("/branches", params=_query()).json()]

    assert "feature/x" in names()
    dup = client.post(
        "/branches", json={"workspace_id": WS, "name": "feature/x", "source_branch": "main"}
    )
    assert dup.status_code == 409
    # delete (name with a slash, url-encoded by the client)
    resp = client.delete("/branches", params=_query(name="feature/x"))
    assert resp.status_code == 200, resp.text
    assert "feature/x" not in names()


def test_get_repo(client: Client) -> None:
    resp = client.get("/repo", params=_query())
    assert resp.status_code == 200, resp.text
    assert "/" in resp.json()["repo_id"]


def test_list_and_create_repos(client: Client) -> None:
    repos = client.get("/repos", params=_query()).json()
    # the configured default is surfaced first
    assert repos[0]["repo_id"] == MONOREPO
    resp = client.post("/repos", json={"workspace_id": WS, "name": "lib"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["repo_id"] == "abi/lib"
    names = [r["repo_id"] for r in client.get("/repos", params=_query()).json()]
    assert "abi/lib" in names


def test_create_repo_is_empty_with_clone_url(client: Client) -> None:
    resp = client.post("/repos", json={"workspace_id": WS, "name": "fresh"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["repo_id"] == "abi/fresh"
    assert body["clone_url"].endswith("/abi/fresh.git")
    # empty repo -> no branches yet (the push-setup signal for the UI)
    branches = client.get("/branches", params=_query(repo_id="abi/fresh")).json()
    assert branches == []


def test_generate_git_token(client: Client) -> None:
    resp = client.post("/git-token", json={"workspace_id": WS, "repo_id": MONOREPO})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["username"]
    assert body["token"]


def test_default_repo_get_set(client: Client) -> None:
    resp = client.get("/default-repo", params=_query())
    assert resp.status_code == 200, resp.text
    assert resp.json()["repo_id"] == MONOREPO
    # set a new default (team-shared, one of this workspace's repos), then read it back
    client.post("/repos", json={"workspace_id": WS, "name": "other"})
    client.as_user("admin")
    resp = client.put("/default-repo", json={"workspace_id": WS, "repo_id": "abi/other"})
    assert resp.status_code == 200, resp.text
    resp = client.get("/default-repo", params=_query())
    assert resp.json()["repo_id"] == "abi/other"


def test_repo_contents_and_file(client: Client) -> None:
    # the seeded monorepo was auto-initialised with a README
    entries = client.get("/repo-contents", params=_query()).json()
    assert any(e["name"] == "README.md" and e["type"] == "file" for e in entries)
    f = client.get("/repo-file", params=_query(path="README.md")).json()
    assert f["text"].startswith("# ")
    assert f["is_binary"] is False
    assert client.get("/repo-commits", params=_query()).status_code == 200


def test_repos_carry_metadata(client: Client) -> None:
    repos = client.get("/repos", params=_query()).json()
    mono = next(r for r in repos if r["repo_id"] == MONOREPO)
    assert "private" in mono and "empty" in mono and "clone_url" in mono


def test_branches_scoped_to_repo_id(client: Client) -> None:
    client.post("/repos", json={"workspace_id": WS, "name": "lib"})
    client.post(
        "/branches",
        json={"workspace_id": WS, "name": "feat", "source_branch": "main", "repo_id": "abi/lib"},
    )
    lib = [b["name"] for b in client.get("/branches", params=_query(repo_id="abi/lib")).json()]
    assert "feat" in lib
    # the default repo is unaffected
    default = [b["name"] for b in client.get("/branches", params=_query()).json()]
    assert "feat" not in default


# --- write access only on a repository the caller may write ---------------


def _other_workspace_repo(client: Client, name: str = "theirs") -> str:
    """A repository placed in another workspace."""
    place_repo(client.nexus, client.source_control, f"abi/{name}", "ws-2")
    return f"abi/{name}"


@pytest.mark.parametrize("user", ["member", "both"])
def test_a_member_gets_no_write_access_to_another_workspaces_repository(
    client: Client, user: str
) -> None:
    """``both`` is a member of the other workspace too: the repository is still not
    this workspace's, whatever the user's roles reach."""
    client.as_user(user)
    theirs = _other_workspace_repo(client)
    resp = client.post("/git-token", json={"workspace_id": WS, "repo_id": theirs})
    assert resp.status_code == 404, resp.text
    resp = client.post("/branches", json={"workspace_id": WS, "name": "x", "repo_id": theirs})
    assert resp.status_code == 404, resp.text
    resp = client.delete("/branches", params=_query(repo_id=theirs, name="main"))
    assert resp.status_code == 404, resp.text
    assert client.collaborators(theirs) == {}
    # Nor can it read it, or make it this workspace's default.
    for path in ("/repo-contents", "/branches", "/repo-commits"):
        assert client.get(path, params=_query(repo_id=theirs)).status_code == 404, path
    assert (
        client.get("/repo-file", params=_query(repo_id=theirs, path="README.md")).status_code == 404
    )
    client.as_user("admin")
    resp = client.put("/default-repo", json={"workspace_id": WS, "repo_id": theirs})
    assert resp.status_code == 404


def test_the_repository_list_shows_only_the_workspaces_own(client: Client) -> None:
    client.as_user("both")
    _other_workspace_repo(client)
    names = [r["repo_id"] for r in client.get("/repos", params=_query()).json()]
    assert names == [MONOREPO]


def test_the_repository_list_leaves_out_a_project_in_a_subgroup(client: Client) -> None:
    """A GitLab default forge lists projects in subgroups (``owner="grp/sub"``).
    Nexus cannot open them, so the selector leaves them out, also when one is
    placed in the workspace."""
    client.source_control.adapter.ensure_repo(owner="grp/sub", name="proj")
    key = encode_segment(repo_key("grp/sub/proj"))
    with as_service_account("engine"):
        client.iam.put_placement("source_control", key, WS_CONTAINER)
    names = [r["repo_id"] for r in client.get("/repos", params=_query()).json()]
    assert names == [MONOREPO]


def test_a_member_cannot_take_another_workspaces_repository_name(client: Client) -> None:
    _other_workspace_repo(client)
    resp = client.post("/repos", json={"workspace_id": WS, "name": "theirs"})
    assert resp.status_code == 409, resp.text
    assert client.collaborators("abi/theirs") == {}


@pytest.mark.parametrize("name", ["secret", "SECRET", "sEcReT"])
def test_a_different_case_name_never_hands_over_another_workspaces_repository(
    client: Client, name: str
) -> None:
    """Regression (security review): the forge looks repositories up without
    case, so ``abi/secret`` is workspace B's ``abi/Secret``. A member of A asking
    to create it gets 409, no grant, and B's placement stays."""
    place_repo(client.nexus, client.source_control, "abi/Secret", "ws-2")
    resp = client.post("/repos", json={"workspace_id": WS, "name": name})
    assert resp.status_code == 409, resp.text
    assert client.collaborators("abi/Secret") == {}
    assert client.iam.resolve_placement("source_control", "abi%2Fsecret") == workspace_container(
        "org-1", "ws-2"
    )
    resp = client.post("/git-token", json={"workspace_id": WS, "repo_id": f"abi/{name}"})
    assert resp.status_code == 404, resp.text
    assert client.collaborators("abi/Secret") == {}


@pytest.mark.parametrize("name", ["legacy", "Legacy"])
def test_a_repository_that_predates_iam_is_never_claimed(client: Client, name: str) -> None:
    """Regression (security review): a repository with no placement is not
    free; asking to create it, in any case, places nothing and grants nothing."""
    with as_service_account("engine"):
        client.source_control.adapter.ensure_repo(owner="abi", name="legacy")  # type: ignore[attr-defined]
    resp = client.post("/repos", json={"workspace_id": WS, "name": name})
    assert resp.status_code == 409, resp.text
    assert client.collaborators("abi/legacy") == {}
    assert client.iam.placement_of("source_control", "abi%2Flegacy") is None


def test_a_viewer_gets_no_write_access(client: Client) -> None:
    client.as_user("viewer")
    resp = client.post("/git-token", json={"workspace_id": WS, "repo_id": MONOREPO})
    assert resp.status_code == 403, resp.text
    assert client.collaborators(MONOREPO) == {}
    # A viewer still reads the workspace's repositories.
    resp = client.get("/repo-contents", params=_query())
    assert resp.status_code == 200


def test_a_member_iam_denies_writing_gets_no_write_access(client: Client) -> None:
    h = IAMHarness(client.iam)
    record = h.admin("ensure_user", LEGACY_NEXUS_ISSUER, "member")
    h.grant(
        record.id,
        statement(
            "Deny",
            ["source_control:UpsertFile"],
            [f"{WS_CONTAINER}/source_control:repo/abi%2Fmonorepo"],
        ),
    )
    resp = client.post("/git-token", json={"workspace_id": WS, "repo_id": MONOREPO})
    assert resp.status_code == 403, resp.text
    assert client.collaborators(MONOREPO) == {}


def test_a_member_gets_write_access_to_a_repository_of_the_workspace(client: Client) -> None:
    resp = client.post("/repos", json={"workspace_id": WS, "name": "ours"})
    assert resp.status_code == 200, resp.text
    assert client.iam.resolve_placement("source_control", "abi%2Fours") == WS_CONTAINER
    resp = client.post("/git-token", json={"workspace_id": WS, "repo_id": "abi/ours"})
    assert resp.status_code == 200, resp.text
    assert client.collaborators("abi/ours") == {resp.json()["username"]: "write"}


# --- creating a repository: workspace roles, and a denial is not "name taken" ------


@pytest.mark.parametrize("user", ["owner", "admin", "member"])
def test_a_workspace_role_creates_a_repository_without_a_platform_grant(
    client: Client, user: str
) -> None:
    client.as_user(user)
    resp = client.post("/repos", json={"workspace_id": WS, "name": f"by-{user}"})
    assert resp.status_code == 200, resp.text
    assert client.iam.resolve_placement("source_control", f"abi%2Fby-{user}") == WS_CONTAINER


def test_a_refusal_of_iam_on_create_is_not_reported_as_a_taken_name(client: Client) -> None:
    h = IAMHarness(client.iam)
    record = h.admin("ensure_user", LEGACY_NEXUS_ISSUER, "member")
    h.grant(
        record.id,
        statement("Deny", ["source_control:EnsureRepo"], [f"{WS_CONTAINER}/source_control:repo/*"]),
    )
    resp = client.post("/repos", json={"workspace_id": WS, "name": "denied"})
    assert resp.status_code == 403, resp.text
    assert client.iam.placement_of("source_control", "abi%2Fdenied") is None


def test_a_viewer_cannot_create_a_repository(client: Client) -> None:
    client.as_user("viewer")
    resp = client.post("/repos", json={"workspace_id": WS, "name": "nope"})
    assert resp.status_code == 403, resp.text
    assert client.iam.placement_of("source_control", "abi%2Fnope") is None


# --- roles: viewers read, members write, admins set the default repository ---------

READS = (
    ("/repos", {}),
    ("/repo-contents", {}),
    ("/repo-file", {"path": "README.md"}),
    ("/repo-commits", {}),
    ("/default-repo", {}),
    ("/branches", {}),
    ("/repo", {}),
)
WRITES = (
    ("POST", "/repos", {"json": {"workspace_id": WS, "name": "w"}}),
    ("POST", "/git-token", {"json": {"workspace_id": WS}}),
    ("POST", "/branches", {"json": {"workspace_id": WS, "name": "w"}}),
    ("DELETE", "/branches", {"params": _query(name="w")}),
    ("PUT", "/default-repo", {"json": {"workspace_id": WS, "repo_id": MONOREPO}}),
)


@pytest.mark.parametrize(("path", "params"), READS)
def test_a_viewer_reads(client: Client, path: str, params: dict) -> None:
    client.as_user("viewer")
    resp = client.get(path, params=_query(**params))
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize(("method", "path", "kwargs"), WRITES)
def test_a_viewer_cannot_write(client: Client, method: str, path: str, kwargs: dict) -> None:
    client.as_user("viewer")
    resp = client.http.request(method, f"/coding-environments{path}", **kwargs)
    assert resp.status_code == 403, resp.text


@pytest.mark.parametrize(("method", "path", "kwargs"), WRITES)
def test_a_stranger_is_refused_everywhere(
    client: Client, method: str, path: str, kwargs: dict
) -> None:
    client.as_user("stranger")
    resp = client.http.request(method, f"/coding-environments{path}", **kwargs)
    assert resp.status_code == 403, resp.text
    assert "access to this workspace" in resp.json()["detail"]


@pytest.mark.parametrize(("path", "params"), READS)
def test_a_stranger_reads_nothing(client: Client, path: str, params: dict) -> None:
    client.as_user("stranger")
    resp = client.get(path, params=_query(**params))
    assert resp.status_code == 403, resp.text


def test_only_an_admin_sets_the_default_repository(client: Client) -> None:
    body = {"workspace_id": WS, "repo_id": MONOREPO}
    client.as_user("member")
    assert client.put("/default-repo", json=body).status_code == 403
    for user in ("admin", "owner"):
        client.as_user(user)
        assert client.put("/default-repo", json=body).status_code == 200, user


def test_the_section_is_refused_to_a_role_whose_feature_is_off() -> None:
    with code_iam(without_code=("member", "viewer")) as nexus:
        client = Client(nexus)
        for user in ("member", "viewer"):
            client.as_user(user)
            resp = client.get("/repos", params=_query())
            assert resp.status_code == 403, user
            assert "feature" in resp.json()["detail"]
            resp = client.post("/repos", json={"workspace_id": WS, "name": "off"})
            assert resp.status_code == 403, user
        client.as_user("admin")
        assert client.get("/repos", params=_query()).status_code == 200


# --- names stay inside the repository -----------------------------------------------

_OUTSIDE_PATHS = [
    "../../other-team/contents/secret.txt",
    "a/../../x",
    ".git/config",
    "a//b",
    "x?y#z",
]
_OUTSIDE_REFS = ["../../other-team", "-x", "--output=/tmp/x", "a..b", "x#y", "a/./b", "a b"]


def _spy(client: Client, monkeypatch) -> list[str]:
    """Records every call that reaches the source control adapter."""
    calls: list[str] = []
    adapter = client.source_control.adapter
    for name in ("get_file", "list_contents", "list_commits", "create_branch", "delete_branch"):
        original = getattr(adapter, name)

        def record(*args, _name=name, _original=original, **kwargs):
            calls.append(_name)
            return _original(*args, **kwargs)

        monkeypatch.setattr(adapter, name, record)
    return calls


@pytest.mark.parametrize("path", _OUTSIDE_PATHS)
def test_the_code_routes_keep_file_paths_inside_the_repository(
    client: Client, monkeypatch, path: str
) -> None:
    calls = _spy(client, monkeypatch)
    assert client.get("/repo-file", params=_query(path=path)).status_code == 422
    assert client.get("/repo-contents", params=_query(path=path)).status_code == 422
    assert calls == []


@pytest.mark.parametrize("ref", _OUTSIDE_REFS)
def test_the_code_routes_keep_branches_and_refs_inside_the_repository(
    client: Client, monkeypatch, ref: str
) -> None:
    calls = _spy(client, monkeypatch)
    responses = [
        client.get("/repo-file", params=_query(path="README.md", ref=ref)),
        client.get("/repo-contents", params=_query(ref=ref)),
        client.get("/repo-commits", params=_query(ref=ref)),
        client.delete("/branches", params=_query(name=ref)),
        client.post("/branches", json={"workspace_id": WS, "name": ref, "source_branch": "main"}),
        client.post("/branches", json={"workspace_id": WS, "name": "b", "source_branch": ref}),
    ]
    assert [r.status_code for r in responses] == [422] * len(responses)
    assert calls == []


# --- Code starts nothing -----------------------------------------------------------


def _page_of_a_repository(client: Client) -> None:
    """What the page of a repository asks for: the repository, a branch, a folder, a file."""
    for path, extra in READS:
        answer = client.get(path, params=_query(repo_id=MONOREPO, **extra))
        assert answer.status_code == 200, (path, answer.text)


def test_opening_a_repository_starts_nothing(client: Client, monkeypatch) -> None:
    called: list[str] = []
    for name in ("ensure_user", "provision", "start", "list_environments"):
        monkeypatch.setattr(
            client.environments.adapter, name, lambda _name=name, **_: called.append(_name)
        )

    _page_of_a_repository(client)

    assert called == []


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", ""),
        ("POST", ""),
        ("GET", "/templates"),
        ("POST", "/sandbox/runtime"),
        ("GET", "/env-1"),
        ("DELETE", "/env-1"),
        ("GET", "/env-1/logs"),
        ("GET", "/env-1/access"),
        ("POST", "/env-1/start"),
        ("POST", "/env-1/stop"),
    ],
)
def test_the_routes_of_an_environment_are_gone(client: Client, method: str, path: str) -> None:
    client.as_user("owner")
    answer = client.http.request(
        method, f"/coding-environments{path}", params=_query(repo_id=MONOREPO)
    )
    assert answer.status_code == 404, answer.text
    assert client.environments.adapter.list_all_environments() == []
