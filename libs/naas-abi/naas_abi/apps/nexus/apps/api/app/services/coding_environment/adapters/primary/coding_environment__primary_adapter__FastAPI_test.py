"""The coding-environments routes, driven through the real router with a real IAM.

Roles are IAM's (``code_iam``: ``ws-1`` with an owner, an admin, a member and a
viewer, ``ws-2`` for the others); the kernel services are wired with the same
IAM, so a repository or an environment is reachable only once placed in the
workspace the caller holds a role in.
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
from naas_abi.apps.nexus.apps.api.app.models import CodingEnvironmentModel
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary import (
    coding_environment__primary_adapter__FastAPI as ce_api,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary import (
    coding_environment__primary_adapter__guard as guard_api,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import (
    AsUser,
    code_iam,
    kernel_services,
    place_repo,
    principal_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMService import LEGACY_NEXUS_ISSUER
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from sqlalchemy import Delete

pytestmark = pytest.mark.usefixtures("engine_iam")

WS = "ws-1"
WS_CONTAINER = workspace_container("org-1", WS)
MONOREPO = "abi/monorepo"


class _FakeResult:
    def __init__(self, obj: object = None, rows: list | None = None) -> None:
        self._obj = obj
        self._rows = rows or []

    def scalar_one_or_none(self) -> object:
        return self._obj

    def all(self) -> list:
        return self._rows

    def scalars(self) -> SimpleNamespace:
        return SimpleNamespace(first=lambda: self._obj)


def _matches(row: object, clause: object) -> bool:
    """Whether ``row`` meets a WHERE of ``column == value`` terms (and nothing else)."""
    if clause is None:
        return True
    terms = getattr(clause, "clauses", None) or [clause]
    return all(getattr(row, term.left.key) == term.right.value for term in terms)


class _FakeSession:
    """Minimal AsyncSession stand-in: one in-memory workspace row plus an
    in-memory ``coding_environments`` table (the per-repo workspace bindings)."""

    def __init__(self, workspace: object) -> None:
        self._workspace = workspace
        self._envs: list[CodingEnvironmentModel] = []

    def add(self, obj: object) -> None:
        if isinstance(obj, CodingEnvironmentModel):
            self._envs.append(obj)

    async def get(self, model: object, key: object) -> object:
        if model is CodingEnvironmentModel:
            return next((e for e in self._envs if e.id == key), None)
        return None

    async def execute(self, statement: object, *args: object, **kwargs: object) -> _FakeResult:
        # Cleanup on workspace deletion.
        if isinstance(statement, Delete):
            try:
                target = statement.whereclause.right.value  # type: ignore[union-attr]
                self._envs = [e for e in self._envs if e.id != target]
            except Exception:
                pass
            return _FakeResult()
        # The (env id -> repo) lookup selects CodingEnvironmentModel columns.
        descs = getattr(statement, "column_descriptions", []) or []
        entity = descs[0].get("entity") if descs else None
        if entity is CodingEnvironmentModel and len(descs) > 1:
            return _FakeResult(rows=[(e.id, e.repo_id) for e in self._envs])
        if entity is CodingEnvironmentModel:
            found = [e for e in self._envs if _matches(e, statement.whereclause)]
            return _FakeResult(obj=found[0] if found else None)
        # Everything else is a WorkspaceModel lookup.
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
        app.include_router(ce_api.router, prefix="/coding-environments")
        app.add_middleware(AsUser, nexus=nexus, holder=self._holder)
        app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
            id=self._holder["user"],
            email=f"{self._holder['user']}@example.com",
            name=self._holder["user"].title(),
        )
        app.dependency_overrides[ce_api._get_coding_environment_service] = lambda: self.environments
        app.dependency_overrides[ce_api._get_source_control_service] = lambda: self.source_control
        app.dependency_overrides[guard_api.get_iam] = lambda: self.iam
        # One session shared across requests so the in-memory coding_environments
        # bindings written at provision time survive into the list request.
        session = _FakeSession(
            SimpleNamespace(id=WS, coding_default_repo_id=None, organization_id="org-1")
        )

        async def _fake_db():
            yield session

        app.dependency_overrides[get_db] = _fake_db
        self.session = session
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

    def provision(self, name: str = "dev", *, workspace: str = WS, **extra) -> dict:
        resp = self.post(
            "",
            json={
                "workspace_id": workspace,
                "name": name,
                "template_id": "tmpl-default",
                **extra,
            },
        )
        assert resp.status_code == 200, resp.text
        return resp.json()


@pytest.fixture
def client() -> Iterator[Client]:
    with code_iam() as nexus:
        yield Client(nexus)


def _query(**extra: str) -> dict[str, str]:
    return {"workspace_id": WS, **extra}


# --- the routes, as a member of the workspace --------------------------------------


def test_templates(client: Client) -> None:
    resp = client.get("/templates", params=_query())
    assert resp.status_code == 200, resp.text
    assert any(t["id"] == "tmpl-default" for t in resp.json())


def test_provision_lifecycle_and_access(client: Client) -> None:
    env = client.provision()
    assert env["phase"] == "running"
    assert env["agent_ready"] is True
    env_id = env["id"]

    resp = client.post(f"/{env_id}/stop", params=_query())
    assert resp.json()["phase"] == "stopped"

    resp = client.post(f"/{env_id}/start", params=_query())
    assert resp.json()["phase"] == "running"

    resp = client.get(f"/{env_id}/access", params=_query())
    assert resp.status_code == 200
    assert "coder_session_token=" in resp.json()["url"]

    resp = client.delete(f"/{env_id}", params=_query())
    assert resp.status_code == 200

    resp = client.get(f"/{env_id}", params=_query())
    assert resp.status_code == 404


def test_list_environments(client: Client) -> None:
    # empty before anything is provisioned
    resp = client.get("", params=_query())
    assert resp.status_code == 200, resp.text
    assert resp.json() == []
    # provision two, then list returns both (scoped to the caller's identity)
    for name in ("alpha", "beta"):
        client.provision(name)
    resp = client.get("", params=_query())
    assert resp.status_code == 200, resp.text
    assert sorted(e["name"] for e in resp.json()) == ["alpha", "beta"]


def test_workspaces_scoped_to_repo(client: Client) -> None:
    # A second repo to host its own workspace.
    assert client.post("/repos", json={"workspace_id": WS, "name": "lib"}).status_code == 200
    # One workspace per repo.
    assert client.provision("mono-ws")["repo_id"] == MONOREPO
    assert client.provision("lib-ws", repo_id="abi/lib")["repo_id"] == "abi/lib"

    # Filtering by repo shows only that repo's workspace.
    mono_list = client.get("", params=_query(repo_id=MONOREPO)).json()
    assert [e["name"] for e in mono_list] == ["mono-ws"]
    lib_list = client.get("", params=_query(repo_id="abi/lib")).json()
    assert [e["name"] for e in lib_list] == ["lib-ws"]

    # No filter -> both (back-compat).
    both = client.get("", params=_query()).json()
    assert sorted(e["name"] for e in both) == ["lib-ws", "mono-ws"]


def test_provisioning_an_existing_name_adopts_the_callers_environment(client: Client) -> None:
    first = client.provision("dup")
    assert client.provision("dup")["id"] == first["id"]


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


def test_get_logs(client: Client) -> None:
    env = client.provision("lg")
    resp = client.get(f"/{env['id']}/logs", params=_query())
    assert resp.status_code == 200, resp.text
    assert resp.json()["lines"]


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


def _recorded_params(client: Client) -> list[dict]:
    seen: list[dict] = []
    real = client.environments.provision

    def recording(**kwargs):
        seen.append(dict(kwargs.get("params") or {}))
        return real(**kwargs)

    client.environments.provision = recording  # type: ignore[method-assign]
    return seen


@pytest.mark.parametrize(
    "params",
    [
        {"docker_network": "abi_default"},
        {"repo_url": "file:///srv/abi"},
        {"abi_api_base": "http://elsewhere:9879"},
        {"sidecar_secret": "chosen"},
        {"dev_port": "0"},
        {"dev_port": "70000"},
        {"dev_port": "3000; id"},
    ],
)
def test_provisioning_keeps_template_parameters_to_the_server(
    client: Client, params: dict[str, str]
) -> None:
    seen = _recorded_params(client)
    resp = client.post(
        "",
        json={"workspace_id": WS, "name": "dev", "template_id": "tmpl-default", "params": params},
    )
    assert resp.status_code == 422, resp.text
    assert seen == []


def test_provisioning_keeps_the_network_and_repository_of_the_server(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    monkeypatch.setattr(settings, "coding_workspace_docker_network", "acme_coding")
    seen = _recorded_params(client)
    client.provision(params={"dev_port": "5173"})

    (params,) = seen
    assert params["dev_port"] == "5173"
    assert params["docker_network"] == "acme_coding"
    assert params["repo_url"].endswith(f"/{MONOREPO}.git")
    assert params["abi_api_base"] == settings.coding_agent_api_base


def test_the_agent_holds_a_key_of_the_user_bound_to_its_sidecar_never_a_session(
    engine_iam,
) -> None:
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.auth import credentials

    base = "http://coder-ada-demo:8378"
    key = asyncio.run(ce_api._mint_agent_token("user-9", "ws-1", base, label="demo"))

    assert key.startswith("abi_pk_")
    found = asyncio.run(credentials.bearer_credential(key))
    assert found is not None
    assert (found.kind, found.user_id, found.resource) == ("coding", "user-9", base)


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


def test_provision_creates_new_branch_from_source(client: Client) -> None:
    client.provision("feat", source_branch="main", branch="feature/login")
    # the new branch was created off main in the monorepo
    resp = client.get("/branches", params=_query())
    assert "feature/login" in [b["name"] for b in resp.json()]


def test_sandbox_runtime_is_a_write_of_the_workspaces_repository(client: Client) -> None:
    resp = client.post("/sandbox/runtime", params=_query(repo_id=MONOREPO))
    assert resp.status_code == 200, resp.text
    assert resp.json()["ensured"] is True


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
    resp = client.post(
        "",
        json={"workspace_id": WS, "name": "dev", "template_id": "tmpl-default", "repo_id": theirs},
    )
    assert resp.status_code == 404, resp.text
    resp = client.post("/sandbox/runtime", params=_query(repo_id=theirs))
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


# --- environments: personal to their owner and to their workspace ------------------


ENVIRONMENT_ROUTES = (
    ("GET", ""),
    ("POST", "/start"),
    ("POST", "/stop"),
    ("DELETE", ""),
    ("GET", "/logs"),
    ("GET", "/access"),
)


def _call_environment(client: Client, method: str, env_id: str, suffix: str, workspace: str):
    return client.http.request(
        method, f"/coding-environments/{env_id}{suffix}", params={"workspace_id": workspace}
    )


@pytest.mark.parametrize(("method", "suffix"), ENVIRONMENT_ROUTES)
def test_an_environment_is_found_only_by_its_owner(
    client: Client, method: str, suffix: str
) -> None:
    env_id = client.provision()["id"]
    for user in ("admin", "owner"):
        client.as_user(user)
        resp = _call_environment(client, method, env_id, suffix, WS)
        assert resp.status_code in (403, 404), (user, resp.status_code)
        assert resp.status_code != 200, user
    client.as_user("member")
    resp = _call_environment(client, method, env_id, suffix, WS)
    assert resp.status_code == 200, resp.text


def test_an_environment_is_placed_in_the_workspace_it_was_provisioned_for(client: Client) -> None:
    env_id = client.provision()["id"]
    owner = principal_of(client.nexus, "member")
    assert client.iam.resolve_placement("coding_environment", f"{owner}/{env_id}") == WS_CONTAINER


@pytest.mark.parametrize(("method", "suffix"), ENVIRONMENT_ROUTES)
def test_an_environment_is_not_reached_through_another_workspace(
    client: Client, method: str, suffix: str
) -> None:
    """``both`` holds a role in each workspace and owns the environment, which
    was provisioned for ``ws-2``: ``ws-1`` does not have it."""
    client.as_user("both")
    place_repo(client.nexus, client.source_control, "abi/second", "ws-2")
    env_id = client.provision("theirs", workspace="ws-2", repo_id="abi/second")["id"]
    assert _call_environment(client, method, env_id, suffix, WS).status_code == 404
    assert _call_environment(client, method, env_id, suffix, "ws-2").status_code == 200


def test_an_environment_of_nobody_in_the_workspace_is_not_found(client: Client) -> None:
    assert client.get("/no-such-environment", params=_query()).status_code == 404


# --- roles: viewers read, members write, admins set the default repository ---------

READS = (
    ("/templates", {}),
    ("/repos", {}),
    ("/repo-contents", {}),
    ("/repo-file", {"path": "README.md"}),
    ("/repo-commits", {}),
    ("/default-repo", {}),
    ("/branches", {}),
    ("/repo", {}),
    ("", {}),
)
WRITES = (
    ("POST", "/repos", {"json": {"workspace_id": WS, "name": "w"}}),
    ("POST", "/git-token", {"json": {"workspace_id": WS}}),
    ("POST", "/branches", {"json": {"workspace_id": WS, "name": "w"}}),
    ("DELETE", "/branches", {"params": _query(name="w")}),
    (
        "POST",
        "",
        {"json": {"workspace_id": WS, "name": "w", "template_id": "tmpl-default"}},
    ),
    ("POST", "/sandbox/runtime", {"params": _query(repo_id=MONOREPO)}),
    ("POST", "/e/start", {"params": _query()}),
    ("POST", "/e/stop", {"params": _query()}),
    ("DELETE", "/e", {"params": _query()}),
    ("GET", "/e/access", {"params": _query()}),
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
        client.post(
            "",
            json={"workspace_id": WS, "name": "dev", "template_id": "tmpl-default", "branch": ref},
        ),
    ]
    assert [r.status_code for r in responses] == [422] * len(responses)
    assert calls == []


@pytest.mark.parametrize(
    "params",
    [
        {"repo_url": "/srv/other-user/checkout"},
        {"repo_url": "http://169.254.169.254/latest"},
        {"sidecar_secret": "chosen"},
        {"branch": "main"},
    ],
)
def test_provisioning_keeps_the_repository_to_one_chosen_by_id(
    client: Client, params: dict
) -> None:
    resp = client.post(
        "",
        json={"workspace_id": WS, "name": "dev", "template_id": "tmpl-default", "params": params},
    )
    assert resp.status_code == 422, resp.text
    assert client.environments.adapter.list_all_environments() == []


# --- C4: forge access follows IAM; no token in a clone URL ---------------------------

from naas_abi.apps.nexus.apps.api.app.services.auth.credentials import (  # noqa: E402
    Credential,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import (  # noqa: E402
    forge_access,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.accounts import (  # noqa: E402
    account_username,
)


def _git_credential(client: Client, resource: str | None, user: str = "member"):
    """The git credential helper of an environment, with the environment's key."""
    credential = Credential(kind="coding", user_id=user, resource=resource) if resource else None
    client.http.app.dependency_overrides[ce_api.coding_credential] = lambda: credential
    return client.post("/git-credential", content="protocol=http\nhost=forge\n\n")


