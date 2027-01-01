from __future__ import annotations

import base64
import contextlib
import fnmatch
import itertools
import re
import sys
import threading
from collections.abc import Callable
from dataclasses import replace
from typing import Any, ClassVar
from urllib.parse import unquote

import pytest
import requests
from naas_abi_core.services.source_control.adapters.secondary import (
    ForgejoAdapter as forgejo_module,
)
from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    MAX_DIFF_BLOB,
    MERGE_CHECKING_WAITS,
    ForgejoAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    PROPOSAL_CLOSED,
    PROPOSAL_OPEN,
    REVIEW_APPROVED,
    AccessDeniedError,
    BranchNameConflictError,
    BranchNotFoundError,
    Collaborator,
    FileWrite,
    ForgeUser,
    HeadMovedError,
    MergeBlockedError,
    MergeConflictError,
    ProposalHeadChangedError,
    ProposalMergedError,
    ProposalNotFoundError,
    Repo,
    RepoExistsError,
    RepoNotFoundError,
    SourceControlError,
    ValidationError,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    CollaboratorContract,
    GenericSourceControlSecondaryAdapterTest,
    GitTokenContract,
)


class FakeResponse:
    def __init__(self, status_code: int = 200, payload: Any = None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.text = text
        self.content = b"{}" if payload is not None else b""

    def json(self) -> Any:
        return self._payload


class FakeSession:
    """Routes (method, url-substring) -> FakeResponse; records all calls."""

    def __init__(self, routes: list[tuple[str, str, FakeResponse]]):
        self.routes = list(routes)
        self.calls: list[dict] = []

    def request(self, method, url, headers=None, json=None, timeout=None):
        self.calls.append(
            {"method": method, "url": url, "headers": headers, "json": json}
        )
        for m, substring, response in self.routes:
            if m == method and substring in url:
                return response
        return FakeResponse(404, {"message": "not found"}, "not found")

    def find(self, method: str, substring: str) -> dict | None:
        for call in self.calls:
            if call["method"] == method and substring in call["url"]:
                return call
        return None


def _adapter(session: FakeSession | SequencingSession) -> ForgejoAdapter:
    return ForgejoAdapter(
        base_url="https://forge.example.com",
        admin_token="admin-token",
        session=session,
    )


_PULL = {
    "id": 100,
    "number": 7,
    "title": "Add feature",
    "body": "body",
    "state": "open",
    "merged": False,
    "mergeable": True,
    "head": {"ref": "feature", "sha": "deadbeef"},
    "base": {"ref": "main"},
    "user": {"login": "alice"},
    "html_url": "https://forge.example.com/alice/proj/pulls/7",
}


class TestForgejoAdapter(GenericSourceControlSecondaryAdapterTest):
    @pytest.fixture
    def adapter_class(self):
        return ForgejoAdapter


def test_list_contents_sorts_dirs_first() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repos/abi/monorepo/contents/",
                FakeResponse(
                    200,
                    [
                        {
                            "name": "README.md",
                            "path": "README.md",
                            "type": "file",
                            "size": 10,
                        },
                        {"name": "src", "path": "src", "type": "dir", "size": 0},
                    ],
                ),
            )
        ]
    )
    entries = _adapter(session).list_contents(repo_id="abi/monorepo", ref="main")
    assert [(e.name, e.type) for e in entries] == [
        ("src", "dir"),
        ("README.md", "file"),
    ]


def test_get_file_decodes_base64() -> None:
    import base64 as _b64

    encoded = _b64.b64encode(b"# Hello\n").decode()
    session = FakeSession(
        [
            (
                "GET",
                "/repos/abi/monorepo/contents/README.md",
                FakeResponse(
                    200,
                    {
                        "name": "README.md",
                        "path": "README.md",
                        "size": 8,
                        "encoding": "base64",
                        "content": encoded,
                    },
                ),
            )
        ]
    )
    f = _adapter(session).get_file(repo_id="abi/monorepo", path="README.md", ref="main")
    assert f.text == "# Hello\n"
    assert f.is_binary is False
    assert f.data == b"# Hello\n"


def test_a_folder_is_refused_as_a_file() -> None:
    answer = [{"name": "app.py", "path": "src/app.py", "type": "file", "size": 2}]
    session = FakeSession(
        [("GET", "/repos/abi/monorepo/contents/src", FakeResponse(200, answer))]
    )
    with pytest.raises(ValidationError, match="src is a directory"):
        _adapter(session).get_file(repo_id="abi/monorepo", path="src")


def test_a_submodule_is_no_empty_file() -> None:
    answer = {"name": "vendor", "path": "vendor", "type": "submodule", "size": 0}
    session = FakeSession(
        [("GET", "/repos/abi/monorepo/contents/vendor", FakeResponse(200, answer))]
    )
    with pytest.raises(ValidationError, match="vendor is a submodule"):
        _adapter(session).get_file(repo_id="abi/monorepo", path="vendor")


def test_list_repos_reads_until_a_page_is_empty() -> None:
    """The server's own limit can be smaller than the page that is asked for: a
    short page is not the last one."""

    class SmallPages:
        def request(self, method, url, headers=None, json=None, timeout=None):
            page = int(re.search(r"page=(\d+)", url)[1])  # type: ignore[index]
            names = [["app", "docs"], ["web"], []][page - 1]
            data = [{"id": 1, "name": n, "owner": {"login": "acme"}} for n in names]
            return FakeResponse(200, {"ok": True, "data": data})

    repos = _adapter(SmallPages()).list_repos()  # type: ignore[arg-type]
    assert [r.name for r in repos] == ["app", "docs", "web"]


def test_list_repos_maps_search_results() -> None:
    session = FakeSession(
        [
            ("GET", "page=2", FakeResponse(200, {"ok": True, "data": []})),
            (
                "GET",
                "/repos/search",
                FakeResponse(
                    200,
                    {
                        "ok": True,
                        "data": [
                            {"id": 1, "name": "monorepo", "owner": {"login": "abi"}},
                            {"id": 2, "name": "lib", "owner": {"login": "abi"}},
                        ],
                    },
                ),
            ),
        ]
    )
    repos = _adapter(session).list_repos()
    assert [r.name for r in repos] == ["monorepo", "lib"]
    assert repos[0].owner == "abi"


def test_add_collaborator_puts_permission() -> None:
    session = FakeSession(
        [("PUT", "/repos/abi/monorepo/collaborators/alice", FakeResponse(204))]
    )
    _adapter(session).add_collaborator(repo_id="abi/monorepo", username="alice")
    call = session.find("PUT", "/collaborators/alice")
    assert call is not None
    assert call["json"] == {"permission": "write"}


def test_delete_branch_keeps_slashes_raw() -> None:
    session = FakeSession(
        [("DELETE", "/repos/abi/monorepo/branches/feature/x", FakeResponse(204))]
    )
    _adapter(session).delete_branch(repo_id="abi/monorepo", name="feature/x")
    assert session.find("DELETE", "/branches/feature/x") is not None


def test_mint_git_token_resets_password_then_basic_auths() -> None:
    session = FakeSession(
        [
            ("PATCH", "/admin/users/alice", FakeResponse(200, {})),
            ("POST", "/users/alice/tokens", FakeResponse(201, {"sha1": "tok-xyz"})),
        ]
    )
    token = _adapter(session).mint_git_token(user_id="alice")
    assert token == "tok-xyz"
    # admin resets the password first, then the token is minted via BASIC auth
    assert session.find("PATCH", "/admin/users/alice") is not None
    mint = session.find("POST", "/users/alice/tokens")
    assert mint is not None
    assert mint["headers"]["Authorization"].startswith("Basic ")


def test_request_uses_token_auth_and_api_v1_base() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/api/v1/repos/alice/proj",
                FakeResponse(200, {"id": 1, "name": "proj"}),
            )
        ]
    )
    adapter = _adapter(session)
    adapter.ensure_repo(owner="alice", name="proj")

    call = session.find("GET", "/repos/alice/proj")
    assert call is not None
    assert call["url"].startswith("https://forge.example.com/api/v1/")
    assert call["headers"]["Authorization"] == "token admin-token"


_NO_BINDING = ("GET", "/admin/users?", FakeResponse(200, []))


def _legacy_alice(**fields) -> FakeResponse:
    """A forge user created before principals were bound (login_name = login)."""
    user = {
        "id": 7,
        "login": "alice",
        "login_name": "alice",
        "email": "alice@example.com",
        "is_admin": False,
    }
    return FakeResponse(200, {**user, **fields})


def test_ensure_user_creates_when_missing() -> None:
    session = FakeSession(
        [
            _NO_BINDING,
            ("GET", "/users/alice", FakeResponse(404, {"message": "nf"}, "nf")),
            ("POST", "/admin/users", FakeResponse(201, {"id": 42})),
        ]
    )
    adapter = _adapter(session)

    user_id = adapter.ensure_user(
        external_id="ext", email="alice@example.com", username="alice"
    )
    assert user_id == "42"

    call = session.find("POST", "/admin/users")
    assert call is not None
    assert call["json"]["email"] == "alice@example.com"
    assert call["json"]["username"] == "alice"
    assert call["json"]["login_name"] == "ext"


def test_ensure_user_keeps_a_forge_user_bound_to_its_principal() -> None:
    session = FakeSession([("GET", "/users/alice", _legacy_alice(login_name="usr-a"))])
    assert (
        _adapter(session).ensure_user(
            external_id="usr-a", email="alice@example.com", username="alice"
        )
        == "7"
    )
    assert session.find("PATCH", "/admin/users/alice") is None


def test_a_pre_binding_account_goes_to_the_vouched_owner_of_its_email() -> None:
    session = FakeSession(
        [
            _NO_BINDING,
            ("GET", "/users/alice", _legacy_alice()),
            ("PATCH", "/admin/users/alice", FakeResponse(200, {})),
        ]
    )
    assert (
        _adapter(session).ensure_user(
            external_id="usr-a",
            email="Alice@Example.com",
            username="alice",
            vouched_email=True,
        )
        == "7"
    )
    patch = session.find("PATCH", "/admin/users/alice")
    assert patch is not None
    assert patch["json"]["login_name"] == "usr-a"


@pytest.mark.parametrize(
    "fields, email, vouched",
    [
        ({}, "alice@example.com", False),  # nobody vouches for the email
        ({}, "mallory@example.com", True),  # someone else's account
        ({"login_name": ""}, "mallory@example.com", True),
        ({"login_name": "usr-b"}, "alice@example.com", True),  # bound elsewhere
        ({"is_admin": True}, "alice@example.com", True),  # the forge admin
    ],
)
def test_an_existing_account_is_never_handed_to_whoever_asks_first(
    fields, email, vouched
) -> None:
    """Regression: a display name chosen to match someone else's forge
    username (or the admin's) must not hand that account over."""
    session = FakeSession(
        [
            _NO_BINDING,
            ("GET", "/users/alice", _legacy_alice(**fields)),
            ("PATCH", "/admin/users/alice", FakeResponse(200, {})),
        ]
    )
    with pytest.raises(AccessDeniedError):
        _adapter(session).ensure_user(
            external_id="usr-m",
            email=email,
            username="alice",
            vouched_email=vouched,
        )
    assert session.find("PATCH", "/admin/users/alice") is None


def test_a_principal_that_already_has_an_account_cannot_claim_another() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/admin/users?",
                FakeResponse(200, [{"id": 3, "login": "al", "login_name": "usr-a"}]),
            ),
            ("GET", "/users/alice", _legacy_alice()),
        ]
    )
    with pytest.raises(AccessDeniedError):
        _adapter(session).ensure_user(
            external_id="usr-a",
            email="alice@example.com",
            username="alice",
            vouched_email=True,
        )


def test_a_new_username_renames_the_principals_account() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/admin/users?",
                FakeResponse(200, [{"id": 3, "login": "al", "login_name": "usr-a"}]),
            ),
            ("POST", "/admin/users/al/rename", FakeResponse(204, {})),
            ("GET", "/users/alice", FakeResponse(404, {"message": "nf"}, "nf")),
        ]
    )

    # Once renamed, the account answers under its new username.
    def renamed_after_post(method, url, headers=None, json=None, timeout=None):
        if (
            method == "GET"
            and "/users/alice" in url
            and session.find("POST", "/rename")
        ):
            session.calls.append({"method": method, "url": url, "json": json})
            return _legacy_alice(id=3, login_name="usr-a")
        return FakeSession.request(session, method, url, headers, json, timeout)

    session.request = renamed_after_post  # type: ignore[method-assign]
    assert (
        _adapter(session).ensure_user(
            external_id="usr-a", email="alice@example.com", username="alice"
        )
        == "3"
    )
    rename = session.find("POST", "/admin/users/al/rename")
    assert rename is not None and rename["json"] == {"new_username": "alice"}
    assert session.find("POST", "/admin/users?") is None  # no second account


def test_create_repo_maps_an_existing_name_to_repo_exists() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/admin/users/platform/repos",
                FakeResponse(409, {"message": "exists"}, "repository already exists"),
            )
        ]
    )
    with pytest.raises(RepoExistsError):
        _adapter(session).create_repo(owner="platform", name="secret")
    assert session.find("GET", "/repos/platform/secret") is None  # never looked up


def test_list_repos_reads_every_page() -> None:
    pages = {
        1: [{"name": f"r{i}", "owner": {"login": "o"}} for i in range(50)],
        2: [{"name": "last", "owner": {"login": "o"}}],
    }

    class Paged(FakeSession):
        def request(self, method, url, headers=None, json=None, timeout=None):
            self.calls.append({"method": method, "url": url, "json": json})
            page = int(url.rsplit("page=", 1)[1])
            return FakeResponse(200, {"data": pages.get(page, [])})

    names = [r.name for r in _adapter(Paged([])).list_repos()]
    assert len(names) == 51 and names[-1] == "last"


def test_list_branches_and_proposals_read_every_page() -> None:
    """A busy repository has more branches (one for each task) than one page holds."""
    branches = [
        {"name": f"work/{i}", "commit": {"id": f"{i:040x}"}} for i in range(120)
    ]
    pulls = [dict(_PULL, number=i) for i in range(1, 61)]

    class Paged(FakeSession):
        def request(self, method, url, headers=None, json=None, timeout=None):
            self.calls.append({"method": method, "url": url, "json": json})
            page = int(url.rsplit("page=", 1)[1])
            assert "limit=50" in url
            items = branches if "/branches" in url else pulls
            return FakeResponse(200, items[(page - 1) * 50 : page * 50])

    session = Paged([])
    adapter = _adapter(session)
    found = adapter.list_branches(repo_id="alice/proj")
    assert [b.name for b in found] == [b["name"] for b in branches]
    assert found[-1].commit_sha == f"{119:040x}"
    assert len([c for c in session.calls if "/branches" in c["url"]]) == 3
    numbers = [p.number for p in adapter.list_proposals(repo_id="alice/proj")]
    assert numbers == list(range(1, 61))
    assert any("/pulls?state=open&limit=50&page=2" in c["url"] for c in session.calls)


def test_find_user_reads_the_newest_binding_back() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/admin/users",
                FakeResponse(
                    200,
                    [
                        {"id": 4, "login": "old", "login_name": "usr-a"},
                        {"id": 9, "login": "alice", "login_name": "usr-a"},
                        {"id": 11, "login": "other", "login_name": "usr-b"},
                    ],
                ),
            )
        ]
    )
    assert _adapter(session).find_user(external_id="usr-a") == "alice"
    call = session.find("GET", "/admin/users")
    assert call is not None
    assert "login_name=usr-a" in call["url"]


def test_create_proposal_posts_head_and_base() -> None:
    session = FakeSession(
        [("POST", "/repos/alice/proj/pulls", FakeResponse(201, _PULL))]
    )
    adapter = _adapter(session)

    proposal = adapter.create_proposal(
        repo_id="alice/proj",
        title="Add feature",
        body="body",
        source_branch="feature",
        target_branch="main",
    )

    assert proposal.number == 7
    assert proposal.state == PROPOSAL_OPEN
    assert proposal.head_sha == "deadbeef"  # head.sha
    assert proposal.source_branch == "feature"
    assert proposal.target_branch == "main"
    assert proposal.author == "alice"

    call = session.find("POST", "/pulls")
    assert call is not None
    assert call["json"]["head"] == "feature"
    assert call["json"]["base"] == "main"
    assert call["json"]["title"] == "Add feature"


def test_submit_review_maps_event_and_state() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/repos/alice/proj/pulls/7/reviews",
                FakeResponse(
                    200, {"id": 5, "state": "APPROVED", "user": {"login": "bob"}}
                ),
            )
        ]
    )
    adapter = _adapter(session)

    review = adapter.submit_review(
        repo_id="alice/proj", number=7, event="approved", body="lgtm"
    )
    assert review.state == REVIEW_APPROVED
    assert review.author == "bob"

    call = session.find("POST", "/reviews")
    assert call is not None
    assert call["json"]["event"] == "APPROVED"
    assert call["json"]["body"] == "lgtm"


def test_merge_posts_method_and_returns_sha() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/repos/alice/proj/pulls/7/merge",
                FakeResponse(200, {"sha": "merged-sha", "message": "ok"}),
            )
        ]
    )
    adapter = _adapter(session)

    result = adapter.merge(repo_id="alice/proj", number=7, method="squash")
    assert result.merged is True
    assert result.sha == "merged-sha"

    call = session.find("POST", "/merge")
    assert call is not None
    assert call["json"]["Do"] == "squash"


def test_branch_name_conflict_maps_to_typed_error() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/repos/alice/proj/branches",
                FakeResponse(409, {"message": "exists"}, "exists"),
            )
        ]
    )
    adapter = _adapter(session)
    with pytest.raises(BranchNameConflictError):
        adapter.create_branch(repo_id="alice/proj", name="feature", from_ref="main")


