from __future__ import annotations

import base64
import json as jsonlib
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from naas_abi_core.services.source_control.adapters.secondary.GitLabAdapter import (
    GitLabAdapter,
    _count_lines,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.names import full_repo_id
from naas_abi_core.services.source_control.SourceControlPorts import (
    CHECK_FAILURE,
    CHECK_PENDING,
    CHECK_SUCCESS,
    PROPOSAL_CLOSED,
    PROPOSAL_MERGED,
    PROPOSAL_OPEN,
    REVIEW_APPROVED,
    REVIEW_CHANGES_REQUESTED,
    REVIEW_COMMENT,
    AccessDeniedError,
    BranchNameConflictError,
    BranchNotFoundError,
    FileWrite,
    MergeBlockedError,
    MergeConflictError,
    ProposalHeadChangedError,
    ProposalMergedError,
    ProposalNotFoundError,
    RepoExistsError,
    RepoNotFoundError,
    SourceControlError,
    ValidationError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    CollaboratorContract,
    GenericSourceControlSecondaryAdapterTest,
)

API = "https://gitlab.example.com/api/v4"
# Fake values only.
TOKEN = "fake-bot-token-0001"
MINTED = "fake-project-token-0002"
PROJECT = "/projects/grp%2Fproj"
HEAD = "a" * 40
BASE = "b" * 40


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: Any = None,
        headers: dict[str, str] | None = None,
        text: str | None = None,
    ):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = (
            text
            if text is not None
            else (jsonlib.dumps(payload) if payload is not None else "")
        )
        self.content = self.text.encode()

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("no JSON")
        return self._payload


class FakeSession:
    """Routes (method, url substring) to a response, or to a list of responses
    given one after another (the last one stays). Records every call, and
    refuses any URL that is not under the API."""

    def __init__(self, routes: list[tuple[str, str, Any]]):
        self.routes = [(m, s, r if isinstance(r, list) else [r]) for m, s, r in routes]
        self.calls: list[dict] = []

    def request(
        self, method, url, headers=None, json=None, timeout=None, allow_redirects=True
    ):
        assert url.startswith(f"{API}/"), f"a request left the API: {url}"
        assert allow_redirects is False
        self.calls.append(
            {"method": method, "url": url, "headers": headers, "json": json}
        )
        for m, substring, responses in self.routes:
            if m == method and substring in url:
                return responses.pop(0) if len(responses) > 1 else responses[0]
        return FakeResponse(404, {"message": "404 Not Found"})

    def find(self, method: str, substring: str) -> dict | None:
        for call in self.calls:
            if call["method"] == method and substring in call["url"]:
                return call
        return None

    def one(self, method: str, substring: str) -> dict:
        call = self.find(method, substring)
        assert call is not None, f"no {method} call to {substring}"
        return call

    def all(self, method: str, substring: str = "") -> list[dict]:
        return [
            c for c in self.calls if c["method"] == method and substring in c["url"]
        ]


def _adapter(session: FakeSession, **kwargs: Any) -> GitLabAdapter:
    pauses: list[float] = []
    adapter = GitLabAdapter(
        api_url=API, token=TOKEN, session=session, sleep=pauses.append, **kwargs
    )
    adapter.pauses = pauses  # type: ignore[attr-defined]
    return adapter


_PROJECT_JSON = {
    "id": 42,
    "path": "proj",
    "name": "Proj",
    "path_with_namespace": "grp/proj",
    "namespace": {"full_path": "grp"},
    "default_branch": "main",
    "http_url_to_repo": "https://gitlab.example.com/grp/proj.git",
    "web_url": "https://gitlab.example.com/grp/proj",
    "visibility": "private",
}


def _mr(**fields: Any) -> dict:
    mr = {
        "id": 900,
        "iid": 7,
        "title": "Add feature",
        "description": "body",
        "state": "opened",
        "source_branch": "feature",
        "target_branch": "main",
        "author": {"username": "bot"},
        "has_conflicts": False,
        "detailed_merge_status": "mergeable",
        "web_url": "https://gitlab.example.com/grp/proj/-/merge_requests/7",
        "sha": HEAD,
        "diff_refs": {"base_sha": BASE, "start_sha": BASE, "head_sha": HEAD},
    }
    mr.update(fields)
    return mr


class TestGitLabAdapter(GenericSourceControlSecondaryAdapterTest):
    @pytest.fixture
    def adapter_class(self):
        return GitLabAdapter


# -- plumbing -----------------------------------------------------------------


def test_the_token_goes_in_its_header_to_the_api_only() -> None:
    session = FakeSession(
        [("GET", f"{PROJECT}/repository/branches", FakeResponse(200, []))]
    )
    _adapter(session).list_branches(repo_id="grp/proj")
    call = session.calls[0]
    assert call["url"].startswith(f"{API}{PROJECT}/repository/branches")
    assert call["headers"]["PRIVATE-TOKEN"] == TOKEN
    assert "Authorization" not in call["headers"]


def test_a_redirect_is_not_followed() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/branches",
                FakeResponse(302, {}, {"Location": "https://elsewhere.example/x"}),
            )
        ]
    )
    with pytest.raises(SourceControlError) as caught:
        _adapter(session).list_branches(repo_id="grp/proj")
    assert caught.value.status == 302
    assert len(session.calls) == 1
    assert TOKEN not in str(caught.value)


def test_the_repr_hides_the_token() -> None:
    adapter = _adapter(FakeSession([]))
    assert TOKEN not in repr(adapter)
    assert API in repr(adapter)


def test_an_api_url_that_is_not_http_is_refused() -> None:
    with pytest.raises(ValueError):
        GitLabAdapter(api_url="ftp://gitlab.example.com/api/v4", token=TOKEN)
    with pytest.raises(ValueError):
        GitLabAdapter(api_url=API, token=" ")


def test_http_is_refused_except_on_a_loopback_host() -> None:
    # The token would go in clear text.
    with pytest.raises(ValueError, match="https"):
        GitLabAdapter(api_url="http://gitlab.example.com/api/v4", token=TOKEN)
    for url in ("http://localhost:8929/api/v4", "http://127.0.0.1/api/v4"):
        assert url in repr(GitLabAdapter(api_url=url, token=TOKEN))


@pytest.mark.parametrize(
    "repo_id",
    [
        "proj",
        "grp//proj",
        "grp/../proj",
        "grp/sub/",
        "/grp/proj",
        "grp/sub%2Fx/proj",
        "/".join(["g"] * 21) + "/proj",  # an owner of 21 segments
    ],
)
def test_a_repo_id_that_is_not_a_project_path_is_not_found(repo_id: str) -> None:
    session = FakeSession([])
    with pytest.raises(RepoNotFoundError):
        _adapter(session).list_branches(repo_id=repo_id)
    assert session.calls == []


def test_the_adapter_says_that_owners_can_nest() -> None:
    assert GitLabAdapter.nested_owners is True


def test_a_branch_name_is_one_encoded_segment() -> None:
    session = FakeSession(
        [("DELETE", "/repository/branches/feature%2Fx", FakeResponse(204))]
    )
    _adapter(session).delete_branch(repo_id="grp/proj", name="feature/x")
    assert session.find("DELETE", "/repository/branches/feature%2Fx") is not None


def test_a_file_path_is_one_encoded_segment_and_dot_segments_are_refused() -> None:
    session = FakeSession([])
    with pytest.raises(ValidationError):
        _adapter(session).get_file(repo_id="grp/proj", path="a/../b", ref="main")
    assert session.calls == []


# -- errors ---------------------------------------------------------------------


def test_a_401_with_a_good_token_names_the_bot_and_the_reason() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/merge_requests/7/notes",
                FakeResponse(401, {"message": "401 Unauthorized"}),
            ),
            ("GET", "/user", FakeResponse(200, {"id": 5, "username": "abi-bot"})),
        ]
    )
    with pytest.raises(AccessDeniedError) as caught:
        _adapter(session).add_comment(repo_id="grp/proj", number=7, body="hi")
    assert "GitLab refused this to abi-bot: 401 Unauthorized" in str(caught.value)
    assert len(session.all("GET", "/user")) == 1


def test_a_401_with_a_refused_token_says_the_token_is_refused() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/branches",
                FakeResponse(401, {"message": "401 Unauthorized"}),
            ),
            ("GET", "/user", FakeResponse(401, {"message": "401 Unauthorized"})),
        ]
    )
    with pytest.raises(AccessDeniedError) as caught:
        _adapter(session).list_branches(repo_id="grp/proj")
    assert "GitLab refused the token" in str(caught.value)


def test_a_403_is_access_denied() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/branches",
                FakeResponse(403, {"message": "403 Forbidden"}),
            )
        ]
    )
    with pytest.raises(AccessDeniedError):
        _adapter(session).list_branches(repo_id="grp/proj")


def test_a_429_carries_its_retry_after_and_does_not_sleep() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/branches",
                FakeResponse(429, {"message": "Retry later"}, {"Retry-After": "30"}),
            )
        ]
    )
    adapter = _adapter(session)
    with pytest.raises(SourceControlError) as caught:
        adapter.list_branches(repo_id="grp/proj")
    assert caught.value.status == 429
    assert caught.value.retry_after == "30"  # type: ignore[attr-defined]
    assert adapter.pauses == []  # type: ignore[attr-defined]


def test_a_5xx_is_a_source_control_error_with_its_status() -> None:
    session = FakeSession(
        [("GET", "/repository/branches", FakeResponse(502, None, text="Bad gateway"))]
    )
    with pytest.raises(SourceControlError) as caught:
        _adapter(session).list_branches(repo_id="grp/proj")
    assert caught.value.status == 502
    assert "Bad gateway" in str(caught.value)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Invalid reference name: x", "Invalid reference name: x"),
        (["first problem", "second problem"], "first problem; second problem"),
        (
            {"name": ["is too long"], "path": ["is invalid", "is reserved"]},
            "name: is too long; path: is invalid; is reserved",
        ),
    ],
)
def test_gitlab_messages_of_each_shape_are_one_line(
    message: Any, expected: str
) -> None:
    session = FakeSession(
        [("POST", "/repository/branches", FakeResponse(400, {"message": message}))]
    )
    with pytest.raises(ValidationError) as caught:
        _adapter(session).create_branch(repo_id="grp/proj", name="x", from_ref="main")
    assert str(caught.value) == expected


def test_gitlab_error_field_is_read_when_there_is_no_message() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/branches",
                FakeResponse(403, {"error": "insufficient_scope"}),
            )
        ]
    )
    with pytest.raises(AccessDeniedError, match="insufficient_scope"):
        _adapter(session).list_branches(repo_id="grp/proj")


def test_no_error_text_holds_the_token_even_when_gitlab_echoes_it() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/branches",
                FakeResponse(422, {"message": f"bad token {TOKEN}\nline two"}),
            )
        ]
    )
    with pytest.raises(ValidationError) as caught:
        _adapter(session).list_branches(repo_id="grp/proj")
    assert TOKEN not in str(caught.value)
    assert "\n" not in str(caught.value)
    assert "***" in str(caught.value)


