from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from datetime import datetime
from uuid import uuid4

from naas_abi.apps.nexus.apps.api.app.services.secrets.port import (
    SecretRecord,
    SecretsPersistencePort,
)
from naas_abi.apps.nexus.apps.api.app.services.secrets.secrets__schema import (
    SECRET_KEY_MAX_LENGTH,
    SECRET_KEY_PATTERN,
    SECRET_VALUE_MAX_LENGTH,
    SecretAlreadyExistsError,
    SecretBulkImportInput,
    SecretBulkImportResult,
    SecretCreateInput,
    SecretNotFoundError,
    SecretOutput,
    SecretUpdateInput,
    SecretValidationError,
)
from naas_abi.apps.nexus.apps.api.app.services.secrets_crypto import (
    decrypt_secret_value,
    encrypt_secret_value,
    reencrypt_secret_value,
    secret_binding,
    try_decrypt_secret_value,
)

# A value this long shows its last 4 characters, to tell secrets apart; a shorter
# one shows nothing, and no value ever shows its first characters (#904, B8).
_MASK_SHOWS_TAIL_FROM = 20


def mask_secret_value(value: str) -> str:
    if len(value) < _MASK_SHOWS_TAIL_FROM:
        return "****"
    return "****" + value[-4:]


def secret_problems(key: str, value: str, *, empty_value_allowed: bool = False) -> list[str]:
    """Why ``key`` and ``value`` cannot be a secret: nothing when they can. An import
    allows an empty value (the line is skipped, not refused)."""
    problems: list[str] = []
    shown = key if len(key) <= 40 else f"{key[:40]}..."
    if not key or len(key) > SECRET_KEY_MAX_LENGTH or not re.fullmatch(SECRET_KEY_PATTERN, key):
        problems.append(
            f"Invalid key {shown!r}: letters, digits, '_', '-', '.' and spaces, "
            f"{SECRET_KEY_MAX_LENGTH} characters at most"
        )
    if not value:
        if not empty_value_allowed:
            problems.append(f"{shown}: the value is empty")
    elif len(value) > SECRET_VALUE_MAX_LENGTH:
        problems.append(f"{shown}: the value is over {SECRET_VALUE_MAX_LENGTH} characters")
    return problems


def infer_secret_category(key: str) -> str:
    key_upper = key.upper()
    if "API_KEY" in key_upper or "APIKEY" in key_upper:
        return "api_keys"
    if "TOKEN" in key_upper or "JWT" in key_upper:
        return "tokens"
    if "PASSWORD" in key_upper or "SECRET" in key_upper or "CREDENTIAL" in key_upper:
        return "credentials"
    return "other"


