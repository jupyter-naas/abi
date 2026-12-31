"""A forge user's access to a repository follows IAM: one rule for every path that clones.

A person's forge user clones the default forge's repositories with a token of its own
(``mint_revocable_git_token``), so the forge itself must let that user in. That access is
given here, and only here:

* IAM decides, for the person, on the repository as it is placed:
  ``source_control:UpsertFile`` gives ``write``, ``source_control:ListContents`` alone
  gives ``read``, neither gives nothing (``RepositoryAccessRefused``);
* the grant (``AddCollaborator``, an admin action) is then made as the ``api`` account.
  A person who may only read gets ``read``: a writer before is made a reader;
* a repository of a named forge (``<forge>:<owner>/<name>``) needs no grant: its clone
  takes a token for that one repository.

When the person loses the right, ``forge_access.py`` takes the access away again, in the
engine that serves: after each IAM change and in a regular sweep. It asks IAM by the same
rule (``access_to_all``), and it revokes the person's git tokens when no right is left.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import IIAMService
from naas_abi_core.services.source_control.iam_catalog import CATALOG
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
    repo_key,
)

WRITE: Literal["write"] = "write"
READ: Literal["read"] = "read"
Access = Literal["write", "read"]


class RepositoryAccessRefused(PermissionError):
    """IAM does not let the person reach the repository as asked: nothing is granted."""


def on_default_forge(repo_id: str) -> bool:
    """Whether ``repo_id`` is a repository of the default forge (``<owner>/<name>``)."""
    return ":" not in repo_id


def repository_access(iam: IIAMService, repo_id: str) -> Access | None:
    """What IAM lets the call's principal do with ``repo_id``, as the repository is
    placed: ``write``, ``read`` or None. Runs in the call's context."""
    name = ServiceGuard(CATALOG, lambda: iam).name("repo", repo_key(repo_id))
    if iam.authorize("source_control:UpsertFile", name).allowed:
        return WRITE
    if iam.authorize("source_control:ListContents", name).allowed:
        return READ
    return None


def access_to_all(iam: IIAMService, repo_ids: Iterable[str]) -> dict[str, Access]:
    """``repository_access`` for many repositories in one question; one that the
    principal may not reach is left out."""
    guard = ServiceGuard(CATALOG, lambda: iam)
    names = {repo_id: guard.name("repo", repo_key(repo_id)) for repo_id in repo_ids}
    resources = list(names.values())
    write = set(iam.filter("source_control:UpsertFile", resources).allowed)
    read = set(iam.filter("source_control:ListContents", resources).allowed)
    return {
        repo_id: WRITE if name in write else READ
        for repo_id, name in names.items()
        if name in write or name in read
    }


def grant_repository_access(
    source_control: SourceControlService,
    iam: IIAMService,
    repo_id: str,
    username: str,
    *,
    need: Access = READ,
) -> Access | None:
    """Give the forge user ``username`` the access IAM lets the call's principal have on
    ``repo_id`` (``repository_access``), at least ``need``, then return it. Checked in the
    call's context (the person's), granted as ``api``. None for a repository of a named
    forge: nothing to grant. Raises ``RepositoryAccessRefused`` below ``need``."""
    if not on_default_forge(repo_id):
        return None
    access = repository_access(iam, repo_id)
    if access is None or (need == WRITE and access != WRITE):
        verb = "write" if need == WRITE else "read"
        raise RepositoryAccessRefused(f"You may not {verb} {repo_id}")
    with as_service_account("api"):
        source_control.add_collaborator(
            repo_id=repo_id, username=username, permission=access
        )
    return access
