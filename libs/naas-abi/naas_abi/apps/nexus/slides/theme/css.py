"""The CSS custom properties of a theme: the only values layouts and elements read.

1 pt is 1 CSS pt on the 1280 x 720 canvas (13.333 x 7.5 in at 96 dpi), so sizes are
written in ``pt`` as the PPTX has them. Colours come from ``roles.py``: the contrast
fallbacks are already applied.
"""

from __future__ import annotations

from naas_abi.apps.nexus.slides.theme.fonts import font_stack
from naas_abi.apps.nexus.slides.theme.model import Theme
from naas_abi.apps.nexus.slides.theme.roles import resolve_roles


def _pt(value: float) -> str:
    return f"{value:g}pt"


def css_variables(theme: Theme) -> dict[str, str]:
    """Each custom property and its value, in the order they are written."""
    roles = resolve_roles(theme)
    scale = theme.type_scale
    variables = {
        "--slide-ink": roles.ink,
        "--slide-ink-muted": roles.ink_muted,
        "--slide-background": roles.background,
        "--slide-surface": roles.surface,
    }
    for index, accent in enumerate(roles.accents, start=1):
        variables[f"--slide-accent-{index}"] = accent
    for index, on_accent in enumerate(roles.on_accents, start=1):
        variables[f"--slide-on-accent-{index}"] = on_accent
    variables.update(
        {
            "--slide-accent-text": roles.accent_text,
            "--slide-link": roles.link,
            "--slide-font-heading": font_stack(theme.fonts.heading),
            "--slide-font-body": font_stack(theme.fonts.body),
            "--slide-size-title": _pt(scale.title_pt),
            "--slide-size-lead": _pt(scale.lead_pt),
            "--slide-size-body": _pt(scale.body_pt),
            "--slide-size-body-min": _pt(scale.body_min_pt),
            "--slide-size-caption": _pt(scale.caption_pt),
            "--slide-size-footer": _pt(scale.footer_pt),
            "--slide-size-floor": _pt(scale.floor_pt),
            "--slide-line-title": f"{scale.line_height_pct.title / 100:g}",
            "--slide-line-body": f"{scale.line_height_pct.body / 100:g}",
        }
    )
    return variables


def to_css_variables(theme: Theme, selector: str = ":root") -> str:
    """The theme as one CSS rule: ``:root { --slide-ink: #1d1d1f; ... }``."""
    lines = [f"  {name}: {value};" for name, value in css_variables(theme).items()]
    return f"{selector} {{\n" + "\n".join(lines) + "\n}\n"
