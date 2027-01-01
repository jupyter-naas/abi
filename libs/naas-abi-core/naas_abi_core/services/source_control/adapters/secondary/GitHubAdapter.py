"""GitHub (github.com and GitHub Enterprise Server) over its REST API.

The adapter acts as one bot: a GitHub App (``auth: app``, its installation
tokens) or one token (``auth: token``). ABI does not manage GitHub accounts, so
``ensure_user``, ``find_user`` and the git tokens of forge users raise
``NotImplementedError``; ABI IAM decides who may act.

A token goes only to the origin of ``api_url``: the adapter follows no redirect
to another origin and no ``Link`` page on another origin. No token is in a log,
an error, an exception text or a repr.
"""

from __future__ import annotations

import base64
import posixpath
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

from naas_abi_core import logger
from naas_abi_core.services.source_control.SourceControlPorts import (
    CHECK_FAILURE,
    CHECK_PENDING,
    CHECK_SUCCESS,
    PROPOSAL_CLOSED,
    PROPOSAL_MERGED,
    PROPOSAL_OPEN,
    REPO_TOKEN_READ,
    REPO_TOKEN_WRITE,
    REVIEW_APPROVED,
    REVIEW_CHANGES_REQUESTED,
    REVIEW_COMMENT,
    REVIEW_PENDING,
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
    ProposalNotFoundError,
    Repo,
    RepoExistsError,
    RepoNotFoundError,
    RepoToken,
    Review,
    SourceControlError,
    ValidationError,
    WorkflowRun,
    check_target,
    proposal_update_steps,
)

DEFAULT_API_URL = "https://api.github.com"
API_VERSION = "2022-11-28"
USER_AGENT = "naas-abi-source-control"
AUTH_APP = "app"
AUTH_TOKEN = "token"

# The git user name that goes with an installation token over HTTPS.
INSTALLATION_TOKEN_USERNAME = "x-access-token"

PAGE_SIZE = 100
MAX_LIST_ITEMS = 1000
# The collaborators of a repository are never cut short: a limit no repository has.
MAX_COLLABORATORS = 1_000_000
# The Contents API gives the content of a file up to 1 MB; past that, the
# Git blobs API does.
CONTENTS_MAX_BYTES = 1024 * 1024
# An installation token is kept until this many seconds before its end.
TOKEN_REFRESH_MARGIN_SECONDS = 300
# The App's JWT: issued 60 seconds back (clock drift), valid 9 minutes after
# now (GitHub refuses more than 10).
JWT_BACKDATE_SECONDS = 60
JWT_LIFE_SECONDS = 540
# The most files GitHub's compare lists: a longer list is cut, with no flag.
COMPARE_MAX_FILES = 300
# How often get_proposal reads again while GitHub computes ``mergeable``.
MERGEABLE_READS = 3
MERGEABLE_PAUSE_SECONDS = 1.0
_NO_USERS = (
    "The GitHub adapter has one login (the app or the token) and no user accounts: "
    "it cannot act as a user"
)
# Just after a push, GitHub can answer a merge with 405 "Base branch was
# modified. Review and try the merge again." or "Pull Request is not
# mergeable" while it still shows the head from before the push: nothing
# merged. After each such 405, ``merge`` reads the pull request (another
# head: ``ProposalHeadChangedError``; ``mergeable`` false:
# ``MergeConflictError``), waits the next of these (seconds) and sends the
# same merge again, still pinned. Any other 405 (a branch rule) has no wait.
MERGE_RETRY_WAITS = (0.5, 1.0, 2.0, 4.0)
_MERGE_RETRY_REASONS = ("base branch was modified", "pull request is not mergeable")
# How often upsert_files starts again when the branch moved under it.
TREE_WRITE_ATTEMPTS = 3
MAX_REDIRECTS = 3
MAX_MESSAGE_CHARS = 300
# A line of a secret this long or longer is masked on its own (a PEM key's
# lines); shorter lines are too common to mean the secret.
MIN_MASKED_LINE = 16
_PEM_ARMOR = re.compile(r"-----(BEGIN|END) [A-Z ]+-----")

_REVIEW_STATES = {
    "APPROVED": REVIEW_APPROVED,
    "CHANGES_REQUESTED": REVIEW_CHANGES_REQUESTED,
    "COMMENTED": REVIEW_COMMENT,
    "PENDING": REVIEW_PENDING,
}
_REVIEW_EVENTS = {
    REVIEW_APPROVED: "APPROVE",
    "approve": "APPROVE",
    REVIEW_CHANGES_REQUESTED: "REQUEST_CHANGES",
    "request_changes": "REQUEST_CHANGES",
    REVIEW_COMMENT: "COMMENT",
}


def _highest(permissions: dict) -> str:
    """GitHub's flags of a collaborator, as the port's access level."""
    if permissions.get("admin"):
        return "admin"
    if permissions.get("maintain") or permissions.get("push"):
        return "write"
    return "read"


_PERMISSIONS = {
    "read": "pull",
    "write": "push",
    "admin": "admin",
    "pull": "pull",
    "triage": "triage",
    "push": "push",
    "maintain": "maintain",
}
_MERGE_METHODS = {"merge", "squash", "rebase"}
_RUN_SUCCESS = {"success", "neutral", "skipped"}
_STATUS_FAILURE = {"failure", "error"}
_REDIRECTS = {301, 302, 303, 307, 308}
# The redirects that keep the method and the body: the only ones a write
# follows. A write is never sent again as a GET.
_REDIRECTS_OF_A_WRITE = {307, 308}


def _seg(value: object) -> str:
    """One URL path segment made from a request value: percent-encoded, and
    never a dot or empty segment."""
    text = str(value)
    if text in ("", ".", ".."):
        raise ValidationError(f"Invalid name: {text!r}")
    return quote(text, safe="")


def _segs(value: str) -> str:
    """A ``/``-separated name (a path, a branch) as encoded segments, its
    separators kept; the root is the empty string."""
    inner = value.strip("/")
    if not inner:
        return ""
    return "/".join(_seg(part) for part in inner.split("/"))


def _q(value: object) -> str:
    return quote(str(value), safe="")


def _secret_strings(value: str) -> list[str]:
    """The strings that count as ``value`` for masking: the value, and each of
    its long lines but for PEM armor, longest first."""
    if not value:
        return []
    lines = (line.strip() for line in value.split("\n"))
    kept = [
        line
        for line in lines
        if len(line) >= MIN_MASKED_LINE and not _PEM_ARMOR.fullmatch(line)
    ]
    return sorted(dict.fromkeys([value, *kept]), key=len, reverse=True)


def _iso_utc(value: str | None) -> str | None:
    """GitHub's ``...Z`` time as ISO 8601 with ``+00:00``."""
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return value
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat()


def _epoch(value: str | None) -> float:
    iso = _iso_utc(value)
    if not iso:
        return 0.0
    try:
        return datetime.fromisoformat(iso).timestamp()
    except ValueError:
        return 0.0


def _next_link(header: str) -> str | None:
    """The ``rel="next"`` URL of a ``Link`` header."""
    for part in header.split(","):
        match = re.match(r"\s*<([^>]*)>\s*;(.*)$", part)
        if match and re.search(r'rel="?next"?', match.group(2)):
            return match.group(1)
    return None


def api_url_problem(api_url: object) -> str | None:
    """Why ``api_url`` cannot be the API's URL, or None: an https URL (http
    only on a loopback host), with no credentials, query or fragment."""
    parts = urlsplit(str(api_url or "").strip())
    loopback = (parts.hostname or "") in ("localhost", "127.0.0.1", "::1")
    if not parts.hostname or not (
        parts.scheme == "https" or (parts.scheme == "http" and loopback)
    ):
        return (
            "api_url must be an https URL "
            "(https://api.github.com, or https://<host>/api/v3)"
        )
    if parts.username or parts.password or parts.query or parts.fragment:
        return "api_url has no credentials, no query and no fragment"
    return None


class _Response:
    """What the adapter keeps of an HTTP response."""

    def __init__(self, status: int, payload: Any, headers: dict[str, str]):
        self.status = status
        self.payload = payload
        self.headers = headers


