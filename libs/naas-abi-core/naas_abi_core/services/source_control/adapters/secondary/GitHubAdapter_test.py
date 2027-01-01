from __future__ import annotations

import base64
import json as jsonlib
import re
import threading
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from naas_abi_core.services.source_control.adapters.secondary.GitHubAdapter import (
    MERGE_RETRY_WAITS,
    GitHubAdapter,
)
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
    Commit,
    FileWrite,
    HeadMovedError,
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
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    CollaboratorContract,
    GenericSourceControlSecondaryAdapterTest,
)

API = "https://ghe.example.com/api/v3"
TOKEN = "test-token-not-real-0123456789"
INSTALLATION_TOKEN = "test-installation-token-not-real-01"
REPO_TOKEN = "test-repo-token-not-real-0123456789"
APP_ID = "12345"
HEAD = "a" * 40
BASE = "b" * 40
NOW = 1_800_000_000.0


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.content = b"" if payload is None else jsonlib.dumps(payload).encode()
        self.text = self.content.decode()

    def json(self) -> Any:
        return self._payload


class FakeSession:
    """Routes (method, path regex, without the query) to responses; a route
    with several responses gives them in turn, then repeats the last one."""

    def __init__(self) -> None:
        self.routes: list[tuple[str, str, list[FakeResponse]]] = []
        self.calls: list[dict] = []
        self._lock = threading.Lock()

    def on(self, method: str, pattern: str, *responses: FakeResponse) -> FakeSession:
        self.routes.append((method, pattern, list(responses) or [FakeResponse(204)]))
        return self

    def request(
        self, method, url, headers=None, json=None, timeout=None, allow_redirects=True
    ):
        with self._lock:
            self.calls.append(
                {
                    "method": method,
                    "url": url,
                    "headers": dict(headers or {}),
                    "json": jsonlib.loads(jsonlib.dumps(json)),
                    "allow_redirects": allow_redirects,
                }
            )
            path = url.removeprefix(API)
            route = path.split("?", 1)[0]
            for m, pattern, responses in self.routes:
                if m == method and re.fullmatch(pattern, route):
                    return responses.pop(0) if len(responses) > 1 else responses[0]
        return FakeResponse(404, {"message": "Not Found"})

    def find(self, method: str, pattern: str) -> dict:
        for call in self.calls:
            route = call["url"][len(API) :].split("?", 1)[0]
            if call["method"] == method and re.fullmatch(pattern, route):
                return call
        raise AssertionError(f"no {method} {pattern} in {self.urls()}")

    def count(self, method: str, pattern: str) -> int:
        return sum(
            1
            for call in self.calls
            if call["method"] == method
            and re.fullmatch(pattern, call["url"][len(API) :].split("?", 1)[0])
        )

    def urls(self) -> list[str]:
        return [f"{c['method']} {c['url']}" for c in self.calls]


class Clock:
    def __init__(self, now: float = NOW) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _adapter(session: FakeSession, **kwargs: Any) -> GitHubAdapter:
    options: dict[str, Any] = {
        "api_url": API,
        "auth": "token",
        "token": TOKEN,
        "session": session,
        "sleep": lambda _: None,
    }
    options.update(kwargs)
    return GitHubAdapter(**options)


@pytest.fixture(scope="module")
def rsa_key() -> tuple[str, Any]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return pem, key.public_key()


def _app(session: FakeSession, pem: str, **kwargs: Any) -> GitHubAdapter:
    return _adapter(
        session,
        auth="app",
        token="",
        app_id=APP_ID,
        private_key=pem,
        clock=kwargs.pop("clock", Clock()),
        **kwargs,
    )


def _iso(epoch: float) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _minted(token: str = INSTALLATION_TOKEN, life: float = 3600) -> FakeResponse:
    return FakeResponse(201, {"token": token, "expires_at": _iso(NOW + life)})


_PULL = {
    "id": 100,
    "number": 7,
    "title": "Add feature",
    "body": "body",
    "state": "open",
    "merged": False,
    "merged_at": None,
    "mergeable": True,
    "head": {"ref": "feature", "sha": HEAD},
    "base": {"ref": "main"},
    "user": {"login": "bot[bot]"},
    "html_url": "https://ghe.example.com/o/r/pull/7",
}


class TestGitHubAdapter(GenericSourceControlSecondaryAdapterTest):
    @pytest.fixture
    def adapter_class(self):
        return GitHubAdapter


# -- configuration -----------------------------------------------------------


def test_auth_app_needs_an_app_id_and_a_private_key() -> None:
    with pytest.raises(ValueError, match="app_id and private_key"):
        GitHubAdapter(auth="app", app_id=APP_ID, session=FakeSession())
    with pytest.raises(ValueError, match="app_id and private_key"):
        GitHubAdapter(auth="app", private_key="pem", session=FakeSession())


def test_auth_token_needs_a_token_and_auth_is_app_or_token() -> None:
    with pytest.raises(ValueError, match="needs token"):
        GitHubAdapter(auth="token", session=FakeSession())
    with pytest.raises(ValueError, match="'app' or 'token'"):
        GitHubAdapter(auth="oauth", token=TOKEN, session=FakeSession())


@pytest.mark.parametrize(
    "url",
    [
        "http://ghe.example.com/api/v3",
        "ftp://ghe.example.com",
        "https://user:pw@ghe.example.com/api/v3",
        "https://ghe.example.com/api/v3?x=1",
        "",
    ],
)
def test_api_url_is_https_without_credentials(url: str) -> None:
    with pytest.raises(ValueError, match="api_url"):
        GitHubAdapter(api_url=url, auth="token", token=TOKEN, session=FakeSession())


def test_http_is_accepted_on_a_loopback_host_only() -> None:
    GitHubAdapter(
        api_url="http://127.0.0.1:8080/api/v3",
        auth="token",
        token=TOKEN,
        session=FakeSession(),
    )


def test_repr_holds_no_secret(rsa_key) -> None:
    pem, _ = rsa_key
    for adapter in (_adapter(FakeSession()), _app(FakeSession(), pem)):
        text = repr(adapter)
        assert TOKEN not in text
        assert "PRIVATE KEY" not in text
        assert all(line not in text for line in pem.splitlines()[1:-1])


# -- HTTP --------------------------------------------------------------------


def test_requests_carry_the_api_headers_and_the_token() -> None:
    session = FakeSession().on("GET", "/repos/o/r/branches", FakeResponse(200, []))
    _adapter(session).list_branches(repo_id="o/r")
    call = session.calls[0]
    assert call["url"].startswith(f"{API}/repos/o/r/branches?")
    assert call["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert call["headers"]["Accept"] == "application/vnd.github+json"
    assert call["headers"]["X-GitHub-Api-Version"] == "2022-11-28"
    assert call["headers"]["User-Agent"] == "naas-abi-source-control"
    assert call["allow_redirects"] is False


def test_url_segments_are_encoded() -> None:
    session = FakeSession().on(
        "GET", r"/repos/o/r/contents/a%20b/c%3Fd", FakeResponse(200, [])
    )
    _adapter(session).list_contents(repo_id="o/r", path="a b/c?d", ref="x/y")
    assert session.calls[0]["url"].endswith("/contents/a%20b/c%3Fd?ref=x%2Fy")


def test_a_dot_segment_is_refused_before_any_request() -> None:
    session = FakeSession()
    with pytest.raises(ValidationError):
        _adapter(session).get_file(repo_id="o/r", path="../../user")
    assert session.calls == []


def test_a_list_reads_every_page_by_link_header() -> None:
    session = FakeSession().on(
        "GET",
        "/repos/o/r/branches",
        FakeResponse(
            200,
            [{"name": "main", "commit": {"sha": BASE}, "protected": True}],
            {
                "Link": f'<{API}/repositories/1/branches?per_page=100&page=2>; rel="next"'
            },
        ),
    )
    session.on(
        "GET",
        "/repositories/1/branches",
        FakeResponse(
            200,
            [{"name": "dev", "commit": {"sha": HEAD}}],
            {"Link": f'<{API}/repositories/1/branches?page=1>; rel="prev"'},
        ),
    )
    branches = _adapter(session).list_branches(repo_id="o/r")
    assert [(b.name, b.commit_sha, b.protected) for b in branches] == [
        ("main", BASE, True),
        ("dev", HEAD, False),
    ]
    assert len(session.calls) == 2


def test_a_list_stops_at_1000_items() -> None:
    page = [{"name": f"b{i}", "commit": {"sha": HEAD}} for i in range(100)]
    session = FakeSession().on(
        "GET",
        "/repos/o/r/branches",
        FakeResponse(
            200, page, {"Link": f'<{API}/repos/o/r/branches?page=2>; rel="next"'}
        ),
    )
    assert len(_adapter(session).list_branches(repo_id="o/r")) == 1000
    assert len(session.calls) == 10


def test_a_next_page_on_another_origin_is_refused() -> None:
    session = FakeSession().on(
        "GET",
        "/repos/o/r/branches",
        FakeResponse(
            200,
            [],
            {"Link": '<https://evil.example.net/api/v3/x?page=2>; rel="next"'},
        ),
    )
    with pytest.raises(SourceControlError, match="another origin"):
        _adapter(session).list_branches(repo_id="o/r")
    assert all(c["url"].startswith(API) for c in session.calls)


def test_a_redirect_to_another_origin_is_not_followed() -> None:
    session = FakeSession().on(
        "GET",
        "/repos/o/r",
        FakeResponse(301, {}, {"Location": "https://evil.example.net/steal"}),
    )
    with pytest.raises(SourceControlError, match="another origin"):
        _adapter(session).ensure_repo(owner="o", name="r")
    assert all(c["url"].startswith(API) for c in session.calls)


@pytest.mark.parametrize("status", [301, 302, 303])
def test_a_write_is_not_sent_again_after_a_redirect_that_drops_its_method(
    status,
) -> None:
    session = FakeSession()
    session.on(
        "DELETE",
        "/repos/o/r",
        FakeResponse(status, {}, {"Location": f"{API}/repositories/9"}),
    )
    with pytest.raises(SourceControlError, match="redirected"):
        _adapter(session).delete_repo(repo_id="o/r")
    assert len(session.calls) == 1


def test_a_write_follows_a_307_with_its_method_and_body() -> None:
    session = FakeSession()
    session.on(
        "PUT",
        "/repos/o/r/collaborators/alice",
        FakeResponse(
            307, {}, {"Location": f"{API}/repositories/9/collaborators/alice"}
        ),
    )
    session.on("PUT", "/repositories/9/collaborators/alice", FakeResponse(204))
    _adapter(session).add_collaborator(repo_id="o/r", username="alice")
    assert session.calls[1]["method"] == "PUT"
    assert session.calls[1]["json"] == {"permission": "push"}


@pytest.mark.parametrize("status", [302, 303])
def test_a_read_follows_a_302_or_a_303(status) -> None:
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/old",
        FakeResponse(status, {}, {"Location": f"{API}/repositories/9"}),
    )
    session.on("GET", "/repositories/9", FakeResponse(200, _REPO))
    assert _adapter(session).ensure_repo(owner="o", name="old").name == "r"