# -- repositories ----------------------------------------------------------------


def test_ensure_repo_reads_an_existing_project() -> None:
    session = FakeSession([("GET", PROJECT, FakeResponse(200, _PROJECT_JSON))])
    repo = _adapter(session).ensure_repo(owner="grp", name="proj")
    assert (repo.owner, repo.name, repo.default_branch, repo.private) == (
        "grp",
        "proj",
        "main",
        True,
    )
    assert session.find("POST", "/projects") is None


def test_ensure_repo_makes_a_missing_project_in_its_namespace() -> None:
    session = FakeSession(
        [
            ("GET", PROJECT, FakeResponse(404, {"message": "404 Project Not Found"})),
            (
                "GET",
                "/namespaces/grp",
                FakeResponse(200, {"id": 11, "full_path": "grp"}),
            ),
            ("POST", "/projects", FakeResponse(201, _PROJECT_JSON)),
        ]
    )
    repo = _adapter(session).ensure_repo(
        owner="grp", name="proj", private=False, auto_init=False
    )
    assert repo.name == "proj"
    assert session.one("POST", "/projects")["json"] == {
        "namespace_id": 11,
        "path": "proj",
        "name": "proj",
        "visibility": "public",
        "initialize_with_readme": False,
    }


def test_create_repo_maps_a_taken_name_to_repo_exists() -> None:
    session = FakeSession(
        [
            ("GET", "/namespaces/grp", FakeResponse(200, {"id": 11})),
            (
                "POST",
                "/projects",
                FakeResponse(400, {"message": {"path": ["has already been taken"]}}),
            ),
        ]
    )
    with pytest.raises(RepoExistsError):
        _adapter(session).create_repo(owner="grp", name="Proj")


def test_create_repo_with_a_group_makes_projects_there_only() -> None:
    session = FakeSession([])
    with pytest.raises(ValidationError):
        _adapter(session, group="grp").create_repo(owner="other", name="proj")
    assert session.calls == []


def test_list_repos_of_a_group_reads_every_page() -> None:
    page1 = FakeResponse(200, [_PROJECT_JSON], {"X-Next-Page": "2"})
    page2 = FakeResponse(200, [{**_PROJECT_JSON, "path": "other"}], {"X-Next-Page": ""})
    session = FakeSession(
        [
            (
                "GET",
                "/groups/grp/projects?include_subgroups=true&per_page=100&page=1",
                page1,
            ),
            (
                "GET",
                "/groups/grp/projects?include_subgroups=true&per_page=100&page=2",
                page2,
            ),
        ]
    )
    repos = _adapter(session, group="grp").list_repos()
    assert [r.name for r in repos] == ["proj", "other"]


def test_list_repos_without_a_group_lists_the_bots_projects() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/projects?membership=true&min_access_level=30",
                FakeResponse(200, [_PROJECT_JSON]),
            )
        ]
    )
    assert [r.owner for r in _adapter(session).list_repos()] == ["grp"]


def test_list_repos_gives_projects_in_subgroups_with_the_subgroup_as_owner() -> None:
    nested = {
        **_PROJECT_JSON,
        "path": "deep",
        "path_with_namespace": "grp/sub/deep",
        "namespace": {"full_path": "grp/sub"},
    }
    no_namespace = {
        **_PROJECT_JSON,
        "path": "deeper",
        "path_with_namespace": "grp/sub/deeper",
        "namespace": None,
    }
    odd = {
        **_PROJECT_JSON,
        "path": "odd",
        "path_with_namespace": "grp//odd",
        "namespace": {"full_path": "grp/"},
    }
    session = FakeSession(
        [
            (
                "GET",
                "/projects?membership=true",
                FakeResponse(200, [_PROJECT_JSON, nested, no_namespace, odd]),
            )
        ]
    )
    assert [(r.owner, r.name) for r in _adapter(session).list_repos()] == [
        ("grp", "proj"),
        ("grp/sub", "deep"),
        ("grp/sub", "deeper"),
    ]


def test_list_repos_stops_at_a_thousand() -> None:
    many = [{**_PROJECT_JSON, "path": f"p{i}"} for i in range(100)]
    pages = [FakeResponse(200, many, {"X-Next-Page": str(n + 2)}) for n in range(20)]
    session = FakeSession([("GET", "/projects?", pages)])
    # Twenty full pages, each with a next one: the list reads ten.
    assert len(_adapter(session).list_repos()) == 1_000
    assert len(session.calls) == 10


def test_delete_repo_deletes_the_project() -> None:
    session = FakeSession(
        [("DELETE", PROJECT, FakeResponse(202, {"message": "202 Accepted"}))]
    )
    _adapter(session).delete_repo(repo_id="grp/proj")
    assert session.find("DELETE", PROJECT) is not None


def test_delete_repo_of_a_missing_project_is_not_found() -> None:
    session = FakeSession(
        [("DELETE", PROJECT, FakeResponse(404, {"message": "404 Project Not Found"}))]
    )
    with pytest.raises(RepoNotFoundError):
        _adapter(session).delete_repo(repo_id="grp/proj")


def test_add_collaborator_adds_a_member_then_changes_its_level() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/users?username=alice",
                FakeResponse(200, [{"id": 3, "username": "alice"}]),
            ),
            (
                "POST",
                f"{PROJECT}/members",
                FakeResponse(409, {"message": "Member already exists"}),
            ),
            ("PUT", f"{PROJECT}/members/3", FakeResponse(200, {})),
        ]
    )
    _adapter(session).add_collaborator(
        repo_id="grp/proj", username="alice", permission="read"
    )
    assert session.one("POST", "/members")["json"] == {
        "user_id": 3,
        "access_level": 20,
    }
    assert session.one("PUT", "/members/3")["json"] == {"access_level": 20}


def test_add_collaborator_of_an_unknown_user_is_invalid() -> None:
    session = FakeSession([("GET", "/users?username=nobody", FakeResponse(200, []))])
    with pytest.raises(ValidationError):
        _adapter(session).add_collaborator(repo_id="grp/proj", username="nobody")


# -- files ---------------------------------------------------------------------------


def test_list_contents_maps_the_tree_and_reads_every_page() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/tree?path=docs&ref=main&per_page=100&page=1",
                FakeResponse(
                    200,
                    [{"name": "a.md", "path": "docs/a.md", "type": "blob"}],
                    {"X-Next-Page": "2"},
                ),
            ),
            (
                "GET",
                "/repository/tree?path=docs&ref=main&per_page=100&page=2",
                FakeResponse(
                    200,
                    [
                        {"name": "img", "path": "docs/img", "type": "tree"},
                        {"name": "lib", "path": "docs/lib", "type": "commit"},
                    ],
                ),
            ),
        ]
    )
    entries = _adapter(session).list_contents(
        repo_id="grp/proj", path="docs/", ref="main"
    )
    assert [(e.path, e.type) for e in entries] == [
        ("docs/img", "dir"),
        ("docs/a.md", "file"),
        ("docs/lib", "submodule"),
    ]


def test_get_file_decodes_base64_and_reads_the_default_branch_without_ref() -> None:
    encoded = base64.b64encode(b"# Hello\n").decode()
    session = FakeSession(
        [
            (
                "GET",
                "/repository/files/docs%2FREADME.md?ref=main",
                FakeResponse(
                    200,
                    {
                        "file_name": "README.md",
                        "file_path": "docs/README.md",
                        "size": 8,
                        "encoding": "base64",
                        "content": encoded,
                    },
                ),
            ),
            ("GET", PROJECT, FakeResponse(200, _PROJECT_JSON)),
        ]
    )
    found = _adapter(session).get_file(repo_id="grp/proj", path="docs/README.md")
    assert (found.path, found.name, found.text, found.is_binary) == (
        "docs/README.md",
        "README.md",
        "# Hello\n",
        False,
    )


def test_get_file_of_a_binary_file_keeps_its_bytes() -> None:
    raw = b"\x89PNG\r\n\x1a\n\xff"
    session = FakeSession(
        [
            (
                "GET",
                "/repository/files/logo.png?ref=main",
                FakeResponse(
                    200,
                    {
                        "file_name": "logo.png",
                        "file_path": "logo.png",
                        "size": 9,
                        "encoding": "base64",
                        "content": base64.b64encode(raw).decode(),
                    },
                ),
            )
        ]
    )
    found = _adapter(session).get_file(repo_id="grp/proj", path="logo.png", ref="main")
    assert found.is_binary and found.text is None and found.data == raw


_COMMIT = {
    "id": HEAD,
    "title": "Landing",
    "message": "Landing\n\nbody",
    "author_name": "bot",
    "authored_date": "2026-12-07T10:00:00Z",
}


def test_upsert_files_makes_one_commit_of_creates_updates_and_deletes() -> None:
    session = FakeSession(
        [
            (
                "HEAD",
                "/repository/files/new.md?ref=feature",
                FakeResponse(404, None, text=""),
            ),
            (
                "HEAD",
                "/repository/files/old.md?ref=feature",
                FakeResponse(200, None, text=""),
            ),
            (
                "HEAD",
                "/repository/files/gone.md?ref=feature",
                FakeResponse(200, None, text=""),
            ),
            (
                "HEAD",
                "/repository/files/absent.md?ref=feature",
                FakeResponse(404, None, text=""),
            ),
            ("POST", "/repository/commits", FakeResponse(201, _COMMIT)),
        ]
    )
    commit = _adapter(session).upsert_files(
        repo_id="grp/proj",
        files=[
            FileWrite(path="new.md", content="new"),
            FileWrite(path="old.md", content=b"\x00old"),
            FileWrite(path="gone.md", content="", delete=True),
            FileWrite(path="absent.md", content="", delete=True),
        ],
        message="Landing\n\nbody",
        branch="feature",
        author_name="Ada",
        author_email="ada@example.com",
    )
    assert (commit.sha, commit.message, commit.author) == (HEAD, "Landing", "bot")
    posts = session.all("POST", "/repository/commits")
    assert len(posts) == 1
    body = posts[0]["json"]
    assert body["branch"] == "feature" and body["author_email"] == "ada@example.com"
    assert [(a["action"], a["file_path"]) for a in body["actions"]] == [
        ("create", "new.md"),
        ("update", "old.md"),
        ("delete", "gone.md"),
    ]
    assert base64.b64decode(body["actions"][1]["content"]) == b"\x00old"
    assert body["actions"][1]["encoding"] == "base64"


