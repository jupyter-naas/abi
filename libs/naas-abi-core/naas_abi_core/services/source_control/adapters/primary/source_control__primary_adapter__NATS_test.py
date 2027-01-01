"""Unit tests for SourceControlPrimaryAdapterNATS's auth/dispatch/error-mapping.

None of these need a real NATS server: each handler is invoked directly
against a minimal fake ``Request`` that records whatever gets passed to
``respond``, matching the "test the handler logic directly" option called
out for this adapter (see object_storage's identical pattern).
"""

import asyncio
from collections.abc import Sequence

import pytest
from google.protobuf.message import Message
from naas_abi_core.engine.nats_test_tokens import OTHER_TOKENS, TEST_TOKENS
from naas_abi_core.proto.source_control.v1 import source_control_pb2
from naas_abi_core.services.source_control.adapters.primary.source_control__primary_adapter__NATS import (
    AUTH_HEADER,
    SUBJECT_PREFIX,
    SourceControlPrimaryAdapterNATS,
)
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
    _raise_for_error,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    PROPOSAL_OPEN,
    REVIEW_APPROVED,
    AccessDeniedError,
    Branch,
    BranchNameConflictError,
    BranchNotFoundError,
    Check,
    Collaborator,
    Comment,
    Commit,
    ContentEntry,
    Diff,
    DiffFile,
    FileContent,
    FileWrite,
    ForgeUser,
    GitToken,
    HeadMovedError,
    ISourceControlAdapter,
    MergeBlockedError,
    MergeConflictError,
    MergeResult,
    Proposal,
    ProposalHeadChangedError,
    ProposalMergedElsewhereError,
    ProposalMergedError,
    ProposalNotFoundError,
    ProposalTargetChangedError,
    Repo,
    RepoExistsError,
    RepoNotFoundError,
    RepoToken,
    Review,
    SourceControlError,
    ValidationError,
    WorkflowRun,
)

SECRET = TEST_TOKENS.verifier


class _FakeRequest:
    """Stands in for nats.micro.request.Request: same ``.data``/``.headers``
    surface, and ``respond`` just records the payload instead of publishing
    it anywhere."""

    def __init__(
        self,
        data: bytes,
        headers: dict[str, str] | None = None,
        subject: str = "abi.svc.source_control.v1.ensure_user",
    ) -> None:
        self.data = data
        self.headers = headers
        self.subject = subject
        self.responses: list[bytes] = []

    async def respond(
        self, data: bytes = b"", headers: dict[str, str] | None = None
    ) -> None:
        self.responses.append(data)