def test_a_redirect_on_the_same_origin_is_followed() -> None:
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/old",
        FakeResponse(301, {}, {"Location": f"{API}/repositories/9"}),
    )
    session.on(
        "GET",
        "/repositories/9",
        FakeResponse(200, {"id": 9, "name": "new", "owner": {"login": "o"}}),
    )
    repo = _adapter(session).ensure_repo(owner="o", name="old")
    assert repo.name == "new"
    assert session.calls[1]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert _adapter(session).present_name(repo_id="o/old") == "o/new"


def test_a_repository_that_github_does_not_name_has_no_present_name() -> None:
    session = FakeSession().on("GET", "/repos/o/r", FakeResponse(200, {"id": 9}))
    with pytest.raises(SourceControlError, match="did not name"):
        _adapter(session).present_name(repo_id="o/r")


# -- errors ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "headers", "error"),
    [
        (401, {}, AccessDeniedError),
        (403, {}, AccessDeniedError),
        (404, {}, RepoNotFoundError),
        (422, {}, ValidationError),
        (500, {}, SourceControlError),
        (502, {}, SourceControlError),
    ],
)
def test_statuses_map_to_typed_errors(status, headers, error) -> None:
    session = FakeSession().on(
        "GET",
        "/repos/o/r/branches",
        FakeResponse(status, {"message": "Nope"}, headers),
    )
    with pytest.raises(error) as caught:
        _adapter(session).list_branches(repo_id="o/r")
    assert caught.value.status == status
    assert "Nope" in str(caught.value)


def test_401_says_the_token_is_refused() -> None:
    session = FakeSession().on(
        "GET", "/repos/o/r/branches", FakeResponse(401, {"message": "Bad credentials"})
    )
    with pytest.raises(AccessDeniedError, match="the token is refused"):
        _adapter(session).list_branches(repo_id="o/r")


@pytest.mark.parametrize(
    ("status", "headers", "reset"),
    [
        (
            403,
            {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1800000600"},
            "2027-01-15T08:10:00+00:00",
        ),
        (429, {"Retry-After": "30"}, "30 seconds"),
        (403, {"Retry-After": "60"}, "60 seconds"),
    ],
)
def test_a_rate_limit_is_status_429_with_its_reset(status, headers, reset) -> None:
    session = FakeSession().on(
        "GET", "/repos/o/r/branches", FakeResponse(status, {"message": "rate"}, headers)
    )
    with pytest.raises(SourceControlError) as caught:
        _adapter(session).list_branches(repo_id="o/r")
    assert type(caught.value) is SourceControlError
    assert caught.value.status == 429
    assert f"retry after {reset}" in str(caught.value)


def test_a_message_is_one_short_line_with_the_validation_errors() -> None:
    session = FakeSession().on(
        "GET",
        "/repos/o/r/branches",
        FakeResponse(
            422,
            {
                "message": "Validation\nFailed",
                "errors": [{"resource": "X", "code": "custom", "message": "x" * 500}],
            },
        ),
    )
    with pytest.raises(ValidationError) as caught:
        _adapter(session).list_branches(repo_id="o/r")
    text = str(caught.value)
    assert "\n" not in text
    assert len(text) <= 300
    assert text.startswith("Validation Failed; xxx")


def test_no_exception_text_holds_the_token() -> None:
    echo = {"message": f"token {TOKEN} is bad", "errors": [f"again {TOKEN}"]}
    for status in (401, 403, 404, 422, 500):
        session = FakeSession().on(
            "GET", "/repos/o/r/branches", FakeResponse(status, echo)
        )
        with pytest.raises(SourceControlError) as caught:
            _adapter(session).list_branches(repo_id="o/r")
        assert TOKEN not in str(caught.value)
        assert TOKEN not in repr(caught.value)
        assert "***" in str(caught.value)


def test_a_transport_error_is_masked() -> None:
    class Broken(FakeSession):
        def request(self, *args, **kwargs):
            raise ConnectionError(f"boom with {TOKEN}")

    with pytest.raises(SourceControlError) as caught:
        _adapter(Broken()).list_branches(repo_id="o/r")
    assert TOKEN not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


def test_no_exception_text_holds_the_private_key(rsa_key) -> None:
    pem, _ = rsa_key
    line = pem.splitlines()[3]
    session = FakeSession().on(
        "POST",
        "/app/installations/1/access_tokens",
        FakeResponse(401, {"message": f"bad key {line}"}),
    )
    with pytest.raises(AccessDeniedError) as caught:
        _app(session, pem, installation_id="1").list_branches(repo_id="o/r")
    assert line not in str(caught.value)


def test_a_key_that_cannot_sign_says_so_without_the_key() -> None:
    armor = "PRIVATE " + "KEY-----"  # put together: no scanner takes it for a key
    key = f"-----BEGIN {armor}\nnot-a-real-key-value-at-all\n-----END {armor}\n"
    adapter = GitHubAdapter(
        api_url=API, auth="app", app_id=APP_ID, private_key=key, installation_id="1",
        session=FakeSession(),
    )  # fmt: skip
    with pytest.raises(AccessDeniedError) as caught:
        adapter.list_branches(repo_id="o/r")
    assert "cannot sign" in str(caught.value)
    assert "not-a-real-key" not in str(caught.value)


# -- App authentication ------------------------------------------------------


def test_the_app_jwt_is_rs256_and_short(rsa_key) -> None:
    pem, public = rsa_key
    session = FakeSession()
    session.on("GET", "/repos/o/r/installation", FakeResponse(200, {"id": 77}))
    session.on("POST", "/app/installations/77/access_tokens", _minted())
    session.on("GET", "/repos/o/r/branches", FakeResponse(200, []))
    _app(session, pem).list_branches(repo_id="o/r")

    lookup = session.find("GET", "/repos/o/r/installation")
    encoded = lookup["headers"]["Authorization"].removeprefix("Bearer ")
    assert jwt.get_unverified_header(encoded)["alg"] == "RS256"
    claims = jwt.decode(
        encoded, public, algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False}
    )  # fmt: skip
    assert claims["iss"] == APP_ID
    assert claims["iat"] == int(NOW) - 60
    assert 0 < claims["exp"] - int(NOW) <= 600
    listed = session.find("GET", "/repos/o/r/branches")
    assert listed["headers"]["Authorization"] == f"Bearer {INSTALLATION_TOKEN}"


def test_the_installation_token_is_kept_until_5_minutes_before_its_end(rsa_key) -> None:
    pem, _ = rsa_key
    clock = Clock()
    session = FakeSession()
    session.on("GET", "/repos/o/r/installation", FakeResponse(200, {"id": 77}))
    session.on(
        "POST",
        "/app/installations/77/access_tokens",
        _minted("test-first-token-not-real-000"),
        _minted("test-second-token-not-real-00", life=2 * 3600),
    )
    session.on("GET", "/repos/o/r/branches", FakeResponse(200, []))
    adapter = _app(session, pem, clock=clock)
    adapter.list_branches(repo_id="o/r")
    clock.now = NOW + 3600 - 301
    adapter.list_branches(repo_id="o/r")
    assert session.count("POST", "/app/installations/77/access_tokens") == 1
    assert session.count("GET", "/repos/o/r/installation") == 1
    clock.now = NOW + 3600 - 299
    adapter.list_branches(repo_id="o/r")
    assert session.count("POST", "/app/installations/77/access_tokens") == 2
    last = [c for c in session.calls if "/branches" in c["url"]][-1]
    assert last["headers"]["Authorization"] == "Bearer test-second-token-not-real-00"