def _sidecar_of(client: Client, environment_id: str) -> str:
    session = client.session
    row = next(e for e in session._envs if e.id == environment_id)
    return str(row.sidecar_base)


def _leave_workspace(client: Client, user: str = "member") -> None:
    principal = principal_of(client.nexus, user)
    with as_service_account("api"):
        client.iam.detach_policy("builtin.member", principal, WS_CONTAINER)


def test_no_git_token_reaches_a_provisioned_environment(client: Client) -> None:
    """The workspace clones through the credential helper: no token in its
    clone URL (nor anywhere in its parameters), so none in its .git/config."""
    seen = _recorded_params(client)
    tokens: list[str] = []
    real_mint = client.source_control.adapter.mint_git_token

    def mint(**kwargs):
        tokens.append(real_mint(**kwargs))
        return tokens[-1]

    client.source_control.adapter.mint_git_token = mint  # type: ignore[method-assign]
    client.provision()
    (params,) = seen
    assert "@" not in params["repo_url"]
    assert "git_token" not in params
    assert not any(token in value for token in tokens for value in params.values())


def test_a_runtime_that_clones_itself_gets_a_token_apart_from_the_url(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.environments.adapter, "clones_with_token", True, raising=False)
    seen = _recorded_params(client)
    client.provision()
    (params,) = seen
    assert "@" not in params["repo_url"]
    assert params["git_username"] == account_username("member")
    assert client.source_control.adapter.token_reaches(params["git_token"], MONOREPO)


