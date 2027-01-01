from __future__ import annotations

import datetime
from typing import Annotated, Any, ClassVar

from pydantic import Field

from naas_abi_core.services.event.ontologies.modules.EventOntology import (
    LogProcess,
    RDFEntity,
)

_NS = "http://ontology.naas.ai/abi/source_control/"


def _common_uris(extra: dict[str, str]) -> dict[str, str]:
    base = {
        "created": "http://purl.org/dc/terms/created",
        "created_at": "http://ontology.naas.ai/abi/createdAt",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
    }
    base.update(extra)
    return base


class _SourceControlEvent(LogProcess, RDFEntity):
    """Shared data properties for all source-control events."""

    created_at: Annotated[datetime.datetime, Field(description="ISO 8601 timestamp at which the event occurred. " "Populated by EventService.publish() if not set by the caller.")] | None = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[datetime.datetime, Field(description="Date of creation of the resource.")] | None = None
    creator: Annotated[Any, Field(description="An entity responsible for making the resource.")] | None = None


class ProposalOpened(_SourceControlEvent):
    """A change proposal (pull/merge request) was opened."""

    _class_uri: ClassVar[str] = f"{_NS}ProposalOpened"
    _name: ClassVar[str] = "ProposalOpened"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "repo_id": f"{_NS}repoId",
            "number": f"{_NS}number",
            "title": f"{_NS}title",
            "source_branch": f"{_NS}sourceBranch",
            "target_branch": f"{_NS}targetBranch",
            "author": f"{_NS}author",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    repo_id: Annotated[str, Field(description="Repository id (owner/name).")] | None = None
    number: Annotated[int, Field(description="Proposal number within the repository.")] | None = None
    title: Annotated[str, Field(description="Proposal title.")] | None = None
    source_branch: Annotated[str, Field(description="Source (head) branch.")] | None = None
    target_branch: Annotated[str, Field(description="Target (base) branch.")] | None = None
    author: Annotated[str, Field(description="Author user id.")] | None = None


class ReviewSubmitted(_SourceControlEvent):
    """A review was submitted on a proposal."""

    _class_uri: ClassVar[str] = f"{_NS}ReviewSubmitted"
    _name: ClassVar[str] = "ReviewSubmitted"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "repo_id": f"{_NS}repoId",
            "number": f"{_NS}number",
            "state": f"{_NS}state",
            "author": f"{_NS}author",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    repo_id: Annotated[str, Field(description="Repository id (owner/name).")] | None = None
    number: Annotated[int, Field(description="Proposal number within the repository.")] | None = None
    state: Annotated[str, Field(description="Normalized review state.")] | None = None
    author: Annotated[str, Field(description="Reviewer user id.")] | None = None


class ProposalMerged(_SourceControlEvent):
    """A proposal was merged into its target branch."""

    _class_uri: ClassVar[str] = f"{_NS}ProposalMerged"
    _name: ClassVar[str] = "ProposalMerged"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "repo_id": f"{_NS}repoId",
            "number": f"{_NS}number",
            "sha": f"{_NS}sha",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    repo_id: Annotated[str, Field(description="Repository id (owner/name).")] | None = None
    number: Annotated[int, Field(description="Proposal number within the repository.")] | None = None
    sha: Annotated[str, Field(description="Resulting merge commit sha, if known.")] | None = None


class ProposalMergeBlocked(_SourceControlEvent):
    """A merge attempt was blocked by branch protection."""

    _class_uri: ClassVar[str] = f"{_NS}ProposalMergeBlocked"
    _name: ClassVar[str] = "ProposalMergeBlocked"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "repo_id": f"{_NS}repoId",
            "number": f"{_NS}number",
            "reason": f"{_NS}reason",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    repo_id: Annotated[str, Field(description="Repository id (owner/name).")] | None = None
    number: Annotated[int, Field(description="Proposal number within the repository.")] | None = None
    reason: Annotated[str, Field(description="Why the merge was blocked.")] | None = None