def test_upsert_files_reads_again_and_tries_once_more_after_a_race() -> None:
    session = FakeSession(
        [
            (
                "HEAD",
                "/repository/files/new.md",
                [FakeResponse(404, None, text=""), FakeResponse(200, None, text="")],
            ),
            (
                "POST",
                "/repository/commits",
                [
                    FakeResponse(
                        400, {"message": "A file with this name already exists"}
                    ),
                    FakeResponse(201, _COMMIT),
                ],
            ),
        ]
    )
    _adapter(session).upsert_file(
        repo_id="grp/proj", path="new.md", content="x", message="m", branch="feature"
    )
    posts = session.all("POST", "/repository/commits")
    assert [p["json"]["actions"][0]["action"] for p in posts] == ["create", "update"]


def test_a_conditional_write_is_refused_and_sends_nothing() -> None:
    session = FakeSession([])
    with pytest.raises(NotImplementedError, match="expected_head"):
        _adapter(session).upsert_files(
            repo_id="g/r",
            files=[FileWrite(path="a", content="a")],
            message="m",
            branch="dev",
            expected_head="0" * 40,
        )
    assert session.calls == []


def test_upsert_files_with_only_missing_deletes_changes_nothing() -> None:
    session = FakeSession(
        [("HEAD", "/repository/files/", FakeResponse(404, None, text=""))]
    )
    with pytest.raises(ValidationError):
        _adapter(session).upsert_files(
            repo_id="grp/proj",
            files=[FileWrite(path="a", content="", delete=True)],
            message="m",
            branch="b",
        )
    assert session.find("POST", "/repository/commits") is None


# -- commits and branches ------------------------------------------------------------------


def test_list_commits_reads_a_ref_with_a_limit() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/commits?ref_name=feature&per_page=5",
                FakeResponse(200, [_COMMIT]),
            )
        ]
    )
    commits = _adapter(session).list_commits(repo_id="grp/proj", ref="feature", limit=5)
    assert [c.sha for c in commits] == [HEAD]


def test_list_commits_above_a_page_reads_pages_up_to_the_limit() -> None:
    page = [{**_COMMIT, "id": f"{n:040x}"} for n in range(100)]
    session = FakeSession(
        [("GET", "/repository/commits", FakeResponse(200, page, {"X-Next-Page": "2"}))]
    )
    commits = _adapter(session).list_commits(repo_id="grp/proj", limit=150)
    assert len(commits) == 150
    assert [c["url"].count("per_page=") for c in session.calls] == [1, 1]


def test_list_branches_maps_protection_and_reads_every_page() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/branches?per_page=100&page=1",
                FakeResponse(
                    200,
                    [{"name": "main", "commit": {"id": BASE}, "protected": True}],
                    {"X-Next-Page": "2"},
                ),
            ),
            (
                "GET",
                "/repository/branches?per_page=100&page=2",
                FakeResponse(
                    200,
                    [{"name": "feature", "commit": {"id": HEAD}}],
                    {"X-Next-Page": ""},
                ),
            ),
        ]
    )
    branches = _adapter(session).list_branches(repo_id="grp/proj")
    assert [(b.name, b.commit_sha, b.protected) for b in branches] == [
        ("main", BASE, True),
        ("feature", HEAD, False),
    ]


def test_list_branches_of_a_missing_project_is_not_found() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/branches",
                FakeResponse(404, {"message": "404 Project Not Found"}),
            )
        ]
    )
    with pytest.raises(RepoNotFoundError):
        _adapter(session).list_branches(repo_id="grp/proj")


def test_create_branch_posts_branch_and_ref() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/repository/branches?branch=landing%2Fx&ref=main",
                FakeResponse(201, {"name": "landing/x", "commit": {"id": BASE}}),
            )
        ]
    )
    branch = _adapter(session).create_branch(
        repo_id="grp/proj", name="landing/x", from_ref="main"
    )
    assert (branch.name, branch.commit_sha) == ("landing/x", BASE)


def test_create_branch_that_exists_is_a_name_conflict() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/repository/branches",
                FakeResponse(400, {"message": "Branch already exists"}),
            )
        ]
    )
    with pytest.raises(BranchNameConflictError):
        _adapter(session).create_branch(repo_id="grp/proj", name="x", from_ref="main")


def test_delete_branch_that_is_missing_is_branch_not_found() -> None:
    session = FakeSession(
        [
            (
                "DELETE",
                "/repository/branches/x",
                FakeResponse(404, {"message": "404 Branch Not Found"}),
            )
        ]
    )
    with pytest.raises(BranchNotFoundError):
        _adapter(session).delete_branch(repo_id="grp/proj", name="x")


def test_delete_branch_of_a_missing_project_is_repo_not_found() -> None:
    session = FakeSession(
        [
            (
                "DELETE",
                "/repository/branches/x",
                FakeResponse(404, {"message": "404 Project Not Found"}),
            )
        ]
    )
    with pytest.raises(RepoNotFoundError):
        _adapter(session).delete_branch(repo_id="grp/proj", name="x")


def test_get_diff_maps_the_compared_files() -> None:
    session = FakeSession(
        [
            (
                "GET",
                f"/repository/compare?from={BASE}&to={HEAD}",
                FakeResponse(
                    200,
                    {
                        "diffs": [
                            {
                                "old_path": "a.md",
                                "new_path": "a.md",
                                "new_file": True,
                                "diff": "@@ -0,0 +1,2 @@\n+one\n+two\n",
                            },
                            {
                                "old_path": "b.md",
                                "new_path": "c.md",
                                "renamed_file": True,
                                "diff": "@@ -1 +1 @@\n-x\n+y\n",
                            },
                        ]
                    },
                ),
            )
        ]
    )
    diff = _adapter(session).get_diff(repo_id="grp/proj", base=BASE, head=HEAD)
    assert [
        (f.path, f.status, f.additions, f.deletions, f.old_path) for f in diff.files
    ] == [
        ("a.md", "added", 2, 0, None),
        ("c.md", "renamed", 1, 1, "b.md"),
    ]


@pytest.mark.parametrize("overflow", [True, False])
def test_get_diff_says_when_gitlab_s_diffs_overflowed(overflow) -> None:
    session = FakeSession(
        [
            (
                "GET",
                f"/repository/compare?from={BASE}&to={HEAD}",
                FakeResponse(
                    200,
                    {
                        "diffs": [{"old_path": "a", "new_path": "a", "diff": ""}],
                        "compare_timeout": overflow,
                    },
                ),
            )
        ]
    )
    diff = _adapter(session).get_diff(repo_id="grp/proj", base=BASE, head=HEAD)
    assert diff.truncated is overflow


def test_get_diff_with_an_unknown_commit_is_invalid() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/compare",
                FakeResponse(404, {"message": "404 Ref Not Found"}),
            ),
            ("GET", PROJECT, FakeResponse(200, _PROJECT_JSON)),
        ]
    )
    with pytest.raises(ValidationError):
        _adapter(session).get_diff(repo_id="grp/proj", base=BASE, head="0" * 40)


def test_get_diff_on_a_missing_project_is_not_found() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/repository/compare",
                FakeResponse(404, {"message": "404 Project Not Found"}),
            )
        ]
    )
    with pytest.raises(RepoNotFoundError):
        _adapter(session).get_diff(repo_id="grp/proj", base=BASE, head=HEAD)


# -- proposals ------------------------------------------------------------------------------


def test_create_proposal_posts_branches_and_reviewer_ids() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/users?username=alice",
                FakeResponse(200, [{"id": 3, "username": "alice"}]),
            ),
            ("POST", f"{PROJECT}/merge_requests", FakeResponse(201, _mr())),
        ]
    )
    proposal = _adapter(session).create_proposal(
        repo_id="grp/proj",
        title="T",
        body="B",
        source_branch="feature",
        target_branch="main",
        reviewers=["alice"],
    )
    assert session.one("POST", "/merge_requests")["json"] == {
        "source_branch": "feature",
        "target_branch": "main",
        "title": "T",
        "description": "B",
        "reviewer_ids": [3],
    }
    assert (proposal.number, proposal.state, proposal.head_sha) == (
        7,
        PROPOSAL_OPEN,
        HEAD,
    )


def test_a_second_proposal_for_the_same_branches_gives_back_the_open_one() -> None:
    session = FakeSession(
        [
            (
                "POST",
                f"{PROJECT}/merge_requests",
                FakeResponse(
                    409,
                    {
                        "message": [
                            "Another open merge request already exists for this source branch: !7"
                        ]
                    },
                ),
            ),
            (
                "GET",
                "/merge_requests?source_branch=feature&target_branch=main&state=opened",
                FakeResponse(200, [_mr()]),
            ),
        ]
    )
    proposal = _adapter(session).create_proposal(
        repo_id="grp/proj",
        title="T",
        body="B",
        source_branch="feature",
        target_branch="main",
    )
    assert proposal.number == 7


def test_list_proposals_maps_states_and_numbers() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/merge_requests?state=all",
                FakeResponse(
                    200, [_mr(), _mr(iid=8, state="merged"), _mr(iid=9, state="closed")]
                ),
            )
        ]
    )
    proposals = _adapter(session).list_proposals(repo_id="grp/proj", state="all")
    assert [(p.number, p.state) for p in proposals] == [
        (7, PROPOSAL_OPEN),
        (8, PROPOSAL_MERGED),
        (9, PROPOSAL_CLOSED),
    ]


def test_list_proposals_of_an_unknown_state_is_invalid() -> None:
    with pytest.raises(ValidationError):
        _adapter(FakeSession([])).list_proposals(repo_id="grp/proj", state="draft")


def test_get_proposal_counts_approvals_and_gives_the_head() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/merge_requests/7/approvals",
                FakeResponse(
                    200, {"approved_by": [{"user": {"id": 1}}, {"user": {"id": 2}}]}
                ),
            ),
            ("GET", "/merge_requests/7", FakeResponse(200, _mr())),
        ]
    )
    proposal = _adapter(session).get_proposal(repo_id="grp/proj", number=7)
    assert (proposal.approvals, proposal.mergeable, proposal.head_sha) == (
        2,
        True,
        HEAD,
    )


def test_get_proposal_reads_again_while_gitlab_checks() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/merge_requests/7/approvals",
                FakeResponse(200, {"approved_by": []}),
            ),
            (
                "GET",
                "/merge_requests/7",
                [
                    FakeResponse(200, _mr(detailed_merge_status="checking")),
                    FakeResponse(200, _mr(detailed_merge_status="mergeable")),
                ],
            ),
        ]
    )
    adapter = _adapter(session)
    assert adapter.get_proposal(repo_id="grp/proj", number=7).mergeable is True
    assert adapter.pauses == [1.0]  # type: ignore[attr-defined]


def test_get_proposal_on_a_gitlab_before_15_6_reads_merge_status() -> None:
    # No detailed_merge_status: merge_status says it, with no wait.
    old = _mr(merge_status="can_be_merged")
    del old["detailed_merge_status"]
    session = FakeSession(
        [
            (
                "GET",
                "/merge_requests/7/approvals",
                FakeResponse(200, {"approved_by": []}),
            ),
            ("GET", "/merge_requests/7", FakeResponse(200, old)),
        ]
    )
    adapter = _adapter(session)
    assert adapter.get_proposal(repo_id="grp/proj", number=7).mergeable is True
    assert adapter.pauses == []  # type: ignore[attr-defined]


