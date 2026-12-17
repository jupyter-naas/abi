from __future__ import annotations

from typing import Any

import pytest
from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    ForgejoAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    PROPOSAL_OPEN,
    REVIEW_APPROVED,
    AccessDeniedError,
    BranchNameConflictError,
    FileWrite,
    MergeBlockedError,
    MergeConflictError,
    ProposalNotFoundError,
    RepoExistsError,
    RepoNotFoundError,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    GenericSourceControlSecondaryAdapterTest,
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


def test_list_repos_maps_search_results() -> None:
    session = FakeSession(
        [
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
            )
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
            ("GET", "/users/alice/tokens", FakeResponse(200, [])),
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


def test_merge_405_maps_to_merge_blocked() -> None:
    session = FakeSession(
        [("POST", "/repos/alice/proj/pulls/7/merge", FakeResponse(405, {}, "blocked"))]
    )
    adapter = _adapter(session)
    with pytest.raises(MergeBlockedError):
        adapter.merge(repo_id="alice/proj", number=7)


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

    monkeypatch.setattr(
        "naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter.time.sleep",
        lambda *_a, **_k: None,
    )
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


# -- forge access follows IAM (C4) and acts as the user (C5) ----------------------------


def test_proposal_operations_are_made_as_the_actor_with_sudo() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/pulls/7/reviews",
                FakeResponse(
                    200, {"id": 1, "state": "APPROVED", "user": {"login": "bob"}}
                ),
            ),
            ("POST", "/pulls/7/merge", FakeResponse(200, {})),
            (
                "POST",
                "/issues/7/comments",
                FakeResponse(201, {"id": 2, "body": "b", "user": {"login": "bob"}}),
            ),
            ("POST", "/repos/abi/proj/pulls", FakeResponse(201, _PULL)),
        ]
    )
    adapter = _adapter(session)
    adapter.create_proposal(
        repo_id="abi/proj",
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
        actor="bob",
    )
    adapter.add_comment(repo_id="abi/proj", number=7, body="b", actor="bob")
    adapter.submit_review(repo_id="abi/proj", number=7, event="approve", actor="bob")
    adapter.merge(repo_id="abi/proj", number=7, actor="bob")
    writes = [c for c in session.calls if c["method"] == "POST"]
    assert len(writes) == 4
    for call in writes:
        # The admin token authenticates; the forge acts as (and records) bob.
        assert call["headers"]["Authorization"] == "token admin-token"
        assert call["headers"]["Sudo"] == "bob"


def test_without_an_actor_no_sudo_header_is_sent() -> None:
    session = FakeSession([("POST", "/pulls/7/merge", FakeResponse(200, {}))])
    _adapter(session).merge(repo_id="abi/proj", number=7)
    (call,) = session.calls
    assert "Sudo" not in call["headers"]


def _token_names(session: FakeSession) -> list[str]:
    return [
        c["url"].rsplit("/", 1)[-1] for c in session.calls if c["method"] == "DELETE"
    ]


def test_a_minted_token_names_its_expiry_and_expired_ones_are_deleted(
    monkeypatch,
) -> None:
    import naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter as forgejo

    monkeypatch.setattr(forgejo.time, "time", lambda: 1_000_000)
    session = FakeSession(
        [
            ("PATCH", "/admin/users/alice", FakeResponse(200, {})),
            (
                "GET",
                "/users/alice/tokens",
                FakeResponse(
                    200,
                    [
                        # Minted before tokens named their expiry: no end.
                        {"id": 1, "name": "abi-alice-1a2b3c4d"},
                        {"id": 2, "name": "abi-env-1-999999-0a0b0c0d"},
                        {"id": 3, "name": "abi-env-1-1000500-0e0f0a0b"},
                        {"id": 4, "name": "a-token-the-user-made"},
                    ],
                ),
            ),
            ("DELETE", "/users/alice/tokens/", FakeResponse(204)),
            ("POST", "/users/alice/tokens", FakeResponse(201, {"sha1": "tok"})),
        ]
    )
    adapter = ForgejoAdapter(
        base_url="https://forge.example.com",
        admin_token="admin-token",
        session=session,
        git_token_ttl_seconds=600,
    )
    assert adapter.mint_git_token(user_id="alice", label="laptop") == "tok"
    assert _token_names(session) == ["1", "2"]
    mint = session.find("POST", "/users/alice/tokens")
    assert mint is not None
    name = mint["json"]["name"]
    assert name.startswith("abi-laptop-1000600-")
    assert mint["json"]["scopes"] == ["write:repository"]
    deletes = [c for c in session.calls if c["method"] == "DELETE"]
    assert all(c["headers"]["Authorization"].startswith("Basic ") for c in deletes)