def test_threads_that_need_a_token_at_once_mint_it_once(rsa_key) -> None:
    pem, _ = rsa_key
    session = FakeSession()
    session.on("POST", "/app/installations/5/access_tokens", _minted())
    session.on("GET", "/repos/o/r/branches", FakeResponse(200, []))
    adapter = _app(session, pem, installation_id="5")
    threads = [
        threading.Thread(target=adapter.list_branches, kwargs={"repo_id": "o/r"})
        for _ in range(12)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert session.count("POST", "/app/installations/5/access_tokens") == 1
    assert session.count("GET", "/repos/o/r/branches") == 12


def test_a_refused_installation_token_is_minted_again(rsa_key) -> None:
    pem, _ = rsa_key
    session = FakeSession()
    session.on("POST", "/app/installations/5/access_tokens", _minted())
    session.on(
        "GET",
        "/repos/o/r/branches",
        FakeResponse(401, {"message": "Bad credentials"}),
        FakeResponse(200, []),
    )
    adapter = _app(session, pem, installation_id="5")
    with pytest.raises(AccessDeniedError):
        adapter.list_branches(repo_id="o/r")
    adapter.list_branches(repo_id="o/r")
    assert session.count("POST", "/app/installations/5/access_tokens") == 2


def test_list_repos_finds_the_installation_of_the_organization(rsa_key) -> None:
    pem, _ = rsa_key
    session = FakeSession()
    session.on(
        "GET", "/orgs/acme/installation", FakeResponse(404, {"message": "Not Found"})
    )
    session.on("GET", "/users/acme/installation", FakeResponse(200, {"id": 9}))
    session.on("POST", "/app/installations/9/access_tokens", _minted())
    session.on(
        "GET",
        "/installation/repositories",
        FakeResponse(
            200,
            {
                "total_count": 1,
                "repositories": [
                    {
                        "id": 1,
                        "name": "r",
                        "owner": {"login": "acme"},
                        "default_branch": "main",
                    }
                ],
            },
        ),
    )
    repos = _app(session, pem, organization="acme").list_repos()
    assert [(r.owner, r.name, r.default_branch) for r in repos] == [
        ("acme", "r", "main")
    ]


def test_without_installation_or_organization_the_only_installation_is_used(
    rsa_key,
) -> None:
    pem, _ = rsa_key
    session = FakeSession()
    session.on("GET", "/app/installations", FakeResponse(200, [{"id": 3}]))
    session.on("POST", "/app/installations/3/access_tokens", _minted())
    session.on(
        "GET", "/installation/repositories", FakeResponse(200, {"repositories": []})
    )
    assert _app(session, pem).list_repos() == []

    several = FakeSession().on(
        "GET", "/app/installations", FakeResponse(200, [{"id": 3}, {"id": 4}])
    )
    with pytest.raises(ValidationError, match="installation_id or organization"):
        _app(several, pem).list_repos()


# -- repositories ------------------------------------------------------------

_REPO = {
    "id": 1,
    "name": "r",
    "owner": {"login": "o"},
    "default_branch": "main",
    "clone_url": "https://ghe.example.com/o/r.git",
    "html_url": "https://ghe.example.com/o/r",
    "private": True,
}


def test_ensure_repo_reads_an_existing_repository() -> None:
    session = FakeSession().on("GET", "/repos/o/r", FakeResponse(200, _REPO))
    repo = _adapter(session).ensure_repo(owner="o", name="r")
    assert (repo.owner, repo.name, repo.default_branch) == ("o", "r", "main")
    assert len(session.calls) == 1


def test_ensure_repo_makes_a_missing_repository_in_the_organization() -> None:
    session = FakeSession()
    session.on("GET", "/user", FakeResponse(200, {"login": "bot"}))
    session.on("POST", "/orgs/o/repos", FakeResponse(201, _REPO))
    repo = _adapter(session).ensure_repo(owner="o", name="r", auto_init=False)
    assert repo.name == "r"
    assert session.find("POST", "/orgs/o/repos")["json"] == {
        "name": "r",
        "private": True,
        "auto_init": False,
    }


@pytest.mark.parametrize(
    ("branches", "empty"), [([], True), ([{"name": "main"}], False)]
)
def test_a_repository_of_size_0_is_empty_when_it_has_no_branch(branches, empty) -> None:
    session = FakeSession()
    session.on("GET", "/repos/o/r", FakeResponse(200, {**_REPO, "size": 0}))
    session.on("GET", "/repos/o/r/branches", FakeResponse(200, branches))
    assert _adapter(session).ensure_repo(owner="o", name="r").empty is empty
    assert "per_page=1" in session.find("GET", "/repos/o/r/branches")["url"]


def test_a_repository_with_a_size_is_not_empty_with_no_more_reads() -> None:
    session = FakeSession().on(
        "GET", "/repos/o/r", FakeResponse(200, {**_REPO, "size": 3})
    )
    assert _adapter(session).ensure_repo(owner="o", name="r").empty is False
    assert len(session.calls) == 1


def test_a_failed_branch_read_leaves_the_repository_not_empty() -> None:
    session = FakeSession()
    session.on("GET", "/repos/o/r", FakeResponse(200, {**_REPO, "size": 0}))
    session.on("GET", "/repos/o/r/branches", FakeResponse(500, {"message": "x"}))
    assert _adapter(session).ensure_repo(owner="o", name="r").empty is False


def test_create_repo_in_the_configured_organization_does_not_read_the_user() -> None:
    session = FakeSession()
    session.on(
        "GET", "/user", FakeResponse(403, {"message": "Resource not accessible"})
    )
    session.on("POST", "/orgs/Acme/repos", FakeResponse(201, _REPO))
    _adapter(session, organization="acme").create_repo(owner="Acme", name="r")
    assert session.count("GET", "/user") == 0
    assert session.count("POST", "/orgs/Acme/repos") == 1


def test_create_repo_of_the_tokens_own_user_posts_to_user_repos() -> None:
    session = FakeSession()
    session.on("GET", "/user", FakeResponse(200, {"login": "Bot"}))
    session.on(
        "POST", "/user/repos", FakeResponse(201, {**_REPO, "owner": {"login": "Bot"}})
    )
    _adapter(session).create_repo(owner="bot", name="r")
    assert session.count("POST", "/user/repos") == 1


def test_create_repo_of_an_existing_name_raises_repo_exists() -> None:
    session = FakeSession()
    session.on("GET", "/user", FakeResponse(200, {"login": "bot"}))
    session.on(
        "POST",
        "/orgs/o/repos",
        FakeResponse(
            422,
            {
                "message": "Repository creation failed.",
                "errors": [{"resource": "Repository", "code": "custom", "field": "name",
                            "message": "name already exists on this account"}],
            },
        ),
    )  # fmt: skip
    with pytest.raises(RepoExistsError):
        _adapter(session).create_repo(owner="o", name="R")


def test_list_repos_with_a_token_reads_the_organization_or_the_user() -> None:
    session = FakeSession().on("GET", "/orgs/acme/repos", FakeResponse(200, [_REPO]))
    assert len(_adapter(session, organization="acme").list_repos()) == 1
    session = FakeSession().on("GET", "/user/repos", FakeResponse(200, [_REPO]))
    assert len(_adapter(session).list_repos()) == 1


def test_delete_repo_and_a_missing_one() -> None:
    session = FakeSession().on("DELETE", "/repos/o/r", FakeResponse(204))
    _adapter(session).delete_repo(repo_id="o/r")
    with pytest.raises(RepoNotFoundError):
        _adapter(FakeSession()).delete_repo(repo_id="o/missing")


@pytest.mark.parametrize(
    ("permission", "level"), [("read", "pull"), ("write", "push"), ("admin", "admin")]
)
def test_add_collaborator_maps_the_permission(permission, level) -> None:
    session = FakeSession().on(
        "PUT", "/repos/o/r/collaborators/alice", FakeResponse(201, {})
    )
    _adapter(session).add_collaborator(
        repo_id="o/r", username="alice", permission=permission
    )
    assert session.calls[0]["json"] == {"permission": level}


def test_add_collaborator_refuses_an_unknown_permission() -> None:
    session = FakeSession()
    with pytest.raises(ValidationError):
        _adapter(session).add_collaborator(
            repo_id="o/r", username="a", permission="owner"
        )
    assert session.calls == []


# -- files -------------------------------------------------------------------


def test_list_contents_of_an_empty_repository_is_empty() -> None:
    session = FakeSession().on(
        "GET",
        "/repos/o/r/contents/",
        FakeResponse(404, {"message": "This repository is empty."}),
    )
    assert _adapter(session).list_contents(repo_id="o/r") == []
    with pytest.raises(RepoNotFoundError):
        _adapter(FakeSession()).list_contents(repo_id="o/missing")


def test_list_contents_gives_full_paths_dirs_first() -> None:
    session = FakeSession().on(
        "GET",
        "/repos/o/r/contents/docs",
        FakeResponse(
            200,
            [
                {"name": "b.md", "path": "docs/b.md", "type": "file", "size": 3},
                {"name": "img", "path": "docs/img", "type": "dir", "size": 0},
                {"name": "link", "path": "docs/link", "type": "symlink", "size": 1},
            ],
        ),
    )
    entries = _adapter(session).list_contents(repo_id="o/r", path="docs", ref="dev")
    assert [(e.path, e.type) for e in entries] == [
        ("docs/img", "dir"),
        ("docs/b.md", "file"),
        ("docs/link", "file"),
    ]
    assert session.calls[0]["url"].endswith("/contents/docs?ref=dev")


def test_get_file_decodes_base64_lines() -> None:
    encoded = base64.encodebytes(b"# Hello\n" * 20).decode()
    session = FakeSession().on(
        "GET",
        "/repos/o/r/contents/README.md",
        FakeResponse(200, {"name": "README.md", "path": "README.md", "size": 160,
                           "encoding": "base64", "content": encoded, "sha": "s"}),
    )  # fmt: skip
    file = _adapter(session).get_file(repo_id="o/r", path="README.md")
    assert file.text == "# Hello\n" * 20
    assert not file.is_binary


def test_get_file_over_1_mb_reads_the_blob() -> None:
    data = bytes([0, 255, 1]) * 10
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/r/contents/big.bin",
        FakeResponse(200, {"name": "big.bin", "path": "big.bin", "size": 2_000_000,
                           "encoding": "none", "content": "", "sha": "blob1"}),
    )  # fmt: skip
    session.on(
        "GET",
        "/repos/o/r/git/blobs/blob1",
        FakeResponse(
            200, {"encoding": "base64", "content": base64.b64encode(data).decode()}
        ),
    )
    file = _adapter(session).get_file(repo_id="o/r", path="big.bin", ref="main")
    assert file.is_binary and file.text is None and file.data == data


def test_get_file_of_a_directory_is_invalid() -> None:
    session = FakeSession().on("GET", "/repos/o/r/contents/docs", FakeResponse(200, []))
    with pytest.raises(ValidationError):
        _adapter(session).get_file(repo_id="o/r", path="docs")


def test_upsert_file_creates_then_updates_with_the_blob_sha() -> None:
    commit = {
        "commit": {"sha": HEAD, "message": "Add\n\nbody", "author": {"name": "A"}}
    }
    session = FakeSession()
    session.on(
        "GET", "/repos/o/r/contents/a.txt", FakeResponse(404, {"message": "Not Found"})
    )
    session.on("PUT", "/repos/o/r/contents/a.txt", FakeResponse(201, commit))
    result = _adapter(session).upsert_file(
        repo_id="o/r", path="/a.txt", content="hi", message="Add", branch="dev",
        author_name="A", author_email="a@example.com",
    )  # fmt: skip
    assert (result.sha, result.message, result.author) == (HEAD, "Add", "A")
    body = session.find("PUT", "/repos/o/r/contents/a.txt")["json"]
    assert "sha" not in body
    assert body["branch"] == "dev"
    assert base64.b64decode(body["content"]) == b"hi"
    assert body["author"] == {"name": "A", "email": "a@example.com"}

    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/r/contents/a.txt",
        FakeResponse(200, {"sha": "old", "type": "file"}),
    )
    session.on("PUT", "/repos/o/r/contents/a.txt", FakeResponse(200, commit))
    _adapter(session).upsert_file(
        repo_id="o/r", path="a.txt", content=b"\x00", message="m", branch="dev"
    )
    assert session.find("PUT", "/repos/o/r/contents/a.txt")["json"]["sha"] == "old"


def test_upsert_file_reads_again_and_tries_once_more_on_a_sha_race() -> None:
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/r/contents/a.txt",
        FakeResponse(200, {"sha": "old", "type": "file"}),
        FakeResponse(200, {"sha": "new", "type": "file"}),
    )
    session.on(
        "PUT",
        "/repos/o/r/contents/a.txt",
        FakeResponse(409, {"message": "a.txt does not match old"}),
        FakeResponse(200, {"commit": {"sha": HEAD}}),
    )
    result = _adapter(session).upsert_file(
        repo_id="o/r", path="a.txt", content="x", message="m", branch="dev"
    )
    assert result.sha == HEAD
    puts = [c["json"]["sha"] for c in session.calls if c["method"] == "PUT"]
    assert puts == ["old", "new"]


def _tree_routes(
    session: FakeSession, *, existing: set[str] | dict[str, str]
) -> FakeSession:
    """The routes of a tree write. ``existing``: the files of the base tree
    (``t0``), with their mode (100644 when a set is given)."""
    session.on(
        "GET",
        "/repos/o/r/git/ref/heads/dev",
        FakeResponse(200, {"object": {"sha": BASE}}),
    )
    session.on(
        "GET",
        f"/repos/o/r/git/commits/{BASE}",
        FakeResponse(200, {"tree": {"sha": "t0"}}),
    )
    modes = (
        existing if isinstance(existing, dict) else dict.fromkeys(existing, "100644")
    )
    folders: dict[str, list[dict]] = {"": []}
    for path, mode in sorted(modes.items()):
        parts = path.split("/")
        for depth in range(1, len(parts)):
            above, name = "/".join(parts[: depth - 1]), parts[depth - 1]
            here = "/".join(parts[:depth])
            if here not in folders:
                folders[here] = []
                folders[above].append(
                    {"path": name, "type": "tree", "sha": f"t-{here}"}
                )
        folders["/".join(parts[:-1])].append(
            {"path": parts[-1], "type": "blob", "mode": mode, "sha": "x"}
        )
    for folder, entries in folders.items():
        sha = f"t-{folder}" if folder else "t0"
        session.on(
            "GET",
            f"/repos/o/r/git/trees/{re.escape(sha)}",
            FakeResponse(200, {"tree": entries}),
        )
    session.on("POST", "/repos/o/r/git/blobs", FakeResponse(201, {"sha": "blob"}))
    session.on("POST", "/repos/o/r/git/trees", FakeResponse(201, {"sha": "t1"}))
    session.on(
        "POST",
        "/repos/o/r/git/commits",
        FakeResponse(
            201,
            {"sha": HEAD, "message": "Two files", "author": {"name": "A", "date": "d"}},
        ),
    )
    return session