class _StubAdapter(ISourceControlAdapter):
    """Minimal in-memory ISourceControlAdapter for driving the handlers.

    Not realistic (no real git, no real forge semantics) -- just enough
    bookkeeping to round-trip every method through the wire and to exercise
    RepoNotFoundError/ProposalNotFoundError/BranchNotFoundError/
    BranchNameConflictError/MergeBlockedError naturally.
    """

    def __init__(self) -> None:
        self.repos: dict[str, dict] = {}
        self.revoked: list[str] = []
        self._counter = 0

    def _next(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}-{self._counter}"

    def _repo(self, repo_id: str) -> dict:
        try:
            return self.repos[repo_id]
        except KeyError:
            raise RepoNotFoundError(f"{repo_id} not found") from None

    def _proposal(self, repo_id: str, number: int) -> dict:
        repo = self._repo(repo_id)
        try:
            return repo["proposals"][number]
        except KeyError:
            raise ProposalNotFoundError(f"{repo_id}#{number} not found") from None

    def _to_repo(self, record: dict) -> Repo:
        repo_id = f"{record['owner']}/{record['name']}"
        return Repo(
            id=record["id"],
            name=record["name"],
            owner=record["owner"],
            default_branch=record["default_branch"],
            clone_url=f"https://forge.test/{repo_id}.git",
            html_url=f"https://forge.test/{repo_id}",
            private=record["private"],
            empty=record["empty"],
        )

    def _to_proposal(self, record: dict) -> Proposal:
        approvals = sum(1 for r in record["reviews"] if r.state == REVIEW_APPROVED)
        return Proposal(
            id=record["id"],
            number=record["number"],
            title=record["title"],
            body=record["body"],
            state=record["state"],
            source_branch=record["source_branch"],
            target_branch=record["target_branch"],
            author=record["author"],
            mergeable=record["state"] == PROPOSAL_OPEN,
            approvals=approvals,
            html_url=f"https://forge.test/pr/{record['number']}",
            head_sha=record.get("head_sha"),
        )

    def ensure_user(
        self,
        *,
        external_id: str,
        email: str,
        username: str,
        vouched_email: bool = False,
    ) -> str:
        return self._next("user")

    def find_user(self, *, external_id: str) -> str | None:
        return None

    def create_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        if any(r.lower() == f"{owner}/{name}".lower() for r in self.repos):
            raise RepoExistsError(f"{owner}/{name} exists")
        return self.ensure_repo(
            owner=owner, name=name, private=private, auto_init=auto_init
        )

    def ensure_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        repo_id = f"{owner}/{name}"
        if repo_id not in self.repos:
            self.repos[repo_id] = {
                "id": self._next("repo"),
                "owner": owner,
                "name": name,
                "default_branch": "main" if auto_init else "",
                "branches": {"main": self._next("sha")} if auto_init else {},
                "proposals": {},
                "next_pr_number": 1,
                "protection": {},
                "private": private,
                "empty": not auto_init,
                "files": {},
                "collaborators": {},
            }
        return self._to_repo(self.repos[repo_id])

    def list_repos(self) -> list[Repo]:
        return [self._to_repo(r) for r in self.repos.values()]

    def delete_repo(self, *, repo_id: str) -> None:
        if repo_id not in self.repos:
            raise RepoNotFoundError(f"repo '{repo_id}' not found")
        del self.repos[repo_id]

    def add_collaborator(
        self, *, repo_id: str, username: str, permission: str = "write"
    ) -> None:
        self._repo(repo_id)["collaborators"][username] = permission

    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        self._repo(repo_id)["collaborators"].pop(username, None)

    def list_collaborators(self, *, repo_id: str) -> list[Collaborator]:
        held = self._repo(repo_id)["collaborators"]
        return [Collaborator(name, held[name], ("devs",)) for name in held]

    def list_forge_users(self) -> list[ForgeUser]:
        raise AssertionError("not an operation of the wire contract")

    def list_git_tokens(
        self, *, user_id: str, external_id: str | None = None
    ) -> list[str]:
        return ["abi-alice-1a2b"]

    def list_contents(
        self, *, repo_id: str, path: str = "", ref: str | None = None
    ) -> list[ContentEntry]:
        files = self._repo(repo_id)["files"]
        return [
            ContentEntry(
                name=p,
                path=p,
                type="file",
                size=len(c) if isinstance(c, bytes) else len(c.encode()),
            )
            for p, c in files.items()
        ]

    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent:
        files = self._repo(repo_id)["files"]
        if path not in files:
            raise RepoNotFoundError(f"{repo_id}:{path} not found")
        content = files[path]
        if isinstance(content, bytes):
            return FileContent(
                path=path,
                name=path,
                size=len(content),
                text=None,
                is_binary=True,
                data=content,
            )
        return FileContent(path=path, name=path, size=len(content), text=content)

    def upsert_file(
        self,
        *,
        repo_id: str,
        path: str,
        content: str | bytes,
        message: str,
        branch: str,
        author_name: str | None = None,
        author_email: str | None = None,
    ) -> Commit:
        repo = self._repo(repo_id)
        repo["files"][path] = content
        sha = self._next("sha")
        repo["branches"][branch] = sha
        return Commit(sha=sha, message=message, author=author_name or "stub")

    def upsert_files(
        self,
        *,
        repo_id: str,
        files: Sequence[FileWrite],
        message: str,
        branch: str,
        author_name: str | None = None,
        author_email: str | None = None,
        expected_head: str | None = None,
    ) -> Commit:
        repo = self._repo(repo_id)
        for file_write in files:
            repo["files"][file_write.path] = file_write.content
        sha = self._next("sha")
        repo["branches"][branch] = sha
        return Commit(sha=sha, message=message, author=author_name or "stub")

    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        self._repo(repo_id)
        return [Commit(sha="sha-1", message="init", author="stub")][:limit]

    def list_branches(self, *, repo_id: str) -> list[Branch]:
        repo = self._repo(repo_id)
        return [
            Branch(name=name, commit_sha=sha, protected=name in repo["protection"])
            for name, sha in repo["branches"].items()
        ]

    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        repo = self._repo(repo_id)
        if name in repo["branches"]:
            raise BranchNameConflictError(f"branch '{name}' already exists")
        sha = self._next("sha")
        repo["branches"][name] = sha
        return Branch(name=name, commit_sha=sha)

    def delete_branch(self, *, repo_id: str, name: str) -> None:
        repo = self._repo(repo_id)
        if name not in repo["branches"]:
            raise BranchNotFoundError(f"branch '{name}' not found")
        del repo["branches"][name]

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        self._repo(repo_id)
        return Diff(
            files=(DiffFile(path="a.py", status="modified", additions=1, deletions=1),)
        )

    def create_proposal(
        self,
        *,
        repo_id: str,
        title: str,
        body: str,
        source_branch: str,
        target_branch: str,
        reviewers: list[str] | None = None,
        as_user: str | None = None,
    ) -> Proposal:
        repo = self._repo(repo_id)
        number = repo["next_pr_number"]
        repo["next_pr_number"] += 1
        record = {
            "id": self._next("pr"),
            "number": number,
            "title": title,
            "body": body,
            "state": PROPOSAL_OPEN,
            "source_branch": source_branch,
            "target_branch": target_branch,
            "author": "stub",
            "head_sha": "c" * 40,
            "comments": [],
            "reviews": [],
        }
        repo["proposals"][number] = record
        return self._to_proposal(record)

    def list_proposals(self, *, repo_id: str, state: str = "open") -> list[Proposal]:
        repo = self._repo(repo_id)
        return [
            self._to_proposal(r)
            for r in repo["proposals"].values()
            if state == "all" or r["state"] == state
        ]

    def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
        return self._to_proposal(self._proposal(repo_id, number))

    def update_proposal(
        self,
        *,
        repo_id: str,
        number: int,
        state: str | None = None,
        target_branch: str | None = None,
        title: str | None = None,
        body: str | None = None,
    ) -> Proposal:
        record = self._proposal(repo_id, number)
        if record["state"] == "merged":
            raise ProposalMergedError(f"{repo_id}#{number} is merged")
        for key, value in (
            ("state", state),
            ("target_branch", target_branch),
            ("title", title),
            ("body", body),
        ):
            if value is not None:
                record[key] = value
        return self._to_proposal(record)

    def get_proposal_diff(self, *, repo_id: str, number: int) -> Diff:
        self._proposal(repo_id, number)
        return Diff(
            files=(DiffFile(path="a.py", status="modified", additions=2, deletions=0),)
        )

    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        self._proposal(repo_id, number)
        return [Commit(sha="sha-pr", message="pr commit", author="stub")]

    def list_comments(self, *, repo_id: str, number: int) -> list[Comment]:
        return list(self._proposal(repo_id, number)["comments"])

    def list_reviews(self, *, repo_id: str, number: int) -> list[Review]:
        return list(self._proposal(repo_id, number)["reviews"])

    def add_comment(
        self,
        *,
        repo_id: str,
        number: int,
        body: str,
        path: str | None = None,
        line: int | None = None,
    ) -> Comment:
        record = self._proposal(repo_id, number)
        comment = Comment(
            id=self._next("comment"), path=path, line=line, body=body, author="stub"
        )
        record["comments"].append(comment)
        return comment

    def submit_review(
        self, *, repo_id: str, number: int, event: str, body: str = ""
    ) -> Review:
        record = self._proposal(repo_id, number)
        state = REVIEW_APPROVED if event.upper() == "APPROVED" else "changes_requested"
        review = Review(id=self._next("review"), state=state, body=body, author="stub")
        record["reviews"].append(review)
        return review

    def list_checks(self, *, repo_id: str, number: int) -> list[Check]:
        self._proposal(repo_id, number)
        return [Check(name="ci", status="success")]

    def set_branch_protection(
        self,
        *,
        repo_id: str,
        branch: str,
        required_approvals: int | None = None,
        required_checks: list[str] | None = None,
        service_only: bool = False,
    ) -> None:
        repo = self._repo(repo_id)
        repo["protection"][branch] = {
            "required_approvals": required_approvals,
            "required_checks": required_checks,
            "service_only": service_only,
        }

    def merge(
        self,
        *,
        repo_id: str,
        number: int,
        method: str = "merge",
        head_sha: str | None = None,
        target_branch: str | None = None,
        as_user: str | None = None,
    ) -> MergeResult:
        repo = self._repo(repo_id)
        record = self._proposal(repo_id, number)
        if head_sha is not None and head_sha != record.get("head_sha"):
            raise ProposalHeadChangedError(f"{repo_id}#{number} moved", status=409)
        protection = repo["protection"].get(record["target_branch"])
        if protection is not None:
            approvals = sum(1 for r in record["reviews"] if r.state == REVIEW_APPROVED)
            if approvals < protection["required_approvals"]:
                raise MergeBlockedError(
                    f"merge blocked: {approvals}/{protection['required_approvals']} required approvals"
                )
        sha = self._next("sha")
        record["state"] = "merged"
        return MergeResult(merged=True, sha=sha, message="merged")

    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        self._repo(repo_id)
        return [
            WorkflowRun(
                id=1,
                name="CI",
                workflow_id="ci.yml",
                display_title="t",
                run_number=1,
                event="push",
                status="success",
                head_branch="main",
                head_sha="sha-1",
                url="https://forge.test/runs/1",
            )
        ][:limit]

    def mint_git_token(self, *, user_id: str, external_id: str | None = None) -> str:
        return self._next("git-token")

    def mint_revocable_git_token(
        self, *, user_id: str, external_id: str | None = None
    ) -> GitToken:
        return GitToken(name=self._next("abi-token"), token=self._next("git-token"))

    def revoke_git_token(
        self, *, user_id: str, name: str, external_id: str | None = None
    ) -> None:
        self.revoked.append(name)

    def mint_repo_token(
        self, *, repo_id: str, permission: str = "write", ttl_seconds: int = 3600
    ) -> RepoToken:
        self._repo(repo_id)
        self.minted = (repo_id, permission, ttl_seconds)
        return RepoToken(
            token=self._next("fake-repo-token"),
            username="x-access-token",
            expires_at="2026-12-01T13:00:00Z",
            permission=permission,
        )

    def revoke_repo_token(self, *, repo_id: str, token: str) -> None:
        self._repo(repo_id)
        self.repo_token_revoked = (repo_id, token)