def test_revoking_the_tokens_of_a_label_leaves_the_others() -> None:
    session = FakeSession(
        [
            ("PATCH", "/admin/users/alice", FakeResponse(200, {})),
            (
                "GET",
                "/users/alice/tokens",
                FakeResponse(
                    200,
                    [
                        {"id": 1, "name": "abi-env-1-9999999999-0a0b0c0d"},
                        {"id": 2, "name": "abi-env-12-9999999999-0a0b0c0d"},
                        {"id": 3, "name": "abi-laptop-9999999999-0a0b0c0d"},
                        {"id": 4, "name": "a-token-the-user-made"},
                    ],
                ),
            ),
            ("DELETE", "/users/alice/tokens/", FakeResponse(204)),
            # The user's binding, kept when the password is reset.
            (
                "GET",
                "/api/v1/users/alice",
                FakeResponse(200, {"login": "alice", "login_name": "p-1"}),
            ),
        ]
    )
    adapter = _adapter(session)
    assert adapter.revoke_git_tokens(user_id="alice", label="env-1") == 1
    reset = session.find("PATCH", "/admin/users/alice")
    assert reset is not None and reset["json"]["login_name"] == "p-1"
    assert _token_names(session) == ["1"]
    session.calls.clear()
    assert adapter.revoke_git_tokens(user_id="alice") == 3
    assert _token_names(session) == ["1", "2", "3"]


def test_remove_collaborator_deletes_and_tolerates_one_who_is_not() -> None:
    session = FakeSession(
        [("DELETE", "/repos/abi/proj/collaborators/alice", FakeResponse(204))]
    )
    adapter = _adapter(session)
    adapter.remove_collaborator(repo_id="abi/proj", username="alice")
    assert session.find("DELETE", "/collaborators/alice") is not None
    # Not a collaborator (or already removed): nothing to do.
    adapter.remove_collaborator(repo_id="abi/proj", username="bob")


def test_list_user_repos_reads_them_as_the_user_and_skips_their_own() -> None:
    page_one = [
        {"full_name": f"abi/r{i}", "owner": {"login": "abi"}} for i in range(50)
    ]
    session = SequencingSession(
        [
            (
                "GET",
                "/user/repos",
                [
                    FakeResponse(200, page_one),
                    FakeResponse(
                        200,
                        [
                            {"full_name": "alice/own", "owner": {"login": "alice"}},
                            {"full_name": "abi/last", "owner": {"login": "abi"}},
                        ],
                    ),
                    FakeResponse(200, []),  # a short page is not the last one
                ],
            ),
            ("GET", "/collaborators/alice", [FakeResponse(204)] * 60),
        ]
    )
    repos = _adapter(session).list_user_repos(username="alice")
    assert repos[-1] == "abi/last" and len(repos) == 51
    assert "alice/own" not in repos
    listed = [c for c in session.calls if "/user/repos" in c["url"]]
    assert all(c["headers"]["Sudo"] == "alice" for c in listed)


def test_required_approvals_reads_the_rules_that_match_the_branch() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repos/abi/proj/branch_protections",
                FakeResponse(
                    200,
                    [
                        {"rule_name": "main", "required_approvals": 1},
                        {"rule_name": "release/*", "required_approvals": 2},
                    ],
                ),
            )
        ]
    )
    adapter = _adapter(session)
    assert adapter.required_approvals(repo_id="abi/proj", branch="main") == 1
    assert adapter.required_approvals(repo_id="abi/proj", branch="release/1") == 2
    assert adapter.required_approvals(repo_id="abi/proj", branch="dev") == 0


