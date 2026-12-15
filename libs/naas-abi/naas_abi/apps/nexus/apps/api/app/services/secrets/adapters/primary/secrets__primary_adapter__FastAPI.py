"""Secrets FastAPI primary adapter."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.services.audit import audited_change
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi.apps.nexus.apps.api.app.services.secrets.adapters.secondary.postgres import (
    SecretsSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.secrets.secrets__schema import (
    SECRET_KEY_MAX_LENGTH,
    SECRET_KEY_PATTERN,
    SECRET_VALUE_MAX_LENGTH,
    SecretAlreadyExistsError,
    SecretBulkImportInput,
    SecretCreateInput,
    SecretNotFoundError,
    SecretOutput,
    SecretUpdateInput,
    SecretValidationError,
)
from naas_abi.apps.nexus.apps.api.app.services.secrets.service import SecretsService
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

# Each change is a configuration change of the workspace's settings, recorded first
# (``audited_change``, #1868): its key and workspace, never its value.
AUDIT_PREFIX = "settings."
AUDIT_SERVICE = "secrets"

router = APIRouter(dependencies=[Depends(get_current_user_required)])


class SecretsFastAPIPrimaryAdapter:
    def __init__(self) -> None:
        self.router = router


def get_secrets_service(db: AsyncSession = Depends(get_db)) -> SecretsService:
    return SecretsService(adapter=SecretsSecondaryAdapterPostgres(db=db))


class SecretCreate(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    key: str = Field(
        ..., min_length=1, max_length=SECRET_KEY_MAX_LENGTH, pattern=SECRET_KEY_PATTERN
    )
    value: str = Field(..., min_length=1, max_length=SECRET_VALUE_MAX_LENGTH)
    description: str = Field(default="", max_length=1000)
    category: Literal["api_keys", "credentials", "tokens", "other"] = "other"


class SecretUpdate(BaseModel):
    value: str | None = Field(None, min_length=1, max_length=SECRET_VALUE_MAX_LENGTH)
    description: str | None = Field(None, max_length=1000)


class SecretResponse(BaseModel):
    id: str
    workspace_id: str
    key: str
    masked_value: str
    description: str
    category: str
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SecretBulkImport(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    env_content: str = Field(..., min_length=1, max_length=500_000)


def _to_secret_response(record: SecretOutput) -> SecretResponse:
    return SecretResponse(
        id=record.id,
        workspace_id=record.workspace_id,
        key=record.key,
        masked_value=record.masked_value,
        description=record.description,
        category=record.category,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


@router.get("/{workspace_id}", dependencies=[guard("ListSecrets", literal="-")])
async def list_secrets(
    workspace_id: str,
    service: SecretsService = Depends(get_secrets_service),
) -> list[SecretResponse]:
    if viewing():
        return []  # the workspace's secrets, names and values, are not shown in a view
    rows = await service.list_secrets(workspace_id=workspace_id)
    return [_to_secret_response(row) for row in rows]


@router.post("", dependencies=[declares("CreateSecret")])
async def create_secret(
    secret: SecretCreate,
    current_user: User = Depends(get_current_user_required),
    service: SecretsService = Depends(get_secrets_service),
) -> SecretResponse:
    await authz.require(
        "CreateSecret",
        user=current_user,
        workspace=secret.workspace_id,
        id="-",
        denied="Only admins and owners can manage secrets",
    )

    try:
        row = await audited_change(
            AUDIT_PREFIX,
            AUDIT_SERVICE,
            "create_secret",
            secret.key,
            lambda: service.create_secret(
                secret=SecretCreateInput(
                    workspace_id=secret.workspace_id,
                    key=secret.key,
                    value=secret.value,
                    description=secret.description,
                    category=secret.category,
                ),
                now=datetime.now(UTC).replace(tzinfo=None),
            ),
            user=current_user,
            detail=f"in {secret.workspace_id}",
        )
    except SecretAlreadyExistsError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Secret with key '{exc.key}' already exists",
        ) from exc
    return _to_secret_response(row)


async def _authorize_on_secret(
    service: SecretsService, current_user: User, action: str, secret_id: str
) -> str:
    """Authorize ``action`` on a stored secret, in the workspace that holds it; what
    the audit says of it (its key and workspace)."""
    row = await service.adapter.get_by_id(secret_id)
    if not row:
        raise HTTPException(status_code=404, detail="Secret not found")
    await authz.require(
        action,
        user=current_user,
        workspace=row.workspace_id,
        id=secret_id,
        denied="Only admins and owners can manage secrets",
    )
    return f"{row.key} in {row.workspace_id}"


@router.put("/{secret_id}", dependencies=[declares("UpdateSecret")])
async def update_secret(
    secret_id: str,
    update: SecretUpdate,
    current_user: User = Depends(get_current_user_required),
    service: SecretsService = Depends(get_secrets_service),
) -> SecretResponse:
    detail = await _authorize_on_secret(service, current_user, "UpdateSecret", secret_id)
    changed = [name for name in ("value", "description") if getattr(update, name) is not None]

    try:
        updated = await audited_change(
            AUDIT_PREFIX,
            AUDIT_SERVICE,
            "update_secret",
            secret_id,
            lambda: service.update_secret(
                secret_id=secret_id,
                update=SecretUpdateInput(
                    value=update.value,
                    description=update.description,
                ),
                now=datetime.now(UTC).replace(tzinfo=None),
            ),
            user=current_user,
            detail=f"{detail}: {', '.join(changed) or 'nothing'}",
        )
    except SecretNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Secret not found") from exc
    return _to_secret_response(updated)


@router.delete("/{secret_id}", dependencies=[declares("DeleteSecret")])
async def delete_secret(
    secret_id: str,
    current_user: User = Depends(get_current_user_required),
    service: SecretsService = Depends(get_secrets_service),
) -> dict:
    detail = await _authorize_on_secret(service, current_user, "DeleteSecret", secret_id)

    try:
        await audited_change(
            AUDIT_PREFIX,
            AUDIT_SERVICE,
            "delete_secret",
            secret_id,
            lambda: service.delete_secret(secret_id=secret_id),
            user=current_user,
            detail=detail,
        )
    except SecretNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Secret not found") from exc
    return {"status": "deleted"}


@router.post("/import", dependencies=[declares("ImportSecrets")])
async def bulk_import_secrets(
    data: SecretBulkImport,
    current_user: User = Depends(get_current_user_required),
    service: SecretsService = Depends(get_secrets_service),
) -> dict:
    await authz.require(
        "ImportSecrets",
        user=current_user,
        workspace=data.workspace_id,
        id="-",
        denied="Only admins and owners can manage secrets",
    )

    try:
        result = await audited_change(
            AUDIT_PREFIX,
            AUDIT_SERVICE,
            "import_secrets",
            data.workspace_id,
            lambda: service.bulk_import(
                data=SecretBulkImportInput(
                    workspace_id=data.workspace_id,
                    env_content=data.env_content,
                ),
                now=datetime.now(UTC).replace(tzinfo=None),
            ),
            user=current_user,
            detail=f"in {data.workspace_id}",
        )
    except SecretValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"imported": result.imported, "updated": result.updated, "skipped": result.skipped}
