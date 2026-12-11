from __future__ import annotations

import base64
import functools
import posixpath
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from typing import Any, TypeVar
from urllib.parse import quote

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
    REVIEW_PENDING,
    AccessDeniedError,
    Branch,
    BranchNameConflictError,
    BranchNotFoundError,
    Check,
    Comment,
    Commit,
    ContentEntry,
    Diff,
    DiffFile,
    FileContent,
    FileWrite,
    ISourceControlAdapter,
    MergeBlockedError,
    MergeConflictError,
    MergeResult,
    Proposal,
    ProposalNotFoundError,
    Repo,
    RepoExistsError,
    RepoNotFoundError,
    Review,
    SourceControlError,
    ValidationError,
    WorkflowRun,
)
from naas_abi_core.utils.Logger import logger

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
_UPSERT_RETRY_MARKERS = (
    "pushrejected",
    "cannot lock ref",
    "but expected",
    "sha does not match",
    "invalid sha",
    "already exists",
)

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


# How long a git token lives: a working day. Forgejo tokens do not expire on
# their own; ``mint_git_token`` deletes them once past this.
DEFAULT_GIT_TOKEN_TTL_SECONDS = 8 * 3600


# 50 000 items at 50 a page: far more than a listing holds.
_MAX_PAGES = 1000


def _pages(
    fetch: Callable[[int], Any], key: Callable[[dict[str, Any]], str]
) -> Iterator[list[dict[str, Any]]]:
    """The new items of each page of a listing (``fetch(page)``, from 1), until
    a page brings none. The server caps a page (``[api] MAX_RESPONSE_ITEMS``, 50
    by default, may be less): a short page is not the last one, an empty page
    is. An item seen before (``key``) is not new, and a page limit stops the
    loop too: a server that ignores ``page`` gives the same page again."""
    seen: set[str] = set()
    for page in range(1, _MAX_PAGES + 1):
        result = fetch(page)
        items = result if isinstance(result, list) else []
        new = [i for i in items if isinstance(i, dict) and key(i) not in seen]
        if not new:
            return
        seen.update(key(i) for i in new)
        yield new


def _repo_key(repo: dict[str, Any]) -> str:
    owner = (repo.get("owner") or {}).get("login")
    return str(repo.get("id") or repo.get("full_name") or f"{owner}/{repo.get('name')}")


