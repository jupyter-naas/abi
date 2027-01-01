"""Secondary adapter of the source_control port for GitLab (gitlab.com and
self-managed), over its REST API (v4).

The adapter acts as one bot: one token with the ``api`` scope (a bot user's
personal access token, or a group access token). ABI IAM decides who may act,
so the adapter manages no GitLab accounts. The token goes in the
``PRIVATE-TOKEN`` header, only to the origin of ``api_url``; the adapter never
follows a redirect, and no error, log or repr holds a token.
"""

from __future__ import annotations

import base64
import posixpath
import re
import secrets
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlsplit

from naas_abi_core.services.source_control.names import repo_id_ok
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

PAGE = 100  # GitLab's largest page
MAX_LISTED = 1_000  # the most projects or merge requests a list reads
MAX_PAGES = 100  # a bound on any other list
MAX_REASON = 400  # the longest reason an error carries

# Merge request states -> normalized proposal states.
_PROPOSAL_STATES = {"opened": PROPOSAL_OPEN, "merged": PROPOSAL_MERGED}
# Normalized proposal list states -> GitLab's ``state`` filter.
_LIST_STATES = {
    "open": "opened",
    "opened": "opened",
    "closed": "closed",
    "merged": "merged",
    "all": "all",
}
# ``detailed_merge_status`` values (and the older ``merge_status`` ones, for a
# GitLab before 15.6) that change on their own while GitLab computes them:
# ``get_proposal`` reads again while it sees one.
_MERGE_STATUS_PENDING = {
    "unchecked",
    "checking",
    "preparing",
    "approvals_syncing",
    "cannot_be_merged_recheck",
}
MERGEABLE_READS = 3
MERGEABLE_PAUSE_SECONDS = 1.0
_NO_USERS = (
    "The GitLab adapter has one login (the token's) and no user accounts: it cannot "
    "act as a user"
)

# Job and pipeline states -> normalized check states.
_CHECK_PASSING = {"success"}
_CHECK_NOT_BLOCKING = {"skipped"}
_CHECK_FAILING = {"failed", "canceled", "canceling"}

# Protected branch: who may push (Maintainers) and merge (Developers).
_PUSH_LEVEL = 40
_MERGE_LEVEL = 30
# What a GitLab that can't change a protection's levels in place answers.
_CANT_CHANGE = (400, 403, 404, 405, 422)

# Port permission -> GitLab access level (members).
_ACCESS_LEVELS = {"read": 20, "write": 30, "admin": 40}
# Port permission -> project access token scope.
_TOKEN_SCOPES = {
    REPO_TOKEN_READ: "read_repository",
    REPO_TOKEN_WRITE: "write_repository",
}
# The git user name sent with a project access token: GitLab accepts any
# non-blank value.
REPO_TOKEN_USERNAME = "oauth2"

# Reviews: GitLab has no review object. A review that comments or requests
# changes is a note that ends with this marker (an HTML comment, which GitLab
# does not show); an approval is GitLab's own approval.
_REVIEW_MARK = "<!-- abi-review: {state} -->"
_REVIEW_MARK_RE = re.compile(
    r"\s*<!-- abi-review: (comment|changes_requested) -->\s*\Z", re.ASCII
)
_REVIEW_EVENTS = {
    "approve": REVIEW_APPROVED,
    "approved": REVIEW_APPROVED,
    "comment": REVIEW_COMMENT,
    "changes_requested": REVIEW_CHANGES_REQUESTED,
    "request_changes": REVIEW_CHANGES_REQUESTED,
}

# A commit write that raced another writer: the path appeared or went away
# between the read and the write.
_UPSERT_RACE = ("already exists", "doesn't exist", "does not exist")


_LOOPBACK = ("localhost", "127.0.0.1", "::1")


def api_url_problem(api_url: object) -> str | None:
    """Why ``api_url`` cannot be GitLab's API URL, or None: an https URL (http
    only on a loopback host, so the token never goes in clear text), with no
    credentials, query or fragment."""
    parts = urlsplit(str(api_url or "").strip())
    loopback = (parts.hostname or "") in _LOOPBACK
    if not parts.hostname or not (
        parts.scheme == "https" or (parts.scheme == "http" and loopback)
    ):
        return (
            "api_url must be an https URL (http only on a loopback host), "
            "such as https://gitlab.com/api/v4"
        )
    if parts.username or parts.password or parts.query or parts.fragment:
        return "api_url must hold no credentials, query or fragment"
    return None


def _words(value: Any) -> str:
    """GitLab's ``message`` on one line, whatever its shape: a string, a list
    of them, or an object of field to messages."""
    if isinstance(value, list):
        return "; ".join(filter(None, map(_words, value)))
    if isinstance(value, dict):
        return "; ".join(
            f"{key}: {said}" for key, item in value.items() if (said := _words(item))
        )
    return "" if value is None else str(value)


def _seg(value: object) -> str:
    """One URL path segment made from a request value: percent-encoded (a
    ``/`` in it too), never empty, ``.`` or ``..``."""
    text = str(value)
    if text in ("", ".", ".."):
        raise ValidationError(f"Invalid name: {text!r}")
    return quote(text, safe="")


def _file_seg(path: str) -> str:
    """A file path as GitLab wants it in a URL: one encoded segment. No part
    of it may be empty, ``.`` or ``..``."""
    inner = path.strip("/")
    parts = inner.split("/")
    if not inner or any(part in ("", ".", "..") for part in parts):
        raise ValidationError(f"Invalid path: {path!r}")
    return quote(inner, safe="")


def _query(**params: Any) -> str:
    """A query string of the values that are not None, each encoded."""
    pairs = [
        f"{key}={quote(str(value).lower() if isinstance(value, bool) else str(value), safe='')}"
        for key, value in params.items()
        if value is not None
    ]
    return f"?{'&'.join(pairs)}" if pairs else ""


def _with(path: str, **params: Any) -> str:
    """``path`` with more query values."""
    extra = _query(**params)
    if not extra:
        return path
    return f"{path}&{extra[1:]}" if "?" in path else f"{path}{extra}"


def _header(response: Any, name: str) -> str:
    headers = getattr(response, "headers", None) or {}
    value = headers.get(name)
    if value is None:
        value = headers.get(name.lower())
    return str(value or "").strip()


def _count_lines(patch: str) -> tuple[int, int]:
    """Lines added and removed in a unified diff text. GitLab's ``diff`` has
    no ``---``/``+++`` file header: such a line is a header only before the
    first ``@@`` (after it, ``--- x`` is a removed ``-- x``)."""
    added = removed = 0
    in_hunk = False
    for line in patch.splitlines():
        if line.startswith("@@"):
            in_hunk = True
        elif not in_hunk and line.startswith(("---", "+++")):
            continue
        elif line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return added, removed


