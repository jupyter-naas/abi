"""The repositories a project may name, over HTTP: routes of ``/api/work``.

Paths (under ``/api/work``):

* ``GET /workspaces/{workspace_id}/repositories``: the repositories that a change of a
  project of the workspace takes (``WorkService``'s check of a project's repository):
  those of the default forge the caller may list (``source_control:ListRepos``), and
  those of a named forge that are also placed in this workspace. Each one gives its id
  as a project stores it (``acme/app``, ``github:acme/app``), its forge, its default
  branch, its web address and whether it is placed in this workspace; the workspace's own
  come first. ``available`` is false when the engine has no ``source_control``. A forge
  that does not answer is named in ``unanswered``, and the others still list: a page must
  not say that a repository of that forge is gone.
* ``GET /workspaces/{workspace_id}/repositories/branches?repository=<id>``: the branches
  of that repository the caller may list, the default one marked. A task's own branch is
  left out: no project lands on one. 404 for a repository
  the caller may not read; 503 with ``Retry-After`` when its forge does not answer.

The rules of the work routes hold (``work__primary_adapter__FastAPI``): off (404) unless
the engine has the ``work`` service and the caller may use the feature ``work`` in the
workspace. No other feature is needed. Both read as the caller: IAM filters each list.

Only the named forges that hold a repository placed in the workspace are asked: the
others can give none.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz, runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__FastAPI import (  # noqa: E501
    ERRORS,
    RETRY_AFTER_SECONDS,
    WorkspaceId,
    _not_found,
    _require_feature,
    _service,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__models import (  # noqa: E501
    SHORT,
    BranchOption,
    ForgeName,
    RepositoryBranches,
    RepositoryList,
    RepositoryOption,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import (
    IAMError,
    IAMNotFoundError,
    PermissionDeniedError,
)
from naas_abi_core.services.source_control.iam_catalog import CATALOG
from naas_abi_core.services.source_control.names import full_repo_id, split_repo_id
from naas_abi_core.services.source_control.SourceControlPorts import (
    AccessDeniedError,
    Repo,
    RepoNotFoundError,
    SourceControlError,
    ValidationError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
    repo_key,
)
from naas_abi_core.services.work.branches import choosable_branch
from naas_abi_core.services.work.projects.domain.models import repository_ok
from naas_abi_core.services.work.WorkPorts import Work

logger = logging.getLogger(__name__)

SOURCE_CONTROL = CATALOG.service

router = APIRouter(
    dependencies=[Depends(get_current_user_required)], route_class=KernelRoute, responses=ERRORS
)


def get_source_control(request: Request) -> SourceControlService | None:
    """The engine's ``source_control`` service (or its NATS client), or None when the
    engine has none."""
    service = getattr(request.app.state, "source_control", None)
    if service is not None:
        return service
    from naas_abi import ABIModule  # noqa: PLC0415

    try:
        services = ABIModule.get_instance().engine.services
    except ValueError:  # no engine here: nothing to list
        return None
    # Out of the ``try``: an error here must not read as "no source control".
    if not services.source_control_available():
        return None
    request.app.state.source_control = services.source_control
    return services.source_control


# -- placements ----------------------------------------------------------------------


def _inside(placed: str, container: str) -> bool:
    return placed == container or placed.startswith(f"{container}/")


def _in_workspace(iam: Any, repository: str, container: str) -> bool:
    """Whether the repository is placed in the workspace, as ``WorkService`` checks it."""
    canonical = ServiceGuard(CATALOG, lambda: iam).canonical_id("repo", repo_key(repository))
    placement = iam.placement_of(SOURCE_CONTROL, canonical)
    return placement is not None and _inside(placement.container, container)


def _named_forges(iam: Any, container: str) -> list[str]:
    """The named forges that hold a repository placed in the workspace. Read as ``api``:
    the caller sees none of the placements, only what they may list of these forges."""
    with as_service_account("api"):
        placed = [
            p.id_key for p in iam.list_placements(SOURCE_CONTROL) if _inside(p.container, container)
        ]
    forges = {(split_repo_id(unquote(key.split("/", 1)[0])) or ("", ""))[0] for key in placed}
    return sorted(forges - {""})


# -- the web address -------------------------------------------------------------------


def _public_base() -> str:
    """The default forge's public address, when the deployment names one. Read at call time:
    ``naas_abi`` replaces ``config.settings`` when it starts."""
    settings = nexus_config.settings
    if "coding_git_public_base" not in settings.model_fields_set:
        return ""
    return settings.coding_git_public_base.rstrip("/")


def _url(repo: Repo) -> str | None:
    """The repository's page on its forge; None when it has none (a repository on disk)."""
    if urlsplit(repo.html_url).scheme not in ("http", "https"):
        return None
    base = "" if repo.forge else _public_base()
    return f"{base}/{repo.owner}/{repo.name}" if base else repo.html_url


def _host(url: str | None) -> str:
    """The host of an address, with no login in it."""
    return urlsplit(url).netloc.rpartition("@")[2] if url else ""


