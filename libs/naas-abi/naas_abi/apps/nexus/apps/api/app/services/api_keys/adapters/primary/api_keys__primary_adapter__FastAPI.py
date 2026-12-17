"""``/api/iam/api-keys`` and ``/api/iam/token``.

Key management is session-only: the route prefix ``/api/iam/`` takes no API key
(``credentials.accepted_kinds``), so a key can neither make another key nor
widen itself. ``POST /api/iam/token`` is the OAuth2 token endpoint of scripts:
``grant_type=client_credentials`` with the personal key as ``client_secret``,
form-encoded or JSON; it takes no credential but the key.

It is also where a registered relying app (a client portal, #2046) buys a token
of the person signed in to it: ``grant_type=urn:ietf:params:oauth:grant-type:
token-exchange``, the person's ID token from the app's identity provider as
``subject_token`` (``subject_token_type=urn:ietf:params:oauth:token-type:id_token``)
and the app's service key (``abi_sk_``) as ``client_secret`` (or HTTP Basic, with
the app's id as ``client_id``). See ``services/relying_apps``. A personal key's failed
exchanges, and a relying app's unauthenticated ones (``invalid_client``,
``invalid_request``), count against the caller's address; a relying app's refused
grants (``invalid_grant``) count per person, else per app (``_relying_app_token``).
"""

from __future__ import annotations

import base64
import binascii
import time
from datetime import datetime
from typing import Any, Literal
from urllib.parse import unquote_plus

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.services.api_keys.service import (
    MAX_DAYS,
    ApiKey,
    ApiKeyService,
    ApiKeysUnavailable,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.rate_limit import (
    ensure_under_limit,
    get_rate_limit_identifier,
    record_attempt,
)
from naas_abi.apps.nexus.apps.api.app.services.relying_apps.port import GrantAttempts
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing
from naas_abi_core import logger
from naas_abi_core.services.iam.IAMPorts import (
    IAMConflictError,
    IAMNotFoundError,
    KeyRefusedError,
    PermissionDeniedError,
)
from pydantic import BaseModel, Field

router = APIRouter()
GRANT_TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"
ISSUED_ACCESS_TOKEN = "urn:ietf:params:oauth:token-type:access_token"
_service = ApiKeyService()
# The rate limit's name for failed exchanges at the token endpoint.
TOKEN_ENDPOINT = "iam_token"
# A relying app's refused grants, per person (else per app), once the app is authenticated.
GRANT_ENDPOINT = "iam_token_grant"
# The per-app limit (person unknown) is this many times the per-address one.
APP_GRANTS_FACTOR = 10


def get_api_key_service() -> ApiKeyService:
    return _service


class ApiKeyResponse(BaseModel):
    id: str
    name: str
    prefix: str
    created_at: datetime | None
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    status: Literal["active", "revoked", "expired"]
    access: Literal["full", "read", "custom"]
    scope: list[dict[str, Any]] | None = None

    @classmethod
    def of(cls, key: ApiKey) -> ApiKeyResponse:
        return cls(
            id=key.id,
            name=key.name,
            prefix=key.prefix,
            created_at=key.created_at,
            expires_at=key.expires_at,
            last_used_at=key.last_used_at,
            revoked_at=key.revoked_at,
            status=key.status,
            access=key.access,
            scope=list(key.scope) if key.scope is not None else None,
        )


class ApiKeyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    expires_in_days: int = Field(default=MAX_DAYS, ge=1, le=MAX_DAYS)
    access: Literal["full", "read", "custom"] = "full"
    scope: list[dict[str, Any]] | None = Field(
        default=None,
        description="Allow statements, for access=custom: the actions and resources "
        "the key is limited to (the token's abi_scope).",
    )


class ApiKeyCreated(BaseModel):
    key: ApiKeyResponse
    secret: str = Field(description="The key itself. Shown this once: it is not stored.")


def _unavailable(exc: ApiKeysUnavailable) -> HTTPException:
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))


# Personal keys are the user's own (``builtin.self``: iam:key/<user>/*): the engine's IAM
# decides in the service, as the user, and the key's own narrowing never widens.
@router.get(
    "/api-keys",
    response_model=list[ApiKeyResponse],
    dependencies=[declares("iam:ListKeys")],
)
async def list_api_keys(
    current_user: User = Depends(get_current_user_required),
    service: ApiKeyService = Depends(get_api_key_service),
) -> list[ApiKeyResponse]:
    if viewing():
        return []  # the person's personal keys are private to them
    try:
        keys = await run_in_threadpool(service.list_keys, current_user.id)
    except ApiKeysUnavailable as exc:
        raise _unavailable(exc) from exc
    return [ApiKeyResponse.of(k) for k in keys]


