"""A workspace's deck theme: ``theme.json`` from its organization's branding (#2203).

The theme is derived on every read (``naas_abi.apps.nexus.slides.theme``), never stored:
a branding save changes the next read. Read it with ``workspace_theme`` (server side:
the render check, the agent's write path, the exports) or ``GET
/api/slides/theme?workspace_id=`` (the editor).

What the workspace overrides (Workspace Settings > General) is the branding from
before deck themes: its primary and accent colours, its font family and its logo. A
workspace primary equal to the platform's default green counts as none: every
workspace row has one, set or not. The deck fields (ink, background, accents 1-6,
heading and body fonts, light and dark logos) are the organization's alone, and win
over what a workspace's colours would derive. Its background colour is the workspace
shell's, not a brand colour: it is not read.

The theme's ``id`` is the organization's id, or ``<organization>.<workspace>`` when
the workspace's overrides change the theme: measured capacities are kept per id.
"""

from __future__ import annotations

import re

from naas_abi.apps.nexus.apps.api.app.services.organizations import logo_store
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.secondary.postgres import (  # noqa: E501
    OrganizationSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.port import (
    OrganizationRecord,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary.postgres import (
    WorkspaceSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.port import WorkspaceRecord
from naas_abi.apps.nexus.apps.api.app.utils.public_urls import resolve_stored_asset_url
from naas_abi.apps.nexus.slides.theme import Brand, Theme, theme_from_brand
from naas_abi.apps.nexus.slides.theme.derive import DEFAULT_PRIMARY
from sqlalchemy.ext.asyncio import AsyncSession

_UNSAFE_ID = re.compile(r"[^A-Za-z0-9_.-]")


def _theme_id(*parts: str) -> str:
    value = _UNSAFE_ID.sub("-", ".".join(parts)).strip(".-_") or "theme"
    return value[:128]


def organization_brand(org: OrganizationRecord) -> Brand:
    return Brand(
        primary_color=org.primary_color,
        accent_color=org.accent_color,
        background_color=org.background_color,
        font_family=org.font_family,
        logo_square_url=logo_store.public_logo_url(org.logo_url),
        logo_wide_url=logo_store.public_logo_url(org.logo_rectangle_url),
        ink=org.palette_ink,
        background=org.palette_background,
        accents=tuple(org.palette_accents or ()),
        heading_font=org.heading_font,
        body_font=org.body_font,
        logo_light_url=logo_store.public_logo_url(org.logo_light_url),
        logo_dark_url=logo_store.public_logo_url(org.logo_dark_url),
    )


def _workspace_primary(workspace: WorkspaceRecord) -> str | None:
    value = (workspace.primary_color or "").strip()
    return None if not value or value.lower() == DEFAULT_PRIMARY else value


def workspace_brand(org: OrganizationRecord | None, workspace: WorkspaceRecord) -> Brand:
    """The organization's brand with the workspace's overrides applied."""
    base = organization_brand(org) if org else Brand(primary_color=workspace.primary_color)
    logo = resolve_stored_asset_url(workspace.logo_url)
    return Brand(
        **{
            **base.__dict__,
            "primary_color": _workspace_primary(workspace) or base.primary_color,
            "accent_color": (workspace.accent_color or "").strip() or base.accent_color,
            "font_family": (workspace.font_family or "").strip() or base.font_family,
            "logo_square_url": logo or base.logo_square_url,
        }
    )


def organization_theme(org: OrganizationRecord) -> Theme:
    return theme_from_brand(organization_brand(org), id=_theme_id(org.id), name=org.name)


def workspace_theme(org: OrganizationRecord | None, workspace: WorkspaceRecord) -> Theme:
    """The workspace's theme: its organization's, with the workspace's overrides."""
    brand = workspace_brand(org, workspace)
    if org is None:
        return theme_from_brand(brand, id=_theme_id(workspace.id), name=workspace.name)
    own = organization_theme(org)
    theme = theme_from_brand(brand, id=own.id, name=org.name)
    if theme == own:
        return own
    return theme.model_copy(update={"id": _theme_id(org.id, workspace.id)})


async def resolve_workspace_theme(db: AsyncSession, workspace_id: str) -> Theme | None:
    """The theme of a workspace by id, None for an unknown workspace."""
    workspace = await WorkspaceSecondaryAdapterPostgres(db=db).get_workspace_by_id(
        workspace_id=workspace_id
    )
    if workspace is None:
        return None
    org = None
    if workspace.organization_id:
        org = await OrganizationSecondaryAdapterPostgres(db=db).get_organization_by_id(
            workspace.organization_id
        )
    return workspace_theme(org, workspace)
