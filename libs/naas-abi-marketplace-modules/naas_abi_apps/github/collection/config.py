"""Configuration of the daily collection (``GitHubConfiguration.collection``).

```yaml
collection:
  repositories: [jupyter-naas/abi]       # "owner/repo"
  projects:                              # organization project boards (ProjectV2)
    - {owner: jupyter-naas, number: 10}
  cron: "0 5 * * *"                      # UTC, 5 or 6 fields or an @-macro
  enabled: true                          # default: true when something is listed
```
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

# A GitHub owner or repository name: it goes into object keys and request paths.
_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")

DEFAULT_COLLECTION_CRON = "0 5 * * *"


def _name(value: str, setting: str) -> str:
    if not _NAME.fullmatch(value) or value in (".", ".."):
        raise ValueError(f"{setting}: {value!r} is not a GitHub name")
    return value


def repository_name(value: Any) -> str:
    """``value`` stripped when it is ``owner/repo``, else a ``ValueError``."""
    text = str(value or "").strip()
    owner, _, name = text.partition("/")
    if not owner or not name:
        raise ValueError(f"collection.repositories: {text!r} is not 'owner/repo'")
    _name(owner, "collection.repositories")
    _name(name, "collection.repositories")
    return f"{owner}/{name}"


def validate_cron(value: str) -> str:
    """``value`` stripped when it is cron-shaped (5 or 6 fields, or an
    @-macro), else a ``ValueError`` naming the setting."""
    cron = str(value or "").strip()
    if not cron or not (cron.startswith("@") or len(cron.split()) in (5, 6)):
        raise ValueError(
            "collection.cron must be a 5- or 6-field cron expression or an "
            f"@-macro (e.g. '0 5 * * *', '@daily'), got {value!r}"
        )
    return cron


class GitHubProjectConfiguration(BaseModel):
    """One organization project board (ProjectV2) whose items are collected."""

    owner: str = Field(description="The organization login, e.g. 'jupyter-naas'.")
    number: int = Field(ge=1, description="The project number, as in its URL.")

    @field_validator("owner", mode="before")
    @classmethod
    def _check_owner(cls, value: Any) -> str:
        return _name(str(value or "").strip(), "collection.projects.owner")

    @property
    def scope(self) -> str:
        """``owner#number``: the project's key in the dataset."""
        return f"{self.owner}#{self.number}"


class GitHubCollectionConfiguration(BaseModel):
    """What the ``collect_github`` job collects, and when.

    Each run collects the issues and pull requests of every repository updated
    since the previous run (the whole history on the first run, or with
    ``{"backfill": true}``), and every item of every project board.
    """

    repositories: list[str] = Field(
        default_factory=list,
        description="Repositories to collect, as 'owner/repo'.",
    )
    projects: list[GitHubProjectConfiguration] = Field(
        default_factory=list,
        description="Organization project boards (ProjectV2) to collect.",
    )
    cron: str = Field(
        default=DEFAULT_COLLECTION_CRON,
        description=(
            "When the job runs, in UTC: a 5- or 6-field cron expression or an "
            "@-macro. Default: every day at 05:00."
        ),
    )
    enabled: bool | None = Field(
        default=None,
        description=(
            "Whether the job is scheduled. Default: when a repository or a "
            "project is listed. A manual run is always possible."
        ),
    )

    @field_validator("repositories", mode="before")
    @classmethod
    def _check_repositories(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [part for part in value.split(",") if part.strip()]
        names = [repository_name(item) for item in value]
        lowered = [name.lower() for name in names]
        duplicates = sorted({name for name in lowered if lowered.count(name) > 1})
        if duplicates:
            raise ValueError(f"collection.repositories: duplicates {duplicates}")
        return names

    @field_validator("cron", mode="before")
    @classmethod
    def _check_cron(cls, value: Any) -> str:
        return validate_cron(value)

    @model_validator(mode="after")
    def _unique_projects(self) -> GitHubCollectionConfiguration:
        scopes = [project.scope.lower() for project in self.projects]
        duplicates = sorted({scope for scope in scopes if scopes.count(scope) > 1})
        if duplicates:
            raise ValueError(f"collection.projects: duplicates {duplicates}")
        return self

    @property
    def configured(self) -> bool:
        """Whether there is anything to collect."""
        return bool(self.repositories or self.projects)

    @property
    def scheduled(self) -> bool:
        """Whether the job gets its schedule (``enabled``, by default
        ``configured``)."""
        return self.configured if self.enabled is None else self.enabled


def collection_configuration(value: Any) -> GitHubCollectionConfiguration:
    """``value`` as a ``GitHubCollectionConfiguration``: the model itself, a
    mapping (a YAML file), a JSON string (a ``GITHUB_COLLECTION`` variable,
    which ``common.runtime`` leaves as text) or None."""
    if isinstance(value, GitHubCollectionConfiguration):
        return value
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else None
        except json.JSONDecodeError as exc:
            raise ValueError(f"collection must be JSON: {exc}") from None
    return GitHubCollectionConfiguration.model_validate(value or {})
