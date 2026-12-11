"""Which repositories and environments a Nexus workspace owns, and who may use them.

A repository id from a request is never trusted on its own (a repo id a client names):

* it must belong to the request's workspace: IAM places it there (repositories
  created through Nexus are placed in their workspace), or it is the
  deployment's shared repository (``settings.coding_repo_id``, configured by
  the operator and kept on the platform);
* what the caller may do with it is IAM's, acting for the user: reading is
  ``source_control:ListContents`` and writing ``source_control:UpsertFile`` on
  the repository as placed. There is no role list here: a workspace role
  reaches a repository only once the repository is placed in that workspace;
* the grant itself (``AddCollaborator``, an admin action) is made as ``api``,
  only after that check passed.

An environment is the same: ``environment/<owner>/<id>``, placed in the
workspace it was provisioned for, and personal to its owner.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import replace

from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.models import CodingEnvironmentModel, WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.iam import runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS, UnknownUserError
from naas_abi.apps.nexus.apps.api.app.services.iam.names import SERVICE as NEXUS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    WORKSPACE,
    workspace_container,
    workspace_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.placements import (
    Placement,
    placement_source,
)
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    as_service_account,
    current_call_context,
    use_call_context,
)
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import IIAMService
from naas_abi_core.services.iam.names import NONE, PLATFORM, encode_id, encode_segment
from naas_abi_core.services.source_control.iam_catalog import CATALOG
from naas_abi_core.services.source_control.SourceControlPorts import (
    Branch,
    BranchNotFoundError,
    Proposal,
    Repo,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
    repo_key,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

SERVICE = "source_control"
ENVIRONMENT_SERVICE = "coding_environment"
_REPO_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")


class AuthorizationUnavailable(RuntimeError):
    """IAM is not loaded: nothing is granted."""


class RepoNotInWorkspace(LookupError):
    """The repository does not exist for this workspace (the caller learns no more)."""


class RepoAccessDenied(PermissionError):
    """The caller sees the repository but IAM does not let them do this to it."""


class EnvironmentNotInWorkspace(LookupError):
    """The environment was provisioned for another workspace."""


def canonical_repo_id(repo_id: str) -> str:
    """The id IAM places a repository under: lowercase, as the forge looks it up."""
    return encode_segment(repo_key(repo_id))


def belongs_to_workspace(iam: IIAMService, repo_id: str, workspace_id: str) -> bool:
    """Whether ``repo_id`` is this workspace's, or the shared deployment repository."""
    placed = iam.resolve_placement(SERVICE, canonical_repo_id(repo_id))
    if workspace_of(placed) == workspace_id:
        return True
    return bool(settings.coding_repo_id) and (
        repo_key(repo_id) == repo_key(settings.coding_repo_id) and placed == PLATFORM
    )


def authorize_repo(
    iam: IIAMService | None, repo_id: str, workspace_id: str, *, write: bool
) -> None:
    """Raise unless the request may use ``repo_id`` in ``workspace_id`` (and
    write it, with ``write``): the workspace must own it and IAM must allow the
    caller. Runs in the request's call context."""
    if iam is None:
        raise AuthorizationUnavailable("Authorization is unavailable")
    if not repo_id or not belongs_to_workspace(iam, repo_id, workspace_id):
        raise RepoNotInWorkspace(repo_id)
    name = ServiceGuard(CATALOG, lambda: iam).name("repo", repo_key(repo_id))
    action = "source_control:UpsertFile" if write else "source_control:ListContents"
    decision = iam.authorize(action, name)
    if decision.allowed:
        return
    if not decision.visible:
        raise RepoNotInWorkspace(repo_id)
    verb = "Writing" if write else "Reading"
    raise RepoAccessDenied(f"{verb} {repo_id} is not allowed")


def authorize_environment(iam: IIAMService | None, environment_id: str, workspace_id: str) -> None:
    """Raise unless ``environment_id`` was provisioned for ``workspace_id``.

    The owner is the call's user: an environment of someone else is not found
    by the kernel (it names ``environment/<owner>/<id>`` from its own records),
    and one placed in another workspace is not this workspace's. One that is
    not placed anywhere is left to the kernel, which no workspace role reaches.
    """
    if iam is None:
        raise AuthorizationUnavailable("Authorization is unavailable")
    owner = current_call_context().user
    placed = iam.resolve_placement(
        ENVIRONMENT_SERVICE,
        encode_id([owner.id if owner else NONE, environment_id], "path"),
    )
    if placed != PLATFORM and workspace_of(placed) != workspace_id:
        raise EnvironmentNotInWorkspace(environment_id)


