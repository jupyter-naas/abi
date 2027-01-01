from __future__ import annotations

import base64
import binascii
import contextlib
import difflib
import posixpath
import re
import secrets
import threading
import time
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from naas_abi_core import logger
from naas_abi_core.services.source_control.SourceControlPorts import (
    CHECK_FAILURE,
    CHECK_PENDING,
    CHECK_SUCCESS,
    GIT_TOKEN_PREFIX,
    PROPOSAL_CLOSED,
    PROPOSAL_MERGED,
    PROPOSAL_OPEN,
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

# Forgejo/Gitea commit-status state -> normalized check state.
_CHECK_SUCCESS = {"success"}
_CHECK_FAILURE = {"failure", "error"}

# Forgejo/Gitea review type -> normalized review state.
_REVIEW_STATES = {
    "APPROVED": REVIEW_APPROVED,
    "REQUEST_CHANGES": REVIEW_CHANGES_REQUESTED,
    "COMMENT": REVIEW_COMMENT,
    "PENDING": REVIEW_PENDING,
}

# Normalized review event -> Forgejo/Gitea review event verb.
_REVIEW_EVENTS = {
    REVIEW_APPROVED: "APPROVED",
    "approve": "APPROVED",
    REVIEW_CHANGES_REQUESTED: "REQUEST_CHANGES",
    "request_changes": "REQUEST_CHANGES",
    REVIEW_COMMENT: "COMMENT",
}

# Contents API upserts race when concurrent writers advance the branch tip
# between GET(blob sha) and PUT/POST. Forgejo surfaces that as PushRejected /
# "cannot lock ref … expected …". Retry after refetching the blob SHA.
_UPSERT_MAX_ATTEMPTS = 3
# A list endpoint's page: Forgejo's default MAX_RESPONSE_ITEMS. A list stops after MAX_PAGES pages.
PAGE_SIZE = 50
MAX_PAGES = 100
# What Forgejo lets a user or a team do, from the least to the most.
_TEAM_LEVELS = ("none", "read", "write", "admin", "owner")
# get_diff reads the two trees: at most MAX_DIFF_FILES files (then ``Diff.truncated``), and a patch only for a blob
# of at most MAX_DIFF_BLOB bytes on each side. A blob with a NUL byte in its first BINARY_PROBE bytes is binary
# (git's rule).
MAX_DIFF_FILES = 300
MAX_DIFF_BLOB = 1024 * 1024
BINARY_PROBE = 8000
# While Forgejo checks a pull request (just after a push, a new target or a
# refused merge), a merge answers 405 "Please try again later". ``merge`` then
# waits and sends it again, after each of these waits (seconds). Forgejo 9 and
# 11 give the same answer for a pull request that conflicts, and no field of
# the pull request tells the two apart: after the last wait, ``merge`` reads
# the pull request, its trees and its blobs to tell a conflict
# (``_still_refused``).
MERGE_CHECKING_WAITS = (0.5, 1.0, 2.0, 4.0)
_MERGE_CHECKING = "try again later"
# The 405 of a merge that this user may not do (no write access, not in the
# branch's merge whitelist), whoever else may: not a refusal of the merge itself.
_MERGE_NOT_THEIRS = "user not allowed to merge"
# A merge conflict's message names at most this many of its paths.
_CONFLICT_PATHS_SHOWN = 5
# The reads that tell a conflict (``_still_refused``) stop after this many
# seconds, and compare the lines of at most this many paths: the merge call
# stays well below the NATS client's merge deadline (``MERGE_TIMEOUT_SECONDS``).
CONFLICT_READ_BUDGET = 15.0
MAX_CONFLICT_LINE_MERGES = 20
# How often ``take_repo`` starts again when the owner changes the repository meanwhile,
# and how often it looks whether all of it is closed.
TAKE_TRIES = 10
CLOSE_TRIES = 5
# After so many tries in a row with no transfer that waits, and a 409 for a transfer that
# does: nobody can end that one. An owner who begins them in a loop shows one that waits.
STUCK_TRIES = 3
_UPSERT_RETRY_MARKERS = (
    "pushrejected",
    "cannot lock ref",
    "but expected",
    "sha does not match",
    "invalid sha",
    "already exists",
)

# The end (``time.monotonic()``) of the current thread's read budget, if any:
# ``_request`` refuses to start a request after it, and waits no longer.
_read_budget = threading.local()


class _TransferWaits(BranchNameConflictError):
    """409: Forgejo has a transfer of the repository that did not end."""


class _TransferStuck(SourceControlError):
    """That transfer waits for nobody, and Forgejo has no call that ends it."""


class _GoingOn:
    """Steps that do not wait for each other: what the forge refuses in one does not
    keep the others from being done. One lost connection neither; at the second one the
    forge does not answer, and that ends them."""

    def __init__(self) -> None:
        self.failed: list[Exception] = []
        self._lost = 0

    @contextlib.contextmanager
    def __call__(self) -> Iterator[None]:
        try:
            yield
        except SourceControlError as exc:
            self.failed.append(exc)
        except OSError as exc:  # the connection, or no answer in time
            self._lost += 1
            if self._lost > 1:
                raise
            self.failed.append(exc)


class _ReadBudgetSpent(Exception):
    """The read budget of the current thread is spent."""


@contextlib.contextmanager
def _read_deadline(seconds: float):
    _read_budget.deadline = time.monotonic() + seconds
    try:
        yield
    finally:
        _read_budget.deadline = None


_branch_write_locks: dict[str, threading.Lock] = {}
_branch_write_locks_guard = threading.Lock()


def _branch_write_lock(repo_id: str, branch: str) -> threading.Lock:
    key = f"{repo_id}\0{branch}"
    with _branch_write_locks_guard:
        lock = _branch_write_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _branch_write_locks[key] = lock
        return lock


def _seg(value: object) -> str:
    """One URL path segment made from a request value: percent-encoded, so a
    ``/``, ``?`` or ``#`` in it stays part of the name, and never a dot or
    empty segment."""
    text = str(value)
    if text in ("", ".", ".."):
        raise ValidationError(f"Invalid name: {text!r}")
    return quote(text, safe="")


def _same(login: object, username: str) -> bool:
    """Whether two forge usernames are one: Forgejo ignores their letter case."""
    return str(login or "").lower() == username.lower()


def _segs(value: str) -> str:
    """A ``/``-separated name (a file path, a branch) as encoded segments, its
    separators kept; the repository root is the empty string."""
    inner = value.strip("/")
    if not inner:
        return ""
    return "/".join(_seg(part) for part in inner.split("/"))


def _route(path: str) -> str:
    return path.split("?", 1)[0]


def _plain_route(path: str) -> bool:
    """No dot segment and no fragment: the server receives the path as built."""
    if "#" in path:
        return False
    return not any(part in (".", "..") for part in _route(path).split("/"))


def _is_upsert_race(exc: BaseException) -> bool:
    text = str(exc or "").lower()
    if any(marker in text for marker in _UPSERT_RETRY_MARKERS):
        return True
    status = getattr(exc, "status", None)
    return status in (409, 500) and (
        "ref" in text or "sha" in text or "push" in text or "conflict" in text
    )


# What a protection rule says of itself, not of the branches it holds.
_RULE_OWN = frozenset({"branch_name", "rule_name", "created_at", "updated_at"})


OLDER_PATTERN = (
    "an older rule of this repository, with a pattern, holds {branch} too, and wins "
    "over the platform's. So who may write there can put another branch in its "
    "place. An administrator of the forge deletes that rule and makes it again: "
    "then the platform's rule is the older one"
)
# Forgejo reads a rule name with one of these as a pattern.
_SPECIAL = frozenset("\\*?[]{},")


def _exact(branch: str) -> str | None:
    """The rule name that is the branch's own; None when Forgejo would read it as
    a pattern, which holds other branches and not this one."""
    return None if set(branch) & _SPECIAL else branch


def _pattern(branch: str) -> str:
    """The rule name that is a pattern and holds only the branch: `[m]ain`."""
    at = next((i for i, c in enumerate(branch) if c.isascii() and c.isalnum()), None)
    if at is None:
        raise ValidationError(f"Forgejo can't protect a branch of this name: {branch}")

    def plain(text: str) -> str:
        return "".join(f"\\{c}" if c in _SPECIAL else c for c in text)

    return f"{plain(branch[:at])}[{branch[at]}]{plain(branch[at + 1 :])}"


def _may_hold(rule_name: str, branch: str) -> bool:
    """Whether a pattern may hold the branch: by the plain text before its first
    special character and after its last."""
    at = [i for i, c in enumerate(rule_name) if c in _SPECIAL]
    if not at:
        return False
    return branch.startswith(rule_name[: at[0]]) and branch.endswith(
        rule_name[at[-1] + 1 :]
    )


def _since(created_at: Any) -> datetime:
    """When a rule was made; the oldest there is when Forgejo does not say."""
    try:
        return datetime.fromisoformat(str(created_at))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)