def _valid_token() -> str:
    return TEST_TOKENS.token("api")


class _UseValidToken:
    """Sentinel distinguishing "no token argument given" from ``token=None``
    (no auth header at all) and ``token=""``/any string (an explicit header
    value, including an empty one)."""


_USE_VALID_TOKEN = _UseValidToken()


def _call(
    adapter: SourceControlPrimaryAdapterNATS,
    method: str,
    request: Message,
    response_cls: type[Message],
    *,
    token: str | None | _UseValidToken = _USE_VALID_TOKEN,
) -> Message:
    headers: dict[str, str] | None
    if isinstance(token, _UseValidToken):
        headers = {AUTH_HEADER: _valid_token()}
    elif token is None:
        headers = None
    else:
        headers = {AUTH_HEADER: token}
    fake = _FakeRequest(
        data=request.SerializeToString(),
        headers=headers,
        subject=f"{SUBJECT_PREFIX}.{method}",
    )
    asyncio.run(getattr(adapter, f"_handle_{method}")(fake))
    response = response_cls()
    response.ParseFromString(fake.responses[0])
    return response


# ---------------------------------------------------------------------------
# Auth.
# ---------------------------------------------------------------------------


def test_missing_token_returns_unauthenticated():
    adapter = SourceControlPrimaryAdapterNATS(_StubAdapter(), SECRET)
    response = _call(
        adapter,
        "ensure_user",
        source_control_pb2.EnsureUserRequest(
            external_id="x", email="a@b.c", username="alice"
        ),
        source_control_pb2.EnsureUserResponse,
        token=None,
    )
    assert response.HasField("error")
    assert response.error.code == "UNAUTHENTICATED"
    assert response.error.retryable is False


def test_empty_token_header_returns_unauthenticated():
    adapter = SourceControlPrimaryAdapterNATS(_StubAdapter(), SECRET)
    response = _call(
        adapter,
        "ensure_user",
        source_control_pb2.EnsureUserRequest(
            external_id="x", email="a@b.c", username="alice"
        ),
        source_control_pb2.EnsureUserResponse,
        token="",
    )
    assert response.error.code == "UNAUTHENTICATED"


def test_malformed_token_returns_unauthenticated():
    adapter = SourceControlPrimaryAdapterNATS(_StubAdapter(), SECRET)
    response = _call(
        adapter,
        "ensure_user",
        source_control_pb2.EnsureUserRequest(
            external_id="x", email="a@b.c", username="alice"
        ),
        source_control_pb2.EnsureUserResponse,
        token="not-a-jwt",
    )
    assert response.error.code == "UNAUTHENTICATED"


def test_token_signed_with_wrong_secret_returns_unauthenticated():
    adapter = SourceControlPrimaryAdapterNATS(_StubAdapter(), SECRET)
    wrong_secret_token = OTHER_TOKENS.token("api")
    response = _call(
        adapter,
        "ensure_user",
        source_control_pb2.EnsureUserRequest(
            external_id="x", email="a@b.c", username="alice"
        ),
        source_control_pb2.EnsureUserResponse,
        token=wrong_secret_token,
    )
    assert response.error.code == "UNAUTHENTICATED"


# ---------------------------------------------------------------------------
# Happy path -- at least one round trip per method (grouped where related).
# ---------------------------------------------------------------------------


def test_ensure_user_returns_user_id():
    adapter = SourceControlPrimaryAdapterNATS(_StubAdapter(), SECRET)
    response = _call(
        adapter,
        "ensure_user",
        source_control_pb2.EnsureUserRequest(
            external_id="x", email="a@b.c", username="alice"
        ),
        source_control_pb2.EnsureUserResponse,
    )
    assert not response.HasField("error")
    assert response.user_id


def test_ensure_repo_returns_repo():
    adapter = SourceControlPrimaryAdapterNATS(_StubAdapter(), SECRET)
    response = _call(
        adapter,
        "ensure_repo",
        source_control_pb2.EnsureRepoRequest(
            owner="alice", name="proj", private=True, auto_init=True
        ),
        source_control_pb2.EnsureRepoResponse,
    )
    assert not response.HasField("error")
    assert response.repo.owner == "alice"
    assert response.repo.name == "proj"
    assert response.repo.default_branch == "main"