def test_get_proposal_is_not_mergeable_after_three_more_reads() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/merge_requests/7/approvals",
                FakeResponse(200, {"approved_by": []}),
            ),
            (
                "GET",
                "/merge_requests/7",
                FakeResponse(200, _mr(detailed_merge_status="unchecked")),
            ),
        ]
    )
    adapter = _adapter(session)
    assert adapter.get_proposal(repo_id="grp/proj", number=7).mergeable is False
    assert (
        len(session.all("GET", "/merge_requests/7"))
        - len(session.all("GET", "/approvals"))
        == 4
    )
    assert adapter.pauses == [1.0, 1.0, 1.0]  # type: ignore[attr-defined]


def test_get_proposal_with_conflicts_is_not_mergeable_at_once() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/merge_requests/7/approvals",
                FakeResponse(200, {"approved_by": []}),
            ),
            (
                "GET",
                "/merge_requests/7",
                FakeResponse(
                    200, _mr(has_conflicts=True, detailed_merge_status="checking")
                ),
            ),
        ]
    )
    adapter = _adapter(session)
    assert adapter.get_proposal(repo_id="grp/proj", number=7).mergeable is False
    assert adapter.pauses == []  # type: ignore[attr-defined]


def test_get_proposal_that_is_missing_is_proposal_not_found() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/merge_requests/999999",
                FakeResponse(404, {"message": "404 Not found"}),
            )
        ]
    )
    with pytest.raises(ProposalNotFoundError):
        _adapter(session).get_proposal(repo_id="grp/proj", number=999_999)


def test_get_proposal_diff_reads_every_page() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/merge_requests/7/diffs?per_page=100&page=1",
                FakeResponse(
                    200,
                    [
                        {
                            "new_path": "a.md",
                            "old_path": "a.md",
                            "new_file": True,
                            "diff": "+x\n",
                        }
                    ],
                    {"X-Next-Page": "2"},
                ),
            ),
            (
                "GET",
                "/merge_requests/7/diffs?per_page=100&page=2",
                FakeResponse(
                    200, [{"new_path": "b.md", "old_path": "b.md", "diff": "-y\n"}]
                ),
            ),
        ]
    )
    diff = _adapter(session).get_proposal_diff(repo_id="grp/proj", number=7)
    assert [(f.path, f.status) for f in diff.files] == [
        ("a.md", "added"),
        ("b.md", "modified"),
    ]


def test_list_proposal_commits_is_newest_last() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/merge_requests/7/commits",
                FakeResponse(200, [{**_COMMIT, "id": HEAD}, {**_COMMIT, "id": BASE}]),
            )
        ]
    )
    commits = _adapter(session).list_proposal_commits(repo_id="grp/proj", number=7)
    assert [c.sha for c in commits] == [BASE, HEAD]


_DISCUSSIONS = [
    {
        "notes": [
            {"id": 1, "body": "general", "author": {"username": "bot"}, "system": False}
        ]
    },
    {
        "notes": [
            {
                "id": 2,
                "body": "added 1 commit",
                "author": {"username": "bot"},
                "system": True,
            }
        ]
    },
    {
        "notes": [
            {
                "id": 3,
                "body": "on a line",
                "author": {"username": "bot"},
                "system": False,
                "position": {"new_path": "a.md", "new_line": 1},
            }
        ]
    },
    {
        "notes": [
            {
                "id": 4,
                "body": "looks fine\n\n<!-- abi-review: comment -->",
                "author": {"username": "bot"},
                "system": False,
            }
        ]
    },
]


def test_list_comments_keeps_the_notes_of_people_with_their_position() -> None:
    session = FakeSession(
        [("GET", "/merge_requests/7/discussions", FakeResponse(200, _DISCUSSIONS))]
    )
    comments = _adapter(session).list_comments(repo_id="grp/proj", number=7)
    assert [(c.id, c.body, c.path, c.line) for c in comments] == [
        ("1", "general", None, None),
        ("3", "on a line", "a.md", 1),
    ]


def test_add_comment_without_a_path_is_a_note() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/merge_requests/7/notes",
                FakeResponse(
                    201, {"id": 1, "body": "hi", "author": {"username": "bot"}}
                ),
            )
        ]
    )
    comment = _adapter(session).add_comment(repo_id="grp/proj", number=7, body="hi")
    assert (comment.id, comment.path) == ("1", None)
    assert session.one("POST", "/notes")["json"] == {"body": "hi"}


def test_add_comment_on_a_line_is_a_discussion_at_a_text_position() -> None:
    session = FakeSession(
        [
            ("GET", "/merge_requests/7", FakeResponse(200, _mr())),
            (
                "POST",
                "/merge_requests/7/discussions",
                FakeResponse(
                    201,
                    {
                        "notes": [
                            {
                                "id": 3,
                                "body": "on a line",
                                "author": {"username": "bot"},
                                "position": {"new_path": "a.md", "new_line": 1},
                            }
                        ]
                    },
                ),
            ),
        ]
    )
    comment = _adapter(session).add_comment(
        repo_id="grp/proj", number=7, body="on a line", path="a.md", line=1
    )
    assert (comment.path, comment.line) == ("a.md", 1)
    assert session.one("POST", "/discussions")["json"]["position"] == {
        "position_type": "text",
        "base_sha": BASE,
        "start_sha": BASE,
        "head_sha": HEAD,
        "old_path": "a.md",
        "new_path": "a.md",
        "new_line": 1,
    }


# -- reviews --------------------------------------------------------------------------------


def test_a_review_that_comments_is_a_marked_note_and_is_listed() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/merge_requests/7/notes",
                FakeResponse(
                    201,
                    {
                        "id": 4,
                        "body": "looks fine\n\n<!-- abi-review: comment -->",
                        "author": {"username": "bot"},
                    },
                ),
            ),
            (
                "GET",
                "/merge_requests/7/approvals",
                FakeResponse(
                    200, {"approved_by": [{"user": {"id": 9, "username": "carol"}}]}
                ),
            ),
            ("GET", "/merge_requests/7/discussions", FakeResponse(200, _DISCUSSIONS)),
        ]
    )
    adapter = _adapter(session)
    review = adapter.submit_review(
        repo_id="grp/proj", number=7, event="comment", body="looks fine"
    )
    assert (review.id, review.state, review.body) == ("4", REVIEW_COMMENT, "looks fine")
    assert session.one("POST", "/notes")["json"] == {
        "body": "looks fine\n\n<!-- abi-review: comment -->"
    }
    reviews = adapter.list_reviews(repo_id="grp/proj", number=7)
    assert [(r.id, r.state, r.author, r.body) for r in reviews] == [
        ("approval-9", REVIEW_APPROVED, "carol", ""),
        ("4", REVIEW_COMMENT, "bot", "looks fine"),
    ]


def _approval_session(approved_by: list, approve: FakeResponse) -> FakeSession:
    return FakeSession(
        [
            (
                "GET",
                "/merge_requests/7/approvals",
                FakeResponse(200, {"approved_by": approved_by}),
            ),
            ("POST", "/merge_requests/7/approve", approve),
            ("POST", "/merge_requests/7/notes", FakeResponse(201, {"id": 3})),
            ("GET", "/user", FakeResponse(200, {"id": 5, "username": "abi-bot"})),
        ]
    )


def test_approve_calls_gitlabs_approval() -> None:
    session = _approval_session([], FakeResponse(201, {"approved_by": []}))
    review = _adapter(session).submit_review(
        repo_id="grp/proj", number=7, event="approve"
    )
    assert (review.id, review.state, review.author) == (
        "approval-5",
        REVIEW_APPROVED,
        "abi-bot",
    )
    assert session.find("POST", "/notes") is None


def test_approve_with_a_body_posts_the_note_after_the_approval() -> None:
    session = _approval_session([], FakeResponse(201, {"approved_by": []}))
    _adapter(session).submit_review(
        repo_id="grp/proj", number=7, event="approve", body="Looks good"
    )
    posts = [c["url"].rsplit("/", 1)[-1] for c in session.all("POST")]
    assert posts == ["approve", "notes"]
    assert session.one("POST", "/notes")["json"] == {"body": "Looks good"}


def test_a_refused_approval_leaves_no_note() -> None:
    session = _approval_session(
        [], FakeResponse(403, {"message": "author cannot approve"})
    )
    with pytest.raises(AccessDeniedError, match="author cannot approve"):
        _adapter(session).submit_review(
            repo_id="grp/proj", number=7, event="approve", body="Looks good"
        )
    assert session.find("POST", "/notes") is None


def test_approve_again_gives_the_approval_that_is_there() -> None:
    # GitLab answers 401 to a second approve: the adapter sends nothing.
    session = _approval_session(
        [{"user": {"id": 5, "username": "abi-bot"}}],
        FakeResponse(401, {"message": "401 Unauthorized"}),
    )
    review = _adapter(session).submit_review(
        repo_id="grp/proj", number=7, event="approve", body="again"
    )
    assert (review.id, review.state) == ("approval-5", REVIEW_APPROVED)
    assert session.all("POST") == []


def test_changes_requested_withdraws_the_bots_approval() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/merge_requests/7/notes",
                FakeResponse(
                    201, {"id": 6, "body": "x", "author": {"username": "abi-bot"}}
                ),
            ),
            ("GET", "/user", FakeResponse(200, {"id": 5, "username": "abi-bot"})),
            (
                "GET",
                "/merge_requests/7/approvals",
                FakeResponse(200, {"approved_by": [{"user": {"id": 5}}]}),
            ),
            ("POST", "/merge_requests/7/unapprove", FakeResponse(201, {})),
        ]
    )
    review = _adapter(session).submit_review(
        repo_id="grp/proj", number=7, event="request_changes", body="fix it"
    )
    assert review.state == REVIEW_CHANGES_REQUESTED
    assert session.one("POST", "/notes")["json"]["body"].endswith(
        "<!-- abi-review: changes_requested -->"
    )
    assert session.find("POST", "/unapprove") is not None


def test_changes_requested_without_an_approval_unapproves_nothing() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/merge_requests/7/notes",
                FakeResponse(201, {"id": 6, "body": "x"}),
            ),
            ("GET", "/user", FakeResponse(200, {"id": 5, "username": "abi-bot"})),
            (
                "GET",
                "/merge_requests/7/approvals",
                FakeResponse(200, {"approved_by": []}),
            ),
        ]
    )
    _adapter(session).submit_review(
        repo_id="grp/proj", number=7, event="changes_requested"
    )
    assert session.find("POST", "/unapprove") is None


def test_an_unknown_review_event_is_invalid() -> None:
    with pytest.raises(ValidationError):
        _adapter(FakeSession([])).submit_review(
            repo_id="grp/proj", number=7, event="dismiss"
        )


# -- checks and pipelines ------------------------------------------------------------------


