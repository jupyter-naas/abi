"""``services.iam``: IAM's store, its authorizer, modules and tokens.

```yaml
services:
  iam:
    store:
      adapter: sqlite              # sqlite | postgres | memory
      path: storage/iam/iam.sqlite
      # dsn: "{{ secret.IAM_POSTGRES_DSN }}"
      # pool_size: 5               # postgres; ABI_IAM_POOL_SIZE wins (#1797)
      # max_overflow: 10           # postgres; ABI_IAM_MAX_OVERFLOW wins (#1797)
    authorizer: policy             # policy (default) | allow_all (explicit opt-out; warns at boot)
    modules:
      auto_approve: false          # true only in the abi dev overlay
    tokens:
      access_ttl_seconds: 600      # capped at 600
      key_rotation_days: 30        # signing key rotation
    action_log:                    # what enforcement records in the event log (#1865)
      enabled: true
      levels: [write, admin]       # allowed actions recorded once they ran
      denials: true                # every refusal, reads included
      read_sample_rate: 0.0        # share of allowed list/read actions recorded too
      skip_service_accounts: [engine]  # their allowed actions are not recorded
      max_batch: 200               # events per batch sent to the event log
      interval_seconds: 2.0        # else a batch at least this often
      max_queue: 10000             # past it, the oldest record is dropped
```

The signing keys' private halves and the engine's own service key live in
the secret service (its local adapters), under ``iam/``.

``authorizer: allow_all`` is never a default: it must be written down, and the
engine warns at every boot that runs with it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, Self

from naas_abi_core.services.iam.action_log import ActionLogPolicy
from naas_abi_core.services.iam.IAMPorts import IAMSecrets, IAMStore
from naas_abi_core.services.iam.IAMService import IAMService
from pydantic import BaseModel, ConfigDict, Field, model_validator

# The IAM store's pool from the environment, winning over ``pool_size`` /
# ``max_overflow`` (#1797): what a Compose override sets per service, without a
# configuration file of its own. Empty: not set.
POOL_SIZE_ENV = "ABI_IAM_POOL_SIZE"
MAX_OVERFLOW_ENV = "ABI_IAM_MAX_OVERFLOW"


def _pool_setting(
    environ: Mapping[str, str], name: str, low: int, high: int
) -> int | None:
    """``name`` from ``environ`` as an int in [low, high]; None when unset or empty.
    Anything else is refused: a pool must not silently fall back to a default."""
    value = environ.get(name, "").strip()
    if not value:
        return None
    try:
        number = int(value)
    except ValueError:
        number = low - 1
    if not low <= number <= high:
        raise ValueError(
            f"{name} must be an integer from {low} to {high}, got {value!r}"
        )
    return number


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

    def pool_limits(
        self, workers: int, environ: Mapping[str, str] | None = None
    ) -> tuple[int, int]:
        """The PostgreSQL pool's size and overflow in one process of ``workers``
        API workers: what is set explicitly, else per worker (#1797).

        With ``environ`` (the process's own), ``ABI_IAM_POOL_SIZE`` and
        ``ABI_IAM_MAX_OVERFLOW`` win over the configuration and count as set."""
        from naas_abi_core.engine.api_workers import per_process_pool
        from naas_abi_core.engine.pool_budget import SQLALCHEMY_DEFAULT_OVERFLOW

        size: int | None = None
        overflow = self.max_overflow
        if environ is not None:
            size = _pool_setting(environ, POOL_SIZE_ENV, 1, 50)
            from_env = _pool_setting(environ, MAX_OVERFLOW_ENV, 0, 100)
            if from_env is not None:
                overflow = from_env
        return per_process_pool(
            self.pool_size if size is None else size,
            SQLALCHEMY_DEFAULT_OVERFLOW if overflow is None else overflow,
            size_set=size is not None or "pool_size" in self.model_fields_set,
            overflow_set=overflow is not None,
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
            pool_size, max_overflow = self.pool_limits(
                current_api_workers(os.environ), os.environ
            )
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


ActionLevel = Literal["list", "read", "write", "admin"]
DEFAULT_LEVELS: tuple[ActionLevel, ...] = ("write", "admin")


class IAMActionLogConfiguration(BaseModel):
    """IAM's action log (``services/iam/action_log.py``, ADR
    ``20261209_activity_permissions_bridge``): ``abi:ActionPerformed`` for the
    allowed actions of ``levels`` once they ran, ``abi:ActionDenied`` for every
    refusal, sent to the event log in batches."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    levels: list[ActionLevel] = Field(default_factory=lambda: list(DEFAULT_LEVELS))
    denials: bool = True
    read_sample_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    skip_service_accounts: list[str] = Field(default_factory=lambda: ["engine"])
    max_batch: int = Field(default=200, ge=1, le=10_000)
    interval_seconds: float = Field(default=2.0, gt=0, le=60)
    max_queue: int = Field(default=10_000, ge=1)

    def policy(self) -> ActionLogPolicy:
        return ActionLogPolicy(
            enabled=self.enabled,
            levels=frozenset(self.levels),
            denials=self.denials,
            read_sample_rate=self.read_sample_rate,
            skip_service_accounts=frozenset(self.skip_service_accounts),
            max_batch=self.max_batch,
            interval_seconds=self.interval_seconds,
            max_queue=self.max_queue,
        )


class IAMServiceConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store: IAMStoreConfiguration = Field(default_factory=IAMStoreConfiguration)
    authorizer: Literal["policy", "allow_all"] = "policy"
    modules: IAMModulesConfiguration = Field(default_factory=IAMModulesConfiguration)
    tokens: IAMTokensConfiguration = Field(default_factory=IAMTokensConfiguration)
    # Effective policies are cached at most this long (60 seconds).
    cache_ttl_seconds: float = Field(default=60.0, gt=0, le=60)
    action_log: IAMActionLogConfiguration = Field(
        default_factory=IAMActionLogConfiguration
    )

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