class ForgejoAdapter(ISourceControlAdapter):
    """Secondary adapter for Forgejo/Gitea over its REST API (v1).

    Headless: a backend service holds the deployment admin token and acts on
    behalf of users. The ``session`` is injectable (anything with a
    ``requests``-style ``.request()``), so the adapter is unit-testable without
    a network. ``repo_id`` is the ``"owner/name"`` string.
    """

    def __init__(
        self,
        *,
        base_url: str,
        admin_token: str,
        organization: str = "",
        timeout: int = 30,
        session: Any | None = None,
        git_token_ttl_seconds: int = DEFAULT_GIT_TOKEN_TTL_SECONDS,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._admin_token = admin_token
        self._git_token_ttl = max(60, int(git_token_ttl_seconds))
        self._organization = organization
        self._timeout = timeout
        self._session = session if session is not None else _default_session()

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
        sudo: str | None = None,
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
        if sudo and basic_auth is None:
            # The admin token acts as ``sudo``: the forge records and checks
            # that user (author, reviewer, merger), never the administrator.
            headers["Sudo"] = sudo
        response = self._session.request(
            method, url, headers=headers, json=json, timeout=self._timeout
        )
        status = getattr(response, "status_code", 0)
        if status >= 400:
            self._raise_for_status(status, _safe_text(response), path)
        if raw:
            return getattr(response, "text", "") or ""
        if not getattr(response, "content", b""):
            return {}
        return response.json()

    @staticmethod
    def _raise_for_status(status: int, detail: str, path: str) -> None:
        if status in (401, 403):
            raise AccessDeniedError(detail or "access denied", status=status)
        if status == 404:
            if "/pulls/" in path or path.endswith("/pulls"):
                raise ProposalNotFoundError(detail or "proposal not found", status=status)
            if "/branches" in path:
                raise BranchNotFoundError(detail or "branch not found", status=status)
            raise RepoNotFoundError(detail or "repo not found", status=status)
        if status == 405:
            # The merge endpoint returns 405 when branch protection forbids the
            # merge (insufficient approvals / failing required checks / not ready).
            raise MergeBlockedError(detail or "merge blocked", status=status)
        if status == 409:
            # On the merge endpoint a 409 is a merge conflict; elsewhere (branch
            # creation) it is a branch-name conflict.
            if path.endswith("/merge"):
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

    def find_user(self, *, external_id: str) -> str | None:
        found = self._request(
            "GET",
            f"/admin/users?source_id=0&login_name={quote(external_id, safe='')}",
        )
        users = [
            u
            for u in (found if isinstance(found, list) else [])
            if str(u.get("login_name") or "") == external_id
        ]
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
        # Every page (``_pages``).
        def fetch(page: int) -> Any:
            result = self._request("GET", f"/repos/search?limit=50&page={page}")
            return result.get("data", []) if isinstance(result, dict) else result

        return [self._to_repo(r) for items in _pages(fetch, _repo_key) for r in items]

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

    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        try:
            self._request(
                "DELETE", self._repo(repo_id, f"/collaborators/{_seg(username)}")
            )
        except SourceControlError as exc:
            if exc.status != 404:
                raise  # 404: not a collaborator, or no such repository

    def list_user_repos(self, *, username: str) -> list[str]:
        # As the user: every repository it reaches, page by page; its own are
        # not collaborations.
        repo_ids: list[str] = []
        listing = _pages(
            lambda page: self._request(
                "GET", f"/user/repos?limit=50&page={page}", sudo=username
            ),
            _repo_key,
        )
        for items in listing:
            for repo in items:
                owner = str((repo.get("owner") or {}).get("login") or "")
                full_name = str(repo.get("full_name") or "")
                # Collaborations only: a repository reached through a team is
                # none, and remove_collaborator cannot take it away.
                if (
                    full_name
                    and owner.lower() != username.lower()
                    and self._is_collaborator(full_name, username)
                ):
                    repo_ids.append(full_name)
        return repo_ids

    def _is_collaborator(self, repo_id: str, username: str) -> bool:
        """Whether ``username`` is a collaborator of ``repo_id``. A check the
        forge does not answer counts as one: IAM is then asked, and the
        removal still runs, rather than the whole mint failing."""
        try:
            self._request(
                "GET", self._repo(repo_id, f"/collaborators/{_seg(username)}")
            )
        except SourceControlError as exc:
            if exc.status == 404:
                return False
            logger.warning(
                f"Whether {username} is a collaborator of {repo_id} could not be "
                f"read ({exc.status}): taken as one"
            )
        return True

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
    ) -> Commit:
        writes = [item for item in files if item.path]
        if not writes:
            raise ValidationError("upsert_files requires at least one path")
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
        ops: list[dict[str, Any]] = []
        at_branch = f"?ref={quote(branch, safe='')}"
        for item in files:
            clean_path = item.path.lstrip("/")
            if not clean_path:
                continue  # an empty path is no write
            file_url = self._contents(repo_id, clean_path)
            if item.delete:
                # Forgejo needs the blob sha to delete; a missing file is a no-op.
                try:
                    existing = self._request("GET", f"{file_url}{at_branch}")
                except RepoNotFoundError:
                    continue
                if isinstance(existing, dict) and existing.get("sha"):
                    ops.append(
                        {
                            "path": clean_path,
                            "operation": "delete",
                            "sha": existing["sha"],
                        }
                    )
                continue
            raw = (
                item.content
                if isinstance(item.content, bytes)
                else item.content.encode("utf-8")
            )
            op: dict[str, Any] = {
                "path": clean_path,
                "content": base64.b64encode(raw).decode("ascii"),
                "operation": "create",
            }
            try:
                existing = self._request("GET", f"{file_url}{at_branch}")
                if isinstance(existing, dict) and existing.get("sha"):
                    op["operation"] = "update"
                    op["sha"] = existing["sha"]
            except RepoNotFoundError:
                pass
            ops.append(op)
        if not ops:
            raise ValidationError("upsert_files: nothing to change")

        payload: dict[str, Any] = {
            "files": ops,
            "message": message,
            "branch": branch,
        }
        if author_name and author_email:
            payload["author"] = {"name": author_name, "email": author_email}
            payload["committer"] = {"name": author_name, "email": author_email}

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

        commit_blob = result.get("commit") if isinstance(result, dict) else None
        if isinstance(commit_blob, dict):
            return self._to_commit(commit_blob)
        return Commit(
            sha="",
            message=message.split("\n", 1)[0],
            author=author_name or "",
            date=None,
        )

    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        query = f"?limit={limit}" + (f"&sha={quote(ref, safe='')}" if ref else "")
        result = self._request("GET", self._repo(repo_id, f"/commits{query}"))
        items = result if isinstance(result, list) else []
        return [self._to_commit(c) for c in items]

    def list_branches(self, *, repo_id: str) -> list[Branch]:
        # Every page, until an empty one: the server caps a page
        # (MAX_RESPONSE_ITEMS, 50 by default, may be less). A page limit stops
        # a server that ignores ``page`` (it gives the same page again).
        listing = _pages(
            lambda page: self._request(
                "GET", self._repo(repo_id, f"/branches?limit=50&page={page}")
            ),
            lambda b: str(b.get("name") or ""),
        )
        return [self._to_branch(b) for items in listing for b in items]

    def get_branch(self, *, repo_id: str, name: str) -> Branch:
        # A wildcard route, as for delete: each segment encoded, slashes kept.
        # Forgejo reads ``refs/heads/<name>`` only; a 404 is BranchNotFoundError.
        branch = self._request("GET", self._repo(repo_id, f"/branches/{_segs(name)}"))
        found = self._to_branch(branch if isinstance(branch, dict) else {})
        if found.name != name:
            raise BranchNotFoundError(name)
        return found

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
        self._request("DELETE", self._repo(repo_id, f"/branches/{_segs(name)}"))

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        compare = self._request(
            "GET", self._repo(repo_id, f"/compare/{_segs(base)}...{_segs(head)}")
        )
        files = compare.get("files", []) if isinstance(compare, dict) else []
        return Diff(files=tuple(self._to_diff_file(f) for f in files))

    def create_proposal(
        self,
        *,
        repo_id: str,
        title: str,
        body: str,
        source_branch: str,
        target_branch: str,
        reviewers: list[str] | None = None,
        actor: str | None = None,
    ) -> Proposal:
        payload: dict[str, Any] = {
            "title": title,
            "body": body,
            "head": source_branch,
            "base": target_branch,
        }
        if reviewers:
            payload["assignees"] = reviewers
        pull = self._request(
            "POST", self._repo(repo_id, "/pulls"), json=payload, sudo=actor
        )
        return self._to_proposal(repo_id, pull)

    def list_proposals(self, *, repo_id: str, state: str = "open") -> list[Proposal]:
        pulls = self._request(
            "GET", self._repo(repo_id, f"/pulls?state={quote(state, safe='')}")
        )
        items = pulls if isinstance(pulls, list) else []
        return [self._to_proposal(repo_id, p) for p in items]

    def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
        pull = self._request("GET", self._repo(repo_id, f"/pulls/{int(number)}"))
        return self._to_proposal(repo_id, pull, self._count_approvals(repo_id, number))

    def _count_approvals(self, repo_id: str, number: int) -> int:
        reviews = self._request("GET", self._repo(repo_id, f"/pulls/{int(number)}/reviews"))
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
            raw = self._request("GET", self._repo(repo_id, f"/pulls/{int(number)}.diff"), raw=True)
        except SourceControlError:
            raw = ""
        patches = _split_unified_diff(raw if isinstance(raw, str) else "")
        return Diff(files=tuple(self._to_diff_file(f, patches) for f in items))

    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        result = self._request("GET", self._repo(repo_id, f"/pulls/{int(number)}/commits"))
        items = result if isinstance(result, list) else []
        return [self._to_commit(c) for c in items]

    def list_comments(self, *, repo_id: str, number: int) -> list[Comment]:
        comments = self._request(
            "GET", self._repo(repo_id, f"/issues/{int(number)}/comments")
        )
        items = comments if isinstance(comments, list) else []
        return [self._to_comment(c) for c in items]

    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        result = self._request(
            "GET", self._repo(repo_id, f"/actions/tasks?limit={int(limit)}")
        )
        runs = result.get("workflow_runs", []) if isinstance(result, dict) else []
        return [self._to_workflow_run(r) for r in runs]

    def list_reviews(self, *, repo_id: str, number: int) -> list[Review]:
        reviews = self._request("GET", self._repo(repo_id, f"/pulls/{int(number)}/reviews"))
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
        actor: str | None = None,
    ) -> Comment:
        if path is not None:
            review = self._request(
                "POST",
                self._repo(repo_id, f"/pulls/{int(number)}/reviews"),
                json={
                    "event": "COMMENT",
                    "body": body,
                    "comments": [
                        {"path": path, "body": body, "new_position": line}
                    ],
                },
                sudo=actor,
            )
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
            sudo=actor,
        )
        return self._to_comment(comment)

    def submit_review(
        self,
        *,
        repo_id: str,
        number: int,
        event: str,
        body: str = "",
        actor: str | None = None,
    ) -> Review:
        forge_event = _REVIEW_EVENTS.get(event.lower(), event.upper())
        review = self._request(
            "POST",
            self._repo(repo_id, f"/pulls/{int(number)}/reviews"),
            json={"event": forge_event, "body": body},
            sudo=actor,
        )
        return self._to_review(review)

    def list_checks(self, *, repo_id: str, number: int) -> list[Check]:
        pull = self._request("GET", self._repo(repo_id, f"/pulls/{int(number)}"))
        sha = (pull.get("head", {}) or {}).get("sha")
        if not sha:
            return []
        statuses = self._request("GET", self._repo(repo_id, f"/commits/{_seg(sha)}/statuses"))
        items = statuses if isinstance(statuses, list) else []
        return [self._to_check(s) for s in items]

    def set_branch_protection(
        self,
        *,
        repo_id: str,
        branch: str,
        required_approvals: int,
        required_checks: list[str],
    ) -> None:
        self._request(
            "POST",
            self._repo(repo_id, "/branch_protections"),
            json={
                "branch_name": branch,
                "enable_approvals_whitelist": False,
                "required_approvals": required_approvals,
                "enable_status_check": bool(required_checks),
                "status_check_contexts": required_checks,
            },
        )

    def required_approvals(self, *, repo_id: str, branch: str) -> int:
        rules = self._request("GET", self._repo(repo_id, "/branch_protections"))
        required = 0
        for rule in rules if isinstance(rules, list) else []:
            pattern = str(rule.get("rule_name") or rule.get("branch_name") or "")
            if pattern and _glob_match(pattern, branch):
                required = max(required, int(rule.get("required_approvals") or 0))
        return required

    def merge(
        self,
        *,
        repo_id: str,
        number: int,
        method: str = "merge",
        actor: str | None = None,
    ) -> MergeResult:
        result = self._request(
            "POST",
            self._repo(repo_id, f"/pulls/{int(number)}/merge"),
            json={"Do": method},
            sudo=actor,
        )
        if isinstance(result, dict) and result.get("sha"):
            return MergeResult(
                merged=True, sha=result.get("sha"), message=result.get("message")
            )
        return MergeResult(merged=True, sha=None, message=None)

    def mint_git_token(
        self, *, user_id: str, external_id: str | None = None, label: str = ""
    ) -> str:
        # ``user_id`` is the forge USERNAME. Forgejo/Gitea's token endpoints
        # require BASIC auth as the user and reject admin-token + Sudo
        # ("auth required"). So the admin resets a throwaway password, then we
        # basic-auth as the user (the password is never persisted or returned).
        # Forgejo tokens never expire: the name carries the end of the token's
        # life (``abi-<label>-<unix end>-<hex>``), and each mint deletes the
        # user's tokens past it (and those named before, with no end).
        def mint(password: str) -> str:
            now = int(time.time())
            self._delete_expired(user_id, password, now)
            token = self._request(
                "POST",
                f"/users/{_seg(user_id)}/tokens",
                json={
                    "name": (
                        f"abi-{_token_label(label)}-{now + self._git_token_ttl}"
                        f"-{secrets.token_hex(4)}"
                    ),
                    "scopes": ["write:repository"],
                },
                basic_auth=(user_id, password),
            )
            return str(token.get("sha1") or token.get("token") or "")

        return self._as_user(user_id, external_id or user_id, mint)

    def revoke_git_tokens(self, *, user_id: str, label: str | None = None) -> int:
        user = self._user(user_id)
        if user is None:
            return 0
        wanted = None if label is None else _token_label(label)

        def revoke(password: str) -> int:
            revoked = 0
            for token_id, token_label, _end in self._abi_tokens(user_id, password):
                if wanted is None or token_label == wanted:
                    self._delete_token(user_id, password, token_id)
                    revoked += 1
            return revoked

        # The PATCH keeps the user's binding to its principal (login_name).
        return self._as_user(user_id, str(user.get("login_name") or user_id), revoke)

    def sweep_git_tokens(self) -> int:
        """Each forge user bound to a principal: of the local source
        (``source_id`` 0, as ``find_user`` reads bindings: never an LDAP or
        OAuth user, whose source the password reset would change), its
        ``login_name`` set and not its own login, and no administrator. Its
        expired ``abi-`` tokens go. A user the sweep cannot act as (two-factor
        authentication, a prohibited login) is logged and skipped."""
        swept = 0
        listing = _pages(
            lambda page: self._request(
                "GET", f"/admin/users?source_id=0&limit=50&page={page}"
            ),
            lambda u: str(u.get("id") or u.get("login")),
        )
        for users in listing:
            for user in users:
                login = str(user.get("login") or "")
                bound = str(user.get("login_name") or "")
                if (
                    not login
                    or user.get("is_admin")
                    or int(user.get("source_id") or 0) != 0
                    or not bound
                    or bound == login
                ):
                    continue
                try:
                    swept += self._as_user(
                        login,
                        bound,
                        functools.partial(
                            self._delete_expired, login, now=int(time.time())
                        ),
                    )
                except SourceControlError as exc:
                    if exc.status != 404:  # 404: gone since it was listed
                        logger.warning(
                            f"The expired git tokens of forge user {login} were not "
                            f"revoked ({exc.status}): {exc}"
                        )
        return swept

    def _delete_expired(self, username: str, password: str, now: int) -> int:
        deleted = 0
        for token_id, _label, end in self._abi_tokens(username, password):
            if end is None or end <= now:
                self._delete_token(username, password, token_id)
                deleted += 1
        return deleted

    def _as_user(
        self, username: str, external_id: str, work: Callable[[str], _T]
    ) -> _T:
        """Run ``work(password)`` with a throwaway password set for
        ``username``: one at a time for a user in this process (a reset would
        refuse the other's basic auth), tried once again after a 401 (another
        process reset it in between)."""
        with _user_lock(username):
            for attempt in (1, 2):
                password = self._user_password(username, external_id)
                try:
                    return work(password)
                except AccessDeniedError as exc:
                    if exc.status != 401 or attempt == 2:
                        raise
        raise AssertionError("unreachable")

    def _user_password(self, username: str, external_id: str) -> str:
        """A throwaway password the admin sets for ``username`` (keeping its
        binding to ``external_id``), to call the token endpoints as it."""
        password = secrets.token_urlsafe(24)
        self._bind(
            username, external_id, password=password, must_change_password=False
        )
        return password

    def _abi_tokens(
        self, username: str, password: str
    ) -> list[tuple[str, str | None, int | None]]:
        """``(id, label, end)`` of each token ``mint_git_token`` made for the
        user; ``end`` None for one named before tokens carried their end."""
        found: list[tuple[str, str | None, int | None]] = []
        listing = _pages(
            lambda page: self._request(
                "GET",
                f"/users/{_seg(username)}/tokens?limit=50&page={page}",
                basic_auth=(username, password),
            ),
            lambda t: str(t.get("id")),
        )
        for items in listing:
            for token in items:
                parsed = _parse_token_name(str(token.get("name") or ""))
                if parsed is not None and token.get("id") is not None:
                    found.append((str(token["id"]), *parsed))
        return found

    def _delete_token(self, username: str, password: str, token_id: str) -> None:
        try:
            self._request(
                "DELETE",
                f"/users/{_seg(username)}/tokens/{_seg(token_id)}",
                basic_auth=(username, password),
            )
        except SourceControlError as exc:
            if exc.status != 404:
                raise  # 404: already gone

    # -- mappers ------------------------------------------------------------

    @staticmethod
    def _to_repo(repo: dict) -> Repo:
        owner = (repo.get("owner", {}) or {}).get("login", "")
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
        patch = file.get("patch") or patches.get(path) or (patches.get(old) if old else None)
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
            source_branch=(pull.get("head", {}) or {}).get("ref", ""),
            target_branch=(pull.get("base", {}) or {}).get("ref", ""),
            author=cls._actor(pull),
            mergeable=bool(pull.get("mergeable", False)),
            approvals=approvals,
            html_url=pull.get("html_url", ""),
        )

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