def test_list_repos_returns_created_repos():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "list_repos",
        source_control_pb2.ListReposRequest(),
        source_control_pb2.ListReposResponse,
    )
    assert not response.HasField("error")
    assert len(response.repos.repos) == 1


def test_the_forge_and_full_ids_reach_the_service_that_routes_them():
    from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
        InMemoryAdapter,
    )
    from naas_abi_core.services.source_control.SourceControlService import (
        SourceControlService,
    )

    named = InMemoryAdapter()
    service = SourceControlService(InMemoryAdapter(), forges={"gitlab": named})
    adapter = SourceControlPrimaryAdapterNATS(service, SECRET)
    made = _call(
        adapter,
        "create_repo",
        source_control_pb2.CreateRepoRequest(
            owner="alice", name="proj", private=True, auto_init=True, forge="gitlab"
        ),
        source_control_pb2.CreateRepoResponse,
    )
    assert (made.repo.forge, made.repo.owner) == ("gitlab", "alice")
    ensured = _call(
        adapter,
        "ensure_repo",
        source_control_pb2.EnsureRepoRequest(owner="alice", name="proj", forge=""),
        source_control_pb2.EnsureRepoResponse,
    )
    assert ensured.repo.forge == ""
    assert named.list_branches(repo_id="alice/proj")

    def listed(forge):
        response = _call(
            adapter,
            "list_repos",
            source_control_pb2.ListReposRequest(forge=forge),
            source_control_pb2.ListReposResponse,
        )
        return [(r.forge, f"{r.owner}/{r.name}") for r in response.repos.repos]

    assert listed("") == [("", "alice/proj")]
    assert listed("gitlab") == [("gitlab", "alice/proj")]
    assert listed("*") == [("", "alice/proj"), ("gitlab", "alice/proj")]

    branches = _call(
        adapter,
        "list_branches",
        source_control_pb2.ListBranchesRequest(repo_id="gitlab:alice/proj"),
        source_control_pb2.ListBranchesResponse,
    )
    assert not branches.HasField("error")
    unknown = _call(
        adapter,
        "list_branches",
        source_control_pb2.ListBranchesRequest(repo_id="github:alice/proj"),
        source_control_pb2.ListBranchesResponse,
    )
    assert unknown.error.code == "REPO_NOT_FOUND"
    invalid = _call(
        adapter,
        "create_repo",
        source_control_pb2.CreateRepoRequest(owner="a", name="b", forge="github"),
        source_control_pb2.CreateRepoResponse,
    )
    assert invalid.error.code == "VALIDATION_ERROR"


def test_a_bare_adapter_is_the_default_forge_only():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    every = _call(
        adapter,
        "list_repos",
        source_control_pb2.ListReposRequest(forge="*"),
        source_control_pb2.ListReposResponse,
    )
    assert len(every.repos.repos) == 1
    named = _call(
        adapter,
        "ensure_repo",
        source_control_pb2.EnsureRepoRequest(owner="a", name="b", forge="gitlab"),
        source_control_pb2.EnsureRepoResponse,
    )
    assert named.error.code == "VALIDATION_ERROR"


def test_add_collaborator_succeeds():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "add_collaborator",
        source_control_pb2.AddCollaboratorRequest(
            repo_id="alice/proj", username="bob", permission="write"
        ),
        source_control_pb2.AddCollaboratorResponse,
    )
    assert not response.HasField("error")
    assert stub.repos["alice/proj"]["collaborators"]["bob"] == "write"


def test_collaborators_are_listed_and_removed():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    stub.add_collaborator(repo_id="alice/proj", username="bob", permission="read")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)

    def listed():
        response = _call(
            adapter,
            "list_collaborators",
            source_control_pb2.ListCollaboratorsRequest(repo_id="alice/proj"),
            source_control_pb2.ListCollaboratorsResponse,
        )
        assert not response.HasField("error")
        return [
            (c.username, c.permission, list(c.teams))
            for c in response.collaborators.collaborators
        ]

    assert listed() == [("bob", "read", ["devs"])]
    response = _call(
        adapter,
        "remove_collaborator",
        source_control_pb2.RemoveCollaboratorRequest(
            repo_id="alice/proj", username="bob"
        ),
        source_control_pb2.RemoveCollaboratorResponse,
    )
    assert not response.HasField("error")
    assert listed() == []


def test_list_git_tokens_gives_names():
    adapter = SourceControlPrimaryAdapterNATS(_StubAdapter(), SECRET)
    response = _call(
        adapter,
        "list_git_tokens",
        source_control_pb2.ListGitTokensRequest(),
        source_control_pb2.ListGitTokensResponse,
    )
    assert not response.HasField("error")
    assert list(response.tokens.names) == ["abi-alice-1a2b"]


def test_upsert_file_then_get_file_and_list_contents_round_trip():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)

    upsert_response = _call(
        adapter,
        "upsert_file",
        source_control_pb2.UpsertFileRequest(
            repo_id="alice/proj",
            path="README.md",
            text_content="hello",
            message="add readme",
            branch="main",
            author_name="Alice",
        ),
        source_control_pb2.UpsertFileResponse,
    )
    assert not upsert_response.HasField("error")
    assert upsert_response.commit.message == "add readme"
    assert upsert_response.commit.author == "Alice"

    contents_response = _call(
        adapter,
        "list_contents",
        source_control_pb2.ListContentsRequest(repo_id="alice/proj", path=""),
        source_control_pb2.ListContentsResponse,
    )
    assert [e.name for e in contents_response.entries.entries] == ["README.md"]

    file_response = _call(
        adapter,
        "get_file",
        source_control_pb2.GetFileRequest(repo_id="alice/proj", path="README.md"),
        source_control_pb2.GetFileResponse,
    )
    assert not file_response.HasField("error")
    assert file_response.file.text == "hello"
    assert file_response.file.is_binary is False


def test_upsert_file_binary_content_round_trips():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)

    _call(
        adapter,
        "upsert_file",
        source_control_pb2.UpsertFileRequest(
            repo_id="alice/proj",
            path="logo.png",
            binary_content=b"\x89PNG",
            message="add logo",
            branch="main",
        ),
        source_control_pb2.UpsertFileResponse,
    )
    file_response = _call(
        adapter,
        "get_file",
        source_control_pb2.GetFileRequest(repo_id="alice/proj", path="logo.png"),
        source_control_pb2.GetFileResponse,
    )
    assert file_response.file.is_binary is True
    assert file_response.file.data == b"\x89PNG"
    assert not file_response.file.HasField("text")


