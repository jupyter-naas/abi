"""The code-review routes, driven through the real router with a real IAM.

Every route names a workspace and a repository, and the repository must belong
to that workspace: a member of one workspace never acts on another's.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.code_review.adapters.primary import (
    code_review__primary_adapter__FastAPI as cr,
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

REPO = "org/monorepo"
WS = "ws-1"
THEIRS = "org/theirs"


class Client:
    """A TestClient of the router; ``as_user`` picks who signs in."""

    def __init__(self, nexus: NexusIam) -> None:
        self.nexus = nexus
        self.iam = nexus.iam
        _, self.service = kernel_services(nexus)
        place_repo(nexus, self.service, REPO, WS)
        place_repo(nexus, self.service, THEIRS, "ws-2")
        self._holder = {"user": "member"}
        app = FastAPI()
        app.include_router(cr.router, prefix="/code-review")
        app.add_middleware(AsUser, nexus=nexus, holder=self._holder)
        app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
            id=self._holder["user"],
            email=f"{self._holder['user']}@example.com",
            name=self._holder["user"].title(),
        )
        app.dependency_overrides[cr._get_source_control_service] = lambda: self.service
        app.dependency_overrides[guard_api.get_iam] = lambda: self.iam
        self.http = TestClient(app)

    def as_user(self, user_id: str) -> Client:
        self._holder["user"] = user_id
        return self

    def request(self, method: str, path: str, **kwargs):
        return self.http.request(method, f"/code-review{path}", **kwargs)

    def get(self, path: str, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs):
        return self.request("POST", path, **kwargs)


@pytest.fixture
def client() -> Iterator[Client]:
    with code_iam() as nexus:
        yield Client(nexus)


def _params(repo: str = REPO, workspace: str = WS, **extra) -> dict:
    return {"workspace_id": workspace, "repo_id": repo, **extra}


def _body(repo: str = REPO, workspace: str = WS, **extra) -> dict:
    return {"workspace_id": workspace, "repo_id": repo, **extra}


def _open_proposal(client: Client, branch: str = "feat", repo: str = REPO) -> int:
    resp = client.post("/branches", json=_body(repo, name=branch, from_ref="main"))
    assert resp.status_code == 200, resp.text
    resp = client.post(
        "/proposals",
        json=_body(
            repo,
            title="Add feature",
            source_branch=branch,
            target_branch="main",
        ),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["number"]


# --- the review flow, as a member ---------------------------------------------------


def test_branch_proposal_review_merge(client: Client) -> None:
    number = _open_proposal(client)
    resp = client.get("/proposals", params=_params())
    assert any(p["number"] == number for p in resp.json())

    # Another member reviews: an author never approves their own proposal.
    resp = client.as_user("owner").post(
        "/proposal/review", json=_body(number=number, event="approved")
    )
    assert resp.json()["state"] == "approved"

    resp = client.as_user("member").post("/proposal/merge", json=_body(number=number))
    assert resp.status_code == 200, resp.text
    assert resp.json()["merged"] is True

    resp = client.get("/proposal", params=_params(number=number))
    assert resp.json()["state"] == "merged"


def test_proposal_reviews_and_commits_endpoints(client: Client) -> None:
    number = _open_proposal(client, "feat3")
    assert client.get("/proposal/reviews", params=_params(number=number)).json() == []
    client.as_user("owner").post(
        "/proposal/review", json=_body(number=number, event="approved", body="lgtm")
    )
    reviews = client.get("/proposal/reviews", params=_params(number=number)).json()
    assert len(reviews) == 1
    assert reviews[0]["state"] == "approved"
    assert reviews[0]["body"] == "lgtm"

    commits = client.get("/proposal/commits", params=_params(number=number))
    assert commits.status_code == 200, commits.text
    assert isinstance(commits.json(), list)


def test_comments_diff_and_checks(client: Client) -> None:
    number = _open_proposal(client, "feat4")
    resp = client.post("/proposal/comments", json=_body(number=number, body="looks good"))
    assert resp.status_code == 200, resp.text
    comments = client.get("/proposal/comments", params=_params(number=number)).json()
    assert [c["body"] for c in comments] == ["looks good"]
    assert client.get("/proposal/diff", params=_params(number=number)).status_code == 200
    assert client.get("/proposal/checks", params=_params(number=number)).status_code == 200


def test_actions_runs_endpoint(client: Client) -> None:
    resp = client.get("/actions/runs", params=_params())
    assert resp.status_code == 200, resp.text
    assert isinstance(resp.json(), list)


def test_merge_blocked_until_approved(client: Client) -> None:
    client.service.set_branch_protection(
        repo_id=REPO, branch="main", required_approvals=1, required_checks=[]
    )
    number = _open_proposal(client, "feat2")
    blocked = client.post("/proposal/merge", json=_body(number=number))
    assert blocked.status_code == 422, blocked.text

    client.as_user("owner").post("/proposal/review", json=_body(number=number, event="approved"))
    merged = client.as_user("member").post("/proposal/merge", json=_body(number=number))
    assert merged.status_code == 200, merged.text
    assert merged.json()["merged"] is True


def test_repo_not_found(client: Client) -> None:
    resp = client.get("/branches", params=_params("org/missing"))
    assert resp.status_code == 404


# --- a workspace never acts on another workspace's repository -----------------------


def _routes(repo: str, workspace: str, number: int = 1):
    """Every route of the router, aimed at ``repo`` through ``workspace``."""
    query = _params(repo, workspace)
    on_proposal = _params(repo, workspace, number=number)
    body = _body(repo, workspace)
    return [
        ("GET", "/branches", {"params": query}),
        ("POST", "/branches", {"json": {**body, "name": "x", "from_ref": "main"}}),
        ("GET", "/proposals", {"params": query}),
        (
            "POST",
            "/proposals",
            {
                "json": {
                    **body,
                    "title": "t",
                    "source_branch": "x",
                    "target_branch": "main",
                }
            },
        ),
        ("GET", "/proposal", {"params": on_proposal}),
        ("GET", "/proposal/diff", {"params": on_proposal}),
        ("GET", "/proposal/commits", {"params": on_proposal}),
        ("GET", "/proposal/comments", {"params": on_proposal}),
        ("POST", "/proposal/comments", {"json": {**body, "number": number, "body": "c"}}),
        ("GET", "/proposal/reviews", {"params": on_proposal}),
        (
            "POST",
            "/proposal/review",
            {"json": {**body, "number": number, "event": "approved"}},
        ),
        ("GET", "/proposal/checks", {"params": on_proposal}),
        ("POST", "/proposal/merge", {"json": {**body, "number": number}}),
        ("GET", "/actions/runs", {"params": query}),
    ]


def test_every_route_of_the_router_is_covered_by_the_table(client: Client) -> None:
    from fastapi.routing import APIRoute

    declared = {
        (method, f"{route.path}")
        for route in cr.router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    covered = {(method, path) for method, path, _ in _routes(REPO, WS)}
    assert declared == covered


@pytest.mark.parametrize("user", ["member", "both", "other"])
def test_no_route_reaches_a_repository_of_another_workspace(client: Client, user: str) -> None:
    """``both`` is a member of each workspace, ``other`` of ``ws-2`` only: asking
    ``ws-2`` for ``ws-1``'s repository, or ``ws-1`` for ``ws-2``'s, finds nothing,
    whatever the roles of the user reach."""
    client.as_user(user)
    workspace = "ws-2" if user == "other" else WS
    foreign = REPO if user == "other" else THEIRS
    for method, path, kwargs in _routes(foreign, workspace):
        resp = client.request(method, path, **kwargs)
        assert resp.status_code == 404, (method, path, resp.status_code, resp.text)


def test_a_member_of_both_workspaces_may_use_each_repository_through_its_own(
    client: Client,
) -> None:
    client.as_user("both")
    assert client.get("/branches", params=_params(REPO, "ws-1")).status_code == 200
    assert client.get("/branches", params=_params(THEIRS, "ws-2")).status_code == 200


def test_nothing_was_written_to_the_other_workspaces_repository(client: Client) -> None:
    client.as_user("both")
    for method, path, kwargs in _routes(THEIRS, WS):
        if method == "POST":
            client.request(method, path, **kwargs)
    with as_service_account("engine"):
        branches = [b.name for b in client.service.list_branches(repo_id=THEIRS)]
        proposals = client.service.list_proposals(repo_id=THEIRS, state="all")
    assert branches == ["main"]
    assert proposals == []


# --- roles --------------------------------------------------------------------------


def _reads() -> list[tuple[str, str, dict]]:
    return [r for r in _routes(REPO, WS) if r[0] == "GET"]


def _writes() -> list[tuple[str, str, dict]]:
    return [r for r in _routes(REPO, WS) if r[0] != "GET"]


@pytest.mark.parametrize(("method", "path", "kwargs"), _reads())
def test_a_viewer_reads(client: Client, method: str, path: str, kwargs: dict) -> None:
    number = _open_proposal(client)
    client.as_user("viewer")
    kwargs = {**kwargs, "params": {**kwargs["params"], "number": number}}
    resp = client.request(method, path, **kwargs)
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize(("method", "path", "kwargs"), _writes())
def test_a_viewer_cannot_write(client: Client, method: str, path: str, kwargs: dict) -> None:
    client.as_user("viewer")
    resp = client.request(method, path, **kwargs)
    assert resp.status_code == 403, resp.text


@pytest.mark.parametrize(("method", "path", "kwargs"), [*_reads(), *_writes()])
def test_a_stranger_is_refused_everywhere(
    client: Client, method: str, path: str, kwargs: dict
) -> None:
    client.as_user("stranger")
    resp = client.request(method, path, **kwargs)
    assert resp.status_code == 403, resp.text
    assert "access to this workspace" in resp.json()["detail"]


@pytest.mark.parametrize("user", ["owner", "admin", "member"])
def test_members_and_up_write(client: Client, user: str) -> None:
    client.as_user(user)
    number = _open_proposal(client, f"by-{user}")
    resp = client.post("/proposal/comments", json=_body(number=number, body="c"))
    assert resp.status_code == 200, resp.text


def test_the_section_is_refused_to_a_role_whose_feature_is_off() -> None:
    with code_iam(without_code=("member", "viewer")) as nexus:
        client = Client(nexus)
        for user in ("member", "viewer"):
            client.as_user(user)
            resp = client.get("/branches", params=_params())
            assert resp.status_code == 403, user
            assert "feature" in resp.json()["detail"]
            resp = client.post("/branches", json=_body(name="off", from_ref="main"))
            assert resp.status_code == 403, user
        client.as_user("admin")
        assert client.get("/branches", params=_params()).status_code == 200


def test_a_user_iam_denies_the_action_is_refused_whatever_the_route_says(
    client: Client,
) -> None:
    """The kernel decides on the repository too: an explicit deny of ``Merge`` is
    a 403, not a 500, even though the workspace and role allow the route."""
    number = _open_proposal(client)
    client.as_user("owner").post("/proposal/review", json=_body(number=number, event="approved"))
    client.as_user("member")
    h = IAMHarness(client.iam)
    record = h.admin("ensure_user", LEGACY_NEXUS_ISSUER, "member")
    h.grant(
        record.id,
        statement(
            "Deny",
            ["source_control:Merge"],
            [f"{workspace_container('org-1', WS)}/source_control:*"],
        ),
    )
    resp = client.post("/proposal/merge", json=_body(number=number))
    assert resp.status_code == 403, resp.text


# --- C5: the forge records the real author and reviewer ------------------------------


def test_an_author_cannot_approve_their_own_proposal(client: Client) -> None:
    number = _open_proposal(client, "self")
    resp = client.post("/proposal/review", json=_body(number=number, event="approved"))
    assert resp.status_code == 403, resp.text
    assert client.get("/proposal/reviews", params=_params(number=number)).json() == []


def test_a_proposal_and_its_review_are_recorded_under_their_forge_users(
    client: Client,
) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.coding_environment.accounts import (
        account_username,
    )

    number = _open_proposal(client, "recorded")
    proposal = client.get("/proposal", params=_params(number=number)).json()
    assert proposal["author"] == account_username("member")
    resp = client.as_user("owner").post(
        "/proposal/review", json=_body(number=number, event="approved")
    )
    assert resp.status_code == 200, resp.text
    (review,) = client.get("/proposal/reviews", params=_params(number=number)).json()
    assert review["author"] == account_username("owner")


def test_an_author_cannot_merge_on_their_own_approval_alone(client: Client) -> None:
    client.service.set_branch_protection(
        repo_id=REPO, branch="main", required_approvals=1, required_checks=[]
    )
    number = _open_proposal(client, "alone")
    # An approval the forge holds in the author's name (one made before as the
    # forge's administrator would have counted).
    client.service.adapter.submit_review(
        repo_id=REPO,
        number=number,
        event="approved",
        actor=client.service.adapter.find_user(external_id=principal_of(client.nexus, "member")),
    )
    resp = client.post("/proposal/merge", json=_body(number=number))
    assert resp.status_code == 422, resp.text


# --- review round 1 ------------------------------------------------------------------


def test_a_member_who_is_no_forge_collaborator_reviews_as_themself(client: Client) -> None:
    """As the person, the forge sees only what it shares with them: the route
    grants the write IAM allows before it acts."""
    from naas_abi.apps.nexus.apps.api.app.services.coding_environment.accounts import (
        account_username,
    )

    assert client.service.adapter.collaborators(REPO) == {}
    _open_proposal(client, "first-time")
    assert account_username("member") in client.service.adapter.collaborators(REPO)


@pytest.fixture
def shared(client: Client, monkeypatch: pytest.MonkeyPatch) -> Client:
    """``REPO`` as the deployment's shared repository, with office branches of
    two workspaces."""
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    monkeypatch.setattr(settings, "coding_repo_id", REPO)
    with as_service_account("engine"):
        for branch in ("documents/ws-2/secret", "documents/ws-1/ours"):
            client.service.create_branch(repo_id=REPO, name=branch, from_ref="main")
        client.service.create_proposal(
            repo_id=REPO,
            title="Theirs",
            body="",
            source_branch="documents/ws-2/secret",
            target_branch="main",
        )
    return client


def test_code_review_keeps_to_the_office_branches_of_its_workspace(shared: Client) -> None:
    client = shared
    names = [b["name"] for b in client.get("/branches", params=_params()).json()]
    assert "documents/ws-2/secret" not in names and "documents/ws-1/ours" in names
    proposals = client.get("/proposals", params=_params()).json()
    assert all(p["source_branch"] != "documents/ws-2/secret" for p in proposals)
    number = 1
    assert client.get("/proposal", params=_params(number=number)).status_code == 404
    assert client.get("/proposal/diff", params=_params(number=number)).status_code == 404
    for from_ref in ("documents/ws-2/secret", "refs/heads/documents/ws-2/secret"):
        resp = client.post("/branches", json=_body(name="copy", from_ref=from_ref))
        assert resp.status_code == 404, resp.text
    resp = client.post(
        "/proposals",
        json=_body(title="t", source_branch="documents/ws-2/secret", target_branch="main"),
    )
    assert resp.status_code == 404, resp.text


# --- review round 2 ------------------------------------------------------------------


def test_code_review_makes_no_one_a_collaborator_of_the_shared_repository(
    shared: Client,
) -> None:
    """A collaborator of the shared repository reads every workspace's office
    branches through the forge: a comment or a review never makes one."""
    client = shared
    with as_service_account("engine"):
        number = client.service.create_proposal(
            repo_id=REPO,
            title="Ours",
            body="",
            source_branch="documents/ws-1/ours",
            target_branch="main",
        ).number
    resp = client.post("/proposal/comments", json=_body(number=number, body="c"))
    assert resp.status_code == 403, resp.text
    assert "open a code environment" in resp.json()["detail"]
    assert client.service.adapter.collaborators(REPO) == {}


def test_workflow_runs_of_another_workspaces_office_branch_are_not_listed(
    shared: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from naas_abi_core.services.source_control.SourceControlPorts import WorkflowRun

    def run(branch: str) -> WorkflowRun:
        return WorkflowRun(
            id=1,
            name="CI",
            workflow_id="ci.yml",
            display_title=f"on {branch}",
            run_number=1,
            event="push",
            status="success",
            head_branch=branch,
            head_sha="sha",
            url="https://forge/runs/1",
        )

    monkeypatch.setattr(
        shared.service.adapter,
        "list_workflow_runs",
        lambda **_: [run("documents/ws-2/secret"), run("documents/ws-1/ours"), run("main")],
    )
    runs = shared.get("/actions/runs", params=_params()).json()
    assert [r["head_branch"] for r in runs] == ["documents/ws-1/ours", "main"]


# --- review round 3 ------------------------------------------------------------------


@pytest.mark.parametrize("error", ["ProposalNotFoundError", "BranchNotFoundError"])
def test_forgejo_not_sharing_the_shared_repository_is_said_plainly(
    shared: Client, monkeypatch: pytest.MonkeyPatch, error: str
) -> None:
    """As the person, Forgejo answers 404 on ``/pulls``: a missing proposal (or
    branch) for a repository it does not share with them."""
    from naas_abi_core.services.source_control import SourceControlPorts

    def refuse(**_):
        raise getattr(SourceControlPorts, error)("not found", status=404)

    monkeypatch.setattr(shared.service.adapter, "create_proposal", refuse)
    resp = shared.post(
        "/proposals",
        json=_body(title="t", source_branch="documents/ws-1/ours", target_branch="main"),
    )
    assert resp.status_code == 403, resp.text
    assert "open a code environment" in resp.json()["detail"]


def test_workflow_runs_of_pull_requests_are_not_listed_on_the_shared_repository(
    shared: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pull request run names its pull ref, not the office branch it came
    from: on the shared repository, such a run is never listed."""
    from naas_abi_core.services.source_control.SourceControlPorts import WorkflowRun

    def run(branch: str) -> WorkflowRun:
        return WorkflowRun(
            id=1,
            name="CI",
            workflow_id="ci.yml",
            display_title=f"on {branch}",
            run_number=1,
            event="pull_request",
            status="success",
            head_branch=branch,
            head_sha="sha",
            url="https://forge/runs/1",
        )

    monkeypatch.setattr(
        shared.service.adapter,
        "list_workflow_runs",
        lambda **_: [run("refs/pull/3/head"), run("#3"), run("pull/3/head"), run("main")],
    )
    runs = shared.get("/actions/runs", params=_params()).json()
    assert [r["head_branch"] for r in runs] == ["main"]