def test_the_git_credential_helper_follows_iam(client: Client) -> None:
    env = client.provision()
    sidecar = _sidecar_of(client, env["id"])
    resp = _git_credential(client, sidecar)
    assert resp.status_code == 200, resp.text
    fields = dict(line.split("=", 1) for line in resp.text.splitlines() if line)
    assert fields["username"] == account_username("member")
    token = fields["password"]
    assert client.source_control.adapter.token_reaches(token, MONOREPO)

    _leave_workspace(client)
    assert _git_credential(client, sidecar).status_code in (403, 404)
    # The refusal ends what the person held: the token no longer reaches it.
    assert not client.source_control.adapter.token_reaches(token, MONOREPO)


@pytest.mark.parametrize("resource", [None, "http://coder-someone-else:8378"])
def test_the_git_credential_helper_needs_an_environments_own_key(
    client: Client, resource: str | None
) -> None:
    client.provision()
    assert _git_credential(client, resource).status_code in (401, 403, 404)


def test_after_membership_removal_the_users_forge_token_no_longer_reaches_the_repository(
    client: Client,
) -> None:
    resp = client.post("/git-token", json={"workspace_id": WS, "repo_id": MONOREPO})
    assert resp.status_code == 200, resp.text
    token = resp.json()["token"]
    adapter = client.source_control.adapter
    assert adapter.token_reaches(token, MONOREPO)

    _leave_workspace(client)
    # What Nexus runs after each membership change (``Memberships``).
    forge_access.follow(principal_of(client.nexus, "member"), source_control=client.source_control)

    assert not adapter.token_reaches(token, MONOREPO)
    assert account_username("member") not in client.collaborators(MONOREPO)


