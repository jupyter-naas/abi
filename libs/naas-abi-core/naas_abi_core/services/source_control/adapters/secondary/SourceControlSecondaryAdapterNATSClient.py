"""NATS RPC client adapter for the source_control kernel domain.

Implements ``ISourceControlAdapter`` by calling out to a remote
``SourceControlPrimaryAdapterNATS`` over NATS request/reply -- see
``naas_abi_core/proto/source_control/v1/source_control.proto`` for the wire
contract and ``naas_abi_core/proto/README.md`` for why it lives there.

Shared connection, token, timeout, and reply handling live in
``naas_abi_core.engine.nats_rpc.NatsRPCClient``. Calls are never replayed
by the transport after failure; a timeout may hide a completed operation.

Auth (see ``naas_abi_core.engine.nats_auth``): the client's credentials
(the engine's own tokens, or a service key's) put an ES256 engine token on
the ``Nats-Auth-Token`` header of every request, renewed at half its
life. ``SourceControlPrimaryAdapterNATS`` must read the token
from that exact header -- both sides read ``AUTH_HEADER`` from
``source_control_nats_contract``, a neutral module neither adapter owns, so
this file never has to import from the primary adapter's module (or vice
versa) just to agree on a header name.
"""

from __future__ import annotations

from collections.abc import Sequence

from naas_abi_core.engine.call_context import call_subject
from naas_abi_core.engine.nats_auth import TokenSource
from naas_abi_core.engine.nats_rpc import NatsRPCClient
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.proto.source_control.v1 import source_control_pb2
from naas_abi_core.services.iam.guard import raise_authorization_error
from naas_abi_core.services.source_control.adapters.source_control_nats_contract import (
    AUTH_HEADER,
    SUBJECT_PREFIX,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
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
    ProposalMergedElsewhereError,
    ProposalMergedError,
    ProposalNotFoundError,
    ProposalTargetChangedError,
    Repo,
    RepoExistsError,
    RepoNotFoundError,
    RepoToken,
    Review,
    ValidationError,
    WorkflowRun,
)

# ---------------------------------------------------------------------------
# Protobuf <-> DTO conversions -- the client-side mirror of the ones in
# source_control__primary_adapter__NATS.py.
# ---------------------------------------------------------------------------


def _pb_to_repo(pb: source_control_pb2.Repo) -> Repo:
    return Repo(
        id=pb.id,
        name=pb.name,
        owner=pb.owner,
        default_branch=pb.default_branch,
        clone_url=pb.clone_url,
        html_url=pb.html_url,
        description=pb.description,
        private=pb.private,
        empty=pb.empty,
        updated_at=pb.updated_at if pb.HasField("updated_at") else None,
        forge=pb.forge,
    )


def _pb_to_content_entry(pb: source_control_pb2.ContentEntry) -> ContentEntry:
    return ContentEntry(name=pb.name, path=pb.path, type=pb.type, size=pb.size)


def _pb_to_file_content(pb: source_control_pb2.FileContent) -> FileContent:
    return FileContent(
        path=pb.path,
        name=pb.name,
        size=pb.size,
        text=pb.text if pb.HasField("text") else None,
        is_binary=pb.is_binary,
        data=pb.data if pb.HasField("data") else None,
    )


def _file_write_to_pb(file_write: FileWrite) -> source_control_pb2.FileWrite:
    if isinstance(file_write.content, bytes):
        return source_control_pb2.FileWrite(
            path=file_write.path,
            binary_content=file_write.content,
            delete=file_write.delete,
        )
    return source_control_pb2.FileWrite(
        path=file_write.path, text_content=file_write.content, delete=file_write.delete
    )


def _pb_to_commit(pb: source_control_pb2.Commit) -> Commit:
    return Commit(
        sha=pb.sha,
        message=pb.message,
        author=pb.author,
        date=pb.date if pb.HasField("date") else None,
    )


def _pb_to_branch(pb: source_control_pb2.Branch) -> Branch:
    return Branch(name=pb.name, commit_sha=pb.commit_sha, protected=pb.protected)


def _pb_to_diff_file(pb: source_control_pb2.DiffFile) -> DiffFile:
    return DiffFile(
        path=pb.path,
        status=pb.status,
        additions=pb.additions,
        deletions=pb.deletions,
        patch=pb.patch if pb.HasField("patch") else None,
        old_path=pb.old_path if pb.HasField("old_path") else None,
    )