# The other settings of a protection that its PUT takes, each on or off.
_FLAGS = (
    "required_linear_history",
    "required_conversation_resolution",
    "lock_branch",
    "block_creations",
    "allow_fork_syncing",
)
# Those that open the branch to who may write in the repository: never kept for
# the service only.
_OPENINGS = ("allow_force_pushes", "allow_deletions")


def _enabled(setting: Any) -> bool:
    return isinstance(setting, dict) and bool(setting.get("enabled"))


def _status_checks(checks: Any) -> dict | None:
    """The checks of a protection as its PUT takes them; None: none required."""
    if not isinstance(checks, dict):
        return None
    strict = bool(checks.get("strict"))
    if pinned := [c for c in checks.get("checks") or [] if isinstance(c, dict)]:
        # Each with the App that must give it (-1: any App may).
        return {
            "strict": strict,
            "checks": [
                {
                    "context": str(c.get("context")),
                    "app_id": -1 if c.get("app_id") is None else c["app_id"],
                }
                for c in pinned
            ],
        }
    names = [str(c) for c in checks.get("contexts") or []]
    # Strict with no check still asks for a branch that is up to date.
    return {"strict": strict, "contexts": names} if names or strict else None


def _names(found: Any, key: str) -> list[str]:
    return [str(f[key]) for f in found or [] if isinstance(f, dict) and f.get(key)]


def _restrictions(found: Any) -> dict[str, list[str]] | None:
    """Who may push to a branch, as a protection's PUT takes it; None: anyone."""
    if not isinstance(found, dict):
        return None
    return {
        "users": _names(found.get("users"), "login"),
        "teams": _names(found.get("teams"), "slug"),
        "apps": _names(found.get("apps"), "slug"),
    }


def _reviews(reviews: Any) -> dict | None:
    """The reviews of a protection as its PUT takes them; None: none required.
    What a GET gives beside them (URLs) is no field of the PUT. No approval
    required is still a pull request required."""
    if not isinstance(reviews, dict):
        return None
    count = int(reviews.get("required_approving_review_count") or 0)
    kept: dict[str, Any] = {"required_approving_review_count": count}
    kept |= {
        key: reviews[key]
        for key in (
            "dismiss_stale_reviews",
            "require_code_owner_reviews",
            "require_last_push_approval",
        )
        if reviews.get(key)
    }
    for key in ("dismissal_restrictions", "bypass_pull_request_allowances"):
        if (names := _restrictions(reviews.get(key))) is not None:
            kept[key] = names
    return kept