class GitLabAdapter(ISourceControlAdapter):
    """Secondary adapter for GitLab over its REST API (v4), as one bot.

    ``session`` is injectable (anything with a ``requests``-style
    ``.request()``), so the adapter is unit-testable without a network.
    ``repo_id`` is the ``"owner/name"`` string: the project's full path, which
    the adapter sends URL-encoded as one segment. The owner can be a subgroup
    (``group/sub``, up to 20 segments): ``group/sub/app`` is
    ``/projects/group%2Fsub%2Fapp``.
    """

    nested_owners = True

    def __init__(
        self,
        *,
        api_url: str,
        token: str,
        group: str = "",
        repo_tokens: bool = False,
        timeout: int = 30,
        session: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        problem = api_url_problem(api_url)
        if problem:
            raise ValueError(problem)
        parts = urlsplit(api_url.strip())
        if not token or not token.strip():
            raise ValueError("token is required")
        self._api_url = f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"
        self._origin = f"{parts.scheme}://{parts.netloc}"
        self._token = token.strip()
        self._group = group.strip().strip("/")
        self._repo_tokens = repo_tokens
        self._timeout = timeout
        self._session = session if session is not None else _default_session()
        self._sleep = sleep
        self._bot: dict | None = None

    def __repr__(self) -> str:
        return (
            f"GitLabAdapter(api_url={self._api_url!r}, group={self._group!r}, "
            f"repo_tokens={self._repo_tokens!r})"
        )

    # -- HTTP plumbing ------------------------------------------------------

    def _mask(self, text: str, *tokens: str | None) -> str:
        for secret in (self._token, *tokens):
            if secret:
                text = text.replace(secret, "***")
        return text

    def _reason(self, response: Any, status: int, *tokens: str | None) -> str:
        """Why GitLab refused, on one line: its ``message``, else its
        ``error``, else the start of what came back. Never a token."""
        said = ""
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            said = _words(body.get("message")) or _words(body.get("error"))
        if not said:
            said = str(getattr(response, "text", "") or "")
        said = " ".join(self._mask(said, *tokens).split())
        return said[:MAX_REASON] or f"GitLab answered {status}"

    def _send(
        self, method: str, path: str, *, json: Any = None, token: str | None = None
    ) -> Any:
        if not path.startswith("/") or "#" in path:
            raise ValidationError("Invalid API path")
        url = f"{self._api_url}{path}"
        if not url.startswith(f"{self._origin}/"):
            raise ValidationError("Invalid API path")
        headers = {"PRIVATE-TOKEN": token or self._token, "Accept": "application/json"}
        if json is not None:
            headers["Content-Type"] = "application/json"
        return self._session.request(
            method,
            url,
            headers=headers,
            json=json,
            timeout=self._timeout,
            allow_redirects=False,
        )

    def _call(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        kind: str = "repo",
        token: str | None = None,
    ) -> tuple[Any, Any]:
        """One request: GitLab's answer (JSON, or {} when empty) and the
        response. Raises the typed error of a refusal; ``kind`` (repo, branch,
        proposal) names what a 404 did not find."""
        response = self._send(method, path, json=json, token=token)
        status = int(getattr(response, "status_code", 0) or 0)
        if 300 <= status < 400:
            raise SourceControlError(
                f"GitLab answered {status} (a redirect): the adapter does not "
                "follow it, so no token leaves the origin of api_url",
                status=status,
            )
        if status >= 400:
            self._refuse(response, status, kind, token)
        if method == "HEAD" or not getattr(response, "content", b""):
            return {}, response
        try:
            return response.json(), response
        except ValueError as exc:
            raise SourceControlError(
                f"GitLab answered {status} with something that is not JSON",
                status=status,
            ) from exc

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        return self._call(method, path, **kwargs)[0]

    def _refuse(self, response: Any, status: int, kind: str, token: str | None) -> None:
        reason = self._reason(response, status, token)
        if status == 401:
            # GitLab also answers 401 to a good token that may not do this:
            # ask who the token is, once, to tell the two apart.
            who = self._whoami()
            if who:
                raise AccessDeniedError(
                    f"GitLab refused this to {who}: {reason}", status=401
                )
            raise AccessDeniedError(f"GitLab refused the token: {reason}", status=401)
        if status == 403:
            raise AccessDeniedError(reason, status=status)
        if status == 404:
            if "project not found" in reason.lower() or kind == "repo":
                raise RepoNotFoundError(reason, status=status)
            if kind == "branch":
                raise BranchNotFoundError(reason, status=status)
            if kind == "proposal":
                raise ProposalNotFoundError(reason, status=status)
            raise RepoNotFoundError(reason, status=status)
        if status in (400, 422):
            raise ValidationError(reason, status=status)
        if status == 429:
            retry_after = _header(response, "Retry-After")
            error = SourceControlError(
                f"GitLab rate limit (429): {reason}"
                + (f"; retry after {retry_after} s" if retry_after else ""),
                status=429,
            )
            error.retry_after = retry_after or None  # type: ignore[attr-defined]
            raise error
        if status >= 500:
            raise SourceControlError(
                f"GitLab failed ({status}): {reason}", status=status
            )
        raise SourceControlError(f"GitLab refused ({status}): {reason}", status=status)

    def _whoami(self) -> str | None:
        """The bot's username, or None when GitLab refuses the token."""
        try:
            response = self._send("GET", "/user")
        except OSError:  # requests' errors are OSErrors
            return None
        if int(getattr(response, "status_code", 0) or 0) != 200:
            return None
        try:
            user = response.json()
        except ValueError:
            return None
        if isinstance(user, dict) and user.get("username"):
            self._bot = user
            return str(user["username"])
        return None

    def _bot_user(self) -> dict:
        if self._bot is None:
            user = self._request("GET", "/user")
            self._bot = user if isinstance(user, dict) else {}
        return self._bot

    def _pages(self, path: str, *, kind: str = "repo", most: int | None = None) -> list:
        """Every item of a list, page after page (``X-Next-Page``), at most
        ``most`` items (MAX_PAGES pages when None)."""
        items: list = []
        page = 1
        for _ in range(MAX_PAGES):
            body, response = self._call(
                "GET", _with(path, per_page=PAGE, page=page), kind=kind
            )
            listed = body if isinstance(body, list) else []
            items += listed
            if most is not None and len(items) >= most:
                return items[:most]
            following = _header(response, "X-Next-Page")
            if not following.isdigit() or int(following) <= page or not listed:
                break
            page = int(following)
        return items

    def _project(self, repo_id: str, tail: str = "") -> str:
        """The API path of a project (``/projects/{group%2Fsub%2Fname}``), then
        ``tail``, already encoded. The result stays under the project."""
        if not repo_id_ok(repo_id, nested=True):
            raise RepoNotFoundError(f"Repository {repo_id} not found")
        base = "/projects/" + "%2F".join(_seg(part) for part in repo_id.split("/"))
        path = f"{base}{tail}"
        route = path.split("?", 1)[0]
        if any(part in (".", "..") for part in route.split("/")) or not (
            posixpath.normpath(route) == base or route.startswith(f"{base}/")
        ):
            raise ValidationError(f"Invalid path in repository {repo_id}")
        return path

    def _mr(self, repo_id: str, number: int, tail: str = "") -> str:
        return self._project(repo_id, f"/merge_requests/{int(number)}{tail}")

    # -- Accounts: not managed ----------------------------------------------

    _NO_ACCOUNTS = (
        "the GitLab adapter acts as one bot: ABI does not manage GitLab "
        "accounts, and ABI IAM decides who may act"
    )

    def ensure_user(
        self,
        *,
        external_id: str,
        email: str,
        username: str,
        vouched_email: bool = False,
    ) -> str:
        raise NotImplementedError(f"ensure_user: {self._NO_ACCOUNTS}")

    def find_user(self, *, external_id: str) -> str | None:
        raise NotImplementedError(f"find_user: {self._NO_ACCOUNTS}")

    def mint_git_token(self, *, user_id: str, external_id: str | None = None) -> str:
        raise NotImplementedError(
            f"mint_git_token: {self._NO_ACCOUNTS}; use mint_repo_token "
            "(repo_tokens: true), or give the bot token through a secret grant"
        )

    def mint_revocable_git_token(
        self, *, user_id: str, external_id: str | None = None
    ) -> GitToken:
        raise NotImplementedError(
            f"mint_revocable_git_token: {self._NO_ACCOUNTS}; use mint_repo_token"
        )

    def revoke_git_token(
        self, *, user_id: str, name: str, external_id: str | None = None
    ) -> None:
        raise NotImplementedError(
            f"revoke_git_token: {self._NO_ACCOUNTS}; it mints no user token"
        )

    def list_git_tokens(
        self, *, user_id: str, external_id: str | None = None
    ) -> list[str]:
        raise NotImplementedError(f"list_git_tokens: {self._NO_ACCOUNTS}")

    def list_forge_users(self) -> list[ForgeUser]:
        raise NotImplementedError(f"list_forge_users: {self._NO_ACCOUNTS}")

    # -- Repositories --------------------------------------------------------

    def ensure_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        try:
            return self._to_repo(self._request("GET", self._project(f"{owner}/{name}")))
        except RepoNotFoundError:
            pass
        return self.create_repo(
            owner=owner, name=name, private=private, auto_init=auto_init
        )

    def create_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        self._project(f"{owner}/{name}")  # a valid id, or not found
        if self._group and not _in_group(owner, self._group):
            raise ValidationError(
                f"The adapter makes projects in {self._group} and its "
                f"subgroups only, not in {owner}"
            )
        # A group or subgroup by its full path, as one segment (grp%2Fsub).
        namespace = self._request("GET", f"/namespaces/{_seg(owner)}")
        try:
            created = self._request(
                "POST",
                "/projects",
                json={
                    "namespace_id": namespace.get("id"),
                    "path": name,
                    "name": name,
                    "visibility": "private" if private else "public",
                    "initialize_with_readme": bool(auto_init),
                },
            )
        except ValidationError as exc:
            # GitLab keys paths case-insensitively: a name taken in any case.
            if "has already been taken" in str(exc):
                raise RepoExistsError(
                    f"Repository {owner}/{name} exists", status=exc.status
                ) from None
            raise
        return self._to_repo(created)

    def list_repos(self) -> list[Repo]:
        # Projects of subgroups are in: their owner is the subgroup's path.
        if self._group:
            path = (
                f"/groups/{_seg(self._group)}/projects{_query(include_subgroups=True)}"
            )
        else:
            path = f"/projects{_query(membership=True, min_access_level=30)}"
        repos = [
            self._to_repo(p)
            for p in self._pages(path, most=MAX_LISTED)
            if isinstance(p, dict)
        ]
        # A path with no repository id (an empty or odd segment) is left out.
        return [r for r in repos if repo_id_ok(f"{r.owner}/{r.name}", nested=True)]

    def present_name(self, *, repo_id: str) -> str:
        path = self._project(repo_id)
        response = self._send("GET", path)
        if int(getattr(response, "status_code", 0) or 0) == 301:
            # The old path of a project gives a redirect to the project by its
            # number. Only that number is taken of it: the token stays at ``api_url``.
            headers = {
                str(k).lower(): str(v)
                for k, v in dict(getattr(response, "headers", None) or {}).items()
            }
            moved = re.search(r"/projects/([0-9]{1,18})$", headers.get("location", ""))
            if moved is None:
                raise SourceControlError("GitLab did not say where the project is now")
            path = f"/projects/{moved[1]}"
        now = str(self._request("GET", path).get("path_with_namespace") or "")
        if not repo_id_ok(now, nested=True):
            raise SourceControlError(f"GitLab did not name the repository {repo_id}")
        return now

    def delete_repo(self, *, repo_id: str) -> None:
        # gitlab.com can keep the project "marked for deletion" for some days.
        self._request("DELETE", self._project(repo_id))

    def add_collaborator(
        self, *, repo_id: str, username: str, permission: str = "write"
    ) -> None:
        level = _ACCESS_LEVELS.get(permission)
        if level is None:
            raise ValidationError(f"Unknown permission: {permission!r}")
        members = self._project(repo_id, "/members")
        user_id = self._user_id(username)
        try:
            self._request(
                "POST", members, json={"user_id": user_id, "access_level": level}
            )
        except SourceControlError as exc:
            if exc.status != 409:  # a member already: change the level
                raise
            self._request(
                "PUT", f"{members}/{int(user_id)}", json={"access_level": level}
            )

    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        # The project's own membership. One that comes from a group is the
        # group's: ``list_collaborators`` still names it.
        try:
            user_id = self._user_id(username)
        except ValidationError:  # GitLab does not have the user: no access either
            self._request("GET", self._project(repo_id))
            return
        try:
            self._request(
                "DELETE", f"{self._project(repo_id, '/members')}/{int(user_id)}"
            )
        except SourceControlError as exc:
            if exc.status != 404:
                raise
            self._request("GET", self._project(repo_id))  # a missing project says so

    def list_collaborators(self, *, repo_id: str) -> list[Collaborator]:
        # ``/members/all``: the members that groups give the project too, each
        # group once more.
        found: dict[str, tuple[str, int]] = {}
        members = self._pages(self._project(repo_id, "/members/all"))
        if len(members) >= MAX_PAGES * PAGE:
            raise SourceControlError(f"{repo_id} has too many members to list")
        for member in members:
            name = str(member.get("username") or "")
            level = int(member.get("access_level") or 0)
            if name and level > found.get(name.lower(), ("", 0))[1]:
                found[name.lower()] = (name, level)
        return [
            Collaborator(
                name,
                "admin" if level >= 40 else "write" if level >= 30 else "read",
            )
            for name, level in found.values()
        ]

    def _user_id(self, username: str) -> int:
        found = self._request("GET", f"/users{_query(username=username)}")
        for user in found if isinstance(found, list) else []:
            if str(user.get("username", "")).lower() == username.lower():
                return int(user["id"])
        raise ValidationError(f"GitLab has no user {username}")

    # -- Files ---------------------------------------------------------------

    def _default_branch(self, repo_id: str) -> str:
        project = self._request("GET", self._project(repo_id))
        branch = project.get("default_branch") if isinstance(project, dict) else None
        if not branch:
            raise ValidationError(f"Repository {repo_id} has no default branch")
        return str(branch)

    def list_contents(
        self, *, repo_id: str, path: str = "", ref: str | None = None
    ) -> list[ContentEntry]:
        inner = path.strip("/")
        tree = self._project(
            repo_id, f"/repository/tree{_query(path=inner or None, ref=ref)}"
        )
        entries = [
            ContentEntry(
                name=str(e.get("name", "")),
                path=str(e.get("path", "")),
                type={"tree": "dir", "commit": "submodule"}.get(
                    str(e.get("type")), "file"
                ),
                size=0,
            )
            for e in self._pages(tree)
            if isinstance(e, dict)
        ]
        return sorted(entries, key=lambda x: (x.type != "dir", x.name.lower()))

    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent:
        at = ref or self._default_branch(repo_id)
        result = self._request(
            "GET",
            self._project(
                repo_id, f"/repository/files/{_file_seg(path)}{_query(ref=at)}"
            ),
        )
        raw = result.get("content") or ""
        text: str | None = None
        is_binary = False
        data: bytes | None = None
        if result.get("encoding") == "base64":
            data = base64.b64decode(raw) if raw else b""
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                is_binary = True
        else:
            text = str(raw)
            data = text.encode("utf-8")
        clean = path.strip("/")
        return FileContent(
            path=str(result.get("file_path") or clean),
            name=str(result.get("file_name") or clean.rsplit("/", 1)[-1]),
            size=int(result.get("size", 0) or 0),
            text=text,
            is_binary=is_binary,
            data=data,
        )

    def _exists(self, repo_id: str, path: str, branch: str) -> bool:
        try:
            self._request(
                "HEAD",
                self._project(
                    repo_id, f"/repository/files/{_file_seg(path)}{_query(ref=branch)}"
                ),
            )
        except SourceControlError as exc:
            if exc.status == 404:
                return False
            raise
        return True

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
        return self.upsert_files(
            repo_id=repo_id,
            files=[FileWrite(path=path, content=content)],
            message=message,
            branch=branch,
            author_name=author_name,
            author_email=author_email,
        )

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
        if expected_head is not None:
            # GitLab's commits API has no compare-and-swap on a branch's head.
            # Refused, never written unconditionally.
            raise NotImplementedError(
                "A conditional write (expected_head) is not supported by the"
                " gitlab adapter"
            )
        try:
            return self._commit(
                repo_id, writes, message, branch, author_name, author_email
            )
        except ValidationError as exc:
            # Another writer added or removed a path meanwhile: read again, once.
            if not any(marker in str(exc).lower() for marker in _UPSERT_RACE):
                raise
        return self._commit(repo_id, writes, message, branch, author_name, author_email)

    def _commit(
        self,
        repo_id: str,
        writes: Sequence[FileWrite],
        message: str,
        branch: str,
        author_name: str | None,
        author_email: str | None,
    ) -> Commit:
        actions: list[dict[str, Any]] = []
        for item in writes:
            path = item.path.strip("/")
            _file_seg(path)
            exists = self._exists(repo_id, path, branch)
            if item.delete:
                if exists:  # a delete of a missing path is no write
                    actions.append({"action": "delete", "file_path": path})
                continue
            raw = (
                item.content
                if isinstance(item.content, bytes)
                else item.content.encode("utf-8")
            )
            actions.append(
                {
                    "action": "update" if exists else "create",
                    "file_path": path,
                    "content": base64.b64encode(raw).decode("ascii"),
                    "encoding": "base64",
                }
            )
        if not actions:
            raise ValidationError("upsert_files: nothing to change")
        payload: dict[str, Any] = {
            "branch": branch,
            "commit_message": message,
            "actions": actions,
        }
        if author_name and author_email:
            payload["author_name"] = author_name
            payload["author_email"] = author_email
        result = self._request(
            "POST", self._project(repo_id, "/repository/commits"), json=payload
        )
        return self._to_commit(result)

    # -- Commits and branches ------------------------------------------------

    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        limit = max(1, int(limit))
        path = self._project(repo_id, f"/repository/commits{_query(ref_name=ref)}")
        if limit <= PAGE:
            result = self._request("GET", _with(path, per_page=limit))
            items = result if isinstance(result, list) else []
        else:
            items = self._pages(path, most=limit)
        return [self._to_commit(c) for c in items[:limit]]

    def list_branches(self, *, repo_id: str) -> list[Branch]:
        items = self._pages(self._project(repo_id, "/repository/branches"))
        return [self._to_branch(b) for b in items]

    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        try:
            branch = self._request(
                "POST",
                self._project(
                    repo_id, f"/repository/branches{_query(branch=name, ref=from_ref)}"
                ),
            )
        except ValidationError as exc:
            if "already exists" in str(exc).lower():
                raise BranchNameConflictError(str(exc), status=exc.status) from None
            raise
        return self._to_branch(branch)

    def delete_branch(self, *, repo_id: str, name: str) -> None:
        self._request(
            "DELETE",
            self._project(repo_id, f"/repository/branches/{_seg(name)}"),
            kind="branch",
        )

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        try:
            compare = self._request(
                "GET",
                self._project(
                    repo_id,
                    f"/repository/compare{_query(**{'from': base, 'to': head})}",
                ),
                kind="ref",
            )
        except RepoNotFoundError as exc:
            if "project not found" in str(exc).lower():
                raise
            # A 404 for a ref the project does not have: the project says
            # whether it is there at all.
            self._request("GET", self._project(repo_id))
            raise ValidationError(
                f"Unknown commit in {repo_id}: {base}...{head}", status=404
            ) from None
        diffs = compare.get("diffs", []) if isinstance(compare, dict) else []
        return Diff(
            files=tuple(self._to_diff_file(d) for d in diffs if isinstance(d, dict)),
            # GitLab names its diff overflow `compare_timeout`: the comparison
            # went past the diff limits or timed out, so files may be missing.
            truncated=bool(
                compare.get("compare_timeout") if isinstance(compare, dict) else False
            ),
        )

    # -- Proposals (merge requests) ------------------------------------------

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
        payload: dict[str, Any] = {
            "source_branch": source_branch,
            "target_branch": target_branch,
            "title": title,
            "description": body,
        }
        if reviewers:
            payload["reviewer_ids"] = [self._user_id(name) for name in reviewers]
        try:
            created = self._request(
                "POST", self._project(repo_id, "/merge_requests"), json=payload
            )
        except SourceControlError as exc:
            if exc.status != 409:
                raise
            # GitLab keeps one open merge request per source and target.
            found = self._request(
                "GET",
                self._project(
                    repo_id,
                    "/merge_requests"
                    + _query(
                        source_branch=source_branch,
                        target_branch=target_branch,
                        state="opened",
                    ),
                ),
            )
            if not isinstance(found, list) or not found:
                raise
            created = found[0]
        return self._to_proposal(created)

    def list_proposals(self, *, repo_id: str, state: str = "open") -> list[Proposal]:
        gitlab_state = _LIST_STATES.get(state.lower())
        if gitlab_state is None:
            raise ValidationError(f"Unknown proposal state: {state!r}")
        items = self._pages(
            self._project(repo_id, f"/merge_requests{_query(state=gitlab_state)}"),
            most=MAX_LISTED,
        )
        return [self._to_proposal(mr) for mr in items]

    def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
        mr = self._request("GET", self._mr(repo_id, number), kind="proposal")
        reads = 1
        while (
            not mr.get("has_conflicts")
            and _merge_status(mr) in _MERGE_STATUS_PENDING
            and mr.get("state") == "opened"
            and reads <= MERGEABLE_READS
        ):
            self._sleep(MERGEABLE_PAUSE_SECONDS)
            mr = self._request("GET", self._mr(repo_id, number), kind="proposal")
            reads += 1
        approvals = len(self._approved_by(repo_id, number))
        return self._to_proposal(mr, approvals)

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
        # PUT …/merge_requests/{iid}: state_event, target_branch, title,
        # description. The rule of every adapter (proposal_update_steps) and the
        # target branch are checked before anything is sent.
        name = f"Merge request !{int(number)}"
        mr = self._request("GET", self._mr(repo_id, number), kind="proposal")
        if mr.get("state") == "locked":
            # GitLab locks a merge request while it merges it.
            raise ValidationError(f"{name} is locked: it is being merged")
        opened = mr.get("state") == "opened"
        steps = proposal_update_steps(
            name=name,
            current=_PROPOSAL_STATES.get(str(mr.get("state", "")), PROPOSAL_CLOSED),
            source_branch=str(mr.get("source_branch", "")),
            state=state,
            target_branch=target_branch,
        )
        if target_branch is not None:
            try:
                self._request(
                    "GET",
                    self._project(
                        repo_id, f"/repository/branches/{_seg(target_branch)}"
                    ),
                    kind="branch",
                )
            except BranchNotFoundError:
                raise ValidationError(
                    f"{repo_id} has no branch {target_branch}", status=404
                ) from None
        first: dict[str, Any] = {}
        if state == PROPOSAL_CLOSED and opened:
            first["state_event"] = "close"
        elif state == PROPOSAL_OPEN and not opened:
            first["state_event"] = "reopen"
        # Else it has the state asked: GitLab takes no empty update.
        if title is not None:
            first["title"] = title
        if body is not None:
            first["description"] = body
        second = {} if target_branch is None else {"target_branch": target_branch}
        for payload in [first, second] if steps == 2 else [{**first, **second}]:
            if not payload:
                continue
            try:
                mr = self._request(
                    "PUT", self._mr(repo_id, number), json=payload, kind="proposal"
                )
            except AccessDeniedError:
                raise
            except SourceControlError as exc:
                # 409: another open merge request from this source branch.
                if exc.status == 409:
                    raise ValidationError(str(exc), status=409) from None
                raise
        return self._to_proposal(mr, len(self._approved_by(repo_id, number)))

    def _approved_by(self, repo_id: str, number: int) -> list[dict]:
        result = self._request(
            "GET", self._mr(repo_id, number, "/approvals"), kind="proposal"
        )
        entries = result.get("approved_by", []) if isinstance(result, dict) else []
        return [e for e in entries if isinstance(e, dict)]

    def get_proposal_diff(self, *, repo_id: str, number: int) -> Diff:
        diffs = self._pages(self._mr(repo_id, number, "/diffs"), kind="proposal")
        return Diff(
            files=tuple(self._to_diff_file(d) for d in diffs if isinstance(d, dict))
        )

    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        items = self._pages(self._mr(repo_id, number, "/commits"), kind="proposal")
        return [self._to_commit(c) for c in reversed(items)]  # newest last

    def _notes(self, repo_id: str, number: int) -> list[dict]:
        discussions = self._pages(
            self._mr(repo_id, number, "/discussions"), kind="proposal"
        )
        notes: list[dict] = []
        for discussion in discussions:
            for note in (discussion or {}).get("notes", []) or []:
                if isinstance(note, dict) and not note.get("system"):
                    notes.append(note)
        return notes

    def list_comments(self, *, repo_id: str, number: int) -> list[Comment]:
        # The notes of reviews are reviews (list_reviews), not comments.
        return [
            self._to_comment(note)
            for note in self._notes(repo_id, number)
            if not _REVIEW_MARK_RE.search(str(note.get("body") or ""))
        ]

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
            note = self._request(
                "POST",
                self._mr(repo_id, number, "/notes"),
                json={"body": body},
                kind="proposal",
            )
            return self._to_comment(note)
        if line is None:
            raise ValidationError("A comment on a file needs a line on GitLab")
        clean = path.strip("/")
        mr = self._request("GET", self._mr(repo_id, number), kind="proposal")
        refs = mr.get("diff_refs") or {}
        if not refs.get("head_sha"):
            raise ValidationError(f"Merge request !{int(number)} has no diff yet")
        discussion = self._request(
            "POST",
            self._mr(repo_id, number, "/discussions"),
            json={
                "body": body,
                "position": {
                    "position_type": "text",
                    "base_sha": refs.get("base_sha"),
                    "start_sha": refs.get("start_sha"),
                    "head_sha": refs.get("head_sha"),
                    "old_path": clean,
                    "new_path": clean,
                    "new_line": int(line),
                },
            },
            kind="proposal",
        )
        notes = discussion.get("notes") or [{}]
        return self._to_comment(notes[0])

    def list_reviews(self, *, repo_id: str, number: int) -> list[Review]:
        reviews = [
            Review(
                id=f"approval-{(entry.get('user') or {}).get('id', '')}",
                state=REVIEW_APPROVED,
                body="",
                author=str((entry.get("user") or {}).get("username", "")),
                submitted_at=entry.get("approved_at"),
            )
            for entry in self._approved_by(repo_id, number)
        ]
        for note in self._notes(repo_id, number):
            body = str(note.get("body") or "")
            mark = _REVIEW_MARK_RE.search(body)
            if mark:
                reviews.append(
                    Review(
                        id=str(note.get("id", "")),
                        state=mark.group(1),
                        body=body[: mark.start()],
                        author=self._author(note),
                        submitted_at=note.get("created_at"),
                    )
                )
        return reviews

    def submit_review(
        self, *, repo_id: str, number: int, event: str, body: str = ""
    ) -> Review:
        state = _REVIEW_EVENTS.get(event.lower())
        if state is None:
            raise ValidationError(f"Unknown review event: {event!r}")
        if state == REVIEW_APPROVED:
            bot = self._bot_user()
            approval = Review(
                id=f"approval-{bot.get('id', '')}",
                state=REVIEW_APPROVED,
                body=body,
                author=str(bot.get("username", "")),
            )
            approvers = {
                (e.get("user") or {}).get("id")
                for e in self._approved_by(repo_id, number)
            }
            if bot.get("id") is not None and bot.get("id") in approvers:
                # Approved already (a retry): GitLab would answer 401 to a
                # second approve. Nothing is sent again.
                return approval
            self._request(
                "POST", self._mr(repo_id, number, "/approve"), kind="proposal"
            )
            if body:  # only once the approval is in: no note for a refusal
                self._request(
                    "POST",
                    self._mr(repo_id, number, "/notes"),
                    json={"body": body},
                    kind="proposal",
                )
            return approval
        mark = _REVIEW_MARK.format(state=state)
        note = self._request(
            "POST",
            self._mr(repo_id, number, "/notes"),
            json={"body": f"{body}\n\n{mark}" if body else mark},
            kind="proposal",
        )
        if state == REVIEW_CHANGES_REQUESTED:
            bot_id = self._bot_user().get("id")
            approvers = {
                (e.get("user") or {}).get("id")
                for e in self._approved_by(repo_id, number)
            }
            if bot_id is not None and bot_id in approvers:
                self._request(
                    "POST", self._mr(repo_id, number, "/unapprove"), kind="proposal"
                )
        return Review(
            id=str(note.get("id", "")),
            state=state,
            body=body,
            author=self._author(note),
            submitted_at=note.get("created_at"),
        )

    # -- Checks and pipelines ------------------------------------------------

    def list_checks(self, *, repo_id: str, number: int) -> list[Check]:
        mr = self._request("GET", self._mr(repo_id, number), kind="proposal")
        pipeline = mr.get("head_pipeline") or {}
        if not pipeline.get("id"):
            return []
        jobs = [
            j
            for j in self._pages(
                self._project(repo_id, f"/pipelines/{int(pipeline['id'])}/jobs")
            )
            if isinstance(j, dict)
        ]
        status = str(pipeline.get("status") or "")
        pipeline_check = Check(
            name="pipeline", status=_check_state(status), conclusion=status or None
        )
        if not jobs:
            return [pipeline_check]
        checks = [
            Check(
                name=str(job.get("name", "")),
                status=_check_state(
                    str(job.get("status") or ""), bool(job.get("allow_failure"))
                ),
                conclusion=str(job.get("status") or "") or None,
            )
            for job in jobs
        ]
        # The jobs list leaves out bridge (trigger) jobs: a pipeline that
        # failed with only green jobs failed in one of them.
        if pipeline_check.status == CHECK_FAILURE and not any(
            c.status == CHECK_FAILURE for c in checks
        ):
            checks.append(pipeline_check)
        return checks

    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        per_page = min(max(1, int(limit)), PAGE)
        result = self._request(
            "GET", self._project(repo_id, f"/pipelines{_query(per_page=per_page)}")
        )
        items = result if isinstance(result, list) else []
        return [self._to_workflow_run(p) for p in items if isinstance(p, dict)]

    def set_branch_protection(
        self,
        *,
        repo_id: str,
        branch: str,
        required_approvals: int | None = None,
        required_checks: list[str] | None = None,
        service_only: bool = False,
    ) -> None:
        rule = self._protect(repo_id, branch, service_only)
        if required_checks:
            # GitLab cannot require named checks: a merge waits for the
            # pipeline to succeed, project-wide.
            self._request(
                "PUT",
                self._project(repo_id),
                json={"only_allow_merge_if_pipeline_succeeds": True},
            )
        if required_approvals is not None:
            self._set_approval_rule(
                repo_id, branch, max(0, int(required_approvals)), rule.get("id")
            )
        if service_only:
            self._no_wider_rule(repo_id, branch)

    def _protect(self, repo_id: str, branch: str, service_only: bool = False) -> dict:
        """The branch protected with push 40 (Maintainers) and merge 30
        (Developers), or merge 40 with ``service_only``: ABI gives people and
        repository tokens Developer at most, so only its own account and the
        project's Maintainers pass (GitLab names one account only on Premium).
        A level that is stricter stays, and so does a protection that lets in
        nobody else.

        The levels change in place: the approval rules and all else that names
        the protection stay on it, and the branch is never open. A GitLab that
        can't do that (an older one) gets the protection replaced, and put back
        when it refuses the new one; never one with a part that would be lost."""
        protected = self._project(repo_id, "/protected_branches")
        one = f"{protected}/{_seg(branch)}"
        merge = _PUSH_LEVEL if service_only else _MERGE_LEVEL
        try:
            old = self._request("GET", one, kind="branch")
        except BranchNotFoundError:
            payload: dict[str, Any] = {
                "name": branch,
                "push_access_level": _PUSH_LEVEL,
                "merge_access_level": merge,
            }
            return self._request("POST", protected, json=payload)
        if not self._opens(old, merge, service_only):
            return old
        try:
            self._request(
                "PATCH",
                one,
                json={
                    "allow_force_push": False,
                    "allowed_to_push": self._changes(
                        old.get("push_access_levels"), _PUSH_LEVEL, service_only
                    ),
                    "allowed_to_merge": self._changes(
                        old.get("merge_access_levels"), merge, service_only
                    ),
                },
                kind="branch",
            )
            old = self._request("GET", one, kind="branch")
            if not self._opens(old, merge, service_only):
                return old
            refusal = SourceControlError(
                f"GitLab did not change who may push to {branch} or merge into it"
            )
        except SourceControlError as exc:
            if exc.status not in _CANT_CHANGE:
                raise
            refusal = exc
        if _of_premium(old) or self._has_approval_rules(repo_id, old.get("id")):
            raise refusal
        payload = {
            "name": branch,
            "push_access_level": _raised(old.get("push_access_levels"), _PUSH_LEVEL),
            "merge_access_level": _raised(old.get("merge_access_levels"), merge),
        }
        self._request("DELETE", one, kind="branch")
        try:
            return self._request("POST", protected, json=payload)
        except (SourceControlError, OSError):
            self._restore_protection(repo_id, branch, old)
            raise

    def _open_entries(
        self, entries: Any, floor: int, service_only: bool
    ) -> list[dict[str, Any]]:
        """The entries of an access list that let in a role below ``floor``,
        or, with ``service_only``, a person, a group or a key by name: anybody
        but this adapter's own account."""

        def opens(entry: dict) -> bool:
            if not _named(entry):
                return _strictness(entry.get("access_level")) < _strictness(floor)
            return service_only and not (
                entry.get("user_id") is not None
                and entry["user_id"] == self._bot_user().get("id")
            )

        return [e for e in entries or [] if isinstance(e, dict) and opens(e)]

    def _opens(self, protection: dict, merge: int, service_only: bool) -> bool:
        """Whether a protection lets in who must not push or merge."""
        return bool(
            protection.get("allow_force_push")
            or self._open_entries(
                protection.get("push_access_levels"), _PUSH_LEVEL, service_only
            )
            or self._open_entries(
                protection.get("merge_access_levels"), merge, service_only
            )
        )

    def _changes(self, entries: Any, floor: int, service_only: bool) -> list[dict]:
        """What takes the entries that open the branch out of an access list.
        A list that would be empty gets ``floor``, or this adapter's own
        account when the list held names only: ``floor`` would let in more."""
        out = self._open_entries(entries, floor, service_only)
        changes: list[dict] = [{"id": e.get("id"), "_destroy": True} for e in out]
        if out and len(out) == len(entries):
            if all(_named(e) for e in out):
                changes.append({"user_id": self._bot_user().get("id")})
            else:
                changes.append({"access_level": floor})
        return changes

    def _has_approval_rules(self, repo_id: str, protected_id: Any) -> bool:
        """Whether an approval rule names this protection; never on a GitLab
        without approval rules."""
        try:
            rules = list(self._pages(self._project(repo_id, "/approval_rules")))
        except (AccessDeniedError, RepoNotFoundError) as exc:
            if not _license_refusal(exc):
                raise
            return False
        return any(
            protected_id in _ids(r.get("protected_branches"))
            for r in rules
            if isinstance(r, dict)
        )

    def _no_wider_rule(self, repo_id: str, branch: str) -> None:
        """GitLab applies the most permissive of the rules that hold a branch:
        a pattern (`release/*`), or a rule of the group, that lets others in
        opens it beside its own protection. It is somebody's rule for other
        branches too, so it is named, not changed."""
        for rule in self._pages(self._project(repo_id, "/protected_branches")):
            if not isinstance(rule, dict) or not _holds(rule.get("name"), branch):
                continue
            if self._opens(rule, _PUSH_LEVEL, True):
                raise SourceControlError(
                    f"GitLab's rule {rule.get('name')} holds {branch} too and lets "
                    "others push or merge there, and GitLab applies the most "
                    "permissive rule: change that rule on GitLab"
                )

    def _restore_protection(self, repo_id: str, branch: str, old: dict) -> None:
        """One try to put back the protection that was there."""
        payload = {
            "name": branch,
            "push_access_level": _raised(old.get("push_access_levels"), _MERGE_LEVEL),
            "merge_access_level": _raised(old.get("merge_access_levels"), _MERGE_LEVEL),
            "allow_force_push": bool(old.get("allow_force_push")),
        }
        try:
            self._request(
                "POST", self._project(repo_id, "/protected_branches"), json=payload
            )
        except (SourceControlError, OSError):
            pass  # the first error is the one the caller gets

    def _set_approval_rule(
        self, repo_id: str, branch: str, count: int, protected_id: Any
    ) -> None:
        """The approval rule ``abi <branch>``: ``count`` approvals on the
        protected branch, or no rule when ``count`` is 0."""
        rules = self._project(repo_id, "/approval_rules")
        name = f"abi {branch}"
        try:
            existing = self._request("GET", rules)
        except (AccessDeniedError, RepoNotFoundError) as exc:
            if not _license_refusal(exc):
                raise
            if count == 0:
                return  # no approval rules on this GitLab: none to remove
            raise _premium_needed(exc) from None
        found = next(
            (
                r
                for r in (existing if isinstance(existing, list) else [])
                if isinstance(r, dict) and r.get("name") == name
            ),
            None,
        )
        try:
            if count == 0:
                if found is not None:
                    self._request("DELETE", f"{rules}/{int(found['id'])}")
                return
            payload: dict[str, Any] = {"name": name, "approvals_required": count}
            if protected_id is not None:
                # Always on the branch's protection as it is now: the DELETE
                # of an older protection unlinked the rule from its branch.
                payload["protected_branch_ids"] = [protected_id]
            if found is not None:
                self._request("PUT", f"{rules}/{int(found['id'])}", json=payload)
            else:
                self._request("POST", rules, json=payload)
        except (AccessDeniedError, RepoNotFoundError) as exc:
            if not _license_refusal(exc):
                raise
            raise _premium_needed(exc) from None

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
        if method not in ("merge", "squash", "rebase"):
            raise ValidationError(f"Unknown merge method: {method!r}")
        mr = self._request("GET", self._mr(repo_id, number), kind="proposal")
        if mr.get("state") != "opened":
            raise MergeBlockedError(
                f"Merge request !{int(number)} is {mr.get('state') or 'not open'}"
            )
        check_target(repo_id, number, str(mr.get("target_branch") or ""), target_branch)
        head = str(mr.get("sha") or "").lower()
        if head_sha is not None and head != head_sha.lower():
            raise ProposalHeadChangedError(
                f"Merge request !{int(number)}'s head is {head[:12]}, not {head_sha[:12]}"
            )
        payload: dict[str, Any] = {}
        if head_sha is not None:
            payload["sha"] = head_sha  # GitLab merges only while this is the head
        if method == "squash":
            payload["squash"] = True
        # "merge" and "rebase" use the project's merge method.
        try:
            merged = self._request(
                "PUT",
                self._mr(repo_id, number, "/merge"),
                json=payload,
                kind="proposal",
            )
        except AccessDeniedError:
            raise
        except SourceControlError as exc:
            text = str(exc)
            if exc.status == 409 and "sha does not match" in text.lower():
                raise ProposalHeadChangedError(text, status=409) from None
            if exc.status == 406 or (
                exc.status == 422 and "cannot be merged" in text.lower()
            ):
                raise MergeConflictError(text, status=exc.status) from None
            if exc.status == 405:
                status = mr.get("detailed_merge_status") or "unknown"
                raise MergeBlockedError(
                    f"GitLab refused the merge ({text}); detailed_merge_status: {status}",
                    status=405,
                ) from None
            raise
        if isinstance(merged, dict) and merged.get("state") != "merged":
            for _ in range(MERGEABLE_READS):
                self._sleep(MERGEABLE_PAUSE_SECONDS)
                merged = self._request(
                    "GET", self._mr(repo_id, number), kind="proposal"
                )
                if merged.get("state") == "merged":
                    break
        done = isinstance(merged, dict) and merged.get("state") == "merged"
        sha = (
            (
                merged.get("merge_commit_sha")
                or merged.get("squash_commit_sha")
                or merged.get("sha")
            )
            if isinstance(merged, dict)
            else None
        )
        return MergeResult(merged=done, sha=sha or None, message=None)

    # -- Repository tokens ---------------------------------------------------

    def mint_repo_token(
        self, *, repo_id: str, permission: str = "write", ttl_seconds: int = 3600
    ) -> RepoToken:
        if not self._repo_tokens:
            raise NotImplementedError(
                "mint_repo_token needs repo_tokens: true: project access tokens "
                "need GitLab Premium or Ultimate on gitlab.com (any license on a "
                "self-managed GitLab); give the bot token to the sandbox through "
                "a secret grant instead"
            )
        scope = _TOKEN_SCOPES.get(permission)
        if scope is None:
            raise ValidationError(f"Unknown permission: {permission!r}")
        # GitLab counts in days, and a token stops at midnight UTC at the start
        # of its expires_at date: the day after the asked end keeps it alive
        # at least ttl_seconds.
        end = datetime.now(UTC) + timedelta(seconds=max(0, int(ttl_seconds)))
        expires = end.date() + timedelta(days=1)
        created = self._request(
            "POST",
            self._project(repo_id, "/access_tokens"),
            json={
                "name": f"abi-{secrets.token_hex(6)}",
                "scopes": [scope],
                "access_level": 30,
                "expires_at": expires.isoformat(),
            },
        )
        value = str(created.get("token") or "")
        if not value:
            raise SourceControlError("GitLab gave no token")
        day = str(created.get("expires_at") or expires.isoformat())
        try:
            expires_at = (
                datetime.fromisoformat(day[:10]).replace(tzinfo=UTC).isoformat()
            )
        except ValueError:
            expires_at = None
        return RepoToken(
            token=value,
            username=REPO_TOKEN_USERNAME,
            expires_at=expires_at,
            permission=permission,
        )

    def revoke_repo_token(self, *, repo_id: str, token: str) -> None:
        if not self._repo_tokens:
            raise NotImplementedError(
                "revoke_repo_token needs repo_tokens: true: without it the "
                "adapter mints no repository token"
            )
        self._project(repo_id)
        if not token or token.strip() == self._token:
            return  # the bot's own token is no repository token
        # Which token is it? 401: expired or revoked already, nothing to do.
        response = self._send("GET", "/personal_access_tokens/self", token=token)
        status = int(getattr(response, "status_code", 0) or 0)
        if status in (401, 403, 404):
            return
        if status != 200:
            self._refuse(response, status, "repo", token)
        try:
            found = response.json()
            token_id = int(found["id"])
        except (KeyError, TypeError, ValueError):
            return
        # Only a token of this project: the bot asks the project for it.
        try:
            self._request(
                "GET",
                self._project(repo_id, f"/access_tokens/{token_id}"),
                kind="token",
            )
        except SourceControlError as exc:
            if exc.status == 404:
                return
            raise
        response = self._send("DELETE", "/personal_access_tokens/self", token=token)
        status = int(getattr(response, "status_code", 0) or 0)
        if status < 400 or status in (401, 404):
            return
        self._refuse(response, status, "repo", token)

    # -- mappers -------------------------------------------------------------

    @staticmethod
    def _to_repo(project: dict) -> Repo:
        full = str(project.get("path_with_namespace") or "")
        owner = str(
            (project.get("namespace") or {}).get("full_path") or full.rpartition("/")[0]
        )
        return Repo(
            id=str(project.get("id", "")),
            name=str(project.get("path") or full.rpartition("/")[2]),
            owner=owner,
            default_branch=str(project.get("default_branch") or ""),
            clone_url=str(project.get("http_url_to_repo") or ""),
            html_url=str(project.get("web_url") or ""),
            description=str(project.get("description") or ""),
            private=project.get("visibility", "private") != "public",
            empty=bool(project.get("empty_repo", False)),
            updated_at=project.get("last_activity_at") or project.get("updated_at"),
        )

    @staticmethod
    def _to_branch(branch: dict) -> Branch:
        return Branch(
            name=str(branch.get("name", "")),
            commit_sha=str((branch.get("commit") or {}).get("id", "")),
            protected=bool(branch.get("protected", False)),
        )

    @staticmethod
    def _to_commit(commit: dict) -> Commit:
        message = str(commit.get("title") or commit.get("message") or "")
        return Commit(
            sha=str(commit.get("id", "")),
            message=message.split("\n", 1)[0],
            author=str(commit.get("author_name", "")),
            date=commit.get("authored_date") or commit.get("created_at"),
        )

    @staticmethod
    def _to_diff_file(diff: dict) -> DiffFile:
        patch = str(diff.get("diff") or "")
        added, removed = _count_lines(patch)
        if diff.get("new_file"):
            status = "added"
        elif diff.get("deleted_file"):
            status = "deleted"
        elif diff.get("renamed_file"):
            status = "renamed"
        else:
            status = "modified"
        new, old = diff.get("new_path"), diff.get("old_path")
        return DiffFile(
            path=str(new or old or ""),
            status=status,
            additions=added,
            deletions=removed,
            patch=patch or None,
            old_path=old if diff.get("renamed_file") else None,
        )

    @classmethod
    def _to_proposal(cls, mr: dict, approvals: int = 0) -> Proposal:
        if mr.get("has_conflicts"):
            mergeable = False
        else:
            mergeable = _merge_status(mr) in ("mergeable", "can_be_merged")
        return Proposal(
            id=str(mr.get("id", "")),
            number=int(mr.get("iid", 0) or 0),
            title=str(mr.get("title", "")),
            body=str(mr.get("description") or ""),
            state=_PROPOSAL_STATES.get(str(mr.get("state", "")), PROPOSAL_CLOSED),
            source_branch=str(mr.get("source_branch", "")),
            target_branch=str(mr.get("target_branch", "")),
            author=cls._author(mr),
            mergeable=mergeable,
            approvals=approvals,
            html_url=str(mr.get("web_url", "")),
            head_sha=str(mr.get("sha") or "") or None,
        )

    @classmethod
    def _to_comment(cls, note: dict) -> Comment:
        position = note.get("position") or {}
        line = position.get("new_line")
        return Comment(
            id=str(note.get("id", "")),
            path=position.get("new_path") or None,
            line=int(line) if line is not None else None,
            body=str(note.get("body") or ""),
            author=cls._author(note),
            created_at=note.get("created_at"),
        )

    @staticmethod
    def _to_workflow_run(pipeline: dict) -> WorkflowRun:
        return WorkflowRun(
            id=int(pipeline.get("id", 0) or 0),
            name=str(pipeline.get("name") or "pipeline"),
            workflow_id=".gitlab-ci.yml",
            display_title=str(pipeline.get("name") or pipeline.get("ref") or ""),
            run_number=int(pipeline.get("iid", 0) or 0),
            event=str(pipeline.get("source") or ""),
            status=str(pipeline.get("status") or ""),
            head_branch=str(pipeline.get("ref") or ""),
            head_sha=str(pipeline.get("sha") or ""),
            url=str(pipeline.get("web_url") or ""),
            created_at=pipeline.get("created_at"),
            run_started_at=pipeline.get("started_at"),
            updated_at=pipeline.get("updated_at"),
        )

    @staticmethod
    def _author(payload: dict) -> str:
        return str((payload.get("author") or {}).get("username", ""))


def _check_state(status: str, allowed_to_fail: bool = False) -> str:
    """A job's (or a pipeline's) status as a check state. Skipped jobs, and
    manual or failed ones that may fail, do not block. A manual job that may
    not fail holds the pipeline until someone runs it: pending."""
    if status in _CHECK_PASSING or status in _CHECK_NOT_BLOCKING:
        return CHECK_SUCCESS
    if status in ("failed", "manual") and allowed_to_fail:
        return CHECK_SUCCESS
    if status in _CHECK_FAILING:
        return CHECK_FAILURE
    return CHECK_PENDING


def _merge_status(mr: dict) -> str:
    """``detailed_merge_status``, else (GitLab before 15.6) ``merge_status``."""
    return str(mr.get("detailed_merge_status") or mr.get("merge_status") or "")


def _in_group(owner: str, group: str) -> bool:
    """True when ``owner`` is ``group`` or one of its subgroups (GitLab keys
    paths case-insensitively)."""
    owner, group = owner.lower(), group.lower()
    return owner == group or owner.startswith(f"{group}/")


def _strictness(level: Any) -> int:
    """The order of GitLab's roles by who passes: 0 is "No one"."""
    if not isinstance(level, int):
        return -1
    return 100 if level == 0 else level


def _named(entry: dict) -> bool:
    """Whether an access entry names somebody, not a role."""
    keys = ("user_id", "group_id", "deploy_key_id", "member_role_id")
    return any(entry.get(key) is not None for key in keys)


def _raised(entries: Any, floor: int) -> Any:
    """The role an access list of roles asks for, never below ``floor``. The
    most permissive entry counts; a list with none lets in no one."""
    roles = [e.get("access_level") for e in entries or [] if isinstance(e, dict)]
    return max(min(roles, key=_strictness, default=0), floor, key=_strictness)


def _of_premium(protection: dict) -> bool:
    """Whether a protection has a part that only GitLab Premium has, and that
    a replacement would lose."""
    lists = ("push_access_levels", "merge_access_levels", "unprotect_access_levels")
    return bool(
        protection.get("code_owner_approval_required")
        or any(_named(e) for key in lists for e in protection.get(key) or [])
        or any(
            _strictness(e.get("access_level")) > _PUSH_LEVEL
            for e in protection.get("unprotect_access_levels") or []
        )
        or any(len(protection.get(key) or []) > 1 for key in lists)
    )


def _holds(name: Any, branch: str) -> bool:
    """Whether a rule of this name holds the branch (`*`: any text)."""
    pattern = ".*".join(re.escape(part) for part in str(name or "").split("*"))
    return re.fullmatch(pattern, branch, re.DOTALL) is not None


def _ids(items: Any) -> list[int]:
    return [int(i["id"]) for i in items or [] if isinstance(i, dict) and i.get("id")]


def _license_refusal(exc: SourceControlError) -> bool:
    """GitLab's answer to ``approval_rules`` on a GitLab without them (Free):
    403, or a 404 that is not about the project."""
    if exc.status == 403:
        return True
    return exc.status == 404 and "project not found" not in str(exc).lower()


def _premium_needed(exc: SourceControlError) -> ValidationError:
    return ValidationError(
        "required approvals need GitLab Premium (approval rules), and the "
        f"Maintainer role: {exc}",
        status=exc.status,
    )


def _default_session() -> Any:
    import requests

    return requests.Session()