def test_access_denied_maps_to_typed_error() -> None:
    session = FakeSession(
        [("GET", "/repos/alice/proj/branches", FakeResponse(403, {}, "forbidden"))]
    )
    adapter = _adapter(session)
    with pytest.raises(AccessDeniedError):
        adapter.list_branches(repo_id="alice/proj")


def test_proposal_not_found_maps_to_typed_error() -> None:
    session = FakeSession(
        [("GET", "/repos/alice/proj/pulls/7", FakeResponse(404, {}, "nf"))]
    )
    adapter = _adapter(session)
    with pytest.raises(ProposalNotFoundError):
        adapter.get_proposal(repo_id="alice/proj", number=7)


def test_merge_sends_no_head_commit_id_without_head_sha() -> None:
    session = FakeSession(
        [("POST", "/repos/alice/proj/pulls/7/merge", FakeResponse(200, {}))]
    )
    _adapter(session).merge(repo_id="alice/proj", number=7)
    call = session.find("POST", "/merge")
    assert call is not None
    assert call["json"] == {"Do": "merge"}


def test_merge_pinned_to_a_head_sends_head_commit_id() -> None:
    session = FakeSession(
        [("POST", "/repos/alice/proj/pulls/7/merge", FakeResponse(200, {"sha": "m"}))]
    )
    result = _adapter(session).merge(
        repo_id="alice/proj", number=7, method="squash", head_sha="deadbeef"
    )
    assert result.merged is True
    call = session.find("POST", "/merge")
    assert call is not None
    assert call["json"] == {"Do": "squash", "head_commit_id": "deadbeef"}


def test_merge_409_head_out_of_date_maps_to_proposal_head_changed() -> None:
    # Forgejo's answer when head_commit_id is not the pull request's head.
    body = (
        '{"message":"head out of date","url":"https://forge.example.com/api/swagger"}'
    )
    session = FakeSession(
        [
            (
                "POST",
                "/repos/alice/proj/pulls/7/merge",
                FakeResponse(409, {"message": "head out of date"}, body),
            )
        ]
    )
    with pytest.raises(ProposalHeadChangedError) as caught:
        _adapter(session).merge(repo_id="alice/proj", number=7, head_sha="0" * 40)
    assert caught.value.status == 409


def test_repo_tokens_are_not_implemented_and_call_nothing() -> None:
    session = FakeSession([])
    adapter = _adapter(session)
    with pytest.raises(NotImplementedError, match="mint_git_token"):
        adapter.mint_repo_token(repo_id="alice/proj")
    with pytest.raises(NotImplementedError):
        adapter.revoke_repo_token(repo_id="alice/proj", token="fake-token")
    assert session.calls == []


def test_get_diff_with_an_unknown_commit_is_invalid() -> None:
    session = FakeSession(
        [("GET", "/repos/alice/proj", FakeResponse(200, {"name": "proj"}))]
    )
    # The compare route is not routed: it answers 404, as for a missing commit.
    session.routes.insert(0, ("GET", "/compare/", FakeResponse(404, {}, "not found")))
    with pytest.raises(ValidationError):
        _adapter(session).get_diff(repo_id="alice/proj", base="a" * 40, head="b" * 40)


def test_get_diff_on_a_missing_repository_is_not_found() -> None:
    session = FakeSession([])
    with pytest.raises(RepoNotFoundError):
        _adapter(session).get_diff(repo_id="alice/proj", base="a" * 40, head="b" * 40)


def test_merge_405_maps_to_merge_blocked(monkeypatch) -> None:
    waits = _no_sleep(monkeypatch)
    session = FakeSession(
        [("POST", "/repos/alice/proj/pulls/7/merge", FakeResponse(405, {}, "blocked"))]
    )
    adapter = _adapter(session)
    with pytest.raises(MergeBlockedError):
        adapter.merge(repo_id="alice/proj", number=7)
    # Another refusal than "try again later": one request, no wait.
    assert len([c for c in session.calls if c["method"] == "POST"]) == 1
    assert waits == []


def test_merge_409_maps_to_merge_conflict() -> None:
    session = FakeSession(
        [("POST", "/repos/alice/proj/pulls/7/merge", FakeResponse(409, {}, "conflict"))]
    )
    adapter = _adapter(session)
    with pytest.raises(MergeConflictError):
        adapter.merge(repo_id="alice/proj", number=7)


def test_get_proposal_counts_approvals() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repos/alice/proj/pulls/7/reviews",
                FakeResponse(
                    200,
                    [
                        {"state": "APPROVED"},
                        {"state": "COMMENT"},
                        {"state": "APPROVED", "dismissed": True},
                    ],
                ),
            ),
            ("GET", "/repos/alice/proj/pulls/7", FakeResponse(200, _PULL)),
        ]
    )
    adapter = _adapter(session)
    proposal = adapter.get_proposal(repo_id="alice/proj", number=7)
    assert proposal.approvals == 1


def _forgejo_time() -> Any:
    """The ``time`` module as the adapter's module holds it. Found from the
    class, not by a dotted name, which does not resolve when other tests of
    the folder ran first (``--import-mode=importlib``)."""
    return sys.modules[ForgejoAdapter.__module__].time


def _forgejo_module() -> Any:
    """The adapter's module, found as ``_forgejo_time`` finds it."""
    return sys.modules[ForgejoAdapter.__module__]


class SequencingSession:
    """Return queued FakeResponses for matching (method, url-substring) calls."""

    def __init__(self, routes: list[tuple[str, str, list[FakeResponse]]]):
        self.routes = [(m, sub, list(resps)) for m, sub, resps in routes]
        self.calls: list[dict] = []

    def request(self, method, url, headers=None, json=None, timeout=None):
        self.calls.append(
            {"method": method, "url": url, "headers": headers, "json": json}
        )
        for i, (m, substring, responses) in enumerate(self.routes):
            if m == method and substring in url and responses:
                resp = responses.pop(0)
                self.routes[i] = (m, substring, responses)
                return resp
        return FakeResponse(404, {"message": "not found"}, "not found")


def test_upsert_file_retries_pushrejected_ref_lock(monkeypatch) -> None:
    import base64 as _b64

    monkeypatch.setattr(_forgejo_time(), "sleep", lambda *_a, **_k: None)
    race = FakeResponse(
        500,
        {},
        "PushRejected: cannot lock ref 'refs/heads/slides/demo-deck': "
        "is at 4c232bab but expected e621205",
    )
    ok = FakeResponse(
        200,
        {
            "commit": {
                "sha": "abc123",
                "commit": {
                    "message": "Update slides deck",
                    "author": {"name": "alice", "date": "2026-07-30T00:00:00Z"},
                },
            }
        },
    )
    session = SequencingSession(
        [
            (
                "GET",
                "/repos/abi/monorepo/contents/slides/demo-deck/deck.html",
                [
                    FakeResponse(200, {"sha": "blob-old"}),
                    FakeResponse(200, {"sha": "blob-new"}),
                ],
            ),
            (
                "PUT",
                "/repos/abi/monorepo/contents/slides/demo-deck/deck.html",
                [race, ok],
            ),
        ]
    )
    commit = _adapter(session).upsert_file(
        repo_id="abi/monorepo",
        path="slides/demo-deck/deck.html",
        content="<html></html>",
        message="Update slides deck",
        branch="slides/demo-deck",
        author_name="alice",
        author_email="alice@example.com",
    )
    assert commit.sha == "abc123"
    put_calls = [c for c in session.calls if c["method"] == "PUT"]
    assert len(put_calls) == 2
    assert put_calls[0]["json"]["sha"] == "blob-old"
    assert put_calls[1]["json"]["sha"] == "blob-new"
    assert _b64.b64decode(put_calls[1]["json"]["content"]).decode() == "<html></html>"


def test_upsert_file_create_race_adopts_existing_blob() -> None:
    race = FakeResponse(422, {}, "file already exists")
    ok = FakeResponse(
        200,
        {
            "commit": {
                "sha": "def456",
                "commit": {
                    "message": "Create slides project",
                    "author": {"name": "alice", "date": "2026-07-30T00:00:00Z"},
                },
            }
        },
    )
    session = SequencingSession(
        [
            (
                "GET",
                "/repos/abi/monorepo/contents/slides/ws/demo/project.json",
                [
                    FakeResponse(404, {}, "not found"),
                    FakeResponse(200, {"sha": "blob-created"}),
                ],
            ),
            (
                "POST",
                "/repos/abi/monorepo/contents/slides/ws/demo/project.json",
                [race],
            ),
            (
                "PUT",
                "/repos/abi/monorepo/contents/slides/ws/demo/project.json",
                [ok],
            ),
        ]
    )
    commit = _adapter(session).upsert_file(
        repo_id="abi/monorepo",
        path="slides/ws/demo/project.json",
        content='{"slug":"demo"}\n',
        message="Create slides project",
        branch="slides/ws/demo",
    )
    assert commit.sha == "def456"
    put = next(c for c in session.calls if c["method"] == "PUT")
    assert put["json"]["sha"] == "blob-created"


def test_upsert_files_posts_one_change_files_commit() -> None:
    ok = FakeResponse(
        201,
        {
            "commit": {
                "sha": "tree-1",
                "commit": {
                    "message": "Seed slides",
                    "author": {"name": "alice", "date": "2026-09-08T00:00:00Z"},
                },
            }
        },
    )
    session = FakeSession(
        [
            (
                "GET",
                "/repos/abi/monorepo/contents/slides/ws/demo/deck.html",
                FakeResponse(404, {}, "not found"),
            ),
            (
                "GET",
                "/repos/abi/monorepo/contents/slides/ws/demo/assets/hero.png",
                FakeResponse(404, {}, "not found"),
            ),
            ("POST", "/repos/abi/monorepo/contents", ok),
        ]
    )
    commit = _adapter(session).upsert_files(
        repo_id="abi/monorepo",
        files=(
            FileWrite(path="slides/ws/demo/deck.html", content="<html></html>"),
            FileWrite(path="slides/ws/demo/assets/hero.png", content=b"\x89PNG"),
        ),
        message="Seed slides",
        branch="slides/ws/demo",
        author_name="alice",
        author_email="alice@example.com",
    )
    assert commit.sha == "tree-1"
    posts = [c for c in session.calls if c["method"] == "POST"]
    assert len(posts) == 1
    assert posts[0]["url"].endswith("/contents")
    body = posts[0]["json"]
    assert body["message"] == "Seed slides"
    assert len(body["files"]) == 2
    assert {item["operation"] for item in body["files"]} == {"create"}
    assert {item["path"] for item in body["files"]} == {
        "slides/ws/demo/deck.html",
        "slides/ws/demo/assets/hero.png",
    }


def test_upsert_files_sends_deletes_with_the_blob_sha() -> None:
    ok = FakeResponse(
        201,
        {"commit": {"sha": "tree-2", "commit": {"message": "Rename", "author": {}}}},
    )
    session = FakeSession(
        [
            (
                "GET",
                "/repos/abi/monorepo/contents/apps/ws/demo/old.js",
                FakeResponse(200, {"sha": "blob-old"}),
            ),
            (
                "GET",
                "/repos/abi/monorepo/contents/apps/ws/demo/gone.js",
                FakeResponse(404, {}, "not found"),
            ),
            ("POST", "/repos/abi/monorepo/contents", ok),
        ]
    )
    commit = _adapter(session).upsert_files(
        repo_id="abi/monorepo",
        files=(
            FileWrite(path="apps/ws/demo/old.js", content="", delete=True),
            FileWrite(path="apps/ws/demo/gone.js", content="", delete=True),
        ),
        message="Rename",
        branch="apps/ws/demo",
    )
    assert commit.sha == "tree-2"
    body = next(c for c in session.calls if c["method"] == "POST")["json"]
    # A delete of a missing file is dropped: Forgejo rejects it without a sha.
    assert body["files"] == [
        {"path": "apps/ws/demo/old.js", "operation": "delete", "sha": "blob-old"}
    ]


def test_upsert_files_routes_a_single_delete_through_change_files() -> None:
    ok = FakeResponse(
        201,
        {"commit": {"sha": "tree-3", "commit": {"message": "Drop", "author": {}}}},
    )
    session = FakeSession(
        [
            (
                "GET",
                "/repos/abi/monorepo/contents/apps/ws/demo/old.js",
                FakeResponse(200, {"sha": "blob-old"}),
            ),
            ("POST", "/repos/abi/monorepo/contents", ok),
        ]
    )
    _adapter(session).upsert_files(
        repo_id="abi/monorepo",
        files=(FileWrite(path="apps/ws/demo/old.js", content="", delete=True),),
        message="Drop",
        branch="apps/ws/demo",
    )
    assert not [c for c in session.calls if c["method"] == "PUT"]
    body = next(c for c in session.calls if c["method"] == "POST")["json"]
    assert body["files"][0]["operation"] == "delete"


def test_delete_repo_deletes_the_repository() -> None:
    session = FakeSession([("DELETE", "/repos/alice/proj", FakeResponse(204))])

    _adapter(session).delete_repo(repo_id="alice/proj")

    assert session.find("DELETE", "/api/v1/repos/alice/proj") is not None


def test_delete_repo_of_a_missing_repo_raises_repo_not_found() -> None:
    session = FakeSession(
        [("DELETE", "/repos/alice/gone", FakeResponse(404, {"message": "not found"}))]
    )

    with pytest.raises(RepoNotFoundError):
        _adapter(session).delete_repo(repo_id="alice/gone")


class FakeTokenForge:
    """Forgejo's token endpoints for one user: mint, list and delete by name,
    each with BASIC auth as the user (the password the admin just set)."""

    def __init__(self) -> None:
        self.tokens: dict[str, str] = {}  # name -> value
        self.calls: list[dict] = []
        self._password: str | None = None
        self._n = 0
        self.passwords_set = 0
        self.login_name = "p-1"

    def request(self, method, url, headers=None, json=None, timeout=None):
        self.calls.append(
            {"method": method, "url": url, "headers": headers, "json": json}
        )
        path = url.split("/api/v1", 1)[1]
        if method == "PATCH" and path == "/admin/users/alice":
            self._password = json["password"]
            self.login_name = json["login_name"]
            self.passwords_set += 1
            return FakeResponse(200, {})
        if method == "GET" and path == "/users/alice":
            return FakeResponse(200, {"login": "alice", "login_name": self.login_name})
        if not self._basic_ok(headers):
            return FakeResponse(401, {"message": "auth required"}, "auth required")
        if method == "POST" and path == "/users/alice/tokens":
            self._n += 1
            value = f"value-{self._n}"
            self.tokens[json["name"]] = value
            return FakeResponse(201, {"name": json["name"], "sha1": value})
        listed = re.fullmatch(r"/users/alice/tokens\?limit=\d+&page=(\d+)", path)
        if method == "GET" and listed:
            # Two on each page, whatever the limit: a server can have its own.
            at = 2 * (int(listed.group(1)) - 1)
            names = list(self.tokens)[at : at + 2]
            return FakeResponse(200, [{"id": 1, "name": n} for n in names])
        found = re.fullmatch(r"/users/alice/tokens/([^/]+)", path)
        if method == "DELETE" and found:
            if self.tokens.pop(found.group(1), None) is None:
                return FakeResponse(404, {"message": "not found"}, "not found")
            return FakeResponse(204)
        return FakeResponse(404, {"message": "not found"}, "not found")

    def _basic_ok(self, headers) -> bool:
        import base64

        expected = base64.b64encode(f"alice:{self._password}".encode()).decode()
        return (headers or {}).get("Authorization") == f"Basic {expected}"


class TestForgejoGitTokens(GitTokenContract):
    @pytest.fixture
    def git_token_adapter(self):
        return _adapter(FakeTokenForge())  # type: ignore[arg-type]

    @pytest.fixture
    def forge_user(self, git_token_adapter) -> str:
        return "alice"

    def token_names(self, adapter, user: str) -> list[str]:
        return sorted(adapter._session.tokens)


def test_a_revoke_deletes_the_token_by_name_as_the_user() -> None:
    forge = FakeTokenForge()
    adapter = _adapter(forge)  # type: ignore[arg-type]
    minted = adapter.mint_revocable_git_token(user_id="alice", external_id="p-1")
    assert minted.name.startswith("abi-alice-")
    adapter.revoke_git_token(user_id="alice", name=minted.name, external_id="p-1")
    delete = next(c for c in forge.calls if c["method"] == "DELETE")
    assert delete["url"].endswith(f"/users/alice/tokens/{minted.name}")
    assert delete["headers"]["Authorization"].startswith("Basic ")
    # The admin's PATCH keeps the user's binding to its principal.
    patches = [c for c in forge.calls if c["method"] == "PATCH"]
    assert all(c["json"]["login_name"] == "p-1" for c in patches)
    assert forge.tokens == {}


def test_the_token_calls_share_one_throwaway_password() -> None:
    """A second reset would cancel the password of a mint at the same moment."""
    forge = FakeTokenForge()
    adapter = _adapter(forge)  # type: ignore[arg-type]
    minted = adapter.mint_revocable_git_token(user_id="alice", external_id="p-1")
    adapter.list_git_tokens(user_id="alice", external_id="p-1")
    adapter.revoke_git_token(user_id="alice", name=minted.name, external_id="p-1")
    assert forge.passwords_set == 1


def test_a_password_that_another_process_changed_is_set_again() -> None:
    forge = FakeTokenForge()
    adapter = _adapter(forge)  # type: ignore[arg-type]
    minted = adapter.mint_revocable_git_token(user_id="alice", external_id="p-1")
    forge._password = "another"
    assert adapter.list_git_tokens(user_id="alice") == [minted.name]
    assert forge.passwords_set == 2