# --- security review: pull refs on the shared repository --------------------------


@pytest.mark.parametrize("ref", ["refs/pull/1/head", "pull/1/head", "pull/1", "refs/pull/1/merge"])
def test_code_review_copies_no_pull_request_ref_of_the_shared_repository(
    shared: Client, monkeypatch: pytest.MonkeyPatch, ref: str
) -> None:
    created: list[dict] = []
    real = shared.service.adapter.create_branch

    def create_branch(**kwargs):
        created.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(shared.service.adapter, "create_branch", create_branch)
    resp = shared.post("/branches", json=_body(name="copy", from_ref=ref))
    assert resp.status_code == 404, resp.text
    assert created == []


# --- review round 8: a proposal from a pull ref --------------------------------------


def test_a_proposal_whose_source_is_its_pull_ref_is_judged_by_its_target(
    shared: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Forgejo gives ``refs/pull/<n>/head`` as the source of an AGit proposal,
    or of one whose fork is gone: it is served by its target branch."""
    from dataclasses import replace

    with as_service_account("engine"):
        number = shared.service.create_proposal(
            repo_id=REPO,
            title="AGit",
            body="",
            source_branch="documents/ws-1/ours",
            target_branch="main",
        ).number
    real = shared.service.adapter.get_proposal
    real_list = shared.service.adapter.list_proposals

    def pull_ref(proposal):
        if proposal.number == number:
            return replace(proposal, source_branch=f"refs/pull/{number}/head")
        return proposal

    monkeypatch.setattr(shared.service.adapter, "get_proposal", lambda **kw: pull_ref(real(**kw)))
    monkeypatch.setattr(
        shared.service.adapter,
        "list_proposals",
        lambda **kw: [pull_ref(p) for p in real_list(**kw)],
    )
    assert shared.get("/proposal", params=_params(number=number)).status_code == 200
    listed = [p["number"] for p in shared.get("/proposals", params=_params()).json()]
    assert number in listed


def test_code_review_lists_a_branch_named_under_a_git_namespace(shared: Client) -> None:
    with as_service_account("engine"):
        shared.service.create_branch(repo_id=REPO, name="changes/new-api", from_ref="main")
    names = [b["name"] for b in shared.get("/branches", params=_params()).json()]
    assert "changes/new-api" in names


# --- review round 9: a proposal's ends are branches -------------------------------


def test_a_proposal_from_or_into_a_commit_id_is_refused(shared: Client) -> None:
    full_id = "0123456789abcdef0123456789abcdef01234567"
    for source, target in ((full_id, "main"), ("main", full_id)):
        resp = shared.post(
            "/proposals",
            json=_body(title="t", body="", source_branch=source, target_branch=target),
        )
        assert resp.status_code == 404, resp.text


def test_code_review_creates_no_branch_named_like_a_pull_ref(shared: Client) -> None:
    resp = shared.post("/branches", json=_body(name="pull/1/head", from_ref="main"))
    assert 400 <= resp.status_code < 500, resp.text
