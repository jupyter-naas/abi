import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

# A color the platform stores: ``#rrggbb``, what the web app's brand colors read.
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class TenantResponse(BaseModel):
    class ExternalAppResponse(BaseModel):
        name: str
        url: str
        description: str | None = None
        icon_emoji: str | None = None

    name: str | None = None
    # The platform's domain and its ontology namespace (read-only, from the configuration).
    domain: str | None = None
    ontology_namespace: str
    tab_title: str
    favicon_url: str | None = None
    logo_url: str | None = None
    og_title: str | None = None
    og_description: str | None = None
    og_image_url: str | None = None
    logo_rectangle_url: str | None = None
    logo_emoji: str | None = None
    # The effective colors: a platform admin's (Platform Settings › General), else the
    # configuration's (``tenant.primary_color``, ``tenant.accent_color``).
    primary_color: str
    accent_color: str
    # The configuration's, which a reset brings back, and whether stored ones take over.
    configured_primary_color: str | None = None
    configured_accent_color: str | None = None
    colors_customized: bool = False
    background_color: str
    font_family: str | None = None
    font_url: str | None = None
    login_card_max_width: str
    login_card_padding: str
    login_card_color: str
    login_text_color: str | None = None
    login_input_color: str
    login_border_radius: str
    login_bg_image_url: str | None = None
    show_terms_footer: bool
    show_powered_by: bool
    login_footer_text: str | None = None
    # The theme a browser with none yet starts in (``tenant.default_theme``); null:
    # the web app's own default.
    default_theme: str | None = None
    # The language a person who chose none gets outside a workspace whose organization
    # sets one (``tenant.default_language``); null: the browser's, else English.
    default_language: str | None = None
    apps: list[ExternalAppResponse] = Field(default_factory=list)


class PlatformColorsUpdate(BaseModel):
    """``PUT /api/tenant/colors``: each ``#rrggbb``, or null for the configuration's."""

    model_config = ConfigDict(extra="forbid")

    primary_color: str | None = None
    accent_color: str | None = None

    @field_validator("primary_color", "accent_color")
    @classmethod
    def _hex(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not HEX_COLOR.match(value):
            raise ValueError("a color is #rrggbb")
        return value