# The branches the office services (documents, sheets, slides, app projects) keep
# in the shared repository, ``<prefix>/<workspace segment>/<slug>``: each is its
# workspace's, though IAM grants the shared repository to every workspace.
OFFICE_BRANCH_PREFIXES = frozenset({"documents", "sheets", "slides", "apps", "nexus-apps"})
_SEGMENT = re.compile(r"[^a-zA-Z0-9._-]+")


def workspace_segment(workspace_id: str) -> str:
    """A workspace id as the office services write it in a branch name."""
    return _SEGMENT.sub("-", (workspace_id or "").strip()).strip("-._")


def is_shared_repo(repo_id: str) -> bool:
    """Whether ``repo_id`` is the deployment's shared repository."""
    return bool(settings.coding_repo_id) and repo_key(repo_id) == repo_key(settings.coding_repo_id)


_PULL_REF = re.compile(r"^(?:refs/)?pull/\d+(?:/.*)?$|^#\d+$")


def is_pull_ref(ref: str | None) -> bool:
    """Whether ``ref`` names a pull request (``refs/pull/<n>/head``,
    ``pull/<n>``, ``#<n>``), as a pull request's workflow run does."""
    return bool(ref) and bool(_PULL_REF.match(ref or ""))


class RefNotServed(LookupError):
    """A request's ref the code section does not serve on the shared repository."""


# A commit id in full: a short one is guessed (one in a few thousand 7-digit
# prefixes names a commit of a large repository).
_FULL_COMMIT = re.compile(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}")


def foreign_office_branch(repo_id: str, name: str | None, workspace_id: str) -> bool:
    """Whether the branch ``name`` (one the forge gave: a listed branch, a
    proposal's source or target, a run's branch) is an office branch of the
    shared repository that is not ``workspace_id``'s: another workspace's, or
    one of before workspaces, with no workspace in its name. Case is ignored: on
    a case-insensitive file system (local git on macOS) ``Documents/<ws>/x`` and
    ``documents/<ws>/x`` are one ref."""
    if not name or not is_shared_repo(repo_id):
        return False
    parts = name.casefold().split("/")
    return parts[0] in OFFICE_BRANCH_PREFIXES and (
        len(parts) < 3 or parts[1] != workspace_segment(workspace_id).casefold()
    )


def foreign_proposal(repo_id: str, proposal: Proposal, workspace_id: str) -> bool:
    """Whether a proposal of the shared repository is another workspace's: its
    source or target is another workspace's office branch. A source that is
    the proposal's own pull ref (an AGit proposal, one whose fork is gone:
    Forgejo gives ``refs/pull/<n>/head``) names no branch: the target judges."""
    own_pull = {f"refs/pull/{proposal.number}/head", f"pull/{proposal.number}/head"}
    branches = [proposal.target_branch]
    if proposal.source_branch not in own_pull:
        branches.append(proposal.source_branch)
    return any(foreign_office_branch(repo_id, b, workspace_id) for b in branches)


def _requested_branch(ref: str) -> str | None:
    """The branch a request's ref names: ``refs/heads/<x>``, ``heads/<x>`` or a
    short name ``<x>``. None for any other ref (``refs/...``: tags, remotes,
    pull requests, notes)."""
    for prefix in ("refs/heads/", "heads/"):
        if ref.startswith(prefix):
            return ref[len(prefix) :] or None
    if ref.startswith("refs/"):
        return None
    return ref


def requested_branch(repo_id: str, name: str | None, workspace_id: str) -> str | None:
    """The branch name a request gives (``refs/heads/<x>``, ``heads/<x>`` or
    ``<x>``), by name only, with no lookup: for a branch to delete (the forge
    answers its own "not found") and for a checkout when no forge is wired.
    ``RefNotServed`` on the shared repository for another ref
    (``refs/pull/...``) or another workspace's office branch. Another
    repository is the workspace's own: the name goes on unchanged."""
    if not name or not is_shared_repo(repo_id):
        return name
    branch = _requested_branch(name)
    if branch is None or foreign_office_branch(repo_id, branch, workspace_id):
        raise RefNotServed(name)
    return branch