def test_upsert_files_makes_one_commit_with_the_git_data_api() -> None:
    session = _tree_routes(FakeSession(), existing={"f/old.txt"})
    session.on("PATCH", "/repos/o/r/git/refs/heads/dev", FakeResponse(200, {}))
    commit = _adapter(session).upsert_files(
        repo_id="o/r",
        files=[
            FileWrite(path="f/a.md", content="a"),
            FileWrite(path="f/b.bin", content=b"\x00\x01"),
            FileWrite(path="f/old.txt", content="", delete=True),
            FileWrite(path="f/absent.txt", content="", delete=True),
        ],
        message="Two files",
        branch="dev",
        author_name="A",
        author_email="a@example.com",
    )
    assert commit.sha == HEAD
    tree = session.find("POST", "/repos/o/r/git/trees")["json"]
    assert tree["base_tree"] == "t0"
    assert [(e["path"], e["sha"]) for e in tree["tree"]] == [
        ("f/a.md", "blob"),
        ("f/b.bin", "blob"),
        ("f/old.txt", None),
    ]
    blobs = [c["json"] for c in session.calls if c["url"].endswith("/git/blobs")]
    assert [base64.b64decode(b["content"]) for b in blobs] == [b"a", b"\x00\x01"]
    made = session.find("POST", "/repos/o/r/git/commits")["json"]
    assert made == {
        "message": "Two files",
        "tree": "t1",
        "parents": [BASE],
        "author": {"name": "A", "email": "a@example.com"},
    }
    assert session.find("PATCH", "/repos/o/r/git/refs/heads/dev")["json"] == {
        "sha": HEAD,
        "force": False,
    }


def test_upsert_files_keeps_the_mode_of_an_executable_file_and_a_link() -> None:
    session = _tree_routes(
        FakeSession(),
        existing={
            "bin/run.sh": "100755",
            "bin/current": "120000",
            "bin/x.md": "100644",
        },
    )
    session.on("PATCH", "/repos/o/r/git/refs/heads/dev", FakeResponse(200, {}))
    _adapter(session).upsert_files(
        repo_id="o/r",
        files=[
            FileWrite(path="bin/run.sh", content="#!/bin/sh\n"),
            FileWrite(path="bin/current", content="v2"),
            FileWrite(path="bin/new.md", content="new"),
            FileWrite(path="top.md", content="top"),
        ],
        message="m",
        branch="dev",
    )
    tree = session.find("POST", "/repos/o/r/git/trees")["json"]["tree"]
    assert [(e["path"], e["mode"]) for e in tree] == [
        ("bin/run.sh", "100755"),
        ("bin/current", "120000"),
        ("bin/new.md", "100644"),
        ("top.md", "100644"),
    ]
    # The root and bin/ are read once each.
    assert session.count("GET", "/repos/o/r/git/trees/t0") == 1
    assert session.count("GET", "/repos/o/r/git/trees/t-bin") == 1


def test_upsert_files_starts_again_when_the_branch_moved() -> None:
    session = _tree_routes(FakeSession(), existing=set())
    session.on(
        "PATCH",
        "/repos/o/r/git/refs/heads/dev",
        FakeResponse(422, {"message": "Update is not a fast forward"}),
        FakeResponse(200, {}),
    )
    _adapter(session).upsert_files(
        repo_id="o/r",
        files=[FileWrite(path="a", content="a")],
        message="m",
        branch="dev",
    )
    assert session.count("PATCH", "/repos/o/r/git/refs/heads/dev") == 2
    assert session.count("GET", "/repos/o/r/git/ref/heads/dev") == 2


def test_upsert_files_gives_up_after_3_attempts() -> None:
    session = _tree_routes(FakeSession(), existing=set())
    session.on(
        "PATCH",
        "/repos/o/r/git/refs/heads/dev",
        FakeResponse(422, {"message": "Update is not a fast forward"}),
    )
    with pytest.raises(ValidationError, match="fast forward"):
        _adapter(session).upsert_files(
            repo_id="o/r",
            files=[FileWrite(path="a", content="a")],
            message="m",
            branch="dev",
        )
    assert session.count("PATCH", "/repos/o/r/git/refs/heads/dev") == 3


def _conditional_write(session: FakeSession, expected_head: str) -> Commit:
    return _adapter(session).upsert_files(
        repo_id="o/r",
        files=[FileWrite(path="a", content="a")],
        message="m",
        branch="dev",
        expected_head=expected_head,
    )


def test_a_conditional_write_commits_on_the_head_it_expects() -> None:
    session = _tree_routes(FakeSession(), existing=set())
    session.on("PATCH", "/repos/o/r/git/refs/heads/dev", FakeResponse(200, {}))
    assert _conditional_write(session, BASE).sha == HEAD
    made = session.find("POST", "/repos/o/r/git/commits")["json"]
    assert made["parents"] == [BASE]
    assert session.find("PATCH", "/repos/o/r/git/refs/heads/dev")["json"] == {
        "sha": HEAD,
        "force": False,
    }


def test_a_conditional_write_on_an_old_head_sends_nothing() -> None:
    session = _tree_routes(FakeSession(), existing=set())
    with pytest.raises(HeadMovedError) as error:
        _conditional_write(session, "0" * 40)
    assert error.value.head == BASE
    assert {call["method"] for call in session.calls} == {"GET"}


def test_a_conditional_write_that_loses_the_race_is_not_tried_again() -> None:
    session = _tree_routes(FakeSession(), existing=set())
    session.on(
        "PATCH",
        "/repos/o/r/git/refs/heads/dev",
        FakeResponse(422, {"message": "Update is not a fast forward"}),
        FakeResponse(200, {}),
    )
    with pytest.raises(HeadMovedError):
        _conditional_write(session, BASE)
    assert session.count("PATCH", "/repos/o/r/git/refs/heads/dev") == 1


def test_upsert_files_with_only_missing_deletes_changes_nothing() -> None:
    session = _tree_routes(FakeSession(), existing=set())
    with pytest.raises(ValidationError, match="nothing to change"):
        _adapter(session).upsert_files(
            repo_id="o/r",
            files=[FileWrite(path="gone", content="", delete=True)],
            message="m",
            branch="dev",
        )
    assert session.count("POST", "/repos/o/r/git/commits") == 0


def test_upsert_files_on_a_missing_branch_raises_branch_not_found() -> None:
    with pytest.raises(BranchNotFoundError):
        _adapter(FakeSession()).upsert_files(
            repo_id="o/r",
            files=[FileWrite(path="a", content="a")],
            message="m",
            branch="no",
        )


# -- commits and branches ----------------------------------------------------


def test_list_commits_reads_the_ref_with_a_limit() -> None:
    session = FakeSession().on(
        "GET",
        "/repos/o/r/commits",
        FakeResponse(200, [{"sha": HEAD, "commit": {"message": "One\n\nmore", "author": {"name": "A", "date": "d"}}}]),
    )  # fmt: skip
    commits = _adapter(session).list_commits(repo_id="o/r", ref="dev", limit=5)
    assert [(c.sha, c.message, c.author, c.date) for c in commits] == [
        (HEAD, "One", "A", "d")
    ]
    assert session.calls[0]["url"].endswith("/commits?per_page=5&sha=dev")


def test_create_branch_from_the_commit_of_a_ref() -> None:
    session = FakeSession()
    session.on("GET", "/repos/o/r/commits/main", FakeResponse(200, {"sha": BASE}))
    session.on("POST", "/repos/o/r/git/refs", FakeResponse(201, {}))
    branch = _adapter(session).create_branch(
        repo_id="o/r", name="land/1", from_ref="main"
    )
    assert (branch.name, branch.commit_sha) == ("land/1", BASE)
    assert session.find("POST", "/repos/o/r/git/refs")["json"] == {
        "ref": "refs/heads/land/1",
        "sha": BASE,
    }


def test_create_branch_that_exists_raises_branch_name_conflict() -> None:
    session = FakeSession()
    session.on("GET", "/repos/o/r/commits/main", FakeResponse(200, {"sha": BASE}))
    session.on(
        "POST",
        "/repos/o/r/git/refs",
        FakeResponse(422, {"message": "Reference already exists"}),
    )
    with pytest.raises(BranchNameConflictError):
        _adapter(session).create_branch(repo_id="o/r", name="x", from_ref="main")


def test_create_branch_from_an_unknown_ref_raises_branch_not_found() -> None:
    session = FakeSession().on(
        "GET",
        "/repos/o/r/commits/nope",
        FakeResponse(422, {"message": "No commit found for SHA: nope"}),
    )
    with pytest.raises(BranchNotFoundError):
        _adapter(session).create_branch(repo_id="o/r", name="x", from_ref="nope")


@pytest.mark.parametrize("status", [404, 422])
def test_delete_branch_that_is_not_there_raises_branch_not_found(status) -> None:
    session = FakeSession().on(
        "DELETE",
        "/repos/o/r/git/refs/heads/a/b",
        FakeResponse(status, {"message": "Reference does not exist"}),
    )
    with pytest.raises(BranchNotFoundError):
        _adapter(session).delete_branch(repo_id="o/r", name="a/b")


def test_get_diff_names_the_files() -> None:
    session = FakeSession().on(
        "GET",
        f"/repos/o/r/compare/{BASE}...{HEAD}",
        FakeResponse(200, {"files": [
            {"filename": "a", "status": "added", "additions": 2, "deletions": 0, "patch": "@@"},
            {"filename": "c", "previous_filename": "b", "status": "renamed", "additions": 0, "deletions": 0},
        ]}),
    )  # fmt: skip
    diff = _adapter(session).get_diff(repo_id="o/r", base=BASE, head=HEAD)
    assert [(f.path, f.status, f.old_path) for f in diff.files] == [
        ("a", "added", None),
        ("c", "renamed", "b"),
    ]