class GitHubAdapter(ISourceControlAdapter):
    """Secondary adapter for GitHub over its REST API (one bot).

    The ``session`` is injectable (anything with a ``requests``-style
    ``.request()``), so the adapter is unit-testable without a network.
    ``clock`` and ``sleep`` are injectable for the same reason. ``repo_id`` is
    the ``"owner/name"`` string.
    """

    def __init__(
        self,
        *,
        api_url: str = DEFAULT_API_URL,
        auth: str = AUTH_APP,
        app_id: str | int = "",
        private_key: str = "",
        installation_id: str | int = "",
        token: str = "",
        organization: str = "",
        timeout: int = 30,
        session: Any | None = None,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        problem = api_url_problem(api_url)
        if problem:
            raise ValueError(f"GitHubAdapter: {problem}")
        parts = urlsplit(str(api_url).strip())
        if auth == AUTH_APP:
            if not str(app_id).strip() or not private_key:
                raise ValueError(
                    "GitHubAdapter: auth 'app' needs app_id and private_key"
                )
        elif auth == AUTH_TOKEN:
            if not token:
                raise ValueError("GitHubAdapter: auth 'token' needs token")
        else:
            raise ValueError("GitHubAdapter: auth is 'app' or 'token'")
        self._origin = f"{parts.scheme}://{parts.netloc}".lower()
        self._base = f"{self._origin}{parts.path.rstrip('/')}"
        self._auth = auth
        self._app_id = str(app_id).strip()
        self._private_key = private_key
        self._installation_id = str(installation_id or "").strip()
        self._token = token
        self._organization = organization
        self._timeout = timeout
        self._session = session if session is not None else _default_session()
        self._clock = clock or time.time
        self._sleep = sleep or time.sleep
        self._lock = threading.Lock()  # the caches below
        self._mint_lock = threading.Lock()  # one installation-token mint at a time
        # installation id -> (token, end as epoch seconds)
        self._installation_tokens: dict[str, tuple[str, float]] = {}
        # owner (lowercase) -> installation id
        self._installations: dict[str, str] = {}
        self._login: str | None = None
        self._slug: str | None = None
        # Masked in every message; each request also masks its own bearer.
        self._masked: tuple[str, ...] = tuple(
            _secret_strings(private_key) + _secret_strings(token)
        )

    def __repr__(self) -> str:
        return (
            f"GitHubAdapter(api_url={self._base!r}, auth={self._auth!r}, "
            f"organization={self._organization!r})"
        )

    # -- secrets ------------------------------------------------------------

    def _mask(self, text: str, extra: Iterable[str] = ()) -> str:
        secrets = list(self._masked)
        for value in extra:
            secrets += _secret_strings(value)
        for secret in sorted(set(secrets), key=len, reverse=True):
            text = text.replace(secret, "***")
        return text

    # -- HTTP plumbing ------------------------------------------------------

    def _url(self, path: str) -> str:
        if not path.startswith("/") or "#" in path:
            raise ValidationError("Invalid API path")
        route = path.split("?", 1)[0]
        if any(part in (".", "..") for part in route.split("/")):
            raise ValidationError("Invalid API path")
        return f"{self._base}{path}"

    def _same_origin(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}".lower()
        return origin == self._origin and (
            url == self._base or url.startswith(f"{self._base}/")
        )

    def _send(
        self,
        method: str,
        url: str,
        *,
        bearer: str,
        json: Any = None,
        not_found: type[SourceControlError] = RepoNotFoundError,
        ok_statuses: tuple[int, ...] = (),
    ) -> _Response:
        """One request with ``bearer``, to the API origin only; a same-origin
        redirect is followed (at most MAX_REDIRECTS), another one refused. A
        write (not GET or HEAD) follows only 307 and 308, which keep the
        method and the body."""
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": USER_AGENT,
            "Authorization": f"Bearer {bearer}",
        }
        for _ in range(MAX_REDIRECTS + 1):
            if not self._same_origin(url):
                raise SourceControlError(
                    "GitHub API: a request to another origin than api_url is refused"
                )
            try:
                response = self._session.request(
                    method,
                    url,
                    headers=headers,
                    json=json,
                    timeout=self._timeout,
                    allow_redirects=False,
                )
            except Exception as exc:  # noqa: BLE001 - any transport error, masked
                raise SourceControlError(
                    "GitHub API request failed: "
                    + self._one_line(f"{type(exc).__name__}: {exc}", (bearer,))
                ) from None
            status = int(getattr(response, "status_code", 0) or 0)
            raw_headers = getattr(response, "headers", None) or {}
            lowered = {str(k).lower(): str(v) for k, v in dict(raw_headers).items()}
            if status in _REDIRECTS and lowered.get("location"):
                if method.upper() not in ("GET", "HEAD") and (
                    status not in _REDIRECTS_OF_A_WRITE
                ):
                    raise SourceControlError(
                        f"GitHub API: a {method.upper()} was redirected with"
                        f" {status}; it is not sent again",
                        status=status,
                    )
                url = urljoin(url, lowered["location"])
                continue
            payload = _payload(response)
            if status >= 400 and status not in ok_statuses:
                if status == 401 and bearer != self._token:
                    self._forget_installation_token(bearer)
                self._raise_for_status(status, payload, lowered, not_found, (bearer,))
            return _Response(status, payload, lowered)
        raise SourceControlError("GitHub API: too many redirects")

    def _request(
        self,
        method: str,
        path: str,
        *,
        owner: str | None = None,
        repo: str | None = None,
        json: Any = None,
        not_found: type[SourceControlError] = RepoNotFoundError,
        ok_statuses: tuple[int, ...] = (),
    ) -> Any:
        return self._request_full(
            method,
            path,
            owner=owner,
            repo=repo,
            json=json,
            not_found=not_found,
            ok_statuses=ok_statuses,
        ).payload

    def _request_full(
        self,
        method: str,
        path: str,
        *,
        owner: str | None = None,
        repo: str | None = None,
        json: Any = None,
        not_found: type[SourceControlError] = RepoNotFoundError,
        ok_statuses: tuple[int, ...] = (),
    ) -> _Response:
        bearer = self._bearer(owner, repo)
        return self._send(
            method,
            self._url(path),
            bearer=bearer,
            json=json,
            not_found=not_found,
            ok_statuses=ok_statuses,
        )

    def _paginate(
        self,
        path: str,
        *,
        owner: str | None = None,
        repo: str | None = None,
        key: str | None = None,
        not_found: type[SourceControlError] = RepoNotFoundError,
        limit: int = MAX_LIST_ITEMS,
    ) -> list[dict]:
        """Every page of a list, by ``Link`` header, at most ``limit`` items.
        ``key`` names the list in a page that is an object."""
        bearer = self._bearer(owner, repo)
        joiner = "&" if "?" in path else "?"
        url: str | None = self._url(f"{path}{joiner}per_page={PAGE_SIZE}")
        items: list[dict] = []
        while url and len(items) < limit:
            response = self._send("GET", url, bearer=bearer, not_found=not_found)
            page = response.payload
            if key is not None:
                page = page.get(key, []) if isinstance(page, dict) else []
            items += [item for item in (page or []) if isinstance(item, dict)]
            url = _next_link(response.headers.get("link", ""))
            if url is not None and not self._same_origin(url):
                raise SourceControlError(
                    "GitHub API: a next page on another origin than api_url is refused"
                )
        return items[:limit]

    def _one_line(self, text: str, extra: Iterable[str] = ()) -> str:
        line = " ".join(self._mask(text, extra).split())
        if len(line) > MAX_MESSAGE_CHARS:
            line = line[: MAX_MESSAGE_CHARS - 3] + "..."
        return line

    def _detail(self, payload: Any, extra: Iterable[str] = ()) -> str:
        """GitHub's ``message`` and its ``errors``, on one line, masked."""
        if not isinstance(payload, dict):
            return self._one_line(str(payload or ""), extra)
        parts = [str(payload.get("message") or "")]
        for error in payload.get("errors") or []:
            if isinstance(error, dict):
                text = error.get("message") or " ".join(
                    str(error.get(k))
                    for k in ("resource", "field", "code")
                    if error.get(k)
                )
                parts.append(str(text or ""))
            else:
                parts.append(str(error))
        return self._one_line("; ".join(p for p in parts if p), extra)

    def _raise_for_status(
        self,
        status: int,
        payload: Any,
        headers: dict[str, str],
        not_found: type[SourceControlError],
        extra: Iterable[str],
    ) -> None:
        detail = self._detail(payload, extra)
        limited = status == 429 or (
            status == 403
            and (
                headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers
            )
        )
        if limited:
            raise SourceControlError(
                f"GitHub API rate limit: retry after {_reset_time(headers)}"
                + (f" ({detail})" if detail else ""),
                status=429,
            )
        if status == 401:
            raise AccessDeniedError(
                "GitHub: the token is refused" + (f" ({detail})" if detail else ""),
                status=status,
            )
        if status == 403:
            raise AccessDeniedError(detail or "GitHub: access denied", status=status)
        if status == 404:
            raise not_found(detail or "GitHub: not found", status=status)
        if status == 422:
            raise ValidationError(detail or "GitHub: validation failed", status=status)
        raise SourceControlError(
            f"GitHub API request failed ({status})" + (f": {detail}" if detail else ""),
            status=status,
        )

    # -- authentication -----------------------------------------------------

    def _bearer(self, owner: str | None, repo: str | None) -> str:
        if self._auth == AUTH_TOKEN:
            return self._token
        return self._installation_token(self._installation_for(owner, repo))

    def _jwt(self) -> str:
        import jwt

        now = int(self._clock())
        payload = {
            "iat": now - JWT_BACKDATE_SECONDS,
            "exp": now + JWT_LIFE_SECONDS,
            "iss": self._app_id,
        }
        try:
            encoded = jwt.encode(payload, self._private_key, algorithm="RS256")
        except Exception as exc:  # noqa: BLE001 - its text could hold the key
            raise AccessDeniedError(
                f"GitHub App: the private key cannot sign ({type(exc).__name__})"
            ) from None
        if isinstance(encoded, bytes):  # pyjwt < 2
            encoded = encoded.decode("ascii")
        return encoded

    def _app_request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        not_found: type[SourceControlError] = RepoNotFoundError,
    ) -> Any:
        """A request as the App itself (its JWT)."""
        return self._send(
            method, self._url(path), bearer=self._jwt(), json=json, not_found=not_found
        ).payload

    def _installation_for(self, owner: str | None, repo: str | None) -> str:
        """The installation that acts on ``owner`` (and ``repo``): the one
        configured, else the one GitHub names for the repository, the
        organization or the user, else the App's only installation."""
        if self._installation_id:
            return self._installation_id
        owner = owner or self._organization or None
        if owner:
            key = owner.lower()
            with self._lock:
                known = self._installations.get(key)
            if known:
                return known
            found: Any = None
            if repo:
                found = self._app_request(
                    "GET", f"/repos/{_seg(owner)}/{_seg(repo)}/installation"
                )
            else:
                try:
                    found = self._app_request(
                        "GET", f"/orgs/{_seg(owner)}/installation"
                    )
                except RepoNotFoundError:
                    try:
                        found = self._app_request(
                            "GET", f"/users/{_seg(owner)}/installation"
                        )
                    except RepoNotFoundError:
                        raise AccessDeniedError(
                            f"GitHub App: not installed for {owner}", status=404
                        ) from None
            installation = str((found or {}).get("id") or "")
            if not installation:
                raise AccessDeniedError(f"GitHub App: no installation for {owner}")
            with self._lock:
                self._installations[key] = installation
            return installation
        listed = self._app_request("GET", f"/app/installations?per_page={PAGE_SIZE}")
        ids = [str(i.get("id")) for i in (listed or []) if isinstance(i, dict)]
        if len(ids) != 1:
            raise ValidationError(
                "GitHub App: set installation_id or organization "
                f"(the App has {len(ids)} installations)"
            )
        return ids[0]

    def _cached_token(self, installation: str) -> str | None:
        with self._lock:
            cached = self._installation_tokens.get(installation)
        if cached and self._clock() < cached[1] - TOKEN_REFRESH_MARGIN_SECONDS:
            return cached[0]
        return None

    def _installation_token(self, installation: str) -> str:
        """The installation's token, kept until TOKEN_REFRESH_MARGIN_SECONDS
        before its end; threads that need a new one at once mint it once."""
        token = self._cached_token(installation)
        if token:
            return token
        with self._mint_lock:
            token = self._cached_token(installation)
            if token:
                return token
            minted = self._mint_installation_token(installation, None)
            token = str(minted.get("token") or "")
            if not token:
                raise AccessDeniedError("GitHub App: no installation token")
            end = _epoch(minted.get("expires_at")) or self._clock() + 3600
            with self._lock:
                self._installation_tokens[installation] = (token, end)
            return token

    def _mint_installation_token(self, installation: str, body: Any) -> dict:
        minted = self._send(
            "POST",
            self._url(f"/app/installations/{_seg(installation)}/access_tokens"),
            bearer=self._jwt(),
            json=body,
            not_found=AccessDeniedError,
        ).payload
        return minted if isinstance(minted, dict) else {}

    def _forget_installation_token(self, token: str) -> None:
        with self._lock:
            for key, (value, _) in list(self._installation_tokens.items()):
                if value == token:
                    del self._installation_tokens[key]

    def _own_login(self) -> str:
        if self._login is None:
            me = self._request("GET", "/user", not_found=AccessDeniedError)
            self._login = str((me or {}).get("login") or "")
        return self._login

    # -- paths --------------------------------------------------------------

    @staticmethod
    def _split(repo_id: str) -> tuple[str, str]:
        owner, sep, name = (repo_id or "").partition("/")
        if not sep or not owner or not name or "/" in name:
            raise RepoNotFoundError(f"Repository {repo_id} not found")
        return owner, name

    def _repo(self, repo_id: str, tail: str = "") -> str:
        """``/repos/{owner}/{name}`` then ``tail`` (already encoded); the
        result stays under the repository."""
        owner, name = self._split(repo_id)
        base = f"/repos/{_seg(owner)}/{_seg(name)}"
        path = f"{base}{tail}"
        route = posixpath.normpath(path.split("?", 1)[0])
        if "#" in path or not (route == base or route.startswith(f"{base}/")):
            raise ValidationError(f"Invalid path in repository {repo_id}")
        return path

    def _on(
        self,
        method: str,
        repo_id: str,
        tail: str = "",
        *,
        json: Any = None,
        not_found: type[SourceControlError] = RepoNotFoundError,
        ok_statuses: tuple[int, ...] = (),
    ) -> Any:
        """A request on one repository, with the token that acts on it."""
        owner, name = self._split(repo_id)
        return self._request(
            method,
            self._repo(repo_id, tail),
            owner=owner,
            repo=name,
            json=json,
            not_found=not_found,
            ok_statuses=ok_statuses,
        )

    def _pages_on(
        self,
        repo_id: str,
        tail: str,
        *,
        key: str | None = None,
        not_found: type[SourceControlError] = RepoNotFoundError,
        limit: int = MAX_LIST_ITEMS,
    ) -> list[dict]:
        owner, name = self._split(repo_id)
        return self._paginate(
            self._repo(repo_id, tail),
            owner=owner,
            repo=name,
            key=key,
            not_found=not_found,
            limit=limit,
        )

    # -- users: not managed -------------------------------------------------

    _NO_USERS = (
        "the GitHub adapter acts as one bot (a GitHub App or one token): ABI "
        "does not manage GitHub accounts, and ABI IAM decides who may act"
    )

    def ensure_user(
        self,
        *,
        external_id: str,
        email: str,
        username: str,
        vouched_email: bool = False,
    ) -> str:
        del external_id, email, username, vouched_email
        raise NotImplementedError(f"ensure_user is not supported: {self._NO_USERS}")

    def find_user(self, *, external_id: str) -> str | None:
        del external_id
        raise NotImplementedError(f"find_user is not supported: {self._NO_USERS}")

    def mint_git_token(self, *, user_id: str, external_id: str | None = None) -> str:
        del user_id, external_id
        raise NotImplementedError(
            f"mint_git_token is not supported: {self._NO_USERS}; use mint_repo_token"
        )

    def mint_revocable_git_token(
        self, *, user_id: str, external_id: str | None = None
    ) -> GitToken:
        del user_id, external_id
        raise NotImplementedError(
            "mint_revocable_git_token is not supported: "
            f"{self._NO_USERS}; use mint_repo_token"
        )

    def revoke_git_token(
        self, *, user_id: str, name: str, external_id: str | None = None
    ) -> None:
        del user_id, name, external_id
        raise NotImplementedError(
            f"revoke_git_token is not supported: {self._NO_USERS}; "
            "use revoke_repo_token"
        )

    def list_git_tokens(
        self, *, user_id: str, external_id: str | None = None
    ) -> list[str]:
        del user_id, external_id
        raise NotImplementedError(f"list_git_tokens is not supported: {self._NO_USERS}")

    def list_forge_users(self) -> list[ForgeUser]:
        raise NotImplementedError(
            f"list_forge_users is not supported: {self._NO_USERS}"
        )

    # -- repositories -------------------------------------------------------

    def ensure_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        repo_id = f"{owner}/{name}"
        try:
            return self._repo_from(self._on("GET", repo_id))
        except RepoNotFoundError:
            pass
        try:
            return self.create_repo(
                owner=owner, name=name, private=private, auto_init=auto_init
            )
        except RepoExistsError:
            # Made by another caller meanwhile.
            return self._repo_from(self._on("GET", repo_id))

    def create_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        self._split(f"{owner}/{name}")
        payload = {"name": name, "private": private, "auto_init": auto_init}
        if owner.lower() == self._organization.lower() or self._auth != AUTH_TOKEN:
            path = f"/orgs/{_seg(owner)}/repos"
        elif owner.lower() == self._own_login().lower():
            path = "/user/repos"
        else:
            path = f"/orgs/{_seg(owner)}/repos"
        try:
            created = self._request("POST", path, owner=owner, json=payload)
        except ValidationError as exc:
            if "already exists" in str(exc).lower():
                raise RepoExistsError(f"Repository {owner}/{name} exists") from None
            raise
        return self._repo_from(created)

    def list_repos(self) -> list[Repo]:
        if self._auth == AUTH_APP:
            items = self._paginate("/installation/repositories", key="repositories")
        elif self._organization:
            items = self._paginate(f"/orgs/{_seg(self._organization)}/repos")
        else:
            items = self._paginate("/user/repos")
        return [self._repo_from(r) for r in items]

    def present_name(self, *, repo_id: str) -> str:
        # The old name of a repository gives a redirect on the API's own origin.
        repo = self._to_repo(self._on("GET", repo_id))
        if not (repo.owner and repo.name):
            raise SourceControlError(f"GitHub did not name the repository {repo_id}")
        return f"{repo.owner}/{repo.name}"

    def _repo_from(self, payload: Any) -> Repo:
        """``Repo`` with ``empty`` set. GitHub gives no flag for an empty
        repository: its ``size`` (KB) is 0, but ``size`` is computed late and a
        small new repository is 0 too, so a size of 0 is checked with one read
        of its branches. When that read fails, the repository is not empty."""
        repo = self._to_repo(payload)
        if not isinstance(payload, dict) or payload.get("size") != 0:
            return repo
        if not (repo.owner and repo.name):
            return repo
        try:
            branches = self._on(
                "GET", f"{repo.owner}/{repo.name}", "/branches?per_page=1"
            )
        except SourceControlError:
            return repo
        return replace(repo, empty=isinstance(branches, list) and not branches)

    def delete_repo(self, *, repo_id: str) -> None:
        self._on("DELETE", repo_id)

    def add_collaborator(
        self, *, repo_id: str, username: str, permission: str = "write"
    ) -> None:
        # GitHub sends an invitation (201) or adds the user (204); a second
        # call updates the invitation or answers 204.
        level = _PERMISSIONS.get((permission or "").lower())
        if level is None:
            raise ValidationError(f"Unknown permission: {permission!r}")
        self._on(
            "PUT",
            repo_id,
            f"/collaborators/{_seg(username)}",
            json={"permission": level},
        )

    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        # 204 for a collaborator, and for a user that is not one; 404 for a user
        # that GitHub does not have, as for a missing repository, which the next
        # call names. An invitation that was not accepted yet is a separate record.
        try:
            self._on("DELETE", repo_id, f"/collaborators/{_seg(username)}")
        except RepoNotFoundError:
            self._on("GET", repo_id, "")
        for invitation in self._pages_on(repo_id, "/invitations"):
            invitee = invitation.get("invitee") or {}
            if str(invitee.get("login") or "").lower() == username.lower():
                self._on("DELETE", repo_id, f"/invitations/{int(invitation['id'])}")

    def list_collaborators(self, *, repo_id: str) -> list[Collaborator]:
        # ``affiliation=all``: the members of its teams and organization too.
        return [
            Collaborator(str(user["login"]), _highest(user.get("permissions") or {}))
            for user in self._pages_on(
                repo_id, "/collaborators?affiliation=all", limit=MAX_COLLABORATORS
            )
            if user.get("login")
        ]

    # -- files --------------------------------------------------------------

    def _contents(self, repo_id: str, path: str, ref: str | None) -> Any:
        query = f"?ref={_q(ref)}" if ref else ""
        return self._on("GET", repo_id, f"/contents/{_segs(path)}{query}")

    def list_contents(
        self, *, repo_id: str, path: str = "", ref: str | None = None
    ) -> list[ContentEntry]:
        try:
            result = self._contents(repo_id, path, ref)
        except RepoNotFoundError as exc:
            # GitHub: 404 "This repository is empty." for a repository with no
            # commit. It has no contents.
            if "repository is empty" in str(exc).lower():
                return []
            raise
        items = result if isinstance(result, list) else [result]
        entries = [
            ContentEntry(
                name=str(e.get("name") or ""),
                path=str(e.get("path") or ""),
                type="dir" if e.get("type") == "dir" else "file",
                size=int(e.get("size") or 0),
            )
            for e in items
            if isinstance(e, dict)
        ]
        return sorted(entries, key=lambda x: (x.type != "dir", x.name.lower()))

    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent:
        result = self._contents(repo_id, path, ref)
        if not isinstance(result, dict) or result.get("type", "file") == "dir":
            raise ValidationError(f"{path} is a directory in {repo_id}")
        size = int(result.get("size") or 0)
        raw = result.get("content") or ""
        encoding = result.get("encoding")
        if (not raw or encoding != "base64") and size and result.get("sha"):
            # Over 1 MB the Contents API gives no content: the blob does.
            blob = self._on("GET", repo_id, f"/git/blobs/{_seg(result['sha'])}")
            raw = (blob or {}).get("content") or ""
            encoding = (blob or {}).get("encoding")
        data: bytes | None = None
        text: str | None = None
        is_binary = False
        if raw and encoding == "base64":
            data = base64.b64decode(raw)
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                is_binary = True
        elif size == 0:
            data, text = b"", ""
        return FileContent(
            path=str(result.get("path") or path),
            name=str(result.get("name") or path.rsplit("/", 1)[-1]),
            size=size,
            text=text,
            is_binary=is_binary,
            data=data,
        )

    def _blob_sha(self, repo_id: str, path: str, ref: str) -> str | None:
        try:
            found = self._contents(repo_id, path, ref)
        except RepoNotFoundError:
            return None
        if isinstance(found, dict) and found.get("type", "file") != "dir":
            return str(found.get("sha") or "") or None
        return None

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
        clean = path.strip("/")
        raw = content if isinstance(content, bytes) else content.encode("utf-8")
        payload: dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(raw).decode("ascii"),
            "branch": branch,
        }
        if author_name and author_email:
            payload["author"] = {"name": author_name, "email": author_email}
            payload["committer"] = {"name": author_name, "email": author_email}
        for attempt in range(2):
            sha = self._blob_sha(repo_id, clean, branch)
            if sha:
                payload["sha"] = sha
            else:
                payload.pop("sha", None)
            try:
                result = self._on(
                    "PUT", repo_id, f"/contents/{_segs(clean)}", json=payload
                )
            except SourceControlError as exc:
                # 409 or 422: the file changed between the read and the write.
                if attempt == 0 and exc.status in (409, 422) and _is_sha_race(exc):
                    continue
                raise
            return self._to_git_commit((result or {}).get("commit") or {}, message)
        raise SourceControlError("upsert_file: unreachable")  # pragma: no cover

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
        writes = [item for item in files if item.path.strip("/")]
        if not writes:
            raise ValidationError("upsert_files requires at least one path")
        for attempt in range(TREE_WRITE_ATTEMPTS):
            try:
                return self._upsert_files_once(
                    repo_id,
                    writes,
                    message,
                    branch,
                    author_name,
                    author_email,
                    expected_head,
                )
            except ValidationError as exc:
                if "fast forward" not in str(exc).lower():
                    raise
                if expected_head is not None:
                    # The commit's parent is ``expected_head``: the branch moved
                    # after it was read. A conditional write is never tried again.
                    head = self._head(repo_id, branch)
                    raise HeadMovedError(
                        f"{repo_id}@{branch} moved on from {expected_head} (now {head})",
                        head=head,
                    ) from None
                if attempt + 1 >= TREE_WRITE_ATTEMPTS:
                    raise
        raise SourceControlError("upsert_files: unreachable")  # pragma: no cover

    def _head(self, repo_id: str, branch: str) -> str:
        """The commit ``branch`` is at now."""
        ref_path = f"/git/ref/heads/{_segs(branch)}"
        ref = self._on("GET", repo_id, ref_path, not_found=BranchNotFoundError)
        head = str(((ref or {}).get("object") or {}).get("sha") or "")
        if not head:
            raise BranchNotFoundError(f"{repo_id}@{branch}")
        return head

    def _upsert_files_once(
        self,
        repo_id: str,
        writes: Sequence[FileWrite],
        message: str,
        branch: str,
        author_name: str | None,
        author_email: str | None,
        expected_head: str | None = None,
    ) -> Commit:
        head = self._head(repo_id, branch)
        if expected_head is not None and head != expected_head:
            raise HeadMovedError(
                f"{repo_id}@{branch} is at {head}, not {expected_head}", head=head
            )
        parent = self._on("GET", repo_id, f"/git/commits/{_seg(head)}")
        base_tree = str(((parent or {}).get("tree") or {}).get("sha") or "")
        modes = self._blob_modes(
            repo_id, base_tree, [w.path.strip("/") for w in writes]
        )
        entries: list[dict[str, Any]] = []
        for item in writes:
            clean = item.path.strip("/")
            if item.delete:
                # A tree entry with no sha deletes; GitHub refuses one for a
                # path that is not in the tree, so a missing one is dropped.
                if clean in modes:
                    entries.append(
                        {
                            "path": clean,
                            "mode": modes[clean],
                            "type": "blob",
                            "sha": None,
                        }
                    )
                continue
            raw = (
                item.content
                if isinstance(item.content, bytes)
                else item.content.encode("utf-8")
            )
            blob = self._on(
                "POST",
                repo_id,
                "/git/blobs",
                json={
                    "content": base64.b64encode(raw).decode("ascii"),
                    "encoding": "base64",
                },
            )
            entries.append(
                {
                    "path": clean,
                    # An executable file or a symbolic link keeps its mode.
                    "mode": modes.get(clean, "100644"),
                    "type": "blob",
                    "sha": str((blob or {}).get("sha") or ""),
                }
            )
        if not entries:
            raise ValidationError("upsert_files: nothing to change")
        tree = self._on(
            "POST",
            repo_id,
            "/git/trees",
            json={"base_tree": base_tree, "tree": entries},
        )
        body: dict[str, Any] = {
            "message": message,
            "tree": str((tree or {}).get("sha") or ""),
            "parents": [head],
        }
        if author_name and author_email:
            body["author"] = {"name": author_name, "email": author_email}
        commit = self._on("POST", repo_id, "/git/commits", json=body)
        sha = str((commit or {}).get("sha") or "")
        self._on(
            "PATCH",
            repo_id,
            f"/git/refs/heads/{_segs(branch)}",
            json={"sha": sha, "force": False},
            not_found=BranchNotFoundError,
        )
        return self._to_git_commit(commit or {}, message)

    def _blob_modes(
        self, repo_id: str, base_tree: str, paths: Sequence[str]
    ) -> dict[str, str]:
        """The mode (100644, 100755, 120000) of each of ``paths`` that is a
        file in ``base_tree``. One read of each folder on the way to them."""
        folders: dict[str, dict[str, dict]] = {}

        def folder(path: str) -> dict[str, dict]:
            if path in folders:
                return folders[path]
            if path:
                above, _, leaf = path.rpartition("/")
                entry = folder(above).get(leaf) or {}
                sha = str(entry.get("sha") or "") if entry.get("type") == "tree" else ""
            else:
                sha = base_tree
            listed: Any = (
                self._on("GET", repo_id, f"/git/trees/{_seg(sha)}") if sha else {}
            )
            folders[path] = {
                str(e.get("path")): e
                for e in (listed or {}).get("tree") or []
                if isinstance(e, dict)
            }
            return folders[path]

        modes: dict[str, str] = {}
        for path in paths:
            above, _, leaf = path.rpartition("/")
            entry = folder(above).get(leaf) or {}
            if entry.get("type") == "blob" and entry.get("mode"):
                modes[path] = str(entry["mode"])
        return modes

    # -- commits and branches -----------------------------------------------

    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        size = max(1, min(int(limit), PAGE_SIZE))
        query = f"?per_page={size}" + (f"&sha={_q(ref)}" if ref else "")
        result = self._on("GET", repo_id, f"/commits{query}")
        return [
            self._to_commit(c) for c in (result if isinstance(result, list) else [])
        ]

    def list_branches(self, *, repo_id: str) -> list[Branch]:
        return [
            Branch(
                name=str(b.get("name") or ""),
                commit_sha=str((b.get("commit") or {}).get("sha") or ""),
                protected=bool(b.get("protected", False)),
            )
            for b in self._pages_on(repo_id, "/branches")
        ]

    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        try:
            source = self._on("GET", repo_id, f"/commits/{_segs(from_ref)}")
        except ValidationError:
            # 422 "No commit found for SHA": the ref is not in the repository.
            raise BranchNotFoundError(f"{repo_id}@{from_ref}", status=422) from None
        sha = str((source or {}).get("sha") or "")
        try:
            self._on(
                "POST",
                repo_id,
                "/git/refs",
                json={"ref": f"refs/heads/{name}", "sha": sha},
            )
        except ValidationError as exc:
            if "already exists" in str(exc).lower():
                raise BranchNameConflictError(
                    f"branch '{name}' already exists", status=422
                ) from None
            raise
        return Branch(name=name, commit_sha=sha, protected=False)

    def delete_branch(self, *, repo_id: str, name: str) -> None:
        try:
            self._on(
                "DELETE",
                repo_id,
                f"/git/refs/heads/{_segs(name)}",
                not_found=BranchNotFoundError,
            )
        except ValidationError:
            # 422 "Reference does not exist".
            raise BranchNotFoundError(f"{repo_id}@{name}", status=422) from None

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        try:
            compare = self._on(
                "GET", repo_id, f"/compare/{_segs(base)}...{_segs(head)}"
            )
        except (RepoNotFoundError, ValidationError):
            # GitHub answers 404 for a missing repository and for a commit it
            # does not have: the repository says which one it is.
            self._on("GET", repo_id)
            raise ValidationError(
                f"Unknown commit in {repo_id}: {base}...{head}", status=404
            ) from None
        files = compare.get("files", []) if isinstance(compare, dict) else []
        return Diff(
            files=tuple(self._to_diff_file(f) for f in files),
            # GitHub's compare lists 300 files at most, with no paging and no
            # flag: a full page may be a cut one.
            truncated=len(files) >= COMPARE_MAX_FILES,
        )

    # -- proposals ----------------------------------------------------------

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
        if as_user is not None:
            raise NotImplementedError(_NO_USERS)
        owner, _ = self._split(repo_id)
        try:
            pull = self._on(
                "POST",
                repo_id,
                "/pulls",
                json={
                    "title": title,
                    "body": body,
                    "head": source_branch,
                    "base": target_branch,
                },
            )
        except ValidationError as exc:
            if "pull request already exists" not in str(exc).lower():
                raise
            # One proposal for a source and a target: the open one.
            found = self._on(
                "GET",
                repo_id,
                f"/pulls?head={_q(f'{owner}:{source_branch}')}"
                f"&base={_q(target_branch)}&state=open",
            )
            if not isinstance(found, list) or not found:
                raise
            pull = found[0]
        number = int((pull or {}).get("number") or 0)
        if reviewers:
            try:
                self._on(
                    "POST",
                    repo_id,
                    f"/pulls/{number}/requested_reviewers",
                    json={"reviewers": list(reviewers)},
                    not_found=ProposalNotFoundError,
                )
            except SourceControlError as exc:
                # The pull request is open: give it. The message is masked.
                logger.warning(
                    f"GitHub: pull request {repo_id}#{number} is open, but its"
                    f" reviewers were not requested: {exc}"
                )
        return self._to_proposal(pull)

    def list_proposals(self, *, repo_id: str, state: str = "open") -> list[Proposal]:
        wanted = (state or "open").lower()
        forge_state = {"open": "open", "all": "all"}.get(wanted, "closed")
        pulls = self._pages_on(repo_id, f"/pulls?state={forge_state}")
        proposals = [self._to_proposal(p) for p in pulls]
        if wanted in (PROPOSAL_MERGED, PROPOSAL_CLOSED):
            proposals = [p for p in proposals if p.state == wanted]
        return proposals

    def _pull(self, repo_id: str, number: int) -> dict:
        pull = self._on(
            "GET", repo_id, f"/pulls/{int(number)}", not_found=ProposalNotFoundError
        )
        return pull if isinstance(pull, dict) else {}

    def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
        pull = self._pull(repo_id, number)
        reads = 0
        # GitHub computes ``mergeable`` in the background: null meanwhile.
        while (
            pull.get("mergeable") is None
            and pull.get("state") == "open"
            and reads < MERGEABLE_READS
        ):
            self._sleep(MERGEABLE_PAUSE_SECONDS)
            pull = self._pull(repo_id, number)
            reads += 1
        return self._to_proposal(pull, self._count_approvals(repo_id, number))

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
        # PATCH /pulls/{n}: state, base, title, body. The rule of every adapter
        # (proposal_update_steps) and the target branch are checked before
        # anything is sent; GitHub refuses the base of a closed pull request.
        pull = self._pull(repo_id, number)
        steps = proposal_update_steps(
            name=f"{repo_id}#{int(number)}",
            current=self._to_proposal(pull).state,
            source_branch=str((pull.get("head") or {}).get("ref") or ""),
            state=state,
            target_branch=target_branch,
        )
        if target_branch is not None:
            try:
                self._on(
                    "GET",
                    repo_id,
                    f"/branches/{_segs(target_branch)}",
                    not_found=BranchNotFoundError,
                )
            except BranchNotFoundError:
                raise ValidationError(
                    f"{repo_id} has no branch {target_branch}", status=404
                ) from None
        first = {
            key: value
            for key, value in (("state", state), ("title", title), ("body", body))
            if value is not None
        }
        second = {} if target_branch is None else {"base": target_branch}
        for payload in [first, second] if steps == 2 else [{**first, **second}]:
            if payload:
                pull = self._on(
                    "PATCH",
                    repo_id,
                    f"/pulls/{int(number)}",
                    json=payload,
                    not_found=ProposalNotFoundError,
                )
        return self._to_proposal(pull, self._count_approvals(repo_id, number))

    def _count_approvals(self, repo_id: str, number: int) -> int:
        """Users whose latest review that approves, asks for changes or was
        dismissed is an approval (a comment changes nothing, as on GitHub)."""
        latest: dict[str, str] = {}
        for review in self._pages_on(
            repo_id, f"/pulls/{int(number)}/reviews", not_found=ProposalNotFoundError
        ):
            state = review.get("state")
            if state in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                latest[self._actor(review)] = state
        return sum(1 for state in latest.values() if state == "APPROVED")

    def get_proposal_diff(self, *, repo_id: str, number: int) -> Diff:
        files = self._pages_on(
            repo_id, f"/pulls/{int(number)}/files", not_found=ProposalNotFoundError
        )
        return Diff(files=tuple(self._to_diff_file(f) for f in files))

    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        # GitHub lists them oldest first: newest last.
        commits = self._pages_on(
            repo_id, f"/pulls/{int(number)}/commits", not_found=ProposalNotFoundError
        )
        return [self._to_commit(c) for c in commits]

    def list_comments(self, *, repo_id: str, number: int) -> list[Comment]:
        general = self._pages_on(
            repo_id, f"/issues/{int(number)}/comments", not_found=ProposalNotFoundError
        )
        on_lines = self._pages_on(
            repo_id, f"/pulls/{int(number)}/comments", not_found=ProposalNotFoundError
        )
        comments = [self._to_comment(c, on_line=False) for c in general]
        comments += [self._to_comment(c, on_line=True) for c in on_lines]
        return sorted(comments, key=lambda c: c.created_at or "")

    def add_comment(
        self,
        *,
        repo_id: str,
        number: int,
        body: str,
        path: str | None = None,
        line: int | None = None,
    ) -> Comment:
        if path is None:
            comment = self._on(
                "POST",
                repo_id,
                f"/issues/{int(number)}/comments",
                json={"body": body},
                not_found=ProposalNotFoundError,
            )
            return self._to_comment(comment or {}, on_line=False)
        head = str((self._pull(repo_id, number).get("head") or {}).get("sha") or "")
        payload: dict[str, Any] = {
            "body": body,
            "commit_id": head,
            "path": path.strip("/"),
        }
        if line is None:
            payload["subject_type"] = "file"
        else:
            payload["line"] = int(line)
            payload["side"] = "RIGHT"
        comment = self._on(
            "POST",
            repo_id,
            f"/pulls/{int(number)}/comments",
            json=payload,
            not_found=ProposalNotFoundError,
        )
        return self._to_comment(comment or {}, on_line=True)

    def list_reviews(self, *, repo_id: str, number: int) -> list[Review]:
        reviews = self._pages_on(
            repo_id, f"/pulls/{int(number)}/reviews", not_found=ProposalNotFoundError
        )
        return [self._to_review(r) for r in reviews if r.get("state") in _REVIEW_STATES]

    def submit_review(
        self, *, repo_id: str, number: int, event: str, body: str = ""
    ) -> Review:
        forge_event = _REVIEW_EVENTS.get((event or "").lower())
        if forge_event is None:
            raise ValidationError(f"Unknown review event: {event!r}")
        payload: dict[str, Any] = {"event": forge_event}
        if body:
            payload["body"] = body
        try:
            review = self._on(
                "POST",
                repo_id,
                f"/pulls/{int(number)}/reviews",
                json=payload,
                not_found=ProposalNotFoundError,
            )
        except ValidationError as exc:
            if "your own pull request" in str(exc).lower():
                raise AccessDeniedError(str(exc), status=422) from None
            raise
        return self._to_review(review or {})

    def list_checks(self, *, repo_id: str, number: int) -> list[Check]:
        sha = str((self._pull(repo_id, number).get("head") or {}).get("sha") or "")
        if not sha:
            return []
        runs = self._pages_on(
            repo_id, f"/commits/{_seg(sha)}/check-runs", key="check_runs"
        )
        combined = self._on(
            "GET", repo_id, f"/commits/{_seg(sha)}/status?per_page={PAGE_SIZE}"
        )
        statuses = (
            (combined or {}).get("statuses", []) if isinstance(combined, dict) else []
        )
        checks = [self._run_check(r) for r in runs]
        checks += [self._status_check(s) for s in statuses if isinstance(s, dict)]
        return checks

    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        size = max(1, min(int(limit), PAGE_SIZE))
        result = self._on("GET", repo_id, f"/actions/runs?per_page={size}")
        runs = result.get("workflow_runs", []) if isinstance(result, dict) else []
        return [self._to_workflow_run(r) for r in runs if isinstance(r, dict)]

    def set_branch_protection(
        self,
        *,
        repo_id: str,
        branch: str,
        required_approvals: int | None = None,
        required_checks: list[str] | None = None,
        service_only: bool = False,
    ) -> None:
        # The PUT replaces the whole protection: what it keeps is read first.
        old = self._protection(repo_id, branch)
        checks = old.get("required_status_checks")
        if required_checks is not None:
            checks = {"strict": False, "contexts": list(required_checks)}
        reviews = old.get("required_pull_request_reviews")
        if required_approvals is not None:
            reviews = (
                {
                    **(reviews or {}),
                    "required_approving_review_count": int(required_approvals),
                }
                if required_approvals
                else None
            )
        restrictions = _restrictions(old.get("restrictions"))
        if service_only:
            restrictions = {"users": [], "teams": [], "apps": []}
            if self._auth == AUTH_APP:
                restrictions["apps"] = [self._app_slug()]
            else:
                restrictions["users"] = [self._own_login()]
        enforced = service_only or _enabled(old.get("enforce_admins"))
        kept = _FLAGS if service_only else (*_FLAGS, *_OPENINGS)
        self._on(
            "PUT",
            repo_id,
            f"/branches/{_segs(branch)}/protection",
            json={
                "required_status_checks": _status_checks(checks),
                "enforce_admins": enforced or None,
                "required_pull_request_reviews": _reviews(reviews),
                "restrictions": restrictions,
                **{rule: True for rule in kept if _enabled(old.get(rule))},
            },
            not_found=BranchNotFoundError,
        )

    def _protection(self, repo_id: str, branch: str) -> dict:
        """The branch's protection as GitHub gives it; empty without one (GitHub
        answers 404 for it and for a branch it has not: the PUT tells them
        apart)."""
        try:
            found = self._on(
                "GET",
                repo_id,
                f"/branches/{_segs(branch)}/protection",
                not_found=BranchNotFoundError,
            )
        except BranchNotFoundError:
            return {}
        return found if isinstance(found, dict) else {}

    def _app_slug(self) -> str:
        """The name GitHub gives the App, as a protection names it."""
        if self._slug is None:
            app = self._app_request("GET", "/app", not_found=AccessDeniedError)
            slug = str((app or {}).get("slug") or "")
            if not slug:
                raise SourceControlError("GitHub did not name the App")
            self._slug = slug
        return self._slug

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
        if as_user is not None:
            raise NotImplementedError(_NO_USERS)
        if method not in _MERGE_METHODS:
            raise ValidationError(f"Unknown merge method: {method!r}")
        pull = self._pull(repo_id, number)
        self._mergeable_on(repo_id, number, pull, head_sha, target_branch)
        payload: dict[str, Any] = {"merge_method": method}
        if head_sha is not None:
            # GitHub merges only while the head is that commit (else 409).
            payload["sha"] = head_sha
        waits = iter(MERGE_RETRY_WAITS)
        while True:
            try:
                result = self._on(
                    "PUT",
                    repo_id,
                    f"/pulls/{int(number)}/merge",
                    json=payload,
                    not_found=ProposalNotFoundError,
                )
                break
            except SourceControlError as exc:
                if exc.status == 409:
                    if head_sha is not None:
                        raise ProposalHeadChangedError(str(exc), status=409) from None
                    raise MergeConflictError(str(exc), status=409) from None
                if exc.status != 405:
                    raise
                self._after_refused_merge(
                    repo_id, number, head_sha, target_branch, exc, waits
                )
        result = result if isinstance(result, dict) else {}
        return MergeResult(
            merged=bool(result.get("merged", True)),
            sha=result.get("sha"),
            message=result.get("message"),
        )

    def _mergeable_on(
        self,
        repo_id: str,
        number: int,
        pull: dict,
        head_sha: str | None,
        target_branch: str | None,
    ) -> bool | None:
        """``mergeable`` of an open pull request whose head is ``head_sha`` and
        which goes into ``target_branch`` (when given): else the error of a
        merge that cannot be."""
        if pull.get("state") != "open":
            state = (
                "merged" if pull.get("merged_at") or pull.get("merged") else "closed"
            )
            raise MergeBlockedError(f"{repo_id}#{int(number)} is {state}")
        base = str((pull.get("base") or {}).get("ref") or "")
        check_target(repo_id, number, base, target_branch)
        current = str((pull.get("head") or {}).get("sha") or "").lower()
        if head_sha is not None and current != head_sha.lower():
            raise ProposalHeadChangedError(
                f"{repo_id}#{int(number)}: the head is not {head_sha}"
            )
        mergeable = pull.get("mergeable")
        return mergeable if isinstance(mergeable, bool) else None

    def _after_refused_merge(
        self,
        repo_id: str,
        number: int,
        head_sha: str | None,
        target_branch: str | None,
        refused: SourceControlError,
        waits: Iterator[float],
    ) -> None:
        """After a 405 (nothing merged), reads the pull request: its head is
        not ``head_sha``: ``ProposalHeadChangedError``; ``mergeable`` is
        false: ``MergeConflictError``. Else, when GitHub can still work on a
        push (``_MERGE_RETRY_REASONS``), waits the next of
        ``MERGE_RETRY_WAITS`` and returns: the caller sends the same merge
        again, still pinned to ``head_sha``. After the last wait, or for any
        other 405: ``MergeBlockedError`` with GitHub's reason."""
        pull = self._pull(repo_id, number)
        mergeable = self._mergeable_on(repo_id, number, pull, head_sha, target_branch)
        if mergeable is False:
            raise MergeConflictError(str(refused), status=405) from None
        reason = str(refused).lower()
        wait = (
            next(waits, None)
            if any(text in reason for text in _MERGE_RETRY_REASONS)
            else None
        )
        if wait is None:
            raise MergeBlockedError(str(refused), status=405) from None
        self._sleep(wait)

    # -- repository tokens --------------------------------------------------

    def mint_repo_token(
        self,
        *,
        repo_id: str,
        permission: str = REPO_TOKEN_WRITE,
        ttl_seconds: int = 3600,
    ) -> RepoToken:
        # GitHub sets the life of an installation token (1 hour at most): a
        # longer ``ttl_seconds`` does not change it.
        del ttl_seconds
        if self._auth != AUTH_APP:
            raise NotImplementedError(
                "mint_repo_token needs auth 'app': with auth 'token' the adapter "
                "has one token, which the sandbox gets through the secret grant"
            )
        if permission not in (REPO_TOKEN_READ, REPO_TOKEN_WRITE):
            raise ValidationError(f"Unknown permission: {permission!r}")
        owner, name = self._split(repo_id)
        installation = self._installation_for(owner, name)
        minted = self._mint_installation_token(
            installation,
            {
                "repositories": [name],
                "permissions": {"contents": permission, "metadata": "read"},
            },
        )
        token = str(minted.get("token") or "")
        if not token:
            raise AccessDeniedError("GitHub App: no installation token")
        return RepoToken(
            token=token,
            username=INSTALLATION_TOKEN_USERNAME,
            expires_at=_iso_utc(minted.get("expires_at")),
            permission=permission,
        )

    def revoke_repo_token(self, *, repo_id: str, token: str) -> None:
        if self._auth != AUTH_APP:
            raise NotImplementedError(
                "revoke_repo_token needs auth 'app': with auth 'token' the "
                "adapter mints no repository token"
            )
        self._split(repo_id)
        if not token:
            return
        # Only a token of that repository: ask the token what it reaches.
        try:
            reached = self._paginate_with(token, "/installation/repositories")
        except AccessDeniedError:
            return  # expired, revoked already, or not a GitHub token
        names = {str(r.get("full_name") or "").lower() for r in reached}
        if repo_id.lower() not in names:
            return  # a token the adapter does not know for that repository
        try:
            self._send(
                "DELETE",
                self._url("/installation/token"),
                bearer=token,
                ok_statuses=(401,),
            )
        except AccessDeniedError:
            return

    def _paginate_with(self, bearer: str, path: str) -> list[dict]:
        url: str | None = self._url(f"{path}?per_page={PAGE_SIZE}")
        items: list[dict] = []
        while url and len(items) < MAX_LIST_ITEMS:
            response = self._send(
                "GET", url, bearer=bearer, not_found=AccessDeniedError
            )
            page = response.payload
            page = page.get("repositories", []) if isinstance(page, dict) else []
            items += [item for item in page if isinstance(item, dict)]
            url = _next_link(response.headers.get("link", ""))
            if url is not None and not self._same_origin(url):
                raise SourceControlError(
                    "GitHub API: a next page on another origin than api_url is refused"
                )
        return items

    # -- mappers ------------------------------------------------------------

    @staticmethod
    def _to_repo(repo: Any) -> Repo:
        repo = repo if isinstance(repo, dict) else {}
        return Repo(
            id=str(repo.get("id", "")),
            name=str(repo.get("name") or ""),
            owner=str((repo.get("owner") or {}).get("login") or ""),
            default_branch=str(repo.get("default_branch") or ""),
            clone_url=str(repo.get("clone_url") or ""),
            html_url=str(repo.get("html_url") or ""),
            description=repo.get("description") or "",
            private=bool(repo.get("private", True)),
            empty=False,  # set by _repo_from
            updated_at=repo.get("updated_at"),
        )

    @staticmethod
    def _to_diff_file(file: dict) -> DiffFile:
        return DiffFile(
            path=str(file.get("filename") or ""),
            status=str(file.get("status") or ""),
            additions=int(file.get("additions") or 0),
            deletions=int(file.get("deletions") or 0),
            patch=file.get("patch"),
            old_path=file.get("previous_filename"),
        )

    @classmethod
    def _to_proposal(cls, pull: Any, approvals: int = 0) -> Proposal:
        pull = pull if isinstance(pull, dict) else {}
        head = pull.get("head") or {}
        if pull.get("merged") or pull.get("merged_at"):
            state = PROPOSAL_MERGED
        elif pull.get("state") == "closed":
            state = PROPOSAL_CLOSED
        else:
            state = PROPOSAL_OPEN
        return Proposal(
            id=str(pull.get("id", "")),
            number=int(pull.get("number") or 0),
            title=str(pull.get("title") or ""),
            body=pull.get("body") or "",
            state=state,
            source_branch=str(head.get("ref") or ""),
            target_branch=str((pull.get("base") or {}).get("ref") or ""),
            author=cls._actor(pull),
            mergeable=pull.get("mergeable") is True,
            approvals=approvals,
            html_url=str(pull.get("html_url") or ""),
            head_sha=head.get("sha") or None,
        )

    @staticmethod
    def _to_commit(entry: dict) -> Commit:
        commit = entry.get("commit") or {}
        author = commit.get("author") or {}
        return Commit(
            sha=str(entry.get("sha") or ""),
            message=(commit.get("message") or "").split("\n", 1)[0],
            author=str(author.get("name") or ""),
            date=author.get("date"),
        )

    @staticmethod
    def _to_git_commit(commit: dict, message: str) -> Commit:
        """A commit of the Git Data or Contents API (no ``commit`` wrapper)."""
        author = commit.get("author") or {}
        return Commit(
            sha=str(commit.get("sha") or ""),
            message=(commit.get("message") or message or "").split("\n", 1)[0],
            author=str(author.get("name") or ""),
            date=author.get("date"),
        )

    @classmethod
    def _to_comment(cls, comment: dict, *, on_line: bool) -> Comment:
        line = None
        if on_line:
            line = comment.get("line")
            if line is None:
                line = comment.get("original_line")
        return Comment(
            id=str(comment.get("id", "")),
            path=comment.get("path") if on_line else None,
            line=int(line) if line is not None else None,
            body=comment.get("body") or "",
            author=cls._actor(comment),
            created_at=comment.get("created_at"),
        )

    @classmethod
    def _to_review(cls, review: dict) -> Review:
        return Review(
            id=str(review.get("id", "")),
            state=_REVIEW_STATES.get(review.get("state", ""), REVIEW_COMMENT),
            body=review.get("body") or "",
            author=cls._actor(review),
            submitted_at=review.get("submitted_at"),
        )

    @staticmethod
    def _run_check(run: dict) -> Check:
        conclusion = run.get("conclusion")
        if run.get("status") != "completed":
            status = CHECK_PENDING
            conclusion = conclusion or run.get("status")
        elif conclusion in _RUN_SUCCESS:
            status = CHECK_SUCCESS
        else:
            status = CHECK_FAILURE
        return Check(
            name=str(run.get("name") or "check"), status=status, conclusion=conclusion
        )

    @staticmethod
    def _status_check(item: dict) -> Check:
        state = item.get("state")
        if state == "success":
            status = CHECK_SUCCESS
        elif state in _STATUS_FAILURE:
            status = CHECK_FAILURE
        else:
            status = CHECK_PENDING
        return Check(
            name=str(item.get("context") or "status"), status=status, conclusion=state
        )

    @staticmethod
    def _to_workflow_run(run: dict) -> WorkflowRun:
        status = run.get("status") or ""
        if status == "completed" and run.get("conclusion"):
            status = run["conclusion"]
        return WorkflowRun(
            id=int(run.get("id") or 0),
            name=str(run.get("name") or ""),
            workflow_id=posixpath.basename(str(run.get("path") or "").split("@", 1)[0]),
            display_title=str(run.get("display_title") or ""),
            run_number=int(run.get("run_number") or 0),
            event=str(run.get("event") or ""),
            status=str(status),
            head_branch=str(run.get("head_branch") or ""),
            head_sha=str(run.get("head_sha") or ""),
            url=str(run.get("html_url") or ""),
            created_at=run.get("created_at"),
            run_started_at=run.get("run_started_at"),
            updated_at=run.get("updated_at"),
        )

    @staticmethod
    def _actor(payload: dict) -> str:
        return str((payload.get("user") or {}).get("login") or "")


def _payload(response: Any) -> Any:
    if not getattr(response, "content", b""):
        return {}
    try:
        return response.json()
    except Exception:  # noqa: BLE001 - a body that is not JSON
        return {"message": getattr(response, "text", "") or ""}


def _reset_time(headers: dict[str, str]) -> str:
    if headers.get("retry-after", "").isdigit():
        return f"{headers['retry-after']} seconds"
    reset = headers.get("x-ratelimit-reset", "")
    if reset.isdigit():
        moment = datetime.fromtimestamp(int(reset), tz=UTC)
        return moment.isoformat()
    return "a while"


def _is_sha_race(exc: SourceControlError) -> bool:
    return exc.status == 409 or "sha" in str(exc).lower()


def _default_session() -> Any:
    import requests

    return requests.Session()