def _lookup(sc: SourceControlService, repo_id: str, ref: str, workspace_id: str) -> Branch:
    """The branch a request's ref names on the shared repository, read by its
    exact name, or ``RefNotServed``. Read as ``api``: the route's own guard
    decided the read, and a caller with ``GetFile`` needs no ``ListBranches``."""
    branch = requested_branch(repo_id, ref, workspace_id)
    if branch is None:
        raise RefNotServed(ref)
    try:
        with as_service_account("api"):
            return sc.get_branch(repo_id=repo_id, name=branch)
    except BranchNotFoundError as exc:
        raise RefNotServed(ref) from exc


def served_ref(
    sc: SourceControlService, repo_id: str, ref: str | None, workspace_id: str
) -> str | None:
    """The commit to read ``repo_id`` at, for a request's ``ref`` in
    ``workspace_id`` (a file, a listing, commits, a new branch's source);
    ``RefNotServed`` when the code section does not serve it.

    On the shared repository it is an allow-list: a full commit id (40 or 64
    hex digits), or a branch that exists by that exact name (``refs/heads/<x>``,
    ``heads/<x>`` or ``<x>``) and is not another workspace's office branch,
    passed on as its commit id: never a short name the forge or git could read
    as another ref (``refs/<x>`` comes before ``refs/heads/<x>``). Everything
    else is refused: a pull request's ``refs/pull/<n>/head`` (it holds the
    commits of the branch it came from), any other namespace, a pseudo-ref
    (``ORIG_HEAD``), a tag, a short commit id, a name in another case or that
    does not exist. Another repository is the workspace's own: its refs go on
    unchanged. ``None`` is the default branch."""
    if not ref or not is_shared_repo(repo_id):
        return ref
    if _FULL_COMMIT.fullmatch(ref):
        return ref.lower()
    return _lookup(sc, repo_id, ref, workspace_id).commit_sha


def served_branch(
    sc: SourceControlService, repo_id: str, ref: str | None, workspace_id: str
) -> str | None:
    """The branch name to pass on, where the forge takes a branch (a
    proposal's source and target, a checkout): on the shared repository, a
    branch that exists by that exact name and is not another workspace's
    office branch, or ``RefNotServed`` (a commit id too). Another repository's
    ref goes on unchanged."""
    if not ref or not is_shared_repo(repo_id):
        return ref
    return _lookup(sc, repo_id, ref, workspace_id).name


def clone_url(sc: SourceControlService, repo_id: str) -> str:
    """The URL a runtime clones ``repo_id`` from: the local git root's own, or
    the forge's, with no credential in it (a URL is written to the checkout's
    ``.git/config``)."""
    repo = next((item for item in sc.list_repos() if f"{item.owner}/{item.name}" == repo_id), None)
    if repo and repo.clone_url.startswith("file:"):
        return repo.clone_url
    return f"{settings.coding_git_clone_scheme}://{settings.coding_git_clone_host}/{repo_id}.git"


async def repo_url_for_build(
    sc: SourceControlService | None, repo_id: str | None
) -> dict[str, str]:
    """``{"repo_url": <clone URL with no credential>}`` for a start that builds a
    workspace: Coder keeps a parameter's last value, and a workspace of before
    kept one with a token in it. Nothing when the forge does not answer: the
    start goes on (the template takes any credential out of the URL it kept),
    never with a guessed URL."""
    if sc is None or not repo_id:
        return {}
    try:
        return {"repo_url": await run_in_threadpool(clone_url, sc, repo_id)}
    except Exception as exc:  # noqa: BLE001 - the start does not need the forge
        logger.warning(f"The clone URL of {repo_id} was not read, the start goes on: {exc}")
        return {}


def grant_write(sc: SourceControlService, repo_id: str, username: str) -> None:
    """Make ``username`` a writer of ``repo_id``: an admin action, done as ``api``
    once ``authorize_repo(..., write=True)`` passed."""
    with as_service_account("api"):
        sc.add_collaborator(repo_id=repo_id, username=username, permission="write")


def ensure_shared_repo(sc: SourceControlService, *, owner: str, name: str) -> Repo:
    """Ensure the deployment's shared repository: a platform container, so it is
    ensured with no target workspace, whatever the request's workspace."""
    context = current_call_context()
    with use_call_context(replace(context, container=None)):
        return sc.ensure_repo(owner=owner, name=name)


class RepoNameTaken(LookupError):
    """The repository name is held by another repository or placement."""