@pytest.mark.parametrize(("count", "truncated"), [(299, False), (300, True)])
def test_get_diff_says_a_full_compare_page_may_be_cut(count, truncated) -> None:
    files = [
        {"filename": f"f{i}", "status": "added", "additions": 1, "deletions": 0}
        for i in range(count)
    ]
    session = FakeSession().on(
        "GET",
        f"/repos/o/r/compare/{BASE}...{HEAD}",
        FakeResponse(200, {"files": files}),
    )
    diff = _adapter(session).get_diff(repo_id="o/r", base=BASE, head=HEAD)
    assert (len(diff.files), diff.truncated) == (count, truncated)


def test_get_diff_with_an_unknown_commit_is_invalid() -> None:
    session = FakeSession().on("GET", "/repos/o/r", FakeResponse(200, _REPO))
    with pytest.raises(ValidationError):
        _adapter(session).get_diff(repo_id="o/r", base=BASE, head="0" * 40)


def test_get_diff_on_a_missing_repository_is_not_found() -> None:
    with pytest.raises(RepoNotFoundError):
        _adapter(FakeSession()).get_diff(repo_id="o/missing", base=BASE, head=HEAD)


# -- proposals ---------------------------------------------------------------


def test_create_proposal_posts_head_and_base_and_asks_reviewers() -> None:
    session = FakeSession()
    session.on(
        "POST", "/repos/o/r/pulls", FakeResponse(201, {**_PULL, "mergeable": None})
    )
    session.on("POST", "/repos/o/r/pulls/7/requested_reviewers", FakeResponse(201, {}))
    proposal = _adapter(session).create_proposal(
        repo_id="o/r", title="T", body="B", source_branch="feature", target_branch="main",
        reviewers=["alice"],
    )  # fmt: skip
    assert (proposal.number, proposal.state, proposal.head_sha) == (
        7,
        PROPOSAL_OPEN,
        HEAD,
    )
    assert proposal.mergeable is False
    assert session.find("POST", "/repos/o/r/pulls")["json"] == {
        "title": "T",
        "body": "B",
        "head": "feature",
        "base": "main",
    }
    assert session.find("POST", "/repos/o/r/pulls/7/requested_reviewers")["json"] == {
        "reviewers": ["alice"]
    }


def test_a_refused_reviewer_still_gives_the_open_proposal() -> None:
    session = FakeSession()
    session.on("POST", "/repos/o/r/pulls", FakeResponse(201, _PULL))
    session.on(
        "POST",
        "/repos/o/r/pulls/7/requested_reviewers",
        FakeResponse(
            422, {"message": "Reviews may only be requested from collaborators."}
        ),
    )
    proposal = _adapter(session).create_proposal(
        repo_id="o/r", title="T", body="B", source_branch="feature", target_branch="main",
        reviewers=["stranger"],
    )  # fmt: skip
    assert proposal.number == 7


def test_a_second_proposal_for_the_same_branches_gives_the_open_one() -> None:
    session = FakeSession()
    session.on(
        "POST",
        "/repos/o/r/pulls",
        FakeResponse(422, {"message": "Validation Failed", "errors": [
            {"resource": "PullRequest", "code": "custom",
             "message": "A pull request already exists for o:feature."}]}),
    )  # fmt: skip
    session.on("GET", "/repos/o/r/pulls", FakeResponse(200, [_PULL]))
    proposal = _adapter(session).create_proposal(
        repo_id="o/r",
        title="T",
        body="B",
        source_branch="feature",
        target_branch="main",
    )
    assert proposal.number == 7
    listed = session.find("GET", "/repos/o/r/pulls")["url"]
    assert listed.endswith("/pulls?head=o%3Afeature&base=main&state=open")


def test_list_proposals_maps_merged_and_closed() -> None:
    closed = [
        {**_PULL, "number": 1, "state": "closed", "merged_at": "2026-01-01T00:00:00Z"},
        {**_PULL, "number": 2, "state": "closed", "merged_at": None},
    ]
    session = FakeSession().on("GET", "/repos/o/r/pulls", FakeResponse(200, closed))
    adapter = _adapter(session)
    assert [
        p.number for p in adapter.list_proposals(repo_id="o/r", state="merged")
    ] == [1]
    assert [
        p.number for p in adapter.list_proposals(repo_id="o/r", state="closed")
    ] == [2]
    assert "state=closed" in session.calls[0]["url"]
    states = {
        p.number: p.state for p in adapter.list_proposals(repo_id="o/r", state="all")
    }
    assert states == {1: PROPOSAL_MERGED, 2: PROPOSAL_CLOSED}


def test_get_proposal_reads_again_while_mergeable_is_null() -> None:
    pauses: list[float] = []
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/r/pulls/7",
        FakeResponse(200, {**_PULL, "mergeable": None}),
        FakeResponse(200, {**_PULL, "mergeable": None}),
        FakeResponse(200, _PULL),
    )
    session.on("GET", "/repos/o/r/pulls/7/reviews", FakeResponse(200, []))
    proposal = _adapter(session, sleep=pauses.append).get_proposal(
        repo_id="o/r", number=7
    )
    assert proposal.mergeable is True
    assert pauses == [1.0, 1.0]


def test_get_proposal_still_null_after_3_reads_is_not_mergeable() -> None:
    pauses: list[float] = []
    session = FakeSession()
    session.on(
        "GET", "/repos/o/r/pulls/7", FakeResponse(200, {**_PULL, "mergeable": None})
    )
    session.on("GET", "/repos/o/r/pulls/7/reviews", FakeResponse(200, []))
    proposal = _adapter(session, sleep=pauses.append).get_proposal(
        repo_id="o/r", number=7
    )
    assert proposal.mergeable is False
    assert pauses == [1.0, 1.0, 1.0]
    assert session.count("GET", "/repos/o/r/pulls/7") == 4


def test_get_proposal_counts_users_whose_latest_review_approves() -> None:
    reviews = [
        {"id": 1, "state": "APPROVED", "user": {"login": "alice"}},
        {"id": 2, "state": "CHANGES_REQUESTED", "user": {"login": "bob"}},
        {"id": 3, "state": "APPROVED", "user": {"login": "bob"}},
        {"id": 4, "state": "COMMENTED", "user": {"login": "bob"}},
        {"id": 5, "state": "APPROVED", "user": {"login": "carol"}},
        {"id": 6, "state": "DISMISSED", "user": {"login": "carol"}},
    ]
    session = FakeSession()
    session.on("GET", "/repos/o/r/pulls/7", FakeResponse(200, _PULL))
    session.on("GET", "/repos/o/r/pulls/7/reviews", FakeResponse(200, reviews))
    assert _adapter(session).get_proposal(repo_id="o/r", number=7).approvals == 2


def test_get_proposal_that_is_not_there_raises_proposal_not_found() -> None:
    with pytest.raises(ProposalNotFoundError):
        _adapter(FakeSession()).get_proposal(repo_id="o/r", number=999_999)


def test_get_proposal_diff_and_commits_read_every_page() -> None:
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/r/pulls/7/files",
        FakeResponse(200, [{"filename": "a", "status": "added"}],
                     {"Link": f'<{API}/repos/o/r/pulls/7/files?page=2>; rel="next"'}),
        FakeResponse(200, [{"filename": "b", "status": "added"}]),
    )  # fmt: skip
    session.on(
        "GET",
        "/repos/o/r/pulls/7/commits",
        FakeResponse(200, [{"sha": BASE, "commit": {}}, {"sha": HEAD, "commit": {}}]),
    )
    adapter = _adapter(session)
    assert [
        f.path for f in adapter.get_proposal_diff(repo_id="o/r", number=7).files
    ] == ["a", "b"]
    assert [c.sha for c in adapter.list_proposal_commits(repo_id="o/r", number=7)] == [
        BASE,
        HEAD,
    ]


def test_list_comments_merges_issue_and_line_comments_in_time_order() -> None:
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/r/issues/7/comments",
        FakeResponse(200, [
            {"id": 1, "body": "first", "user": {"login": "a"}, "created_at": "2026-01-01T00:00:01Z"},
            {"id": 3, "body": "third", "user": {"login": "a"}, "created_at": "2026-01-01T00:00:03Z"},
        ]),
    )  # fmt: skip
    session.on(
        "GET",
        "/repos/o/r/pulls/7/comments",
        FakeResponse(200, [
            {"id": 2, "body": "on line", "path": "f/a.md", "line": 1, "user": {"login": "b"},
             "created_at": "2026-01-01T00:00:02Z"},
            {"id": 4, "body": "outdated", "path": "f/a.md", "line": None, "original_line": 4,
             "user": {"login": "b"}, "created_at": "2026-01-01T00:00:04Z"},
        ]),
    )  # fmt: skip
    comments = _adapter(session).list_comments(repo_id="o/r", number=7)
    assert [(c.body, c.path, c.line) for c in comments] == [
        ("first", None, None),
        ("on line", "f/a.md", 1),
        ("third", None, None),
        ("outdated", "f/a.md", 4),
    ]


def test_add_comment_without_a_path_is_an_issue_comment() -> None:
    session = FakeSession().on(
        "POST",
        "/repos/o/r/issues/7/comments",
        FakeResponse(201, {"id": 1, "body": "hi", "user": {"login": "bot"}}),
    )
    comment = _adapter(session).add_comment(repo_id="o/r", number=7, body="hi")
    assert (comment.body, comment.path, comment.line) == ("hi", None, None)
    assert session.calls[0]["json"] == {"body": "hi"}


def test_add_comment_on_a_line_names_the_head_commit_and_the_right_side() -> None:
    session = FakeSession()
    session.on("GET", "/repos/o/r/pulls/7", FakeResponse(200, _PULL))
    session.on(
        "POST",
        "/repos/o/r/pulls/7/comments",
        FakeResponse(
            201,
            {"id": 2, "body": "x", "path": "a.md", "line": 1, "user": {"login": "bot"}},
        ),
    )
    comment = _adapter(session).add_comment(
        repo_id="o/r", number=7, body="x", path="a.md", line=1
    )
    assert (comment.path, comment.line) == ("a.md", 1)
    assert session.find("POST", "/repos/o/r/pulls/7/comments")["json"] == {
        "body": "x",
        "commit_id": HEAD,
        "path": "a.md",
        "line": 1,
        "side": "RIGHT",
    }


def test_list_reviews_maps_states_and_drops_dismissed() -> None:
    session = FakeSession().on(
        "GET",
        "/repos/o/r/pulls/7/reviews",
        FakeResponse(200, [
            {"id": 1, "state": "APPROVED", "user": {"login": "a"}},
            {"id": 2, "state": "CHANGES_REQUESTED", "user": {"login": "b"}},
            {"id": 3, "state": "COMMENTED", "user": {"login": "c"}},
            {"id": 4, "state": "DISMISSED", "user": {"login": "d"}},
        ]),
    )  # fmt: skip
    reviews = _adapter(session).list_reviews(repo_id="o/r", number=7)
    assert [(r.id, r.state) for r in reviews] == [
        ("1", REVIEW_APPROVED),
        ("2", REVIEW_CHANGES_REQUESTED),
        ("3", REVIEW_COMMENT),
    ]