def test_a_membership_change_runs_the_forge_follower() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS

    assert forge_access.follow_after_change in MEMBERSHIPS.principal_followers


def test_deleting_an_environment_ends_its_git_tokens(client: Client) -> None:
    env = client.provision()
    resp = _git_credential(client, _sidecar_of(client, env["id"]))
    token = dict(line.split("=", 1) for line in resp.text.splitlines() if line)["password"]
    laptop = client.post("/git-token", json={"workspace_id": WS, "repo_id": MONOREPO}).json()
    assert client.delete(f"/{env['id']}", params=_query()).status_code == 200
    adapter = client.source_control.adapter
    assert not adapter.token_reaches(token, MONOREPO)
    assert adapter.token_reaches(laptop["token"], MONOREPO)


# --- C14: values that reach a workspace's shell -------------------------------------


@pytest.mark.parametrize("branch", ["main; touch /tmp/x", "-x", "a b", "a..b"])
def test_the_sandbox_runtime_refuses_a_branch_that_is_not_a_ref(
    client: Client, branch: str
) -> None:
    seen = _recorded_params(client)
    resp = client.post("/sandbox/runtime", params=_query(repo_id=MONOREPO, branch=branch))
    assert resp.status_code == 422, resp.text
    assert seen == []


# --- Cn5: accounts named after stable ids --------------------------------------------