def place_created_repo(
    iam: IIAMService, repo: Repo, workspace_id: str, organization_id: str | None
) -> None:
    """Make sure a repository this request just created (``create_repo``, in the
    workspace's call context) is placed in its workspace, with its branches and
    proposals.

    The kernel's create rule places it when IAM knows the workspace. When it
    could not, the repository sits on the platform and is placed here, as
    ``api``: it replaces only the platform placement the create recorded for this
    very repository; any other placement means the name is not this request's to
    place, and nothing is changed.
    """
    canonical = canonical_repo_id(f"{repo.owner}/{repo.name}")
    current = iam.placement_of(SERVICE, canonical)
    if current is not None and workspace_of(current.container) == workspace_id:
        return
    if current is not None and (current.id_key != canonical or current.container != PLATFORM):
        raise RepoNameTaken(canonical)
    container = iam.container(NEXUS, WORKSPACE, workspace_id) or workspace_container(
        organization_id or None, workspace_id
    )
    with as_service_account("api"):
        iam.put_placement(SERVICE, canonical, container)
        iam.put_placement(SERVICE, f"{canonical}/*", container)


# -- what already exists ---------------------------------------------------------------


def _on_platform(iam: IIAMService, service: str, id_key: str) -> bool:
    """Whether nothing places this resource in a workspace yet."""
    current = iam.placement_of(service, id_key)
    return current is None or current.container == PLATFORM


def _platform_keys(service: str, keys: list[str]) -> set[str]:
    try:
        iam = runtime.iam()
    except runtime.IAMUnavailableError:
        return set()
    with as_service_account("api"):
        return {key for key in keys if _on_platform(iam, service, key)}


@placement_source
async def workspace_repositories(db: AsyncSession) -> list[Placement]:
    """The repositories Nexus recorded for a workspace (its default repository,
    the repository of each of its environments) that nothing places yet.

    A recorded repository id was once a client's word, so only a
    repository claimed by exactly one workspace and still on the platform is
    placed; one claimed by several is left alone and logged. The deployment's
    shared repository belongs to no workspace.
    """
    claims: dict[str, tuple[str, set[str]]] = defaultdict(lambda: ("", set()))
    defaults = await db.execute(
        select(WorkspaceModel.id, WorkspaceModel.coding_default_repo_id).where(
            WorkspaceModel.coding_default_repo_id.is_not(None)
        )
    )
    environments = await db.execute(
        select(CodingEnvironmentModel.workspace_id, CodingEnvironmentModel.repo_id).where(
            CodingEnvironmentModel.repo_id.is_not(None)
        )
    )
    rows = [*defaults.all(), *environments.all()]
    for workspace, repo_id in rows:
        if not repo_id or not _REPO_ID.match(repo_id) or not workspace:
            continue
        if settings.coding_repo_id and repo_key(repo_id) == repo_key(settings.coding_repo_id):
            continue
        _, workspaces = claims[repo_key(repo_id)]
        claims[repo_key(repo_id)] = (repo_id, workspaces | {workspace})
    keys = {key: encode_segment(key) for key in claims}
    free = await run_in_threadpool(_platform_keys, SERVICE, list(keys.values()))
    placements: list[Placement] = []
    for key, (repo_id, workspaces) in claims.items():
        if keys[key] not in free:
            continue
        if len(workspaces) != 1:
            logger.warning(
                f"Repository {repo_id} is claimed by several workspaces "
                f"({', '.join(sorted(workspaces))}): left on the platform"
            )
            continue
        (workspace,) = workspaces
        placements.append(Placement(SERVICE, key, workspace, kind="opaque"))
        placements.append(Placement(SERVICE, (key,), workspace, prefix=True))
    return placements


@placement_source
async def workspace_environments(db: AsyncSession) -> list[Placement]:
    """The environments Nexus provisioned for a workspace, placed in it (an
    environment is ``environment/<owner principal>/<id>``)."""
    rows = (
        await db.execute(
            select(
                CodingEnvironmentModel.id,
                CodingEnvironmentModel.workspace_id,
                CodingEnvironmentModel.user_id,
            )
        )
    ).all()
    owners: dict[str, str] = {}
    found: list[Placement] = []
    for environment_id, workspace, user_id in rows:
        if not (environment_id and workspace and user_id):
            continue
        if user_id not in owners:
            try:
                owners[user_id] = await MEMBERSHIPS.principal_id(user_id)
            except UnknownUserError:
                owners[user_id] = ""  # an environment of a user who is gone: nobody's to place
        if owners[user_id]:
            found.append(
                Placement(ENVIRONMENT_SERVICE, (owners[user_id], environment_id), workspace)
            )
    free = await run_in_threadpool(
        _platform_keys,
        ENVIRONMENT_SERVICE,
        [p.id_key() for p in found],
    )
    return [p for p in found if p.id_key() in free]
