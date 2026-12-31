"""The ``source_control`` action catalog.

A repository is a placed container: ``repo/<owner>%2F<name>``, by the
service's own id (``repo/<forge>%3A<owner>%2F<name>`` on a named forge), with
its branches (``branch/<repo>/<name>``) and proposals
(``proposal/<repo>/<number>``) inside it. A forge user is personal. The user an
operation concerns is the call's user, never ``request.user_id``.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    ResourceType,
    event_types,
)

SERVICE = "source_control"
SUBJECT_PREFIX = "abi.svc.source_control.v1"
# The namespace of its event types (``ActionSpec.events``); each names the actions
# it realizes (``abi:realizesAction``) in ``ontologies/modules/*EventOntology.ttl``.
EVENTS = "http://ontology.naas.ai/abi/source_control/"


def _action(
    name: str,
    level: str,
    types: tuple[str, ...],
    *subjects: str,
    creates: bool = False,
    description: str = "",
    events: tuple[str, ...] = (),
) -> ActionSpec:
    return ActionSpec(
        name=name,
        level=level,  # type: ignore[arg-type]
        resource_types=types,
        creates=creates,
        subjects=tuple(
            s if s.startswith("abi.") else f"{SUBJECT_PREFIX}.{s}" for s in subjects
        ),
        description=description,
        events=events,
    )


CATALOG = ActionCatalog(
    service=SERVICE,
    # 4: RemoveCollaborator, ListCollaborators, ListGitTokens.
    version=4,
    resource_types=(
        ResourceType(
            "repo",
            id="opaque",
            placement="placed",
            id_prefix=True,
            description=(
                "A repository, by its id: <owner>/<name> on the default forge, "
                "<forge>:<owner>/<name> on a named forge."
            ),
        ),
        ResourceType("branch", id="path", placement="placed"),
        ResourceType("proposal", id="path", placement="placed"),
        ResourceType(
            "forge_user",
            id="opaque",
            placement="platform",
            personal=True,
            description="The forge account of a principal.",
        ),
    ),
    actions=(
        _action("ListRepos", "list", ("repo",), "list_repos"),
        _action(
            "EnsureRepo",
            "write",
            ("repo",),
            "ensure_repo",
            "create_repo",
            creates=True,
            events=event_types(EVENTS, "RepoChange"),
        ),
        _action(
            "DeleteRepo",
            "admin",
            ("repo",),
            "delete_repo",
            events=event_types(EVENTS, "RepoChange"),
        ),
        _action(
            "AddCollaborator",
            "admin",
            ("repo",),
            "add_collaborator",
            events=event_types(EVENTS, "RepoChange"),
        ),
        _action(
            "RemoveCollaborator",
            "admin",
            ("repo",),
            "remove_collaborator",
            events=event_types(EVENTS, "RepoChange"),
        ),
        _action("ListCollaborators", "list", ("repo",), "list_collaborators"),
        _action(
            "SetBranchProtection",
            "admin",
            ("branch",),
            "set_branch_protection",
            events=event_types(EVENTS, "RepoChange"),
        ),
        _action("ListContents", "list", ("repo",), "list_contents"),
        _action("GetFile", "read", ("repo",), "get_file"),
        _action(
            "UpsertFile",
            "write",
            ("branch", "repo"),
            "upsert_file",
            events=event_types(EVENTS, "FilesCommitted"),
        ),
        _action(
            "UpsertFiles",
            "write",
            ("branch", "repo"),
            "upsert_files",
            events=event_types(EVENTS, "FilesCommitted"),
        ),
        _action("ListCommits", "list", ("repo",), "list_commits"),
        _action("ListBranches", "list", ("branch",), "list_branches"),
        _action(
            "CreateBranch",
            "write",
            ("branch",),
            "create_branch",
            events=event_types(EVENTS, "BranchChange"),
        ),
        _action(
            "DeleteBranch",
            "write",
            ("branch",),
            "delete_branch",
            events=event_types(EVENTS, "BranchChange"),
        ),
        _action("GetDiff", "read", ("repo",), "get_diff"),
        _action("ListProposals", "list", ("proposal",), "list_proposals"),
        _action("GetProposal", "read", ("proposal",), "get_proposal"),
        _action("GetProposalDiff", "read", ("proposal",), "get_proposal_diff"),
        _action("ListProposalCommits", "list", ("proposal",), "list_proposal_commits"),
        _action("ListComments", "list", ("proposal",), "list_comments"),
        _action("ListReviews", "list", ("proposal",), "list_reviews"),
        _action("ListChecks", "list", ("proposal",), "list_checks"),
        _action(
            "CreateProposal",
            "write",
            ("proposal",),
            "create_proposal",
            creates=True,
            events=event_types(EVENTS, "ProposalOpened"),
        ),
        _action(
            "AddComment",
            "write",
            ("proposal",),
            "add_comment",
            events=event_types(EVENTS, "CommentAdded"),
        ),
        _action(
            "SubmitReview",
            "write",
            ("proposal",),
            "submit_review",
            events=event_types(EVENTS, "ReviewSubmitted"),
        ),
        _action(
            "Merge",
            "write",
            ("proposal",),
            "merge",
            events=event_types(EVENTS, "ProposalMerged", "ProposalMergeBlocked"),
        ),
        _action(
            "UpdateProposal",
            "write",
            ("proposal",),
            "update_proposal",
            description="Close, reopen or retarget a proposal, or change its text.",
            events=event_types(EVENTS, "ProposalUpdated"),
        ),
        _action(
            "MintRepoToken",
            "write",
            ("repo",),
            "mint_repo_token",
            "revoke_repo_token",
            description="Mint or revoke a short git token for one repository.",
            events=event_types(EVENTS, "RepoTokenMinted", "RepoTokenRevoked"),
        ),
        _action("ListWorkflowRuns", "list", ("repo",), "list_workflow_runs"),
        _action(
            "EnsureUser", "admin", ("forge_user",), "ensure_user", "own_forge_user"
        ),
        _action(
            "MintGitToken",
            "write",
            ("forge_user",),
            "mint_git_token",
            "mint_revocable_git_token",
            events=event_types(EVENTS, "GitTokenMinted"),
        ),
        _action(
            "RevokeGitToken",
            "write",
            ("forge_user",),
            "revoke_git_token",
            events=event_types(EVENTS, "GitTokenRevoked"),
        ),
        _action(
            "ListGitTokens",
            "list",
            ("forge_user",),
            "list_git_tokens",
            description="The names of the git tokens ABI minted, never a token.",
        ),
    ),
)