def test_a_password_that_stays_refused_is_set_once_only() -> None:
    forge = FakeTokenForge()
    forge._basic_ok = lambda headers: False  # type: ignore[method-assign]
    with pytest.raises(AccessDeniedError):
        _adapter(forge).list_git_tokens(user_id="alice")  # type: ignore[arg-type]
    assert forge.passwords_set == 1


def test_a_token_list_without_a_principal_keeps_the_binding() -> None:
    forge = FakeTokenForge()
    _adapter(forge).list_git_tokens(user_id="alice")  # type: ignore[arg-type]
    assert forge.login_name == "p-1"


def test_the_token_list_leaves_out_what_abi_did_not_mint() -> None:
    forge = FakeTokenForge()
    forge.tokens = {"laptop": "v", "abi-alice-1": "v", "ci": "v", "abi-alice-2": "v"}
    adapter = _adapter(forge)  # type: ignore[arg-type]
    assert adapter.list_git_tokens(user_id="alice") == ["abi-alice-1", "abi-alice-2"]


# -- collaborators, teams and forge users ---------------------------------------------


def _number(name: str) -> int:
    """The id of an account of ``FakeAccessForge``."""
    return sum(ord(letter) for letter in name)


def _account(name: str) -> dict:
    return {"login": name, "id": _number(name)}


def _holds(name: str, access: str, teams: tuple = (), code: str = "") -> Collaborator:
    return Collaborator(name, access, teams, code, user_id=str(_number(name)))


class FakeAccessForge:
    """Forgejo's collaborators and teams of ``acme/app``, one item on each page."""

    RANKS = ("none", "read", "write", "admin", "owner")

    def __init__(self) -> None:
        self.users: list[dict] = [{"login": "alice"}, {"login": "bob"}]
        self.held: dict[str, str] = {}
        self.teams: dict[int, tuple[str, str, list[str]]] = {}  # id: name, access, who
        self.units: dict[int, dict[str, str]] = {}  # team: its access for each part
        self.says: dict[str, str] = {}  # what the permission call says, when wrong
        self.owned_by_a_user = False
        self.broken = ""

    def request(self, method, url, headers=None, json=None, timeout=None):
        path = url.split("/api/v1", 1)[1]
        if self.broken and self.broken in path:
            return FakeResponse(500, {"message": "error"}, "error")
        route, _, query = path.partition("?")
        page = int((re.search(r"page=(\d+)", query) or [0, 1])[1])

        def listed(items: list) -> FakeResponse:
            return FakeResponse(200, items[page - 1 : page])

        if route == "/admin/users":
            return listed([{**_account(u["login"]), **u} for u in self.users])
        if found := re.fullmatch(r"/users/(\w+)", route):
            for user in self.users:
                if user["login"] == found[1]:
                    return FakeResponse(200, user)
        if found := re.fullmatch(r"/teams/(\d+)/members(?:/(\w+))?", route):
            members = self.teams[int(found[1])][2]
            if method == "DELETE":
                members.remove(found[2])
                return FakeResponse(204)
            return listed([_account(name) for name in members])
        if not route.startswith("/repos/acme/app/"):
            return FakeResponse(404, {"message": "not found"}, "not found")
        rest = route.removeprefix("/repos/acme/app")
        if rest == "/teams":
            if self.owned_by_a_user:
                return FakeResponse(405, {"message": "not an organization"}, "no")
            return FakeResponse(
                200,
                [
                    {
                        "id": i,
                        "name": t[0],
                        "permission": t[1],
                        "units_map": self.units.get(i, {"repo.code": t[1]}),
                    }
                    for i, t in self.teams.items()
                ],
            )
        if rest == "/collaborators":
            return listed([_account(name) for name in self.held])
        name = rest.split("/")[2]
        if rest.endswith("/permission"):
            access = [self.held.get(name, "none")]
            access += [t[1] for t in self.teams.values() if name in t[2]]
            most = self.says.get(name) or max(access, key=self.RANKS.index)
            return FakeResponse(200, {"permission": most, "user": {}})
        if name not in {user["login"] for user in self.users}:
            return FakeResponse(422, {"message": "no such user"}, "no such user")
        if method == "PUT":
            self.held[name] = json["permission"]
        else:
            self.held.pop(name, None)
        return FakeResponse(204)


class TestForgejoCollaborators(CollaboratorContract):
    @pytest.fixture
    def shared(self):
        return _adapter(FakeAccessForge()), "acme/app", "alice"  # type: ignore[arg-type]


def test_the_collaborators_have_the_access_of_the_teams_too() -> None:
    forge = FakeAccessForge()
    forge.held = {"alice": "read"}
    forge.teams = {7: ("devs", "write", ["alice", "bob"]), 8: ("ops", "read", ["bob"])}
    adapter = _adapter(forge)  # type: ignore[arg-type]

    assert adapter.list_collaborators(repo_id="acme/app") == [
        _holds("alice", "write", ("devs",), "write"),
        _holds("bob", "write", ("devs", "ops"), "write"),
    ]
    adapter.leave_teams(repo_id="acme/app", username="bob")
    assert [c.username for c in adapter.list_collaborators(repo_id="acme/app")] == [
        "alice"
    ]
    assert forge.teams[7][2] == ["alice"] and forge.teams[8][2] == []


@pytest.mark.parametrize(
    ("permission", "units", "expected", "on_code"),
    [
        ("write", {"repo.code": "write"}, "write", "write"),
        ("read", {"repo.code": "write", "repo.issues": "read"}, "write", "write"),
        ("none", {"repo.code": "none", "repo.wiki": "write"}, "write", ""),
        ("none", {"repo.code": "read", "repo.wiki": "write"}, "write", "read"),
        ("none", {"repo.wiki": "write"}, "write", ""),
        ("owner", {"repo.code": "owner"}, "admin", "admin"),
        ("admin", {"repo.code": "read"}, "admin", "admin"),
        ("read", None, "read", "read"),
    ],
)
def test_the_most_that_a_team_gives_counts_whatever_the_permission_says(
    permission: str, units: dict | None, expected: str, on_code: str
) -> None:
    """Forgejo's permission call can say ``read`` while a team lets the user push."""
    forge = FakeAccessForge()
    forge.says = {"alice": "read"}
    forge.teams = {7: ("devs", permission, ["alice"])}
    forge.units = {7: units}  # type: ignore[dict-item]
    (alice,) = _adapter(forge).list_collaborators(repo_id="acme/app")  # type: ignore[arg-type]
    assert alice == _holds("alice", expected, ("devs",), on_code)


def test_a_team_without_a_known_access_is_an_error() -> None:
    forge = FakeAccessForge()
    forge.teams = {7: ("devs", "new-level", ["alice"])}
    with pytest.raises(SourceControlError):
        _adapter(forge).list_collaborators(repo_id="acme/app")  # type: ignore[arg-type]


def test_a_direct_removal_leaves_the_teams_alone() -> None:
    forge = FakeAccessForge()
    forge.held = {"alice": "admin"}
    forge.teams = {7: ("devs", "write", ["alice"])}
    adapter = _adapter(forge)  # type: ignore[arg-type]
    adapter.remove_collaborator(repo_id="acme/app", username="alice")
    assert adapter.list_collaborators(repo_id="acme/app") == [
        _holds("alice", "write", ("devs",), "write")
    ]


def test_a_repository_of_a_user_has_no_teams() -> None:
    forge = FakeAccessForge()
    forge.owned_by_a_user = True
    forge.held = {"alice": "owner"}
    adapter = _adapter(forge)  # type: ignore[arg-type]
    assert adapter.list_collaborators(repo_id="acme/app") == [_holds("alice", "admin")]


def test_the_removal_of_a_user_that_forgejo_does_not_have_does_nothing() -> None:
    adapter = _adapter(FakeAccessForge())  # type: ignore[arg-type]
    adapter.remove_collaborator(repo_id="acme/app", username="gone")


@pytest.mark.parametrize("part", ["/teams", "/permission", "/collaborators"])
def test_collaborators_that_were_not_all_read_are_an_error(part: str) -> None:
    forge = FakeAccessForge()
    forge.held = {"alice": "read"}
    forge.broken = part
    with pytest.raises(SourceControlError):
        _adapter(forge).list_collaborators(repo_id="acme/app")  # type: ignore[arg-type]


def test_the_forge_users_are_those_that_abi_made() -> None:
    forge = FakeAccessForge()
    forge.users = [
        {"login": "alice", "login_name": "usr_1", "email": "a@example.com"},
        {"login": "old", "login_name": "old", "email": "o@example.com"},
        {"login": "human", "login_name": "", "email": "h@example.com"},
        {"login": "root", "login_name": "root", "is_admin": True},
        {"login": "ldap", "login_name": "uid=ldap", "source_id": 3},
    ]
    assert _adapter(forge).list_forge_users() == [  # type: ignore[arg-type]
        ForgeUser("alice", "usr_1", "a@example.com", id=str(_number("alice"))),
        ForgeUser("old", email="o@example.com", id=str(_number("old"))),
    ]


# -- what a person can do with the name and the repositories of their account --------


class FakeOwnedForge:
    """One repository that alice (4) owns, with all that an owner can open. ``bob`` (5)
    is the recipient of a transfer; ``root`` (1) has the adapter's token."""

    IDS: ClassVar[dict[str, int]] = {"root": 1, "alice": 4, "bob": 5}

    def __init__(self) -> None:
        self.owner, self.name = "alice", "app"
        self.collaborators, self.waits_for = ["bob"], ""
        self.lists: dict[str, list[dict]] = {
            "keys": [{"id": 11}],
            "hooks": [{"id": 12}],
            "push_mirrors": [{"remote_name": "m1"}],
            "actions/secrets": [{"name": "S1"}],
            "actions/variables": [{"name": "V1"}],
        }
        self.proposals = {1: "open", 2: "closed", 3: "open"}
        self.units = {"has_actions": True, "has_pull_requests": True}
        # Of the repository. Forgejo has no proposals in an empty one, or in a mirror.
        self.kind = {"empty": False, "mirror": False}
        self.archived, self.private = False, False
        self.stays_public = False  # the fork of a public repository
        # Where the commits of a proposal come from, when it is another repository.
        self.sources = {1: 6, 2: 6}
        self.own_names: set[str] = set()  # other repositories of root
        # The account a transfer waits for: a person, or an organization by its members.
        self.bob: dict[str, Any] = {
            "id": 5,
            "login": "bob",
            "login_name": "p-bob",
            "source_id": 0,
            "active": True,
            "prohibit_login": False,
        }
        self.org: set[str] | None = None
        self.blocked = False  # bob, by alice
        self.blocks_root = False  # alice blocks root
        self.author = "alice"  # of the proposals
        self.loses: Callable[[str], bool] = lambda call: False  # done, and no answer
        self.reviews = {1: "a review", 3: "a review"}  # gone with their proposal
        self.deleted = False  # bob, after the transfer began
        self.could_sign_in = False
        self.no_proposals = False  # the server has them turned off for all
        self.breaks: Callable[[str], bool] = lambda call: False  # no answer
        self.mirror_interval = "8h0m0s"
        self.missing: dict[str, int] = {}  # a list that the server does not have
        self.why = "none"  # what it says then
        self.kept: set[int] = set()  # proposals that the forge does not close
        self.refuses: Callable[[str, Any], bool] = lambda call, sent: False
        self.fails: list[str] = []  # the ends of paths whose next call fails
        self.after_transfer: list[dict] = []  # keys that alice adds meanwhile
        self.names_taken: set[str] = set()  # other repositories of alice
        self.before: dict[str, Callable[[], None]] = {}  # the end of a path: once

    def request(self, method, url, headers=None, json=None, timeout=None):
        answer = self._request(method, url, headers, json)
        if self.loses(f"{method} {url.split('/api/v1', 1)[1]}"):
            raise requests.ConnectionError("no answer")
        return answer

    def _request(self, method, url, headers, json):
        route, _, query = url.split("/api/v1", 1)[1].partition("?")
        first = "page=" not in query or query.endswith("page=1")
        for end in list(self.before):
            if f"{method} {route}".endswith(end):
                self.before.pop(end)()
        for end in self.fails:
            if route.endswith(end):
                self.fails.remove(end)
                return FakeResponse(500, {"message": "error"}, "error")
        if self.breaks(f"{method} {route}"):
            raise requests.ConnectionError("no answer")
        if self.refuses(f"{method} {route}", json):
            return FakeResponse(500, {"message": "error"}, "error")
        ok, gone = FakeResponse(204), FakeResponse(404, {"message": "gone"}, "gone")
        if route == "/user":
            return FakeResponse(200, {"login": "root"})
        if route == "/repositories/7":
            if not self.owner:
                return gone
            hidden = not self.waits_for or self.deleted
            waits = None if hidden else {"recipient": {"login": self.waits_for}}
            owner = {"login": self.owner, "id": self.IDS[self.owner]}
            return FakeResponse(
                200,
                {"id": 7, "name": self.name, "owner": owner, "repo_transfer": waits},
            )
        if route.startswith(("/users/bob", "/admin/users/bob", "/orgs/", "/teams/")):
            return self.account(method, route, json, first)
        if route.startswith(("/user/unblock/bob", "/user/block/bob")):
            assert (headers or {}).get("Sudo") == "alice"
            self.blocked = "unblock" not in route
            return ok
        if route.startswith(("/user/unblock/root", "/user/block/root")):
            assert (headers or {}).get("Sudo") == "alice"
            self.blocks_root = "unblock" not in route
            return ok
        if route == "/user/list_blocked":
            if (headers or {})["Sudo"] not in self.IDS:
                return FakeResponse(404, {"message": "no user"}, "no user")
            alice = (headers or {})["Sudo"] == "alice"
            held = [(5, alice and self.blocked), (1, alice and self.blocks_root)]
            found = [{"block_id": n} for n, there in held if there and first]
            return FakeResponse(200, found)
        if route == "/users/root":
            return FakeResponse(200, {"id": 1, "login": "root"})
        base = f"/repos/{self.owner}/{self.name}"
        if not f"{route}/".startswith(f"{base}/"):
            return gone
        rest = route.removeprefix(base).strip("/")
        if rest == "" and method == "GET":
            return FakeResponse(200, self.answer)
        if rest == "":
            if "archived" in json and self.kind["mirror"]:
                return FakeResponse(422, {"message": "is a mirror"}, "is a mirror")
            self.archived = json.get("archived", self.archived)
            if not self.stays_public:
                self.private = json.get("private", self.private)
            self.mirror_interval = json.get("mirror_interval", self.mirror_interval)
            taken = self.own_names if self.owner == "root" else self.names_taken
            if json.get("name") in taken:
                return FakeResponse(409, {"message": "exists"}, "exists")
            self.name = json.get("name", self.name)
            self.units.update({k: v for k, v in json.items() if k in self.units})
            if self.no_proposals:
                self.units["has_pull_requests"] = False
            return FakeResponse(200, self.answer)
        if rest == "transfer":
            if self.waits_for:
                why = "repository is already being transferred [uname: , name: ]"
                return FakeResponse(409, {"message": why}, why)
            if self.name in self.own_names:
                return FakeResponse(422, {"message": "exists"}, "exists")
            self.owner = json["new_owner"]
            self.lists["keys"] += self.after_transfer
            return FakeResponse(202, {"id": 7})
        if rest == "transfer/reject":
            who = (headers or {}).get("Sudo")
            if not self.waits_for:
                return gone
            if self.org is not None and "root" in self.org and who is None:
                self.waits_for = ""
                return FakeResponse(200, {"id": 7})
            if who != self.waits_for or not self.bob["active"]:
                return FakeResponse(403, {"message": "no"}, "no")
            if who not in self.collaborators:
                return gone
            self.waits_for = ""
            return FakeResponse(200, {"id": 7})
        if rest.startswith("pulls"):
            if not self.units["has_pull_requests"] or any(self.kind.values()):
                return gone
            if method == "PATCH":
                number = int(rest.split("/")[1])
                if number in self.kept or self.blocks_root:
                    return FakeResponse(500, {"message": "error"}, "error")
                self.proposals[number] = json["state"]
                return FakeResponse(201, {})
            found = [
                {
                    "number": n,
                    "head": {"repo_id": self.sources.get(n, 7)},
                    "user": {"login": self.author},
                }
                for n, state in self.proposals.items()
                if state == "open" or "state=all" in query
            ]
            return FakeResponse(200, found if first else [])
        if rest.startswith("issues/"):
            assert method == "DELETE"
            number = int(rest.split("/")[1])
            self.reviews.pop(number, None)
            return ok if self.proposals.pop(number, None) else gone
        if rest == "git/refs":
            refs = ["heads/main", *(f"pull/{n}/head" for n in self.proposals)]
            return FakeResponse(200, [{"ref": f"refs/{r}"} for r in refs])
        if rest.startswith("collaborators"):
            who = rest.partition("/")[2]
            if method == "PUT" and self.blocked:
                return FakeResponse(403, {"message": "is blocked"}, "is blocked")
            if method == "PUT" and not self.bob["active"]:
                return FakeResponse(500, {"message": "is inactive"}, "is inactive")
            if method == "PUT":
                self.collaborators.append(who)
                return ok
            if method == "DELETE" and self.org is not None:
                return FakeResponse(500, {"message": "is an org"}, "is an org")
            if method == "DELETE":
                self.collaborators.remove(who)
                return ok
            return FakeResponse(
                200, [{"login": n} for n in self.collaborators if first]
            )
        kind = next(kind for kind in self.lists if rest.startswith(kind))
        if kind in self.missing:
            return FakeResponse(self.missing[kind], {"message": self.why}, self.why)
        held = self.lists[kind]
        if method == "DELETE" and kind == "push_mirrors" and self.archived:
            return FakeResponse(423, {"message": "is archived"}, "is archived")
        if method == "DELETE":
            left = [o for o in held if rest.split("/")[-1] not in map(str, o.values())]
            if len(left) == len(held):
                return gone
            held[:] = left
            return ok
        return FakeResponse(200, list(held) if first else [])

    def account(self, method: str, route: str, json: Any, first: bool) -> FakeResponse:
        """The account ``bob``, and the organization of this name."""
        ok, gone = FakeResponse(204), FakeResponse(404, {"message": "gone"}, "gone")
        if route.startswith("/teams/3/members/root"):
            assert self.org is not None
            (self.org.add if method == "PUT" else self.org.discard)("root")
            return ok
        if route.startswith("/orgs/"):
            if self.org is None:
                return gone
            teams = [{"id": 2, "permission": "read"}, {"id": 3, "permission": "owner"}]
            return FakeResponse(200, teams if first else [])
        if method == "PATCH":
            of = {"login_name": "", "source_id": 0}  # what Forgejo takes for missing
            self.bob.update({**of, **json})
            if self.bob["active"] and not self.bob["prohibit_login"]:
                self.could_sign_in = True
        return FakeResponse(200, dict(self.bob))

    @property
    def answer(self) -> dict:
        of = {"id": 7, "name": self.name, "archived": self.archived}
        return {**of, "private": self.private, **self.units, **self.kind}

    @property
    def closed(self) -> bool:
        return (
            (not self.collaborators or self.org is not None)
            and (self.private or self.stays_public)
            and not any(self.lists.values())
            and "open" not in self.proposals.values()
            and not self.units["has_actions"]
            and (not self.kind["mirror"] or self.mirror_interval == "0")
        )