@pytest.mark.parametrize(
    ("event", "verb"),
    [
        ("approve", "APPROVE"),
        ("request_changes", "REQUEST_CHANGES"),
        ("comment", "COMMENT"),
    ],
)
def test_submit_review_maps_the_event(event, verb) -> None:
    session = FakeSession().on(
        "POST",
        "/repos/o/r/pulls/7/reviews",
        FakeResponse(
            200, {"id": 9, "state": "COMMENTED", "body": "b", "user": {"login": "bot"}}
        ),
    )
    review = _adapter(session).submit_review(
        repo_id="o/r", number=7, event=event, body="b"
    )
    assert session.calls[0]["json"] == {"event": verb, "body": "b"}
    assert review.id == "9"


def test_a_bot_approving_its_own_pull_request_is_access_denied() -> None:
    session = FakeSession().on(
        "POST",
        "/repos/o/r/pulls/7/reviews",
        FakeResponse(422, {"message": "Unprocessable Entity",
                           "errors": ["Can not approve your own pull request"]}),
    )  # fmt: skip
    with pytest.raises(
        AccessDeniedError, match="Can not approve your own pull request"
    ):
        _adapter(session).submit_review(repo_id="o/r", number=7, event="approve")


def test_submit_review_refuses_an_unknown_event() -> None:
    with pytest.raises(ValidationError):
        _adapter(FakeSession()).submit_review(repo_id="o/r", number=7, event="lgtm")


def test_list_checks_reads_check_runs_and_commit_statuses() -> None:
    session = FakeSession()
    session.on("GET", "/repos/o/r/pulls/7", FakeResponse(200, _PULL))
    session.on(
        "GET",
        f"/repos/o/r/commits/{HEAD}/check-runs",
        FakeResponse(200, {"check_runs": [
            {"name": "build", "status": "in_progress", "conclusion": None},
            {"name": "test", "status": "completed", "conclusion": "success"},
            {"name": "lint", "status": "completed", "conclusion": "neutral"},
            {"name": "docs", "status": "completed", "conclusion": "skipped"},
            {"name": "e2e", "status": "completed", "conclusion": "timed_out"},
        ]}),
    )  # fmt: skip
    session.on(
        "GET",
        f"/repos/o/r/commits/{HEAD}/status",
        FakeResponse(200, {"statuses": [
            {"context": "ci/a", "state": "success"},
            {"context": "ci/b", "state": "pending"},
            {"context": "ci/c", "state": "error"},
            {"context": "ci/d", "state": "failure"},
        ]}),
    )  # fmt: skip
    checks = _adapter(session).list_checks(repo_id="o/r", number=7)
    assert [(c.name, c.status, c.conclusion) for c in checks] == [
        ("build", CHECK_PENDING, "in_progress"),
        ("test", CHECK_SUCCESS, "success"),
        ("lint", CHECK_SUCCESS, "neutral"),
        ("docs", CHECK_SUCCESS, "skipped"),
        ("e2e", CHECK_FAILURE, "timed_out"),
        ("ci/a", CHECK_SUCCESS, "success"),
        ("ci/b", CHECK_PENDING, "pending"),
        ("ci/c", CHECK_FAILURE, "error"),
        ("ci/d", CHECK_FAILURE, "failure"),
    ]


def test_list_workflow_runs_maps_github_actions_runs() -> None:
    session = FakeSession().on(
        "GET",
        "/repos/o/r/actions/runs",
        FakeResponse(200, {"workflow_runs": [
            {"id": 5, "name": "CI", "path": ".github/workflows/ci.yml", "display_title": "Fix",
             "run_number": 12, "event": "push", "status": "completed", "conclusion": "failure",
             "head_branch": "main", "head_sha": HEAD, "html_url": "https://ghe.example.com/run/5"},
            {"id": 6, "name": "CI", "path": ".github/workflows/ci.yml", "status": "in_progress"},
        ]}),
    )  # fmt: skip
    runs = _adapter(session).list_workflow_runs(repo_id="o/r", limit=2)
    assert [(r.id, r.workflow_id, r.status) for r in runs] == [
        (5, "ci.yml", "failure"),
        (6, "ci.yml", "in_progress"),
    ]
    assert session.calls[0]["url"].endswith("/actions/runs?per_page=2")


_PROTECTION = "/repos/o/r/branches/main/protection"


def test_set_branch_protection_puts_reviews_and_checks() -> None:
    session = FakeSession().on(
        "PUT", "/repos/o/r/branches/main/protection", FakeResponse(200, {})
    )
    _adapter(session).set_branch_protection(
        repo_id="o/r", branch="main", required_approvals=1, required_checks=["ci/a"]
    )
    assert session.find("PUT", _PROTECTION)["json"] == {
        "required_status_checks": {"strict": False, "contexts": ["ci/a"]},
        "enforce_admins": None,
        "required_pull_request_reviews": {"required_approving_review_count": 1},
        "restrictions": None,
    }


def test_set_branch_protection_for_the_service_only_keeps_reviews_and_checks() -> None:
    old = {
        "url": f"{API}/repos/o/r/branches/main/protection",
        "required_status_checks": {
            "url": "u",
            "strict": True,
            "contexts": ["ci/a", "ci/b"],
            "checks": [
                {"context": "ci/a", "app_id": 1},
                {"context": "ci/b", "app_id": None},
            ],
        },
        "enforce_admins": {"url": "u", "enabled": False},
        "required_pull_request_reviews": {
            "url": "u",
            "dismiss_stale_reviews": True,
            "require_code_owner_reviews": False,
            "required_approving_review_count": 2,
            "dismissal_restrictions": {"users": [{"login": "ada"}], "teams": []},
        },
        "restrictions": {"users": [{"login": "mia"}], "teams": [{"slug": "web"}]},
        "required_linear_history": {"enabled": True},
        "lock_branch": {"enabled": True},
        "block_creations": {"enabled": True},
        "allow_fork_syncing": {"enabled": False},
        "allow_force_pushes": {"enabled": True},
        "allow_deletions": {"enabled": True},
    }
    session = (
        FakeSession()
        .on("GET", "/user", FakeResponse(200, {"login": "abi-bot"}))
        .on("GET", _PROTECTION, FakeResponse(200, old))
        .on("PUT", _PROTECTION, FakeResponse(200, {}))
    )
    _adapter(session).set_branch_protection(
        repo_id="o/r", branch="main", service_only=True
    )
    assert session.find("PUT", _PROTECTION)["json"] == {
        # Each check keeps the App that must give it.
        "required_status_checks": {
            "strict": True,
            "checks": [
                {"context": "ci/a", "app_id": 1},
                {"context": "ci/b", "app_id": -1},
            ],
        },
        "enforce_admins": True,
        "required_pull_request_reviews": {
            "dismiss_stale_reviews": True,
            "required_approving_review_count": 2,
            "dismissal_restrictions": {"users": ["ada"], "teams": [], "apps": []},
        },
        "restrictions": {"users": ["abi-bot"], "teams": [], "apps": []},
        "required_linear_history": True,
        "lock_branch": True,
        "block_creations": True,
        # No force push and no deletion: they are for each writer.
    }


def test_another_count_of_approvals_keeps_the_other_rules_of_the_reviews() -> None:
    old = {
        "required_pull_request_reviews": {
            "dismiss_stale_reviews": True,
            "require_code_owner_reviews": True,
            "required_approving_review_count": 1,
        }
    }
    session = (
        FakeSession()
        .on("GET", _PROTECTION, FakeResponse(200, old))
        .on("PUT", _PROTECTION, FakeResponse(200, {}))
    )
    _adapter(session).set_branch_protection(
        repo_id="o/r", branch="main", required_approvals=2
    )
    put = session.find("PUT", _PROTECTION)["json"]
    assert put["required_pull_request_reviews"] == {
        "dismiss_stale_reviews": True,
        "require_code_owner_reviews": True,
        "required_approving_review_count": 2,
    }


@pytest.mark.parametrize(
    ("asked", "kept"),
    [
        ({}, {"required_approving_review_count": 0}),
        ({"required_approvals": 0}, None),
    ],
)
def test_a_pull_request_with_no_approval_stays_required(asked, kept) -> None:
    old = {
        "required_pull_request_reviews": {
            "url": "u",
            "dismiss_stale_reviews": False,
            "required_approving_review_count": 0,
        },
        "allow_force_pushes": {"enabled": True},
    }
    session = (
        FakeSession()
        .on("GET", _PROTECTION, FakeResponse(200, old))
        .on("PUT", _PROTECTION, FakeResponse(200, {}))
    )
    _adapter(session).set_branch_protection(
        repo_id="o/r", branch="main", required_checks=["ci/a"], **asked
    )
    sent = session.find("PUT", _PROTECTION)["json"]
    assert sent["required_pull_request_reviews"] == kept
    assert sent["allow_force_pushes"] is True  # the call does not say


def test_set_branch_protection_keeps_who_may_push_when_it_does_not_say() -> None:
    old = {
        "enforce_admins": {"enabled": True},
        "restrictions": {"users": [], "teams": [], "apps": [{"slug": "abi-app"}]},
    }
    session = (
        FakeSession()
        .on("GET", _PROTECTION, FakeResponse(200, old))
        .on("PUT", _PROTECTION, FakeResponse(200, {}))
    )
    _adapter(session).set_branch_protection(
        repo_id="o/r", branch="main", required_approvals=1
    )
    sent = session.find("PUT", _PROTECTION)["json"]
    assert sent["enforce_admins"] is True
    assert sent["restrictions"] == {"users": [], "teams": [], "apps": ["abi-app"]}


def test_set_branch_protection_of_an_app_names_the_app(rsa_key) -> None:
    session = (
        FakeSession()
        .on("GET", "/app", FakeResponse(200, {"slug": "abi-app"}))
        .on("GET", "/repos/o/r/installation", FakeResponse(200, {"id": 1}))
        .on(
            "POST",
            "/app/installations/1/access_tokens",
            FakeResponse(
                201, {"token": "installation", "expires_at": "2099-01-01T00:00:00Z"}
            ),
        )
        .on("PUT", _PROTECTION, FakeResponse(200, {}))
    )
    _app(session, rsa_key[0]).set_branch_protection(
        repo_id="o/r", branch="main", service_only=True
    )
    sent = session.find("PUT", _PROTECTION)["json"]
    assert sent["restrictions"] == {"users": [], "teams": [], "apps": ["abi-app"]}
    assert sent["enforce_admins"] is True


def test_set_branch_protection_on_a_plan_without_it_is_access_denied() -> None:
    reason = (
        "Upgrade to GitHub Pro or make this repository public to enable this feature."
    )
    session = FakeSession().on(
        "PUT",
        "/repos/o/r/branches/main/protection",
        FakeResponse(403, {"message": reason}),
    )
    with pytest.raises(AccessDeniedError, match="Upgrade to GitHub Pro"):
        _adapter(session).set_branch_protection(
            repo_id="o/r", branch="main", required_approvals=0, required_checks=[]
        )


