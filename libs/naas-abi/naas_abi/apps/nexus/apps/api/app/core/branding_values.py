"""Branding values an organization or a workspace stores, and the web app puts in CSS.

An organization's admins set its login page's colours, sizes, font and images; a
workspace's admins its theme. The web app writes them into CSS properties, a CSS
``url()`` and a ``<link rel="stylesheet">`` on the shared web origin, so each is
checked here before it is stored (#904, G8), and again where the web app reads it
(``apps/web/src/lib/branding-values.ts``):

- a colour is a hex, ``rgb()``/``hsl()`` of numbers, or a colour keyword;
- a length is one to four numbers with a unit (``440px``, ``2.5rem 3rem``);
- a font family is names and quotes, no CSS syntax;
- a font stylesheet is an ``https`` URL of Google Fonts or Typekit;
- an image is an ``http(s)`` URL, a path of this site (``/uploads/…``, ``/api/…``) or
  a module asset path, with no character that ends a CSS ``url()``.

Each check returns the value, ``None`` and ``""`` untouched (no value, or a field
cleared), and raises ``ValueError`` for anything else.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from pydantic import field_validator

#: Hosts a font stylesheet may come from: Google Fonts and Adobe Fonts (Typekit).
FONT_STYLESHEET_HOSTS = frozenset({"fonts.googleapis.com", "use.typekit.net"})

_NUMBER = r"[0-9]+(?:\.[0-9]+)?"
_HEX_COLOR = re.compile(r"#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})")
_FUNCTION_COLOR = re.compile(r"(?:rgb|rgba|hsl|hsla)\(\s*[0-9.%,\s/+-]+\)", re.IGNORECASE)
_KEYWORD_COLOR = re.compile(r"[a-zA-Z]{3,30}")
_LENGTH = rf"{_NUMBER}(?:px|rem|em|%|vw|vh|ch)?"
_LENGTHS = re.compile(rf"{_LENGTH}(?:\s+{_LENGTH}){{0,3}}")
_FONT_FAMILY = re.compile(r"[A-Za-z0-9 ,'\"_-]{1,200}")
# What ends or escapes a CSS url() or a quoted string, and whitespace.
_URL_UNSAFE = re.compile(r"[\s\"'()\\<>`]")
_MODULE_ASSET_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*")
_MAX_URL = 2000


def _empty(value: str | None) -> bool:
    return value is None or value == ""


def css_color(value: str | None) -> str | None:
    """A CSS colour: ``#rgb``/``#rrggbb``(``aa``), ``rgb()``/``hsl()`` of numbers, or a keyword."""
    if _empty(value):
        return value
    assert value is not None
    text = value.strip()
    if any(pattern.fullmatch(text) for pattern in (_HEX_COLOR, _FUNCTION_COLOR, _KEYWORD_COLOR)):
        return value
    raise ValueError("is a CSS colour, such as #22c55e or rgb(34, 197, 94)")


def css_length(value: str | None) -> str | None:
    """One to four CSS lengths (``440px``, ``12``, ``2.5rem 3rem 3rem``)."""
    if _empty(value):
        return value
    assert value is not None
    if _LENGTHS.fullmatch(value.strip()):
        return value
    raise ValueError("is a CSS length, such as 440px or 2.5rem 3rem")


def font_family(value: str | None) -> str | None:
    """Font names, comma-separated, optionally quoted: no other CSS."""
    if _empty(value):
        return value
    assert value is not None
    if _FONT_FAMILY.fullmatch(value.strip()):
        return value
    raise ValueError("is a list of font names, such as 'Open Sans', sans-serif")


def font_stylesheet_url(value: str | None) -> str | None:
    """An ``https`` stylesheet of Google Fonts or Typekit, on the default port, with no credentials."""
    if _empty(value):
        return value
    assert value is not None
    if len(value) > _MAX_URL or _URL_UNSAFE.search(value):
        raise ValueError("is a font stylesheet URL of Google Fonts or Typekit")
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or parts.hostname not in FONT_STYLESHEET_HOSTS
        or parts.port is not None
        or parts.username is not None
        or parts.password is not None
    ):
        raise ValueError(
            "is an https font stylesheet of Google Fonts (fonts.googleapis.com) "
            "or Typekit (use.typekit.net)"
        )
    return value


def image_url(value: str | None) -> str | None:
    """An ``http(s)`` image URL, a path of this site, or a module asset path."""
    if _empty(value):
        return value
    assert value is not None
    if len(value) > _MAX_URL or _URL_UNSAFE.search(value):
        raise ValueError("is an image URL (https://…, or an uploaded image)")
    if value.startswith("//"):
        raise ValueError("is an image URL with its scheme (https://…)")
    if value.startswith("/"):
        return value
    parts = urlsplit(value)
    if parts.scheme in ("http", "https"):
        if not parts.hostname:
            raise ValueError("is an image URL with a host")
        return value
    if parts.scheme or ".." in value.split("/") or not _MODULE_ASSET_PATH.fullmatch(value):
        raise ValueError("is an image URL (https://…, or an uploaded image)")
    return value


class BrandingValidators:
    """Pydantic validators for the branding fields a request model declares.

    Mix it into a ``BaseModel`` before ``BaseModel``; only the fields the model has
    are checked (``check_fields=False``).
    """

    @field_validator(
        "primary_color",
        "accent_color",
        "background_color",
        "sidebar_color",
        "login_card_color",
        "login_text_color",
        "login_input_color",
        check_fields=False,
    )
    @classmethod
    def _css_color(cls, value: str | None) -> str | None:
        return css_color(value)

    @field_validator(
        "login_card_max_width", "login_card_padding", "login_border_radius", check_fields=False
    )
    @classmethod
    def _css_length(cls, value: str | None) -> str | None:
        return css_length(value)

    @field_validator("font_family", check_fields=False)
    @classmethod
    def _font_family(cls, value: str | None) -> str | None:
        return font_family(value)

    @field_validator("font_url", check_fields=False)
    @classmethod
    def _font_url(cls, value: str | None) -> str | None:
        return font_stylesheet_url(value)

    @field_validator(
        "logo_url",
        "logo_rectangle_url",
        "secondary_logo_url",
        "login_bg_image_url",
        "background_image_url",
        check_fields=False,
    )
    @classmethod
    def _image_url(cls, value: str | None) -> str | None:
        return image_url(value)