_USER_LOCKS: dict[str, threading.Lock] = {}
_USER_LOCKS_GUARD = threading.Lock()
_T = TypeVar("_T")


def _user_lock(username: str) -> threading.Lock:
    """One lock per forge user, for the calls that reset its password."""
    with _USER_LOCKS_GUARD:
        return _USER_LOCKS.setdefault(username.lower(), threading.Lock())


def _glob_match(pattern: str, name: str) -> bool:
    """A branch protection rule's glob, as Forgejo reads it: ``*`` and ``?``
    stop at ``/``, ``**`` crosses it."""
    regex = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            regex += ".*"
            i += 2
        elif pattern[i] == "*":
            regex += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            regex += "[^/]"
            i += 1
        else:
            regex += re.escape(pattern[i])
            i += 1
    return re.fullmatch(regex, name) is not None


def _token_label(label: str) -> str:
    """What a token is for, as its name carries it: lowercase letters, digits
    and ``-``; ``git`` when nothing names it."""
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40] or "git"


def _parse_token_name(name: str) -> tuple[str | None, int | None] | None:
    """``(label, end)`` of a token ``mint_git_token`` named
    (``abi-<label>-<end>-<hex>``); ``(None, None)`` for one named before
    (``abi-<user>-<hex>``, no end); None for a token it did not make."""
    if not name.startswith("abi-"):
        return None
    head, _, _hex = name.rpartition("-")
    label_part, _, end = head.rpartition("-")
    if not label_part.startswith("abi-") or not end.isdigit():
        return (None, None)
    return (label_part[len("abi-") :], int(end))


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
        if not m or at == -1:
            continue
        patch = chunk[at + 1 :]
        patches[m.group(1).strip()] = patch
        patches[m.group(2).strip()] = patch
    return patches