def test_upsert_files_writes_many_paths_in_one_call():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)

    response = _call(
        adapter,
        "upsert_files",
        source_control_pb2.UpsertFilesRequest(
            repo_id="alice/proj",
            files=[
                source_control_pb2.FileWrite(path="a.txt", text_content="a"),
                source_control_pb2.FileWrite(path="b.bin", binary_content=b"\x00\x01"),
            ],
            message="seed",
            branch="main",
        ),
        source_control_pb2.UpsertFilesResponse,
    )
    assert not response.HasField("error")
    assert stub.repos["alice/proj"]["files"]["a.txt"] == "a"
    assert stub.repos["alice/proj"]["files"]["b.bin"] == b"\x00\x01"


def test_upsert_files_carries_expected_head_and_answers_the_moved_head():
    seen: list[str | None] = []

    class _Adapter(_StubAdapter):
        def upsert_files(self, *, expected_head: str | None = None, **kwargs) -> Commit:
            seen.append(expected_head)
            raise HeadMovedError("main moved on", head="c" * 40)

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    response = _call(
        adapter,
        "upsert_files",
        source_control_pb2.UpsertFilesRequest(
            repo_id="alice/proj",
            files=[source_control_pb2.FileWrite(path="a.txt", text_content="a")],
            message="m",
            branch="main",
            expected_head="b" * 40,
        ),
        source_control_pb2.UpsertFilesResponse,
    )
    assert seen == ["b" * 40]
    assert response.error.code == "HEAD_MOVED"
    assert response.error.retryable is False
    assert response.error_detail.head == "c" * 40


def test_list_commits_returns_commits():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "list_commits",
        source_control_pb2.ListCommitsRequest(repo_id="alice/proj", limit=20),
        source_control_pb2.ListCommitsResponse,
    )
    assert not response.HasField("error")
    assert len(response.commits.commits) == 1


def test_branch_lifecycle_round_trip():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)

    create_response = _call(
        adapter,
        "create_branch",
        source_control_pb2.CreateBranchRequest(
            repo_id="alice/proj", name="feature", from_ref="main"
        ),
        source_control_pb2.CreateBranchResponse,
    )
    assert not create_response.HasField("error")
    assert create_response.branch.name == "feature"

    list_response = _call(
        adapter,
        "list_branches",
        source_control_pb2.ListBranchesRequest(repo_id="alice/proj"),
        source_control_pb2.ListBranchesResponse,
    )
    assert {b.name for b in list_response.branches.branches} == {"main", "feature"}

    delete_response = _call(
        adapter,
        "delete_branch",
        source_control_pb2.DeleteBranchRequest(repo_id="alice/proj", name="feature"),
        source_control_pb2.DeleteBranchResponse,
    )
    assert not delete_response.HasField("error")


def test_get_diff_returns_files():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "get_diff",
        source_control_pb2.GetDiffRequest(
            repo_id="alice/proj", base="main", head="feature"
        ),
        source_control_pb2.GetDiffResponse,
    )
    assert not response.HasField("error")
    assert len(response.diff.files) == 1


@pytest.mark.parametrize("truncated", [True, False])
def test_get_diff_says_whether_the_forge_cut_the_file_list(truncated):
    from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
        _pb_to_diff,
    )

    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    cut = Diff(
        files=(DiffFile(path="a.py", status="added", additions=1, deletions=0),),
        truncated=truncated,
    )
    stub.get_diff = lambda **_: cut  # type: ignore[method-assign]
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "get_diff",
        source_control_pb2.GetDiffRequest(
            repo_id="alice/proj", base="main", head="feature"
        ),
        source_control_pb2.GetDiffResponse,
    )
    assert response.diff.truncated is truncated
    assert _pb_to_diff(response.diff) == cut


def test_proposal_lifecycle_round_trip():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)

    create_response = _call(
        adapter,
        "create_proposal",
        source_control_pb2.CreateProposalRequest(
            repo_id="alice/proj",
            title="Add x",
            body="body",
            source_branch="feature",
            target_branch="main",
            reviewers=["bob"],
        ),
        source_control_pb2.CreateProposalResponse,
    )
    assert not create_response.HasField("error")
    assert create_response.proposal.number == 1
    assert create_response.proposal.state == PROPOSAL_OPEN

    list_response = _call(
        adapter,
        "list_proposals",
        source_control_pb2.ListProposalsRequest(repo_id="alice/proj", state="open"),
        source_control_pb2.ListProposalsResponse,
    )
    assert len(list_response.proposals.proposals) == 1

    get_response = _call(
        adapter,
        "get_proposal",
        source_control_pb2.GetProposalRequest(repo_id="alice/proj", number=1),
        source_control_pb2.GetProposalResponse,
    )
    assert get_response.proposal.title == "Add x"

    diff_response = _call(
        adapter,
        "get_proposal_diff",
        source_control_pb2.GetProposalDiffRequest(repo_id="alice/proj", number=1),
        source_control_pb2.GetProposalDiffResponse,
    )
    assert len(diff_response.diff.files) == 1

    commits_response = _call(
        adapter,
        "list_proposal_commits",
        source_control_pb2.ListProposalCommitsRequest(repo_id="alice/proj", number=1),
        source_control_pb2.ListProposalCommitsResponse,
    )
    assert len(commits_response.commits.commits) == 1

    comment_response = _call(
        adapter,
        "add_comment",
        source_control_pb2.AddCommentRequest(
            repo_id="alice/proj", number=1, body="nice", path="a.py", line=3
        ),
        source_control_pb2.AddCommentResponse,
    )
    assert comment_response.comment.path == "a.py"
    assert comment_response.comment.line == 3

    comments_response = _call(
        adapter,
        "list_comments",
        source_control_pb2.ListCommentsRequest(repo_id="alice/proj", number=1),
        source_control_pb2.ListCommentsResponse,
    )
    assert len(comments_response.comments.comments) == 1

    review_response = _call(
        adapter,
        "submit_review",
        source_control_pb2.SubmitReviewRequest(
            repo_id="alice/proj", number=1, event="APPROVED", body="lgtm"
        ),
        source_control_pb2.SubmitReviewResponse,
    )
    assert review_response.review.state == REVIEW_APPROVED

    reviews_response = _call(
        adapter,
        "list_reviews",
        source_control_pb2.ListReviewsRequest(repo_id="alice/proj", number=1),
        source_control_pb2.ListReviewsResponse,
    )
    assert len(reviews_response.reviews.reviews) == 1

    checks_response = _call(
        adapter,
        "list_checks",
        source_control_pb2.ListChecksRequest(repo_id="alice/proj", number=1),
        source_control_pb2.ListChecksResponse,
    )
    assert len(checks_response.checks.checks) == 1

    merge_response = _call(
        adapter,
        "merge",
        source_control_pb2.MergeRequest(repo_id="alice/proj", number=1, method="merge"),
        source_control_pb2.MergeResponse,
    )
    assert not merge_response.HasField("error")
    assert merge_response.merge_result.merged is True