@router.post(
    "/api-keys",
    response_model=ApiKeyCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[declares("iam:CreateKey")],
)
async def create_api_key(
    body: ApiKeyCreate,
    current_user: User = Depends(get_current_user_required),
    service: ApiKeyService = Depends(get_api_key_service),
) -> ApiKeyCreated:
    try:
        created = await run_in_threadpool(
            lambda: service.create_key(
                current_user.id,
                name=body.name,
                expires_in_days=body.expires_in_days,
                access=body.access,
                scope=body.scope,
            )
        )
    except ApiKeysUnavailable as exc:
        raise _unavailable(exc) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except IAMConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PermissionDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return ApiKeyCreated(key=ApiKeyResponse.of(created.key), secret=created.secret)


@router.delete(
    "/api-keys/{key_id}",
    response_model=ApiKeyResponse,
    dependencies=[declares("iam:RevokeKey")],
)
async def revoke_api_key(
    key_id: str,
    current_user: User = Depends(get_current_user_required),
    service: ApiKeyService = Depends(get_api_key_service),
) -> ApiKeyResponse:
    try:
        revoked = await run_in_threadpool(service.revoke_key, current_user.id, key_id)
    except ApiKeysUnavailable as exc:
        raise _unavailable(exc) from exc
    except (IAMNotFoundError, PermissionDeniedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="API key not found"
        ) from exc
    return ApiKeyResponse.of(revoked)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    # RFC 8693: what a token exchange issued (a relying app's grant only).
    issued_token_type: str | None = None


async def _token_request(request: Request) -> dict[str, str]:
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    try:
        if content_type == "application/json":
            data = await request.json()
        else:
            data = dict(await request.form())
    except Exception as exc:  # noqa: BLE001 - a malformed body is a bad request
        raise HTTPException(status_code=400, detail="invalid_request") from exc
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="invalid_request")
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}


@router.post("/token", response_model=TokenResponse, response_model_exclude_none=True)
async def token(
    request: Request,
    service: ApiKeyService = Depends(get_api_key_service),
) -> TokenResponse:
    """The OAuth2 token endpoint for scripts: a personal API key
    (``client_secret``) for a short-lived access token (``grant_type=
    client_credentials``). Every refusal says the same thing. A relying app's
    token exchange is ``_relying_app_token``."""
    fields = await _token_request(request)
    if fields.get("grant_type") == GRANT_TOKEN_EXCHANGE:
        return await _relying_app_token(request, fields)
    if fields.get("grant_type") != "client_credentials":
        raise HTTPException(status_code=400, detail="unsupported_grant_type")
    secret = fields.get("client_secret", "")
    if not secret:
        raise HTTPException(status_code=400, detail="invalid_request")
    # Failed exchanges count against the caller's address, as sign-in does.
    caller = get_rate_limit_identifier(request)
    await ensure_under_limit(caller, TOKEN_ENDPOINT, settings.rate_limit_ip_attempts)
    try:
        issued = await run_in_threadpool(service.exchange, secret)
    except ApiKeysUnavailable as exc:
        raise _unavailable(exc) from exc
    except (KeyRefusedError, PermissionDeniedError):
        await record_attempt(caller, TOKEN_ENDPOINT)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid_client",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    except Exception:  # noqa: BLE001 - never echo what a key exchange failed on
        logger.exception("API key exchange failed")
        raise HTTPException(status_code=500, detail="server_error") from None
    return TokenResponse(
        access_token=issued.token, expires_in=max(1, int(issued.expires_at - time.time()))
    )