def test_forge_and_coder_accounts_are_named_after_the_users_id(client: Client) -> None:
    """A display name is the user's to choose: an account named after one could
    be taken first by someone else (a denial of service)."""
    usernames = []
    seen = _recorded_params(client)
    for user in ("member", "both"):
        client.as_user(user)
        resp = client.post("/git-token", json={"workspace_id": WS, "repo_id": MONOREPO})
        assert resp.status_code == 200, resp.text
        usernames.append(resp.json()["username"])
    assert usernames == [account_username("member"), account_username("both")]
    assert all(name.startswith("u-") and "member" not in name for name in usernames)
    client.as_user("member").provision()
    sidecar = next(iter(client.session._envs)).sidecar_base
    assert sidecar.startswith(f"http://coder-{account_username('member')}-dev:")
    assert seen


# --- B9: the office branches of another workspace in the shared repository ----------


@pytest.fixture
def office_branches(client: Client) -> Client:
    with as_service_account("engine"):
        for branch in ("documents/ws-2/secret", "documents/ws-1/ours", "sheets/ws-2/plan"):
            client.source_control.create_branch(repo_id=MONOREPO, name=branch, from_ref="main")
    return client


@pytest.mark.parametrize("branch", ["documents/ws-2/secret", "sheets/ws-2/plan"])
def test_the_code_routes_keep_to_the_office_branches_of_their_workspace(
    office_branches: Client, branch: str
) -> None:
    client = office_branches
    assert client.get("/repo-file", params=_query(path="README.md", ref=branch)).status_code == 404
    assert client.get("/repo-contents", params=_query(ref=branch)).status_code == 404
    assert client.get("/repo-commits", params=_query(ref=branch)).status_code == 404
    assert client.delete("/branches", params=_query(name=branch)).status_code == 404
    names = [b["name"] for b in client.get("/branches", params=_query()).json()]
    assert branch not in names
    with as_service_account("engine"):
        kept = [b.name for b in client.source_control.list_branches(repo_id=MONOREPO)]
    assert branch in kept


def test_the_code_routes_serve_the_office_branches_of_their_own_workspace(
    office_branches: Client,
) -> None:
    client = office_branches
    resp = client.get("/repo-file", params=_query(path="README.md", ref="documents/ws-1/ours"))
    assert resp.status_code == 200, resp.text
    names = [b["name"] for b in client.get("/branches", params=_query()).json()]
    assert "documents/ws-1/ours" in names


# --- review round 1 ------------------------------------------------------------------


def test_a_deactivated_or_deleted_account_loses_its_forge_access(client: Client) -> None:
    """No mint follows a deactivation: what the person holds ends at once."""
    resp = client.post("/git-token", json={"workspace_id": WS, "repo_id": MONOREPO})
    token = resp.json()["token"]
    forge_access.end_access(
        principal_of(client.nexus, "member"), source_control=client.source_control
    )
    assert not client.source_control.adapter.token_reaches(token, MONOREPO)
    assert account_username("member") not in client.collaborators(MONOREPO)


def test_an_account_that_ends_runs_the_forge_follower() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.accounts.service import (
        ACCESS_ENDED_FOLLOWERS,
    )

    assert forge_access.end_after_access_ends in ACCESS_ENDED_FOLLOWERS


def test_the_token_sweep_runs_as_the_platform(client: Client) -> None:
    from naas_abi_core.engine.call_context import current_call_context

    seen = []

    class _Recording:
        def sweep_git_tokens(self) -> int:
            seen.append(current_call_context().principal.id)
            return 3

    assert forge_access.sweep(source_control=_Recording()) == 3
    assert seen == ["api"]