def test_set_branch_protection_succeeds():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "set_branch_protection",
        source_control_pb2.SetBranchProtectionRequest(
            repo_id="alice/proj",
            branch="main",
            required_approvals=1,
            required_checks=["ci"],
        ),
        source_control_pb2.SetBranchProtectionResponse,
    )
    assert not response.HasField("error")
    # What a client from before `service_only` sends keeps its meaning.
    assert stub.repos["alice/proj"]["protection"]["main"] == {
        "required_approvals": 1,
        "required_checks": ["ci"],
        "service_only": False,
    }


def test_set_branch_protection_for_the_service_only_keeps_the_rest():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    response = _call(
        SourceControlPrimaryAdapterNATS(stub, SECRET),
        "set_branch_protection",
        source_control_pb2.SetBranchProtectionRequest(
            repo_id="alice/proj",
            branch="main",
            service_only=True,
            keep_approvals=True,
            keep_checks=True,
        ),
        source_control_pb2.SetBranchProtectionResponse,
    )
    assert not response.HasField("error")
    assert stub.repos["alice/proj"]["protection"]["main"] == {
        "required_approvals": None,
        "required_checks": None,
        "service_only": True,
    }


def test_list_workflow_runs_returns_runs():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "list_workflow_runs",
        source_control_pb2.ListWorkflowRunsRequest(repo_id="alice/proj", limit=20),
        source_control_pb2.ListWorkflowRunsResponse,
    )
    assert not response.HasField("error")
    assert len(response.workflow_runs.workflow_runs) == 1


def test_mint_revocable_git_token_returns_its_name_and_value():
    stub = _StubAdapter()
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "mint_revocable_git_token",
        source_control_pb2.MintRevocableGitTokenRequest(),
        source_control_pb2.MintRevocableGitTokenResponse,
    )
    assert not response.HasField("error")
    assert response.git_token.name.startswith("abi-token-")
    assert response.git_token.token.startswith("git-token-")


def test_revoke_git_token_revokes_by_name():
    stub = _StubAdapter()
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "revoke_git_token",
        source_control_pb2.RevokeGitTokenRequest(name="abi-alice-1a2b"),
        source_control_pb2.RevokeGitTokenResponse,
    )
    assert not response.HasField("error")
    assert stub.revoked == ["abi-alice-1a2b"]


def test_mint_git_token_returns_token():
    stub = _StubAdapter()
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "mint_git_token",
        source_control_pb2.MintGitTokenRequest(user_id="user-1"),
        source_control_pb2.MintGitTokenResponse,
    )
    assert not response.HasField("error")
    assert response.token.startswith("git-token-")


# ---------------------------------------------------------------------------
# Business error mapping -- one per SourceControlError subclass, each also
# checking the CallError.status round-trip.
# ---------------------------------------------------------------------------


def test_repo_not_found_maps_to_call_error_with_status():
    class _Adapter(_StubAdapter):
        def list_branches(self, *, repo_id: str) -> list[Branch]:
            raise RepoNotFoundError("no such repo", status=404)

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    response = _call(
        adapter,
        "list_branches",
        source_control_pb2.ListBranchesRequest(repo_id="nope/nope"),
        source_control_pb2.ListBranchesResponse,
    )
    assert response.error.code == "REPO_NOT_FOUND"
    assert response.error.retryable is False
    assert response.error.HasField("status")
    assert response.error.status == 404


def test_branch_not_found_maps_to_call_error_with_status():
    class _Adapter(_StubAdapter):
        def delete_branch(self, *, repo_id: str, name: str) -> None:
            raise BranchNotFoundError("no such branch", status=404)

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    response = _call(
        adapter,
        "delete_branch",
        source_control_pb2.DeleteBranchRequest(repo_id="alice/proj", name="missing"),
        source_control_pb2.DeleteBranchResponse,
    )
    assert response.error.code == "BRANCH_NOT_FOUND"
    assert response.error.retryable is False
    assert response.error.status == 404


def test_proposal_not_found_maps_to_call_error_with_status():
    class _Adapter(_StubAdapter):
        def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
            raise ProposalNotFoundError("no such proposal", status=404)

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    response = _call(
        adapter,
        "get_proposal",
        source_control_pb2.GetProposalRequest(repo_id="alice/proj", number=999),
        source_control_pb2.GetProposalResponse,
    )
    assert response.error.code == "PROPOSAL_NOT_FOUND"
    assert response.error.retryable is False
    assert response.error.status == 404


def test_branch_name_conflict_maps_to_call_error_with_status():
    class _Adapter(_StubAdapter):
        def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
            raise BranchNameConflictError("branch exists", status=409)

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    response = _call(
        adapter,
        "create_branch",
        source_control_pb2.CreateBranchRequest(
            repo_id="alice/proj", name="main", from_ref="main"
        ),
        source_control_pb2.CreateBranchResponse,
    )
    assert response.error.code == "BRANCH_NAME_CONFLICT"
    assert response.error.retryable is False
    assert response.error.status == 409


def test_merge_conflict_maps_to_call_error_with_status():
    class _Adapter(_StubAdapter):
        def merge(
            self,
            *,
            repo_id: str,
            number: int,
            method: str = "merge",
            head_sha: str | None = None,
            target_branch: str | None = None,
            as_user: str | None = None,
        ) -> MergeResult:
            raise MergeConflictError("conflicting changes", status=409)

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    response = _call(
        adapter,
        "merge",
        source_control_pb2.MergeRequest(repo_id="alice/proj", number=1, method="merge"),
        source_control_pb2.MergeResponse,
    )
    assert response.error.code == "MERGE_CONFLICT"
    assert response.error.retryable is False
    assert response.error.status == 409