def test_list_checks_without_a_pipeline_is_empty() -> None:
    session = FakeSession(
        [("GET", "/merge_requests/7", FakeResponse(200, _mr(head_pipeline=None)))]
    )
    assert _adapter(session).list_checks(repo_id="grp/proj", number=7) == []


def test_list_checks_of_a_pipeline_without_jobs_is_the_pipeline() -> None:
    session = FakeSession(
        [
            ("GET", f"{PROJECT}/pipelines/55/jobs", FakeResponse(200, [])),
            (
                "GET",
                "/merge_requests/7",
                FakeResponse(200, _mr(head_pipeline={"id": 55, "status": "running"})),
            ),
        ]
    )
    checks = _adapter(session).list_checks(repo_id="grp/proj", number=7)
    assert [(c.name, c.status, c.conclusion) for c in checks] == [
        ("pipeline", CHECK_PENDING, "running")
    ]


def test_list_checks_maps_job_states() -> None:
    jobs = [
        {"name": "test", "status": "success"},
        {"name": "lint", "status": "failed", "allow_failure": True},
        {"name": "deploy", "status": "manual"},
        {"name": "review-app", "status": "manual", "allow_failure": True},
        {"name": "docs", "status": "skipped"},
        {"name": "e2e", "status": "failed"},
        {"name": "old", "status": "canceled"},
        {"name": "build", "status": "running"},
    ]
    session = FakeSession(
        [
            (
                "GET",
                f"{PROJECT}/pipelines/55/jobs?per_page=100&page=1",
                FakeResponse(200, jobs),
            ),
            (
                "GET",
                "/merge_requests/7",
                FakeResponse(200, _mr(head_pipeline={"id": 55, "status": "failed"})),
            ),
        ]
    )
    checks = _adapter(session).list_checks(repo_id="grp/proj", number=7)
    assert [(c.name, c.status, c.conclusion) for c in checks] == [
        ("test", CHECK_SUCCESS, "success"),
        ("lint", CHECK_SUCCESS, "failed"),
        ("deploy", CHECK_PENDING, "manual"),  # blocks until someone runs it
        ("review-app", CHECK_SUCCESS, "manual"),
        ("docs", CHECK_SUCCESS, "skipped"),
        ("e2e", CHECK_FAILURE, "failed"),
        ("old", CHECK_FAILURE, "canceled"),
        ("build", CHECK_PENDING, "running"),
    ]  # a failed job is there: no extra pipeline check


def _checks_session(pipeline_status: str, pages: list[FakeResponse]) -> FakeSession:
    routes: list[tuple[str, str, Any]] = [
        (
            "GET",
            f"{PROJECT}/pipelines/55/jobs?per_page=100&page={n}",
            page,
        )
        for n, page in enumerate(pages, start=1)
    ]
    routes.append(
        (
            "GET",
            "/merge_requests/7",
            FakeResponse(200, _mr(head_pipeline={"id": 55, "status": pipeline_status})),
        )
    )
    return FakeSession(routes)


def test_list_checks_reads_every_page_of_jobs() -> None:
    session = _checks_session(
        "failed",
        [
            FakeResponse(
                200, [{"name": "test", "status": "success"}], {"X-Next-Page": "2"}
            ),
            FakeResponse(200, [{"name": "e2e", "status": "failed"}]),
        ],
    )
    checks = _adapter(session).list_checks(repo_id="grp/proj", number=7)
    assert [(c.name, c.status) for c in checks] == [
        ("test", CHECK_SUCCESS),
        ("e2e", CHECK_FAILURE),
    ]


def test_a_failed_pipeline_with_only_green_jobs_is_a_failed_check() -> None:
    # A bridge (trigger) job is not in the jobs list: its downstream failed.
    session = _checks_session(
        "failed", [FakeResponse(200, [{"name": "test", "status": "success"}])]
    )
    checks = _adapter(session).list_checks(repo_id="grp/proj", number=7)
    assert [(c.name, c.status, c.conclusion) for c in checks] == [
        ("test", CHECK_SUCCESS, "success"),
        ("pipeline", CHECK_FAILURE, "failed"),
    ]


def test_list_workflow_runs_maps_pipelines() -> None:
    session = FakeSession(
        [
            (
                "GET",
                f"{PROJECT}/pipelines?per_page=5",
                FakeResponse(
                    200,
                    [
                        {
                            "id": 55,
                            "iid": 12,
                            "name": None,
                            "source": "push",
                            "status": "success",
                            "ref": "main",
                            "sha": HEAD,
                            "web_url": "https://gitlab.example.com/p/55",
                        }
                    ],
                ),
            )
        ]
    )
    runs = _adapter(session).list_workflow_runs(repo_id="grp/proj", limit=5)
    run = runs[0]
    assert (
        run.id,
        run.name,
        run.workflow_id,
        run.run_number,
        run.event,
        run.status,
        run.head_branch,
        run.head_sha,
    ) == (55, "pipeline", ".gitlab-ci.yml", 12, "push", "success", "main", HEAD)


def test_count_lines_counts_lines_that_look_like_file_headers() -> None:
    # GitLab's diff has no ---/+++ file header: "--- x" is a removed "-- x".
    patch = "@@ -1,2 +1,2 @@\n--- a removed SQL comment\n+++ added\n context\n"
    assert _count_lines(patch) == (1, 1)
    with_headers = "--- a/f\n+++ b/f\n@@ -1 +1 @@\n-old\n+new\n"
    assert _count_lines(with_headers) == (1, 1)


# -- branch protection ---------------------------------------------------------------------


_OLD_PROTECTION = {
    "id": 20,
    "name": "main",
    "push_access_levels": [{"access_level": 30}],
    "merge_access_levels": [{"access_level": 30}],
    "allow_force_push": False,
}
_WANTED_PROTECTION = {
    "id": 31,
    "name": "main",
    "push_access_levels": [{"access_level": 40}],
    "merge_access_levels": [{"access_level": 30}],
    "allow_force_push": False,
}


def test_set_branch_protection_replaces_the_protection_and_requires_the_pipeline() -> (
    None
):
    session = FakeSession(
        [
            ("GET", "/protected_branches/main", FakeResponse(200, _OLD_PROTECTION)),
            ("DELETE", "/protected_branches/main", FakeResponse(204)),
            (
                "POST",
                f"{PROJECT}/protected_branches",
                FakeResponse(201, {"id": 31, "name": "main"}),
            ),
            ("PUT", PROJECT, FakeResponse(200, _PROJECT_JSON)),
            ("GET", "/approval_rules", FakeResponse(200, [])),
            ("POST", "/approval_rules", FakeResponse(201, {"id": 1})),
        ]
    )
    _adapter(session).set_branch_protection(
        repo_id="grp/proj",
        branch="main",
        required_approvals=2,
        required_checks=["test"],
    )
    assert session.one("POST", "/protected_branches")["json"] == {
        "name": "main",
        "push_access_level": 40,
        "merge_access_level": 30,
    }
    assert session.one("PUT", PROJECT)["json"] == {
        "only_allow_merge_if_pipeline_succeeds": True
    }
    assert session.one("POST", "/approval_rules")["json"] == {
        "name": "abi main",
        "approvals_required": 2,
        "protected_branch_ids": [31],
    }


_ONE = "/protected_branches/main"
_LIST = f"{PROJECT}/protected_branches"
_BOT = {"id": 7, "username": "abi-bot"}


def _roles(*levels: int) -> list[dict]:
    names = ("user_id", "group_id", "deploy_key_id")
    return [
        {"id": 100 + level, "access_level": level, **dict.fromkeys(names)}
        for level in levels
    ]


def _held(push: list[dict], merge: list[dict], **more: Any) -> dict:
    return {
        "id": 31,
        "name": "main",
        "push_access_levels": push,
        "merge_access_levels": merge,
        "allow_force_push": False,
        **more,
    }


_STRICT = _held(_roles(40), _roles(40))


def _protecting(held: list[dict], *routes: Any, rules: Any = ()) -> FakeSession:
    """A project whose `main` has the protections of `held`, one read after the other."""
    return FakeSession(
        [
            *routes,
            ("GET", _ONE, [FakeResponse(200, one) for one in held]),
            ("GET", _LIST, FakeResponse(200, [_STRICT])),
            ("GET", "/approval_rules", FakeResponse(200, list(rules))),
            ("GET", "/user", FakeResponse(200, _BOT)),
            ("DELETE", _ONE, FakeResponse(204)),
            ("POST", _LIST, FakeResponse(201, {"id": 32, "name": "main"})),
            ("PATCH", _ONE, FakeResponse(200, {})),
        ]
    )


def _for_the_service(session: FakeSession) -> None:
    _adapter(session).set_branch_protection(
        repo_id="grp/proj", branch="main", service_only=True
    )


def _writes(session: FakeSession) -> list[str]:
    return [c["method"] for c in session.calls if c["method"] != "GET"]


@pytest.mark.parametrize(
    ("push", "merge", "made"),
    [
        ([40], [30], (40, 40)),
        ([0], [30], (0, 40)),  # "No one" stays
        ([60], [30], (60, 40)),  # so do administrators
        ([30], [0], (40, 0)),
        ([], [30], (0, 40)),  # an empty list lets in no one
    ],
)
@pytest.mark.parametrize(
    "answer",
    [FakeResponse(404, {"message": "404 Not Found"}), FakeResponse(200, {})],
    ids=["no such call", "ignored"],
)
def test_a_protection_that_is_replaced_never_gets_a_lower_level(
    push, merge, made, answer
):
    """A GitLab that can't change the levels in place."""
    held = _held(_roles(*push), _roles(*merge))
    session = _protecting([held], ("PATCH", _ONE, answer))
    _for_the_service(session)
    assert session.one("POST", _LIST)["json"] == {
        "name": "main",
        "push_access_level": made[0],
        "merge_access_level": made[1],
    }
    # The approvals and the pipeline stay as they are.
    assert _writes(session) == ["PATCH", "DELETE", "POST"]


@pytest.mark.parametrize("service_only", [True, False])
@pytest.mark.parametrize(
    ("push", "merge"), [([40], [40]), ([0], [40]), ([0], [0]), ([60], [60]), ([], [40])]
)
def test_a_protection_that_is_strict_enough_stays(push, merge, service_only):
    session = _protecting([_held(_roles(*push), _roles(*merge))])
    _adapter(session).set_branch_protection(
        repo_id="grp/proj", branch="main", service_only=service_only
    )
    assert _writes(session) == []


_RULE = {
    "id": 9,
    "name": "security",
    "approvals_required": 2,
    "protected_branches": [{"id": 31, "name": "main"}, {"id": 40, "name": "v2"}],
}


def test_a_protection_changes_in_place() -> None:
    """A DELETE would open the branch, and unlink its approval rules."""
    open_ = _held(_roles(0), _roles(30))
    session = _protecting([open_, _held(_roles(0), _roles(40))], rules=[_RULE])
    _for_the_service(session)
    assert _writes(session) == ["PATCH"]
    assert session.one("PATCH", _ONE)["json"] == {
        "allow_force_push": False,
        "allowed_to_push": [],
        "allowed_to_merge": [{"id": 130, "_destroy": True}, {"access_level": 40}],
    }


