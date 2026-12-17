from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

SecretCategory = Literal["api_keys", "credentials", "tokens", "other"]

# What a secret's key and value may be, however it is written (one at a time or
# imported from a .env file): the routes' fields and the service check the same.
SECRET_KEY_PATTERN = r"^[\w\-. ]+$"
SECRET_KEY_MAX_LENGTH = 200
SECRET_VALUE_MAX_LENGTH = 50_000


@dataclass(frozen=True)
class SecretCreateInput:
    workspace_id: str
    key: str
    value: str
    description: str = ""
    category: SecretCategory = "other"


@dataclass(frozen=True)
class SecretUpdateInput:
    value: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class SecretBulkImportInput:
    workspace_id: str
    env_content: str


@dataclass(frozen=True)
class SecretOutput:
    id: str
    workspace_id: str
    key: str
    masked_value: str
    description: str
    category: str
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class SecretBulkImportResult:
    imported: int
    updated: int
    # Keys whose value was empty: not imported.
    skipped: list[str] = field(default_factory=list)


@dataclass
class SecretAlreadyExistsError(ValueError):
    key: str


@dataclass
class SecretNotFoundError(ValueError):
    secret_id: str


@dataclass
class SecretValidationError(ValueError):
    """Keys or values no secret may have, each named in ``problems``."""

    problems: list[str]

    def __str__(self) -> str:
        return "; ".join(self.problems)