def test_proposal_head_changed_maps_to_call_error_with_status():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    stub.create_proposal(
        repo_id="alice/proj",
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "merge",
        source_control_pb2.MergeRequest(
            repo_id="alice/proj", number=1, method="merge", head_sha="a" * 40
        ),
        source_control_pb2.MergeResponse,
    )
    assert response.error.code == "PROPOSAL_HEAD_CHANGED"
    assert response.error.retryable is False
    assert response.error.status == 409


@pytest.mark.parametrize(
    ("refused", "code"),
    [
        (ProposalTargetChangedError, "PROPOSAL_TARGET_CHANGED"),
        (ProposalMergedElsewhereError, "PROPOSAL_MERGED_ELSEWHERE"),
    ],
)
def test_proposal_target_changed_maps_to_call_error_with_status(refused, code):
    seen: list[str | None] = []

    class _Adapter(_StubAdapter):
        def merge(self, *, target_branch: str | None = None, **values) -> MergeResult:
            seen.append(target_branch)
            raise refused("goes into main", status=409)

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    response = _call(
        adapter,
        "merge",
        source_control_pb2.MergeRequest(
            repo_id="alice/proj", number=1, method="merge", target_branch="release"
        ),
        source_control_pb2.MergeResponse,
    )
    assert seen == ["release"]
    assert response.error.code == code
    with pytest.raises(SourceControlError) as raised:
        _raise_for_error(response.error)
    assert type(raised.value) is refused
    assert response.error.retryable is False
    assert response.error.status == 409


def test_get_proposal_carries_head_sha():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    stub.create_proposal(
        repo_id="alice/proj",
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "get_proposal",
        source_control_pb2.GetProposalRequest(repo_id="alice/proj", number=1),
        source_control_pb2.GetProposalResponse,
    )
    assert response.proposal.HasField("head_sha")
    assert response.proposal.head_sha == "c" * 40


def test_merge_without_head_sha_passes_none():
    seen: list[str | None] = []

    class _Adapter(_StubAdapter):
        def merge(
            self,
            *,
            repo_id: str,
            number: int,
            method: str = "merge",
            head_sha: str | None = None,
            target_branch: str | None = None,
            as_user: str | None = None,
        ) -> MergeResult:
            seen.append(head_sha)
            return MergeResult(merged=True)

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    for request in (
        source_control_pb2.MergeRequest(repo_id="alice/proj", number=1),
        source_control_pb2.MergeRequest(
            repo_id="alice/proj", number=1, head_sha="b" * 40
        ),
    ):
        response = _call(adapter, "merge", request, source_control_pb2.MergeResponse)
        assert response.merge_result.merged is True
    assert seen == [None, "b" * 40]


def test_update_proposal_passes_unset_fields_as_none_and_returns_the_proposal():
    seen: list[dict] = []

    class _Adapter(_StubAdapter):
        def update_proposal(self, **kwargs) -> Proposal:
            seen.append(kwargs)
            return super().update_proposal(**kwargs)

    stub = _Adapter()
    stub.ensure_repo(owner="alice", name="proj")
    stub.create_proposal(
        repo_id="alice/proj",
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "update_proposal",
        source_control_pb2.UpdateProposalRequest(
            repo_id="alice/proj", number=1, state="closed", target_branch="next"
        ),
        source_control_pb2.UpdateProposalResponse,
    )
    assert not response.HasField("error")
    assert (response.proposal.state, response.proposal.target_branch) == (
        "closed",
        "next",
    )
    # An empty body is a change (it clears the body), not "unset".
    response = _call(
        adapter,
        "update_proposal",
        source_control_pb2.UpdateProposalRequest(
            repo_id="alice/proj", number=1, body=""
        ),
        source_control_pb2.UpdateProposalResponse,
    )
    assert response.proposal.body == ""
    assert response.proposal.title == "t"
    assert seen == [
        {
            "repo_id": "alice/proj",
            "number": 1,
            "state": "closed",
            "target_branch": "next",
            "title": None,
            "body": None,
        },
        {
            "repo_id": "alice/proj",
            "number": 1,
            "state": None,
            "target_branch": None,
            "title": None,
            "body": "",
        },
    ]


def test_update_of_a_merged_proposal_maps_to_proposal_merged():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    stub.create_proposal(
        repo_id="alice/proj",
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )
    stub.merge(repo_id="alice/proj", number=1)
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "update_proposal",
        source_control_pb2.UpdateProposalRequest(
            repo_id="alice/proj", number=1, state="closed"
        ),
        source_control_pb2.UpdateProposalResponse,
    )
    assert response.error.code == "PROPOSAL_MERGED"
    assert response.error.retryable is False


def test_mint_repo_token_round_trips_and_defaults():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "mint_repo_token",
        source_control_pb2.MintRepoTokenRequest(repo_id="alice/proj"),
        source_control_pb2.MintRepoTokenResponse,
    )
    assert not response.HasField("error")
    assert stub.minted == ("alice/proj", "write", 3600)
    token = response.repo_token
    assert token.token.startswith("fake-repo-token-")
    assert (token.username, token.permission) == ("x-access-token", "write")
    assert token.expires_at == "2026-12-01T13:00:00Z"

    response = _call(
        adapter,
        "mint_repo_token",
        source_control_pb2.MintRepoTokenRequest(
            repo_id="alice/proj", permission="read", ttl_seconds=600
        ),
        source_control_pb2.MintRepoTokenResponse,
    )
    assert stub.minted == ("alice/proj", "read", 600)


def test_revoke_repo_token_round_trips():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)
    response = _call(
        adapter,
        "revoke_repo_token",
        source_control_pb2.RevokeRepoTokenRequest(
            repo_id="alice/proj", token="fake-token-value"
        ),
        source_control_pb2.RevokeRepoTokenResponse,
    )
    assert not response.HasField("error")
    assert stub.repo_token_revoked == ("alice/proj", "fake-token-value")


