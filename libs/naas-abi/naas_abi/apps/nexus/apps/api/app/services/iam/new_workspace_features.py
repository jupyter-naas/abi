"""The features a new workspace of an organization starts with (issue #1936).

The first that says it: the organization's own choice (Organization settings › Workspaces,
``organizations.new_workspace_features``), its entry in the configuration
(``organizations[].new_workspace_features``), the deployment's
(``feature_flags.new_workspace_features``). None says it: every feature, and every map of the
platform. The configuration is read, never copied: it holds until someone chooses in the
app, and a start never takes that choice back."""

from __future__ import annotations

import json


def parse(stored: str | None) -> list[str] | None:
    """The organization's own choice as stored (JSON); None for none or anything unreadable."""
    try:
        value = json.loads(stored) if stored else None
    except ValueError:
        return None
    return [str(key) for key in value] if isinstance(value, list) else None


def configured(slug: str | None) -> list[str] | None:
    """What the configuration says for the organization ``slug`` (None: no organization)."""
    from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings

    settings = live_settings()
    for organization in (getattr(settings, "organizations", None) or []) if slug else []:
        if organization.slug == slug and organization.new_workspace_features is not None:
            return list(organization.new_workspace_features)
    chosen = settings.feature_flags.new_workspace_features
    return None if chosen is None else list(chosen)


def starting_features(slug: str | None, own: list[str] | None) -> list[str] | None:
    """The features a new workspace of the organization ``slug`` starts with, ``own`` its own
    choice (``parse``); None: every one."""
    return configured(slug) if own is None else own