class ForgejoAdapter(ISourceControlAdapter):
    """Secondary adapter for Forgejo/Gitea over its REST API (v1).

    Headless: a backend service holds the deployment admin token and acts on
    behalf of users. The ``session`` is injectable (anything with a
    ``requests``-style ``.request()``), so the adapter is unit-testable without
    a network. ``repo_id`` is the ``"owner/name"`` string.

    A proposal is opened and merged as a forge user (``as_user``) with the
    ``Sudo`` header, which Forgejo takes from an administrator's token only.
    """

    acts_as_users = True

    def __init__(
        self,
        *,
        base_url: str,
        admin_token: str,
        organization: str = "",
        timeout: int = 30,
        session: Any | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._admin_token = admin_token
        self._organization = organization
        self._timeout = timeout
        self._session = session if session is not None else _default_session()
        # The throwaway passwords of the token endpoints, by username
        # (``_as_user``): in memory only.
        self._passwords: dict[str, str] = {}
        self._password_locks: dict[str, threading.Lock] = {}
        self._passwords_guard = threading.Lock()
        self._login: str | None = None
        # Held by each rename of an account, and by what must not meet one: a person
        # can ask for another name at any moment, and Forgejo's API takes names.
        self._renames = threading.RLock()

    # -- HTTP plumbing ------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict | None = None,
        extra_headers: dict[str, str] | None = None,
        basic_auth: tuple[str, str] | None = None,
        raw: bool = False,
    ) -> Any:
        if not _plain_route(path):
            raise ValidationError(f"Invalid API path: {path!r}")
        url = f"{self._base_url}/api/v1{path}"
        if basic_auth is not None:
            creds = f"{basic_auth[0]}:{basic_auth[1]}".encode()
            authorization = f"Basic {base64.b64encode(creds).decode()}"
        else:
            authorization = f"token {self._admin_token}"
        headers = {
            "Authorization": authorization,
            "Content-Type": "application/json",
            "Accept": "text/plain" if raw else "application/json",
        }
        if extra_headers:
            headers.update(extra_headers)
        timeout: float = self._timeout
        deadline = getattr(_read_budget, "deadline", None)
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise _ReadBudgetSpent()
            timeout = min(timeout, left)
        response = self._session.request(
            method, url, headers=headers, json=json, timeout=timeout
        )
        status = getattr(response, "status_code", 0)
        if status >= 400:
            self._raise_for_status(status, _safe_text(response), path)
        if raw:
            return getattr(response, "text", "") or ""
        if not getattr(response, "content", b""):
            return {}
        return response.json()

    def _request_as(
        self, as_user: str | None, method: str, path: str, *, json: dict
    ) -> Any:
        """``_request`` as the forge user ``as_user`` (None: the token's own
        account). What Forgejo refuses to that user is ``AccessDeniedError``:
        403 (also for a token that is not an administrator's, which cannot act
        as another user), 404 (a private repository they cannot reach, or a user
        who is gone) and the merge's "User not allowed to merge PR". A 4xx did
        nothing."""
        if as_user is None:
            return self._request(method, path, json=json)
        try:
            return self._request(
                method, path, json=json, extra_headers={"Sudo": as_user}
            )
        except SourceControlError as exc:
            if exc.status in (403, 404) or (
                exc.status == 405 and _MERGE_NOT_THEIRS in str(exc).lower()
            ):
                raise AccessDeniedError(str(exc), status=exc.status) from exc
            raise

    @staticmethod
    def _raise_for_status(status: int, detail: str, path: str) -> None:
        # What the call is about, never the names of the owner and the repository, which
        # a person chooses: ``/repos/{owner}/{name}`` is not part of it.
        route = path.partition("?")[0].split("/")
        about = route[4:] if route[1] == "repos" else []
        of = about[0] if about else ""
        if status in (401, 403):
            raise AccessDeniedError(detail or "access denied", status=status)
        if status == 404:
            if of == "pulls" and (len(about) > 1 or "?" not in path):
                raise ProposalNotFoundError(
                    detail or "proposal not found", status=status
                )
            if of == "branches":
                raise BranchNotFoundError(detail or "branch not found", status=status)
            raise RepoNotFoundError(detail or "repo not found", status=status)
        if status == 405:
            # The merge endpoint returns 405 when branch protection forbids the
            # merge (insufficient approvals / failing required checks / not ready).
            raise MergeBlockedError(detail or "merge blocked", status=status)
        if status == 409:
            # On the merge endpoint a 409 is a merge conflict, or a head that
            # is not the pinned commit (``head_commit_id``: Forgejo answers
            # "head out of date"); elsewhere (branch creation) it is a
            # branch-name conflict.
            if of == "pulls" and about[-1] == "merge":
                if "head out of date" in detail.lower():
                    raise ProposalHeadChangedError(
                        detail or "head out of date", status=status
                    )
                raise MergeConflictError(detail or "merge conflict", status=status)
            raise BranchNameConflictError(detail or "name conflict", status=status)
        if status == 422:
            raise ValidationError(detail or "validation error", status=status)
        raise SourceControlError(
            f"Forgejo API request failed ({status}): {detail}", status=status
        )

    @staticmethod
    def _repo(repo_id: str, tail: str = "") -> str:
        """The API path of a repository (``/repos/{owner}/{name}``), then
        ``tail``, already encoded. The result stays under the repository."""
        owner, sep, name = repo_id.partition("/")
        if not sep or not owner or not name or "/" in name:
            raise RepoNotFoundError(f"Repository {repo_id} not found")
        base = f"/repos/{_seg(owner)}/{_seg(name)}"
        path = f"{base}{tail}"
        route = posixpath.normpath(_route(path))
        if not _plain_route(path) or not (
            route == base or route.startswith(f"{base}/")
        ):
            raise ValidationError(f"Invalid path in repository {repo_id}")
        return path

    def _contents(self, repo_id: str, path: str, query: str = "") -> str:
        return self._repo(repo_id, f"/contents/{_segs(path)}{query}")

    # -- Port implementation ------------------------------------------------

    def ensure_user(
        self,
        *,
        external_id: str,
        email: str,
        username: str,
        vouched_email: bool = False,
    ) -> str:
        # The principal a forge user belongs to is kept in its login_name (local
        # source 0, where Forgejo never authenticates with it), so the binding
        # survives restarts and ``find_user`` can read it back.
        existing = self._user(username)
        if existing is not None:
            if str(existing.get("login_name") or "") == external_id:
                return str(existing["id"])
            if not self._may_claim(existing, external_id, email, vouched_email):
                raise AccessDeniedError(
                    f"Forge user {username} belongs to another principal"
                )
            self._bind(username, external_id)
            return str(existing["id"])
        own = self.find_user(external_id=external_id)
        if own is not None:
            # One account per principal: follow a new username by renaming.
            with self._renames:
                self._request(
                    "POST",
                    f"/admin/users/{_seg(own)}/rename",
                    json={"new_username": username},
                )
            renamed = self._user(username)
            if renamed is None:
                raise SourceControlError(f"Renaming forge user {own} failed")
            return str(renamed["id"])
        created = self._request(
            "POST",
            "/admin/users",
            json={
                "email": email,
                "username": username,
                "login_name": external_id,
                "source_id": 0,
                # POST /admin/users requires a password even though the user
                # authenticates via minted git tokens, not this password.
                "password": secrets.token_urlsafe(32),
                "must_change_password": False,
            },
        )
        return str(created["id"])

    @contextlib.contextmanager
    def name_held(self, user: ForgeUser) -> Iterator[str]:
        with self._renames:
            name = user.username
            if user.id:
                found = self._request("GET", f"/users/search?uid={int(user.id)}")
                accounts = found.get("data") if isinstance(found, dict) else None
                names = [
                    str(account.get("login") or "")
                    for account in accounts or []
                    if str(account.get("id")) == user.id
                ]
                if len(names) != 1 or not names[0]:
                    # Deleted, perhaps: another account can have its name now.
                    raise SourceControlError(f"Forgejo did not name the user {user.id}")
                name = names[0]
            yield name

    def _user(self, username: str) -> dict | None:
        try:
            user = self._request("GET", f"/users/{_seg(username)}")
        except SourceControlError as exc:
            if exc.status != 404:
                raise
            return None
        return user if isinstance(user, dict) else None

    def _may_claim(
        self, user: dict, external_id: str, email: str, vouched_email: bool
    ) -> bool:
        """Whether an account bound to no principal is the caller's: never an
        administrator, never when the caller already has an account, and only
        for the verified owner of the account's email."""
        bound = str(user.get("login_name") or "")
        if bound and bound != str(user.get("login") or ""):
            return False  # bound to another principal
        if user.get("is_admin"):
            return False
        if not vouched_email or not email:
            return False
        if str(user.get("email") or "").strip().lower() != email.strip().lower():
            return False
        return self.find_user(external_id=external_id) is None

    def _bind(self, username: str, external_id: str, **fields: Any) -> None:
        self._request(
            "PATCH",
            f"/admin/users/{_seg(username)}",
            json={"login_name": external_id, "source_id": 0, **fields},
        )

    def _bound_users(self, external_id: str) -> list[dict]:
        """The accounts bound to a principal (``login_name``)."""
        found = self._request(
            "GET",
            f"/admin/users?source_id=0&login_name={quote(external_id, safe='')}",
        )
        if not isinstance(found, list):
            # Not Forgejo's answer: it does not say that there is no user.
            raise SourceControlError("Forgejo did not answer with a list of users")
        return [u for u in found if str(u.get("login_name") or "") == external_id]

    def find_user(self, *, external_id: str) -> str | None:
        users = self._bound_users(external_id)
        if not users:
            return None
        # Newest binding wins, should an older account still carry it.
        latest = max(users, key=lambda u: int(u.get("id") or 0))
        return str(latest["login"])

    def ensure_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        try:
            repo = self._request("GET", self._repo(f"{owner}/{name}"))
            return self._to_repo(repo)
        except SourceControlError as exc:
            if exc.status != 404:
                raise
        created = self._request(
            "POST",
            f"/admin/users/{_seg(owner)}/repos",
            json={"name": name, "private": private, "auto_init": auto_init},
        )
        return self._to_repo(created)

    def create_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        # Forgejo refuses a name that exists in any case (it keys repos by
        # lower_name) with 409: never hand back an existing repository.
        try:
            created = self._request(
                "POST",
                f"/admin/users/{_seg(owner)}/repos",
                json={"name": name, "private": private, "auto_init": auto_init},
            )
        except SourceControlError as exc:
            if exc.status == 409:
                raise RepoExistsError(f"Repository {owner}/{name} exists") from exc
            raise
        return self._to_repo(created)

    def list_repos(self) -> list[Repo]:
        return [self._to_repo(r) for r in self._all("/repos/search", key="data")]

    def _pages(self, path: str) -> list[dict]:
        """Every item of a list endpoint, page by page: the server caps a page (MAX_RESPONSE_ITEMS, 50 by default),
        so one request misses what is past it (the branches of a busy repository). At most `MAX_PAGES` pages."""
        found: list[dict] = []
        joiner = "&" if "?" in path else "?"
        for page in range(1, MAX_PAGES + 1):
            result = self._request(
                "GET", f"{path}{joiner}limit={PAGE_SIZE}&page={page}"
            )
            items = result if isinstance(result, list) else []
            found += items
            if len(items) < PAGE_SIZE:
                break
        return found

    def add_collaborator(
        self, *, repo_id: str, username: str, permission: str = "write"
    ) -> None:
        # PUT is idempotent: Forgejo returns 204 whether or not the user is
        # already a collaborator. ``repo_id`` is "owner/name".
        self._request(
            "PUT",
            self._repo(repo_id, f"/collaborators/{_seg(username)}"),
            json={"permission": permission},
        )

    def _all(self, path: str, key: str = "", as_user: str = "") -> list[dict]:
        """Every item of a list endpoint, until a page is empty: never cut
        short, whatever the server's page size is (MAX_RESPONSE_ITEMS). ``key``:
        where the answer has the list, when it is not the list itself. ``as_user``: the
        forge user whose list it is."""
        found: list[dict] = []
        joiner = "&" if "?" in path else "?"
        sent = {"Sudo": as_user} if as_user else None
        page = 1
        while True:
            items = self._request(
                "GET",
                f"{path}{joiner}limit={PAGE_SIZE}&page={page}",
                extra_headers=sent,
            )
            if key and isinstance(items, dict):
                items = items.get(key, [])
            if not isinstance(items, list):
                raise SourceControlError(f"Forgejo gave no list for {_route(path)}")
            if not items:
                return found
            found += items
            page += 1

    def _teams(self, repo_id: str) -> list[dict]:
        """The teams that open the repository: only an organization has teams."""
        try:
            teams = self._request("GET", self._repo(repo_id, "/teams"))
        except MergeBlockedError:  # 405: a user owns the repository
            return []
        if not isinstance(teams, list):
            raise SourceControlError(f"Forgejo gave no list of the teams of {repo_id}")
        return teams

    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        # 204 whether or not the user is one; 422 for a user Forgejo does not
        # have, who has no access either.
        try:
            self._request(
                "DELETE", self._repo(repo_id, f"/collaborators/{_seg(username)}")
            )
        except ValidationError:
            if self._user(username) is not None:
                raise

    def leave_teams(self, *, repo_id: str, username: str) -> None:
        for team in self._teams(repo_id):
            members = self._all(f"/teams/{int(team['id'])}/members")
            if any(_same(member.get("login"), username) for member in members):
                self._request(
                    "DELETE", f"/teams/{int(team['id'])}/members/{_seg(username)}"
                )

    @staticmethod
    def _team_access(team: dict) -> str:
        """The most that a team lets its members do in one part of a repository.
        ``permission`` alone can be the least: a team has an access for each
        part (``units_map``: the code, the wiki, the issues...)."""
        given = [team.get("permission"), *(team.get("units_map") or {}).values()]
        levels = [str(level) for level in given if level]
        if not levels or not set(levels) <= set(_TEAM_LEVELS):
            raise SourceControlError(f"Forgejo gave no access of team {team['id']}")
        return max(levels, key=_TEAM_LEVELS.index)

    @staticmethod
    def _team_code(team: dict) -> str:
        """What a team lets its members do on the code (after ``_team_access``)."""
        level = str(team.get("permission") or "none")
        if level in ("admin", "owner"):
            return level
        if team.get("units_map"):
            return str(team["units_map"].get("repo.code") or "none")
        units = team.get("units")
        return level if units is None or "repo.code" in units else "none"

    def take_repo(self, *, repo: Repo) -> str:
        number, own = int(repo.id), self._own_login()
        with self._renames:
            try:
                return self._take(number, own, repo)
            except RepoNotFoundError:
                raise
            except (SourceControlError, OSError) as error:  # OSError: no answer
                try:
                    self._end_flow(number, repo, isinstance(error, _TransferStuck))
                except (SourceControlError, OSError) as exc:
                    logger.warning(
                        f"Forgejo repository {number} may still receive commits from "
                        f"other repositories: {type(exc).__name__}"
                    )
                raise

    def _take(self, number: int, own: str, repo: Repo) -> str:
        stuck = 0  # the last tries in a row that found the transfer stuck
        for left in reversed(range(TAKE_TRIES)):
            owner, owner_id, name = self._owner_and_name(number)
            if _same(owner, own):
                try:
                    return self._finish_take(number, own, name)
                except RepoNotFoundError as exc:
                    self._owner_and_name(number)  # raises, when it is gone
                    raise SourceControlError(
                        f"{own}/{name} was taken, and is not closed"
                    ) from exc
            if owner_id != repo.owner_id:
                raise RepoNotFoundError(f"{owner}/{name} has another owner now")
            try:
                if not name.endswith(self._taking(number)):
                    name = self._mark(number, f"{owner}/{name}", name)
                waited = self._refuse_transfer(number, f"{owner}/{name}")
                try:
                    self._transfer(f"{owner}/{name}", own)
                except ValidationError:  # the forge's own account has this name
                    name = self._mark(number, f"{owner}/{name}", name, other=True)
                    self._transfer(f"{owner}/{name}", own)
            except _TransferWaits as exc:
                # Another one began meanwhile, or Forgejo cannot end the last one.
                stuck = 0 if waited else stuck + 1
                if not left and stuck >= STUCK_TRIES:
                    raise _TransferStuck(
                        f"Forgejo cannot end the transfer of {owner}/{name}"
                    ) from exc
                if not left:
                    raise self._always_changed(owner, name) from exc
            except (RepoNotFoundError, BranchNameConflictError) as exc:
                # The repository is there: its owner changed something meanwhile. Never
                # the error that says it is gone.
                stuck = 0
                if not left:
                    raise self._always_changed(owner, name) from exc
        raise SourceControlError(f"Forgejo did not transfer {repo.owner}/{repo.name}")

    @staticmethod
    def _always_changed(owner: str, name: str) -> SourceControlError:
        return SourceControlError(f"{owner}/{name} changed each time it was taken")

    def _end_flow(self, number: int, repo: Repo, stuck: bool) -> None:
        """For a repository that is not taken and closed now: nothing new comes to it from
        the one that it was forked from. The proposals that bring it are closed: the
        owner can open them again, and the next pass takes the repository or closes them
        again. ``stuck``: no pass can take it. They are deleted then, for ever: the
        owner cannot make them again without the right to read their source."""
        owner, owner_id, name = self._owner_and_name(number)
        if owner_id != repo.owner_id and not _same(owner, self._own_login()):
            return  # another person's now, by a transfer that they accepted
        repo_id = f"{owner}/{name}"
        going_on = _GoingOn()
        for _ in range(2):  # again for what one error left open
            going_on.failed.clear()
            with going_on():
                units = {"has_pull_requests": True}
                self._request("PATCH", self._repo(repo_id), json=units)
            with going_on():
                for proposal in self._proposals(repo_id, "all" if stuck else "open"):
                    source = (proposal.get("head") or {}).get("repo_id")
                    # -1: the repository that it came from was deleted.
                    if proposal.get("merged") or source in (number, -1):
                        continue
                    with going_on():
                        if stuck:
                            path = self._repo(repo_id, f"/issues/{proposal['number']}")
                            self._unless_gone("DELETE", path)
                        else:
                            self._close_proposal(repo_id, proposal)
            if not going_on.failed:
                return
        raise going_on.failed[0]

    def find_repo(self, *, repo: Repo) -> Repo | None:
        try:
            return self._by_number(int(repo.id))
        except RepoNotFoundError:
            return None

    def present_name(self, *, repo_id: str) -> str:
        # The old name of a repository gives a redirect to the new one, which the
        # session follows.
        return self._present(self._to_repo(self._request("GET", self._repo(repo_id))))

    @staticmethod
    def _present(repo: Repo) -> str:
        if not repo.owner or not repo.name:
            raise SourceControlError("Forgejo did not name the repository")
        return f"{repo.owner}/{repo.name}"

    def half_taken(self, *, repos: Sequence[Repo]) -> list[Repo]:
        own = self._own_login() if repos else ""
        return [
            repo
            for repo in repos
            if _same(repo.owner, own) and repo.name.endswith(self._taking(repo.id))
        ]

    @staticmethod
    def _taking(number: int | str) -> str:
        """The end of the name of a repository that is not closed yet: also after a
        restart, the next pass finds it by this."""
        return f"-{number}-taking"

    def _mark(self, number: int, repo_id: str, name: str, other: bool = False) -> str:
        """``other``: the first name is used already where the repository goes."""
        mark = self._taking(number)
        first = name.removesuffix(mark).removesuffix(f"-{number}")[:50]
        return str(self._named(repo_id, first, mark, other)["name"])

    def _named(self, repo_id: str, first: str, end: str, other: bool = False) -> dict:
        """Give the repository the name ``<first><end>``. Another one can have it, on
        purpose too: a random part makes it another name then."""
        for unique in ("", f"-{secrets.token_hex(4)}")[other:]:
            name = f"{first}{unique}{end}"
            try:
                now = self._request("PATCH", self._repo(repo_id), json={"name": name})
                break
            except (BranchNameConflictError, ValidationError):
                if unique:
                    raise
        return {**now, "name": name}

    def _finish_take(self, number: int, own: str, name: str) -> str:
        """Close what the forge's own account owns now, then take the mark off."""
        mark = self._taking(number)
        if not name.endswith(mark):  # the owner's last rename, or a second call
            name = self._mark(number, f"{own}/{name}", name)
        for _ in range(CLOSE_TRIES):
            if not self._close(f"{own}/{name}"):
                break
        else:
            raise SourceControlError(f"{own}/{name} is opened again each time")
        now = self._named(f"{own}/{name}", name.removesuffix(mark), f"-{number}")
        if now.get("private") is False:
            # Forgejo keeps the fork of a public repository public, and says 200.
            logger.warning(
                f"Forgejo keeps {own}/{now['name']} public: it is the fork of a public "
                "repository. Everybody can read it, its last owner too"
            )
        return f"{own}/{now['name']}"

    def _transfer(self, repo_id: str, to: str) -> None:
        path = self._repo(repo_id, "/transfer")
        try:
            self._request("POST", path, json={"new_owner": to})
        except BranchNameConflictError as exc:
            if "already being transferred" not in str(exc):
                raise
            raise _TransferWaits(str(exc), status=exc.status) from exc

    def _refuse_transfer(self, number: int, repo_id: str) -> bool:
        """End the transfer that the owner began and that waits for its recipient:
        Forgejo refuses another one meanwhile (409). An administrator may not do it, and
        the recipient may only when they can read the repository. False: none waits."""
        waits = self._request("GET", f"/repositories/{number}").get("repo_transfer")
        recipient = str(((waits or {}).get("recipient") or {}).get("login") or "")
        if not recipient:
            return False
        path = self._repo(repo_id, "/transfer/reject")
        try:
            self._unless_gone("POST", path)  # it waits for the forge's own account
            return True
        except AccessDeniedError:
            pass
        teams = self._org_teams(recipient)
        if teams is not None:
            with self._among_owners(recipient, teams):
                self._unless_gone("POST", path)
            return True
        with self._able_to_act(recipient), self._reading(repo_id, recipient):
            self._unless_gone("POST", path, extra_headers={"Sudo": recipient})
        return True

    def _org_teams(self, name: str) -> list[dict] | None:
        """The teams of an organization. None: the account is a person's."""
        try:
            self._request("GET", f"/orgs/{_seg(name)}")
        except RepoNotFoundError:
            return None
        return self._all(f"/orgs/{_seg(name)}/teams")

    @contextlib.contextmanager
    def _among_owners(self, org: str, teams: list[dict]) -> Iterator[None]:
        """The forge's own account is an owner of the organization for a moment. It is
        an administrator of the forge: this gives it nothing more to read."""
        owners = [int(t["id"]) for t in teams if t.get("permission") == "owner"]
        if not owners:
            raise SourceControlError(f"Forgejo named no owners of {org}")
        path = f"/teams/{owners[0]}/members/{_seg(self._own_login())}"
        try:
            self._request("PUT", path)
            yield
        finally:
            self._put_back(
                f"The forge's own account can still be an owner of {org} on Forgejo: "
                "take it out of that team",
                ("DELETE", path, {}),
            )

    def _put_back(self, left: str, *calls: tuple[str, str, dict[str, Any]]) -> None:
        """Undo a change of a moment, each call two times when the first one fails. The
        change itself can be there without its answer, so this runs also then. A 404 is
        right for what is taken away. For the rest it says that nothing was put back: an
        administrator gave the account another name meanwhile.
        ``left``: what an administrator must look at when it fails."""
        for method, path, sent in calls:
            put = self._unless_gone if method == "DELETE" else self._request
            for last in (False, True):
                try:
                    put(method, path, **sent)
                    break
                except (SourceControlError, OSError):
                    if last:
                        logger.warning(left)
                        raise

    @contextlib.contextmanager
    def _able_to_act(self, username: str) -> Iterator[None]:
        """Nothing can be done as an account that is not active. It is active for a
        moment, and cannot sign in or use a token from before that until after it."""
        user = self._user(username) or {}
        if user.get("active") is not False:
            yield
            return
        path = f"/admin/users/{_seg(username)}"
        # Forgejo takes these for changed when they are missing.
        bound = {k: user.get(k) or v for k, v in (("login_name", ""), ("source_id", 0))}
        before = bool(user.get("prohibit_login"))
        try:
            self._request(
                "PATCH", path, json={**bound, "active": True, "prohibit_login": True}
            )
            yield
        finally:
            self._put_back(
                f"The Forgejo account {username} (number {user.get('id')}) was not "
                "active, and is not as it was: "
                "look at 'active' and 'prohibit_login'",
                ("PATCH", path, {"json": {**bound, "active": False}}),
                ("PATCH", path, {"json": {**bound, "prohibit_login": before}}),
            )

    @contextlib.contextmanager
    def _reading(self, repo_id: str, username: str) -> Iterator[None]:
        """They may read the repository, until it is closed."""
        owner = repo_id.partition("/")[0]
        try:
            self.add_collaborator(repo_id=repo_id, username=username, permission="read")
        except AccessDeniedError:  # the owner blocked them after the transfer began
            if not self._blocks(owner, username):
                raise
            with self._not_blocking(owner, username):
                self.add_collaborator(
                    repo_id=repo_id, username=username, permission="read"
                )
                yield
            return
        yield

    def _blocks(self, who: str, username: str) -> bool:
        """Whether ``who`` blocked this account: the list has the numbers only."""
        number = self._account_id(self._user(username) or {})
        held = self._all("/user/list_blocked", as_user=who)
        return any(str(one.get("block_id")) == str(number) for one in held)

    @contextlib.contextmanager
    def _not_blocking(self, who: str, username: str) -> Iterator[None]:
        """``who`` has a block of this account, and does not have it for a moment."""
        name = _seg(username)
        as_them: dict[str, Any] = {"extra_headers": {"Sudo": who}}
        try:
            self._request("PUT", f"/user/unblock/{name}", **as_them)
            yield
        finally:
            self._put_back(
                f"{who} blocked {username} on Forgejo, and may not any more",
                ("PUT", f"/user/block/{name}", as_them),
            )

    def _unless_gone(self, method: str, path: str, **sent: Any) -> None:
        """A 404 is no error: what the call would end is not there any more."""
        try:
            self._request(method, path, **sent)
        except SourceControlError as exc:
            if exc.status != 404:
                raise

    def _owner_and_name(self, number: int) -> tuple[str, str, str]:
        """The owner, their id and the name of a repository by its number: neither a
        rename nor a transfer changes that."""
        repo = self._by_number(number)
        return repo.owner, repo.owner_id, repo.name

    def _by_number(self, number: int) -> Repo:
        repo = self._to_repo(self._request("GET", f"/repositories/{number}"))
        if not repo.owner or not repo.name:
            raise SourceControlError(f"Forgejo did not name the repository {number}")
        return repo

    def _close(self, repo_id: str) -> bool:
        """End each access that an owner can give, each copy that leaves, and each way
        in for new content: an open proposal from the repository that this one was
        forked from goes on receiving its commits, and a mirror fetches its source. No
        Actions run starts after this; Forgejo has no call to remove a runner. What the
        forge refuses, a list too, does not keep the rest open: it is the error at the
        end. One lost connection neither; at the second one the forge does not answer,
        and the next pass goes on. So the accesses come first: what arrives in a private
        repository that nobody may read reaches nobody. Whether there was something to
        end."""
        found = False
        going_on = _GoingOn()
        repo: dict[str, Any] = {}
        path = self._repo(repo_id)
        with going_on():  # who may read a public one is everybody, its last owner too
            repo = self._request("PATCH", path, json={"private": True})
        with going_on():
            # With the proposals turned off, Forgejo does not list them, and an open one
            # still receives the commits.
            units = {"has_actions": False, "has_pull_requests": True}
            repo = self._request("PATCH", path, json=units)
        if repo.get("archived"):
            # Forgejo deletes no push mirror of an archived repository (423).
            with going_on():
                self._request("PATCH", path, json={"archived": False})
        for tail, key in (
            ("/collaborators", "login"),
            ("/keys", "id"),
            ("/hooks", "id"),
            ("/push_mirrors", "remote_name"),
            ("/actions/secrets", "name"),
            ("/actions/variables", "name"),
        ):
            with going_on():
                for item in self._opened(repo_id, tail):
                    found = True
                    with going_on():
                        self._unless_gone(
                            "DELETE",
                            self._repo(repo_id, f"{tail}/{_seg(item.get(key))}"),
                        )
        with going_on():  # means nothing for what is no mirror
            self._request("PATCH", path, json={"mirror_interval": "0"})
        with going_on():
            for proposal in self._proposals(repo_id, "open"):
                found = True
                with going_on():
                    self._close_proposal(repo_id, proposal)
        if going_on.failed:
            raise going_on.failed[0]
        return found

    def _close_proposal(self, repo_id: str, proposal: dict) -> None:
        path = self._repo(repo_id, f"/pulls/{int(proposal['number'])}")
        try:
            self._unless_gone("PATCH", path, json={"state": "closed"})
        except SourceControlError:
            # Forgejo 11 closes it for nobody whom its owner or its author blocked. Who
            # cannot be asked can be gone, and blocks nobody then: the other one counts.
            own = self._own_login()
            owner = repo_id.partition("/")[0]
            author = str((proposal.get("user") or {}).get("login") or owner)
            blocking = []
            for who in dict.fromkeys((owner, author)):
                with contextlib.suppress(SourceControlError):
                    if not _same(who, own) and self._blocks(who, own):
                        blocking.append(who)
            if not blocking:
                raise
            with contextlib.ExitStack() as blocks:
                for who in blocking:
                    blocks.enter_context(self._not_blocking(who, own))
                self._unless_gone("PATCH", path, json={"state": "closed"})

    def _proposals(self, repo_id: str, state: str) -> list[dict]:
        """Forgejo has none (404) in an empty repository, in a mirror, or on a server
        that has them turned off for all. There, one that was opened before goes on
        receiving commits and nobody can close it: that is an error, as for any other
        repository. The refs show whether there was one."""
        try:
            return self._all(self._repo(repo_id, f"/pulls?state={state}"))
        except RepoNotFoundError:
            repo = self._request("GET", self._repo(repo_id))
            if repo.get("empty") or repo.get("mirror"):
                return []
            if repo.get("has_pull_requests") is False:
                # All in one answer: this list has no pages.
                refs = self._request("GET", self._repo(repo_id, "/git/refs"))
                names = [str(ref.get("ref") or "") for ref in refs]
                if names and not any(n.startswith("refs/pull/") for n in names):
                    return []
            raise

    def _opened(self, repo_id: str, tail: str) -> list[dict]:
        """What the list ``tail`` of a repository has. A server without mirrors, without
        webhooks or without Actions has none. An organization that a transfer waited for
        stays a collaborator: it opens nothing to its members, and Forgejo cannot remove
        it (500)."""
        try:
            found = self._all(self._repo(repo_id, tail))
        except SourceControlError as exc:
            if (
                (tail == "/push_mirrors" and exc.status == 400)
                or (tail.startswith("/actions/") and exc.status == 404)
                or (
                    tail == "/hooks"
                    and exc.status == 403
                    and "disabled" in str(exc).lower()
                )
            ):
                return []
            raise
        if tail == "/collaborators":
            return [c for c in found if self._org_teams(str(c.get("login"))) is None]
        return found

    def list_collaborators(self, *, repo_id: str) -> list[Collaborator]:
        # Whole, or not at all: with a rename in the middle, an account would be in it
        # under a name that Forgejo does not answer for any more.
        with self._renames:
            return self._collaborators(repo_id)

    def _collaborators(self, repo_id: str) -> list[Collaborator]:
        ids: dict[str, str] = {}  # username -> the account's id
        teams: dict[str, list[str]] = {}  # username -> the teams that open it
        through: dict[str, list[str]] = {}  # username -> what these teams give
        code: dict[str, list[str]] = {}  # username -> what they give on the code
        for team in self._teams(repo_id):
            access, on_code = self._team_access(team), self._team_code(team)
            for member in self._all(f"/teams/{int(team['id'])}/members"):
                name = str(member.get("login") or "")
                ids[name] = str(self._account_id(member))
                teams.setdefault(name, []).append(str(team.get("name") or team["id"]))
                through.setdefault(name, []).append(access)
                code.setdefault(name, []).append(on_code)
        direct = set()
        for user in self._all(self._repo(repo_id, "/collaborators")):
            name = str(user.get("login") or "")
            direct.add(name)
            ids[name] = str(self._account_id(user))
        found = []
        for name in sorted((direct | set(teams)) - {""}):
            # The list has no permission. This answer is not always the most that
            # the user may do: it can say ``read`` when a team gives write.
            held = self._request(
                "GET", self._repo(repo_id, f"/collaborators/{_seg(name)}/permission")
            )
            permission = str(held.get("permission") or "")
            if permission not in _TEAM_LEVELS:
                raise SourceControlError(
                    f"Forgejo gave no permission of {name} on {repo_id}"
                )
            # The answer is about the code for a direct collaborator only.
            on_code = max(
                permission if name in direct else "none",
                *code.get(name, ()),
                "none",
                key=_TEAM_LEVELS.index,
            )
            permission = max(
                permission, *through.get(name, ()), "none", key=_TEAM_LEVELS.index
            )
            if permission != "none":
                found.append(
                    Collaborator(
                        name,
                        self._level(permission),
                        tuple(teams.get(name, ())),
                        self._level(on_code) if name in teams else "",
                        ids[name],
                    )
                )
        return found

    @staticmethod
    def _level(level: str) -> str:
        """Forgejo's level as the port's."""
        return {"owner": "admin", "none": ""}.get(level, level)

    def list_forge_users(self) -> list[ForgeUser]:
        # ``ensure_user`` writes the principal in ``login_name`` (local source
        # 0). Before that binding, a mint wrote the account's own name there: such an
        # account looks like one whose name is its principal's id.
        # Forgejo leaves it empty for an account that someone made on the forge.
        users = []
        # Forgejo sorts them by name: a rename between two pages could hide one.
        with self._renames:
            accounts = self._all("/admin/users")
        for user in accounts:
            name = str(user.get("login") or "")
            bound = str(user.get("login_name") or "")
            if (
                not name
                or not bound
                or int(user.get("source_id") or 0) != 0
                or user.get("is_admin")
            ):
                continue
            users.append(
                ForgeUser(
                    username=name,
                    external_id="" if bound == name else bound,
                    email=str(user.get("email") or ""),
                    id=str(self._account_id(user)),
                )
            )
        return users

    def permission_of(self, *, repo_id: str, username: str) -> str | None:
        try:
            held = self._request(
                "GET",
                self._repo(repo_id, f"/collaborators/{_seg(username)}/permission"),
            )
        except RepoNotFoundError:  # 404: no such user, or no such repository
            return None
        permission = held.get("permission") if isinstance(held, dict) else None
        if permission in ("owner", "admin"):
            return "admin"
        if permission in ("read", "write"):
            return str(permission)
        if permission == "none":
            return None
        # Not Forgejo's answer: it does not say that there is no access.
        raise SourceControlError(f"Forgejo gave no permission of {username}")

    def list_contents(
        self, *, repo_id: str, path: str = "", ref: str | None = None
    ) -> list[ContentEntry]:
        query = f"?ref={quote(ref, safe='')}" if ref else ""
        result = self._request("GET", self._contents(repo_id, path, query))
        items = result if isinstance(result, list) else [result]
        entries = [
            ContentEntry(
                name=e.get("name", ""),
                path=e.get("path", ""),
                type=e.get("type", "file"),
                size=int(e.get("size", 0) or 0),
            )
            for e in items
            if isinstance(e, dict)
        ]
        # dirs first, then files, each alphabetical — the familiar listing order.
        return sorted(entries, key=lambda x: (x.type != "dir", x.name.lower()))

    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent:
        query = f"?ref={quote(ref, safe='')}" if ref else ""
        result = self._request("GET", self._contents(repo_id, path, query))
        if isinstance(result, list):
            raise ValidationError(f"{path} is a directory in {repo_id}", status=422)
        if result.get("type") == "submodule":  # else it reads as an empty file
            raise ValidationError(
                f"{path} is a submodule: its files are in another repository",
                status=422,
            )
        raw = result.get("content") or ""
        text: str | None = None
        is_binary = False
        data: bytes | None = None
        if (result.get("encoding") == "base64") and raw:
            data = base64.b64decode(raw)
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                is_binary = True
        return FileContent(
            path=result.get("path", path),
            name=result.get("name", path.rsplit("/", 1)[-1]),
            size=int(result.get("size", 0) or 0),
            text=text,
            is_binary=is_binary,
            data=data,
        )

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
        # Serialize writers for the same branch in-process so parallel Nexus
        # handlers (legacy claim + deck save + seed) do not stampede Forgejo.
        with _branch_write_lock(repo_id, branch):
            last_exc: SourceControlError | None = None
            for attempt in range(_UPSERT_MAX_ATTEMPTS):
                try:
                    return self._upsert_file_once(
                        repo_id=repo_id,
                        path=path,
                        content=content,
                        message=message,
                        branch=branch,
                        author_name=author_name,
                        author_email=author_email,
                    )
                except SourceControlError as exc:
                    last_exc = exc
                    if not _is_upsert_race(exc) or attempt + 1 >= _UPSERT_MAX_ATTEMPTS:
                        raise
                    # Brief backoff; refetch blob SHA on the next attempt.
                    time.sleep(0.05 * (attempt + 1))
            assert last_exc is not None
            raise last_exc

    def _upsert_file_once(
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
        clean_path = path.lstrip("/")
        file_url = self._contents(repo_id, clean_path)
        at_branch = f"?ref={quote(branch, safe='')}"
        raw = content if isinstance(content, bytes) else content.encode("utf-8")
        encoded = base64.b64encode(raw).decode("ascii")
        payload: dict[str, Any] = {
            "content": encoded,
            "message": message,
            "branch": branch,
        }
        if author_name and author_email:
            payload["author"] = {"name": author_name, "email": author_email}
            payload["committer"] = {"name": author_name, "email": author_email}

        existing_sha: str | None = None
        try:
            existing = self._request("GET", f"{file_url}{at_branch}")
            if isinstance(existing, dict):
                existing_sha = existing.get("sha") or None
        except RepoNotFoundError:
            existing_sha = None

        try:
            if existing_sha:
                payload["sha"] = existing_sha
                result = self._request("PUT", file_url, json=payload)
            else:
                result = self._request("POST", file_url, json=payload)
        except SourceControlError as exc:
            # Create raced: another writer already created the path. Adopt by
            # refetching the blob SHA and updating.
            if existing_sha is None and _is_upsert_race(exc):
                try:
                    existing = self._request("GET", f"{file_url}{at_branch}")
                except RepoNotFoundError:
                    raise exc from exc
                if not isinstance(existing, dict) or not existing.get("sha"):
                    raise exc from exc
                payload["sha"] = existing["sha"]
                result = self._request("PUT", file_url, json=payload)
            else:
                raise

        commit_blob = result.get("commit") if isinstance(result, dict) else None
        if isinstance(commit_blob, dict):
            return self._to_commit(commit_blob)
        return Commit(
            sha="",
            message=message.split("\n", 1)[0],
            author=author_name or "",
            date=None,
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
        writes = [item for item in files if item.path]
        if not writes:
            raise ValidationError("upsert_files requires at least one path")
        if expected_head is not None:
            with _branch_write_lock(repo_id, branch):
                return self._upsert_files_on(
                    repo_id=repo_id,
                    files=writes,
                    message=message,
                    branch=branch,
                    author_name=author_name,
                    author_email=author_email,
                    expected_head=expected_head,
                )
        if len(writes) == 1 and not writes[0].delete:
            return self.upsert_file(
                repo_id=repo_id,
                path=writes[0].path,
                content=writes[0].content,
                message=message,
                branch=branch,
                author_name=author_name,
                author_email=author_email,
            )
        with _branch_write_lock(repo_id, branch):
            last_exc: SourceControlError | None = None
            for attempt in range(_UPSERT_MAX_ATTEMPTS):
                try:
                    return self._upsert_files_once(
                        repo_id=repo_id,
                        files=writes,
                        message=message,
                        branch=branch,
                        author_name=author_name,
                        author_email=author_email,
                    )
                except SourceControlError as exc:
                    last_exc = exc
                    if not _is_upsert_race(exc) or attempt + 1 >= _UPSERT_MAX_ATTEMPTS:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            assert last_exc is not None
            raise last_exc

    def _upsert_files_once(
        self,
        *,
        repo_id: str,
        files: Sequence[FileWrite],
        message: str,
        branch: str,
        author_name: str | None = None,
        author_email: str | None = None,
    ) -> Commit:
        ops = self._change_ops(repo_id, files, ref=branch)
        payload = self._change_payload(ops, message, branch, author_name, author_email)
        try:
            result = self._request(
                "POST", self._repo(repo_id, "/contents"), json=payload
            )
        except SourceControlError as exc:
            # Older Gitea builds have no change-files route. Leftover: one
            # Contents-API commit per file.
            if getattr(exc, "status", None) not in (404, 405):
                raise
            last: Commit | None = None
            delete_shas = {
                op["path"]: op["sha"] for op in ops if op["operation"] == "delete"
            }
            for item in files:
                if item.delete:
                    clean_path = item.path.lstrip("/")
                    if clean_path in delete_shas:
                        self._request(
                            "DELETE",
                            self._contents(repo_id, clean_path),
                            json={
                                "sha": delete_shas[clean_path],
                                "message": message,
                                "branch": branch,
                            },
                        )
                    continue
                last = self._upsert_file_once(
                    repo_id=repo_id,
                    path=item.path,
                    content=item.content,
                    message=message,
                    branch=branch,
                    author_name=author_name,
                    author_email=author_email,
                )
            if last is None:  # deletes only: the DELETE route returns no commit
                return Commit(sha="", message=message, author=author_name or "")
            return last
        return self._changed(result, message, author_name)

    def _change_ops(
        self, repo_id: str, files: Sequence[FileWrite], *, ref: str
    ) -> list[dict[str, Any]]:
        """The change-files operations of ``files``, each with the blob sha the
        file has at ``ref`` (Forgejo refuses the commit when it differs): an
        update, or a create for a file ``ref`` lacks; a delete of a file it lacks
        is no operation."""
        ops: list[dict[str, Any]] = []
        at_ref = f"?ref={quote(ref, safe='')}"
        for item in files:
            clean_path = item.path.lstrip("/")
            if not clean_path:
                continue  # an empty path is no write
            try:
                existing = self._request(
                    "GET", f"{self._contents(repo_id, clean_path)}{at_ref}"
                )
            except RepoNotFoundError:
                existing = None
            sha = existing.get("sha") if isinstance(existing, dict) else None
            if item.delete:
                if sha:
                    ops.append({"path": clean_path, "operation": "delete", "sha": sha})
                continue
            raw = (
                item.content
                if isinstance(item.content, bytes)
                else item.content.encode("utf-8")
            )
            op: dict[str, Any] = {
                "path": clean_path,
                "content": base64.b64encode(raw).decode("ascii"),
                "operation": "update" if sha else "create",
            }
            if sha:
                op["sha"] = sha
            ops.append(op)
        if not ops:
            raise ValidationError("upsert_files: nothing to change")
        return ops

    @staticmethod
    def _change_payload(
        ops: list[dict[str, Any]],
        message: str,
        branch: str,
        author_name: str | None,
        author_email: str | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"files": ops, "message": message, "branch": branch}
        if author_name and author_email:
            payload["author"] = {"name": author_name, "email": author_email}
            payload["committer"] = {"name": author_name, "email": author_email}
        return payload

    def _changed(self, result: Any, message: str, author_name: str | None) -> Commit:
        commit_blob = result.get("commit") if isinstance(result, dict) else None
        if isinstance(commit_blob, dict):
            return self._to_commit(commit_blob)
        return Commit(
            sha="",
            message=message.split("\n", 1)[0],
            author=author_name or "",
            date=None,
        )

    def _branch_head(self, repo_id: str, branch: str) -> str | None:
        try:
            found = self._request(
                "GET", self._repo(repo_id, f"/branches/{_segs(branch)}")
            )
        except BranchNotFoundError:
            return None
        if not isinstance(found, dict):
            return None
        return self._to_branch(found).commit_sha or None

    def _upsert_files_on(
        self,
        *,
        repo_id: str,
        files: Sequence[FileWrite],
        message: str,
        branch: str,
        author_name: str | None,
        author_email: str | None,
        expected_head: str,
    ) -> Commit:
        """A commit of ``files`` on ``branch`` only if the branch is at
        ``expected_head`` and the files are as they were there.

        Forgejo has no ref compare-and-swap. The head is checked first (under
        the branch lock, so writers through this process are strict); then every
        operation carries the file's blob as it was at ``expected_head`` (a
        create for a file it lacked), which Forgejo checks in the commit it
        pushes. A writer elsewhere that changed one of these files in between
        makes Forgejo refuse; it is then answered as ``HeadMovedError``. One
        attempt, no retry on the newer head, and no per-file fallback."""
        head = self._branch_head(repo_id, branch)
        if head is None:
            raise BranchNotFoundError(f"{repo_id}@{branch}")
        if head != expected_head:
            raise HeadMovedError(
                f"{branch} is at {head}, not {expected_head}", head=head
            )
        ops = self._change_ops(repo_id, files, ref=expected_head)
        payload = self._change_payload(ops, message, branch, author_name, author_email)
        try:
            result = self._request(
                "POST", self._repo(repo_id, "/contents"), json=payload
            )
        except SourceControlError as exc:
            head = self._branch_head(repo_id, branch)
            if head != expected_head:
                raise HeadMovedError(
                    f"{branch} moved on from {expected_head} (now {head})", head=head
                ) from exc
            if getattr(exc, "status", None) in (404, 405):
                raise NotImplementedError(
                    "Conditional writes need Forgejo's change-files API "
                    "(POST /repos/{owner}/{repo}/contents)"
                ) from exc
            raise
        return self._changed(result, message, author_name)

    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        query = f"?limit={limit}" + (f"&sha={quote(ref, safe='')}" if ref else "")
        result = self._request("GET", self._repo(repo_id, f"/commits{query}"))
        items = result if isinstance(result, list) else []
        return [self._to_commit(c) for c in items]

    def list_branches(self, *, repo_id: str) -> list[Branch]:
        try:
            found = self._pages(self._repo(repo_id, "/branches"))
        except BranchNotFoundError as exc:
            # The list names no branch: its 404 is the repository's.
            raise RepoNotFoundError(str(exc), status=exc.status) from None
        return [self._to_branch(b) for b in found]

    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        branch = self._request(
            "POST",
            self._repo(repo_id, "/branches"),
            json={"new_branch_name": name, "old_ref_name": from_ref},
        )
        return self._to_branch(branch)

    def delete_repo(self, *, repo_id: str) -> None:
        # 204 on success; a missing repo is a 404, mapped to RepoNotFoundError.
        self._request("DELETE", self._repo(repo_id))

    def delete_branch(self, *, repo_id: str, name: str) -> None:
        # The branch name may contain slashes (feature/x): Forgejo's route is a
        # wildcard, so each segment is encoded and the slashes kept.
        path = self._repo(repo_id, f"/branches/{_segs(name)}")
        try:
            self._request("DELETE", path)
        except SourceControlError as exc:
            # Forgejo 9 and 11 answer the delete of a branch that is not there
            # with 500 and no message ("object does not exist" in its log),
            # not 404. The branch's own route says whether it is that: its 404
            # is BranchNotFoundError.
            if exc.status != 500:
                raise
            self._request("GET", path)
            raise

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        """The files that ``head`` changes since its merge base with ``base``
        (git's ``base...head``), each with its status, counts and patch.

        Forgejo's compare gives no usable file list: Forgejo 9 gives none,
        Forgejo 11 gives each commit's files (a path two times when two
        commits change it) with no patch and no counts. The web route
        ``compare/{base}...{head}.diff`` is missing on Forgejo 9. So the
        adapter reads the compare's commits only, takes the merge base from
        their parents, and compares the merge base's tree with the head's
        (``/git/trees``), going into a folder only when its tree changed. It
        makes each text patch from the two blobs (``/git/blobs``) and counts
        its lines. A binary file gets git's "Binary files … differ" line. A
        blob over ``MAX_DIFF_BLOB`` gets no patch. A blob moved to a new path
        with no change is ``renamed`` (not an empty one). The patch is a valid unified diff, but
        its hunks can differ from git's: the lines are matched by
        ``difflib``, not by git's algorithm.
        """
        compare = self._compare(repo_id, base, head)
        commits = [c for c in compare.get("commits") or [] if isinstance(c, dict)]
        if not commits:
            return Diff()
        # Forgejo lists every commit; a shorter list would hide part of the
        # branch and its merge base.
        cut = int(compare.get("total_commits") or 0) > len(commits)
        tip, start = self._diff_ends(repo_id, commits, one_base=True)
        changes: list[tuple[str, dict | None, dict | None]] = []
        cut = self._tree_changes(repo_id, start, tip, "", changes) or cut
        return Diff(files=self._diff_files(repo_id, changes), truncated=cut)

    def _compare(self, repo_id: str, base: str, head: str) -> dict:
        try:
            compare = self._request(
                "GET", self._repo(repo_id, f"/compare/{_segs(base)}...{_segs(head)}")
            )
        except RepoNotFoundError:
            # Forgejo answers 404 for a missing repository and for a base
            # it does not have: the repository says which one it is.
            self._request("GET", self._repo(repo_id))
        except SourceControlError as exc:
            # A head it does not have: 500, with git's "bad revision" that
            # Forgejo shows to an administrator only. The repository and the
            # head's commit say whether it is that.
            if exc.status != 500:
                raise
            self._request("GET", self._repo(repo_id))
            try:
                self._request(
                    "GET",
                    self._repo(
                        repo_id,
                        f"/git/commits/{_seg(head)}?stat=false&verification=false&files=false",
                    ),
                )
            except RepoNotFoundError:
                pass
            else:
                raise
        else:
            return compare if isinstance(compare, dict) else {}
        raise ValidationError(
            f"Unknown commit in {repo_id}: {base}...{head}", status=404
        ) from None

    def _diff_ends(
        self, repo_id: str, commits: list[dict], *, one_base: bool = False
    ) -> tuple[str, str | None]:
        """The head commit of a compare's commits, and their merge base: the
        newest of the parents outside the list (one for each merge of the base
        into the branch). None: the branch shares no history with the base.
        ``one_base``: refuse a branch with several merge bases (a criss-cross
        merge). The diff from one of them can hide a file that the merge
        changes, so who reads it would approve less than what lands."""
        shas = [str(c.get("sha") or "") for c in commits]
        parents: list[str] = []
        for commit in commits:
            for parent in commit.get("parents") or []:
                sha = str((parent or {}).get("sha") or "")
                if sha and sha not in parents:
                    parents.append(sha)
        tip = next((sha for sha in shas if sha not in parents), shas[0])
        outside = [sha for sha in parents if sha not in shas]
        if not outside:
            return tip, None
        # The merge bases are the parents that no other one holds. Two that do
        # not hold each other are no proof of several: a later one can hold both.
        bases: list[str] = []
        for other in outside:
            kept = []
            for base in bases:
                newer = self._newer(repo_id, base, other)
                if newer == base:
                    break  # ``other`` is older: nothing changes
                if newer is None:
                    kept.append(base)
            else:
                bases = [*kept, other]
        if one_base and len(bases) > 1:
            raise ValidationError(
                "The branch has more than one merge base with the base "
                "branch, so its diff would not show all that the merge "
                "changes: merge the base branch into it, then try again.",
                status=409,
            )
        # Several in a criss-cross merge: git also keeps one of them.
        return tip, bases[0]

    def _newer(self, repo_id: str, one: str, other: str) -> str | None:
        """Which of two commits holds the other one. None: neither does."""
        compare = self._request(
            "GET", self._repo(repo_id, f"/compare/{_seg(other)}...{_seg(one)}")
        )
        commits = compare.get("commits") if isinstance(compare, dict) else None
        if not commits:
            return other if isinstance(compare, dict) else None
        # The commits of ``one`` that ``other`` lacks: ``one`` holds ``other``
        # when one of them was made on it.
        made_on = {
            str((parent or {}).get("sha") or "")
            for commit in commits
            if isinstance(commit, dict)
            for parent in commit.get("parents") or []
        }
        return one if other in made_on else None

    def _tree(self, repo_id: str, sha: str) -> dict[str, dict]:
        """The entries of one tree (not recursive), by name, page by page."""
        entries: dict[str, dict] = {}
        for page in range(1, MAX_PAGES + 1):
            result = self._request(
                "GET", self._repo(repo_id, f"/git/trees/{_seg(sha)}?page={page}")
            )
            items = (result.get("tree") if isinstance(result, dict) else None) or []
            for item in items:
                if isinstance(item, dict) and item.get("path"):
                    entries[str(item["path"])] = item
            total = (
                int(result.get("total_count") or 0) if isinstance(result, dict) else 0
            )
            if not items or len(entries) >= total:
                break
        return entries

    def _tree_changes(
        self,
        repo_id: str,
        old: str | None,
        new: str | None,
        prefix: str,
        out: list[tuple[str, dict | None, dict | None]],
    ) -> bool:
        """Add to ``out`` each path whose entry differs between the trees ``old``
        and ``new`` (None: no tree there), as (path, old entry, new entry).
        True when the list passed ``MAX_DIFF_FILES`` and stopped."""
        olds = self._tree(repo_id, old) if old else {}
        news = self._tree(repo_id, new) if new else {}
        for name in sorted(set(olds) | set(news)):
            if len(out) > MAX_DIFF_FILES:
                return True
            a, b = olds.get(name), news.get(name)
            if (
                a
                and b
                and a.get("sha") == b.get("sha")
                and a.get("mode") == b.get("mode")
            ):
                continue
            path = f"{prefix}{name}"
            a_tree = a is not None and a.get("type") == "tree"
            b_tree = b is not None and b.get("type") == "tree"
            if a_tree or b_tree:
                if self._tree_changes(
                    repo_id,
                    str(a["sha"]) if a is not None and a_tree else None,
                    str(b["sha"]) if b is not None and b_tree else None,
                    f"{path}/",
                    out,
                ):
                    return True
                # A file where there was a folder, or the reverse.
                if a is not None and not a_tree:
                    out.append((path, a, None))
                if b is not None and not b_tree:
                    out.append((path, None, b))
                continue
            out.append((path, a, b))
        return len(out) > MAX_DIFF_FILES

    def _diff_files(
        self, repo_id: str, changes: list[tuple[str, dict | None, dict | None]]
    ) -> tuple[DiffFile, ...]:
        changes = sorted(changes[:MAX_DIFF_FILES], key=lambda change: change[0])
        # A blob removed at one path and added at another, unchanged: a rename.
        # Not an empty blob: any two empty files would pair.
        removed = {
            str(a.get("sha")): path
            for path, a, b in changes
            if a is not None and b is None and _renamable(a)
        }
        renamed: dict[str, str] = {}
        for path, a, b in changes:
            if a is None and b is not None and _renamable(b):
                old_path = removed.pop(str(b.get("sha")), None)
                if old_path is not None:
                    renamed[path] = old_path
        gone = set(renamed.values())
        blobs: dict[str, bytes] = {}
        files: list[DiffFile] = []
        for path, a, b in changes:
            if path in gone:
                continue
            if path in renamed:
                files.append(DiffFile(path, "renamed", 0, 0, "", renamed[path]))
                continue
            status = "added" if a is None else "removed" if b is None else "modified"
            patch, additions, deletions = self._entry_patch(repo_id, path, a, b, blobs)
            files.append(DiffFile(path, status, additions, deletions, patch))
        return tuple(files)

    def _entry_patch(
        self,
        repo_id: str,
        path: str,
        a: dict | None,
        b: dict | None,
        blobs: dict[str, bytes],
    ) -> tuple[str | None, int, int]:
        """The patch of one path (from its hunks on, as a forge's ``patch``),
        its added and its removed lines. No patch (None, counts 0) when a side
        is a blob over ``MAX_DIFF_BLOB``, or one the forge did not give whole:
        a reader that must see the file's text (the secret scan) reads the
        whole file then."""
        if (
            a is not None
            and b is not None
            and a.get("sha") == b.get("sha")
            and a.get("type") == b.get("type")
        ):
            return "", 0, 0  # its mode only
        if any(
            entry is not None
            and entry.get("type") != "commit"
            and int(entry.get("size") or 0) > MAX_DIFF_BLOB
            for entry in (a, b)
        ):
            return None, 0, 0  # not read
        sides: list[bytes | list[str]] = []
        for entry in (a, b):
            if entry is None:
                sides.append(b"")
            elif entry.get("type") == "commit":
                # A submodule: git's "Subproject commit" line.
                sides.append([f"Subproject commit {entry.get('sha')}\n"])
            else:
                data = self._blob(repo_id, entry, blobs)
                if data is None:
                    return None, 0, 0
                sides.append(data)
        if any(
            isinstance(side, bytes) and b"\0" in side[:BINARY_PROBE] for side in sides
        ):
            left = "/dev/null" if a is None else f"a/{path}"
            right = "/dev/null" if b is None else f"b/{path}"
            return f"Binary files {left} and {right} differ\n", 0, 0
        old, new = (
            side if isinstance(side, list) else _text_lines(side) for side in sides
        )
        return _unified_patch(old, new)

    def _blob(self, repo_id: str, entry: dict, blobs: dict[str, bytes]) -> bytes | None:
        """The bytes of a tree entry's blob, or None when the forge did not give
        all of them: Forgejo gives an empty ``content`` for a blob over its
        ``[api] DEFAULT_MAX_BLOB_SIZE``, which an admin can set below
        ``MAX_DIFF_BLOB``."""
        sha = str(entry.get("sha"))
        if sha not in blobs:
            blob = self._request("GET", self._repo(repo_id, f"/git/blobs/{_seg(sha)}"))
            content = blob.get("content") if isinstance(blob, dict) else None
            try:
                blobs[sha] = base64.b64decode(content or "")
            except (binascii.Error, TypeError, ValueError):
                return None
        data = blobs[sha]
        return data if len(data) == int(entry.get("size") or 0) else None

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
        payload: dict[str, Any] = {
            "title": title,
            "body": body,
            "head": source_branch,
            "base": target_branch,
        }
        if reviewers:
            payload["assignees"] = reviewers
        pull = self._request_as(
            as_user, "POST", self._repo(repo_id, "/pulls"), json=payload
        )
        return self._to_proposal(repo_id, pull)

    def list_proposals(self, *, repo_id: str, state: str = "open") -> list[Proposal]:
        items = self._pages(
            self._repo(repo_id, f"/pulls?state={quote(state, safe='')}")
        )
        return [self._to_proposal(repo_id, p) for p in items]

    def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
        pull = self._request("GET", self._repo(repo_id, f"/pulls/{int(number)}"))
        return self._to_proposal(repo_id, pull, self._count_approvals(repo_id, number))

    def opened_by(self, *, repo_id: str, number: int, external_id: str) -> bool:
        # By the accounts' numeric ids: a rename changes the login only, also one
        # between these two reads.
        ids = {self._account_id(user) for user in self._bound_users(external_id)}
        if not ids:
            return False
        pull = self._request("GET", self._repo(repo_id, f"/pulls/{int(number)}"))
        author = pull.get("user") if isinstance(pull, dict) else None
        return self._account_id(author) in ids

    @staticmethod
    def _account_id(user: object) -> int:
        found = user.get("id") if isinstance(user, dict) else None
        # -1 is Forgejo's "Ghost", for an account that was deleted.
        if type(found) is not int or found == 0:
            raise SourceControlError("Forgejo gave no id of a user")
        return found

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
        # EditPullRequestOption: state, base, title, body. The rule of every
        # adapter (proposal_update_steps) and the target branch are checked
        # before anything is sent.
        path = self._repo(repo_id, f"/pulls/{int(number)}")
        pull = self._request("GET", path)
        steps = proposal_update_steps(
            name=f"{repo_id}#{int(number)}",
            current=self._normalize_state(pull),
            source_branch=self._source_branch(pull),
            state=state,
            target_branch=target_branch,
        )
        if target_branch is not None:
            try:
                self._request(
                    "GET", self._repo(repo_id, f"/branches/{_segs(target_branch)}")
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
            if not payload:
                continue
            try:
                pull = self._request("PATCH", path, json=payload)
            except BranchNameConflictError as exc:
                # 409: an open pull request from this source into that target.
                raise ValidationError(str(exc), status=exc.status) from None
        return self._to_proposal(repo_id, pull, self._count_approvals(repo_id, number))

    def _count_approvals(self, repo_id: str, number: int) -> int:
        reviews = self._request(
            "GET", self._repo(repo_id, f"/pulls/{int(number)}/reviews")
        )
        items = reviews if isinstance(reviews, list) else []
        return sum(
            1 for r in items if r.get("state") == "APPROVED" and not r.get("dismissed")
        )

    def get_proposal_diff(self, *, repo_id: str, number: int) -> Diff:
        files = self._request("GET", self._repo(repo_id, f"/pulls/{int(number)}/files"))
        items = files if isinstance(files, list) else []
        # The files endpoint returns metadata only (no `patch` hunks), so fetch
        # the raw unified diff and attach each file's hunks by path.
        try:
            raw = self._request(
                "GET", self._repo(repo_id, f"/pulls/{int(number)}.diff"), raw=True
            )
        except SourceControlError:
            raw = ""
        patches = _split_unified_diff(raw if isinstance(raw, str) else "")
        return Diff(files=tuple(self._to_diff_file(f, patches) for f in items))

    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        result = self._request(
            "GET", self._repo(repo_id, f"/pulls/{int(number)}/commits")
        )
        items = result if isinstance(result, list) else []
        return [self._to_commit(c) for c in items]

    def list_comments(self, *, repo_id: str, number: int) -> list[Comment]:
        """The comments of the pull request (``/issues/{n}/comments``) and the
        comments on a line, which are in its reviews
        (``/pulls/{n}/reviews/{id}/comments``), in time order. A review's own
        body is not a comment: ``list_reviews`` gives it. A pending review is
        a draft, and is left out."""
        found = self._request(
            "GET", self._repo(repo_id, f"/issues/{int(number)}/comments")
        )
        comments = [
            self._to_comment(c) for c in (found if isinstance(found, list) else [])
        ]
        reviews = self._pages(self._repo(repo_id, f"/pulls/{int(number)}/reviews"))
        for review in reviews:
            if review.get("state") == "PENDING" or not review.get("comments_count"):
                continue
            comments += self._review_comments(repo_id, number, review.get("id"))
        return sorted(comments, key=lambda c: c.created_at or "")

    def _review_comments(
        self, repo_id: str, number: int, review_id: object
    ) -> list[Comment]:
        found = self._request(
            "GET",
            self._repo(
                repo_id, f"/pulls/{int(number)}/reviews/{_seg(review_id)}/comments"
            ),
        )
        return [
            self._to_line_comment(c)
            for c in (found if isinstance(found, list) else [])
            if isinstance(c, dict)
        ]

    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        result = self._request(
            "GET", self._repo(repo_id, f"/actions/tasks?limit={int(limit)}")
        )
        runs = result.get("workflow_runs", []) if isinstance(result, dict) else []
        return [self._to_workflow_run(r) for r in runs]

    def list_reviews(self, *, repo_id: str, number: int) -> list[Review]:
        reviews = self._request(
            "GET", self._repo(repo_id, f"/pulls/{int(number)}/reviews")
        )
        items = reviews if isinstance(reviews, list) else []
        # Keep only meaningful, current review events: drop dismissed/stale ones
        # and the "review requested" placeholders that carry no submitted state.
        return [
            self._to_review(r)
            for r in items
            if not r.get("dismissed") and r.get("state") in _REVIEW_STATES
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
        if path is not None:
            review = self._request(
                "POST",
                self._repo(repo_id, f"/pulls/{int(number)}/reviews"),
                json={
                    "event": "COMMENT",
                    "body": body,
                    "comments": [{"path": path, "body": body, "new_position": line}],
                },
            )
            # The review holds the comment on the line: give that comment, as
            # list_comments gives it (its own id).
            for comment in self._review_comments(repo_id, number, review.get("id")):
                if comment.body == body:
                    return comment
            return Comment(
                id=str(review.get("id", "")),
                path=path,
                line=line,
                body=body,
                author=self._actor(review),
                created_at=review.get("submitted_at"),
            )
        comment = self._request(
            "POST",
            self._repo(repo_id, f"/issues/{int(number)}/comments"),
            json={"body": body},
        )
        return self._to_comment(comment)

    def submit_review(
        self, *, repo_id: str, number: int, event: str, body: str = ""
    ) -> Review:
        forge_event = _REVIEW_EVENTS.get(event.lower(), event.upper())
        review = self._request(
            "POST",
            self._repo(repo_id, f"/pulls/{int(number)}/reviews"),
            json={"event": forge_event, "body": body},
        )
        return self._to_review(review)

    def list_checks(self, *, repo_id: str, number: int) -> list[Check]:
        pull = self._request("GET", self._repo(repo_id, f"/pulls/{int(number)}"))
        sha = (pull.get("head", {}) or {}).get("sha")
        if not sha:
            return []
        statuses = self._request(
            "GET", self._repo(repo_id, f"/commits/{_seg(sha)}/statuses")
        )
        items = statuses if isinstance(statuses, list) else []
        return [self._to_check(s) for s in items]

    def set_branch_protection(
        self,
        *,
        repo_id: str,
        branch: str,
        required_approvals: int | None = None,
        required_checks: list[str] | None = None,
        service_only: bool = False,
    ) -> None:
        rule: dict[str, Any] = {}
        if required_approvals is not None:
            rule["enable_approvals_whitelist"] = False
            rule["required_approvals"] = required_approvals
        if required_checks is not None:
            rule["enable_status_check"] = bool(required_checks)
            rule["status_check_contexts"] = list(required_checks)
        if service_only:
            me = self._own_login()
            rule.update(
                {
                    "enable_push": True,
                    "enable_push_whitelist": True,
                    "push_whitelist_usernames": [me],
                    "push_whitelist_teams": [],
                    "push_whitelist_deploy_keys": False,
                    # A pattern here opens its files to every writer.
                    "unprotected_file_patterns": "",
                    "enable_merge_whitelist": True,
                    "merge_whitelist_usernames": [me],
                    "merge_whitelist_teams": [],
                    "apply_to_admins": True,
                }
            )
        if service_only:
            self._guard(repo_id, branch, rule)
            return
        exact = _exact(branch)
        names = [n for n in (exact, _pattern(branch)) if n is not None]
        held = [n for n in names if self._rule(repo_id, n) is not None]
        for name in held:
            self._change_rule(repo_id, name, rule)
        if not held:
            # A rule of the branch's own name replaces the pattern rule that
            # held it (`release/*`): it starts with all that rule asks for.
            _, asks = self._in_force(repo_id, branch)
            self._make_rule(repo_id, names[0], {**asks, **rule})

    def _guard(self, repo_id: str, branch: str, rule: dict[str, Any]) -> None:
        """One rule on the branch, named as a pattern that holds only it
        (`[m]ain`). On Forgejo 11, who may write can rename a branch: a
        rule of its exact name goes with it, and another branch can then take
        the name with no protection. Forgejo refuses to rename a branch that a
        pattern holds.

        The exact name wins over each pattern, and an older pattern over a
        younger one. So a rule of the exact name gives its settings to the
        pattern and goes, and it stays, or is made, when an older pattern
        (`release/*`) wins over ours: that is an error on a Forgejo that
        renames."""
        name, exact = _pattern(branch), _exact(branch)
        own = self._rule(repo_id, name)
        old = self._rule(repo_id, exact) if exact is not None else None
        if own is None:
            asks = old
            if asks is None:
                _, asks = self._in_force(repo_id, branch)
            self._make_rule(repo_id, name, {**asks, **rule})
        else:
            self._change_rule(repo_id, name, {**(old or {}), **rule})
        if exact is not None and old is not None:
            if self._older_pattern(repo_id, branch):
                self._change_rule(repo_id, exact, rule)
                self._no_rename(repo_id, branch)
                return
            self._request("DELETE", self._rule_path(repo_id, exact))
        try:
            wins, asks = self._in_force(repo_id, branch)
        except BranchNotFoundError:
            return  # deleted: the rule waits for it
        if wins == name:
            return
        if exact is None:
            raise SourceControlError(OLDER_PATTERN.format(branch=branch))
        self._make_rule(repo_id, exact, {**(old or asks), **rule})
        self._no_rename(repo_id, branch)

    def _no_rename(self, repo_id: str, branch: str) -> None:
        """An error on a Forgejo that renames branches, for one that a rule of
        its exact name protects. A Forgejo without the call answers 405."""
        missing = f"abi-{secrets.token_hex(16)}"
        try:
            self._request(
                "PATCH",
                self._repo(repo_id, f"/branches/{missing}"),
                json={"name": f"{missing}-2"},
            )
        except SourceControlError as exc:
            if exc.status == 405:
                return
            if exc.status != 404:
                raise
        raise SourceControlError(OLDER_PATTERN.format(branch=branch))

    def _older_pattern(self, repo_id: str, branch: str) -> bool:
        """Whether a pattern rule at least as old as the platform's may hold the
        branch, and so win over it."""
        rules = self._request("GET", self._repo(repo_id, "/branch_protections"))
        since = {
            str(r.get("rule_name")): _since(r.get("created_at"))
            for r in rules or []
            if isinstance(r, dict)
        }
        own = since.pop(_pattern(branch), datetime.max.replace(tzinfo=UTC))
        return any(
            made <= own and _may_hold(name, branch) for name, made in since.items()
        )

    def _rule_path(self, repo_id: str, name: str) -> str:
        return self._repo(repo_id, f"/branch_protections/{_seg(name)}")

    def _rule(self, repo_id: str, name: str) -> dict[str, Any] | None:
        """The settings of the rule of this name; None without one."""
        try:
            rule = self._request("GET", self._rule_path(repo_id, name))
        except (RepoNotFoundError, BranchNotFoundError):
            return None
        return {k: v for k, v in (rule or {}).items() if k not in _RULE_OWN}

    def _change_rule(self, repo_id: str, name: str, rule: dict[str, Any]) -> None:
        self._request("PATCH", self._rule_path(repo_id, name), json=rule)

    def _make_rule(self, repo_id: str, name: str, rule: dict[str, Any]) -> None:
        try:
            self._request(
                "POST",
                self._repo(repo_id, "/branch_protections"),
                json={**rule, "branch_name": name, "rule_name": name},
            )
        except AccessDeniedError:
            # "Branch protection already exist": another writer made it.
            if self._rule(repo_id, name) is None:
                raise
            self._change_rule(repo_id, name, rule)

    def _in_force(self, repo_id: str, branch: str) -> tuple[str, dict[str, Any]]:
        """The name and the settings of the rule in force on a branch; empty when
        no rule holds it. Forgejo names that rule only for a branch that is
        there: without the branch this is an error, since a rule made for it
        would take it out of the pattern's rule when it comes."""
        try:
            found = self._request(
                "GET", self._repo(repo_id, f"/branches/{_seg(branch)}")
            )
        except (RepoNotFoundError, BranchNotFoundError):
            self._request("GET", self._repo(repo_id))  # or the repository is not
            raise BranchNotFoundError(
                f"Branch {branch} is not in {repo_id}", status=404
            ) from None
        name = str((found or {}).get("effective_branch_protection_name") or "")
        if not name:
            return "", {}
        rule = self._rule(repo_id, name)
        if rule is None:
            # The branch would lose what the rule asks for.
            raise SourceControlError(f"Forgejo does not give its rule {name}")
        return name, rule

    def _own_login(self) -> str:
        """The name of the account whose token this adapter holds."""
        if self._login is None:
            me = self._request("GET", "/user")
            login = str((me or {}).get("login") or "")
            if not login:
                raise SourceControlError("Forgejo did not name the adapter's account")
            self._login = login
        return self._login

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
        payload: dict[str, Any] = {"Do": method}
        if head_sha is not None:
            # MergePullRequestOption.head_commit_id: Forgejo merges only while
            # the pull request's head is that commit (else 409).
            payload["head_commit_id"] = head_sha
        path = self._repo(repo_id, f"/pulls/{int(number)}/merge")
        for wait in (*MERGE_CHECKING_WAITS, None):
            if target_branch is not None:
                pull = self._request(
                    "GET", self._repo(repo_id, f"/pulls/{int(number)}")
                )
                base = (pull.get("base") if isinstance(pull, dict) else None) or {}
                check_target(repo_id, number, str(base.get("ref") or ""), target_branch)
            try:
                result = self._request_as(as_user, "POST", path, json=payload)
                break
            except MergeBlockedError as exc:
                # Only the answer of a pull request that Forgejo still checks
                # (or that conflicts): nothing merged, and the same merge can go
                # through in a moment.
                if _MERGE_CHECKING not in str(exc).lower():
                    raise
                if wait is None:
                    raise self._still_refused(repo_id, number, head_sha, exc) from None
                time.sleep(wait)
        if isinstance(result, dict) and result.get("sha"):
            return MergeResult(
                merged=True, sha=result.get("sha"), message=result.get("message")
            )
        return MergeResult(merged=True, sha=None, message=None)

    def _still_refused(
        self,
        repo_id: str,
        number: int,
        head_sha: str | None,
        refused: MergeBlockedError,
    ) -> SourceControlError:
        """The error of a merge that Forgejo still answers "Please try again
        later" after every wait: a conflict, or a check that takes longer.

        Forgejo 9 and 11 give the same 405 for both, and the pull request
        tells only ``mergeable: false`` (``conflicted_files`` is null). So it
        reads the pull request: a head that is not ``head_sha`` any more is
        ``ProposalHeadChangedError``, as Forgejo says once its check ends. Else
        it finds the merge base of the live base and head (as ``get_diff``:
        the pull request's ``merge_base`` is from Forgejo's last check, which
        may be before the last push), and tells each path that both sides
        changed as git's merge would (``_conflicting_paths``). A path that
        conflicts is ``MergeConflictError``. Anything else stays
        ``MergeBlockedError``: no conflict found, a pull request that is
        mergeable, a read that fails, or ``CONFLICT_READ_BUDGET`` spent (the
        text then says "not all paths compared" when some were not).
        """
        with _read_deadline(CONFLICT_READ_BUDGET):
            try:
                pull = self._request(
                    "GET", self._repo(repo_id, f"/pulls/{int(number)}")
                )
                if not isinstance(pull, dict):
                    return refused
                head = str((pull.get("head") or {}).get("sha") or "")
                if head_sha is not None and head and head != head_sha:
                    return ProposalHeadChangedError("head out of date", status=409)
                base = str((pull.get("base") or {}).get("sha") or "")
                if pull.get("mergeable") or not (head and base):
                    return refused
                start = self._merge_base(repo_id, base, head)
                if start is None:
                    return refused
                paths, complete = self._conflicting_paths(repo_id, start, base, head)
            # A failed read is the refusal: ``requests``' errors are OSError,
            # a body that is not JSON a ValueError.
            except (
                SourceControlError,
                OSError,
                ValueError,
                TypeError,
                _ReadBudgetSpent,
            ):
                return refused
        if paths:
            shown = ", ".join(paths[:_CONFLICT_PATHS_SHOWN])
            more = len(paths) - _CONFLICT_PATHS_SHOWN
            if more > 0:
                shown += f" and {more} more"
            return MergeConflictError(
                f"merge conflict: changed on both sides: {shown}",
                status=refused.status,
            )
        if not complete:
            return MergeBlockedError(
                f"{refused} (not all paths compared)", status=refused.status
            )
        return refused

    def _merge_base(self, repo_id: str, base: str, head: str) -> str | None:
        """The merge base of two commits, from the compare's commits (as
        ``get_diff``). None: the head is in the base, they share no history,
        or the compare does not list all the head's commits."""
        compare = self._compare(repo_id, base, head)
        commits = [c for c in compare.get("commits") or [] if isinstance(c, dict)]
        if not commits or int(compare.get("total_commits") or 0) > len(commits):
            return None
        return self._diff_ends(repo_id, commits)[1]

    def _conflicting_paths(
        self, repo_id: str, start: str, base: str, head: str
    ) -> tuple[list[str], bool]:
        """The paths that git's merge of ``head`` into ``base`` (merge base
        ``start``) stops on, and whether all the paths were compared.

        It compares the trees (at most ``MAX_DIFF_FILES`` paths a side) and
        takes each path that both sides changed, each to its own entry. Its
        mode and its blob merge as in git: one side's change, or the same
        change on both sides, merges. Two different modes, a change against a
        removal, or two different new files conflict. Two different contents
        of a text file: ``_lines_conflict`` (at most
        ``MAX_CONFLICT_LINE_MERGES`` paths; a read that fails or a spent
        budget leaves the path not compared)."""
        on_base: list[tuple[str, dict | None, dict | None]] = []
        on_head: list[tuple[str, dict | None, dict | None]] = []
        cut = self._tree_changes(repo_id, start, base, "", on_base)
        cut = self._tree_changes(repo_id, start, head, "", on_head) or cut
        ours = {path: (old, new) for path, old, new in on_base}
        theirs = {path: (old, new) for path, old, new in on_head}
        both = sorted(
            path
            for path in theirs
            if path in ours and not _same_entry(ours[path][1], theirs[path][1])
        )
        conflicts: list[str] = []
        blobs: dict[str, bytes] = {}
        merges = 0
        for path in both:
            old, mine = ours[path]
            other = theirs[path][1]
            verdict = _entry_conflict(old, mine, other)
            # None comes only with the three entries.
            if verdict is None and old and mine and other:
                if merges >= MAX_CONFLICT_LINE_MERGES:
                    cut = True
                    continue
                merges += 1
                try:
                    verdict = self._lines_conflict(repo_id, (old, mine, other), blobs)
                except _ReadBudgetSpent:
                    cut = True
                    break
                except (SourceControlError, OSError, ValueError, TypeError):
                    cut = True
                    continue
            if verdict:
                conflicts.append(path)
        return conflicts, not cut

    def _lines_conflict(
        self,
        repo_id: str,
        entries: tuple[dict, dict, dict],
        blobs: dict[str, bytes],
    ) -> bool:
        """Whether git's merge of two changes of one file conflicts: the
        merge base's, the base's and the head's blobs (``entries``). A blob
        over ``MAX_DIFF_BLOB``, one that the forge does not give whole, or a
        binary one conflicts (git merges no binary file). Else its lines
        (``_changes_touch``)."""
        if any(int(entry.get("size") or 0) > MAX_DIFF_BLOB for entry in entries):
            return True
        datas: list[bytes] = []
        for entry in entries:
            data = self._blob(repo_id, entry, blobs)
            if data is None or b"\0" in data[:BINARY_PROBE]:
                return True
            datas.append(data)
        old, ours, theirs = (_text_lines(data) for data in datas)
        return _changes_touch(old, ours, theirs)

    def mint_git_token(self, *, user_id: str, external_id: str | None = None) -> str:
        return self.mint_revocable_git_token(
            user_id=user_id, external_id=external_id
        ).token

    def mint_revocable_git_token(
        self, *, user_id: str, external_id: str | None = None
    ) -> GitToken:
        # ``user_id`` is the forge USERNAME. Forgejo/Gitea's token endpoint
        # requires BASIC auth as the user and rejects admin-token + Sudo
        # ("auth required"). So the admin resets a throwaway password, then we
        # basic-auth as the user to mint a scoped token (the password is never
        # persisted or returned). Token names must be unique per user. The
        # PATCH keeps the user's binding to its principal (login_name).
        name = f"{GIT_TOKEN_PREFIX}{user_id}-{secrets.token_hex(4)}"
        token = self._as_user(
            user_id,
            external_id,
            "POST",
            "/tokens",
            json={"name": name, "scopes": ["write:repository"]},
        )
        return GitToken(
            name=str(token.get("name") or name),
            token=str(token.get("sha1") or token.get("token") or ""),
        )

    def revoke_git_token(
        self, *, user_id: str, name: str, external_id: str | None = None
    ) -> bool:
        # The same endpoint family as the mint: BASIC auth as the user. A token
        # that is gone already answers 404, which is not an error here.
        try:
            self._as_user(user_id, external_id, "DELETE", f"/tokens/{_seg(name)}")
        except RepoNotFoundError:
            return False
        return True

    def list_git_tokens(
        self, *, user_id: str, external_id: str | None = None
    ) -> list[str]:
        names: list[str] = []
        page = 1
        while True:
            items = self._as_user(
                user_id, external_id, "GET", f"/tokens?limit={PAGE_SIZE}&page={page}"
            )
            if not isinstance(items, list):
                raise SourceControlError(f"Forgejo gave no tokens of {user_id}")
            if not items:
                break
            names += [str(item.get("name") or "") for item in items]
            page += 1
        return sorted(n for n in names if n.startswith(GIT_TOKEN_PREFIX))

    def _as_user(
        self,
        user_id: str,
        external_id: str | None,
        method: str,
        tail: str,
        **sent: Any,
    ) -> Any:
        """A call of the user's own endpoints, with BASIC auth as the user. The
        throwaway password that the admin set is kept in memory for the next
        call, so that two calls at the same moment do not cancel each other's.
        Another process can set its own meanwhile: a refused password is set
        again, once."""
        path = f"/users/{_seg(user_id)}{tail}"
        with self._passwords_guard:
            lock = self._password_locks.setdefault(user_id.lower(), threading.Lock())
        with lock:
            password = self._passwords.get(user_id.lower())
            if password is not None:
                try:
                    return self._request(
                        method, path, basic_auth=(user_id, password), **sent
                    )
                except AccessDeniedError as exc:
                    if exc.status != 401:
                        raise
                    del self._passwords[user_id.lower()]
            password = self._user_password(user_id, external_id)
            self._passwords[user_id.lower()] = password
            return self._request(method, path, basic_auth=(user_id, password), **sent)

    def _user_password(self, user_id: str, external_id: str | None) -> str:
        """A new throwaway password of the forge user, set by the admin for the
        token endpoints; never persisted or returned."""
        password = secrets.token_urlsafe(24)
        if not external_id:
            # The PATCH writes the binding too: keep the one the account has.
            user = self._user(user_id) or {}
            external_id = str(user.get("login_name") or "")
        self._bind(
            user_id,
            external_id or user_id,
            password=password,
            must_change_password=False,
        )
        return password

    def mint_repo_token(
        self, *, repo_id: str, permission: str = "write", ttl_seconds: int = 3600
    ) -> RepoToken:
        del repo_id, permission, ttl_seconds
        raise NotImplementedError(
            "mint_repo_token is not supported by the Forgejo adapter: Forgejo has "
            "no token limited to one repository; use mint_git_token, a token of "
            "the caller's forge user"
        )

    def revoke_repo_token(self, *, repo_id: str, token: str) -> None:
        del repo_id, token
        raise NotImplementedError(
            "revoke_repo_token is not supported by the Forgejo adapter: it mints "
            "no repository token"
        )

    # -- mappers ------------------------------------------------------------

    @staticmethod
    def _to_repo(repo: dict) -> Repo:
        account = repo.get("owner", {}) or {}
        owner = account.get("login", "")
        return Repo(
            id=str(repo.get("id", "")),
            name=repo.get("name", ""),
            owner=owner,
            default_branch=repo.get("default_branch", ""),
            clone_url=repo.get("clone_url", ""),
            html_url=repo.get("html_url", ""),
            description=repo.get("description") or "",
            private=bool(repo.get("private", True)),
            empty=bool(repo.get("empty", False)),
            updated_at=repo.get("updated_at"),
            owner_id=str(account.get("id") or ""),
        )

    @staticmethod
    def _to_branch(branch: dict) -> Branch:
        return Branch(
            name=branch.get("name", ""),
            commit_sha=(branch.get("commit", {}) or {}).get("id", ""),
            protected=bool(branch.get("protected", False)),
        )

    @staticmethod
    def _to_diff_file(file: dict, patches: dict[str, str] | None = None) -> DiffFile:
        patches = patches or {}
        path = file.get("filename", file.get("path", ""))
        old = file.get("previous_filename")
        patch = (
            file.get("patch")
            or patches.get(path)
            or (patches.get(old) if old else None)
        )
        return DiffFile(
            path=path,
            status=file.get("status", ""),
            additions=int(file.get("additions", 0)),
            deletions=int(file.get("deletions", 0)),
            patch=patch,
            old_path=old,
        )

    @classmethod
    def _to_proposal(cls, repo_id: str, pull: dict, approvals: int = 0) -> Proposal:
        return Proposal(
            id=str(pull.get("id", "")),
            number=int(pull.get("number", 0)),
            title=pull.get("title", ""),
            body=pull.get("body", "") or "",
            state=cls._normalize_state(pull),
            source_branch=cls._source_branch(pull),
            target_branch=(pull.get("base", {}) or {}).get("ref", ""),
            author=cls._actor(pull),
            mergeable=bool(pull.get("mergeable", False)),
            approvals=approvals,
            html_url=pull.get("html_url", ""),
            head_sha=(pull.get("head", {}) or {}).get("sha") or None,
        )

    @staticmethod
    def _source_branch(pull: dict) -> str:
        """The branch the pull request came from. Once that branch is deleted, ``ref`` is
        ``refs/pull/<n>/head``: only ``label`` still has the name. Not for a fork that
        is gone (its ``repo_id`` is -1): that name is no branch of this repository."""
        head = pull.get("head") or {}
        ref = str(head.get("ref") or "")
        own = head.get("repo_id") == (pull.get("base") or {}).get("repo_id")
        if ref.startswith("refs/pull/") and own:
            return str(head.get("label") or "") or ref
        return ref

    @staticmethod
    def _normalize_state(pull: dict) -> str:
        if pull.get("merged"):
            return PROPOSAL_MERGED
        if pull.get("state") == "closed":
            return PROPOSAL_CLOSED
        return PROPOSAL_OPEN

    @staticmethod
    def _to_workflow_run(r: dict) -> WorkflowRun:
        return WorkflowRun(
            id=int(r.get("id", 0) or 0),
            name=r.get("name", "") or "",
            workflow_id=r.get("workflow_id", "") or "",
            display_title=r.get("display_title", "") or "",
            run_number=int(r.get("run_number", 0) or 0),
            event=r.get("event", "") or "",
            status=r.get("status", "") or "",
            head_branch=r.get("head_branch", "") or "",
            head_sha=r.get("head_sha", "") or "",
            url=r.get("url", "") or "",
            created_at=r.get("created_at"),
            run_started_at=r.get("run_started_at"),
            updated_at=r.get("updated_at"),
        )

    @staticmethod
    def _to_commit(entry: dict) -> Commit:
        commit = entry.get("commit", {}) or {}
        author = commit.get("author", {}) or {}
        return Commit(
            sha=entry.get("sha", ""),
            message=(commit.get("message", "") or "").split("\n", 1)[0],
            author=author.get("name", ""),
            date=author.get("date"),
        )

    @classmethod
    def _to_comment(cls, comment: dict) -> Comment:
        return Comment(
            id=str(comment.get("id", "")),
            path=comment.get("path"),
            line=comment.get("line"),
            body=comment.get("body", ""),
            author=cls._actor(comment),
            created_at=comment.get("created_at"),
        )

    @classmethod
    def _to_line_comment(cls, comment: dict) -> Comment:
        # A review comment's line: ``position`` on the new side, else
        # ``original_position`` on the old side (0: none).
        line = comment.get("position") or comment.get("original_position") or None
        return Comment(
            id=str(comment.get("id", "")),
            path=comment.get("path") or None,
            line=int(line) if line else None,
            body=comment.get("body", "") or "",
            author=cls._actor(comment),
            created_at=comment.get("created_at"),
        )

    @classmethod
    def _to_review(cls, review: dict) -> Review:
        return Review(
            id=str(review.get("id", "")),
            state=_REVIEW_STATES.get(review.get("state", ""), REVIEW_COMMENT),
            body=review.get("body", "") or "",
            author=cls._actor(review),
            submitted_at=review.get("submitted_at"),
        )

    @staticmethod
    def _to_check(status: dict) -> Check:
        state = status.get("status", status.get("state", ""))
        if state in _CHECK_SUCCESS:
            normalized = CHECK_SUCCESS
        elif state in _CHECK_FAILURE:
            normalized = CHECK_FAILURE
        else:
            normalized = CHECK_PENDING
        return Check(
            name=status.get("context", ""),
            status=normalized,
            conclusion=status.get("description"),
        )

    @staticmethod
    def _actor(payload: dict) -> str:
        user = payload.get("user", {}) or {}
        return user.get("login", "") or payload.get("author", "")


def _default_session() -> Any:
    import requests

    return requests.Session()


def _safe_text(response: Any) -> str:
    text = getattr(response, "text", "") or ""
    return text.strip()


def _split_unified_diff(text: str) -> dict[str, str]:
    """Split a raw unified diff into per-file hunks, keyed by both the old and
    new path so a DiffFile can be matched by filename. The returned patch starts
    at the first ``@@`` hunk (the file header is dropped), matching what the
    Gitea/Forgejo ``patch`` field would contain when present."""
    patches: dict[str, str] = {}
    if not text:
        return patches
    for chunk in re.split(r"(?m)^(?=diff --git )", text):
        if not chunk.startswith("diff --git"):
            continue
        header = chunk.splitlines()[0]
        m = re.match(r"diff --git a/(.+?) b/(.+)$", header)
        at = chunk.find("\n@@")
        if at == -1:
            # No hunk: a binary file keeps git's "Binary files … differ" line.
            at = chunk.find("\nBinary files ")
        if not m or at == -1:
            continue
        patch = chunk[at + 1 :]
        patches[m.group(1).strip()] = patch
        patches[m.group(2).strip()] = patch
    return patches


def _entry_conflict(
    old: dict | None, ours: dict | None, theirs: dict | None
) -> bool | None:
    """git's merge of one path's tree entries that both sides changed, each to
    its own entry: True, a conflict; False, it merges; None, the contents of
    both sides must merge line by line."""
    if old is None or ours is None or theirs is None:
        return True  # a change against a removal, or two new files
    if any(entry.get("type") != "blob" for entry in (old, ours, theirs)):
        return True  # a submodule, or a file against a folder
    o, a, b = (entry.get("mode") for entry in (old, ours, theirs))
    if a != o and b != o and a != b:
        return True
    o, a, b = (entry.get("sha") for entry in (old, ours, theirs))
    if a == o or b == o or a == b:
        return False
    return None


def _changed_ranges(
    old: list[str], new: list[str]
) -> list[tuple[int, int, tuple[str, ...]]]:
    """Each change from ``old`` to ``new``: its range of ``old``'s lines
    (``start``, ``stop``; an empty range for lines added) and its new lines."""
    return [
        (i1, i2, tuple(new[j1:j2]))
        for tag, i1, i2, j1, j2 in _line_opcodes(old, new)
        if tag != "equal"
    ]


def _changes_touch(old: list[str], ours: list[str], theirs: list[str]) -> bool:
    """Whether a change of ``ours`` and a change of ``theirs`` (both from
    ``old``) overlap or touch: git's merge then conflicts. The same change on
    both sides merges. The changes are ``difflib``'s, not git's: they can
    differ when lines repeat."""
    mine, other = _changed_ranges(old, ours), _changed_ranges(old, theirs)
    i = j = 0
    while i < len(mine) and j < len(other):
        a, b = mine[i], other[j]
        if a == b:
            i, j = i + 1, j + 1
        elif a[1] < b[0]:
            i += 1
        elif b[1] < a[0]:
            j += 1
        else:
            return True
    return False


def _same_entry(a: dict | None, b: dict | None) -> bool:
    """Two tree entries with the same blob and mode (or both None: removed)."""
    if a is None or b is None:
        return a is b
    return a.get("sha") == b.get("sha") and a.get("mode") == b.get("mode")


def _renamable(entry: dict) -> bool:
    return entry.get("type") == "blob" and int(entry.get("size") or 0) > 0


def _text_lines(data: bytes) -> list[str]:
    """The lines of a text blob as git splits them: at each ``\\n`` only, each
    line with its ``\\n`` (the last one may have none)."""
    text = data.decode("utf-8", errors="replace")
    return [line for line in re.split(r"(?<=\n)", text) if line]


def _hunk_range(start: int, stop: int) -> str:
    # git's (and difflib's) form: "start,count", "start" for one line, and the
    # line before for none.
    count = stop - start
    if count == 1:
        return str(start + 1)
    if count == 0:
        return f"{start},0"
    return f"{start + 1},{count}"


def _line_opcodes(
    old: list[str], new: list[str]
) -> list[tuple[str, int, int, int, int]]:
    """``difflib``'s opcodes from ``old`` to ``new``, its equal neighbours joined.
    The lines both sides start and end with are equal blocks before the match:
    a small change in a long file gets exact hunks. ``difflib``'s autojunk stays
    on: without it, a 1 MiB file of repeated lines takes minutes."""
    size = min(len(old), len(new))
    head = 0
    while head < size and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < size - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    mid_old, mid_new = old[head : len(old) - tail], new[head : len(new) - tail]
    codes = [("equal", 0, head, 0, head)]
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
        None, mid_old, mid_new
    ).get_opcodes():
        codes.append((tag, i1 + head, i2 + head, j1 + head, j2 + head))
    codes.append(("equal", len(old) - tail, len(old), len(new) - tail, len(new)))
    joined: list[tuple[str, int, int, int, int]] = []
    for code in codes:
        if code[1] == code[2] and code[3] == code[4]:
            continue
        if joined and joined[-1][0] == code[0] == "equal":
            last = joined.pop()
            code = ("equal", last[1], code[2], last[3], code[4])
        joined.append(code)
    return joined


def _hunks(
    codes: list[tuple[str, int, int, int, int]], context: int = 3
) -> list[list[tuple[str, int, int, int, int]]]:
    """The opcodes in hunks, ``context`` equal lines around each change (as
    ``difflib.SequenceMatcher.get_grouped_opcodes``)."""
    if not any(code[0] != "equal" for code in codes):
        return []
    codes = list(codes)
    if codes[0][0] == "equal":
        _, i1, i2, j1, j2 = codes[0]
        codes[0] = ("equal", max(i1, i2 - context), i2, max(j1, j2 - context), j2)
    if codes[-1][0] == "equal":
        _, i1, i2, j1, j2 = codes[-1]
        codes[-1] = ("equal", i1, min(i2, i1 + context), j1, min(j2, j1 + context))
    groups: list[list[tuple[str, int, int, int, int]]] = []
    group: list[tuple[str, int, int, int, int]] = []
    for tag, i1, i2, j1, j2 in codes:
        if tag == "equal" and i2 - i1 > 2 * context:
            group.append((tag, i1, min(i2, i1 + context), j1, min(j2, j1 + context)))
            groups.append(group)
            group = []
            i1, j1 = max(i1, i2 - context), max(j1, j2 - context)
        group.append((tag, i1, i2, j1, j2))
    if group and not (len(group) == 1 and group[0][0] == "equal"):
        groups.append(group)
    return groups


def _unified_patch(old: list[str], new: list[str]) -> tuple[str, int, int]:
    """The hunks of a unified diff from ``old`` to ``new`` (three lines of
    context, no file header), with its added and removed lines. A last line
    with no newline gets git's "\\ No newline at end of file"."""
    out: list[str] = []
    additions = deletions = 0

    def emit(sign: str, lines: list[str]) -> None:
        for line in lines:
            if line.endswith("\n"):
                out.append(f"{sign}{line}")
            else:
                out.append(f"{sign}{line}\n\\ No newline at end of file\n")

    for group in _hunks(_line_opcodes(old, new)):
        first, last = group[0], group[-1]
        out.append(
            f"@@ -{_hunk_range(first[1], last[2])} +{_hunk_range(first[3], last[4])} @@\n"
        )
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                emit(" ", old[i1:i2])
                continue
            if tag in ("replace", "delete"):
                emit("-", old[i1:i2])
                deletions += i2 - i1
            if tag in ("replace", "insert"):
                emit("+", new[j1:j2])
                additions += j2 - j1
    return "".join(out), additions, deletions