def test_a_failing_repo_token_call_logs_no_token(monkeypatch):
    """The engine's log sink (``utils.Logger.reconfigure``: no ``diagnose``,
    so no variable values) records the failure, never the token."""
    import io
    import os
    import sys

    from naas_abi_core.utils import Logger

    class _Adapter(_StubAdapter):
        def revoke_repo_token(self, *, repo_id: str, token: str) -> None:
            raise RuntimeError("the forge failed")

    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    Logger.reconfigure("DEBUG")
    try:
        adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
        response = _call(
            adapter,
            "revoke_repo_token",
            source_control_pb2.RevokeRepoTokenRequest(
                repo_id="alice/proj", token="fake-secret-token-value"
            ),
            source_control_pb2.RevokeRepoTokenResponse,
        )
    finally:
        monkeypatch.undo()
        Logger.reconfigure(os.environ.get("LOG_LEVEL", "WARNING"))
    assert response.error.code == "INTERNAL"
    assert "fake-secret-token-value" not in response.error.message
    logged = stderr.getvalue()
    assert "revoke_repo_token" in logged  # the failure is logged
    assert "fake-secret-token-value" not in logged


def test_merge_blocked_maps_to_call_error_with_status():
    class _Adapter(_StubAdapter):
        def merge(
            self,
            *,
            repo_id: str,
            number: int,
            method: str = "merge",
            head_sha: str | None = None,
            target_branch: str | None = None,
            as_user: str | None = None,
        ) -> MergeResult:
            raise MergeBlockedError("not enough approvals", status=423)

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    response = _call(
        adapter,
        "merge",
        source_control_pb2.MergeRequest(repo_id="alice/proj", number=1, method="merge"),
        source_control_pb2.MergeResponse,
    )
    assert response.error.code == "MERGE_BLOCKED"
    assert response.error.retryable is False
    assert response.error.status == 423


def test_access_denied_maps_to_call_error_with_status():
    class _Adapter(_StubAdapter):
        def mint_git_token(
            self, *, user_id: str, external_id: str | None = None
        ) -> str:
            raise AccessDeniedError("forbidden", status=403)

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    response = _call(
        adapter,
        "mint_git_token",
        source_control_pb2.MintGitTokenRequest(user_id="user-1"),
        source_control_pb2.MintGitTokenResponse,
    )
    assert response.error.code == "ACCESS_DENIED"
    assert response.error.retryable is False
    assert response.error.status == 403


def test_validation_error_maps_to_call_error_with_status():
    class _Adapter(_StubAdapter):
        def ensure_repo(
            self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
        ) -> Repo:
            raise ValidationError("invalid repo name", status=422)

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    response = _call(
        adapter,
        "ensure_repo",
        source_control_pb2.EnsureRepoRequest(owner="alice", name="!!bad!!"),
        source_control_pb2.EnsureRepoResponse,
    )
    assert response.error.code == "VALIDATION_ERROR"
    assert response.error.retryable is False
    assert response.error.status == 422


def test_business_error_without_status_leaves_status_unset():
    class _Adapter(_StubAdapter):
        def list_branches(self, *, repo_id: str) -> list[Branch]:
            raise RepoNotFoundError("no such repo")

    adapter = SourceControlPrimaryAdapterNATS(_Adapter(), SECRET)
    response = _call(
        adapter,
        "list_branches",
        source_control_pb2.ListBranchesRequest(repo_id="nope/nope"),
        source_control_pb2.ListBranchesResponse,
    )
    assert response.error.code == "REPO_NOT_FOUND"
    assert not response.error.HasField("status")


def test_delete_repo_removes_it_then_reports_repo_not_found():
    stub = _StubAdapter()
    stub.ensure_repo(owner="alice", name="proj")
    adapter = SourceControlPrimaryAdapterNATS(stub, SECRET)

    deleted = _call(
        adapter,
        "delete_repo",
        source_control_pb2.DeleteRepoRequest(repo_id="alice/proj"),
        source_control_pb2.DeleteRepoResponse,
    )
    again = _call(
        adapter,
        "delete_repo",
        source_control_pb2.DeleteRepoRequest(repo_id="alice/proj"),
        source_control_pb2.DeleteRepoResponse,
    )

    assert not deleted.HasField("error")
    assert "alice/proj" not in stub.repos
    assert again.error.code == "REPO_NOT_FOUND"


def test_not_implemented_maps_to_unimplemented_not_retryable():
    class _NoDeleteAdapter(_StubAdapter):
        def delete_repo(self, *, repo_id: str) -> None:
            raise NotImplementedError("delete_repo is not supported here")

    adapter = SourceControlPrimaryAdapterNATS(_NoDeleteAdapter(), SECRET)
    response = _call(
        adapter,
        "delete_repo",
        source_control_pb2.DeleteRepoRequest(repo_id="alice/proj"),
        source_control_pb2.DeleteRepoResponse,
    )

    assert response.error.code == "UNIMPLEMENTED"
    assert response.error.retryable is False


def test_create_repo_maps_repo_exists_both_ways():
    adapter = SourceControlPrimaryAdapterNATS(_StubAdapter(), SECRET)
    first = _call(
        adapter,
        "create_repo",
        source_control_pb2.CreateRepoRequest(owner="alice", name="Proj"),
        source_control_pb2.CreateRepoResponse,
    )
    assert first.repo.name == "Proj"
    again = _call(
        adapter,
        "create_repo",
        source_control_pb2.CreateRepoRequest(owner="alice", name="proj"),
        source_control_pb2.CreateRepoResponse,
    )
    assert again.error.code == "REPO_EXISTS"


def test_unexpected_exception_maps_to_internal_and_does_not_leak_message():
    class _BoomAdapter(_StubAdapter):
        def ensure_user(
            self,
            *,
            external_id: str,
            email: str,
            username: str,
            vouched_email: bool = False,
        ) -> str:
            raise RuntimeError("some sensitive internal detail")

    adapter = SourceControlPrimaryAdapterNATS(_BoomAdapter(), SECRET)
    response = _call(
        adapter,
        "ensure_user",
        source_control_pb2.EnsureUserRequest(
            external_id="x", email="a@b.c", username="alice"
        ),
        source_control_pb2.EnsureUserResponse,
    )
    assert response.error.code == "INTERNAL"
    assert response.error.retryable is True
    assert "sensitive internal detail" not in response.error.message


# ---------------------------------------------------------------------------
# Lifecycle no-ops.
# ---------------------------------------------------------------------------


def test_stop_without_start_is_a_noop():
    adapter = SourceControlPrimaryAdapterNATS(_StubAdapter(), SECRET)
    asyncio.run(adapter.stop())  # must not raise