@pytest.mark.parametrize(
    "ref",
    [
        "refs/heads/documents/ws-2/secret",
        "heads/documents/ws-2/secret",
        "refs/remotes/origin/documents/ws-2/secret",
    ],
)
def test_a_full_ref_name_does_not_reach_another_workspaces_office_branch(
    office_branches: Client, ref: str
) -> None:
    client = office_branches
    assert client.get("/repo-file", params=_query(path="README.md", ref=ref)).status_code == 404
    assert client.get("/repo-commits", params=_query(ref=ref)).status_code == 404


def _office_environment(client: Client, *, user: str = "member") -> str:
    """An office runtime of ``user`` (documents), as the documents service records it."""
    base = f"http://coder-{account_username(user)}-s-abc123-deck:8378"
    client.session._envs.append(
        CodingEnvironmentModel(
            id="env-office",
            workspace_id=WS,
            user_id=user,
            repo_id=MONOREPO,
            label=f"documents/{WS}/deck",
            sidecar_base=base,
            sidecar_secret="s",
        )
    )
    return base


def test_an_office_runtime_gets_its_token_without_the_code_feature() -> None:
    """A documents runtime asks for the office project's right, not WriteCode."""
    with code_iam(without_code=("member",)) as nexus:
        client = Client(nexus)
        from naas_abi_core.engine.call_context import use_call_context

        # The office runtime route makes the person's forge account first.
        with use_call_context(forge_access.acting_for(principal_of(nexus, "member"))):
            client.source_control.ensure_user(
                email="member@example.com", username=account_username("member")
            )
        base = _office_environment(client)
        resp = _git_credential(client, base)
        assert resp.status_code == 200, resp.text


def test_an_office_runtime_refused_keeps_the_persons_other_tokens(client: Client) -> None:
    laptop = client.post("/git-token", json={"workspace_id": WS, "repo_id": MONOREPO}).json()
    base = _office_environment(client)
    h = IAMHarness(client.iam)
    record = h.admin("ensure_user", LEGACY_NEXUS_ISSUER, "member")
    h.grant(
        record.id,
        statement(
            "Deny",
            ["nexus:EnsureProjectRuntime"],
            [f"{WS_CONTAINER}/nexus:project/documents/*"],
        ),
    )
    assert _git_credential(client, base).status_code in (403, 404)
    assert client.source_control.adapter.token_reaches(laptop["token"], MONOREPO)


def test_a_restart_after_the_account_rename_moves_the_agent_to_the_new_sidecar(
    client: Client,
) -> None:
    """Cn5 renames the Coder account: its next build names the container
    ``coder-<account>-<name>``. The start that makes it gives the agent a key
    bound to the new sidecar and records it."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.auth import credentials

    env = client.provision()
    row = next(e for e in client.session._envs if e.id == env["id"])
    expected = row.sidecar_base
    old = "http://coder-member-dev:8378"
    row.sidecar_base = old
    started: list[dict] = []
    real_start = client.environments.start

    def start(**kwargs):
        started.append(dict(kwargs.get("params") or {}))
        return real_start(**kwargs)

    client.environments.start = start  # type: ignore[method-assign]
    client.post(f"/{env['id']}/stop", params=_query())
    resp = client.post(f"/{env['id']}/start", params=_query())
    assert resp.status_code == 200, resp.text
    assert row.sidecar_base == expected
    (params,) = started
    found = asyncio.run(credentials.bearer_credential(params["abi_token"]))
    assert found is not None and found.resource == expected
    # A start with the right name changes nothing.
    started.clear()
    client.post(f"/{env['id']}/start", params=_query())
    assert "abi_token" not in started[0]


# --- review round 2 ------------------------------------------------------------------


def _renamed(client: Client) -> tuple[dict, object, str, str]:
    """An environment recorded under its sidecar URL of before the rename,
    stopped, with the agent key it held then."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.coding_environment import agent_credentials

    env = client.provision()
    row = next(e for e in client.session._envs if e.id == env["id"])
    old = "http://coder-member-dev:8378"
    row.sidecar_base = old
    old_key = agent_credentials.mint_agent_key(
        user_id="member", workspace_id=WS, sidecar_base=old, label="dev"
    )
    del asyncio
    client.post(f"/{env['id']}/stop", params=_query())
    return env, row, old, old_key


def test_a_start_that_fails_moves_nothing(client: Client) -> None:
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
    from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
        ProvisionFailedError,
    )

    env, row, old, old_key = _renamed(client)
    given: list[dict] = []

    def failing_start(**kwargs):
        given.append(dict(kwargs.get("params") or {}))
        raise ProvisionFailedError("the build failed")

    client.environments.start = failing_start  # type: ignore[method-assign]
    resp = client.post(f"/{env['id']}/start", params=_query())
    assert resp.status_code == 502, resp.text
    assert row.sidecar_base == old
    assert asyncio.run(credentials.bearer_credential(old_key)) is not None
    (params,) = given
    assert asyncio.run(credentials.bearer_credential(params["abi_token"])) is None