# -- merge -------------------------------------------------------------------


def _merge_session(*responses: FakeResponse, pull: dict | None = None) -> FakeSession:
    session = FakeSession()
    session.on("GET", "/repos/o/r/pulls/7", FakeResponse(200, pull or _PULL))
    session.on("PUT", "/repos/o/r/pulls/7/merge", *responses)
    return session


def test_merge_pinned_to_the_head_sends_its_sha() -> None:
    session = _merge_session(
        FakeResponse(200, {"sha": "m" * 40, "merged": True, "message": "ok"})
    )
    result = _adapter(session).merge(
        repo_id="o/r", number=7, method="squash", head_sha=HEAD
    )
    assert (result.merged, result.sha) == (True, "m" * 40)
    assert session.find("PUT", "/repos/o/r/pulls/7/merge")["json"] == {
        "merge_method": "squash",
        "sha": HEAD,
    }


def test_merge_without_a_head_sends_no_sha() -> None:
    session = _merge_session(FakeResponse(200, {"sha": "m" * 40, "merged": True}))
    _adapter(session).merge(repo_id="o/r", number=7)
    assert session.find("PUT", "/repos/o/r/pulls/7/merge")["json"] == {
        "merge_method": "merge"
    }


def test_merge_on_another_head_merges_nothing() -> None:
    session = _merge_session(FakeResponse(200, {}))
    with pytest.raises(ProposalHeadChangedError):
        _adapter(session).merge(repo_id="o/r", number=7, head_sha=BASE)
    assert session.count("PUT", "/repos/o/r/pulls/7/merge") == 0


def test_merge_409_head_branch_was_modified_is_head_changed() -> None:
    session = _merge_session(
        FakeResponse(
            409,
            {"message": "Head branch was modified. Review and try the merge again."},
        )
    )
    with pytest.raises(ProposalHeadChangedError, match="Head branch was modified"):
        _adapter(session).merge(repo_id="o/r", number=7, head_sha=HEAD)


def test_merge_405_of_a_conflicting_pull_request_is_a_merge_conflict() -> None:
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/r/pulls/7",
        FakeResponse(200, _PULL),
        FakeResponse(200, {**_PULL, "mergeable": False}),
    )
    session.on(
        "PUT",
        "/repos/o/r/pulls/7/merge",
        FakeResponse(405, {"message": "Pull Request is not mergeable"}),
    )
    with pytest.raises(MergeConflictError):
        _adapter(session).merge(repo_id="o/r", number=7)


def test_merge_405_otherwise_is_blocked_with_githubs_reason() -> None:
    reason = "At least 1 approving review is required by reviewers with write access."
    session = _merge_session(FakeResponse(405, {"message": reason}))
    with pytest.raises(MergeBlockedError, match="approving review is required"):
        _adapter(session).merge(repo_id="o/r", number=7)


# GitHub's 405 answers to a merge pinned to a head just after a push to the
# branch, while the pull request still shows the head from before the push.
_PUSH_405S = [
    "Base branch was modified. Review and try the merge again.",
    "Pull Request is not mergeable",
]
MOVED = "c" * 40


@pytest.mark.parametrize("reason", _PUSH_405S)
def test_merge_405_after_a_push_is_head_changed_once_the_head_moves(reason) -> None:
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/r/pulls/7",
        # The read before the merge, and the read after the first 405: GitHub
        # still shows the head that was read. Then the push's head.
        FakeResponse(200, _PULL),
        FakeResponse(200, {**_PULL, "mergeable": None}),
        FakeResponse(
            200, {**_PULL, "mergeable": None, "head": {"ref": "feature", "sha": MOVED}}
        ),
    )
    session.on(
        "PUT", "/repos/o/r/pulls/7/merge", FakeResponse(405, {"message": reason})
    )
    waits: list[float] = []
    with pytest.raises(ProposalHeadChangedError, match=f"the head is not {HEAD}"):
        _adapter(session, sleep=waits.append).merge(
            repo_id="o/r", number=7, head_sha=HEAD
        )
    assert waits == [MERGE_RETRY_WAITS[0]]
    assert session.count("PUT", "/repos/o/r/pulls/7/merge") == 2
    assert all(
        call["json"] == {"merge_method": "merge", "sha": HEAD}
        for call in session.calls
        if call["method"] == "PUT"
    )


@pytest.mark.parametrize("reason", _PUSH_405S)
def test_merge_405_after_a_push_then_409_is_head_changed(reason) -> None:
    session = _merge_session(
        FakeResponse(405, {"message": reason}),
        FakeResponse(
            409,
            {"message": "Head branch was modified. Review and try the merge again."},
        ),
    )
    with pytest.raises(ProposalHeadChangedError, match="Head branch was modified"):
        _adapter(session).merge(repo_id="o/r", number=7, head_sha=HEAD)
    assert session.count("PUT", "/repos/o/r/pulls/7/merge") == 2


@pytest.mark.parametrize("reason", _PUSH_405S)
def test_merge_405_after_a_push_of_a_conflict_is_a_merge_conflict(reason) -> None:
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/r/pulls/7",
        FakeResponse(200, _PULL),
        FakeResponse(200, {**_PULL, "mergeable": None}),
        FakeResponse(200, {**_PULL, "mergeable": False}),
    )
    session.on(
        "PUT", "/repos/o/r/pulls/7/merge", FakeResponse(405, {"message": reason})
    )
    with pytest.raises(MergeConflictError, match=reason.split(".")[0]):
        _adapter(session).merge(repo_id="o/r", number=7, head_sha=HEAD)
    assert session.count("PUT", "/repos/o/r/pulls/7/merge") == 2


@pytest.mark.parametrize("reason", _PUSH_405S)
@pytest.mark.parametrize("head_sha", [HEAD, None])
def test_merge_after_a_transient_405_merges_on_the_same_head(reason, head_sha) -> None:
    session = _merge_session(
        FakeResponse(405, {"message": reason}),
        FakeResponse(405, {"message": reason}),
        FakeResponse(200, {"sha": "m" * 40, "merged": True}),
        pull={**_PULL, "mergeable": None},
    )
    waits: list[float] = []
    result = _adapter(session, sleep=waits.append).merge(
        repo_id="o/r", number=7, head_sha=head_sha
    )
    assert (result.merged, result.sha) == (True, "m" * 40)
    assert waits == list(MERGE_RETRY_WAITS[:2])
    puts = [call["json"] for call in session.calls if call["method"] == "PUT"]
    pinned = {"sha": head_sha} if head_sha else {}
    assert puts == [{"merge_method": "merge", **pinned}] * 3


@pytest.mark.parametrize("reason", _PUSH_405S)
def test_merge_405_after_every_wait_is_blocked_with_githubs_reason(reason) -> None:
    session = _merge_session(FakeResponse(405, {"message": reason}))
    waits: list[float] = []
    with pytest.raises(MergeBlockedError, match=reason.split(".")[0]) as refused:
        _adapter(session, sleep=waits.append).merge(
            repo_id="o/r", number=7, head_sha=HEAD
        )
    assert refused.value.status == 405
    assert waits == list(MERGE_RETRY_WAITS)
    assert (
        session.count("PUT", "/repos/o/r/pulls/7/merge") == len(MERGE_RETRY_WAITS) + 1
    )


def test_merge_405_of_a_branch_rule_is_blocked_with_no_wait() -> None:
    reason = (
        "Repository rule violations found\n\nChanges must be made through a merge queue"
    )
    session = _merge_session(FakeResponse(405, {"message": reason}))
    waits: list[float] = []
    with pytest.raises(MergeBlockedError, match="merge queue"):
        _adapter(session, sleep=waits.append).merge(
            repo_id="o/r", number=7, head_sha=HEAD
        )
    assert waits == []
    assert session.count("PUT", "/repos/o/r/pulls/7/merge") == 1


def test_merge_405_of_a_pull_request_closed_meanwhile_is_blocked() -> None:
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/r/pulls/7",
        FakeResponse(200, _PULL),
        FakeResponse(200, {**_PULL, "state": "closed"}),
    )
    session.on(
        "PUT",
        "/repos/o/r/pulls/7/merge",
        FakeResponse(405, {"message": "Pull Request is not mergeable"}),
    )
    with pytest.raises(MergeBlockedError, match="is closed"):
        _adapter(session).merge(repo_id="o/r", number=7, head_sha=HEAD)
    assert session.count("PUT", "/repos/o/r/pulls/7/merge") == 1


@pytest.mark.parametrize("merged_at", [None, "2026-01-01T00:00:00Z"])
def test_merge_of_a_proposal_that_is_not_open_is_blocked(merged_at) -> None:
    session = _merge_session(pull={**_PULL, "state": "closed", "merged_at": merged_at})
    with pytest.raises(MergeBlockedError):
        _adapter(session).merge(repo_id="o/r", number=7)
    assert session.count("PUT", "/repos/o/r/pulls/7/merge") == 0


def test_merge_refuses_an_unknown_method() -> None:
    with pytest.raises(ValidationError):
        _adapter(FakeSession()).merge(repo_id="o/r", number=7, method="fast-forward")


# -- update_proposal: PATCH /repos/{owner}/{repo}/pulls/{number} --------------


def _update_session(
    *patched: FakeResponse, pull: dict | None = None, branch: FakeResponse | None = None
) -> FakeSession:
    session = FakeSession()
    session.on("GET", "/repos/o/r/pulls/7", FakeResponse(200, pull or _PULL))
    session.on("GET", "/repos/o/r/pulls/7/reviews", FakeResponse(200, []))
    session.on(
        "GET",
        "/repos/o/r/branches/.+",
        branch or FakeResponse(200, {"name": "next", "commit": {"sha": BASE}}),
    )
    session.on("PATCH", "/repos/o/r/pulls/7", *patched)
    return session


def _patches(session: FakeSession) -> list[dict]:
    return [c["json"] for c in session.calls if c["method"] == "PATCH"]


def test_update_proposal_retargets_an_open_pull_request_in_one_patch() -> None:
    session = _update_session(FakeResponse(200, {**_PULL, "base": {"ref": "next"}}))
    proposal = _adapter(session).update_proposal(
        repo_id="o/r", number=7, target_branch="next", title="T", body=""
    )
    assert (proposal.state, proposal.target_branch) == (PROPOSAL_OPEN, "next")
    assert _patches(session) == [{"title": "T", "body": "", "base": "next"}]
    routes = [f"{c['method']} {c['url'][len(API) :]}" for c in session.calls]
    assert routes.index("GET /repos/o/r/branches/next") < routes.index(
        "PATCH /repos/o/r/pulls/7"
    )


def test_update_proposal_closes_with_the_fields_set() -> None:
    session = _update_session(FakeResponse(200, {**_PULL, "state": "closed"}))
    proposal = _adapter(session).update_proposal(
        repo_id="o/r", number=7, state="closed", title="T"
    )
    assert proposal.state == PROPOSAL_CLOSED
    assert _patches(session) == [{"state": "closed", "title": "T"}]