class PasswordForge:
    """A forge that keeps one password per user, as Forgejo does: the PATCH of
    an admin sets it, and a basic-auth call with another one gets 401. Calls
    can be slowed down to interleave threads."""

    def __init__(
        self,
        *,
        delay: float = 0.0,
        users: list[dict] | None = None,
        page_size: int | None = None,
    ):
        import threading

        self.passwords: dict[str, str] = {}
        self.tokens: dict[str, list[dict]] = {}
        self.deleted: list[tuple[str, str]] = []
        self.users = users or []
        self.delay = delay
        self.lock = threading.Lock()
        self.calls: list[dict] = []
        self._next = 0
        # Forgejo's [api] MAX_RESPONSE_ITEMS: None gives everything on page 1.
        self.page_size = page_size

    def _page(self, items: list, path: str) -> list:
        import re

        found = re.search(r"page=(\d+)", path)
        assert found is not None
        page = int(found.group(1))
        if self.page_size is None:
            return list(items) if page == 1 else []
        start = (page - 1) * self.page_size
        return list(items[start : start + self.page_size])

    def request(self, method, url, headers=None, json=None, timeout=None):
        import base64
        import re
        import time as _time

        self.calls.append(
            {"method": method, "url": url, "headers": headers, "json": json}
        )
        path = url.split("/api/v1", 1)[1]
        if method == "GET" and path.startswith("/admin/users?"):
            return FakeResponse(200, self._page(self.users, path))
        m = re.fullmatch(r"/admin/users/([^/?]+)", path)
        if method == "PATCH" and m:
            if json and "password" in json:
                with self.lock:
                    self.passwords[m.group(1)] = json["password"]
            return FakeResponse(200, {})
        m = re.match(r"/users/([^/?]+)/tokens", path)
        if m:
            user = m.group(1)
            _time.sleep(self.delay)
            auth = (headers or {}).get("Authorization", "")
            given = (
                base64.b64decode(auth.removeprefix("Basic ")).decode().split(":", 1)[1]
            )
            if given != self.passwords.get(user):
                return FakeResponse(
                    401, {"message": "user does not exist [uid: 0]"}, "unauthorized"
                )
            if method == "GET":
                return FakeResponse(200, self._page(self.tokens.get(user, []), path))
            if method == "POST":
                with self.lock:
                    self._next += 1
                    self.tokens.setdefault(user, []).append(
                        {"id": self._next, "name": json["name"]}
                    )
                return FakeResponse(201, {"sha1": f"tok-{self._next}"})
            if method == "DELETE":
                token_id = path.rsplit("/", 1)[1]
                self.deleted.append((user, token_id))
                self.tokens[user] = [
                    t for t in self.tokens.get(user, []) if str(t["id"]) != token_id
                ]
                return FakeResponse(204)
        m = re.fullmatch(r"/users/([^/?]+)", path)
        if method == "GET" and m:
            return FakeResponse(
                200, {"login": m.group(1), "login_name": f"p-{m.group(1)}"}
            )
        return FakeResponse(404, {"message": "not found"}, "not found")


def test_concurrent_mints_of_one_user_never_overwrite_each_others_password() -> None:
    """The credential helper mints at each fetch and push: two at once (two
    environments, an IDE's auto-fetch) must both get a token."""
    from concurrent.futures import ThreadPoolExecutor

    forge = PasswordForge(delay=0.02)
    adapter = _adapter(forge)  # type: ignore[arg-type]
    with ThreadPoolExecutor(max_workers=4) as pool:
        tokens = list(
            pool.map(
                lambda i: adapter.mint_git_token(user_id="alice", external_id="p-1"),
                range(4),
            )
        )
    assert len(set(tokens)) == 4 and all(t.startswith("tok-") for t in tokens)


