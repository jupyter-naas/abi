"""The look of the mail Nexus sends (an invitation, "you were added"): the
platform's branding (``tenant:``), laid out as the built-in IdP lays out its
sign-in code mail, so that the mails of one platform read as one sender.

Every value comes from the configuration, and still goes through a check: a
color that is not ``#rgb``/``#rrggbb`` falls back to a default (it lands in a
``style`` attribute), a logo that is not an absolute http(s) URL is left out (a
mail client resolves no relative one), and all text is escaped.
"""

from __future__ import annotations

import re
from html import escape

from naas_abi.apps.nexus.apps.api.app.core.config import settings

_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_FONT = "-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Helvetica,Arial,sans-serif"
_MUTED = "#737373"


def _color(value: str | None, default: str) -> str:
    value = (value or "").strip()
    return value if _COLOR.match(value) else default


def _radius(value: str | None) -> int:
    """``login_border_radius`` in pixels: ``"0"``, ``"12"`` or ``"12px"``; anything else 0."""
    match = re.fullmatch(r"\s*(\d{1,2})(?:px)?\s*", value or "")
    return int(match.group(1)) if match else 0


def _is_light(color: str) -> bool:
    hex_ = color.lstrip("#")
    if len(hex_) == 3:
        hex_ = "".join(c * 2 for c in hex_)
    r, g, b = (int(hex_[i : i + 2], 16) for i in (0, 2, 4))
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255 > 0.6


def _logo_url() -> str | None:
    tenant = settings.tenant
    for url in (tenant.logo_rectangle_url, tenant.logo_url):
        if url and re.match(r"^https?://", url.strip()):
            return url.strip()
    return None


def branded_email(
    *,
    heading: str,
    paragraphs: list[str],
    button_label: str,
    button_url: str,
    app_name: str,
) -> str:
    """The HTML of a mail: the logo, a heading, the paragraphs, one button and the
    link under it, in a card on the platform's background, with its footer. Text
    arguments are plain text (escaped here)."""
    tenant = settings.tenant
    background = _color(tenant.background_color, "#ffffff")
    card = _color(tenant.login_card_color, "#ffffff")
    text = _color(tenant.login_text_color, "#1a1a1a")
    primary = _color(tenant.primary_color, "#1a1a1a")
    on_primary = "#1a1a1a" if _is_light(primary) else "#ffffff"
    radius = _radius(tenant.login_border_radius)
    url = escape(button_url, quote=True)

    logo_url = _logo_url()
    logo = (
        f'<tr><td align="center" style="padding-bottom:24px;">'
        f'<img src="{escape(logo_url, quote=True)}" alt="{escape(app_name, quote=True)}" '
        f'style="max-height:48px;max-width:100%;"></td></tr>'
        if logo_url
        else ""
    )
    body = "".join(
        f'<p style="margin:0 0 12px;font-size:14px;line-height:1.5;color:{text};">'
        f"{escape(paragraph)}</p>"
        for paragraph in paragraphs
    )
    footer = (
        f'<p style="margin:24px 0 0;font-size:12px;color:{_MUTED};">'
        f"{escape(tenant.login_footer_text)}</p>"
        if tenant.login_footer_text
        else ""
    )
    return (
        f'<!DOCTYPE html><html><body style="margin:0;padding:0;background-color:{background};'
        f'font-family:{_FONT};">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="background-color:{background};padding:48px 16px;">'
        f'<tr><td align="center"><table role="presentation" width="100%" cellpadding="0" '
        f'cellspacing="0" style="max-width:440px;background-color:{card};'
        f'padding:40px 48px;border-radius:{radius}px;">'
        f"{logo}"
        f'<tr><td style="padding-bottom:8px;">'
        f'<p style="margin:0 0 16px;font-size:20px;font-weight:600;color:{text};">'
        f"{escape(heading)}</p>{body}</td></tr>"
        f'<tr><td align="center" style="padding-top:12px;">'
        f'<a href="{url}" style="display:inline-block;padding:12px 28px;font-size:14px;'
        f"font-weight:600;text-decoration:none;background-color:{primary};color:{on_primary};"
        f'border-radius:{radius}px;">{escape(button_label)}</a></td></tr>'
        f'<tr><td align="center" style="padding-top:20px;">'
        f'<p style="margin:0;font-size:12px;color:{_MUTED};word-break:break-all;">'
        f'Or open this link: <a href="{url}" style="color:{_MUTED};">{escape(button_url)}</a>'
        f"</p></td></tr></table>{footer}</td></tr></table></body></html>"
    )