def _pb_to_diff(pb: source_control_pb2.Diff) -> Diff:
    return Diff(
        files=tuple(_pb_to_diff_file(f) for f in pb.files), truncated=pb.truncated
    )


def _pb_to_comment(pb: source_control_pb2.Comment) -> Comment:
    return Comment(
        id=pb.id,
        path=pb.path if pb.HasField("path") else None,
        line=pb.line if pb.HasField("line") else None,
        body=pb.body,
        author=pb.author,
        created_at=pb.created_at if pb.HasField("created_at") else None,
    )


def _pb_to_review(pb: source_control_pb2.Review) -> Review:
    return Review(
        id=pb.id,
        state=pb.state,
        body=pb.body,
        author=pb.author,
        submitted_at=pb.submitted_at if pb.HasField("submitted_at") else None,
    )


def _pb_to_check(pb: source_control_pb2.Check) -> Check:
    return Check(
        name=pb.name,
        status=pb.status,
        conclusion=pb.conclusion if pb.HasField("conclusion") else None,
    )


def _pb_to_proposal(pb: source_control_pb2.Proposal) -> Proposal:
    return Proposal(
        id=pb.id,
        number=pb.number,
        title=pb.title,
        body=pb.body,
        state=pb.state,
        source_branch=pb.source_branch,
        target_branch=pb.target_branch,
        author=pb.author,
        mergeable=pb.mergeable,
        approvals=pb.approvals,
        html_url=pb.html_url,
        head_sha=pb.head_sha if pb.HasField("head_sha") else None,
    )


def _pb_to_workflow_run(pb: source_control_pb2.WorkflowRun) -> WorkflowRun:
    return WorkflowRun(
        id=pb.id,
        name=pb.name,
        workflow_id=pb.workflow_id,
        display_title=pb.display_title,
        run_number=pb.run_number,
        event=pb.event,
        status=pb.status,
        head_branch=pb.head_branch,
        head_sha=pb.head_sha,
        url=pb.url,
        created_at=pb.created_at if pb.HasField("created_at") else None,
        run_started_at=pb.run_started_at if pb.HasField("run_started_at") else None,
        updated_at=pb.updated_at if pb.HasField("updated_at") else None,
    )


def _pb_to_merge_result(pb: source_control_pb2.MergeResult) -> MergeResult:
    return MergeResult(
        merged=pb.merged,
        sha=pb.sha if pb.HasField("sha") else None,
        message=pb.message if pb.HasField("message") else None,
    )


def _pb_to_repo_token(pb: source_control_pb2.RepoToken) -> RepoToken:
    return RepoToken(
        token=pb.token,
        username=pb.username,
        expires_at=pb.expires_at if pb.HasField("expires_at") else None,
        permission=pb.permission,
    )


def _raise_for_error(error: common_pb2.CallError) -> None:
    """Raise the exception matching ``error.code``.

    Must stay exactly symmetric with how ``SourceControlPrimaryAdapterNATS``
    encodes errors -- the generic adapter contract test asserts on the real
    exception types, not on the wire code.
    """
    status = error.status if error.HasField("status") else None
    raise_authorization_error(error.code, error.message)
    if error.code == "REPO_EXISTS":
        raise RepoExistsError(error.message, status=status)
    if error.code == "REPO_NOT_FOUND":
        raise RepoNotFoundError(error.message, status=status)
    if error.code == "BRANCH_NOT_FOUND":
        raise BranchNotFoundError(error.message, status=status)
    if error.code == "PROPOSAL_NOT_FOUND":
        raise ProposalNotFoundError(error.message, status=status)
    if error.code == "BRANCH_NAME_CONFLICT":
        raise BranchNameConflictError(error.message, status=status)
    if error.code == "MERGE_CONFLICT":
        raise MergeConflictError(error.message, status=status)
    if error.code == "PROPOSAL_HEAD_CHANGED":
        raise ProposalHeadChangedError(error.message, status=status)
    if error.code == "PROPOSAL_MERGED_ELSEWHERE":
        raise ProposalMergedElsewhereError(error.message, status=status)
    if error.code == "PROPOSAL_TARGET_CHANGED":
        raise ProposalTargetChangedError(error.message, status=status)
    if error.code == "PROPOSAL_MERGED":
        raise ProposalMergedError(error.message, status=status)
    if error.code == "MERGE_BLOCKED":
        raise MergeBlockedError(error.message, status=status)
    if error.code == "ACCESS_DENIED":
        raise AccessDeniedError(error.message, status=status)
    if error.code == "VALIDATION_ERROR":
        raise ValidationError(error.message, status=status)
    if error.code == "UNIMPLEMENTED":
        raise NotImplementedError(error.message)
    raise RuntimeError(
        f"source_control NATS RPC failed ({error.code}): {error.message}"
    )


