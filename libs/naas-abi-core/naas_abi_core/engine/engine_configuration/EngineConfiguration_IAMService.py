"""``services.iam``: IAM's store, its authorizer, modules and tokens.

```yaml
services:
  iam:
    store:
      adapter: sqlite              # sqlite | postgres | memory
      path: storage/iam/iam.sqlite
      # dsn: "{{ secret.IAM_POSTGRES_DSN }}"
    authorizer: policy             # policy (default) | allow_all (explicit opt-out; warns at boot)
    modules:
      auto_approve: false          # true only in the abi dev overlay
    tokens:
      access_ttl_seconds: 600      # capped at 600
      key_rotation_days: 30        # signing key rotation
```

The signing keys' private halves and the engine's own service key live in
the secret service (its local adapters), under ``iam/``.

``authorizer: allow_all`` is never a default: it must be written down, and the
engine warns at every boot that runs with it.
"""

from __future__ import annotations

from typing import Literal, Self

from naas_abi_core.services.iam.IAMPorts import IAMSecrets, IAMStore
from naas_abi_core.services.iam.IAMService import IAMService
from pydantic import BaseModel, ConfigDict, Field, model_validator


class IAMStoreConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    adapter: Literal["sqlite", "postgres", "memory"] = "sqlite"
    # sqlite
    path: str = "storage/iam/iam.sqlite"
    timeout: float = Field(default=5.0, gt=0)
    # postgres: an existing database; the tables go in their own schema.
    dsn: str | None = None
    schema_name: str = Field(default="abi_iam", alias="schema")
    connect_timeout: int = Field(default=5, ge=1)
    statement_timeout: int = Field(default=30000, ge=1)
    pool_size: int = Field(default=5, ge=1, le=50)
    # Connections opened past ``pool_size`` under a burst. Unset: SQLAlchemy's 10
    # in one API process; with several API workers (``ABI_API_WORKERS``) each
    # takes ``PER_WORKER_MAX_OVERFLOW`` (#1797, ``pool_limits``).
    max_overflow: int | None = Field(default=None, ge=0, le=100)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.adapter == "postgres" and not self.dsn:
            raise ValueError("services.iam.store: the postgres adapter needs a dsn")
        return self

    def pool_limits(self, workers: int) -> tuple[int, int]:
        """The PostgreSQL pool's size and overflow in one process of ``workers``
        API workers: what is set explicitly, else per worker (#1797)."""
        from naas_abi_core.engine.api_workers import per_process_pool
        from naas_abi_core.engine.pool_budget import SQLALCHEMY_DEFAULT_OVERFLOW

        return per_process_pool(
            self.pool_size,
            SQLALCHEMY_DEFAULT_OVERFLOW
            if self.max_overflow is None
            else self.max_overflow,
            size_set="pool_size" in self.model_fields_set,
            overflow_set=self.max_overflow is not None,
            workers=workers,
        )

    def load(self) -> IAMStore:
        if self.adapter == "sqlite":
            from naas_abi_core.services.iam.adapters.secondary.IAMStoreSQLite import (
                IAMStoreSQLite,
            )

            return IAMStoreSQLite(self.path, timeout=self.timeout)
        if self.adapter == "postgres":
            import os

            from naas_abi_core.engine.api_workers import current_api_workers
            from naas_abi_core.services.iam.adapters.secondary.IAMStorePostgreSQL import (
                IAMStorePostgreSQL,
            )

            assert self.dsn is not None
            pool_size, max_overflow = self.pool_limits(current_api_workers(os.environ))
            return IAMStorePostgreSQL(
                self.dsn,
                self.schema_name,
                connect_timeout=self.connect_timeout,
                statement_timeout_ms=self.statement_timeout,
                pool_size=pool_size,
                max_overflow=max_overflow,
            )
        from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
            IAMStoreMemory,
        )

        return IAMStoreMemory()

    def local_storage(self) -> str | None:
        """Where IAM's data lives (single-serving-engine ADR)."""
        if self.adapter == "sqlite":
            return f"SQLite at {self.path}"
        if self.adapter == "memory":
            return "this process, not persisted"
        return None  # postgres


class IAMModulesConfiguration(BaseModel):
    """Module permission manifests."""

    model_config = ConfigDict(extra="forbid")

    # Approve module permission manifests without review: only the abi dev
    # overlay sets it. Fresh configs and the Docker templates keep false.
    auto_approve: bool = False


class IAMTokensConfiguration(BaseModel):
    """The engine's token issuer."""

    model_config = ConfigDict(extra="forbid")

    access_ttl_seconds: int = Field(default=600, ge=1, le=600)
    key_rotation_days: int = Field(default=30, ge=1)


class IAMServiceConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store: IAMStoreConfiguration = Field(default_factory=IAMStoreConfiguration)
    authorizer: Literal["policy", "allow_all"] = "policy"
    modules: IAMModulesConfiguration = Field(default_factory=IAMModulesConfiguration)
    tokens: IAMTokensConfiguration = Field(default_factory=IAMTokensConfiguration)
    # Effective policies are cached at most this long (60 seconds).
    cache_ttl_seconds: float = Field(default=60.0, gt=0, le=60)

    def load(self, secrets: IAMSecrets | None = None) -> IAMService:
        """The service, bootstrapped, with every kernel catalog registered: the
        engine's root of trust is in place before any service serves.

        ``secrets``: where the signing keys live (the secret service); without
        one they live in memory, and tokens die with the process."""
        from naas_abi_core.services.iam import IAMFactory
        from naas_abi_core.services.iam.kernel_catalogs import register_kernel_catalogs

        service = IAMFactory.build(
            self.store.load(),
            self.authorizer,
            cache_ttl_seconds=self.cache_ttl_seconds,
            secrets=secrets,
            access_ttl_seconds=self.tokens.access_ttl_seconds,
            key_rotation_days=self.tokens.key_rotation_days,
            auto_approve=self.modules.auto_approve,
        )
        register_kernel_catalogs(service)
        return service

    def local_storage(self) -> str | None:
        return self.store.local_storage()
