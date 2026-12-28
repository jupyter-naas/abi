from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from naas_abi.apps.nexus.apps.api.app.services.auth.service import UserNotFoundError
from naas_abi.apps.nexus.apps.api.app.services.chat.chat__schema import (
    ChatForbidden,
    ChatNotFound,
    InvalidChatInput,
    ProviderUnavailable,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import (
    ArchiveBusyError,
    ArchiveExpiredError,
    ArchiveJobNotFoundError,
    ArchiveNotReadyError,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import (
    AlreadyExistsError,
    ArchiveTooLargeError,
    ExtractTooLargeError,
    InvalidArchiveError,
    InvalidPathError,
    IsDirectoryError,
    NotFoundError,
    NotTextError,
    PreviewConversionError,
    PreviewUnavailableError,
    UnsupportedArchiveError,
    UnsupportedPreviewError,
    UploadTooLargeError,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
    GraphProtectedError,
    GraphServiceUnavailableError,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import LastOrgAdminError
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    OntologyChangedError,
    OntologyFileNotFoundError,
    OntologyParseError,
    OntologyPathNotFoundError,
    OntologyServiceUnavailableError,
    OntologyVersionNotFoundError,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.service import (
    OrganizationDomainAlreadyExistsError,
    OrganizationMemberAlreadyExistsError,
    OrganizationPermissionError,
    OrganizationSlugAlreadyExistsError,
)
from naas_abi.apps.nexus.apps.api.app.services.secrets.secrets__schema import (
    SecretAlreadyExistsError,
    SecretNotFoundError,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.service import (
    WorkspaceMemberAlreadyExistsError,
    WorkspacePermissionError,
    WorkspaceSlugAlreadyExistsError,
)
from naas_abi_core.services.iam.IAMPorts import GrantNotHeldError, IAMNotFoundError
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError as IAMDeniedError

DetailResolver = Callable[[Exception], str]


def _default_detail(exc: Exception) -> str:
    detail = str(exc)
    if detail:
        return detail
    return exc.__class__.__name__


EXCEPTION_TO_HTTP: dict[type[Exception], tuple[int, DetailResolver]] = {
    InvalidPathError: (400, _default_detail),
    AlreadyExistsError: (409, _default_detail),
    NotFoundError: (404, _default_detail),
    IsDirectoryError: (400, _default_detail),
    NotTextError: (400, _default_detail),
    UploadTooLargeError: (413, _default_detail),
    ArchiveTooLargeError: (413, _default_detail),
    # Prepared archives (#1786 S2): another person's is not found either.
    ArchiveJobNotFoundError: (404, _default_detail),
    ArchiveExpiredError: (410, _default_detail),
    ArchiveNotReadyError: (409, _default_detail),
    ArchiveBusyError: (429, _default_detail),
    ExtractTooLargeError: (413, _default_detail),
    InvalidArchiveError: (400, _default_detail),
    UnsupportedArchiveError: (400, _default_detail),
    UnsupportedPreviewError: (400, _default_detail),
    PreviewUnavailableError: (501, _default_detail),
    PreviewConversionError: (500, _default_detail),
    ChatNotFound: (404, _default_detail),
    ChatForbidden: (403, _default_detail),
    InvalidChatInput: (400, _default_detail),
    ProviderUnavailable: (503, _default_detail),
    OrganizationPermissionError: (403, lambda _exc: "You do not have access to this organization"),
    OrganizationSlugAlreadyExistsError: (400, lambda _exc: "Slug already exists"),
    OrganizationMemberAlreadyExistsError: (400, lambda _exc: "User is already a member"),
    OrganizationDomainAlreadyExistsError: (400, lambda _exc: "Domain already registered"),
    WorkspacePermissionError: (403, lambda _exc: "You do not have access to this workspace"),
    WorkspaceSlugAlreadyExistsError: (400, lambda _exc: "Slug already exists"),
    WorkspaceMemberAlreadyExistsError: (400, lambda _exc: "User is already a member"),
    GraphProtectedError: (400, _default_detail),
    GraphServiceUnavailableError: (500, _default_detail),
    OntologyPathNotFoundError: (404, _default_detail),
    OntologyServiceUnavailableError: (500, _default_detail),
    OntologyParseError: (500, lambda _: "Failed to parse ontology file"),
    OntologyFileNotFoundError: (404, lambda _: "Ontology file does not exist"),
    # Saved by someone else since the caller read it (#2200): reload, then save again.
    OntologyChangedError: (409, _default_detail),
    OntologyVersionNotFoundError: (404, _default_detail),
    # Grant only what you hold: the refusal names what the caller does not hold.
    GrantNotHeldError: (403, _default_detail),
    # The engine's IAM said no to what a request asked of it (a key's own limit
    # included): a refusal of the caller, not a failure of the server.
    IAMDeniedError: (403, lambda _exc: "This credential is not allowed to do that"),
    # What IAM does not show the caller (a policy they may not see or attach,
    # an invitation carrying it): as if it did not exist.
    IAMNotFoundError: (404, _default_detail),
    SecretAlreadyExistsError: (400, lambda _exc: "Secret with this key already exists"),
    SecretNotFoundError: (404, lambda _exc: "Secret not found"),
    UserNotFoundError: (404, lambda _exc: "User not found"),
    # The last Org Admin of an organization stays (#1585).
    LastOrgAdminError: (409, lambda _exc: "An organization keeps at least one admin"),
}


def _archive_too_large(exc: Exception) -> dict[str, Any]:
    assert isinstance(exc, ArchiveTooLargeError)
    return {
        "code": exc.code,
        "file_count": exc.file_count,
        "total_bytes": exc.total_bytes,
        "max_files": exc.max_files,
        "max_bytes": exc.max_bytes,
        "truncated": exc.truncated,
        # Past the limits of an archive prepared in the background too (S2): no
        # archive of it can be made; else the client may offer to prepare one.
        "prepared": exc.prepared,
    }


def _code(exc: Exception) -> dict[str, Any]:
    return {"code": getattr(exc, "code", None)}


def _archive_not_ready(exc: Exception) -> dict[str, Any]:
    assert isinstance(exc, ArchiveNotReadyError)
    return {"code": exc.code, "status": exc.status}


def _archive_busy(exc: Exception) -> dict[str, Any]:
    assert isinstance(exc, ArchiveBusyError)
    return {
        "code": exc.code,
        "scope": "user",
        "in_flight": exc.in_flight,
        "max_per_user": exc.max_per_user,
    }


# What a client reads beyond ``detail``: a stable ``code`` and the numbers the
# message is made of, for the errors whose answer it words itself.
EXCEPTION_BODY: dict[type[Exception], Callable[[Exception], dict[str, Any]]] = {
    ArchiveTooLargeError: _archive_too_large,
    ArchiveExpiredError: _code,
    ArchiveNotReadyError: _archive_not_ready,
    ArchiveBusyError: _archive_busy,
}


def _resolve_exception_mapping(exc: Exception) -> tuple[int, str] | None:
    for exception_type, (status_code, detail_resolver) in EXCEPTION_TO_HTTP.items():
        if isinstance(exc, exception_type):
            return status_code, detail_resolver(exc)
    return None


def http_status_of(exc: Exception) -> tuple[int, str] | None:
    """The status and detail a route would answer for ``exc``, None for an
    exception no handler maps: for a route that answers several items, each with
    its own outcome (``POST /api/files/stats``)."""
    return _resolve_exception_mapping(exc)


async def service_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    mapping = _resolve_exception_mapping(exc)
    if mapping is None:
        raise exc
    status_code, detail = mapping
    content: dict[str, Any] = {"detail": detail}
    for exception_type, body in EXCEPTION_BODY.items():
        if isinstance(exc, exception_type):
            content.update(body(exc))
            break
    return JSONResponse(status_code=status_code, content=content)


def register_service_exception_handlers(app: FastAPI) -> None:
    for exception_type in EXCEPTION_TO_HTTP:
        app.add_exception_handler(exception_type, service_exception_handler)