def test_a_mint_refused_once_by_another_process_reset_is_tried_again() -> None:
    """Another engine process may reset the password between our reset and
    our call: one 401 is tried again with a new password."""
    forge = PasswordForge()
    real = forge.request
    state = {"stolen": False}

    def request(method, url, headers=None, json=None, timeout=None):
        if (
            method == "POST"
            and url.endswith("/users/alice/tokens")
            and not state["stolen"]
        ):
            state["stolen"] = True
            forge.passwords["alice"] = "someone-elses"
        return real(method, url, headers=headers, json=json, timeout=timeout)

    forge.request = request  # type: ignore[method-assign]
    assert _adapter(forge).mint_git_token(user_id="alice").startswith("tok-")  # type: ignore[arg-type]


def test_the_sweep_deletes_expired_tokens_of_every_user_and_skips_admins(
    monkeypatch,
) -> None:
    """Short-lived without a new mint: a token of a user who never mints again
    (suspended, deleted, gone) ends all the same."""
    import naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter as forgejo

    monkeypatch.setattr(forgejo.time, "time", lambda: 1_000_000)
    forge = PasswordForge(
        users=[
            {"id": 1, "login": "alice", "login_name": "p-alice", "is_admin": False},
            {"id": 2, "login": "bob", "login_name": "p-bob", "is_admin": False},
            {"id": 3, "login": "root", "login_name": "root", "is_admin": True},
        ]
    )
    forge.tokens = {
        "alice": [
            {"id": 11, "name": "abi-personal-999999-0a0b0c0d"},
            {"id": 12, "name": "abi-personal-1000500-0a0b0c0d"},
        ],
        "bob": [{"id": 21, "name": "abi-bob-1a2b3c4d"}, {"id": 22, "name": "mine"}],
        "root": [{"id": 31, "name": "abi-root-1a2b3c4d"}],
    }
    assert _adapter(forge).sweep_git_tokens() == 2  # type: ignore[arg-type]
    assert sorted(forge.deleted) == [("alice", "11"), ("bob", "21")]
    resets = [c for c in forge.calls if c["method"] == "PATCH"]
    assert all(c["json"]["login_name"] in ("p-alice", "p-bob") for c in resets)
    assert not any("/admin/users/root" in c["url"] for c in resets)


def test_the_sweep_leaves_users_of_an_external_auth_source_alone() -> None:
    """An LDAP or OAuth user (``source_id`` not 0) keeps its source: no
    password reset, no move to the local login."""
    forge = PasswordForge(
        users=[
            {"id": 1, "login": "jdoe", "login_name": "uid=jdoe", "source_id": 2, "is_admin": False},
            {"id": 2, "login": "alice", "login_name": "p-alice", "source_id": 0, "is_admin": False},
        ]
    )
    forge.tokens = {"alice": [{"id": 11, "name": "abi-x-1-0a0b0c0d"}]}
    assert _adapter(forge).sweep_git_tokens() == 1  # type: ignore[arg-type]
    resets = [c["url"] for c in forge.calls if c["method"] == "PATCH"]
    assert resets and all("/admin/users/alice" in url for url in resets)


def test_one_user_the_sweep_cannot_act_as_does_not_stop_it() -> None:
    """2FA (401 twice) or a prohibited login (403): logged, and the next user
    is swept all the same."""
    forge = PasswordForge(
        users=[
            {"id": 1, "login": "locked", "login_name": "p-locked", "source_id": 0},
            {"id": 2, "login": "alice", "login_name": "p-alice", "source_id": 0},
        ]
    )
    forge.tokens = {"alice": [{"id": 11, "name": "abi-x-1-0a0b0c0d"}]}
    real = forge.request

    def request(method, url, headers=None, json=None, timeout=None):
        if "/users/locked/tokens" in url:
            return FakeResponse(403, {"message": "user is prohibited"}, "prohibited")
        return real(method, url, headers=headers, json=json, timeout=timeout)

    forge.request = request  # type: ignore[method-assign]
    assert _adapter(forge).sweep_git_tokens() == 1  # type: ignore[arg-type]
    assert ("alice", "11") in forge.deleted