_OWNED = Repo(
    id="7",
    name="app",
    owner="alice",
    default_branch="main",
    clone_url="",
    html_url="",
    owner_id="4",
)


@pytest.mark.parametrize("waits_for", ["", "bob"])
def test_a_repository_that_a_person_owns_is_taken_and_closed(waits_for: str) -> None:
    """Also while a transfer that the owner began holds it up, and with a key that the
    owner adds until the last moment."""
    forge = FakeOwnedForge()
    forge.waits_for = waits_for
    forge.collaborators = []  # the recipient must be able to read it first
    forge.after_transfer = [{"id": 13}]

    assert _adapter(forge).take_repo(repo=_OWNED) == "root/app-7"  # type: ignore[arg-type]

    assert (forge.owner, forge.name) == ("root", "app-7")
    assert forge.closed


def test_an_open_proposal_that_the_owner_hid_is_closed_too() -> None:
    """With the proposals turned off Forgejo does not list them, and an open one still
    receives the commits of the repository that this one was forked from."""
    forge = FakeOwnedForge()
    forge.units["has_pull_requests"] = False
    _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert forge.closed


def test_a_server_without_mirrors_or_actions_has_none_to_close() -> None:
    forge = FakeOwnedForge()
    forge.missing = {
        "push_mirrors": 400,
        "actions/secrets": 404,
        "actions/variables": 404,
    }
    for kind in forge.missing:
        forge.lists[kind] = []
    _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert forge.owner == "root" and forge.closed


@pytest.mark.parametrize("kind", ["empty", "mirror"])
def test_a_repository_that_has_no_proposals_is_taken(kind: str) -> None:
    """Forgejo answers 404 for the proposals of these, whatever their settings are. A
    mirror does not fetch its source any more."""
    forge = FakeOwnedForge()
    forge.kind[kind], forge.proposals = True, {}
    assert _adapter(forge).take_repo(repo=_OWNED) == "root/app-7"  # type: ignore[arg-type]
    assert forge.closed


def test_a_server_that_turned_webhooks_off_has_none_to_close() -> None:
    forge = FakeOwnedForge()
    forge.missing, forge.lists["hooks"] = {"hooks": 403}, []
    forge.why = "webhooks disabled by administrator"
    assert _adapter(forge).take_repo(repo=_OWNED) == "root/app-7"  # type: ignore[arg-type]
    assert forge.closed


def test_webhooks_that_the_adapter_may_not_read_are_not_called_none() -> None:
    forge = FakeOwnedForge()
    forge.missing, forge.why = {"hooks": 403}, "token does not have the scope"
    with pytest.raises(AccessDeniedError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]


def test_a_list_that_is_not_there_after_the_transfer_is_not_a_repository_gone() -> None:
    """``RepoNotFoundError`` would say that nothing was taken."""
    forge = FakeOwnedForge()
    forge.missing = {"keys": 404}
    adapter = _adapter(forge)  # type: ignore[arg-type]
    with pytest.raises(SourceControlError) as error:
        adapter.take_repo(repo=_OWNED)
    assert not isinstance(error.value, RepoNotFoundError)
    assert (forge.owner, forge.name) == ("root", "app-7-taking")

    forge.before = {"GET /repos/root/app-7-taking/keys": lambda: _leaves(forge)}
    with pytest.raises(RepoNotFoundError):
        adapter.take_repo(repo=_OWNED)


def _leaves(forge: FakeOwnedForge) -> None:
    forge.owner = ""


@pytest.mark.parametrize("name", ["branches", "branches-app", "pulls", "merge"])
@pytest.mark.parametrize("empty", [True, False])
def test_the_name_that_the_owner_chose_does_not_stop_the_take(
    name: str, empty: bool
) -> None:
    """The names of parts of the API: renamed a moment before the mark and before the
    transfer, and with another repository that has the first mark."""
    forge = FakeOwnedForge()
    forge.name, forge.kind["empty"] = name, empty
    if empty:
        forge.proposals = {}
    forge.names_taken = {f"{name}-7-taking"}

    def renames() -> None:
        forge.name = name

    forge.before = {
        f"PATCH /repos/alice/{name}": lambda: setattr(forge, "name", "other"),
        "-taking/transfer": renames,
    }
    taken = _adapter(forge).take_repo(repo=replace(_OWNED, name=name))  # type: ignore[arg-type]
    assert (forge.owner, f"root/{forge.name}") == ("root", taken)
    assert forge.closed and taken.endswith("-7")


@pytest.mark.parametrize("name", ["branches", "pulls", "merge", "app"])
@pytest.mark.parametrize(
    "status, tail, error",
    [
        (404, "", RepoNotFoundError),
        (404, "/transfer", RepoNotFoundError),
        (404, "/pulls?state=open&page=1", RepoNotFoundError),
        (404, "/contents/branches/pulls/1", RepoNotFoundError),
        (404, "/pulls", ProposalNotFoundError),
        (404, "/pulls/1", ProposalNotFoundError),
        (404, "/pulls/1/reviews?page=1", ProposalNotFoundError),
        (404, "/branches/main", BranchNotFoundError),
        (404, "/branches?page=1", BranchNotFoundError),
        (409, "", BranchNameConflictError),
        (409, "/branches", BranchNameConflictError),
        (409, "/pulls/1/merge", MergeConflictError),
    ],
)
def test_an_error_says_what_the_call_was_about_and_not_the_names(
    name: str, status: int, tail: str, error: type[SourceControlError]
) -> None:
    with pytest.raises(error) as raised:
        ForgejoAdapter._raise_for_status(status, "", f"/repos/{name}/{name}{tail}")
    assert type(raised.value) is error


def test_an_account_with_the_name_of_a_part_of_the_api_is_no_branch() -> None:
    with pytest.raises(RepoNotFoundError):
        ForgejoAdapter._raise_for_status(404, "", "/users/branches/tokens")


@pytest.mark.parametrize(
    "refused, stays",
    [
        ("GET keys", {"keys"}),
        ("GET hooks", {"hooks"}),
        ("GET actions/secrets", {"actions/secrets"}),
        ("PATCH has_actions", {"Actions"}),
        ("PATCH mirror_interval", {"mirror"}),
        ("GET pulls", {"proposals"}),
    ],
)
def test_what_the_forge_refuses_does_not_keep_the_rest_open(
    refused: str, stays: set[str]
) -> None:
    """A list and a setting too. The next call closes what is left."""
    forge = FakeOwnedForge()
    method, _, what = refused.partition(" ")
    forge.refuses = lambda call, sent: (
        call.startswith(f"{method} /repos/root/")
        and (call.endswith(f"/{what}") or what in (sent or {}))
    )
    adapter = _adapter(forge)  # type: ignore[arg-type]
    with pytest.raises(SourceControlError):
        adapter.take_repo(repo=_OWNED)
    opened = {kind for kind, held in forge.lists.items() if held}
    opened |= {"Actions"} if forge.units["has_actions"] else set()
    opened |= {"mirror"} if forge.mirror_interval != "0" else set()
    opened |= {"proposals"} if "open" in forge.proposals.values() else set()
    assert opened == stays and forge.name == "app-7-taking"

    forge.refuses = lambda call, sent: False
    assert adapter.take_repo(repo=_OWNED) == "root/app-7" and forge.closed


STATES = ("archived", "empty", "mirror", "units off", "transfer", "name", "public")


@pytest.mark.parametrize(
    "states",
    [
        chosen
        for size in range(4)
        for chosen in itertools.combinations(STATES, size)
        if not {"archived", "mirror"} <= set(chosen)  # Forgejo refuses it
    ],
    ids=" + ".join,
)
def test_no_state_that_an_owner_can_set_stops_the_take(states: tuple[str, ...]) -> None:
    """Alone, in pairs and in threes, with one of each thing to close. What the forge
    answers in each state was read on Forgejo 9.0.3 and 11.0.16."""
    forge = FakeOwnedForge()
    forge.archived, forge.private = "archived" in states, "public" not in states
    forge.kind = {kind: kind in states for kind in ("empty", "mirror")}
    if any(forge.kind.values()):
        forge.proposals = {}
    if "units off" in states:
        forge.units = dict.fromkeys(forge.units, False)
    if "transfer" in states:
        forge.waits_for = "bob"
    if "name" in states:
        forge.name = "branches"

    taken = _adapter(forge).take_repo(repo=replace(_OWNED, name=forge.name))  # type: ignore[arg-type]

    assert taken == f"root/{'branches' if 'name' in states else 'app'}-7"
    assert forge.closed and not forge.waits_for


@pytest.mark.parametrize(
    "silent", ["/app-7-taking", "/pulls", "/collaborators", "/keys", "/push_mirrors"]
)
def test_a_call_without_an_answer_does_not_keep_the_rest_open(silent: str) -> None:
    """One lost connection, at each part of the close."""
    forge = FakeOwnedForge()
    lost: list[str] = []

    def breaks(call: str) -> bool:
        if forge.owner != "root" or lost or not call.endswith(silent):
            return False
        lost.append(call)
        return True

    forge.breaks = breaks
    adapter = _adapter(forge)  # type: ignore[arg-type]
    with pytest.raises(requests.ConnectionError):
        adapter.take_repo(repo=_OWNED)
    left = [kind for kind, held in forge.lists.items() if held]
    assert left == [kind for kind in forge.lists if silent == f"/{kind}"]
    assert bool(forge.collaborators) == (silent == "/collaborators")
    assert ("open" in forge.proposals.values()) == (silent == "/pulls")
    assert forge.private == (silent != "/app-7-taking")
    assert adapter.take_repo(repo=_OWNED) == "root/app-7" and forge.closed


@pytest.mark.parametrize("opened", [True, False])
def test_a_server_without_proposals_hides_the_open_ones(opened: bool) -> None:
    """An open one still receives the commits, and nobody can close it there: the pass
    says so. The refs of a repository show whether it had one, fork or not: an owner can
    make their fork an ordinary repository."""
    forge = FakeOwnedForge()
    forge.no_proposals = True
    adapter = _adapter(forge)  # type: ignore[arg-type]
    if opened:
        with pytest.raises(SourceControlError):
            adapter.take_repo(repo=_OWNED)
        assert forge.name == "app-7-taking" and not any(forge.lists.values())
    else:
        forge.proposals = {}
        assert adapter.take_repo(repo=_OWNED) == "root/app-7" and forge.closed


def test_the_second_lost_connection_ends_the_close() -> None:
    """Each one can take the whole time limit of a call. Two more are for the proposals:
    ``take_repo`` closes them when anything failed."""
    forge = FakeOwnedForge()
    lost = []

    def breaks(call: str) -> bool:
        lost.append(call)
        return forge.owner == "root" and "-taking" in call

    forge.breaks = breaks
    adapter = _adapter(forge)  # type: ignore[arg-type]
    with pytest.raises(requests.ConnectionError):
        adapter.take_repo(repo=_OWNED)
    assert len([call for call in lost if "/repos/root/" in call]) == 4


RECIPIENTS: dict[str, Callable[[FakeOwnedForge], Any]] = {
    "active": lambda forge: None,
    "inactive": lambda forge: forge.bob.update(active=False),
    "inactive, no sign-in": lambda forge: forge.bob.update(
        active=False, prohibit_login=True
    ),
    "blocked": lambda forge: setattr(forge, "blocked", True),
    "inactive and blocked": lambda forge: vars(forge).update(
        blocked=True, bob={**forge.bob, "active": False}
    ),
    "organization": lambda forge: setattr(forge, "org", {"carol"}),
}


@pytest.mark.parametrize("archived", [False, True])
@pytest.mark.parametrize("kind", RECIPIENTS)
def test_no_recipient_of_a_transfer_stops_the_take(kind: str, archived: bool) -> None:
    """What the forge answers for each was read on Forgejo 9.0.3 and 11.0.16. The other
    account is as it was after it, and could never sign in meanwhile."""
    forge = FakeOwnedForge()
    forge.waits_for, forge.archived = "bob", archived
    forge.collaborators = []
    RECIPIENTS[kind](forge)
    before = (dict(forge.bob), forge.blocked, set(forge.org or ()))

    assert _adapter(forge).take_repo(repo=_OWNED) == "root/app-7"  # type: ignore[arg-type]

    assert forge.closed and not forge.waits_for and not forge.could_sign_in
    assert (dict(forge.bob), forge.blocked, set(forge.org or ())) == before