class RepoChange(_SourceControlEvent):
    """A repository was ensured, created or deleted, a collaborator added to it or
    removed from it, taken from its owner, or one of its branches protected; ``operation`` names which.
    A change made because the person's right changed names ``person`` and
    ``reason``."""

    _class_uri: ClassVar[str] = f"{_NS}RepoChange"
    _name: ClassVar[str] = "RepoChange"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "operation": f"{_NS}operation",
            "repo_id": f"{_NS}repoId",
            "branch": f"{_NS}branch",
            "collaborator": f"{_NS}collaborator",
            "permission": f"{_NS}permission",
            "required_approvals": f"{_NS}requiredApprovals",
            "person": f"{_NS}person",
            "reason": f"{_NS}reason",
            "service_only": f"{_NS}serviceOnly",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    operation: Annotated[str, Field(description="ensure_repo, create_repo, delete_repo, add_collaborator, remove_collaborator, take_repository or set_branch_protection.")] | None = None
    repo_id: Annotated[str, Field(description="Repository id (owner/name).")] | None = None
    branch: Annotated[str, Field(description="Protected branch (set_branch_protection).")] | None = None
    collaborator: Annotated[str, Field(description="Forge username added or removed (add_collaborator, remove_collaborator), or that was the owner (take_repository).")] | None = None
    permission: Annotated[str, Field(description="Permission granted (add_collaborator).")] | None = None
    required_approvals: Annotated[int, Field(description="Approvals required (set_branch_protection).")] | None = None
    person: Annotated[str, Field(description="Principal whose access changed, when its right did.")] | None = None
    reason: Annotated[str, Field(description="Why the access changed: no_right, read_only, suspended or removed.")] | None = None
    service_only: Annotated[bool, Field(description="Only ABI's own account pushes and merges there (set_branch_protection).")] | None = None


class BranchChange(_SourceControlEvent):
    """A branch was created or deleted; ``operation`` names which."""

    _class_uri: ClassVar[str] = f"{_NS}BranchChange"
    _name: ClassVar[str] = "BranchChange"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "operation": f"{_NS}operation",
            "repo_id": f"{_NS}repoId",
            "branch": f"{_NS}branch",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    operation: Annotated[str, Field(description="create_branch or delete_branch.")] | None = None
    repo_id: Annotated[str, Field(description="Repository id (owner/name).")] | None = None
    branch: Annotated[str, Field(description="Branch created or deleted.")] | None = None


class FilesCommitted(_SourceControlEvent):
    """Files were written to (or removed from) a branch in one commit: the
    commit and how many paths, never their content."""

    _class_uri: ClassVar[str] = f"{_NS}FilesCommitted"
    _name: ClassVar[str] = "FilesCommitted"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "repo_id": f"{_NS}repoId",
            "branch": f"{_NS}branch",
            "sha": f"{_NS}sha",
            "file_count": f"{_NS}fileCount",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    repo_id: Annotated[str, Field(description="Repository id (owner/name).")] | None = None
    branch: Annotated[str, Field(description="Branch committed to.")] | None = None
    sha: Annotated[str, Field(description="Commit sha.")] | None = None
    file_count: Annotated[int, Field(description="Number of paths written or removed.")] | None = None


class CommentAdded(_SourceControlEvent):
    """A comment was added to a proposal: which one, never its body."""

    _class_uri: ClassVar[str] = f"{_NS}CommentAdded"
    _name: ClassVar[str] = "CommentAdded"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "repo_id": f"{_NS}repoId",
            "number": f"{_NS}number",
            "comment_id": f"{_NS}commentId",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    repo_id: Annotated[str, Field(description="Repository id (owner/name).")] | None = None
    number: Annotated[int, Field(description="Proposal number within the repository.")] | None = None
    comment_id: Annotated[str, Field(description="Identifier of the comment.")] | None = None


class GitTokenMinted(_SourceControlEvent):
    """A git token was minted for a forge user: whose, never the token."""

    _class_uri: ClassVar[str] = f"{_NS}GitTokenMinted"
    _name: ClassVar[str] = "GitTokenMinted"
    _property_uris: ClassVar[dict] = _common_uris({"username": f"{_NS}username"})
    _object_properties: ClassVar[set[str]] = set()

    username: Annotated[str, Field(description="Forge username the token is for.")] | None = None