class SecretsService:
    """Workspace secrets.

    Who may list or change them is IAM's, decided by the route (``ListSecrets``,
    ``CreateSecret``...) before this service is reached.
    """

    def __init__(self, adapter: SecretsPersistencePort):
        self.adapter = adapter

    # A secret's value is sealed to its workspace and row (#904, Bn7): ``bound_to``
    # is ``secret_binding(workspace_id, id)``. Unbound values of before still open.
    @staticmethod
    def encrypt(value: str, *, bound_to: str | None = None) -> str:
        return encrypt_secret_value(value, bound_to=bound_to)

    @staticmethod
    def decrypt(encrypted_value: str, *, bound_to: str | None = None) -> str:
        return decrypt_secret_value(encrypted_value, bound_to=bound_to)

    @staticmethod
    def try_decrypt(encrypted_value: str, *, bound_to: str | None = None) -> str | None:
        return try_decrypt_secret_value(encrypted_value, bound_to=bound_to)

    @staticmethod
    def _binding(record: SecretRecord) -> str:
        return secret_binding(record.workspace_id, record.id)

    def to_output(self, record: SecretRecord) -> SecretOutput:
        decrypted = self.try_decrypt(record.encrypted_value, bound_to=self._binding(record))
        masked = mask_secret_value(decrypted) if decrypted else "****"
        return SecretOutput(
            id=record.id,
            workspace_id=record.workspace_id,
            key=record.key,
            masked_value=masked,
            description=record.description or "",
            category=record.category,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )

    async def list_secrets(self, workspace_id: str) -> list[SecretOutput]:
        rows = await self.adapter.list_by_workspace(workspace_id=workspace_id)
        return [self.to_output(row) for row in rows]

    async def create_secret(
        self,
        secret: SecretCreateInput,
        now: datetime,
    ) -> SecretOutput:
        existing = await self.adapter.get_by_workspace_key(
            workspace_id=secret.workspace_id,
            key=secret.key,
        )
        if existing:
            raise SecretAlreadyExistsError(key=secret.key)

        secret_id = str(uuid4())
        row = await self.adapter.create(
            SecretRecord(
                id=secret_id,
                workspace_id=secret.workspace_id,
                key=secret.key,
                encrypted_value=self.encrypt(
                    secret.value, bound_to=secret_binding(secret.workspace_id, secret_id)
                ),
                description=secret.description,
                category=secret.category or infer_secret_category(secret.key),
                created_at=now,
                updated_at=now,
            )
        )
        await self.adapter.commit()
        return SecretOutput(
            id=row.id,
            workspace_id=row.workspace_id,
            key=row.key,
            masked_value=mask_secret_value(secret.value),
            description=row.description or "",
            category=row.category,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def update_secret(
        self,
        secret_id: str,
        update: SecretUpdateInput,
        now: datetime,
    ) -> SecretOutput:
        row = await self.adapter.get_by_id(secret_id=secret_id)
        if not row:
            raise SecretNotFoundError(secret_id=secret_id)

        row.updated_at = now
        if update.value is not None:
            row.encrypted_value = self.encrypt(update.value, bound_to=self._binding(row))
        if update.description is not None:
            row.description = update.description

        await self.adapter.save(row)
        await self.adapter.commit()
        return self.to_output(row)

    async def delete_secret(self, secret_id: str) -> None:
        row = await self.adapter.get_by_id(secret_id=secret_id)
        if row is None:
            raise SecretNotFoundError(secret_id=secret_id)

        deleted = await self.adapter.delete(secret_id=secret_id)
        if not deleted:
            raise SecretNotFoundError(secret_id=secret_id)
        await self.adapter.commit()

    async def bulk_import(
        self,
        data: SecretBulkImportInput,
        now: datetime,
    ) -> SecretBulkImportResult:
        imported = 0
        updated = 0

        # Checked as a secret created alone is, every line before any is written
        # (#904, Bn3).
        entries: list[tuple[str, str]] = []
        problems: list[str] = []
        skipped: list[str] = []
        for line in data.env_content.split("\n"):
            trimmed = line.strip()
            if not trimmed or trimmed.startswith("#"):
                continue

            eq_idx = trimmed.find("=")
            if eq_idx == -1:
                continue

            key = trimmed[:eq_idx].strip()
            value = trimmed[eq_idx + 1 :].strip()

            if (value.startswith('"') and value.endswith('"')) or (
                value.startswith("'") and value.endswith("'")
            ):
                value = value[1:-1]

            if not key:
                continue
            problems += secret_problems(key, value, empty_value_allowed=True)
            if value:
                entries.append((key, value))
            else:
                skipped.append(key)
        if problems:
            raise SecretValidationError(problems)

        for key, value in entries:
            existing = await self.adapter.get_by_workspace_key(data.workspace_id, key)
            if existing:
                existing.encrypted_value = self.encrypt(value, bound_to=self._binding(existing))
                existing.updated_at = now
                await self.adapter.save(existing)
                updated += 1
                continue

            secret_id = str(uuid4())
            await self.adapter.create(
                SecretRecord(
                    id=secret_id,
                    workspace_id=data.workspace_id,
                    key=key,
                    encrypted_value=self.encrypt(
                        value, bound_to=secret_binding(data.workspace_id, secret_id)
                    ),
                    description="",
                    category=infer_secret_category(key),
                    created_at=now,
                    updated_at=now,
                )
            )
            imported += 1

        await self.adapter.commit()
        return SecretBulkImportResult(imported=imported, updated=updated, skipped=skipped)

    async def resolve_runtime_secret(self, workspace_id: str, key: str) -> str | None:
        """The plaintext of a workspace secret, for Nexus's own runtime.

        Not a user path: no route returns this value, and no caller is named.
        Users only ever see masked values (``list_secrets``).
        """
        row = await self.adapter.get_by_workspace_key(workspace_id=workspace_id, key=key)
        if not row:
            return None
        return self.try_decrypt(row.encrypted_value, bound_to=self._binding(row))

    async def reencrypt_from_keys(
        self,
        old_secret_keys: Iterable[str],
        reencrypt: Callable[..., str | None] = reencrypt_secret_value,
    ) -> int:
        """Move every secret still encrypted under an old key to the current key.

        System maintenance run at startup, not a user action: no request context.
        Returns the number of rows rewritten.
        """
        old_keys = list(old_secret_keys)
        rewritten = 0
        for record in await self.adapter.list_all():
            rotated = reencrypt(record.encrypted_value, old_keys, bound_to=self._binding(record))
            if rotated is None:
                continue
            record.encrypted_value = rotated
            await self.adapter.save(record)
            rewritten += 1
        if rewritten:
            await self.adapter.commit()
        return rewritten