@pytest.mark.parametrize("refused", ["PATCH /admin/users/bob", "POST /repos/alice/"])
def test_an_account_is_not_left_able_to_sign_in(refused: str) -> None:
    """The take fails between the calls: at the refusal, and at the way back."""
    forge = FakeOwnedForge()
    forge.waits_for = "bob"
    forge.bob["active"] = False
    forge.refuses = lambda call, sent: (
        call.startswith(refused) and (sent or {}).get("active") is not True
    )
    with pytest.raises(SourceControlError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert not forge.could_sign_in
    assert forge.bob["login_name"] == "p-bob"
    assert forge.bob["prohibit_login"] or not forge.bob["active"]


def test_a_repository_that_cannot_be_taken_receives_nothing_new() -> None:
    """The recipient was deleted: Forgejo shows no transfer, refuses another one, and
    has no call to end it. The owner could open a closed proposal again. Those between
    their own branches stay."""
    forge = FakeOwnedForge()
    forge.waits_for, forge.deleted = "bob", True
    forge.units["has_pull_requests"] = False
    with pytest.raises(SourceControlError) as error:
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert not isinstance(error.value, RepoNotFoundError)
    assert forge.owner == "alice"
    assert forge.proposals == {3: "open"}


def test_a_proposal_of_an_author_who_blocks_the_forges_own_account_is_closed() -> None:
    """Forgejo 11 closes it for nobody whom its author blocked. The block is back."""
    forge = FakeOwnedForge()
    forge.blocks_root = True
    assert _adapter(forge).take_repo(repo=_OWNED) == "root/app-7"  # type: ignore[arg-type]
    assert forge.closed and forge.blocks_root and forge.reviews


@pytest.mark.parametrize("author", ["alice", "bob", "Ghost"])
def test_an_owner_who_blocks_the_forges_own_account_keeps_no_proposal_open(
    author: str,
) -> None:
    """The take fails, so she is still the owner. The author can be another person, or
    gone: Forgejo has no list of blocks for that one."""
    forge = FakeOwnedForge()
    forge.blocks_root, forge.author = True, author
    forge.fails = ["/transfer"]
    with pytest.raises(SourceControlError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert forge.owner == "alice" and forge.proposals[1] == "closed"
    assert forge.blocks_root and len(forge.reviews) == 2


@pytest.mark.parametrize("error", ["refused", "no answer"])
@pytest.mark.parametrize("nth", [1, 2, 3])
def test_one_error_leaves_no_other_proposal_open(nth: int, error: str) -> None:
    """The take fails, and then one of the calls that close the proposals."""
    forge = FakeOwnedForge()
    forge.proposals = dict.fromkeys((1, 2, 3), "open")
    forge.sources = dict.fromkeys(forge.proposals, 6)
    forge.fails = ["/transfer"]
    closes: list[str] = []

    def fails(call: str, sent: Any = None) -> bool:
        if "PATCH" not in call or "/pulls/" not in call:
            return False
        closes.append(call)
        return len(closes) == nth

    if error == "refused":
        forge.refuses = fails
    else:
        forge.breaks = fails
    with pytest.raises(SourceControlError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert forge.owner == "alice" and len(closes) == 4
    assert set(forge.proposals.values()) == {"closed"} and len(forge.reviews) == 2


@pytest.mark.parametrize("call", ["PATCH /repos/alice/app-7-taking", "/pulls"])
def test_one_lost_step_before_the_proposals_leaves_none_open(call: str) -> None:
    """The setting that shows the proposals, and their list."""
    forge = FakeOwnedForge()
    forge.fails = ["/transfer"]
    lost: list[str] = []

    def breaks(now: str) -> bool:
        if lost or not now.endswith(call) or "/transfer" in forge.fails:
            return False
        lost.append(now)
        return True

    forge.breaks = breaks
    with pytest.raises(SourceControlError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert lost and forge.owner == "alice" and forge.proposals[1] == "closed"


def test_a_proposal_whose_source_is_gone_is_not_deleted() -> None:
    """Nobody can end the transfer. Only what can bring commits again is deleted."""
    forge = FakeOwnedForge()
    forge.waits_for, forge.deleted = "bob", True
    forge.sources = {1: 6, 2: -1}
    with pytest.raises(SourceControlError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert forge.proposals == {2: "closed", 3: "open"}


def _ends(call: str) -> str:
    return call.partition("?")[0].rsplit("/", 1)[-1]


@pytest.mark.parametrize("error", ["refused", "no answer"])
@pytest.mark.parametrize("where", ["transfer", "app", "app-7-taking"])
def test_an_error_that_can_pass_deletes_no_proposal(where: str, error: str) -> None:
    """At the transfer, at the first name, and while it is closed. The proposals that
    bring commits are closed, and the next pass takes the repository."""
    forge = FakeOwnedForge()
    adapter = _adapter(forge)  # type: ignore[arg-type]
    once = [where]

    def fails(call: str, sent: Any = None) -> bool:
        if "GET" in call or once != [_ends(call)]:
            return False
        once.clear()
        return True

    if error == "refused":
        forge.refuses = fails
    else:
        forge.breaks = fails
    with pytest.raises((SourceControlError, requests.ConnectionError)):
        adapter.take_repo(repo=_OWNED)
    assert not once
    if forge.owner == "alice":  # what is between her own branches stays
        assert forge.proposals == {1: "closed", 2: "closed", 3: "open"}
    assert forge.reviews == {1: "a review", 3: "a review"}

    assert adapter.take_repo(repo=_OWNED) == "root/app-7"
    assert forge.closed and len(forge.proposals) == 3 and len(forge.reviews) == 2


def test_a_transfer_whose_answer_is_lost_leaves_nothing_that_brings_commits() -> None:
    """The forge moved the repository. The next pass closes the rest."""
    forge = FakeOwnedForge()
    forge.loses = lambda call: call.endswith("/transfer")
    adapter = _adapter(forge)  # type: ignore[arg-type]
    with pytest.raises(requests.ConnectionError):
        adapter.take_repo(repo=_OWNED)
    assert forge.owner == "root" and forge.proposals[1] == "closed"
    assert adapter.take_repo(repo=_OWNED) == "root/app-7" and forge.closed


def test_a_close_that_the_forge_refuses_once_deletes_nothing() -> None:
    forge = FakeOwnedForge()
    forge.fails = ["/pulls/1"]
    adapter = _adapter(forge)  # type: ignore[arg-type]
    with pytest.raises(SourceControlError):
        adapter.take_repo(repo=_OWNED)
    assert forge.owner == "root" and forge.name == "app-7-taking"
    assert len(forge.reviews) == 2
    assert adapter.take_repo(repo=_OWNED) == "root/app-7"
    assert forge.closed and len(forge.reviews) == 2


@pytest.mark.parametrize(
    "conflicts, deleted",
    [(["already being transferred"], True), (["exists"], False), (["both"], False)],
)
def test_only_a_transfer_that_nobody_can_end_deletes(
    conflicts: list[str], deleted: bool
) -> None:
    """``both``: one that waits for bob is there again in the last try but one."""
    forge = FakeOwnedForge()
    tries = 0
    real = forge._request

    def request(method: str, url: str, headers: Any, json: Any) -> Any:
        nonlocal tries
        if url.endswith("/transfer") and method == "POST":
            tries += 1
            forge.waits_for = "bob" if conflicts == ["both"] and tries == 9 else ""
            why = "exists" if conflicts == ["exists"] else "already being transferred"
            return FakeResponse(409, {"message": why}, why)
        return real(method, url, headers, json)

    forge._request = request  # type: ignore[method-assign]
    with pytest.raises(SourceControlError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert tries == 10
    assert (1 not in forge.proposals) is deleted
    assert forge.proposals.get(1) != "open"


@pytest.mark.parametrize(
    "kind, change",
    [
        ("inactive", "PATCH /admin/users/bob"),
        ("organization", "PUT /teams/3/members/root"),
        ("blocked", "PUT /user/unblock/bob"),
    ],
)
def test_a_change_of_a_moment_without_its_answer_is_put_back(
    kind: str, change: str
) -> None:
    """The forge made the change, and its answer was lost."""
    forge = FakeOwnedForge()
    forge.waits_for, forge.collaborators = "bob", []
    RECIPIENTS[kind](forge)
    before = (dict(forge.bob), forge.blocked, set(forge.org or ()))
    lost: list[str] = []

    def loses(call: str) -> bool:
        if call != change or lost:
            return False
        lost.append(call)
        return True

    forge.loses = loses
    adapter = _adapter(forge)  # type: ignore[arg-type]
    with pytest.raises(requests.ConnectionError):
        adapter.take_repo(repo=_OWNED)
    assert lost and not forge.could_sign_in
    assert (dict(forge.bob), forge.blocked, set(forge.org or ())) == before
    assert adapter.take_repo(repo=_OWNED) == "root/app-7"


@pytest.mark.parametrize("times", [1, 2])
@pytest.mark.parametrize(
    "kind, back, says",
    [
        ("inactive", "PATCH /admin/users/bob", "account bob (number 5) was not active"),
        ("organization", "DELETE /teams/3/members/root", "an owner of bob"),
        ("blocked", "PUT /user/block/bob", "alice blocked bob"),
    ],
)
def test_what_is_not_put_back_is_in_the_log(
    monkeypatch: pytest.MonkeyPatch, kind: str, back: str, says: str, times: int
) -> None:
    """One failure is tried again. After two, an administrator must look."""
    said: list[str] = []
    monkeypatch.setattr(forgejo_module.logger, "warning", said.append)
    forge = FakeOwnedForge()
    forge.waits_for, forge.collaborators = "bob", []
    RECIPIENTS[kind](forge)
    left = times

    def refuses(call: str, sent: Any) -> bool:
        nonlocal left
        if call != back or (sent or {}).get("active") is True or not left:
            return False
        left -= 1
        return True

    forge.refuses = refuses
    adapter = _adapter(forge)  # type: ignore[arg-type]
    if times == 1:
        assert adapter.take_repo(repo=_OWNED) == "root/app-7"
        assert not said
        return
    with pytest.raises(SourceControlError):
        adapter.take_repo(repo=_OWNED)
    assert len(said) == 1 and says in said[0]


@pytest.mark.parametrize(
    "kind, back, says",
    [
        ("inactive", "PATCH /admin/users/bob", "account bob (number 5)"),
        ("blocked", "PUT /user/block/bob", "alice blocked bob"),
        ("organization", "DELETE /teams/3/members/root", ""),
    ],
)
def test_an_account_with_another_name_meanwhile_is_in_the_log(
    monkeypatch: pytest.MonkeyPatch, kind: str, back: str, says: str
) -> None:
    """An administrator gave it on the forge: 404, and nothing was put back. Who is not
    in the team any more is out of it, and that is right."""
    said: list[str] = []
    monkeypatch.setattr(forgejo_module.logger, "warning", said.append)
    forge = FakeOwnedForge()
    forge.waits_for, forge.collaborators = "bob", []
    RECIPIENTS[kind](forge)
    real = forge._request

    def request(method: str, url: str, headers: Any, json: Any) -> Any:
        if f"{method} {url}".endswith(back.partition(" ")[2]) and (
            method == back.partition(" ")[0] and (json or {}).get("active") is not True
        ):
            return FakeResponse(404, {"message": "no user"}, "no user")
        return real(method, url, headers, json)

    forge._request = request  # type: ignore[method-assign]
    assert _adapter(forge).take_repo(repo=_OWNED) == "root/app-7"  # type: ignore[arg-type]
    assert [says in text for text in said] == ([True] if says else [])


def test_a_refusal_for_another_reason_makes_no_block() -> None:
    """The owner of the repository blocked nobody."""
    forge = FakeOwnedForge()
    forge.waits_for = "bob"
    calls: list[str] = []
    real = forge._request

    def request(method: str, url: str, headers: Any, json: Any) -> Any:
        calls.append(f"{method} {url}")
        if method == "PUT" and "/collaborators/" in url:
            return FakeResponse(403, {"message": "is blocked"}, "is blocked")
        return real(method, url, headers, json)

    forge._request = request  # type: ignore[method-assign]
    with pytest.raises(AccessDeniedError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert not [call for call in calls if "block/" in call] and not forge.blocked


def test_proposals_without_an_answer_keep_no_access_open() -> None:
    """Two lost connections end the close: the accesses came first."""
    forge = FakeOwnedForge()
    forge.breaks = lambda call: call.startswith("PATCH") and "/pulls/" in call
    with pytest.raises(requests.ConnectionError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert forge.owner == "root" and forge.private and not forge.collaborators
    assert not any(forge.lists.values()) and not forge.units["has_actions"]
    assert list(forge.proposals.values()).count("open") == 2


def test_a_name_that_the_forges_own_account_has_does_not_stop_the_take() -> None:
    forge = FakeOwnedForge()
    forge.own_names = {"app-7-taking", "app-7"}
    taken = _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert re.fullmatch(r"root/app-[0-9a-f]{8}(-[0-9a-f]{8})?-7", taken)
    assert forge.closed and taken == f"root/{forge.name}"


def test_a_fork_that_stays_public_is_taken_and_said(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    said: list[str] = []
    monkeypatch.setattr(forgejo_module.logger, "warning", said.append)
    forge = FakeOwnedForge()
    forge.stays_public = True
    assert _adapter(forge).take_repo(repo=_OWNED) == "root/app-7"  # type: ignore[arg-type]
    assert len(said) == 1 and "root/app-7 public" in said[0]


def test_an_answer_without_a_name_is_no_repository() -> None:
    adapter = _adapter(FakeSession([("GET", "/repositories/7", FakeResponse(200, {}))]))
    with pytest.raises(SourceControlError):
        adapter.find_repo(repo=_OWNED)


def test_a_repository_is_found_by_its_number() -> None:
    forge = FakeOwnedForge()
    adapter = _adapter(forge)  # type: ignore[arg-type]
    forge.owner, forge.name = "bob", "other"
    now = adapter.find_repo(repo=_OWNED)
    assert now is not None and (now.owner, now.owner_id, now.name) == (
        "bob",
        "5",
        "other",
    )
    forge.fails = ["/repositories/7"]
    with pytest.raises(SourceControlError):
        adapter.find_repo(repo=_OWNED)
    forge.owner = ""
    assert adapter.find_repo(repo=_OWNED) is None


def test_a_proposal_that_stays_open_does_not_keep_the_others_open() -> None:
    forge = FakeOwnedForge()
    forge.kept = {1}
    with pytest.raises(SourceControlError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert forge.proposals == {1: "open", 2: "closed", 3: "closed"}
    assert forge.name == "app-7-taking"


def test_the_owner_cannot_take_the_mark_off() -> None:
    """The name of a repository that is closed, a moment before the transfer."""
    forge = FakeOwnedForge()

    def rename() -> None:
        forge.name = "app-7"

    forge.before = {"POST /repos/alice/app-7-taking/transfer": rename}
    real = forge.request

    def redirected(method, url, **kwargs):  # as Forgejo does for an old name
        if url.endswith("/transfer") and forge.owner == "alice":
            real(method, url, **kwargs)
            url = url.replace("app-7-taking", forge.name)
        return real(method, url, **kwargs)

    forge.request = redirected  # type: ignore[method-assign, assignment]
    forge.fails = ["/keys/11"]
    with pytest.raises(SourceControlError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert (forge.owner, forge.name) == ("root", "app-7-taking")


def test_a_second_call_does_not_change_the_name() -> None:
    forge = FakeOwnedForge()
    adapter = _adapter(forge)  # type: ignore[arg-type]
    assert adapter.take_repo(repo=_OWNED) == adapter.take_repo(repo=_OWNED)


@pytest.mark.parametrize(
    "path", ["keys/11", "hooks/12", "push_mirrors/m1", "actions/secrets/S1"]
)
def test_what_is_gone_a_moment_before_it_is_ended_does_not_stop_the_take(
    path: str,
) -> None:
    """The owner adds and deletes a webhook again and again."""
    forge = FakeOwnedForge()
    kind = path.rpartition("/")[0]
    forge.before = {f"DELETE /repos/root/app-7-taking/{path}": forge.lists[kind].clear}
    assert _adapter(forge).take_repo(repo=_OWNED) == "root/app-7"  # type: ignore[arg-type]
    assert not forge.before and forge.closed


def test_a_transfer_that_ended_meanwhile_does_not_stop_the_take() -> None:
    forge = FakeOwnedForge()
    forge.waits_for = "bob"

    def ends() -> None:
        forge.waits_for = ""

    forge.before = {"POST /repos/alice/app-7-taking/transfer/reject": ends}
    assert _adapter(forge).take_repo(repo=_OWNED) == "root/app-7"  # type: ignore[arg-type]
    assert not forge.before and forge.closed


@pytest.mark.parametrize("step", ["PATCH /repos/alice/app", "app-7-taking/transfer"])
def test_a_repository_that_its_owner_renames_meanwhile_is_taken(step: str) -> None:
    forge = FakeOwnedForge()

    def rename() -> None:
        forge.name = "other"

    forge.before = {step: rename}
    assert _adapter(forge).take_repo(repo=_OWNED) == "root/other-7"  # type: ignore[arg-type]
    assert not forge.before and forge.closed


def test_a_repository_that_changes_each_time_is_not_called_gone() -> None:
    """``RepoNotFoundError`` says that there is nothing to take."""
    forge = FakeOwnedForge()
    real = forge.request

    def moved(method, url, **kwargs):
        if url.endswith("/transfer"):
            return FakeResponse(404, {"message": "gone"}, "gone")
        return real(method, url, **kwargs)

    forge.request = moved  # type: ignore[method-assign, assignment]
    with pytest.raises(SourceControlError) as error:
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert not isinstance(error.value, RepoNotFoundError)


def test_another_repository_with_the_name_does_not_stop_the_take() -> None:
    forge = FakeOwnedForge()
    forge.names_taken = {"app-7-taking"}
    taken = _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert re.fullmatch(r"root/app-[0-9a-f]{8}-7", taken) and forge.closed


def test_a_repository_that_is_gone_is_not_taken() -> None:
    forge = FakeOwnedForge()
    forge.owner = ""
    with pytest.raises(RepoNotFoundError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]


def test_a_repository_that_was_taken_but_not_closed_is_finished() -> None:
    """Also by an engine that started again: the name says that it is not closed."""
    forge = FakeOwnedForge()
    forge.after_transfer = [{"id": 13}]
    forge.fails = ["/keys/13"]
    with pytest.raises(SourceControlError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert forge.owner == "root" and not forge.closed

    listed = replace(_OWNED, name=forge.name, owner="root", owner_id="1")
    done = replace(listed, id="8", name="app-8")
    by_hand = replace(listed, id="9", name="app-7-taking")
    alices = replace(listed, owner="alice", owner_id="4")
    adapter = _adapter(forge)  # type: ignore[arg-type]
    found = adapter.half_taken(repos=[done, by_hand, alices, listed])
    assert found == [listed]

    assert adapter.take_repo(repo=listed) == "root/app-7"
    assert forge.closed


def test_a_repository_that_somebody_else_owns_now_is_not_taken() -> None:
    forge = FakeOwnedForge()
    forge.owner = "bob"
    with pytest.raises(RepoNotFoundError):
        _adapter(forge).take_repo(repo=_OWNED)  # type: ignore[arg-type]
    assert forge.owner == "bob" and not forge.closed


class FakeNames:
    """An account (id 4, bound to p-1) that can be renamed."""

    def __init__(self) -> None:
        self.login = "alice"

    def request(self, method, url, headers=None, json=None, timeout=None):
        path = url.split("/api/v1", 1)[1]
        account = {"id": 4, "login": self.login, "login_name": "p-1"}
        if path.startswith("/users/search?uid="):
            found = [account] if path.endswith("=4") else []
            return FakeResponse(200, {"data": found})
        if path.startswith("/admin/users?"):
            return FakeResponse(200, [account])
        if path == f"/admin/users/{self.login}/rename":
            self.login = json["new_username"]
            return FakeResponse(204)
        if path == f"/users/{self.login}":
            return FakeResponse(200, account)
        return FakeResponse(404, {"message": "not found"}, "not found")


def test_no_rename_comes_between_the_name_and_what_is_done_with_it() -> None:
    forge = FakeNames()
    adapter = _adapter(forge)  # type: ignore[arg-type]
    seen = ForgeUser("old-name", external_id="p-1", id="4")

    def rename() -> None:
        adapter.ensure_user(external_id="p-1", email="", username="alice2")

    with adapter.name_held(seen) as name:
        assert name == "alice"  # by the id, whatever it was before
        other = threading.Thread(target=rename)
        other.start()
        other.join(0.2)
        assert other.is_alive() and forge.login == "alice"
    other.join(10)
    assert forge.login == "alice2"
    with adapter.name_held(seen) as name:
        assert name == "alice2"


def test_an_account_that_is_gone_has_no_name_to_act_on() -> None:
    """Another account can have its old name now."""
    adapter = _adapter(FakeNames())  # type: ignore[arg-type]
    gone = ForgeUser("alice", external_id="p-1", id="5")
    with pytest.raises(SourceControlError), adapter.name_held(gone):
        pass


# -- update_proposal: PATCH /repos/{owner}/{repo}/pulls/{number} --------------------


def _update_session(
    patch: FakeResponse,
    current: dict | None = None,
    branch: FakeResponse | None = None,
) -> FakeSession:
    return FakeSession(
        [
            # Before "/pulls/7": the reviews path holds it too.
            ("GET", "/repos/alice/proj/pulls/7/reviews", FakeResponse(200, [])),
            ("GET", "/repos/alice/proj/pulls/7", FakeResponse(200, current or _PULL)),
            (
                "GET",
                "/repos/alice/proj/branches/",
                branch or FakeResponse(200, {"name": "next", "commit": {"id": "c"}}),
            ),
            ("PATCH", "/repos/alice/proj/pulls/7", patch),
        ]
    )


def _patches(session: FakeSession) -> list[dict]:
    return [c["json"] for c in session.calls if c["method"] == "PATCH"]


def test_update_proposal_retargets_an_open_pull_request_in_one_patch() -> None:
    patched = {**_PULL, "base": {"ref": "next"}, "title": "T"}
    session = _update_session(FakeResponse(200, patched))
    proposal = _adapter(session).update_proposal(
        repo_id="alice/proj", number=7, target_branch="next", title="T", body=""
    )
    assert (proposal.state, proposal.target_branch, proposal.title) == (
        PROPOSAL_OPEN,
        "next",
        "T",
    )
    assert _patches(session) == [{"title": "T", "body": "", "base": "next"}]
    # The target branch is read before anything is sent.
    methods = [(c["method"], c["url"].split("/api/v1")[1]) for c in session.calls]
    assert methods.index(("GET", "/repos/alice/proj/branches/next")) < methods.index(
        ("PATCH", "/repos/alice/proj/pulls/7")
    )


def test_update_proposal_closes_with_the_fields_set() -> None:
    session = _update_session(FakeResponse(200, {**_PULL, "state": "closed"}))
    proposal = _adapter(session).update_proposal(
        repo_id="alice/proj", number=7, state="closed", title="T"
    )
    assert proposal.state == PROPOSAL_CLOSED
    assert _patches(session) == [{"state": "closed", "title": "T"}]


def test_a_reopen_with_a_new_target_reopens_then_retargets() -> None:
    session = _update_session(
        FakeResponse(200, {**_PULL, "base": {"ref": "next"}}),
        current={**_PULL, "state": "closed"},
    )
    proposal = _adapter(session).update_proposal(
        repo_id="alice/proj", number=7, state="open", target_branch="next", body="b"
    )
    assert proposal.target_branch == "next"
    assert _patches(session) == [{"state": "open", "body": "b"}, {"base": "next"}]


@pytest.mark.parametrize(
    ("change", "current", "error"),
    [
        ({"state": "closed", "target_branch": "next"}, {}, ValidationError),
        ({"target_branch": "next"}, {"state": "closed"}, ValidationError),
        ({"target_branch": "feature"}, {}, ValidationError),
        ({"title": "x"}, {"state": "closed", "merged": True}, ProposalMergedError),
    ],
    ids=["close-and-retarget", "retarget-closed", "own-source", "merged"],
)
def test_update_proposal_refusals_send_nothing(change, current, error) -> None:
    session = _update_session(FakeResponse(200, _PULL), current={**_PULL, **current})
    with pytest.raises(error):
        _adapter(session).update_proposal(repo_id="alice/proj", number=7, **change)
    assert _patches(session) == []


def test_a_missing_target_branch_is_refused_before_the_patch() -> None:
    session = _update_session(
        FakeResponse(200, _PULL),
        branch=FakeResponse(404, {"message": "branch not found"}, "branch not found"),
    )
    with pytest.raises(ValidationError):
        _adapter(session).update_proposal(
            repo_id="alice/proj", number=7, target_branch="gone"
        )
    assert _patches(session) == []


def test_a_second_open_pull_request_is_a_validation_error() -> None:
    session = _update_session(
        FakeResponse(409, {"message": "pull request already exists"}, "already exists")
    )
    with pytest.raises(ValidationError):
        _adapter(session).update_proposal(
            repo_id="alice/proj", number=7, target_branch="next"
        )


def test_update_of_a_missing_pull_request_is_not_found() -> None:
    session = FakeSession([])
    with pytest.raises(ProposalNotFoundError):
        _adapter(session).update_proposal(
            repo_id="alice/proj", number=7, state="closed"
        )


# -- the landing scenario's answers of Forgejo 9 and 11 -----------------------

_CHECKING = (
    '{"message":"Please try again later","url":"https://forge.example.com/api/swagger"}'
)


def _no_sleep(monkeypatch) -> list[float]:
    waits: list[float] = []
    monkeypatch.setattr(_forgejo_time(), "sleep", waits.append)
    return waits


def test_merge_waits_while_forgejo_checks_the_pull_request(monkeypatch) -> None:
    # Just after a push, a new target or a refused merge, Forgejo checks the
    # pull request and answers 405 "Please try again later": nothing merged.
    waits = _no_sleep(monkeypatch)
    checking = FakeResponse(405, {"message": "Please try again later"}, _CHECKING)
    session = SequencingSession(
        [
            (
                "POST",
                "/repos/alice/proj/pulls/7/merge",
                [checking, checking, FakeResponse(200, {"sha": "m"})],
            )
        ]
    )
    result = _adapter(session).merge(
        repo_id="alice/proj", number=7, head_sha="deadbeef"
    )
    assert (result.merged, result.sha) == (True, "m")
    assert waits == list(MERGE_CHECKING_WAITS[:2])
    posts = [c for c in session.calls if c["method"] == "POST"]
    assert len(posts) == 3
    # Each try is pinned to the same head.
    assert {c["json"]["head_commit_id"] for c in posts} == {"deadbeef"}


def _blob(path: str, sha: str, mode: str = "100644", size: int = 1) -> dict:
    return {"path": path, "type": "blob", "sha": sha, "mode": mode, "size": size}


def _folder(path: str, sha: str) -> dict:
    return {"path": path, "type": "tree", "sha": sha, "mode": "040000"}


def _tree_route(sha: str, *entries: dict) -> tuple[str, str, FakeResponse]:
    return (
        "GET",
        f"/repos/alice/proj/git/trees/{sha}?",
        FakeResponse(200, {"tree": list(entries), "total_count": len(entries)}),
    )


def _blob_route(sha: str, data: bytes) -> tuple[str, str, FakeResponse]:
    content = base64.b64encode(data).decode()
    return (
        "GET",
        f"/repos/alice/proj/git/blobs/{sha}",
        FakeResponse(200, {"sha": sha, "content": content, "size": len(data)}),
    )


def _compare_route(merge_base: str) -> tuple[str, str, FakeResponse]:
    # The head's one commit, on the merge base.
    return (
        "GET",
        "/repos/alice/proj/compare/bs...hd",
        FakeResponse(
            200,
            {
                "total_commits": 1,
                "commits": [{"sha": "hd", "parents": [{"sha": merge_base}]}],
            },
        ),
    )


def _still_checking(
    *routes: tuple[str, str, FakeResponse], merge_base: str = "mb", **pull: Any
) -> FakeSession:
    """A merge that Forgejo answers "Please try again later" every time; its
    pull request (base ``bs``, head ``hd``), the compare of the two (merge base
    ``merge_base``) and ``routes`` (trees, blobs)."""
    fields = {
        "mergeable": False,
        "merge_base": merge_base,
        "base": {"ref": "main", "sha": "bs"},
        "head": {"ref": "feature", "sha": "hd"},
    }
    fields.update(pull)
    return FakeSession(
        [
            (
                "POST",
                "/repos/alice/proj/pulls/7/merge",
                FakeResponse(405, {"message": "Please try again later"}, _CHECKING),
            ),
            (
                "GET",
                "/repos/alice/proj/pulls/7",
                FakeResponse(200, {**_PULL, **fields}),
            ),
            _compare_route(merge_base),
            *routes,
        ]
    )


_LINES = b"".join(b"line %d\n" % i for i in range(10))


def _edit(data: bytes, line: int, text: bytes) -> bytes:
    lines = data.splitlines(keepends=True)
    lines[line] = text + b"\n"
    return b"".join(lines)


def _three_way(
    old: bytes,
    ours: bytes,
    theirs: bytes,
    modes: tuple[str, str, str] = ("100644",) * 3,
) -> FakeSession:
    """``doc.md`` in the merge base, the base and the head; each content has
    its own blob (``c0``, ``c1``…), the same content the same blob."""
    shas: dict[bytes, str] = {}
    for data in (old, ours, theirs):
        shas.setdefault(data, f"c{len(shas)}")
    entries = [
        _blob("doc.md", shas[data], mode, size=len(data))
        for data, mode in zip((old, ours, theirs), modes)
    ]
    return _still_checking(
        _tree_route("mb", entries[0]),
        _tree_route("bs", entries[1]),
        _tree_route("hd", entries[2]),
        *(_blob_route(sha, data) for data, sha in shas.items()),
    )


def _merge_error(session: FakeSession) -> SourceControlError:
    with pytest.raises(SourceControlError) as caught:
        _adapter(session).merge(repo_id="alice/proj", number=7, head_sha="hd")
    return caught.value


def test_merge_stops_waiting_and_is_blocked(monkeypatch) -> None:
    waits = _no_sleep(monkeypatch)
    # Each side changed its own file: no conflict, Forgejo still checks.
    session = _still_checking(
        _tree_route("mb", _blob("a.txt", "a1"), _blob("b.txt", "b1")),
        _tree_route("bs", _blob("a.txt", "a2"), _blob("b.txt", "b1")),
        _tree_route("hd", _blob("a.txt", "a1"), _blob("b.txt", "b2")),
    )
    error = _merge_error(session)
    assert type(error) is MergeBlockedError
    assert "try again later" in str(error)
    assert "not all paths" not in str(error)
    assert error.status == 405
    assert waits == list(MERGE_CHECKING_WAITS)
    posts = [c for c in session.calls if c["method"] == "POST"]
    assert len(posts) == len(MERGE_CHECKING_WAITS) + 1


def test_merge_of_a_pull_request_that_conflicts_is_merge_conflict(monkeypatch) -> None:
    # Forgejo 9 and 11 answer a conflict as a check: 405 "Please try again
    # later", mergeable false. The same line changed on both sides tells the
    # conflict once the waits are over.
    waits = _no_sleep(monkeypatch)
    app, lib = _LINES, b"lib\n"
    session = _still_checking(
        _tree_route("mb", _blob("README.md", "r1"), _folder("src", "s1")),
        _tree_route("bs", _blob("README.md", "r2"), _folder("src", "s2")),
        _tree_route("hd", _blob("README.md", "r1"), _folder("src", "s3")),
        _tree_route("s1", _blob("app.py", "p1", size=len(app)), _blob("lib.py", "l1")),
        _tree_route(
            "s2",
            _blob("app.py", "p2", size=len(app) + 1),
            _blob("lib.py", "l1"),
        ),
        _tree_route(
            "s3",
            _blob("app.py", "p3", size=len(app) + 1),
            _blob("lib.py", "l2", size=len(lib)),
        ),
        _blob_route("p1", app),
        _blob_route("p2", _edit(app, 4, b"base side")),
        _blob_route("p3", _edit(app, 4, b"head side")),
    )
    error = _merge_error(session)
    assert type(error) is MergeConflictError
    assert str(error) == "merge conflict: changed on both sides: src/app.py"
    assert error.status == 405
    assert waits == list(MERGE_CHECKING_WAITS)
    posts = [c for c in session.calls if c["method"] == "POST"]
    assert len(posts) == len(MERGE_CHECKING_WAITS) + 1


@pytest.mark.parametrize(
    ("ours", "theirs", "conflict"),
    [
        (_edit(_LINES, 1, b"base"), _edit(_LINES, 8, b"head"), False),
        (_edit(_LINES, 4, b"base"), _edit(_LINES, 4, b"head"), True),
        (_edit(_LINES, 4, b"base"), _edit(_LINES, 5, b"head"), True),
        (_LINES + b"base end\n", _LINES + b"head end\n", True),
        (
            _edit(_LINES, 1, b"same"),
            _edit(_edit(_LINES, 1, b"same"), 8, b"head"),
            False,
        ),
    ],
    ids=["far-lines", "same-line", "next-line", "both-append", "one-change-on-both"],
)
def test_merge_of_one_file_changed_on_both_sides_compares_lines(
    monkeypatch, ours: bytes, theirs: bytes, conflict: bool
) -> None:
    # git merges two changes of one file that neither overlap nor touch.
    _no_sleep(monkeypatch)
    error = _merge_error(_three_way(_LINES, ours, theirs))
    if conflict:
        assert type(error) is MergeConflictError
        assert "doc.md" in str(error)
    else:
        assert type(error) is MergeBlockedError
        assert "not all paths" not in str(error)


def test_merge_of_a_binary_file_changed_on_both_sides_is_a_conflict(
    monkeypatch,
) -> None:
    _no_sleep(monkeypatch)
    error = _merge_error(_three_way(b"\x00one", b"\x00two", b"\x00three"))
    assert type(error) is MergeConflictError


def test_merge_of_a_blob_too_large_to_compare_is_a_conflict(monkeypatch) -> None:
    _no_sleep(monkeypatch)
    big = MAX_DIFF_BLOB + 1
    session = _still_checking(
        _tree_route("mb", _blob("big.bin", "g0", size=big)),
        _tree_route("bs", _blob("big.bin", "g1", size=big)),
        _tree_route("hd", _blob("big.bin", "g2", size=big)),
    )
    assert type(_merge_error(session)) is MergeConflictError
    assert session.find("GET", "/git/blobs/") is None


def test_merge_of_a_mode_change_against_a_content_change_merges(monkeypatch) -> None:
    # git merges the mode and the content of a path each by itself.
    _no_sleep(monkeypatch)
    session = _still_checking(
        _tree_route("mb", _blob("run.sh", "o1")),
        _tree_route("bs", _blob("run.sh", "o1", mode="100755")),
        _tree_route("hd", _blob("run.sh", "o2")),
    )
    assert type(_merge_error(session)) is MergeBlockedError
    assert session.find("GET", "/git/blobs/") is None


def test_merge_of_two_mode_changes_is_a_conflict(monkeypatch) -> None:
    _no_sleep(monkeypatch)
    session = _still_checking(
        _tree_route("mb", _blob("run.sh", "o1", mode="100644")),
        _tree_route("bs", _blob("run.sh", "o1", mode="100755")),
        _tree_route("hd", _blob("run.sh", "o1", mode="120000")),
    )
    assert type(_merge_error(session)) is MergeConflictError


@pytest.mark.parametrize(
    ("trees", "conflict"),
    [
        (
            (
                _tree_route("mb", _blob("a.txt", "a1")),
                _tree_route("bs"),
                _tree_route("hd", _blob("a.txt", "a2")),
            ),
            True,
        ),
        (
            (
                _tree_route("mb"),
                _tree_route("bs", _blob("a.txt", "a1")),
                _tree_route("hd", _blob("a.txt", "a2")),
            ),
            True,
        ),
        (
            (
                _tree_route("mb", _blob("a.txt", "a1")),
                _tree_route("bs"),
                _tree_route("hd"),
            ),
            False,
        ),
    ],
    ids=["change-against-removal", "two-new-files", "removed-on-both"],
)
def test_merge_of_a_file_added_or_removed_on_a_side(
    monkeypatch, trees: tuple, conflict: bool
) -> None:
    _no_sleep(monkeypatch)
    error = _merge_error(_still_checking(*trees))
    assert type(error) is (MergeConflictError if conflict else MergeBlockedError)
    if conflict:
        assert "a.txt" in str(error)


def test_merge_conflict_names_five_paths_at_most(monkeypatch) -> None:
    _no_sleep(monkeypatch)
    names = [f"f{i}.txt" for i in range(7)]
    session = _still_checking(
        _tree_route("mb", *(_blob(n, "o", mode="100644") for n in names)),
        _tree_route("bs", *(_blob(n, "o", mode="100755") for n in names)),
        _tree_route("hd", *(_blob(n, "o", mode="120000") for n in names)),
    )
    assert str(_merge_error(session)) == (
        "merge conflict: changed on both sides: "
        "f0.txt, f1.txt, f2.txt, f3.txt, f4.txt and 2 more"
    )


def test_merge_uses_the_live_merge_base_not_the_pull_requests(monkeypatch) -> None:
    # The builder merged the base into its branch and solved the conflict;
    # Forgejo still checks, and its pull request keeps the old merge base.
    # From the live one (the base's head), only the head changed the file.
    _no_sleep(monkeypatch)
    session = _still_checking(
        _tree_route("old", _blob("a.txt", "a0")),
        _tree_route("bs", _blob("a.txt", "a1")),
        _tree_route("hd", _blob("a.txt", "a2")),
        merge_base="bs",
    )
    session.routes[1][2]._payload["merge_base"] = "old"
    error = _merge_error(session)
    assert type(error) is MergeBlockedError
    assert session.find("GET", "/git/trees/old?") is None
    assert session.find("GET", "/compare/bs...hd") is not None


def test_merge_with_more_paths_than_it_compares_says_so(monkeypatch) -> None:
    _no_sleep(monkeypatch)
    monkeypatch.setattr(_forgejo_module(), "MAX_CONFLICT_LINE_MERGES", 1)
    ours, theirs = _edit(_LINES, 1, b"base"), _edit(_LINES, 8, b"head")
    entry = {"mode": "100644", "type": "blob"}
    session = _still_checking(
        _tree_route(
            "mb",
            {**entry, "path": "a.md", "sha": "o", "size": len(_LINES)},
            {**entry, "path": "b.md", "sha": "o", "size": len(_LINES)},
        ),
        _tree_route(
            "bs",
            {**entry, "path": "a.md", "sha": "x", "size": len(ours)},
            {**entry, "path": "b.md", "sha": "x", "size": len(ours)},
        ),
        _tree_route(
            "hd",
            {**entry, "path": "a.md", "sha": "y", "size": len(theirs)},
            {**entry, "path": "b.md", "sha": "y", "size": len(theirs)},
        ),
        _blob_route("o", _LINES),
        _blob_route("x", ours),
        _blob_route("y", theirs),
    )
    error = _merge_error(session)
    assert type(error) is MergeBlockedError
    assert str(error).endswith("(not all paths compared)")
    assert error.status == 405


@pytest.mark.parametrize(
    "pull",
    [{"mergeable": True}, {"base": {"ref": "main"}}, {"head": {"ref": "feature"}}],
    ids=["mergeable", "no-base-sha", "no-head-sha"],
)
def test_merge_still_refused_without_a_conflict_to_tell_is_blocked(
    monkeypatch, pull: dict
) -> None:
    _no_sleep(monkeypatch)
    session = _still_checking(**pull)
    with pytest.raises(MergeBlockedError) as caught:
        _adapter(session).merge(repo_id="alice/proj", number=7)
    error = caught.value
    assert type(error) is MergeBlockedError
    assert "try again later" in str(error)
    assert session.find("GET", "/compare/") is None


def test_merge_without_a_merge_base_is_blocked(monkeypatch) -> None:
    # The compare lists no commit of the head that the base lacks.
    _no_sleep(monkeypatch)
    session = _still_checking()
    session.routes[2] = (
        "GET",
        "/repos/alice/proj/compare/bs...hd",
        FakeResponse(200, {"total_commits": 0, "commits": []}),
    )
    assert type(_merge_error(session)) is MergeBlockedError
    assert session.find("GET", "/git/trees/") is None


class _FailingReads(FakeSession):
    """A FakeSession whose GETs of a path raise ``error``."""

    def __init__(self, session: FakeSession, path: str, error: Exception) -> None:
        super().__init__(session.routes)
        self.path, self.error = path, error

    def request(self, method, url, headers=None, json=None, timeout=None):
        if method == "GET" and self.path in url:
            self.calls.append({"method": method, "url": url})
            raise self.error
        return super().request(method, url, headers, json, timeout)


class _NotJson(FakeResponse):
    def json(self) -> Any:
        raise ValueError("Expecting value")


@pytest.mark.parametrize(
    ("path", "error"),
    [
        ("/git/trees/", requests.exceptions.ConnectionError("connection refused")),
        ("/git/trees/", requests.exceptions.ReadTimeout("read timed out")),
        ("/compare/", TypeError("bad")),
        ("/repos/alice/proj/pulls/7", ValueError("Expecting value")),
    ],
    ids=["connection", "timeout", "type", "not-json"],
)
def test_merge_still_refused_when_the_conflict_read_fails_is_blocked(
    monkeypatch, path: str, error: Exception
) -> None:
    _no_sleep(monkeypatch)
    session = _FailingReads(_still_checking(), path, error)
    error_raised = _merge_error(session)
    assert type(error_raised) is MergeBlockedError
    assert "try again later" in str(error_raised)
    assert session.find("GET", path) is not None


def test_merge_still_refused_when_a_body_is_not_json_is_blocked(monkeypatch) -> None:
    _no_sleep(monkeypatch)
    session = _still_checking()
    session.routes[2] = ("GET", "/compare/", _NotJson(200, {}))
    assert type(_merge_error(session)) is MergeBlockedError


def test_merge_still_refused_when_a_line_read_fails_says_not_all_compared(
    monkeypatch,
) -> None:
    _no_sleep(monkeypatch)
    ours, theirs = _edit(_LINES, 1, b"base"), _edit(_LINES, 8, b"head")
    session = _FailingReads(
        _three_way(_LINES, ours, theirs),
        "/git/blobs/",
        requests.exceptions.ConnectionError("connection refused"),
    )
    error = _merge_error(session)
    assert type(error) is MergeBlockedError
    assert str(error).endswith("(not all paths compared)")


class _Timeouts(FakeSession):
    """A FakeSession that records each request's timeout."""

    def __init__(self, session: FakeSession) -> None:
        super().__init__(session.routes)
        self.timeouts: list[tuple[str, str, float | None]] = []

    def request(self, method, url, headers=None, json=None, timeout=None):
        self.timeouts.append((method, url, timeout))
        return super().request(method, url, headers, json, timeout)


def test_the_conflict_reads_keep_to_their_budget(monkeypatch) -> None:
    _no_sleep(monkeypatch)
    module = _forgejo_module()
    session = _Timeouts(
        _three_way(_LINES, _edit(_LINES, 4, b"x"), _edit(_LINES, 4, b"y"))
    )
    assert type(_merge_error(session)) is MergeConflictError
    posts = [t for m, _u, t in session.timeouts if m == "POST"]
    reads = [t for m, _u, t in session.timeouts if m == "GET"]
    assert set(posts) == {30}
    assert reads and all(
        t is not None and 0 < t <= module.CONFLICT_READ_BUDGET for t in reads
    )
    # The budget is the reads' only: a later call waits as long as before.
    _adapter(session).get_proposal(repo_id="alice/proj", number=7)
    assert session.timeouts[-1][2] == 30

    # A spent budget: the reads stop, and the refusal stays.
    monkeypatch.setattr(module, "CONFLICT_READ_BUDGET", 0.0)
    session = _Timeouts(
        _three_way(_LINES, _edit(_LINES, 4, b"x"), _edit(_LINES, 4, b"y"))
    )
    error = _merge_error(session)
    assert type(error) is MergeBlockedError
    assert [m for m, _u, _t in session.timeouts] == ["POST"] * (
        len(MERGE_CHECKING_WAITS) + 1
    )


def test_merge_still_refused_on_a_moved_head_is_head_changed(monkeypatch) -> None:
    # A push after the merge's head was read: Forgejo checks the new head (or
    # finds it conflicts). The pinned merge can never go through.
    _no_sleep(monkeypatch)
    session = _still_checking(head={"ref": "feature", "sha": "pushed"})
    assert type(_merge_error(session)) is ProposalHeadChangedError
    assert session.find("GET", "/compare/") is None


def test_merge_conflict_and_head_changed_are_not_tried_again(monkeypatch) -> None:
    waits = _no_sleep(monkeypatch)
    for status, text, error in (
        (409, "conflict", MergeConflictError),
        (409, '{"message":"head out of date"}', ProposalHeadChangedError),
    ):
        session = FakeSession(
            [("POST", "/pulls/7/merge", FakeResponse(status, {}, text))]
        )
        with pytest.raises(error):
            _adapter(session).merge(repo_id="alice/proj", number=7, head_sha="0" * 40)
        assert len(session.calls) == 1
    assert waits == []


def test_delete_of_a_missing_branch_is_branch_not_found() -> None:
    # Forgejo answers 500 with no message; the branch's route answers 404.
    empty = '{"message":"","url":"https://forge.example.com/api/swagger"}'
    session = FakeSession(
        [
            (
                "DELETE",
                "/repos/alice/proj/branches/feature/x",
                FakeResponse(500, {}, empty),
            ),
            (
                "GET",
                "/repos/alice/proj/branches/feature/x",
                FakeResponse(404, {"message": "branch not found"}, "branch not found"),
            ),
        ]
    )
    with pytest.raises(BranchNotFoundError):
        _adapter(session).delete_branch(repo_id="alice/proj", name="feature/x")
    assert [c["method"] for c in session.calls] == ["DELETE", "GET"]


def test_delete_branch_500_with_the_branch_there_stays_an_error() -> None:
    session = FakeSession(
        [
            ("DELETE", "/repos/alice/proj/branches/feature", FakeResponse(500, {}, "")),
            (
                "GET",
                "/repos/alice/proj/branches/feature",
                FakeResponse(200, {"name": "feature", "commit": {"id": "abc"}}),
            ),
        ]
    )
    with pytest.raises(SourceControlError) as caught:
        _adapter(session).delete_branch(repo_id="alice/proj", name="feature")
    assert type(caught.value) is SourceControlError
    assert caught.value.status == 500


def test_delete_branch_other_errors_read_nothing_more() -> None:
    session = FakeSession(
        [
            (
                "DELETE",
                "/repos/alice/proj/branches/main",
                FakeResponse(403, {}, "protected"),
            )
        ]
    )
    with pytest.raises(AccessDeniedError):
        _adapter(session).delete_branch(repo_id="alice/proj", name="main")
    assert len(session.calls) == 1


def test_list_branches_of_a_missing_repository_is_repo_not_found() -> None:
    session = FakeSession([])
    with pytest.raises(RepoNotFoundError):
        _adapter(session).list_branches(repo_id="alice/missing")


def _review(review_id: int, state: str, comments_count: int) -> dict:
    return {
        "id": review_id,
        "state": state,
        "body": "",
        "comments_count": comments_count,
        "user": {"login": "bob"},
    }


def test_list_comments_gives_the_comments_on_a_line_in_time_order() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repos/alice/proj/issues/7/comments",
                FakeResponse(
                    200,
                    [
                        {
                            "id": 11,
                            "body": "general",
                            "user": {"login": "alice"},
                            "created_at": "2026-12-15T10:00:02Z",
                        }
                    ],
                ),
            ),
            (
                "GET",
                "/repos/alice/proj/pulls/7/reviews/3/comments",
                FakeResponse(
                    200,
                    [
                        {
                            "id": 12,
                            "body": "on a new line",
                            "path": "src/app.py",
                            "position": 4,
                            "original_position": 0,
                            "user": {"login": "bob"},
                            "created_at": "2026-12-15T10:00:01Z",
                        },
                        {
                            "id": 13,
                            "body": "on an old line",
                            "path": "src/app.py",
                            "position": 0,
                            "original_position": 2,
                            "user": {"login": "bob"},
                            "created_at": "2026-12-15T10:00:03Z",
                        },
                    ],
                ),
            ),
            (
                "GET",
                "/repos/alice/proj/pulls/7/reviews",
                FakeResponse(
                    200,
                    [
                        _review(3, "COMMENT", 2),
                        _review(4, "APPROVED", 0),
                        _review(5, "PENDING", 1),
                    ],
                ),
            ),
        ]
    )
    comments = _adapter(session).list_comments(repo_id="alice/proj", number=7)
    assert [(c.id, c.path, c.line, c.body, c.author) for c in comments] == [
        ("12", "src/app.py", 4, "on a new line", "bob"),
        ("11", None, None, "general", "alice"),
        ("13", "src/app.py", 2, "on an old line", "bob"),
    ]
    # A review with no comment, and a draft, are not read.
    assert session.find("GET", "/reviews/4/comments") is None
    assert session.find("GET", "/reviews/5/comments") is None


def test_add_comment_on_a_line_gives_the_comment_of_its_review() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/repos/alice/proj/pulls/7/reviews",
                FakeResponse(200, _review(3, "COMMENT", 1)),
            ),
            (
                "GET",
                "/repos/alice/proj/pulls/7/reviews/3/comments",
                FakeResponse(
                    200,
                    [
                        {
                            "id": 12,
                            "body": "look here",
                            "path": "src/app.py",
                            "position": 4,
                            "user": {"login": "bob"},
                            "created_at": "2026-12-15T10:00:01Z",
                        }
                    ],
                ),
            ),
        ]
    )
    comment = _adapter(session).add_comment(
        repo_id="alice/proj", number=7, body="look here", path="src/app.py", line=4
    )
    assert (comment.id, comment.path, comment.line, comment.author) == (
        "12",
        "src/app.py",
        4,
        "bob",
    )
    call = session.find("POST", "/pulls/7/reviews")
    assert call is not None
    assert call["json"]["comments"] == [
        {"path": "src/app.py", "body": "look here", "new_position": 4}
    ]


def _branch(sha: str) -> FakeResponse:
    return FakeResponse(200, {"name": "slides/deck", "commit": {"id": sha}})


_CHANGED = FakeResponse(
    201, {"commit": {"sha": "new-1", "commit": {"message": "Save", "author": {}}}}
)


def _conditional(adapter: ForgejoAdapter, *files: FileWrite, base: str = "base-1"):
    return adapter.upsert_files(
        repo_id="abi/ws",
        files=files or (FileWrite("slides/deck/deck.json", "{}"),),
        message="Save",
        branch="slides/deck",
        expected_head=base,
    )


def test_a_conditional_write_sends_every_file_as_it_was_on_the_base() -> None:
    session = FakeSession(
        [
            ("GET", "/repos/abi/ws/branches/slides/deck", _branch("base-1")),
            (
                "GET",
                "/repos/abi/ws/contents/slides/deck/deck.json?ref=base-1",
                FakeResponse(200, {"sha": "blob-at-base"}),
            ),
            ("POST", "/repos/abi/ws/contents", _CHANGED),
        ]
    )

    commit = _conditional(
        _adapter(session),
        FileWrite("slides/deck/deck.json", "{}"),
        FileWrite("slides/deck/project.json", "{}"),
    )

    assert commit.sha == "new-1"
    reads = [c["url"] for c in session.calls if "/contents/" in c["url"]]
    assert reads and all(url.endswith("?ref=base-1") for url in reads)
    posts = [c for c in session.calls if c["method"] == "POST"]
    assert len(posts) == 1  # one commit, through change-files, even for one file
    assert [
        (op["path"], op["operation"], op.get("sha")) for op in posts[0]["json"]["files"]
    ] == [
        ("slides/deck/deck.json", "update", "blob-at-base"),
        ("slides/deck/project.json", "create", None),
    ]


def test_a_conditional_write_of_one_file_uses_change_files() -> None:
    session = FakeSession(
        [
            ("GET", "/repos/abi/ws/branches/slides/deck", _branch("base-1")),
            ("POST", "/repos/abi/ws/contents", _CHANGED),
        ]
    )
    _conditional(_adapter(session))
    assert not [c for c in session.calls if c["method"] == "PUT"]
    assert session.find("POST", "/repos/abi/ws/contents") is not None


def test_a_conditional_write_on_a_branch_that_moved_posts_nothing() -> None:
    session = FakeSession(
        [("GET", "/repos/abi/ws/branches/slides/deck", _branch("other"))]
    )

    with pytest.raises(HeadMovedError) as refused:
        _conditional(_adapter(session))

    assert refused.value.head == "other"
    assert not [c for c in session.calls if c["method"] == "POST"]


def test_a_conditional_write_forgejo_refuses_is_a_moved_head_never_retried() -> None:
    """Another writer changed the file between the head check and the commit:
    Forgejo refuses the blob sha; the write is answered with the new head."""
    session = SequencingSession(
        [
            (
                "GET",
                "/repos/abi/ws/branches/slides/deck",
                [_branch("base-1"), _branch("newer")],
            ),
            (
                "GET",
                "/repos/abi/ws/contents/slides/deck/deck.json",
                [FakeResponse(200, {"sha": "blob-at-base"})],
            ),
            (
                "POST",
                "/repos/abi/ws/contents",
                [
                    FakeResponse(422, {}, "sha does not match [given: blob-at-base]"),
                    _CHANGED,
                ],
            ),
        ]
    )

    with pytest.raises(HeadMovedError) as refused:
        _conditional(_adapter(session))

    assert refused.value.head == "newer"
    assert len([c for c in session.calls if c["method"] == "POST"]) == 1


def test_a_conditional_write_is_never_made_file_by_file() -> None:
    session = FakeSession(
        [
            ("GET", "/repos/abi/ws/branches/slides/deck", _branch("base-1")),
            (
                "POST",
                "/repos/abi/ws/contents",
                FakeResponse(405, {}, "method not allowed"),
            ),
        ]
    )
    with pytest.raises(NotImplementedError):
        _conditional(_adapter(session))
    assert not [c for c in session.calls if c["method"] in ("PUT", "DELETE")]


def test_a_conditional_write_on_a_missing_branch_is_not_found() -> None:
    session = FakeSession([])
    with pytest.raises(BranchNotFoundError):
        _conditional(_adapter(session))


# -- branch protection --------------------------------------------------------

_RULES = "/repos/abi/web/branch_protections"
_SERVICE_ONLY = {
    "enable_push": True,
    "enable_push_whitelist": True,
    "push_whitelist_usernames": ["abi-bot"],
    "push_whitelist_teams": [],
    "push_whitelist_deploy_keys": False,
    "unprotected_file_patterns": "",
    "enable_merge_whitelist": True,
    "merge_whitelist_usernames": ["abi-bot"],
    "merge_whitelist_teams": [],
    "apply_to_admins": True,
}
_ME = ("GET", "/api/v1/user", FakeResponse(200, {"login": "abi-bot"}))


class RulesForge:
    """The protection rules of one repository as Forgejo 9 and 11 keep them (read
    on both): the exact name wins over each pattern, and the older pattern over the
    younger one. `renames`: Forgejo 11, which has the call that renames a branch."""

    def __init__(self, *branches: str, renames: bool = False):
        self.branches, self.renames = set(branches), renames
        self.rules: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []

    def rule(self, name: str, **settings) -> None:
        made = f"2026-12-01T09:00:{len(self.calls):02}Z"
        self.calls.append(("made", name))
        self.rules[name] = {**settings, "rule_name": name, "created_at": made}

    def wins(self, branch: str) -> str:
        if branch in self.rules:
            return branch
        special = [n for n in self.rules if set(n) & set("*[")]
        held = [n for n in special if fnmatch.fnmatchcase(branch, n)]
        return min(held, key=lambda n: self.rules[n]["created_at"], default="")

    def request(self, method, url, headers=None, json=None, timeout=None):
        path = unquote(url.split("/api/v1", 1)[1])
        what, _, name = path.removeprefix("/repos/abi/web/").partition("/")
        if path == "/user":
            return FakeResponse(200, {"login": "abi-bot"})
        if what == "branches" and method == "PATCH":
            return FakeResponse(404 if self.renames else 405, {}, "x")
        if what == "branches" and name in self.branches:
            wins = self.wins(name)
            return FakeResponse(200, {"effective_branch_protection_name": wins})
        if what == "branch_protections" and not name:
            if method == "GET":
                return FakeResponse(200, list(self.rules.values()))
            self.rule(json["rule_name"], **json)
            return FakeResponse(201, {})
        if what == "branch_protections" and name in self.rules:
            self.calls.append((method, name))
            if method == "DELETE":
                del self.rules[name]
                return FakeResponse(204, None)
            if method == "PATCH":
                self.rules[name].update(json)
            return FakeResponse(200, dict(self.rules[name]))
        return FakeResponse(404 if path != "/repos/abi/web" else 200, {}, "x")


def _guard(forge: RulesForge, branch: str = "main") -> None:
    ForgejoAdapter(
        base_url="https://forge.example.com", admin_token="t", session=forge
    ).set_branch_protection(repo_id="abi/web", branch=branch, service_only=True)


def _held(forge: RulesForge, name: str) -> dict:
    made = {"branch_name", "rule_name", "created_at"}
    return {k: v for k, v in forge.rules[name].items() if k not in made}


@pytest.mark.parametrize(
    ("branch", "rule"),
    [
        ("main", "[m]ain"),
        ("release/1", "[r]elease/1"),
        ("_x", "_[x]"),
        ("x{y},z", "[x]\\{y\\}\\,z"),
        ("a]b", "[a]\\]b"),
    ],
)
def test_the_rule_for_the_service_only_is_a_pattern_of_the_one_branch(
    branch, rule
) -> None:
    """A rule of the exact name goes with a rename of the branch on Forgejo 11."""
    session = FakeSession(
        [
            _ME,
            ("GET", "/branches/", FakeResponse(200, {"name": branch})),
            ("POST", _RULES, FakeResponse(201, {})),
        ]
    )
    with contextlib.suppress(SourceControlError):  # this forge says nothing wins
        _guard(session, branch)  # type: ignore[arg-type]
    made = session.find("POST", _RULES)
    assert made is not None
    assert made["json"] == {"branch_name": rule, "rule_name": rule, **_SERVICE_ONLY}


def test_a_branch_with_no_letter_or_digit_gets_no_rule_for_the_service_only() -> None:
    with pytest.raises(ValidationError):
        _guard(RulesForge("é"), "é")


@pytest.mark.parametrize("renames", [False, True])
def test_a_rule_of_the_exact_name_becomes_the_pattern(renames) -> None:
    forge = RulesForge("main", renames=renames)
    forge.rule("main", required_approvals=2, enable_push=True)
    for _ in range(2):
        _guard(forge)
    assert list(forge.rules) == ["[m]ain"]
    assert _held(forge, "[m]ain") == {"required_approvals": 2, **_SERVICE_ONLY}


def test_an_older_pattern_keeps_the_rule_of_the_exact_name_too() -> None:
    """`release/*` wins over a younger pattern: only the exact name wins over it.
    Each call leaves the rules as they are, with no moment without them."""
    forge = RulesForge("release/1")
    forge.rule("release/*", required_approvals=2, enable_push=True)
    for _ in range(3):
        _guard(forge, "release/1")
    assert set(forge.rules) == {"release/*", "[r]elease/1", "release/1"}
    assert forge.wins("release/1") == "release/1"
    for name in ("[r]elease/1", "release/1"):
        assert _held(forge, name) == {"required_approvals": 2, **_SERVICE_ONLY}
    assert not [c for c in forge.calls if c[0] == "DELETE"]


def test_an_older_pattern_is_an_error_where_a_branch_can_be_renamed() -> None:
    forge = RulesForge("release/1", renames=True)
    forge.rule("release/*", enable_push=True)
    for _ in range(2):  # and the branch is protected all the same
        with pytest.raises(SourceControlError, match="makes it again"):
            _guard(forge, "release/1")
        assert forge.wins("release/1") == "release/1"
    # An administrator does what it says.
    del forge.rules["release/*"]
    forge.rule("release/*", enable_push=True)
    _guard(forge, "release/1")
    assert set(forge.rules) == {"release/*", "[r]elease/1"}
    assert forge.wins("release/1") == "[r]elease/1"


def test_a_pattern_of_other_branches_does_not_keep_the_exact_name() -> None:
    forge = RulesForge("main", renames=True)
    forge.rule("release/*", enable_push=True)
    forge.rule("main", enable_push=True)
    _guard(forge)
    assert set(forge.rules) == {"release/*", "[m]ain"}


def test_a_forge_that_can_t_say_whether_it_renames_is_an_error(monkeypatch) -> None:
    forge = RulesForge("release/1")
    forge.rule("release/*", enable_push=True)
    request = forge.request

    def down(method, url, **kwargs):
        if method == "PATCH" and "/branches/" in url:
            return FakeResponse(502, {}, "bad gateway")
        return request(method, url, **kwargs)

    monkeypatch.setattr(forge, "request", down)
    with pytest.raises(SourceControlError, match="502"):
        _guard(forge, "release/1")


def test_set_branch_protection_changes_the_rules_that_exist_and_only_what_it_names() -> (
    None
):
    forge = RulesForge("main")
    forge.rule("main", required_approvals=0, block_on_rejected_reviews=True)
    adapter = _adapter(forge)  # type: ignore[arg-type]
    for _ in range(2):
        adapter.set_branch_protection(
            repo_id="abi/web",
            branch="main",
            required_approvals=2,
            required_checks=["ci"],
        )
        _guard(forge)  # the approvals and the checks stay as they are
    assert _held(forge, "[m]ain") == {
        "block_on_rejected_reviews": True,
        "enable_approvals_whitelist": False,
        "required_approvals": 2,
        "enable_status_check": True,
        "status_check_contexts": ["ci"],
        **_SERVICE_ONLY,
    }
    assert list(forge.rules) == ["[m]ain"]


def test_set_branch_protection_keeps_what_the_pattern_rule_of_the_branch_asks() -> None:
    """The rule named as the branch wins over `release/*`: it starts as that rule."""
    held = {
        "branch_name": "",
        "rule_name": "release/*",
        "enable_push": False,
        "push_whitelist_teams": ["web"],
        "required_approvals": 2,
        "enable_status_check": True,
        "status_check_contexts": ["ci"],
        "block_on_rejected_reviews": True,
        "created_at": "2026-12-01T09:00:00Z",
        "updated_at": "2026-12-01T09:00:00Z",
    }
    branch = {"name": "release/1", "effective_branch_protection_name": "release/*"}
    session = FakeSession(
        [
            _ME,
            ("GET", "/branches/release%2F1", FakeResponse(200, branch)),
            ("GET", f"{_RULES}/release%2F%2A", FakeResponse(200, held)),
            ("POST", _RULES, FakeResponse(201, {})),
        ]
    )
    _adapter(session).set_branch_protection(
        repo_id="abi/web", branch="release/1", required_checks=[]
    )
    [made] = (c["json"] for c in session.calls if c["method"] == "POST")
    assert made == {
        "branch_name": "release/1",
        "rule_name": "release/1",
        "required_approvals": 2,
        "block_on_rejected_reviews": True,
        "enable_push": False,
        "push_whitelist_teams": ["web"],
        "enable_status_check": False,  # what the call names wins
        "status_check_contexts": [],
    }


def test_set_branch_protection_makes_no_rule_when_the_pattern_s_can_t_be_read() -> None:
    branch = {"name": "release/1", "effective_branch_protection_name": "release/*"}
    session = FakeSession(
        [
            _ME,
            ("GET", "/branches/release%2F1", FakeResponse(200, branch)),
            ("GET", f"{_RULES}/release%2F%2A", FakeResponse(500, {"message": "x"})),
            ("POST", _RULES, FakeResponse(201, {})),
        ]
    )
    with pytest.raises(SourceControlError):
        _adapter(session).set_branch_protection(
            repo_id="abi/web", branch="release/1", service_only=True
        )
    assert session.find("POST", _RULES) is None


@pytest.mark.parametrize(
    ("repository", "raised"),
    [
        (FakeResponse(200, {"name": "web"}), BranchNotFoundError),
        (FakeResponse(404, {"message": "x"}), RepoNotFoundError),
    ],
    ids=["no branch", "no repository"],
)
def test_set_branch_protection_makes_no_rule_for_a_branch_that_is_not_there(
    repository, raised
) -> None:
    """Forgejo does not say which pattern will hold it, and a rule of its name
    would take that pattern's approvals from it the day it comes."""
    session = FakeSession(
        [
            _ME,
            ("GET", _RULES, FakeResponse(404, {"message": "x"})),
            ("GET", "/branches/release%2F2", FakeResponse(404, {"message": "x"})),
            ("GET", "/repos/abi/web", repository),
            ("POST", _RULES, FakeResponse(201, {})),
        ]
    )
    with pytest.raises(raised):
        _adapter(session).set_branch_protection(
            repo_id="abi/web", branch="release/2", service_only=True
        )
    assert session.find("POST", _RULES) is None


def test_set_branch_protection_that_another_writer_just_made_is_changed() -> None:
    session = SequencingSession(
        [
            ("GET", "/branches/main", [FakeResponse(200, {"name": "main"})]),
            (
                "GET",
                f"{_RULES}/main",
                [FakeResponse(404, {"message": "x"}), FakeResponse(200, {})],
            ),
            (
                "POST",
                _RULES,
                [FakeResponse(403, {"message": "Branch protection already exist"})],
            ),
            ("PATCH", f"{_RULES}/main", [FakeResponse(200, {})]),
        ]
    )
    _adapter(session).set_branch_protection(
        repo_id="abi/web", branch="main", required_approvals=1
    )
    assert [c["method"] for c in session.calls if "branch_protections" in c["url"]] == [
        "GET",
        "GET",
        "POST",
        "GET",
        "PATCH",
    ]


def test_set_branch_protection_that_the_forge_refuses_is_an_error() -> None:
    session = FakeSession(
        [
            _ME,
            ("GET", "/branches/main", FakeResponse(200, {"name": "main"})),
            ("POST", _RULES, FakeResponse(403, {"message": "must be an admin"})),
        ]
    )
    with pytest.raises(AccessDeniedError):
        _adapter(session).set_branch_protection(
            repo_id="abi/web", branch="main", service_only=True
        )


# -- acting as a user -----------------------------------------------------------


def _open(adapter: ForgejoAdapter, **values: Any):
    return adapter.create_proposal(
        repo_id="alice/proj",
        title="Add feature",
        body="body",
        source_branch="feature",
        target_branch="main",
        **values,
    )


def test_a_proposal_is_opened_and_merged_as_a_user_with_sudo() -> None:
    session = FakeSession(
        [
            ("POST", "/pulls/7/merge", FakeResponse(200, {"sha": "abc"})),
            ("POST", "/pulls", FakeResponse(201, _PULL)),
        ]
    )
    adapter = _adapter(session)
    assert adapter.acts_as_users is True
    _open(adapter, as_user="alice")
    adapter.merge(repo_id="alice/proj", number=7, head_sha="a" * 40, as_user="alice")
    _open(adapter)
    adapter.merge(repo_id="alice/proj", number=7)
    assert [call["headers"].get("Sudo") for call in session.calls] == [
        "alice",
        "alice",
        None,
        None,
    ]
    # The administrator's token carries it: no token of the user is used.
    assert {c["headers"]["Authorization"] for c in session.calls} == {
        "token admin-token"
    }
    assert session.calls[1]["json"] == {"Do": "merge", "head_commit_id": "a" * 40}


@pytest.mark.parametrize(
    ("status", "text"),
    [
        (403, "Only administrators allowed to sudo."),
        (404, "The target couldn't be found."),
        (405, "User not allowed to merge PR"),
    ],
)
def test_what_forgejo_refuses_to_the_user_is_access_denied(status, text) -> None:
    adapter = _adapter(
        FakeSession([("POST", "/pulls", FakeResponse(status, {}, text))])
    )
    with pytest.raises(AccessDeniedError) as refused:
        adapter.merge(repo_id="alice/proj", number=7, as_user="alice")
    assert refused.value.status == status
    if status != 405:
        with pytest.raises(AccessDeniedError):
            _open(adapter, as_user="alice")


@pytest.mark.parametrize(
    ("status", "text", "error"),
    [
        (405, "not allowed to merge [reason: Not enough approvals]", MergeBlockedError),
        (409, "head out of date", ProposalHeadChangedError),
        (409, "conflict", MergeConflictError),
        (502, "bad gateway", SourceControlError),
    ],
)
def test_any_other_refused_merge_as_a_user_is_the_merge_s_own(
    status, text, error
) -> None:
    adapter = _adapter(
        FakeSession([("POST", "/pulls/7/merge", FakeResponse(status, {}, text))])
    )
    with pytest.raises(error) as refused:
        adapter.merge(repo_id="alice/proj", number=7, as_user="alice")
    assert not isinstance(refused.value, AccessDeniedError)


def test_an_answer_that_is_no_list_does_not_say_that_there_is_no_user() -> None:
    adapter = _adapter(FakeSession([("GET", "/admin/users", FakeResponse(200))]))
    with pytest.raises(SourceControlError, match="list of users"):
        adapter.find_user(external_id="p-1")
    adapter = _adapter(FakeSession([("GET", "/admin/users", FakeResponse(200, []))]))
    assert adapter.find_user(external_id="p-1") is None


@pytest.mark.parametrize(
    ("answer", "held"),
    [("owner", "admin"), ("admin", "admin"), ("write", "write"), ("read", "read")]
    + [("none", None)],
)
def test_the_permission_of_a_user(answer, held) -> None:
    session = FakeSession(
        [("GET", "/permission", FakeResponse(200, {"permission": answer}))]
    )
    found = _adapter(session).permission_of(repo_id="alice/proj", username="bob")
    assert found == held
    assert session.calls[0]["url"].endswith(
        "/repos/alice/proj/collaborators/bob/permission"
    )


def test_only_an_answer_says_that_a_user_has_no_permission() -> None:
    def ask(answer: FakeResponse) -> str | None:
        adapter = _adapter(FakeSession([("GET", "/permission", answer)]))
        return adapter.permission_of(repo_id="alice/proj", username="bob")

    assert ask(FakeResponse(404, {}, "user does not exist")) is None
    for odd in (
        FakeResponse(502, {}, "bad gateway"),
        FakeResponse(200, {}),
        FakeResponse(200, []),
        FakeResponse(200, {"permission": "?"}),
    ):
        with pytest.raises(SourceControlError):
            ask(odd)


def _opened_by(users: Any, pull: Any) -> bool:
    session = FakeSession(
        [
            ("GET", "/admin/users", FakeResponse(200, users)),
            ("GET", "/pulls/7", FakeResponse(200, pull)),
        ]
    )
    return _adapter(session).opened_by(
        repo_id="alice/proj", number=7, external_id="usr_1"
    )


def test_who_opened_a_proposal_is_told_by_the_account_s_id() -> None:
    alice = {"id": 8, "login": "alice-2", "login_name": "usr_1"}
    # Renamed since, or between the two reads: the id stays.
    assert _opened_by([alice], {"user": {"id": 8, "login": "alice"}}) is True
    # Another account that took the name.
    assert _opened_by([alice], {"user": {"id": 9, "login": "alice-2"}}) is False
    # An older account that is still bound to the principal is theirs too.
    older = {"id": 3, "login": "old", "login_name": "usr_1"}
    assert _opened_by([older, alice], {"user": {"id": 3, "login": "old"}}) is True
    # An account of the list that is bound to someone else, one that is deleted.
    other = {"id": 9, "login": "bob", "login_name": "usr_2"}
    assert _opened_by([alice, other], {"user": {"id": 9, "login": "bob"}}) is False
    assert _opened_by([alice], {"user": {"id": -1, "login": "Ghost"}}) is False
    assert _opened_by([], {"user": {"id": 8, "login": "alice"}}) is False


@pytest.mark.parametrize(
    ("users", "pull"),
    [
        ({}, {"user": {"id": 8}}),
        ([{"login": "alice", "login_name": "usr_1"}], {"user": {"id": 8}}),
        ([{"id": 0, "login_name": "usr_1"}], {"user": {"id": 0}}),
        ([{"id": 8, "login_name": "usr_1"}], {"user": {"login": "alice"}}),
        ([{"id": 8, "login_name": "usr_1"}], {"user": None}),
        ([{"id": 8, "login_name": "usr_1"}], {}),
        ([{"id": 8, "login_name": "usr_1"}], []),
    ],
)
def test_an_answer_without_an_id_does_not_say_who_opened_it(users, pull) -> None:
    with pytest.raises(SourceControlError):
        _opened_by(users, pull)


@pytest.mark.parametrize(
    ("head", "branch"),
    [
        ({"ref": "agent/a", "label": "agent/a"}, "agent/a"),
        # Merged, then its branch deleted: the forge gives the pull request's own ref.
        ({"ref": "refs/pull/7/head", "label": "agent/a", "repo_id": 3}, "agent/a"),
        ({"ref": "refs/pull/7/head", "repo_id": 3}, "refs/pull/7/head"),
        # From a fork that was deleted: `main` is the fork's, not this repository's.
        (
            {"ref": "refs/pull/7/head", "label": "main", "repo_id": -1},
            "refs/pull/7/head",
        ),
        (None, ""),
    ],
)
def test_a_pull_request_keeps_the_name_of_its_deleted_branch(
    head: dict | None, branch: str
) -> None:
    pull = {"number": 7, "state": "closed", "merged": True, "head": head}
    pull["base"] = {"ref": "main", "repo_id": 3}
    assert ForgejoAdapter._to_proposal("alice/proj", pull).source_branch == branch


def test_the_present_name_is_the_one_that_the_forge_gives() -> None:
    # Forgejo answers the old name with a redirect, which the session follows.
    now = {"id": 1, "name": "new", "owner": {"login": "acme"}}
    session = FakeSession([("GET", "/repos/acme/old", FakeResponse(200, now))])
    assert _adapter(session).present_name(repo_id="acme/old") == "acme/new"
    with pytest.raises(RepoNotFoundError):
        _adapter(session).present_name(repo_id="acme/gone")
    nameless = FakeSession([("GET", "/repos/acme/old", FakeResponse(200, {"id": 1}))])
    with pytest.raises(SourceControlError):
        _adapter(nameless).present_name(repo_id="acme/old")