def test_list_user_repos_keeps_collaborations_only() -> None:
    """A repository the user reaches through a team is no collaboration:
    remove_collaborator cannot take it away, so it is never counted dropped."""
    session = FakeSession(
        [
            (
                "GET",
                "/user/repos",
                FakeResponse(
                    200,
                    [
                        {"full_name": "abi/shared-with-alice", "owner": {"login": "abi"}},
                        {"full_name": "abi/through-a-team", "owner": {"login": "abi"}},
                    ],
                ),
            ),
            ("GET", "/repos/abi/shared-with-alice/collaborators/alice", FakeResponse(204)),
        ]
    )
    assert _adapter(session).list_user_repos(username="alice") == ["abi/shared-with-alice"]


@pytest.mark.parametrize(
    "branch, required",
    [
        ("release/1", 2),
        ("release/1/hotfix", 3),
        ("release/1/x", 0),
        ("main", 1),
        ("mainline", 0),
    ],
)
def test_protection_rules_match_branches_as_forgejo_globs_do(
    branch: str, required: int
) -> None:
    """``*`` stops at ``/``, ``**`` does not (Forgejo's glob)."""
    session = FakeSession(
        [
            (
                "GET",
                "/repos/abi/proj/branch_protections",
                FakeResponse(
                    200,
                    [
                        {"rule_name": "main", "required_approvals": 1},
                        {"rule_name": "release/*", "required_approvals": 2},
                        {"rule_name": "release/**/hotfix", "required_approvals": 3},
                    ],
                ),
            )
        ]
    )
    assert _adapter(session).required_approvals(repo_id="abi/proj", branch=branch) == required



def test_a_collaborator_check_that_fails_counts_as_a_collaboration() -> None:
    """One check the forge does not answer must not stop the mint: the
    repository is kept, so IAM is asked and the removal still runs."""
    session = FakeSession(
        [
            (
                "GET",
                "/user/repos",
                FakeResponse(200, [{"full_name": "abi/flaky", "owner": {"login": "abi"}}]),
            ),
            (
                "GET",
                "/repos/abi/flaky/collaborators/alice",
                FakeResponse(500, {"message": "boom"}, "boom"),
            ),
        ]
    )
    assert _adapter(session).list_user_repos(username="alice") == ["abi/flaky"]


def test_list_branches_reads_every_page() -> None:
    """Forgejo gives a page at a time (30 by default, 50 at most)."""
    pages = {
        1: [{"name": f"b{i}", "commit": {"id": f"{i:040x}"}} for i in range(50)],
        2: [{"name": "documents/ws-1/last", "commit": {"id": "f" * 40}}],
    }

    class Paged(FakeSession):
        def request(self, method, url, headers=None, json=None, timeout=None):
            self.calls.append({"method": method, "url": url, "json": json})
            page = int(url.rsplit("page=", 1)[1])
            return FakeResponse(200, pages.get(page, []))

    names = [b.name for b in _adapter(Paged([])).list_branches(repo_id="abi/mono")]
    assert len(names) == 51 and names[-1] == "documents/ws-1/last"


def test_get_branch_reads_one_branch_by_name() -> None:
    from naas_abi_core.services.source_control.SourceControlPorts import (
        BranchNotFoundError,
    )

    session = FakeSession(
        [
            (
                "GET",
                "/repos/abi/mono/branches/documents/ws-1/x",
                FakeResponse(
                    200, {"name": "documents/ws-1/x", "commit": {"id": "a" * 40}}
                ),
            )
        ]
    )
    branch = _adapter(session).get_branch(repo_id="abi/mono", name="documents/ws-1/x")
    assert branch.name == "documents/ws-1/x" and branch.commit_sha == "a" * 40
    with pytest.raises(BranchNotFoundError):
        _adapter(FakeSession([])).get_branch(repo_id="abi/mono", name="nope")