# The deadline of a merge call: the Forgejo adapter waits up to 7.5 s while
# Forgejo checks the pull request, then reads its trees and blobs to tell a
# conflict (at most 15 s, its ``CONFLICT_READ_BUDGET``). Before that, it reads who
# merges and their access (up to three calls of the forge).
MERGE_TIMEOUT_SECONDS = 45.0
# The deadline of a call that reads the person's forge user first: opening a proposal
# is up to five calls of the forge, a review up to four. A caller that gives up too
# early does not know of what the forge then does.
AS_PERSON_TIMEOUT_SECONDS = 30.0
_NO_AS_USER = (
    "The owning service acts as the forge user of the verified caller: no request "
    "names one"
)


class SourceControlSecondaryAdapterNATSClient(NatsRPCClient, ISourceControlAdapter):
    """Calls a remote ``SourceControlPrimaryAdapterNATS`` over NATS RPC.

    It forwards forges: it takes full repository ids (``github:acme/app``) and
    the ``forge`` argument of ``ensure_repo``, ``create_repo`` and
    ``list_repos``, and the remote service checks and routes them.
    """

    forwards_forges = True

    def __init__(
        self,
        nats_url: str,
        credentials: TokenSource,
        timeout_seconds: float = 10.0,
    ) -> None:
        super().__init__(
            nats_url,
            credentials,
            timeout_seconds,
            auth_header=AUTH_HEADER,
        )

    # ------------------------------------------------------------------
    # ISourceControlAdapter.
    # ------------------------------------------------------------------

    def ensure_user(
        self,
        *,
        external_id: str,
        email: str,
        username: str,
        vouched_email: bool = False,
    ) -> str:
        # The owner decides what it vouches for, from its own verified caller.
        del vouched_email
        request = source_control_pb2.EnsureUserRequest(
            context=self._context(),
            external_id=external_id,
            email=email,
            username=username,
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.ensure_user",
            request,
            source_control_pb2.EnsureUserResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return response.user_id

    def find_user(self, *, external_id: str) -> str | None:
        """The forge user bound to the call's own principal, as the owning
        service reads it from the verified caller (``own_forge_user``): no
        request names a principal. Another principal's is never asked."""
        if external_id != call_subject():
            raise NotImplementedError(
                "Forge users are resolved by the owning service, from the call's"
                " user: only the call's own one is read"
            )
        request = source_control_pb2.OwnForgeUserRequest(context=self._context())
        response = self._call(
            f"{SUBJECT_PREFIX}.own_forge_user",
            request,
            source_control_pb2.OwnForgeUserResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return response.username or None

    def ensure_repo(
        self,
        *,
        owner: str,
        name: str,
        private: bool = True,
        auto_init: bool = True,
        forge: str | None = None,
    ) -> Repo:
        request = source_control_pb2.EnsureRepoRequest(
            context=self._context(),
            owner=owner,
            name=name,
            private=private,
            auto_init=auto_init,
            forge=forge or "",
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.ensure_repo",
            request,
            source_control_pb2.EnsureRepoResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_repo(response.repo)

    def create_repo(
        self,
        *,
        owner: str,
        name: str,
        private: bool = True,
        auto_init: bool = True,
        forge: str | None = None,
    ) -> Repo:
        request = source_control_pb2.CreateRepoRequest(
            context=self._context(),
            owner=owner,
            name=name,
            private=private,
            auto_init=auto_init,
            forge=forge or "",
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.create_repo",
            request,
            source_control_pb2.CreateRepoResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_repo(response.repo)

    def list_repos(self, *, forge: str | None = None) -> list[Repo]:
        request = source_control_pb2.ListReposRequest(
            context=self._context(), forge=forge or ""
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.list_repos",
            request,
            source_control_pb2.ListReposResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [_pb_to_repo(r) for r in response.repos.repos]

    def delete_repo(self, *, repo_id: str) -> None:
        request = source_control_pb2.DeleteRepoRequest(
            context=self._context(), repo_id=repo_id
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.delete_repo",
            request,
            source_control_pb2.DeleteRepoResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def add_collaborator(
        self, *, repo_id: str, username: str, permission: str = "write"
    ) -> None:
        request = source_control_pb2.AddCollaboratorRequest(
            context=self._context(),
            repo_id=repo_id,
            username=username,
            permission=permission,
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.add_collaborator",
            request,
            source_control_pb2.AddCollaboratorResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        response = self._call(
            f"{SUBJECT_PREFIX}.remove_collaborator",
            source_control_pb2.RemoveCollaboratorRequest(
                context=self._context(), repo_id=repo_id, username=username
            ),
            source_control_pb2.RemoveCollaboratorResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def list_collaborators(self, *, repo_id: str) -> list[Collaborator]:
        response = self._call(
            f"{SUBJECT_PREFIX}.list_collaborators",
            source_control_pb2.ListCollaboratorsRequest(
                context=self._context(), repo_id=repo_id
            ),
            source_control_pb2.ListCollaboratorsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [
            Collaborator(c.username, c.permission, tuple(c.teams))
            for c in response.collaborators.collaborators
        ]

    def list_forge_users(self) -> list[ForgeUser]:
        raise NotImplementedError(
            "list_forge_users is not served over NATS: only the engine that "
            "owns the forge compares its users with IAM"
        )

    def list_contents(
        self, *, repo_id: str, path: str = "", ref: str | None = None
    ) -> list[ContentEntry]:
        request = source_control_pb2.ListContentsRequest(
            context=self._context(), repo_id=repo_id, path=path
        )
        if ref is not None:
            request.ref = ref
        response = self._call(
            f"{SUBJECT_PREFIX}.list_contents",
            request,
            source_control_pb2.ListContentsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [_pb_to_content_entry(e) for e in response.entries.entries]

    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent:
        request = source_control_pb2.GetFileRequest(
            context=self._context(), repo_id=repo_id, path=path
        )
        if ref is not None:
            request.ref = ref
        response = self._call(
            f"{SUBJECT_PREFIX}.get_file", request, source_control_pb2.GetFileResponse
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_file_content(response.file)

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
        if isinstance(content, bytes):
            request = source_control_pb2.UpsertFileRequest(
                context=self._context(),
                repo_id=repo_id,
                path=path,
                binary_content=content,
                message=message,
                branch=branch,
            )
        else:
            request = source_control_pb2.UpsertFileRequest(
                context=self._context(),
                repo_id=repo_id,
                path=path,
                text_content=content,
                message=message,
                branch=branch,
            )
        if author_name is not None:
            request.author_name = author_name
        if author_email is not None:
            request.author_email = author_email
        response = self._call(
            f"{SUBJECT_PREFIX}.upsert_file",
            request,
            source_control_pb2.UpsertFileResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_commit(response.commit)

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
        request = source_control_pb2.UpsertFilesRequest(
            context=self._context(),
            repo_id=repo_id,
            files=[_file_write_to_pb(f) for f in files],
            message=message,
            branch=branch,
        )
        if author_name is not None:
            request.author_name = author_name
        if author_email is not None:
            request.author_email = author_email
        if expected_head is not None:
            request.expected_head = expected_head
        response = self._call(
            f"{SUBJECT_PREFIX}.upsert_files",
            request,
            source_control_pb2.UpsertFilesResponse,
        )
        if response.HasField("error"):
            if response.error.code == "HEAD_MOVED":
                detail = response.error_detail
                raise HeadMovedError(
                    response.error.message,
                    head=detail.head if detail.HasField("head") else None,
                )
            _raise_for_error(response.error)
        return _pb_to_commit(response.commit)

    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        request = source_control_pb2.ListCommitsRequest(
            context=self._context(), repo_id=repo_id, limit=limit
        )
        if ref is not None:
            request.ref = ref
        response = self._call(
            f"{SUBJECT_PREFIX}.list_commits",
            request,
            source_control_pb2.ListCommitsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [_pb_to_commit(c) for c in response.commits.commits]

    def list_branches(self, *, repo_id: str) -> list[Branch]:
        request = source_control_pb2.ListBranchesRequest(
            context=self._context(), repo_id=repo_id
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.list_branches",
            request,
            source_control_pb2.ListBranchesResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [_pb_to_branch(b) for b in response.branches.branches]

    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        request = source_control_pb2.CreateBranchRequest(
            context=self._context(), repo_id=repo_id, name=name, from_ref=from_ref
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.create_branch",
            request,
            source_control_pb2.CreateBranchResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_branch(response.branch)

    def delete_branch(self, *, repo_id: str, name: str) -> None:
        request = source_control_pb2.DeleteBranchRequest(
            context=self._context(), repo_id=repo_id, name=name
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.delete_branch",
            request,
            source_control_pb2.DeleteBranchResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        request = source_control_pb2.GetDiffRequest(
            context=self._context(), repo_id=repo_id, base=base, head=head
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.get_diff", request, source_control_pb2.GetDiffResponse
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_diff(response.diff)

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
            raise NotImplementedError(_NO_AS_USER)
        timeout = max(self._timeout_seconds, AS_PERSON_TIMEOUT_SECONDS)
        request = source_control_pb2.CreateProposalRequest(
            context=self._context(timeout),
            repo_id=repo_id,
            title=title,
            body=body,
            source_branch=source_branch,
            target_branch=target_branch,
            reviewers=reviewers or [],
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.create_proposal",
            request,
            source_control_pb2.CreateProposalResponse,
            timeout_seconds=timeout,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_proposal(response.proposal)

    def list_proposals(self, *, repo_id: str, state: str = "open") -> list[Proposal]:
        request = source_control_pb2.ListProposalsRequest(
            context=self._context(), repo_id=repo_id, state=state
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.list_proposals",
            request,
            source_control_pb2.ListProposalsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [_pb_to_proposal(p) for p in response.proposals.proposals]

    def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
        request = source_control_pb2.GetProposalRequest(
            context=self._context(), repo_id=repo_id, number=number
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.get_proposal",
            request,
            source_control_pb2.GetProposalResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_proposal(response.proposal)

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
        request = source_control_pb2.UpdateProposalRequest(
            context=self._context(), repo_id=repo_id, number=number
        )
        # Unset is "does not change": an empty body or title still crosses.
        if state is not None:
            request.state = state
        if target_branch is not None:
            request.target_branch = target_branch
        if title is not None:
            request.title = title
        if body is not None:
            request.body = body
        response = self._call(
            f"{SUBJECT_PREFIX}.update_proposal",
            request,
            source_control_pb2.UpdateProposalResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_proposal(response.proposal)

    def get_proposal_diff(self, *, repo_id: str, number: int) -> Diff:
        request = source_control_pb2.GetProposalDiffRequest(
            context=self._context(), repo_id=repo_id, number=number
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.get_proposal_diff",
            request,
            source_control_pb2.GetProposalDiffResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_diff(response.diff)

    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        request = source_control_pb2.ListProposalCommitsRequest(
            context=self._context(), repo_id=repo_id, number=number
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.list_proposal_commits",
            request,
            source_control_pb2.ListProposalCommitsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [_pb_to_commit(c) for c in response.commits.commits]

    def list_comments(self, *, repo_id: str, number: int) -> list[Comment]:
        request = source_control_pb2.ListCommentsRequest(
            context=self._context(), repo_id=repo_id, number=number
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.list_comments",
            request,
            source_control_pb2.ListCommentsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [_pb_to_comment(c) for c in response.comments.comments]

    def list_reviews(self, *, repo_id: str, number: int) -> list[Review]:
        request = source_control_pb2.ListReviewsRequest(
            context=self._context(), repo_id=repo_id, number=number
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.list_reviews",
            request,
            source_control_pb2.ListReviewsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [_pb_to_review(r) for r in response.reviews.reviews]

    def add_comment(
        self,
        *,
        repo_id: str,
        number: int,
        body: str,
        path: str | None = None,
        line: int | None = None,
    ) -> Comment:
        request = source_control_pb2.AddCommentRequest(
            context=self._context(), repo_id=repo_id, number=number, body=body
        )
        if path is not None:
            request.path = path
        if line is not None:
            request.line = line
        response = self._call(
            f"{SUBJECT_PREFIX}.add_comment",
            request,
            source_control_pb2.AddCommentResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_comment(response.comment)

    def submit_review(
        self, *, repo_id: str, number: int, event: str, body: str = ""
    ) -> Review:
        timeout = max(self._timeout_seconds, AS_PERSON_TIMEOUT_SECONDS)
        request = source_control_pb2.SubmitReviewRequest(
            context=self._context(timeout),
            repo_id=repo_id,
            number=number,
            event=event,
            body=body,
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.submit_review",
            request,
            source_control_pb2.SubmitReviewResponse,
            timeout_seconds=timeout,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_review(response.review)

    def list_checks(self, *, repo_id: str, number: int) -> list[Check]:
        request = source_control_pb2.ListChecksRequest(
            context=self._context(), repo_id=repo_id, number=number
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.list_checks",
            request,
            source_control_pb2.ListChecksResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [_pb_to_check(c) for c in response.checks.checks]

    def set_branch_protection(
        self,
        *,
        repo_id: str,
        branch: str,
        required_approvals: int | None = None,
        required_checks: list[str] | None = None,
        service_only: bool = False,
    ) -> None:
        request = source_control_pb2.SetBranchProtectionRequest(
            context=self._context(),
            repo_id=repo_id,
            branch=branch,
            required_approvals=required_approvals or 0,
            required_checks=list(required_checks or ()),
            service_only=service_only,
            keep_approvals=required_approvals is None,
            keep_checks=required_checks is None,
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.set_branch_protection",
            request,
            source_control_pb2.SetBranchProtectionResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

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
            raise NotImplementedError(_NO_AS_USER)
        # A forge can wait before it answers a merge (Forgejo: while it checks
        # the pull request), longer than the client's default deadline.
        timeout = max(self._timeout_seconds, MERGE_TIMEOUT_SECONDS)
        request = source_control_pb2.MergeRequest(
            context=self._context(timeout),
            repo_id=repo_id,
            number=number,
            method=method,
        )
        if head_sha is not None:
            request.head_sha = head_sha
        if target_branch is not None:
            request.target_branch = target_branch
        response = self._call(
            f"{SUBJECT_PREFIX}.merge",
            request,
            source_control_pb2.MergeResponse,
            timeout_seconds=timeout,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_merge_result(response.merge_result)

    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        request = source_control_pb2.ListWorkflowRunsRequest(
            context=self._context(), repo_id=repo_id, limit=limit
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.list_workflow_runs",
            request,
            source_control_pb2.ListWorkflowRunsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [_pb_to_workflow_run(r) for r in response.workflow_runs.workflow_runs]

    def mint_git_token(
        self, *, user_id: str = "", external_id: str | None = None
    ) -> str:
        # The owner mints for the call's user; ``user_id`` is ignored there.
        del external_id
        request = source_control_pb2.MintGitTokenRequest(
            context=self._context(), user_id=user_id
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.mint_git_token",
            request,
            source_control_pb2.MintGitTokenResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return response.token

    def mint_revocable_git_token(
        self, *, user_id: str = "", external_id: str | None = None
    ) -> GitToken:
        # The owner mints for the call's user; ``user_id`` is not sent.
        del user_id, external_id
        request = source_control_pb2.MintRevocableGitTokenRequest(
            context=self._context()
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.mint_revocable_git_token",
            request,
            source_control_pb2.MintRevocableGitTokenResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return GitToken(name=response.git_token.name, token=response.git_token.token)

    def revoke_git_token(
        self, *, user_id: str = "", name: str, external_id: str | None = None
    ) -> None:
        # The owner knows the call's user. Another principal's token
        # (``external_id``) is for the engine's own account: the owner checks it.
        del user_id
        holder = external_id if external_id != call_subject() else None
        request = source_control_pb2.RevokeGitTokenRequest(
            context=self._context(), name=name, holder=holder or ""
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.revoke_git_token",
            request,
            source_control_pb2.RevokeGitTokenResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def list_git_tokens(
        self, *, user_id: str = "", external_id: str | None = None
    ) -> list[str]:
        # The owner lists the names of the call's user's tokens only.
        del user_id, external_id
        response = self._call(
            f"{SUBJECT_PREFIX}.list_git_tokens",
            source_control_pb2.ListGitTokensRequest(context=self._context()),
            source_control_pb2.ListGitTokensResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return list(response.tokens.names)

    def mint_repo_token(
        self, *, repo_id: str, permission: str = "write", ttl_seconds: int = 3600
    ) -> RepoToken:
        request = source_control_pb2.MintRepoTokenRequest(
            context=self._context(),
            repo_id=repo_id,
            permission=permission,
            ttl_seconds=ttl_seconds,
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.mint_repo_token",
            request,
            source_control_pb2.MintRepoTokenResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return _pb_to_repo_token(response.repo_token)

    def revoke_repo_token(self, *, repo_id: str, token: str) -> None:
        request = source_control_pb2.RevokeRepoTokenRequest(
            context=self._context(), repo_id=repo_id, token=token
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.revoke_repo_token",
            request,
            source_control_pb2.RevokeRepoTokenResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