def test_a_reopen_with_a_new_target_reopens_then_retargets() -> None:
    # GitHub refuses the base of a closed pull request: reopen first.
    session = _update_session(
        FakeResponse(200, _PULL),
        FakeResponse(200, {**_PULL, "base": {"ref": "next"}}),
        pull={**_PULL, "state": "closed"},
    )
    proposal = _adapter(session).update_proposal(
        repo_id="o/r", number=7, state="open", target_branch="next"
    )
    assert (proposal.state, proposal.target_branch) == (PROPOSAL_OPEN, "next")
    assert _patches(session) == [{"state": "open"}, {"base": "next"}]


@pytest.mark.parametrize(
    ("change", "current", "error"),
    [
        ({"state": "closed", "target_branch": "next"}, {}, ValidationError),
        ({"target_branch": "next"}, {"state": "closed"}, ValidationError),
        ({"target_branch": "feature"}, {}, ValidationError),
        ({"state": "open"}, {"state": "closed", "merged": True}, ProposalMergedError),
        (
            {"title": "x"},
            {"state": "closed", "merged_at": "2026-01-01T00:00:00Z"},
            ProposalMergedError,
        ),
    ],
    ids=["close-and-retarget", "retarget-closed", "own-source", "merged", "merged-at"],
)
def test_update_proposal_refusals_send_nothing(change, current, error) -> None:
    session = _update_session(FakeResponse(200, _PULL), pull={**_PULL, **current})
    with pytest.raises(error):
        _adapter(session).update_proposal(repo_id="o/r", number=7, **change)
    assert session.count("PATCH", "/repos/o/r/pulls/7") == 0


def test_a_missing_target_branch_is_refused_before_the_patch() -> None:
    session = _update_session(
        FakeResponse(200, _PULL),
        branch=FakeResponse(404, {"message": "Branch not found"}),
    )
    with pytest.raises(ValidationError):
        _adapter(session).update_proposal(repo_id="o/r", number=7, target_branch="gone")
    assert session.count("PATCH", "/repos/o/r/pulls/7") == 0


def test_update_proposal_422_is_a_validation_error() -> None:
    session = _update_session(
        FakeResponse(
            422, {"message": "Validation Failed", "errors": [{"field": "base"}]}
        )
    )
    with pytest.raises(ValidationError):
        _adapter(session).update_proposal(repo_id="o/r", number=7, target_branch="next")


def test_update_of_a_missing_pull_request_is_not_found() -> None:
    with pytest.raises(ProposalNotFoundError):
        _adapter(FakeSession()).update_proposal(repo_id="o/r", number=7, state="closed")


# -- repository tokens -------------------------------------------------------


def test_mint_repo_token_limits_an_installation_token_to_the_repository(
    rsa_key,
) -> None:
    pem, _ = rsa_key
    session = FakeSession()
    session.on("GET", "/repos/o/r/installation", FakeResponse(200, {"id": 77}))
    session.on(
        "POST",
        "/app/installations/77/access_tokens",
        FakeResponse(201, {"token": REPO_TOKEN, "expires_at": "2027-01-15T09:00:00Z"}),
    )
    token = _app(session, pem).mint_repo_token(
        repo_id="o/r", permission="read", ttl_seconds=86_400
    )
    assert token.token == REPO_TOKEN
    assert token.username == "x-access-token"
    assert token.expires_at == "2027-01-15T09:00:00+00:00"
    assert token.permission == "read"
    assert REPO_TOKEN not in repr(token)
    assert session.find("POST", "/app/installations/77/access_tokens")["json"] == {
        "repositories": ["r"],
        "permissions": {"contents": "read", "metadata": "read"},
    }


def test_revoke_repo_token_deletes_it_with_that_token(rsa_key) -> None:
    pem, _ = rsa_key
    session = FakeSession()
    session.on(
        "GET",
        "/installation/repositories",
        FakeResponse(200, {"repositories": [{"full_name": "o/r"}]}),
    )
    session.on("DELETE", "/installation/token", FakeResponse(204))
    _app(session, pem, installation_id="1").revoke_repo_token(
        repo_id="O/R", token=REPO_TOKEN
    )
    deleted = session.find("DELETE", "/installation/token")
    assert deleted["headers"]["Authorization"] == f"Bearer {REPO_TOKEN}"
    assert all(c["url"].startswith(API) for c in session.calls)


def test_revoke_repo_token_of_a_token_revoked_already_is_no_error(rsa_key) -> None:
    pem, _ = rsa_key
    session = FakeSession().on(
        "GET",
        "/installation/repositories",
        FakeResponse(401, {"message": "Bad credentials"}),
    )
    _app(session, pem, installation_id="1").revoke_repo_token(
        repo_id="o/r", token=REPO_TOKEN
    )
    assert session.count("DELETE", "/installation/token") == 0

    racing = FakeSession()
    racing.on(
        "GET",
        "/installation/repositories",
        FakeResponse(200, {"repositories": [{"full_name": "o/r"}]}),
    )
    racing.on(
        "DELETE",
        "/installation/token",
        FakeResponse(401, {"message": "Bad credentials"}),
    )
    _app(racing, pem, installation_id="1").revoke_repo_token(
        repo_id="o/r", token=REPO_TOKEN
    )


def test_revoke_repo_token_of_another_repository_revokes_nothing(rsa_key) -> None:
    pem, _ = rsa_key
    session = FakeSession().on(
        "GET",
        "/installation/repositories",
        FakeResponse(200, {"repositories": [{"full_name": "o/other"}]}),
    )
    _app(session, pem, installation_id="1").revoke_repo_token(
        repo_id="o/r", token=REPO_TOKEN
    )
    assert session.count("DELETE", "/installation/token") == 0


def test_repo_tokens_with_auth_token_are_not_implemented() -> None:
    session = FakeSession()
    adapter = _adapter(session)
    with pytest.raises(NotImplementedError, match="secret grant"):
        adapter.mint_repo_token(repo_id="o/r")
    with pytest.raises(NotImplementedError, match="auth 'app'"):
        adapter.revoke_repo_token(repo_id="o/r", token=REPO_TOKEN)
    assert session.calls == []


# -- collaborators -----------------------------------------------------------


class FakeCollaborators(FakeSession):
    """GitHub's collaborators of ``o/r``."""

    def __init__(self) -> None:
        super().__init__()
        self.held: dict[str, str] = {}

    def request(self, method, url, headers=None, json=None, **kwargs):
        route = url.removeprefix(API).split("?", 1)[0]
        if route == "/repos/o/r/collaborators":
            return FakeResponse(
                200,
                [
                    {
                        "login": name,
                        "permissions": {"pull": True, access: True},
                    }
                    for name, access in self.held.items()
                ],
            )
        if route == "/repos/o/r/invitations":
            return FakeResponse(200, [])
        if route == "/repos/o/r":
            return FakeResponse(200, {})
        if route.endswith("/collaborators/nobody"):
            return FakeResponse(404, {"message": "Not Found"})
        found = re.fullmatch(r"/repos/o/r/collaborators/(\w+)", route)
        if not found:
            return FakeResponse(404, {"message": "Not Found"})
        if method == "PUT":
            self.held[found[1]] = (json or {})["permission"]
        else:
            self.held.pop(found[1], None)
        return FakeResponse(204)


class TestGitHubCollaborators(CollaboratorContract):
    @pytest.fixture
    def shared(self):
        return _adapter(FakeCollaborators()), "o/r", "alice"


def test_the_collaborators_of_teams_are_listed_with_the_highest_access() -> None:
    session = FakeSession()
    session.on(
        "GET",
        "/repos/o/r/collaborators",
        FakeResponse(
            200,
            [
                {"login": "a", "permissions": {"admin": True, "push": True}},
                {"login": "m", "permissions": {"maintain": True, "pull": True}},
                {"login": "t", "permissions": {"triage": True, "pull": True}},
            ],
        ),
    )
    found = _adapter(session).list_collaborators(repo_id="o/r")
    assert [(c.username, c.permission) for c in found] == [
        ("a", "admin"),
        ("m", "write"),
        ("t", "read"),
    ]
    assert "affiliation=all" in session.calls[0]["url"]


def test_a_removal_takes_an_open_invitation_back_too() -> None:
    session = FakeSession()
    session.on("DELETE", "/repos/o/r/collaborators/alice")
    session.on(
        "GET",
        "/repos/o/r/invitations",
        FakeResponse(
            200,
            [
                {"id": 1, "invitee": {"login": "Alice"}},
                {"id": 2, "invitee": {"login": "bob"}},
            ],
        ),
    )
    session.on("DELETE", r"/repos/o/r/invitations/\d+")
    _adapter(session).remove_collaborator(repo_id="o/r", username="alice")
    assert session.count("DELETE", "/repos/o/r/invitations/1") == 1
    assert session.count("DELETE", "/repos/o/r/invitations/2") == 0


# -- users: not managed ------------------------------------------------------


def test_user_methods_are_not_implemented_and_call_nothing() -> None:
    session = FakeSession()
    adapter = _adapter(session)
    calls = [
        lambda: adapter.ensure_user(
            external_id="p", email="e@example.com", username="u"
        ),
        lambda: adapter.find_user(external_id="p"),
        lambda: adapter.mint_git_token(user_id="u"),
        lambda: adapter.mint_revocable_git_token(user_id="u"),
        lambda: adapter.revoke_git_token(user_id="u", name="n"),
        lambda: adapter.list_git_tokens(user_id="u"),
        lambda: adapter.list_forge_users(),
    ]
    for call in calls:
        with pytest.raises(NotImplementedError, match="one bot"):
            call()
    assert session.calls == []


def test_every_request_of_a_session_goes_to_the_api_origin(rsa_key) -> None:
    """One adapter, many methods: no call leaves the origin of api_url."""
    pem, _ = rsa_key
    session = FakeSession()
    session.on("POST", "/app/installations/1/access_tokens", _minted())
    session.on("GET", "/repos/o/r/pulls/7", FakeResponse(200, _PULL))
    session.on("GET", r"/repos/o/r/pulls/7/\w+", FakeResponse(200, []))
    session.on("GET", r"/repos/o/r/issues/7/comments", FakeResponse(200, []))
    session.on("GET", rf"/repos/o/r/commits/{HEAD}/.+", FakeResponse(200, {}))
    adapter = _app(session, pem, installation_id="1")
    adapter.get_proposal(repo_id="o/r", number=7)
    adapter.list_comments(repo_id="o/r", number=7)
    adapter.list_checks(repo_id="o/r", number=7)
    adapter.get_proposal_diff(repo_id="o/r", number=7)
    assert session.calls
    assert all(c["url"].startswith(f"{API}/") for c in session.calls)


def test_an_owner_without_the_app_is_access_denied(rsa_key) -> None:
    pem, _ = rsa_key
    with pytest.raises(AccessDeniedError, match="not installed for acme"):
        _app(FakeSession(), pem, organization="acme").list_repos()