@pytest.mark.parametrize("page_size", [20, 50])
def test_list_branches_reads_until_an_empty_page(page_size: int) -> None:
    """A server whose MAX_RESPONSE_ITEMS is under 50 gives shorter pages."""
    branches = [{"name": f"b{i}", "commit": {"id": "a" * 40}} for i in range(45)]

    class Paged(FakeSession):
        def request(self, method, url, headers=None, json=None, timeout=None):
            page = int(url.rsplit("page=", 1)[1])
            start = (page - 1) * page_size
            return FakeResponse(200, branches[start : start + page_size])

    names = [b.name for b in _adapter(Paged([])).list_branches(repo_id="abi/mono")]
    assert len(names) == 45


def test_list_branches_stops_when_the_server_ignores_the_page() -> None:
    class Same(FakeSession):
        def request(self, method, url, headers=None, json=None, timeout=None):
            self.calls.append({"method": method, "url": url})
            return FakeResponse(200, [{"name": "main", "commit": {"id": "a" * 40}}])

    session = Same([])
    _adapter(session).list_branches(repo_id="abi/mono")
    assert len(session.calls) <= 1000


# A Forgejo whose [api] MAX_RESPONSE_ITEMS is under 50 gives shorter pages: a
# short page is not the last one (#904 review, C4).


def test_the_sweep_reads_every_page_of_users_and_of_tokens(monkeypatch) -> None:
    import naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter as forgejo

    monkeypatch.setattr(forgejo.time, "time", lambda: 1_000_000)
    users = [
        {"id": i, "login": f"u{i}", "login_name": f"p-u{i}", "is_admin": False}
        for i in range(45)
    ]
    forge = PasswordForge(users=users, page_size=20)
    forge.tokens = {
        f"u{i}": [{"id": 1000 + i, "name": "abi-x-1-0a0b0c0d"}] for i in range(45)
    }
    forge.tokens["u0"] = [
        {"id": 100 + n, "name": "abi-x-1-0a0b0c0d"} for n in range(45)
    ]
    assert _adapter(forge).sweep_git_tokens() == 45 + 44  # type: ignore[arg-type]
    assert not any(forge.tokens.values())


def test_the_sweep_stops_when_the_server_ignores_the_page() -> None:
    class Same(PasswordForge):
        def _page(self, items: list, path: str) -> list:
            return list(items)

    forge = Same(
        users=[{"id": 1, "login": "alice", "login_name": "p-alice", "is_admin": False}]
    )
    forge.tokens = {"alice": [{"id": 11, "name": "mine"}]}
    assert _adapter(forge).sweep_git_tokens() == 0  # type: ignore[arg-type]
    listed = [c for c in forge.calls if c["method"] == "GET"]
    assert len(listed) <= 4


@pytest.mark.parametrize("page_size", [20, 50])
def test_list_user_repos_reads_until_an_empty_page(page_size: int) -> None:
    repos = [{"full_name": f"abi/r{i}", "owner": {"login": "abi"}} for i in range(45)]

    class Paged(FakeSession):
        def request(self, method, url, headers=None, json=None, timeout=None):
            if "/user/repos" in url:
                page = int(url.rsplit("page=", 1)[1])
                start = (page - 1) * page_size
                return FakeResponse(200, repos[start : start + page_size])
            return FakeResponse(204)  # a collaborator of each

    listed = _adapter(Paged([])).list_user_repos(username="alice")
    assert listed == [f"abi/r{i}" for i in range(45)]


@pytest.mark.parametrize("page_size", [20, 50])
def test_list_repos_reads_until_an_empty_page(page_size: int) -> None:
    repos = [
        {"name": f"r{i}", "full_name": f"abi/r{i}", "owner": {"login": "abi"}}
        for i in range(45)
    ]

    class Paged(FakeSession):
        def request(self, method, url, headers=None, json=None, timeout=None):
            page = int(url.rsplit("page=", 1)[1])
            start = (page - 1) * page_size
            return FakeResponse(200, {"data": repos[start : start + page_size]})

    assert len(_adapter(Paged([])).list_repos()) == 45