def test_a_start_of_a_running_workspace_moves_nothing(client: Client) -> None:
    env, row, old, _ = _renamed(client)
    client.post(f"/{env['id']}/start", params=_query())  # running again, renamed
    row.sidecar_base = old
    started: list[dict] = []
    real_start = client.environments.start

    def start(**kwargs):
        started.append(dict(kwargs.get("params") or {}))
        return real_start(**kwargs)

    client.environments.start = start  # type: ignore[method-assign]
    assert client.post(f"/{env['id']}/start", params=_query()).status_code == 200
    assert row.sidecar_base == old and "abi_token" not in started[0]


def test_a_rename_not_recorded_keeps_the_old_key(client: Client) -> None:
    """The commit after the start fails: the URL stays the old one, and so does
    its key; the next start moves them."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.auth import credentials

    env, row, old, old_key = _renamed(client)

    async def failing_commit() -> None:
        raise RuntimeError("database down")

    client.session.commit = failing_commit  # type: ignore[method-assign]
    assert client.post(f"/{env['id']}/start", params=_query()).status_code == 200
    assert row.sidecar_base == old
    assert asyncio.run(credentials.bearer_credential(old_key)) is not None


def test_ending_access_over_nats_is_the_owners(client: Client) -> None:
    class _Facade:
        def end_forge_access(self, *, principal_id: str) -> list[str]:
            raise NotImplementedError("end_forge_access is the owner's")

    assert forge_access.end_access("p-1", source_control=_Facade()) == []


# --- review round 3 ------------------------------------------------------------------


def test_a_start_from_the_error_phase_moves_the_agent_too(client: Client) -> None:
    """A start from ``error`` builds as one from ``stopped`` does."""
    env, row, old, _ = _renamed(client)
    client.environments.adapter._workspaces[env["id"]]["phase"] = "error"  # type: ignore[attr-defined]
    started: list[dict] = []
    real_start = client.environments.start

    def start(**kwargs):
        started.append(dict(kwargs.get("params") or {}))
        return real_start(**kwargs)

    client.environments.start = start  # type: ignore[method-assign]
    assert client.post(f"/{env['id']}/start", params=_query()).status_code == 200
    assert row.sidecar_base != old and "abi_token" in started[0]


# --- review round 5 ------------------------------------------------------------------


@pytest.mark.parametrize("path", ["revoke", "drop_scope", "drop_org"])
def test_every_membership_path_that_ends_access_ends_forge_access(
    client: Client, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """A role detached in a workspace whose people are not groups, and a
    workspace deleted, end the person's forge access at once, as a grouped
    change does."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS

    monkeypatch.setattr(forge_access, "_engine_source_control", lambda: client.source_control)
    token = client.post("/git-token", json={"workspace_id": WS, "repo_id": MONOREPO}).json()[
        "token"
    ]
    adapter = client.source_control.adapter
    assert adapter.token_reaches(token, MONOREPO)
    if path == "revoke":
        assert asyncio.run(MEMBERSHIPS.revoke("member", WS_CONTAINER))
    elif path == "drop_scope":
        asyncio.run(MEMBERSHIPS.drop_scope("org-1", WS))
    else:
        # The organization goes with its workspaces: their people are followed.
        asyncio.run(MEMBERSHIPS.drop_scope("org-1", None))
    assert not adapter.token_reaches(token, MONOREPO)


def test_a_restart_that_builds_sends_the_clone_url_with_no_credential(client: Client) -> None:
    """Coder keeps a parameter's last value: a workspace provisioned before kept
    a clone URL with a token in it, which the next build would use again."""
    env = client.provision()
    client.post(f"/{env['id']}/stop", params=_query())
    started: list[dict] = []
    real_start = client.environments.start

    def start(**kwargs):
        started.append(dict(kwargs.get("params") or {}))
        return real_start(**kwargs)

    client.environments.start = start  # type: ignore[method-assign]
    assert client.post(f"/{env['id']}/start", params=_query()).status_code == 200
    (params,) = started
    assert params["repo_url"].endswith(f"/{MONOREPO}.git")
    assert "@" not in params["repo_url"]


# --- review round 6 ------------------------------------------------------------------


