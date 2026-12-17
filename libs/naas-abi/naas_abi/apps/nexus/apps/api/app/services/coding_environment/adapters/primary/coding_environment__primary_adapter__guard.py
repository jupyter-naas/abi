"""What the coding-environment and code-review routers share (HTTP side).

The kernel decides on repositories and environments with the user's role
(``repo_access``); this module turns its answers into HTTP:

* ``authorize_repo`` / ``authorize_environment``: 404 for what the workspace
  does not own, 403 for what the caller sees but may not do;
* ``KernelRoute``: a kernel refusal (``PermissionDeniedError`` when the caller
  sees the resource, ``ResourceNotFoundError`` when not) that a handler lets
  through is a 403 or a 404, never a 500;
* ``source_control_error``: a forge error as its status;
* ``require_path`` / ``require_ref``: a file path or a ref from the request
  names something inside the repository, or the request is a 422;
* ``require_served_ref``: a request's ref on the shared repository is an
  existing branch (not another workspace's office branch), passed on as its
  commit id, or a full commit id, or 404; ``require_served_branch``: the same,
  passed on as the branch's name, and never a commit id (a proposal's ends, a
  checkout); ``require_requested_branch``: a branch name with no lookup (a
  branch to delete); ``require_own_branch``: a new branch's name is not
  another workspace's office branch, or 404.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.routing import APIRoute
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.repo_access import (
    AuthorizationUnavailable,
    EnvironmentNotInWorkspace,
    RefNotServed,
    RepoAccessDenied,
    RepoNotInWorkspace,
    foreign_office_branch,
    requested_branch,
    served_branch,
    served_ref,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.repo_access import (
    authorize_environment as _authorize_environment,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.repo_access import (
    authorize_repo as _authorize_repo,
)
from naas_abi_core.services.iam.IAMPorts import (
    IIAMService,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.source_control.names import file_path_ok, ref_ok
from naas_abi_core.services.source_control.SourceControlPorts import (
    AccessDeniedError,
    BranchNotFoundError,
    RepoNotFoundError,
    SourceControlError,
    ValidationError,
)


def require_path(path: str, *, root_ok: bool = False) -> None:
    """A file path inside the repository's tree (no dot, empty or ``.git``
    segment, no query, fragment or control character), or 422."""
    if not file_path_ok(path, root_ok=root_ok):
        raise HTTPException(status_code=422, detail="Invalid path.")


def require_ref(ref: str | None, what: str = "ref") -> None:
    """A branch, tag or commit name by git's rules (never an option), or 422.
    ``None`` is the default branch."""
    if ref is not None and not ref_ok(ref):
        raise HTTPException(status_code=422, detail=f"Invalid {what}.")


def require_own_branch(repo_id: str, name: str | None, workspace_id: str) -> None:
    """404 for a new branch's name that is an office branch of another
    workspace in the shared repository (``repo_access.foreign_office_branch``)."""
    if foreign_office_branch(repo_id, name, workspace_id):
        raise HTTPException(status_code=404, detail="Branch not found.")


async def require_served_ref(
    sc: Any, repo_id: str, ref: str | None, workspace_id: str
) -> str | None:
    """``repo_access.served_ref`` as HTTP: the commit to read at, or 404 for a
    ref the code section does not serve on the shared repository."""
    return await _served(served_ref, sc, repo_id, ref, workspace_id)


async def require_served_branch(
    sc: Any, repo_id: str, ref: str | None, workspace_id: str
) -> str | None:
    """``repo_access.served_branch`` as HTTP: the branch name to pass on, or 404."""
    return await _served(served_branch, sc, repo_id, ref, workspace_id)


def require_requested_branch(repo_id: str, name: str | None, workspace_id: str) -> str | None:
    """``repo_access.requested_branch`` as HTTP: the branch name, with no
    lookup (a branch to delete, a checkout with no forge), or 404."""
    try:
        return requested_branch(repo_id, name, workspace_id)
    except RefNotServed as exc:
        raise HTTPException(status_code=404, detail="Branch not found.") from exc


async def _served(
    lookup: Any, sc: Any, repo_id: str, ref: str | None, workspace_id: str
) -> str | None:
    try:
        return await run_in_threadpool(lookup, sc, repo_id, ref, workspace_id)
    except RefNotServed as exc:
        raise HTTPException(status_code=404, detail="Branch not found.") from exc
    except SourceControlError as exc:
        raise source_control_error(exc) from exc


def get_iam(request: Request) -> IIAMService | None:
    """The engine's IAM, or None when no engine is loaded (nothing is granted)."""
    iam = getattr(request.app.state, "iam", None)
    if iam is not None:
        return iam
    try:
        from naas_abi import ABIModule  # noqa: PLC0415

        services = ABIModule.get_instance().engine.services
        iam = services.iam if services.iam_available() else None
    except Exception:
        return None
    request.app.state.iam = iam
    return iam


async def authorize_repo(
    iam: IIAMService | None, repo_id: str, workspace_id: str, *, write: bool
) -> None:
    """``repo_access.authorize_repo`` as HTTP: 404 for a repository this
    workspace does not have, 403 for one it has but the caller may not use so."""
    try:
        await run_in_threadpool(_authorize_repo, iam, repo_id, workspace_id, write=write)
    except RepoNotInWorkspace as exc:
        raise HTTPException(status_code=404, detail="Repository not found.") from exc
    except RepoAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AuthorizationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


async def authorize_environment(
    iam: IIAMService | None, environment_id: str, workspace_id: str
) -> None:
    """``repo_access.authorize_environment`` as HTTP: 404 for an environment of
    another workspace."""
    try:
        await run_in_threadpool(_authorize_environment, iam, environment_id, workspace_id)
    except EnvironmentNotInWorkspace as exc:
        raise HTTPException(status_code=404, detail="Environment not found.") from exc
    except AuthorizationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def source_control_error(exc: SourceControlError) -> HTTPException:
    """A forge error as HTTP: what the caller may not see is 404, a refusal 403,
    anything else the forge's failure (502)."""
    if isinstance(exc, RepoNotFoundError | BranchNotFoundError):
        status_code = 404
    elif isinstance(exc, AccessDeniedError):
        status_code = 403
    elif isinstance(exc, ValidationError):
        status_code = 422
    else:
        status_code = 502
    return HTTPException(status_code=status_code, detail=str(exc) or type(exc).__name__)


class KernelRoute(APIRoute):
    """A route whose kernel refusals answer 403 (the caller sees the resource)
    or 404 (it does not), whatever the handler caught."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            try:
                return await handler(request)
            except PermissionDeniedError as exc:
                raise HTTPException(
                    status_code=403, detail="You do not have permission to do this"
                ) from exc
            except ResourceNotFoundError as exc:
                raise HTTPException(status_code=404, detail="Not found") from exc

        return guarded