class RepoTokenMinted(_SourceControlEvent):
    """A short git token for one repository was minted (never its value)."""

    _class_uri: ClassVar[str] = f"{_NS}RepoTokenMinted"
    _name: ClassVar[str] = "RepoTokenMinted"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "repo_id": f"{_NS}repoId",
            "permission": f"{_NS}permission",
            "expires_at": f"{_NS}expiresAt",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    repo_id: Annotated[str, Field(description="Repository id (owner/name).")] | None = None
    permission: Annotated[str, Field(description="Permission of the token: read or write.")] | None = None
    expires_at: Annotated[str, Field(description="End of the token (ISO 8601, UTC), if known.")] | None = None


class RepoTokenRevoked(_SourceControlEvent):
    """A revoke of a short git token for one repository was asked for, and
    the forge accepted it (never the token's value). The forge may have had
    nothing to revoke: a token revoked or expired already, or one it does not
    know for that repository, is no error."""

    _class_uri: ClassVar[str] = f"{_NS}RepoTokenRevoked"
    _name: ClassVar[str] = "RepoTokenRevoked"
    _property_uris: ClassVar[dict] = _common_uris({"repo_id": f"{_NS}repoId"})
    _object_properties: ClassVar[set[str]] = set()

    repo_id: Annotated[str, Field(description="Repository id (owner/name).")] | None = None


class GitTokenRevoked(_SourceControlEvent):
    """A git token of a forge user was revoked, by its name: whose and which,
    never the token. With ``person`` and ``reason`` when its owner did not ask:
    their right ended, or no sandbox uses it."""

    _class_uri: ClassVar[str] = f"{_NS}GitTokenRevoked"
    _name: ClassVar[str] = "GitTokenRevoked"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "username": f"{_NS}username",
            "token_name": f"{_NS}tokenName",
            "person": f"{_NS}person",
            "reason": f"{_NS}reason",
            "repo_id": f"{_NS}repoId",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    username: Annotated[str, Field(description="Forge username the token was for.")] | None = None
    token_name: Annotated[str, Field(description="Name of the token revoked.")] | None = None
    person: Annotated[str, Field(description="Principal whose token it was.")] | None = None
    reason: Annotated[str, Field(description="Why: no_right, suspended, removed or unused.")] | None = None
    repo_id: Annotated[str, Field(description="Repository whose lost right ended the token, if one alone did.")] | None = None


class ProposalUpdated(_SourceControlEvent):
    """A change proposal was closed, reopened, moved to another target branch,
    or had its title or body changed. The record names what changed, never the
    body's text."""

    _class_uri: ClassVar[str] = f"{_NS}ProposalUpdated"
    _name: ClassVar[str] = "ProposalUpdated"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "repo_id": f"{_NS}repoId",
            "number": f"{_NS}number",
            "state": f"{_NS}state",
            "target_branch": f"{_NS}targetBranch",
            "title": f"{_NS}title",
            "changed": f"{_NS}changed",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    repo_id: Annotated[str, Field(description="Repository id (owner/name).")] | None = None
    number: Annotated[int, Field(description="Proposal number within the repository.")] | None = None
    state: Annotated[str, Field(description="The new state (open or closed), if it changed.")] | None = None
    target_branch: Annotated[str, Field(description="The new target branch, if it changed.")] | None = None
    title: Annotated[str, Field(description="The new title, if it changed.")] | None = None
    changed: Annotated[str, Field(description="What changed, comma-separated: state, target_branch, title, body.")] | None = None


# Rebuild models to resolve forward references
ProposalOpened.model_rebuild()
ReviewSubmitted.model_rebuild()
ProposalMerged.model_rebuild()
ProposalMergeBlocked.model_rebuild()
RepoTokenMinted.model_rebuild()
RepoTokenRevoked.model_rebuild()
GitTokenRevoked.model_rebuild()
ProposalUpdated.model_rebuild()
RepoChange.model_rebuild()
BranchChange.model_rebuild()
FilesCommitted.model_rebuild()
CommentAdded.model_rebuild()
GitTokenMinted.model_rebuild()