# -- the routes --------------------------------------------------------------------------


def _listed(source_control: SourceControlService, forge: str) -> list[Repo] | None:
    """The forge's repositories the caller may list; None when it did not answer."""
    try:
        return source_control.list_repos(forge=forge or None)
    except ValidationError as exc:
        if forge and exc.status is None:
            return []  # the engine has no forge of that name (any more): it holds nothing
        logger.warning("work: the forge %r gave no list of repositories: %s", forge, exc)
    except Exception as exc:  # noqa: BLE001 - one forge must not break the list
        logger.warning("work: the forge %r gave no list of repositories: %s", forge, exc)
    return None


@router.get(
    "/workspaces/{workspace_id}/repositories",
    response_model=RepositoryList,
    dependencies=[declares("work:ListProjects"), declares("source_control:ListRepos")],
)
async def list_repositories(
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    _work: Work = Depends(_service),
    source_control: SourceControlService | None = Depends(get_source_control),
) -> RepositoryList:
    """The repositories a project of the workspace may name, the workspace's own first."""
    await _require_feature(user, workspace_id)
    if source_control is None:
        return RepositoryList(available=False)
    container = await authz.AUTHZ.container_of(workspace_id)
    if container is None:
        raise _not_found()
    iam = runtime.iam()
    forges = ["", *await run_in_threadpool(_named_forges, iam, container)]
    lists = await asyncio.gather(
        *(run_in_threadpool(_listed, source_control, forge) for forge in forges)
    )

    def options() -> tuple[list[RepositoryOption], str]:
        found: list[RepositoryOption] = []
        default_host = _host(_public_base())
        for repo in (repo for listed in lists for repo in listed or ()):
            ident = full_repo_id(repo)
            if not repository_ok(ident):
                continue  # no project can name it
            placed = _in_workspace(iam, ident, container)
            if repo.forge and not placed:
                continue
            url = _url(repo)
            if not repo.forge:
                default_host = default_host or _host(url)
            found.append(
                RepositoryOption(
                    id=ident,
                    forge=repo.forge,
                    forge_label=repo.forge or _host(url),
                    default_branch=repo.default_branch or None,
                    url=url,
                    empty=repo.empty,
                    in_workspace=placed,
                )
            )
        found.sort(key=lambda r: (not r.in_workspace, r.forge, r.id.lower()))
        return found, default_host

    items, default_host = await run_in_threadpool(options)
    return RepositoryList(
        available=True,
        items=items,
        unanswered=[
            ForgeName(forge=forge, label=forge or default_host)
            for forge, listed in zip(forges, lists, strict=True)
            if listed is None
        ],
    )


def _unanswered(repository: str) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={
            "code": "UNAVAILABLE",
            "message": f"The forge of {repository} did not answer: try again shortly.",
        },
        headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
    )


def _read(step: Callable[[], Any], repository: str) -> Any:
    """``step``, its refusals as a 404 (the caller learns no more) and a forge that gave no
    answer as a 503: only a refusal says that the repository can't be read."""
    try:
        return step()
    except (RepoNotFoundError, PermissionDeniedError, IAMNotFoundError):
        raise _not_found() from None
    except AccessDeniedError as exc:
        if exc.status == 403:
            raise _not_found() from None
        raise _unanswered(repository) from exc
    except (SourceControlError, IAMError, OSError, RuntimeError) as exc:
        logger.warning("work: %s did not give its branches: %s", repository, exc)
        raise _unanswered(repository) from exc


@router.get(
    "/workspaces/{workspace_id}/repositories/branches",
    response_model=RepositoryBranches,
    dependencies=[declares("work:ListProjects"), declares("source_control:ListBranches")],
)
async def list_repository_branches(
    workspace_id: str = WorkspaceId,
    repository: str = Query(min_length=1, max_length=SHORT),
    user: User = Depends(get_current_user_required),
    _work: Work = Depends(_service),
    source_control: SourceControlService | None = Depends(get_source_control),
) -> RepositoryBranches:
    """The repository's branches the caller may list, the default one first."""
    await _require_feature(user, workspace_id)
    if source_control is None or not repository_ok(repository):
        raise _not_found()
    forge, _ = split_repo_id(repository) or ("", "")

    def read() -> RepositoryBranches:
        branches = _read(lambda: source_control.list_branches(repo_id=repository), repository)
        repos = _read(lambda: source_control.list_repos(forge=forge or None), repository)
        default = next(
            (r.default_branch for r in repos if repo_key(full_repo_id(r)) == repo_key(repository)),
            "",
        )
        items = [
            BranchOption(name=b.name, default=b.name == default)
            for b in branches
            if b.name == default or choosable_branch(b.name)
        ]
        items.sort(key=lambda b: (not b.default, b.name.lower()))
        return RepositoryBranches(
            repository=repository, default_branch=default or None, items=items
        )

    return await run_in_threadpool(read)
