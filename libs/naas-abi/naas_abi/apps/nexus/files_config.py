"""Files settings shared by mounted (``nexus_config.files``) and standalone Nexus
(``Settings.files``, or the ``FILES`` environment variable as JSON)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class FilesArchiveBackgroundConfig(BaseModel):
    """A folder archive prepared in the background (#1786 S2): built into object
    storage by a worker, downloaded once it is ready.

    Past ``max_files`` or ``max_bytes`` the API answers 413 (``archive_too_large``)
    when the archive is asked for. ``max_per_user`` bounds the archives a person has
    waiting or being built (past it, 429 ``archive_busy``); ``max_concurrent`` the
    archives the worker of an API process builds at once (the others wait in the
    queue). A finished archive is kept ``retention_hours``, then purged.
    """

    model_config = ConfigDict(extra="forbid")

    max_files: int = Field(default=50_000, ge=1)
    max_bytes: int = Field(default=20 * 1024**3, ge=1)
    max_per_user: int = Field(default=2, ge=1)
    max_concurrent: int = Field(default=2, ge=1)
    retention_hours: int = Field(default=24, ge=1)


class FilesArchiveConfig(BaseModel):
    """A folder downloaded as a zip while the client waits (#1786).

    Past ``max_files`` or ``max_bytes`` the API answers 413 before any byte
    (``archive_too_large``). ``max_per_user`` and ``max_concurrent`` bound the
    archives being built at once, for one person and for the whole API
    process: past them the API answers 429 (``archive_busy``). ``background``:
    the larger archives prepared in the background (S2).
    """

    model_config = ConfigDict(extra="forbid")

    max_files: int = Field(default=2_000, ge=1)
    max_bytes: int = Field(default=500 * 1024 * 1024, ge=1)
    max_concurrent: int = Field(default=4, ge=1)
    max_per_user: int = Field(default=1, ge=1)
    background: FilesArchiveBackgroundConfig = Field(
        default_factory=FilesArchiveBackgroundConfig
    )


class FilesStatsConfig(BaseModel):
    """A folder's size and file count, computed on demand and cached (#1786 S3).

    One recursive listing counts at most ``max_objects`` files: past it the answer
    is ``truncated`` ("more than 10,000 files"). An answer is kept ``ttl_seconds``
    in the key-value store, unless a write under the folder drops it first. An API
    process computes at most ``max_concurrent`` folders at once; the others wait.
    """

    model_config = ConfigDict(extra="forbid")

    max_objects: int = Field(default=10_000, ge=1)
    ttl_seconds: int = Field(default=300, ge=1)
    max_concurrent: int = Field(default=4, ge=1)


class FilesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    archive: FilesArchiveConfig = Field(default_factory=FilesArchiveConfig)
    stats: FilesStatsConfig = Field(default_factory=FilesStatsConfig)
