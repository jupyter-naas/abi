"""Files settings shared by mounted (``nexus_config.files``) and standalone Nexus
(``Settings.files``, or the ``FILES`` environment variable as JSON)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class FilesArchiveConfig(BaseModel):
    """A folder downloaded as a zip while the client waits (#1786).

    Past ``max_files`` or ``max_bytes`` the API answers 413 before any byte
    (``archive_too_large``). ``max_per_user`` and ``max_concurrent`` bound the
    archives being built at once, for one person and for the whole API
    process: past them the API answers 429 (``archive_busy``).
    """

    model_config = ConfigDict(extra="forbid")

    max_files: int = Field(default=2_000, ge=1)
    max_bytes: int = Field(default=500 * 1024 * 1024, ge=1)
    max_concurrent: int = Field(default=4, ge=1)
    max_per_user: int = Field(default=1, ge=1)


class FilesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    archive: FilesArchiveConfig = Field(default_factory=FilesArchiveConfig)
