"""The platform's identity (``GET /api/tenant``): the configuration's ``tenant:``, with the
colors a platform admin set in Platform Settings › General over it (#1972), its domain and
its ontology namespace (#1714)."""

from __future__ import annotations

import logging

from naas_abi.apps.nexus.apps.api.app.core import config
from naas_abi.apps.nexus.apps.api.app.core.accent_contrast import accent_problem
from naas_abi.apps.nexus.apps.api.app.services.tenant.port import (
    PlatformColors,
    PlatformColorsStorePort,
)
from naas_abi.apps.nexus.apps.api.app.services.tenant.tenant__schema import (
    HEX_COLOR,
    TenantResponse,
)

logger = logging.getLogger(__name__)


class InvalidColorError(ValueError):
    """A color that is not ``#rrggbb``."""


def _valid(name: str, value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not HEX_COLOR.match(value):
        raise InvalidColorError(f"{name} must be #rrggbb")
    return value


class TenantService:
    def __init__(self, colors: PlatformColorsStorePort) -> None:
        self._colors = colors

    async def get_tenant_config(self) -> TenantResponse:
        """The site's identity, with the effective colors: the stored ones, else the
        configuration's."""
        return self._response(await self._colors.get())

    async def set_colors(self, colors: PlatformColors, *, user_id: str | None) -> TenantResponse:
        """Store the platform's colors (a None one follows the configuration)."""
        valid = PlatformColors(
            primary_color=_valid("primary_color", colors.primary_color),
            accent_color=_valid("accent_color", colors.accent_color),
        )
        # A new accent must read on white; the one in force passes unchanged.
        in_force = (await self._colors.get()).accent_color or config.settings.tenant.accent_color
        if valid.accent_color and valid.accent_color.lower() != (in_force or "").lower():
            problem = accent_problem(valid.accent_color)
            if problem:
                raise InvalidColorError(problem)
        await self._colors.save(valid, user_id=user_id)
        logger.info(
            "Platform colors set by %s: primary %s, accent %s",
            user_id,
            valid.primary_color,
            valid.accent_color,
        )
        return self._response(valid)

    async def reset_colors(self, *, user_id: str | None) -> TenantResponse:
        """Forget the stored colors: the configuration's apply again."""
        await self._colors.reset()
        logger.info("Platform colors reset to the configuration's by %s", user_id)
        return self._response(PlatformColors())

    @staticmethod
    def _response(colors: PlatformColors) -> TenantResponse:
        # Read at call time: ``naas_abi`` replaces ``config.settings`` once the
        # module configuration is loaded, after this module may be imported.
        settings = config.settings
        tenant = settings.tenant
        return TenantResponse(
            name=tenant.name,
            domain=tenant.domain,
            ontology_namespace=settings.ontology_namespace(),
            tab_title=tenant.tab_title,
            favicon_url=tenant.favicon_url,
            logo_url=tenant.logo_url,
            og_title=tenant.og_title,
            og_description=tenant.og_description,
            og_image_url=tenant.og_image_url,
            logo_rectangle_url=tenant.logo_rectangle_url,
            logo_emoji=tenant.logo_emoji,
            primary_color=colors.primary_color or tenant.primary_color,
            accent_color=colors.accent_color or tenant.accent_color,
            configured_primary_color=tenant.primary_color,
            configured_accent_color=tenant.accent_color,
            colors_customized=colors.customized,
            background_color=tenant.background_color,
            font_family=tenant.font_family,
            font_url=tenant.font_url,
            login_card_max_width=tenant.login_card_max_width,
            login_card_padding=tenant.login_card_padding,
            login_card_color=tenant.login_card_color,
            login_text_color=tenant.login_text_color,
            login_input_color=tenant.login_input_color,
            login_border_radius=tenant.login_border_radius,
            login_bg_image_url=tenant.login_bg_image_url,
            show_terms_footer=tenant.show_terms_footer,
            show_powered_by=tenant.show_powered_by,
            login_footer_text=tenant.login_footer_text,
            default_theme=tenant.default_theme,
            default_language=tenant.default_language,
            apps=[
                TenantResponse.ExternalAppResponse(
                    name=app.name,
                    url=app.url,
                    description=app.description,
                    icon_emoji=app.icon_emoji,
                )
                for app in tenant.apps
            ],
        )
