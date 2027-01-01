"""NATS RPC primary adapter for the source_control kernel domain.

Exposes a real ``ISourceControlAdapter`` -- or, in practice, the real
``SourceControlService`` domain object -- as a NATS micro-service (see
``naas_abi_core/proto/source_control/v1/source_control.proto`` for the wire
contract and ``naas_abi_core/proto/README.md`` for why it lives there). This
is the server side; the matching client is
``SourceControlSecondaryAdapterNATSClient``.

Auth (see ``naas_abi_core.engine.nats_auth``): every incoming request
must carry an engine token, verified against the JWKS, in the ``Nats-Auth-Token`` header
(``AUTH_HEADER``, imported from ``source_control_nats_contract`` below --
that's a neutral module neither adapter owns, so this file and the client's
don't depend on each other; see that module's docstring for why).

This v1 contract has no streaming/callback members at all -- every
``ISourceControlAdapter`` method is plain request/response, so each one gets an
endpoint here.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

import nats
import nats.micro
from google.protobuf.message import DecodeError, Message
from naas_abi_core import logger
from naas_abi_core.engine.call_context import call_subject
from naas_abi_core.engine.nats_auth import TokenVerifier
from naas_abi_core.engine.nats_dispatch import DomainRPCDispatcher
from naas_abi_core.engine.nats_rpc import (
    RequestPayloadError,
    authenticate_request,
    request_payload,
    respond_protobuf,
)
from naas_abi_core.engine.nats_sessions import ServicePrimary
from naas_abi_core.engine.nats_tracing import TracedService, add_traced_service
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.proto.source_control.v1 import source_control_pb2
from naas_abi_core.services.iam.guard import authorization_error_code
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.source_control.adapters.source_control_nats_contract import (
    AUTH_HEADER,
    SERVICE_NAME,
    SERVICE_VERSION,
    SUBJECT_PREFIX,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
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
from naas_abi_core.services.source_control.SourceControlService import (
    ALL_FORGES,
    SourceControlService,
)
from nats.micro.request import Request

__all__ = [
    "AUTH_HEADER",
    "SERVICE_NAME",
    "SERVICE_VERSION",
    "SUBJECT_PREFIX",
    "SourceControlPrimaryAdapterNATS",
]

_RequestT = TypeVar("_RequestT", bound=Message)
_ResponseT = TypeVar("_ResponseT", bound=Message)


# ---------------------------------------------------------------------------
# DTO <-> Protobuf conversions -- mirror SourceControlPorts.py's dataclasses
# field-for-field. Optional fields are left unset rather than sent as empty
# when the adapter didn't populate them, so HasField on the client side
# reflects "the adapter didn't know this" rather than "this really is empty".
# ---------------------------------------------------------------------------


def _repo_to_pb(repo: Repo) -> source_control_pb2.Repo:
    pb = source_control_pb2.Repo(
        id=repo.id,
        name=repo.name,
        owner=repo.owner,
        default_branch=repo.default_branch,
        clone_url=repo.clone_url,
        html_url=repo.html_url,
        description=repo.description,
        private=repo.private,
        empty=repo.empty,
        forge=repo.forge,
    )
    if repo.updated_at is not None:
        pb.updated_at = repo.updated_at
    return pb


def _content_entry_to_pb(entry: ContentEntry) -> source_control_pb2.ContentEntry:
    return source_control_pb2.ContentEntry(
        name=entry.name, path=entry.path, type=entry.type, size=entry.size
    )


def _file_content_to_pb(file_content: FileContent) -> source_control_pb2.FileContent:
    pb = source_control_pb2.FileContent(
        path=file_content.path,
        name=file_content.name,
        size=file_content.size,
        is_binary=file_content.is_binary,
    )
    if file_content.text is not None:
        pb.text = file_content.text
    if file_content.data is not None:
        pb.data = file_content.data
    return pb


def _file_write_from_pb(pb: source_control_pb2.FileWrite) -> FileWrite:
    content: str | bytes = (
        pb.binary_content
        if pb.WhichOneof("content") == "binary_content"
        else pb.text_content
    )
    return FileWrite(path=pb.path, content=content, delete=pb.delete)


def _commit_to_pb(commit: Commit) -> source_control_pb2.Commit:
    pb = source_control_pb2.Commit(
        sha=commit.sha, message=commit.message, author=commit.author
    )
    if commit.date is not None:
        pb.date = commit.date
    return pb


def _branch_to_pb(branch: Branch) -> source_control_pb2.Branch:
    return source_control_pb2.Branch(
        name=branch.name, commit_sha=branch.commit_sha, protected=branch.protected
    )


def _diff_file_to_pb(diff_file: DiffFile) -> source_control_pb2.DiffFile:
    pb = source_control_pb2.DiffFile(
        path=diff_file.path,
        status=diff_file.status,
        additions=diff_file.additions,
        deletions=diff_file.deletions,
    )
    if diff_file.patch is not None:
        pb.patch = diff_file.patch
    if diff_file.old_path is not None:
        pb.old_path = diff_file.old_path
    return pb


def _diff_to_pb(diff: Diff) -> source_control_pb2.Diff:
    return source_control_pb2.Diff(
        files=[_diff_file_to_pb(f) for f in diff.files], truncated=diff.truncated
    )


def _comment_to_pb(comment: Comment) -> source_control_pb2.Comment:
    pb = source_control_pb2.Comment(
        id=comment.id, body=comment.body, author=comment.author
    )
    if comment.path is not None:
        pb.path = comment.path
    if comment.line is not None:
        pb.line = comment.line
    if comment.created_at is not None:
        pb.created_at = comment.created_at
    return pb


def _review_to_pb(review: Review) -> source_control_pb2.Review:
    pb = source_control_pb2.Review(
        id=review.id, state=review.state, body=review.body, author=review.author
    )
    if review.submitted_at is not None:
        pb.submitted_at = review.submitted_at
    return pb


def _check_to_pb(check: Check) -> source_control_pb2.Check:
    pb = source_control_pb2.Check(name=check.name, status=check.status)
    if check.conclusion is not None:
        pb.conclusion = check.conclusion
    return pb


def _proposal_to_pb(proposal: Proposal) -> source_control_pb2.Proposal:
    pb = source_control_pb2.Proposal(
        id=proposal.id,
        number=proposal.number,
        title=proposal.title,
        body=proposal.body,
        state=proposal.state,
        source_branch=proposal.source_branch,
        target_branch=proposal.target_branch,
        author=proposal.author,
        mergeable=proposal.mergeable,
        approvals=proposal.approvals,
        html_url=proposal.html_url,
    )
    if proposal.head_sha is not None:
        pb.head_sha = proposal.head_sha
    return pb


def _workflow_run_to_pb(run: WorkflowRun) -> source_control_pb2.WorkflowRun:
    pb = source_control_pb2.WorkflowRun(
        id=run.id,
        name=run.name,
        workflow_id=run.workflow_id,
        display_title=run.display_title,
        run_number=run.run_number,
        event=run.event,
        status=run.status,
        head_branch=run.head_branch,
        head_sha=run.head_sha,
        url=run.url,
    )
    if run.created_at is not None:
        pb.created_at = run.created_at
    if run.run_started_at is not None:
        pb.run_started_at = run.run_started_at
    if run.updated_at is not None:
        pb.updated_at = run.updated_at
    return pb


def _merge_result_to_pb(result: MergeResult) -> source_control_pb2.MergeResult:
    pb = source_control_pb2.MergeResult(merged=result.merged)
    if result.sha is not None:
        pb.sha = result.sha
    if result.message is not None:
        pb.message = result.message
    return pb


def _repo_token_to_pb(token: RepoToken) -> source_control_pb2.RepoToken:
    # The token goes only in the reply to its caller: never log it.
    pb = source_control_pb2.RepoToken(
        token=token.token, username=token.username, permission=token.permission
    )
    if token.expires_at is not None:
        pb.expires_at = token.expires_at
    return pb


class SourceControlPrimaryAdapterNATS(ServicePrimary):
    """Serves source_control over NATS RPC (request/reply).

    Wraps a real adapter *or* the domain service and registers one NATS
    micro-service endpoint per method (every one -- this port has no
    streaming/callback members). Each endpoint authenticates the caller via
    ``Nats-Auth-Token`` before doing anything else, then decodes the
    Protobuf request, calls straight through to the wrapped object, and
    encodes a Protobuf response. Errors -- auth failures, known domain
    exceptions, anything unexpected -- are always reported as a normal
    response carrying a populated ``CallError``, never as a crashed handler
    or a raw NATS-level error.

    Accepts either an ``ISourceControlAdapter`` (a bare secondary adapter,
    e.g. in tests) or a ``SourceControlService`` (the real engine-loaded
    domain service) -- deliberately, not for convenience: wrapping the raw
    adapter instead of the domain service would silently skip
    ``SourceControlService``'s event publishing
    (``ProposalOpened``/``ReviewSubmitted``/``ProposalMerged``/
    ``ProposalMergeBlocked``) for every remote caller, which would only
    diverge from in-process behaviour, not match it. ``EngineNATSLoader``
    always passes the domain service.
    """

    def __init__(
        self,
        adapter: ISourceControlAdapter | SourceControlService,
        verifier: TokenVerifier,
    ) -> None:
        self._adapter = adapter
        self._verifier = verifier
        self._dispatch = DomainRPCDispatcher(SERVICE_NAME)
        self._service: TracedService | None = None

    async def start(self, nc: nats.NATS) -> None:
        """Register the ``source_control`` NATS service on ``nc``.

        ``nc`` must already be connected -- this adapter never manages the
        connection lifecycle itself, only the service/endpoints layered on
        top of it. Calling this more than once is a no-op.
        """
        if self._service is not None:
            return

        service = await add_traced_service(
            nc,
            name=SERVICE_NAME,
            version=SERVICE_VERSION,
            description="ABI kernel source_control domain, exposed over NATS RPC (v1).",
        )
        await service.add_endpoint(
            name="ensure_user",
            subject=f"{SUBJECT_PREFIX}.ensure_user",
            handler=self._handle_ensure_user,
        )
        await service.add_endpoint(
            name="own_forge_user",
            subject=f"{SUBJECT_PREFIX}.own_forge_user",
            handler=self._handle_own_forge_user,
        )
        await service.add_endpoint(
            name="ensure_repo",
            subject=f"{SUBJECT_PREFIX}.ensure_repo",
            handler=self._handle_ensure_repo,
        )
        await service.add_endpoint(
            name="create_repo",
            subject=f"{SUBJECT_PREFIX}.create_repo",
            handler=self._handle_create_repo,
        )
        await service.add_endpoint(
            name="list_repos",
            subject=f"{SUBJECT_PREFIX}.list_repos",
            handler=self._handle_list_repos,
        )
        await service.add_endpoint(
            name="delete_repo",
            subject=f"{SUBJECT_PREFIX}.delete_repo",
            handler=self._handle_delete_repo,
        )
        await service.add_endpoint(
            name="add_collaborator",
            subject=f"{SUBJECT_PREFIX}.add_collaborator",
            handler=self._handle_add_collaborator,
        )
        await service.add_endpoint(
            name="remove_collaborator",
            subject=f"{SUBJECT_PREFIX}.remove_collaborator",
            handler=self._handle_remove_collaborator,
        )
        await service.add_endpoint(
            name="list_collaborators",
            subject=f"{SUBJECT_PREFIX}.list_collaborators",
            handler=self._handle_list_collaborators,
        )
        await service.add_endpoint(
            name="list_contents",
            subject=f"{SUBJECT_PREFIX}.list_contents",
            handler=self._handle_list_contents,
        )
        await service.add_endpoint(
            name="get_file",
            subject=f"{SUBJECT_PREFIX}.get_file",
            handler=self._handle_get_file,
        )
        await service.add_endpoint(
            name="upsert_file",
            subject=f"{SUBJECT_PREFIX}.upsert_file",
            handler=self._handle_upsert_file,
        )
        await service.add_endpoint(
            name="upsert_files",
            subject=f"{SUBJECT_PREFIX}.upsert_files",
            handler=self._handle_upsert_files,
        )
        await service.add_endpoint(
            name="list_commits",
            subject=f"{SUBJECT_PREFIX}.list_commits",
            handler=self._handle_list_commits,
        )
        await service.add_endpoint(
            name="list_branches",
            subject=f"{SUBJECT_PREFIX}.list_branches",
            handler=self._handle_list_branches,
        )
        await service.add_endpoint(
            name="create_branch",
            subject=f"{SUBJECT_PREFIX}.create_branch",
            handler=self._handle_create_branch,
        )
        await service.add_endpoint(
            name="delete_branch",
            subject=f"{SUBJECT_PREFIX}.delete_branch",
            handler=self._handle_delete_branch,
        )
        await service.add_endpoint(
            name="get_diff",
            subject=f"{SUBJECT_PREFIX}.get_diff",
            handler=self._handle_get_diff,
        )
        await service.add_endpoint(
            name="create_proposal",
            subject=f"{SUBJECT_PREFIX}.create_proposal",
            handler=self._handle_create_proposal,
        )
        await service.add_endpoint(
            name="list_proposals",
            subject=f"{SUBJECT_PREFIX}.list_proposals",
            handler=self._handle_list_proposals,
        )
        await service.add_endpoint(
            name="get_proposal",
            subject=f"{SUBJECT_PREFIX}.get_proposal",
            handler=self._handle_get_proposal,
        )
        await service.add_endpoint(
            name="update_proposal",
            subject=f"{SUBJECT_PREFIX}.update_proposal",
            handler=self._handle_update_proposal,
        )
        await service.add_endpoint(
            name="get_proposal_diff",
            subject=f"{SUBJECT_PREFIX}.get_proposal_diff",
            handler=self._handle_get_proposal_diff,
        )
        await service.add_endpoint(
            name="list_proposal_commits",
            subject=f"{SUBJECT_PREFIX}.list_proposal_commits",
            handler=self._handle_list_proposal_commits,
        )
        await service.add_endpoint(
            name="list_comments",
            subject=f"{SUBJECT_PREFIX}.list_comments",
            handler=self._handle_list_comments,
        )
        await service.add_endpoint(
            name="list_reviews",
            subject=f"{SUBJECT_PREFIX}.list_reviews",
            handler=self._handle_list_reviews,
        )
        await service.add_endpoint(
            name="add_comment",
            subject=f"{SUBJECT_PREFIX}.add_comment",
            handler=self._handle_add_comment,
        )
        await service.add_endpoint(
            name="submit_review",
            subject=f"{SUBJECT_PREFIX}.submit_review",
            handler=self._handle_submit_review,
        )
        await service.add_endpoint(
            name="list_checks",
            subject=f"{SUBJECT_PREFIX}.list_checks",
            handler=self._handle_list_checks,
        )
        await service.add_endpoint(
            name="set_branch_protection",
            subject=f"{SUBJECT_PREFIX}.set_branch_protection",
            handler=self._handle_set_branch_protection,
        )
        await service.add_endpoint(
            name="merge",
            subject=f"{SUBJECT_PREFIX}.merge",
            handler=self._handle_merge,
        )
        await service.add_endpoint(
            name="list_workflow_runs",
            subject=f"{SUBJECT_PREFIX}.list_workflow_runs",
            handler=self._handle_list_workflow_runs,
        )
        await service.add_endpoint(
            name="mint_git_token",
            subject=f"{SUBJECT_PREFIX}.mint_git_token",
            handler=self._handle_mint_git_token,
        )
        await service.add_endpoint(
            name="mint_revocable_git_token",
            subject=f"{SUBJECT_PREFIX}.mint_revocable_git_token",
            handler=self._handle_mint_revocable_git_token,
        )
        await service.add_endpoint(
            name="revoke_git_token",
            subject=f"{SUBJECT_PREFIX}.revoke_git_token",
            handler=self._handle_revoke_git_token,
        )
        await service.add_endpoint(
            name="list_git_tokens",
            subject=f"{SUBJECT_PREFIX}.list_git_tokens",
            handler=self._handle_list_git_tokens,
        )
        await service.add_endpoint(
            name="mint_repo_token",
            subject=f"{SUBJECT_PREFIX}.mint_repo_token",
            handler=self._handle_mint_repo_token,
        )
        await service.add_endpoint(
            name="revoke_repo_token",
            subject=f"{SUBJECT_PREFIX}.revoke_repo_token",
            handler=self._handle_revoke_repo_token,
        )
        self._service = service

    async def stop(self) -> None:
        """Deregister the service, draining its subscriptions."""
        service = self._service
        self._service = None
        try:
            if service is not None:
                await service.stop()
        finally:
            self._dispatch.close()

    # ------------------------------------------------------------------
    # Shared request handling: auth, decode, dispatch, encode.
    # ------------------------------------------------------------------

    async def _handle(
        self,
        request: Request,
        request_cls: type[_RequestT],
        response_cls: Callable[..., _ResponseT],
        call: Callable[[_RequestT], _ResponseT],
    ) -> None:
        caller = await authenticate_request(request, self._verifier, response_cls)
        if caller is None:
            return

        parsed_request = request_cls()
        try:
            parsed_request.ParseFromString(await request_payload(request))
        except RequestPayloadError as exc:
            await self._respond_error(
                request, response_cls, exc.code, exc.message, retryable=False
            )
            return
        except DecodeError:
            await self._respond_error(
                request,
                response_cls,
                "INVALID_ARGUMENT",
                "invalid protobuf request",
                retryable=False,
            )
            return

        try:
            # The adapter port is synchronous and may block for seconds (network
            # round trips, slow backends). Every primary shares ONE event loop and
            # ONE connection (nats_runtime), so run the call on a worker thread:
            # inline it would stall every other endpoint of every service in the
            # process, plus nats-py's own PING/PONG handling.
            response = await self._dispatch.call(call, parsed_request, caller)
        except (PermissionDeniedError, ResourceNotFoundError) as exc:
            await self._respond_error(
                request,
                response_cls,
                authorization_error_code(exc) or "PERMISSION_DENIED",
                str(exc),
                retryable=False,
            )
            return
        except RepoExistsError as exc:
            await self._respond_error(
                request,
                response_cls,
                "REPO_EXISTS",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except RepoNotFoundError as exc:
            await self._respond_error(
                request,
                response_cls,
                "REPO_NOT_FOUND",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except BranchNotFoundError as exc:
            await self._respond_error(
                request,
                response_cls,
                "BRANCH_NOT_FOUND",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except ProposalNotFoundError as exc:
            await self._respond_error(
                request,
                response_cls,
                "PROPOSAL_NOT_FOUND",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except BranchNameConflictError as exc:
            await self._respond_error(
                request,
                response_cls,
                "BRANCH_NAME_CONFLICT",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except MergeConflictError as exc:
            await self._respond_error(
                request,
                response_cls,
                "MERGE_CONFLICT",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except ProposalHeadChangedError as exc:
            await self._respond_error(
                request,
                response_cls,
                "PROPOSAL_HEAD_CHANGED",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except ProposalMergedElsewhereError as exc:
            await self._respond_error(
                request,
                response_cls,
                "PROPOSAL_MERGED_ELSEWHERE",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except ProposalTargetChangedError as exc:
            await self._respond_error(
                request,
                response_cls,
                "PROPOSAL_TARGET_CHANGED",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except ProposalMergedError as exc:
            await self._respond_error(
                request,
                response_cls,
                "PROPOSAL_MERGED",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except MergeBlockedError as exc:
            await self._respond_error(
                request,
                response_cls,
                "MERGE_BLOCKED",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except AccessDeniedError as exc:
            await self._respond_error(
                request,
                response_cls,
                "ACCESS_DENIED",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except ValidationError as exc:
            await self._respond_error(
                request,
                response_cls,
                "VALIDATION_ERROR",
                str(exc),
                retryable=False,
                status=exc.status,
            )
            return
        except NotImplementedError as exc:
            # The wrapped adapter cannot do this (e.g. a backend without the
            # operation): say so instead of a retryable INTERNAL.
            await self._respond_error(
                request, response_cls, "UNIMPLEMENTED", str(exc), retryable=False
            )
            return
        except Exception:  # noqa: BLE001 - a handler must never crash the service
            logger.opt(exception=True).error(
                f"SourceControlPrimaryAdapterNATS: unexpected error handling {request.subject!r}"
            )
            await self._respond_error(
                request, response_cls, "INTERNAL", "internal error", retryable=True
            )
            return

        await respond_protobuf(request, response, response_cls)

    @staticmethod
    async def _respond_error(
        request: Request,
        response_cls: Callable[..., Message],
        code: str,
        message: str,
        *,
        retryable: bool,
        status: int | None = None,
    ) -> None:
        error = common_pb2.CallError(code=code, message=message, retryable=retryable)
        if status is not None:
            error.status = status
        response = response_cls(error=error)
        await respond_protobuf(request, response, response_cls)

    # ------------------------------------------------------------------
    # Endpoint handlers -- one per ISourceControlAdapter method.
    # ------------------------------------------------------------------

    async def _handle_ensure_user(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.EnsureUserRequest,
            source_control_pb2.EnsureUserResponse,
            self._call_ensure_user,
        )

    def _call_ensure_user(
        self, req: source_control_pb2.EnsureUserRequest
    ) -> source_control_pb2.EnsureUserResponse:
        user_id = self._adapter.ensure_user(
            external_id=req.external_id, email=req.email, username=req.username
        )
        return source_control_pb2.EnsureUserResponse(user_id=user_id)

    async def _handle_own_forge_user(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.OwnForgeUserRequest,
            source_control_pb2.OwnForgeUserResponse,
            self._call_own_forge_user,
        )

    def _call_own_forge_user(
        self, req: source_control_pb2.OwnForgeUserRequest
    ) -> source_control_pb2.OwnForgeUserResponse:
        # The principal is the verified caller's, never a request field.
        del req
        if isinstance(self._adapter, SourceControlService):
            username = self._adapter.own_forge_user()
        else:
            subject = call_subject()
            username = self._adapter.find_user(external_id=subject) if subject else None
        return source_control_pb2.OwnForgeUserResponse(username=username or "")

    def _on_forge(self, method: str, forge: str, **values: object) -> Any:
        """``method`` of the wrapped service with the request's ``forge``
        (empty: the default forge). A bare adapter is one forge, the default
        one: it has no named forge, and all its forges are itself."""
        if isinstance(self._adapter, SourceControlService):
            if forge:
                values["forge"] = forge
        elif forge and not (method == "list_repos" and forge == ALL_FORGES):
            raise ValidationError(f"Invalid forge: {forge!r}")
        return getattr(self._adapter, method)(**values)

    async def _handle_ensure_repo(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.EnsureRepoRequest,
            source_control_pb2.EnsureRepoResponse,
            self._call_ensure_repo,
        )

    def _call_ensure_repo(
        self, req: source_control_pb2.EnsureRepoRequest
    ) -> source_control_pb2.EnsureRepoResponse:
        repo = self._on_forge(
            "ensure_repo",
            req.forge,
            owner=req.owner,
            name=req.name,
            private=req.private,
            auto_init=req.auto_init,
        )
        return source_control_pb2.EnsureRepoResponse(repo=_repo_to_pb(repo))

    async def _handle_create_repo(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.CreateRepoRequest,
            source_control_pb2.CreateRepoResponse,
            self._call_create_repo,
        )

    def _call_create_repo(
        self, req: source_control_pb2.CreateRepoRequest
    ) -> source_control_pb2.CreateRepoResponse:
        repo = self._on_forge(
            "create_repo",
            req.forge,
            owner=req.owner,
            name=req.name,
            private=req.private,
            auto_init=req.auto_init,
        )
        return source_control_pb2.CreateRepoResponse(repo=_repo_to_pb(repo))

    async def _handle_list_repos(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListReposRequest,
            source_control_pb2.ListReposResponse,
            self._call_list_repos,
        )

    def _call_list_repos(
        self, req: source_control_pb2.ListReposRequest
    ) -> source_control_pb2.ListReposResponse:
        repos = self._on_forge("list_repos", req.forge)
        return source_control_pb2.ListReposResponse(
            repos=source_control_pb2.Repos(repos=[_repo_to_pb(r) for r in repos])
        )

    async def _handle_delete_repo(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.DeleteRepoRequest,
            source_control_pb2.DeleteRepoResponse,
            self._call_delete_repo,
        )

    def _call_delete_repo(
        self, req: source_control_pb2.DeleteRepoRequest
    ) -> source_control_pb2.DeleteRepoResponse:
        self._adapter.delete_repo(repo_id=req.repo_id)
        return source_control_pb2.DeleteRepoResponse()

    async def _handle_add_collaborator(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.AddCollaboratorRequest,
            source_control_pb2.AddCollaboratorResponse,
            self._call_add_collaborator,
        )

    def _call_add_collaborator(
        self, req: source_control_pb2.AddCollaboratorRequest
    ) -> source_control_pb2.AddCollaboratorResponse:
        self._adapter.add_collaborator(
            repo_id=req.repo_id, username=req.username, permission=req.permission
        )
        return source_control_pb2.AddCollaboratorResponse()

    async def _handle_remove_collaborator(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.RemoveCollaboratorRequest,
            source_control_pb2.RemoveCollaboratorResponse,
            self._call_remove_collaborator,
        )

    def _call_remove_collaborator(
        self, req: source_control_pb2.RemoveCollaboratorRequest
    ) -> source_control_pb2.RemoveCollaboratorResponse:
        self._adapter.remove_collaborator(repo_id=req.repo_id, username=req.username)
        return source_control_pb2.RemoveCollaboratorResponse()

    async def _handle_list_collaborators(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListCollaboratorsRequest,
            source_control_pb2.ListCollaboratorsResponse,
            self._call_list_collaborators,
        )

    def _call_list_collaborators(
        self, req: source_control_pb2.ListCollaboratorsRequest
    ) -> source_control_pb2.ListCollaboratorsResponse:
        found = self._adapter.list_collaborators(repo_id=req.repo_id)
        return source_control_pb2.ListCollaboratorsResponse(
            collaborators=source_control_pb2.Collaborators(
                collaborators=[
                    source_control_pb2.Collaborator(
                        username=c.username,
                        permission=c.permission,
                        teams=list(c.teams),
                    )
                    for c in found
                ]
            )
        )

    async def _handle_list_contents(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListContentsRequest,
            source_control_pb2.ListContentsResponse,
            self._call_list_contents,
        )

    def _call_list_contents(
        self, req: source_control_pb2.ListContentsRequest
    ) -> source_control_pb2.ListContentsResponse:
        entries = self._adapter.list_contents(
            repo_id=req.repo_id,
            path=req.path,
            ref=req.ref if req.HasField("ref") else None,
        )
        return source_control_pb2.ListContentsResponse(
            entries=source_control_pb2.ContentEntries(
                entries=[_content_entry_to_pb(e) for e in entries]
            )
        )

    async def _handle_get_file(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.GetFileRequest,
            source_control_pb2.GetFileResponse,
            self._call_get_file,
        )

    def _call_get_file(
        self, req: source_control_pb2.GetFileRequest
    ) -> source_control_pb2.GetFileResponse:
        file_content = self._adapter.get_file(
            repo_id=req.repo_id,
            path=req.path,
            ref=req.ref if req.HasField("ref") else None,
        )
        return source_control_pb2.GetFileResponse(
            file=_file_content_to_pb(file_content)
        )

    async def _handle_upsert_file(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.UpsertFileRequest,
            source_control_pb2.UpsertFileResponse,
            self._call_upsert_file,
        )

    def _call_upsert_file(
        self, req: source_control_pb2.UpsertFileRequest
    ) -> source_control_pb2.UpsertFileResponse:
        content: str | bytes = (
            req.binary_content
            if req.WhichOneof("content") == "binary_content"
            else req.text_content
        )
        commit = self._adapter.upsert_file(
            repo_id=req.repo_id,
            path=req.path,
            content=content,
            message=req.message,
            branch=req.branch,
            author_name=req.author_name if req.HasField("author_name") else None,
            author_email=req.author_email if req.HasField("author_email") else None,
        )
        return source_control_pb2.UpsertFileResponse(commit=_commit_to_pb(commit))

    async def _handle_upsert_files(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.UpsertFilesRequest,
            source_control_pb2.UpsertFilesResponse,
            self._call_upsert_files,
        )

    def _call_upsert_files(
        self, req: source_control_pb2.UpsertFilesRequest
    ) -> source_control_pb2.UpsertFilesResponse:
        files = [_file_write_from_pb(f) for f in req.files]
        conditional = (
            {"expected_head": req.expected_head}
            if req.HasField("expected_head")
            else {}
        )
        try:
            commit = self._adapter.upsert_files(
                repo_id=req.repo_id,
                files=files,
                message=req.message,
                branch=req.branch,
                author_name=req.author_name if req.HasField("author_name") else None,
                author_email=req.author_email if req.HasField("author_email") else None,
                **conditional,
            )
        except HeadMovedError as exc:
            # The branch's head travels beside the error: the caller redoes its
            # change on it.
            response = source_control_pb2.UpsertFilesResponse(
                error=common_pb2.CallError(
                    code="HEAD_MOVED", message=str(exc), retryable=False
                )
            )
            response.error_detail.SetInParent()
            if exc.head is not None:
                response.error_detail.head = exc.head
            return response
        return source_control_pb2.UpsertFilesResponse(commit=_commit_to_pb(commit))

    async def _handle_list_commits(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListCommitsRequest,
            source_control_pb2.ListCommitsResponse,
            self._call_list_commits,
        )

    def _call_list_commits(
        self, req: source_control_pb2.ListCommitsRequest
    ) -> source_control_pb2.ListCommitsResponse:
        commits = self._adapter.list_commits(
            repo_id=req.repo_id,
            ref=req.ref if req.HasField("ref") else None,
            limit=req.limit,
        )
        return source_control_pb2.ListCommitsResponse(
            commits=source_control_pb2.Commits(
                commits=[_commit_to_pb(c) for c in commits]
            )
        )

    async def _handle_list_branches(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListBranchesRequest,
            source_control_pb2.ListBranchesResponse,
            self._call_list_branches,
        )

    def _call_list_branches(
        self, req: source_control_pb2.ListBranchesRequest
    ) -> source_control_pb2.ListBranchesResponse:
        branches = self._adapter.list_branches(repo_id=req.repo_id)
        return source_control_pb2.ListBranchesResponse(
            branches=source_control_pb2.Branches(
                branches=[_branch_to_pb(b) for b in branches]
            )
        )

    async def _handle_create_branch(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.CreateBranchRequest,
            source_control_pb2.CreateBranchResponse,
            self._call_create_branch,
        )

    def _call_create_branch(
        self, req: source_control_pb2.CreateBranchRequest
    ) -> source_control_pb2.CreateBranchResponse:
        branch = self._adapter.create_branch(
            repo_id=req.repo_id, name=req.name, from_ref=req.from_ref
        )
        return source_control_pb2.CreateBranchResponse(branch=_branch_to_pb(branch))

    async def _handle_delete_branch(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.DeleteBranchRequest,
            source_control_pb2.DeleteBranchResponse,
            self._call_delete_branch,
        )

    def _call_delete_branch(
        self, req: source_control_pb2.DeleteBranchRequest
    ) -> source_control_pb2.DeleteBranchResponse:
        self._adapter.delete_branch(repo_id=req.repo_id, name=req.name)
        return source_control_pb2.DeleteBranchResponse()

    async def _handle_get_diff(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.GetDiffRequest,
            source_control_pb2.GetDiffResponse,
            self._call_get_diff,
        )

    def _call_get_diff(
        self, req: source_control_pb2.GetDiffRequest
    ) -> source_control_pb2.GetDiffResponse:
        diff = self._adapter.get_diff(repo_id=req.repo_id, base=req.base, head=req.head)
        return source_control_pb2.GetDiffResponse(diff=_diff_to_pb(diff))

    async def _handle_create_proposal(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.CreateProposalRequest,
            source_control_pb2.CreateProposalResponse,
            self._call_create_proposal,
        )

    def _call_create_proposal(
        self, req: source_control_pb2.CreateProposalRequest
    ) -> source_control_pb2.CreateProposalResponse:
        proposal = self._adapter.create_proposal(
            repo_id=req.repo_id,
            title=req.title,
            body=req.body,
            source_branch=req.source_branch,
            target_branch=req.target_branch,
            reviewers=list(req.reviewers) or None,
        )
        return source_control_pb2.CreateProposalResponse(
            proposal=_proposal_to_pb(proposal)
        )

    async def _handle_list_proposals(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListProposalsRequest,
            source_control_pb2.ListProposalsResponse,
            self._call_list_proposals,
        )

    def _call_list_proposals(
        self, req: source_control_pb2.ListProposalsRequest
    ) -> source_control_pb2.ListProposalsResponse:
        proposals = self._adapter.list_proposals(repo_id=req.repo_id, state=req.state)
        return source_control_pb2.ListProposalsResponse(
            proposals=source_control_pb2.Proposals(
                proposals=[_proposal_to_pb(p) for p in proposals]
            )
        )

    async def _handle_get_proposal(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.GetProposalRequest,
            source_control_pb2.GetProposalResponse,
            self._call_get_proposal,
        )

    def _call_get_proposal(
        self, req: source_control_pb2.GetProposalRequest
    ) -> source_control_pb2.GetProposalResponse:
        proposal = self._adapter.get_proposal(repo_id=req.repo_id, number=req.number)
        return source_control_pb2.GetProposalResponse(
            proposal=_proposal_to_pb(proposal)
        )

    async def _handle_update_proposal(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.UpdateProposalRequest,
            source_control_pb2.UpdateProposalResponse,
            self._call_update_proposal,
        )

    def _call_update_proposal(
        self, req: source_control_pb2.UpdateProposalRequest
    ) -> source_control_pb2.UpdateProposalResponse:
        proposal = self._adapter.update_proposal(
            repo_id=req.repo_id,
            number=req.number,
            state=req.state if req.HasField("state") else None,
            target_branch=(
                req.target_branch if req.HasField("target_branch") else None
            ),
            title=req.title if req.HasField("title") else None,
            body=req.body if req.HasField("body") else None,
        )
        return source_control_pb2.UpdateProposalResponse(
            proposal=_proposal_to_pb(proposal)
        )

    async def _handle_get_proposal_diff(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.GetProposalDiffRequest,
            source_control_pb2.GetProposalDiffResponse,
            self._call_get_proposal_diff,
        )

    def _call_get_proposal_diff(
        self, req: source_control_pb2.GetProposalDiffRequest
    ) -> source_control_pb2.GetProposalDiffResponse:
        diff = self._adapter.get_proposal_diff(repo_id=req.repo_id, number=req.number)
        return source_control_pb2.GetProposalDiffResponse(diff=_diff_to_pb(diff))

    async def _handle_list_proposal_commits(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListProposalCommitsRequest,
            source_control_pb2.ListProposalCommitsResponse,
            self._call_list_proposal_commits,
        )

    def _call_list_proposal_commits(
        self, req: source_control_pb2.ListProposalCommitsRequest
    ) -> source_control_pb2.ListProposalCommitsResponse:
        commits = self._adapter.list_proposal_commits(
            repo_id=req.repo_id, number=req.number
        )
        return source_control_pb2.ListProposalCommitsResponse(
            commits=source_control_pb2.Commits(
                commits=[_commit_to_pb(c) for c in commits]
            )
        )

    async def _handle_list_comments(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListCommentsRequest,
            source_control_pb2.ListCommentsResponse,
            self._call_list_comments,
        )

    def _call_list_comments(
        self, req: source_control_pb2.ListCommentsRequest
    ) -> source_control_pb2.ListCommentsResponse:
        comments = self._adapter.list_comments(repo_id=req.repo_id, number=req.number)
        return source_control_pb2.ListCommentsResponse(
            comments=source_control_pb2.Comments(
                comments=[_comment_to_pb(c) for c in comments]
            )
        )

    async def _handle_list_reviews(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListReviewsRequest,
            source_control_pb2.ListReviewsResponse,
            self._call_list_reviews,
        )

    def _call_list_reviews(
        self, req: source_control_pb2.ListReviewsRequest
    ) -> source_control_pb2.ListReviewsResponse:
        reviews = self._adapter.list_reviews(repo_id=req.repo_id, number=req.number)
        return source_control_pb2.ListReviewsResponse(
            reviews=source_control_pb2.Reviews(
                reviews=[_review_to_pb(r) for r in reviews]
            )
        )

    async def _handle_add_comment(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.AddCommentRequest,
            source_control_pb2.AddCommentResponse,
            self._call_add_comment,
        )

    def _call_add_comment(
        self, req: source_control_pb2.AddCommentRequest
    ) -> source_control_pb2.AddCommentResponse:
        comment = self._adapter.add_comment(
            repo_id=req.repo_id,
            number=req.number,
            body=req.body,
            path=req.path if req.HasField("path") else None,
            line=req.line if req.HasField("line") else None,
        )
        return source_control_pb2.AddCommentResponse(comment=_comment_to_pb(comment))

    async def _handle_submit_review(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.SubmitReviewRequest,
            source_control_pb2.SubmitReviewResponse,
            self._call_submit_review,
        )

    def _call_submit_review(
        self, req: source_control_pb2.SubmitReviewRequest
    ) -> source_control_pb2.SubmitReviewResponse:
        review = self._adapter.submit_review(
            repo_id=req.repo_id, number=req.number, event=req.event, body=req.body
        )
        return source_control_pb2.SubmitReviewResponse(review=_review_to_pb(review))

    async def _handle_list_checks(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListChecksRequest,
            source_control_pb2.ListChecksResponse,
            self._call_list_checks,
        )

    def _call_list_checks(
        self, req: source_control_pb2.ListChecksRequest
    ) -> source_control_pb2.ListChecksResponse:
        checks = self._adapter.list_checks(repo_id=req.repo_id, number=req.number)
        return source_control_pb2.ListChecksResponse(
            checks=source_control_pb2.Checks(checks=[_check_to_pb(c) for c in checks])
        )

    async def _handle_set_branch_protection(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.SetBranchProtectionRequest,
            source_control_pb2.SetBranchProtectionResponse,
            self._call_set_branch_protection,
        )

    def _call_set_branch_protection(
        self, req: source_control_pb2.SetBranchProtectionRequest
    ) -> source_control_pb2.SetBranchProtectionResponse:
        self._adapter.set_branch_protection(
            repo_id=req.repo_id,
            branch=req.branch,
            required_approvals=None if req.keep_approvals else req.required_approvals,
            required_checks=None if req.keep_checks else list(req.required_checks),
            service_only=req.service_only,
        )
        return source_control_pb2.SetBranchProtectionResponse()

    async def _handle_merge(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.MergeRequest,
            source_control_pb2.MergeResponse,
            self._call_merge,
        )

    def _call_merge(
        self, req: source_control_pb2.MergeRequest
    ) -> source_control_pb2.MergeResponse:
        result = self._adapter.merge(
            repo_id=req.repo_id,
            number=req.number,
            method=req.method,
            head_sha=req.head_sha if req.HasField("head_sha") else None,
            **(
                {"target_branch": req.target_branch}
                if req.HasField("target_branch")
                else {}
            ),
        )
        return source_control_pb2.MergeResponse(
            merge_result=_merge_result_to_pb(result)
        )

    async def _handle_list_workflow_runs(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListWorkflowRunsRequest,
            source_control_pb2.ListWorkflowRunsResponse,
            self._call_list_workflow_runs,
        )

    def _call_list_workflow_runs(
        self, req: source_control_pb2.ListWorkflowRunsRequest
    ) -> source_control_pb2.ListWorkflowRunsResponse:
        runs = self._adapter.list_workflow_runs(repo_id=req.repo_id, limit=req.limit)
        return source_control_pb2.ListWorkflowRunsResponse(
            workflow_runs=source_control_pb2.WorkflowRuns(
                workflow_runs=[_workflow_run_to_pb(r) for r in runs]
            )
        )

    async def _handle_mint_git_token(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.MintGitTokenRequest,
            source_control_pb2.MintGitTokenResponse,
            self._call_mint_git_token,
        )

    def _call_mint_git_token(
        self, req: source_control_pb2.MintGitTokenRequest
    ) -> source_control_pb2.MintGitTokenResponse:
        token = self._adapter.mint_git_token(user_id=req.user_id)
        return source_control_pb2.MintGitTokenResponse(token=token)

    async def _handle_mint_revocable_git_token(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.MintRevocableGitTokenRequest,
            source_control_pb2.MintRevocableGitTokenResponse,
            self._call_mint_revocable_git_token,
        )

    def _call_mint_revocable_git_token(
        self, req: source_control_pb2.MintRevocableGitTokenRequest
    ) -> source_control_pb2.MintRevocableGitTokenResponse:
        # The token goes only into the reply to its caller.
        minted = self._adapter.mint_revocable_git_token(user_id="")
        return source_control_pb2.MintRevocableGitTokenResponse(
            git_token=source_control_pb2.GitToken(name=minted.name, token=minted.token)
        )

    async def _handle_revoke_git_token(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.RevokeGitTokenRequest,
            source_control_pb2.RevokeGitTokenResponse,
            self._call_revoke_git_token,
        )

    def _call_revoke_git_token(
        self, req: source_control_pb2.RevokeGitTokenRequest
    ) -> source_control_pb2.RevokeGitTokenResponse:
        holder = req.holder or None
        if isinstance(self._adapter, SourceControlService):
            # The engine's own account alone names a holder: the service checks it.
            self._adapter.revoke_git_token(name=req.name, holder=holder)
        else:
            self._adapter.revoke_git_token(
                user_id="", name=req.name, external_id=holder
            )
        return source_control_pb2.RevokeGitTokenResponse()

    async def _handle_list_git_tokens(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.ListGitTokensRequest,
            source_control_pb2.ListGitTokensResponse,
            self._call_list_git_tokens,
        )

    def _call_list_git_tokens(
        self, req: source_control_pb2.ListGitTokensRequest
    ) -> source_control_pb2.ListGitTokensResponse:
        # The names of the caller's own tokens, never a token.
        del req
        names = self._adapter.list_git_tokens(user_id="")
        return source_control_pb2.ListGitTokensResponse(
            tokens=source_control_pb2.GitTokenNames(names=names)
        )

    async def _handle_mint_repo_token(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.MintRepoTokenRequest,
            source_control_pb2.MintRepoTokenResponse,
            self._call_mint_repo_token,
        )

    def _call_mint_repo_token(
        self, req: source_control_pb2.MintRepoTokenRequest
    ) -> source_control_pb2.MintRepoTokenResponse:
        token = self._adapter.mint_repo_token(
            repo_id=req.repo_id,
            permission=req.permission if req.HasField("permission") else "write",
            ttl_seconds=req.ttl_seconds if req.HasField("ttl_seconds") else 3600,
        )
        return source_control_pb2.MintRepoTokenResponse(
            repo_token=_repo_token_to_pb(token)
        )

    async def _handle_revoke_repo_token(self, request: Request) -> None:
        await self._handle(
            request,
            source_control_pb2.RevokeRepoTokenRequest,
            source_control_pb2.RevokeRepoTokenResponse,
            self._call_revoke_repo_token,
        )

    def _call_revoke_repo_token(
        self, req: source_control_pb2.RevokeRepoTokenRequest
    ) -> source_control_pb2.RevokeRepoTokenResponse:
        self._adapter.revoke_repo_token(repo_id=req.repo_id, token=req.token)
        return source_control_pb2.RevokeRepoTokenResponse()