@pytest.mark.parametrize(
    "answer",
    [
        FakeResponse(503, {"message": "x"}),
        FakeResponse(403, {"message": "x"}),
        FakeResponse(200, {}),  # taken, and nothing changed
    ],
    ids=["away", "refused", "ignored"],
)
def test_a_change_in_place_that_fails_is_an_error_each_time(answer) -> None:
    """The branch has an approval rule: nothing replaces its protection."""
    session = _protecting(
        [_held(_roles(40), _roles(30))], ("PATCH", _ONE, answer), rules=[_RULE]
    )
    for _ in range(2):
        with pytest.raises(SourceControlError):
            _for_the_service(session)
    assert "DELETE" not in _writes(session)  # the rules are still on the branch


def _named(entry_id: int, **who: int) -> dict:
    return {"id": entry_id, "access_level": None, **who}


@pytest.mark.parametrize(
    ("entries", "changes"),
    [
        # Who is named passes no more, and nobody else gets in for them.
        (
            [_named(1, user_id=5), _named(2, group_id=6)],
            [{"id": 1, "_destroy": True}, {"id": 2, "_destroy": True}, {"user_id": 7}],
        ),
        ([_named(1, user_id=5), *_roles(40)], [{"id": 1, "_destroy": True}]),
        ([_named(1, user_id=5), _named(3, user_id=7)], [{"id": 1, "_destroy": True}]),
        ([_named(3, user_id=7), *_roles(0)], []),
    ],
    ids=["names", "a name and a role", "the bot too", "the bot only"],
)
def test_who_is_named_on_a_protection_for_the_service_only(entries, changes) -> None:
    held = _held(entries, _roles(30))
    session = _protecting([held, _STRICT])
    _for_the_service(session)
    assert session.one("PATCH", _ONE)["json"]["allowed_to_push"] == changes


@pytest.mark.parametrize(
    "more",
    [
        {"code_owner_approval_required": True},
        {"unprotect_access_levels": _roles(60)},
    ],
    ids=["code owners", "who may unprotect"],
)
def test_a_protection_with_a_part_of_premium_is_never_replaced(more) -> None:
    session = _protecting(
        [_held(_roles(40), _roles(30), **more)],
        ("PATCH", _ONE, FakeResponse(400, {"message": "x"})),
    )
    with pytest.raises(SourceControlError):
        _for_the_service(session)
    assert _writes(session) == ["PATCH"]


def test_a_gitlab_that_is_away_gets_no_replacement() -> None:
    session = _protecting(
        [_held(_roles(40), _roles(30))],
        ("PATCH", _ONE, FakeResponse(503, {"message": "x"})),
    )
    with pytest.raises(SourceControlError):
        _for_the_service(session)
    assert "DELETE" not in _writes(session)


@pytest.mark.parametrize(
    ("name", "level", "opens"),
    [
        ("release/*", 30, True),
        ("*", 30, True),
        ("release/1", 30, True),  # the group's rule for the same name
        ("release/*", 40, False),
        ("feature/*", 30, False),
        ("release.1", 30, False),
    ],
)
def test_a_wider_rule_that_opens_the_branch_is_an_error(name, level, opens) -> None:
    """GitLab applies the most permissive of the rules that hold a branch."""
    own = {**_STRICT, "name": "release/1"}
    wider = {**_held(_roles(level), _roles(40)), "id": 50, "name": name}
    session = FakeSession(
        [
            ("GET", "/protected_branches/release%2F1", FakeResponse(200, own)),
            ("GET", _LIST, FakeResponse(200, [wider, own])),
        ]
    )
    adapter = _adapter(session)

    def protect(service_only: bool) -> None:
        adapter.set_branch_protection(
            repo_id="grp/proj", branch="release/1", service_only=service_only
        )

    if opens:
        with pytest.raises(SourceControlError, match="most permissive"):
            protect(True)
    else:
        protect(True)
    protect(False)  # nobody asked for one account only
    assert _writes(session) == []


def test_set_branch_protection_of_an_unprotected_branch_and_no_rules() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/protected_branches/main",
                FakeResponse(404, {"message": "404 Not found"}),
            ),
            ("POST", f"{PROJECT}/protected_branches", FakeResponse(201, {"id": 31})),
            ("GET", "/approval_rules", FakeResponse(200, [])),
        ]
    )
    _adapter(session).set_branch_protection(
        repo_id="grp/proj", branch="main", required_approvals=0, required_checks=[]
    )
    assert session.find("DELETE", "/protected_branches") is None
    assert session.find("PUT", PROJECT) is None
    assert session.find("DELETE", "/approval_rules") is None


def test_set_branch_protection_two_then_zero_approvals_removes_the_rule() -> None:
    session = FakeSession(
        [
            ("GET", "/protected_branches/main", FakeResponse(200, _WANTED_PROTECTION)),
            (
                "GET",
                "/approval_rules",
                FakeResponse(
                    200,
                    [
                        {"id": 8, "name": "other"},
                        {"id": 9, "name": "abi main", "approvals_required": 2},
                    ],
                ),
            ),
            ("DELETE", "/approval_rules/9", FakeResponse(204)),
        ]
    )
    _adapter(session).set_branch_protection(
        repo_id="grp/proj", branch="main", required_approvals=0, required_checks=[]
    )
    assert [c["url"] for c in session.all("DELETE")] == [
        f"{API}{PROJECT}/approval_rules/9"
    ]
    # The protection was already push 40, merge 30: it stays as it is.
    assert session.find("POST", "/protected_branches") is None


def test_an_existing_rule_is_scoped_to_the_new_protection() -> None:
    session = FakeSession(
        [
            ("GET", "/protected_branches/main", FakeResponse(200, _OLD_PROTECTION)),
            ("DELETE", "/protected_branches/main", FakeResponse(204)),
            ("POST", f"{PROJECT}/protected_branches", FakeResponse(201, {"id": 32})),
            (
                "GET",
                "/approval_rules",
                FakeResponse(200, [{"id": 9, "name": "abi main"}]),
            ),
            ("PUT", "/approval_rules/9", FakeResponse(200, {"id": 9})),
        ]
    )
    _adapter(session).set_branch_protection(
        repo_id="grp/proj", branch="main", required_approvals=1, required_checks=[]
    )
    assert session.one("PUT", "/approval_rules/9")["json"] == {
        "name": "abi main",
        "approvals_required": 1,
        "protected_branch_ids": [32],
    }


def test_zero_approvals_on_gitlab_free_is_no_error() -> None:
    session = FakeSession(
        [
            ("GET", "/protected_branches/main", FakeResponse(200, _WANTED_PROTECTION)),
            ("GET", "/approval_rules", FakeResponse(403, {"message": "403 Forbidden"})),
        ]
    )
    _adapter(session).set_branch_protection(
        repo_id="grp/proj", branch="main", required_approvals=0, required_checks=[]
    )


def test_a_refused_new_protection_puts_the_old_one_back() -> None:
    session = FakeSession(
        [
            ("GET", "/protected_branches/main", FakeResponse(200, _OLD_PROTECTION)),
            ("DELETE", "/protected_branches/main", FakeResponse(204)),
            (
                "POST",
                f"{PROJECT}/protected_branches",
                [
                    FakeResponse(503, {"message": "Service Unavailable"}),
                    FakeResponse(201, {"id": 33}),
                ],
            ),
        ]
    )
    with pytest.raises(SourceControlError) as caught:
        _adapter(session).set_branch_protection(
            repo_id="grp/proj", branch="main", required_approvals=0, required_checks=[]
        )
    assert caught.value.status == 503
    posts = session.all("POST", "/protected_branches")
    assert [p["json"] for p in posts] == [
        {"name": "main", "push_access_level": 40, "merge_access_level": 30},
        {
            "name": "main",
            "push_access_level": 30,
            "merge_access_level": 30,
            "allow_force_push": False,
        },
    ]


def test_an_approval_rule_refused_for_another_reason_keeps_its_error() -> None:
    session = FakeSession(
        [
            ("GET", "/protected_branches/main", FakeResponse(200, _WANTED_PROTECTION)),
            ("GET", "/approval_rules", FakeResponse(200, [])),
            (
                "POST",
                "/approval_rules",
                FakeResponse(400, {"message": {"approvals_required": ["is invalid"]}}),
            ),
        ]
    )
    with pytest.raises(ValidationError) as caught:
        _adapter(session).set_branch_protection(
            repo_id="grp/proj", branch="main", required_approvals=1, required_checks=[]
        )
    assert "Premium" not in str(caught.value)
    assert "approvals_required: is invalid" in str(caught.value)


def test_required_approvals_on_gitlab_free_are_refused_with_the_reason() -> None:
    session = FakeSession(
        [
            ("DELETE", "/protected_branches/main", FakeResponse(204)),
            ("POST", f"{PROJECT}/protected_branches", FakeResponse(201, {"id": 31})),
            ("GET", "/approval_rules", FakeResponse(403, {"message": "403 Forbidden"})),
        ]
    )
    with pytest.raises(ValidationError, match="required approvals need GitLab Premium"):
        _adapter(session).set_branch_protection(
            repo_id="grp/proj", branch="main", required_approvals=1, required_checks=[]
        )


# -- merge ------------------------------------------------------------------------------------


def test_merge_pinned_to_the_head_sends_its_sha() -> None:
    session = FakeSession(
        [
            (
                "PUT",
                "/merge_requests/7/merge",
                FakeResponse(200, _mr(state="merged", merge_commit_sha=BASE)),
            ),
            ("GET", "/merge_requests/7", FakeResponse(200, _mr())),
        ]
    )
    result = _adapter(session).merge(repo_id="grp/proj", number=7, head_sha=HEAD)
    assert (result.merged, result.sha) == (True, BASE)
    assert session.one("PUT", "/merge")["json"] == {"sha": HEAD}


def test_merge_squash_sets_squash_and_sends_no_sha_without_a_head() -> None:
    session = FakeSession(
        [
            (
                "PUT",
                "/merge_requests/7/merge",
                FakeResponse(200, _mr(state="merged", squash_commit_sha=BASE)),
            ),
            ("GET", "/merge_requests/7", FakeResponse(200, _mr())),
        ]
    )
    _adapter(session).merge(repo_id="grp/proj", number=7, method="squash")
    assert session.one("PUT", "/merge")["json"] == {"squash": True}


def test_merge_on_a_moved_head_merges_nothing() -> None:
    session = FakeSession([("GET", "/merge_requests/7", FakeResponse(200, _mr()))])
    with pytest.raises(ProposalHeadChangedError):
        _adapter(session).merge(repo_id="grp/proj", number=7, head_sha=BASE)
    assert session.find("PUT", "/merge") is None