def test_a_restart_goes_on_when_the_forge_does_not_answer(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The start does not need the forge: no clone URL is sent (never a guessed
    one), and Coder starts the workspace."""
    from naas_abi_core.services.source_control.SourceControlPorts import SourceControlError

    env = client.provision()
    client.post(f"/{env['id']}/stop", params=_query())

    def forge_down():
        raise SourceControlError("Forgejo did not answer", status=503)

    monkeypatch.setattr(client.source_control, "list_repos", forge_down)
    started: list[dict] = []
    real_start = client.environments.start

    def start(**kwargs):
        started.append(dict(kwargs.get("params") or {}))
        return real_start(**kwargs)

    client.environments.start = start  # type: ignore[method-assign]
    resp = client.post(f"/{env['id']}/start", params=_query())
    assert resp.status_code == 200, resp.text
    assert "repo_url" not in started[0]


# --- security review: pull refs on the shared repository --------------------------

_PULL_REFS = ["refs/pull/1/head", "pull/1/head", "pull/1", "refs/pull/1/merge"]


@pytest.mark.parametrize("ref", _PULL_REFS)
def test_no_code_route_reads_or_copies_a_pull_request_ref_of_the_shared_repository(
    client: Client, monkeypatch, ref: str
) -> None:
    """A viewer of one workspace must not read another workspace's office
    proposal by its pull number, nor copy it into a branch."""
    calls = _spy(client, monkeypatch)
    client.as_user("viewer")
    responses = [
        client.get("/repo-file", params=_query(path="README.md", ref=ref)),
        client.get("/repo-contents", params=_query(ref=ref)),
        client.get("/repo-commits", params=_query(ref=ref)),
    ]
    client.as_user("member")
    responses.append(
        client.post("/branches", json={"workspace_id": WS, "name": "copy", "source_branch": ref})
    )
    responses.append(
        client.post(
            "",
            json={
                "workspace_id": WS,
                "name": "dev",
                "template_id": "tmpl-default",
                "source_branch": ref,
            },
        )
    )
    responses.append(client.post("/sandbox/runtime", params=_query(repo_id=MONOREPO, branch=ref)))
    assert [r.status_code for r in responses] == [404] * len(responses), [
        (r.status_code, r.text) for r in responses
    ]
    assert calls == []


# --- review round 8: branches outside the office namespaces stay -----------------


def test_a_branch_named_under_a_git_namespace_is_listed_and_read(client: Client) -> None:
    with as_service_account("engine"):
        client.source_control.create_branch(
            repo_id=MONOREPO, name="changes/new-api", from_ref="main"
        )
    names = [b["name"] for b in client.get("/branches", params=_query()).json()]
    assert "changes/new-api" in names
    for ref in ("changes/new-api", "refs/heads/changes/new-api"):
        resp = client.get("/repo-file", params=_query(path="README.md", ref=ref))
        assert resp.status_code == 200, (ref, resp.text)


@pytest.mark.parametrize(
    "ref", ["ORIG_HEAD", "refs/remotes/origin/pull/1/head", "Pull/1/head", "0123456"]
)
def test_a_ref_that_is_no_branch_is_not_read_on_the_shared_repository(
    client: Client, monkeypatch, ref: str
) -> None:
    calls = _spy(client, monkeypatch)
    assert client.get("/repo-file", params=_query(path="README.md", ref=ref)).status_code == 404
    assert client.get("/repo-commits", params=_query(ref=ref)).status_code == 404
    assert calls == []


# --- review round 9: names passed on ------------------------------------------------


def test_a_branch_of_the_shared_repository_is_read_at_its_commit(
    client: Client, monkeypatch
) -> None:
    """The forge gets the branch's commit id, never a short name it could read
    as another ref (``refs/<name>`` before ``refs/heads/<name>``)."""
    with as_service_account("engine"):
        branch = client.source_control.create_branch(
            repo_id=MONOREPO, name="feature/read", from_ref="main"
        )
    refs: list[str | None] = []
    adapter = client.source_control.adapter
    real = adapter.get_file

    def get_file(**kwargs):
        refs.append(kwargs.get("ref"))
        return real(**kwargs)

    monkeypatch.setattr(adapter, "get_file", get_file)
    resp = client.get("/repo-file", params=_query(path="README.md", ref="feature/read"))
    assert resp.status_code == 200, resp.text
    assert refs == [branch.commit_sha]


@pytest.mark.parametrize("name", ["pull/1/head", "notes/x", "ORIG_HEAD", "heads/x"])
def test_no_new_branch_takes_a_name_git_reads_elsewhere(client: Client, name: str) -> None:
    resp = client.post(
        "/branches", json={"workspace_id": WS, "name": name, "source_branch": "main"}
    )
    assert 400 <= resp.status_code < 500, resp.text
    names = [b["name"] for b in client.get("/branches", params=_query()).json()]
    assert name not in names


def test_a_branch_is_deleted_by_its_full_name(client: Client) -> None:
    with as_service_account("engine"):
        client.source_control.create_branch(repo_id=MONOREPO, name="feature/gone", from_ref="main")
    resp = client.delete("/branches", params=_query(name="refs/heads/feature/gone"))
    assert resp.status_code in (200, 204), resp.text
    names = [b["name"] for b in client.get("/branches", params=_query()).json()]
    assert "feature/gone" not in names