def _client_credentials(request: Request, fields: dict[str, str]) -> tuple[str | None, str]:
    """``(client_id, client_secret)``: HTTP Basic (RFC 6749 §2.3.1, each part
    form-encoded), else the body's fields. Both at once is a bad request."""
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic":
        return fields.get("client_id") or None, fields.get("client_secret", "")
    if fields.get("client_secret"):
        raise HTTPException(status_code=400, detail="invalid_request")
    try:
        decoded = base64.b64decode(value.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid_request") from None
    client_id, separator, secret = decoded.partition(":")
    if not separator:
        raise HTTPException(status_code=400, detail="invalid_request")
    return unquote_plus(client_id) or None, unquote_plus(secret)


class _GrantAttempts(GrantAttempts):
    """The refused grants of an authenticated relying app, in the rate limit's
    table: per person (``rate_limit_attempts``), else per app (ten times the
    per-address limit)."""

    async def ensure(self, key: str, *, person: bool) -> None:
        from naas_abi.apps.nexus.apps.api.app.services.relying_apps.port import (
            TooManyGrants,
        )

        limit = (
            settings.rate_limit_attempts
            if person
            else settings.rate_limit_ip_attempts * APP_GRANTS_FACTOR
        )
        try:
            await ensure_under_limit(key, GRANT_ENDPOINT, limit)
        except HTTPException as exc:
            if exc.status_code != status.HTTP_429_TOO_MANY_REQUESTS:
                raise
            raise TooManyGrants(
                f"too many refused grants ({'person' if person else 'app'})",
                retry_after=settings.rate_limit_window_seconds,
            ) from None

    async def record(self, key: str) -> None:
        await record_attempt(key, GRANT_ENDPOINT)


async def _relying_app_token(request: Request, fields: dict[str, str]) -> TokenResponse:
    """A registered relying app's token of the person whose ID token it presents
    (RFC 8693, ``services/relying_apps``). ``invalid_client`` (401) for the app and
    ``invalid_request`` (400), counted against the caller's address; ``invalid_grant``
    (400) for the person, whatever the cause, counted per person once the app is
    authenticated (else per app), so that one person's refusals never lock the
    portal's other people out (all its exchanges come from one address)."""
    from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
    from naas_abi.apps.nexus.apps.api.app.services.relying_apps import runtime as relying
    from naas_abi.apps.nexus.apps.api.app.services.relying_apps.port import (
        InvalidClient,
        InvalidGrant,
        RelyingAppsUnavailable,
        TooManyGrants,
    )

    if credentials.IAM() is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Relying apps need the engine's IAM",
        )
    caller = get_rate_limit_identifier(request)
    await ensure_under_limit(caller, TOKEN_ENDPOINT, settings.rate_limit_ip_attempts)

    async def bad_request() -> HTTPException:
        await record_attempt(caller, TOKEN_ENDPOINT)
        return HTTPException(status_code=400, detail="invalid_request")

    client_id, secret = _client_credentials(request, fields)
    subject_token = fields.get("subject_token", "")
    subject_token_type = fields.get("subject_token_type", "")
    if not secret or not subject_token or not subject_token_type:
        raise await bad_request()
    if fields.get("requested_token_type", ISSUED_ACCESS_TOKEN) != ISSUED_ACCESS_TOKEN:
        raise await bad_request()
    grants = _GrantAttempts()
    try:
        exchanged = await relying.service().exchange(
            client_id=client_id,
            client_secret=secret,
            subject_token=subject_token,
            subject_token_type=subject_token_type,
            grants=grants,
        )
    except ValueError:
        raise await bad_request() from None
    except TooManyGrants as exc:
        logger.info(f"Relying app token refused (rate limit): {exc}")
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts. Please try again later.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from None
    except RelyingAppsUnavailable as exc:
        logger.warning(f"A relying app's token could not be made: {exc}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="temporarily_unavailable",
            headers={"Retry-After": "30"},
        ) from None
    except InvalidClient as exc:
        await record_attempt(caller, TOKEN_ENDPOINT)
        logger.info(f"Relying app token refused (client): {exc}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid_client",
            headers={"WWW-Authenticate": "Basic"},
        ) from None
    except InvalidGrant as exc:
        # Counted per person (or per app) by the service, never per address.
        logger.info(f"Relying app token refused (grant): {exc}")
        raise HTTPException(status_code=400, detail="invalid_grant") from None
    except Exception:  # noqa: BLE001 - never echo what an exchange failed on
        logger.exception("Relying app token exchange failed")
        raise HTTPException(status_code=500, detail="server_error") from None
    issued = exchanged.token
    return TokenResponse(
        access_token=issued.token,
        expires_in=max(1, int(issued.expires_at - time.time())),
        issued_token_type=ISSUED_ACCESS_TOKEN,
    )