def test_merge_409_sha_does_not_match_is_head_changed() -> None:
    session = FakeSession(
        [
            (
                "PUT",
                "/merge_requests/7/merge",
                FakeResponse(
                    409,
                    {"message": f"SHA does not match HEAD of source branch: {BASE}"},
                ),
            ),
            ("GET", "/merge_requests/7", FakeResponse(200, _mr())),
        ]
    )
    with pytest.raises(ProposalHeadChangedError):
        _adapter(session).merge(repo_id="grp/proj", number=7, head_sha=HEAD)


@pytest.mark.parametrize(
    ("status", "message"),
    [(406, "Branch cannot be merged"), (422, "Branch cannot be merged")],
)
def test_merge_conflicts(status: int, message: str) -> None:
    session = FakeSession(
        [
            (
                "PUT",
                "/merge_requests/7/merge",
                FakeResponse(status, {"message": message}),
            ),
            ("GET", "/merge_requests/7", FakeResponse(200, _mr())),
        ]
    )
    with pytest.raises(MergeConflictError):
        _adapter(session).merge(repo_id="grp/proj", number=7)


def test_merge_405_is_blocked_with_gitlabs_reason() -> None:
    session = FakeSession(
        [
            (
                "PUT",
                "/merge_requests/7/merge",
                FakeResponse(405, {"message": "405 Method Not Allowed"}),
            ),
            (
                "GET",
                "/merge_requests/7",
                FakeResponse(200, _mr(detailed_merge_status="not_approved")),
            ),
        ]
    )
    with pytest.raises(MergeBlockedError, match="not_approved"):
        _adapter(session).merge(repo_id="grp/proj", number=7)


def test_merge_of_a_proposal_that_is_not_open_is_blocked() -> None:
    session = FakeSession(
        [("GET", "/merge_requests/7", FakeResponse(200, _mr(state="merged")))]
    )
    with pytest.raises(MergeBlockedError):
        _adapter(session).merge(repo_id="grp/proj", number=7, head_sha=HEAD)
    assert session.find("PUT", "/merge") is None


def test_merge_with_an_unknown_method_is_invalid() -> None:
    with pytest.raises(ValidationError):
        _adapter(FakeSession([])).merge(repo_id="grp/proj", number=7, method="octopus")


# -- update_proposal: PUT /projects/:id/merge_requests/:iid ---------------------------------


def _update_session(
    put: Any, current: dict | None = None, branch: FakeResponse | None = None
) -> FakeSession:
    return FakeSession(
        [
            # Before "/merge_requests/7": the approvals path holds it too.
            (
                "GET",
                "/merge_requests/7/approvals",
                FakeResponse(200, {"approved_by": [{"user": {"username": "a"}}]}),
            ),
            ("GET", "/merge_requests/7", FakeResponse(200, current or _mr())),
            (
                "GET",
                "/repository/branches/",
                branch or FakeResponse(200, {"name": "next", "commit": {"id": BASE}}),
            ),
            ("PUT", "/merge_requests/7", put),
        ]
    )


def _puts(session: FakeSession) -> list[dict]:
    return [c["json"] for c in session.all("PUT", "/merge_requests/7")]


def test_update_proposal_retargets_and_renames_in_one_put() -> None:
    session = _update_session(FakeResponse(200, _mr(target_branch="next", title="T")))
    proposal = _adapter(session).update_proposal(
        repo_id="grp/proj", number=7, target_branch="next", title="T", body=""
    )
    assert (proposal.state, proposal.target_branch, proposal.approvals) == (
        PROPOSAL_OPEN,
        "next",
        1,
    )
    put = session.one("PUT", "/merge_requests/7")
    assert put["url"] == f"{API}{PROJECT}/merge_requests/7"
    assert _puts(session) == [
        {"title": "T", "description": "", "target_branch": "next"}
    ]
    assert session.one("GET", "/repository/branches/")["url"] == (
        f"{API}{PROJECT}/repository/branches/next"
    )


def test_update_proposal_closes_an_open_merge_request() -> None:
    session = _update_session(FakeResponse(200, _mr(state="closed")))
    proposal = _adapter(session).update_proposal(
        repo_id="grp/proj", number=7, state="closed"
    )
    assert proposal.state == PROPOSAL_CLOSED
    assert _puts(session) == [{"state_event": "close"}]


def test_a_reopen_with_a_new_target_reopens_then_retargets() -> None:
    session = _update_session(
        FakeResponse(200, _mr(target_branch="next")), current=_mr(state="closed")
    )
    proposal = _adapter(session).update_proposal(
        repo_id="grp/proj", number=7, state="open", target_branch="next"
    )
    assert proposal.target_branch == "next"
    assert _puts(session) == [{"state_event": "reopen"}, {"target_branch": "next"}]


@pytest.mark.parametrize(
    ("state", "current"), [("open", "opened"), ("closed", "closed")]
)
def test_update_to_the_state_it_has_sends_no_put(state: str, current: str) -> None:
    session = _update_session(FakeResponse(500, {}), current=_mr(state=current))
    proposal = _adapter(session).update_proposal(
        repo_id="grp/proj", number=7, state=state
    )
    assert proposal.number == 7
    assert _puts(session) == []


@pytest.mark.parametrize(
    ("change", "current", "error"),
    [
        ({"state": "closed", "target_branch": "next"}, "opened", ValidationError),
        ({"target_branch": "next"}, "closed", ValidationError),
        ({"target_branch": "feature"}, "opened", ValidationError),
        ({"title": "x"}, "merged", ProposalMergedError),
        # GitLab locks a merge request while it merges it.
        ({"state": "closed"}, "locked", ValidationError),
        ({"state": "open"}, "locked", ValidationError),
    ],
    ids=[
        "close-and-retarget",
        "retarget-closed",
        "own-source",
        "merged",
        "locked-close",
        "locked-open",
    ],
)
def test_update_proposal_refusals_send_nothing(change, current, error) -> None:
    session = _update_session(FakeResponse(200, _mr()), current=_mr(state=current))
    with pytest.raises(error):
        _adapter(session).update_proposal(repo_id="grp/proj", number=7, **change)
    assert _puts(session) == []


def test_a_missing_target_branch_is_refused_before_the_put() -> None:
    session = _update_session(
        FakeResponse(200, _mr()),
        branch=FakeResponse(404, {"message": "404 Branch Not Found"}),
    )
    with pytest.raises(ValidationError):
        _adapter(session).update_proposal(
            repo_id="grp/proj", number=7, target_branch="gone"
        )
    assert _puts(session) == []


@pytest.mark.parametrize(
    "refusal",
    [
        FakeResponse(409, {"message": ["Another open merge request already exists"]}),
        FakeResponse(400, {"message": {"target_branch": ["is invalid"]}}),
        FakeResponse(422, {"message": "Validation failed"}),
    ],
)
def test_update_proposal_refusals_are_validation_errors(refusal: FakeResponse) -> None:
    session = _update_session(refusal)
    with pytest.raises(ValidationError):
        _adapter(session).update_proposal(
            repo_id="grp/proj", number=7, target_branch="next"
        )


def test_update_of_a_missing_merge_request_is_not_found() -> None:
    session = FakeSession([])
    with pytest.raises(ProposalNotFoundError):
        _adapter(session).update_proposal(repo_id="grp/proj", number=7, state="closed")


# -- members -----------------------------------------------------------------------------------


class FakeMembers(FakeSession):
    """GitLab's members of ``grp/proj``; the user ``alice`` is number 7."""

    def __init__(self) -> None:
        super().__init__([])
        self.level = 0

    def request(self, method, url, headers=None, json=None, **kwargs):
        path = url.removeprefix(API)
        if path.startswith("/users?"):
            found = [{"id": 7, "username": "alice"}] if "alice" in path else []
            return FakeResponse(200, found)
        if path.split("?")[0].split("/members")[0] != "/projects/grp%2Fproj":
            return FakeResponse(404, {"message": "404 Project Not Found"})
        if "/members" not in path:
            return FakeResponse(200, _PROJECT_JSON)
        if method == "GET":
            member = {"id": 7, "username": "alice", "access_level": self.level}
            return FakeResponse(200, [member] if self.level else [])
        if method == "DELETE" and not self.level:
            return FakeResponse(404, {"message": "404 Not found"})
        if method == "POST" and self.level:
            return FakeResponse(409, {"message": "Member already exists"})
        self.level = 0 if method == "DELETE" else int((json or {})["access_level"])
        return FakeResponse(204 if method == "DELETE" else 200, {"id": 7})


class TestGitLabCollaborators(CollaboratorContract):
    @pytest.fixture
    def shared(self):
        return _adapter(FakeMembers()), "grp/proj", "alice"


def test_a_member_of_a_group_is_listed_once_with_the_highest_access() -> None:
    members = [
        {"username": "alice", "access_level": 20},
        {"username": "alice", "access_level": 40},
        {"username": "bob", "access_level": 30},
        {"username": "eve", "access_level": 10},
    ]
    session = FakeSession([("GET", "/members/all", FakeResponse(200, members))])
    found = _adapter(session).list_collaborators(repo_id="grp/proj")
    assert [(c.username, c.permission) for c in found] == [
        ("alice", "admin"),
        ("bob", "write"),
        ("eve", "read"),
    ]


# -- accounts and tokens ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "kwargs"),
    [
        (
            "ensure_user",
            {"external_id": "u", "email": "u@example.com", "username": "u"},
        ),
        ("find_user", {"external_id": "u"}),
        ("mint_git_token", {"user_id": "u"}),
        ("mint_revocable_git_token", {"user_id": "u"}),
        ("revoke_git_token", {"user_id": "u", "name": "n"}),
        ("list_git_tokens", {"user_id": "u"}),
        ("list_forge_users", {}),
    ],
)
def test_account_methods_are_not_implemented_and_call_nothing(
    method: str, kwargs: dict
) -> None:
    session = FakeSession([])
    with pytest.raises(NotImplementedError, match="one bot"):
        getattr(_adapter(session), method)(**kwargs)
    assert session.calls == []


def test_repo_tokens_off_are_not_implemented_and_call_nothing() -> None:
    session = FakeSession([])
    adapter = _adapter(session)
    with pytest.raises(NotImplementedError, match="Premium"):
        adapter.mint_repo_token(repo_id="grp/proj")
    with pytest.raises(NotImplementedError):
        adapter.revoke_repo_token(repo_id="grp/proj", token=MINTED)
    assert session.calls == []


