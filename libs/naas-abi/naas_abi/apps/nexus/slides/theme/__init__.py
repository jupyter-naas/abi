"""A deck's theme: ``theme.json``, derived from the organization's branding, and the two
outputs it is the single source of: the HTML render's CSS variables and the PPTX's
``theme1.xml``. See ``AGENTS.md`` (Theme) in the parent package and #2203.

    from naas_abi.apps.nexus.slides.theme import Brand, theme_from_brand, to_css_variables

    theme = theme_from_brand(Brand(primary_color="#171c8f"), id="acme", name="Acme")
    css = to_css_variables(theme)        # ":root { --slide-ink: ...; }"
    xml = to_theme1_xml(theme)           # bytes of ppt/theme/theme1.xml
"""

from naas_abi.apps.nexus.slides.theme.color import (
    GRAPHIC_CONTRAST,
    LARGE_TEXT_CONTRAST,
    TEXT_CONTRAST,
    contrast_ratio,
)
from naas_abi.apps.nexus.slides.theme.css import css_variables, to_css_variables
from naas_abi.apps.nexus.slides.theme.derive import Brand, theme_from_brand
from naas_abi.apps.nexus.slides.theme.fingerprint import (
    capacities_stale,
    measurement_fingerprint,
    theme_fingerprint,
)
from naas_abi.apps.nexus.slides.theme.fonts import (
    BODY_FONT_REF,
    HEADING_FONT_REF,
    OFFICE_FONTS,
    font_stack,
)
from naas_abi.apps.nexus.slides.theme.model import (
    THEME_FORMAT_VERSION,
    Fonts,
    Logos,
    Palette,
    Theme,
    TypeScale,
    default_theme,
    load_theme,
)
from naas_abi.apps.nexus.slides.theme.ooxml import (
    color_map,
    color_scheme,
    to_theme1_xml,
)
from naas_abi.apps.nexus.slides.theme.roles import ThemeRoles, resolve_roles

__all__ = [
    "BODY_FONT_REF",
    "GRAPHIC_CONTRAST",
    "HEADING_FONT_REF",
    "LARGE_TEXT_CONTRAST",
    "OFFICE_FONTS",
    "TEXT_CONTRAST",
    "THEME_FORMAT_VERSION",
    "Brand",
    "Fonts",
    "Logos",
    "Palette",
    "Theme",
    "ThemeRoles",
    "TypeScale",
    "capacities_stale",
    "color_map",
    "color_scheme",
    "contrast_ratio",
    "css_variables",
    "default_theme",
    "font_stack",
    "load_theme",
    "measurement_fingerprint",
    "resolve_roles",
    "theme_fingerprint",
    "theme_from_brand",
    "to_css_variables",
    "to_theme1_xml",
]