def test_mint_repo_token_makes_a_project_access_token_to_the_next_day() -> None:
    session = FakeSession(
        [
            (
                "POST",
                f"{PROJECT}/access_tokens",
                FakeResponse(201, {"id": 77, "token": MINTED, "expires_at": None}),
            )
        ]
    )
    token = _adapter(session, repo_tokens=True).mint_repo_token(
        repo_id="grp/proj", permission="read", ttl_seconds=3600
    )
    body = session.one("POST", "/access_tokens")["json"]
    assert body["name"].startswith("abi-")
    assert body["scopes"] == ["read_repository"]
    assert body["access_level"] == 30
    expires = date.fromisoformat(body["expires_at"])
    assert expires == (datetime.now(UTC) + timedelta(seconds=3600)).date() + timedelta(
        days=1
    )
    assert token.token == MINTED and token.username and token.permission == "read"
    assert MINTED not in repr(token)
    assert token.expires_at is not None
    assert datetime.fromisoformat(token.expires_at) > datetime.now(UTC) + timedelta(
        seconds=3600
    )


def test_mint_repo_token_for_write_asks_write_repository() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/access_tokens",
                FakeResponse(201, {"token": MINTED, "expires_at": "2026-12-09"}),
            )
        ]
    )
    token = _adapter(session, repo_tokens=True).mint_repo_token(repo_id="grp/proj")
    assert session.one("POST", "/access_tokens")["json"]["scopes"] == [
        "write_repository"
    ]
    assert token.expires_at == "2026-12-09T00:00:00+00:00"


def test_revoke_repo_token_revokes_a_token_of_this_project_with_that_token() -> None:
    session = FakeSession(
        [
            ("GET", "/personal_access_tokens/self", FakeResponse(200, {"id": 77})),
            ("GET", f"{PROJECT}/access_tokens/77", FakeResponse(200, {"id": 77})),
            ("DELETE", "/personal_access_tokens/self", FakeResponse(204)),
        ]
    )
    _adapter(session, repo_tokens=True).revoke_repo_token(
        repo_id="grp/proj", token=MINTED
    )
    assert (
        session.one("GET", "/personal_access_tokens/self")["headers"]["PRIVATE-TOKEN"]
        == MINTED
    )
    assert session.one("GET", "/access_tokens/77")["headers"]["PRIVATE-TOKEN"] == TOKEN
    assert (
        session.one("DELETE", "/personal_access_tokens/self")["headers"][
            "PRIVATE-TOKEN"
        ]
        == MINTED
    )


def test_revoke_repo_token_of_an_expired_or_revoked_token_is_no_error() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/personal_access_tokens/self",
                FakeResponse(401, {"message": "401 Unauthorized"}),
            )
        ]
    )
    adapter = _adapter(session, repo_tokens=True)
    adapter.revoke_repo_token(repo_id="grp/proj", token=MINTED)
    adapter.revoke_repo_token(repo_id="grp/proj", token=MINTED)
    assert session.find("DELETE", "/personal_access_tokens/self") is None
    assert session.find("GET", "/user") is None


def test_revoke_repo_token_of_another_projects_token_revokes_nothing() -> None:
    session = FakeSession(
        [
            ("GET", "/personal_access_tokens/self", FakeResponse(200, {"id": 78})),
            (
                "GET",
                f"{PROJECT}/access_tokens/78",
                FakeResponse(404, {"message": "404 Not Found"}),
            ),
        ]
    )
    _adapter(session, repo_tokens=True).revoke_repo_token(
        repo_id="grp/proj", token=MINTED
    )
    assert session.find("DELETE", "/personal_access_tokens/self") is None


def test_revoke_repo_token_never_revokes_the_bot_token() -> None:
    session = FakeSession([])
    _adapter(session, repo_tokens=True).revoke_repo_token(
        repo_id="grp/proj", token=TOKEN
    )
    assert session.calls == []


def test_a_revoke_error_never_holds_the_revoked_token() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/personal_access_tokens/self",
                FakeResponse(500, {"message": f"oops {MINTED}"}),
            )
        ]
    )
    with pytest.raises(SourceControlError) as caught:
        _adapter(session, repo_tokens=True).revoke_repo_token(
            repo_id="grp/proj", token=MINTED
        )
    assert MINTED not in str(caught.value) and TOKEN not in str(caught.value)


# -- subgroups -------------------------------------------------------------------

SUB_PROJECT = "/projects/grp%2Fsub%2Fproj"
_SUB_PROJECT_JSON = {
    **_PROJECT_JSON,
    "id": 43,
    "path_with_namespace": "grp/sub/proj",
    "namespace": {"full_path": "grp/sub"},
    "web_url": "https://gitlab.example.com/grp/sub/proj",
}


def test_a_project_in_a_subgroup_is_one_encoded_segment() -> None:
    encoded = base64.b64encode(b"hello\n").decode()
    session = FakeSession(
        [
            (
                "GET",
                f"{SUB_PROJECT}/repository/files/a.txt?ref=main",
                FakeResponse(
                    200,
                    {
                        "file_name": "a.txt",
                        "file_path": "a.txt",
                        "size": 6,
                        "encoding": "base64",
                        "content": encoded,
                    },
                ),
            ),
            (
                "POST",
                f"{SUB_PROJECT}/repository/branches?branch=landing&ref=main",
                FakeResponse(201, {"name": "landing", "commit": {"id": BASE}}),
            ),
            ("POST", f"{SUB_PROJECT}/merge_requests", FakeResponse(201, _mr())),
        ]
    )
    adapter = _adapter(session)
    found = adapter.get_file(repo_id="grp/sub/proj", path="a.txt", ref="main")
    assert found.text == "hello\n"
    branch = adapter.create_branch(
        repo_id="grp/sub/proj", name="landing", from_ref="main"
    )
    assert branch.name == "landing"
    proposal = adapter.create_proposal(
        repo_id="grp/sub/proj",
        title="T",
        body="B",
        source_branch="landing",
        target_branch="main",
    )
    assert proposal.number == 7
    assert session.calls
    assert all(call["url"].startswith(f"{API}{SUB_PROJECT}/") for call in session.calls)


def test_create_repo_in_a_subgroup_finds_the_subgroups_namespace() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/namespaces/grp%2Fsub",
                FakeResponse(200, {"id": 12, "full_path": "grp/sub"}),
            ),
            ("POST", "/projects", FakeResponse(201, _SUB_PROJECT_JSON)),
        ]
    )
    repo = _adapter(session).create_repo(owner="grp/sub", name="proj")
    assert (repo.owner, repo.name) == ("grp/sub", "proj")
    assert session.one("POST", "/projects")["json"]["namespace_id"] == 12
    assert session.one("POST", "/projects")["json"]["path"] == "proj"


def test_ensure_repo_in_a_subgroup_reads_the_project_first() -> None:
    session = FakeSession([("GET", SUB_PROJECT, FakeResponse(200, _SUB_PROJECT_JSON))])
    repo = _adapter(session).ensure_repo(owner="grp/sub", name="proj")
    assert (repo.owner, repo.name) == ("grp/sub", "proj")
    assert session.find("POST", "/projects") is None


def test_a_group_takes_projects_in_its_subgroups_only() -> None:
    session = FakeSession(
        [
            ("GET", "/namespaces/", FakeResponse(200, {"id": 12})),
            ("POST", "/projects", FakeResponse(201, _SUB_PROJECT_JSON)),
        ]
    )
    adapter = _adapter(session, group="grp")
    assert adapter.create_repo(owner="Grp/sub", name="proj").owner == "grp/sub"
    for owner in ("grpx/sub", "other/grp"):
        with pytest.raises(ValidationError):
            adapter.create_repo(owner=owner, name="proj")


def test_a_subgroup_project_through_the_service_as_a_named_forge() -> None:
    encoded = base64.b64encode(b"hello\n").decode()
    session = FakeSession(
        [
            (
                "GET",
                f"{SUB_PROJECT}/repository/files/a.txt?ref=main",
                FakeResponse(
                    200,
                    {
                        "file_name": "a.txt",
                        "file_path": "a.txt",
                        "size": 6,
                        "encoding": "base64",
                        "content": encoded,
                    },
                ),
            ),
            (
                "POST",
                f"{SUB_PROJECT}/repository/branches?branch=landing&ref=main",
                FakeResponse(201, {"name": "landing", "commit": {"id": BASE}}),
            ),
            ("POST", f"{SUB_PROJECT}/merge_requests", FakeResponse(201, _mr())),
            (
                "GET",
                "/namespaces/grp%2Fsub",
                FakeResponse(200, {"id": 12, "full_path": "grp/sub"}),
            ),
            ("POST", "/projects", FakeResponse(201, _SUB_PROJECT_JSON)),
        ]
    )
    sc = SourceControlService(InMemoryAdapter(), forges={"gitlab": _adapter(session)})
    repo_id = "gitlab:grp/sub/proj"
    assert sc.get_file(repo_id=repo_id, path="a.txt", ref="main").text == "hello\n"
    sc.create_branch(repo_id=repo_id, name="landing", from_ref="main")
    proposal = sc.create_proposal(
        repo_id=repo_id,
        title="T",
        body="B",
        source_branch="landing",
        target_branch="main",
    )
    assert proposal.number == 7
    created = sc.create_repo(owner="grp/sub", name="proj", forge="gitlab")
    assert full_repo_id(created) == repo_id
    (create,) = [c for c in session.calls if c["url"] == f"{API}/projects"]
    assert create["json"]["namespace_id"] == 12
    project_calls = [c["url"] for c in session.calls if "/projects/" in c["url"]]
    assert project_calls
    assert all(f"{API}{SUB_PROJECT}/" in url for url in project_calls)


# -- a project that was renamed ------------------------------------------------


def _moved(location: str) -> FakeResponse:
    return FakeResponse(301, {"message": "301 Moved"}, {"Location": location})


def test_the_present_name_follows_the_projects_number_and_not_the_address() -> None:
    now = {**_PROJECT_JSON, "path_with_namespace": "grp/sub/now"}
    session = FakeSession(
        [
            ("GET", "/projects/grp%2Fold", _moved("https://evil.test/projects/42")),
            ("GET", "/projects/42", FakeResponse(200, now)),
            ("GET", "/projects/grp%2Fproj", FakeResponse(200, _PROJECT_JSON)),
        ]
    )
    adapter = _adapter(session)
    assert adapter.present_name(repo_id="grp/old") == "grp/sub/now"
    # ``FakeSession`` refuses a request that leaves the API.
    assert [c["url"] for c in session.calls] == [
        f"{API}/projects/grp%2Fold",
        f"{API}/projects/42",
    ]
    assert adapter.present_name(repo_id="grp/proj") == "grp/proj"


@pytest.mark.parametrize(
    "response",
    [
        _moved("https://gitlab.example.com/users/sign_in"),
        _moved(""),
        FakeResponse(200, {"id": 42}),
        FakeResponse(200, {"path_with_namespace": "grp/**"}),
        FakeResponse(404, {"message": "404 Project Not Found"}),
        FakeResponse(403, {"message": "403 Forbidden"}),
    ],
)
def test_an_answer_with_no_project_gives_no_name(response: FakeResponse) -> None:
    adapter = _adapter(FakeSession([("GET", "/projects/grp%2Fold", response)]))
    with pytest.raises(SourceControlError):
        adapter.present_name(repo_id="grp/old")
