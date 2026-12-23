"""``theme.json``: what a deck's theme is (version 1).

    {"version": 1, "id": "default", "name": "Default",
     "palette": {"ink", "background", "accents": [6], "hyperlink", "followed_hyperlink"},
     "fonts": {"heading", "body"},
     "logos": {"light", "dark"},
     "type_scale": {"title_pt", "title_max_lines", "lead_pt", "body_pt", "body_min_pt",
                    "caption_pt", "footer_pt", "floor_pt", "line_height_pct": {"title", "body"}}}

The single source of the HTML render's CSS variables (``css.py``) and of the PPTX's
``theme1.xml`` (``ooxml.py``). The palette holds the brand's colours as chosen; what may
be drawn where (text on a fill, an accent as text) is decided by the contrast rules of
``roles.py``, read by both outputs. ``logos.light`` is the logo for a light background,
``logos.dark`` the one for a dark background: a URL or a drive path, or null.
"""

from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Any, Literal

from naas_abi.apps.nexus.slides.deck import THEME_ID_PATTERN
from naas_abi.apps.nexus.slides.theme.color import HEX_PATTERN, normalize_hex
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

THEME_FORMAT_VERSION = 1
THEME_DIR = Path(__file__).parent
DEFAULT_THEME_PATH = THEME_DIR / "default.json"

# A font family name: written into CSS and XML, so letters, digits, spaces, - and _ only.
FONT_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,63}$"


def _hex(value: Any) -> Any:
    return (normalize_hex(value) or value) if isinstance(value, str) else value


Hex = Annotated[str, BeforeValidator(_hex), Field(pattern=HEX_PATTERN)]
FontName = Annotated[str, Field(pattern=FONT_NAME_PATTERN)]
LogoRef = Annotated[str, Field(min_length=1, max_length=2000)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Palette(_Strict):
    ink: Hex
    background: Hex
    accents: tuple[Hex, Hex, Hex, Hex, Hex, Hex]
    hyperlink: Hex
    followed_hyperlink: Hex


class Fonts(_Strict):
    heading: FontName = "Arial"
    body: FontName = "Arial"


class Logos(_Strict):
    light: LogoRef | None = None
    dark: LogoRef | None = None


class LineHeights(_Strict):
    title: int = Field(default=110, ge=90, le=200)
    body: int = Field(default=130, ge=100, le=200)


class TypeScale(_Strict):
    """Sizes in points on the 1280 x 720 canvas (13.333 x 7.5 in). ``floor_pt`` is the
    blocking floor of every content slot; the footer is chrome and may sit below it."""

    title_pt: float = Field(default=28, ge=10, le=96)
    title_max_lines: int = Field(default=2, ge=1, le=4)
    lead_pt: float = Field(default=18, ge=10, le=72)
    body_pt: float = Field(default=16, ge=10, le=48)
    body_min_pt: float = Field(default=14, ge=10, le=48)
    caption_pt: float = Field(default=11, ge=8, le=24)
    footer_pt: float = Field(default=9, ge=8, le=16)
    floor_pt: float = Field(default=10, ge=8, le=24)
    line_height_pct: LineHeights = LineHeights()

    @model_validator(mode="after")
    def _ordered(self) -> TypeScale:
        steps = [
            ("floor_pt", self.floor_pt),
            ("caption_pt", self.caption_pt),
            ("body_min_pt", self.body_min_pt),
            ("body_pt", self.body_pt),
            ("lead_pt", self.lead_pt),
            ("title_pt", self.title_pt),
        ]
        for (low_name, low), (high_name, high) in pairwise(steps):
            if low > high:
                raise ValueError(f"{low_name} ({low}) is above {high_name} ({high})")
        if self.footer_pt > self.caption_pt:
            raise ValueError(f"footer_pt ({self.footer_pt}) is above caption_pt")
        return self


class Theme(_Strict):
    version: Literal[1] = THEME_FORMAT_VERSION
    id: Annotated[str, Field(pattern=THEME_ID_PATTERN)]
    name: Annotated[str, Field(min_length=1, max_length=200)]
    palette: Palette
    fonts: Fonts = Fonts()
    logos: Logos = Logos()
    type_scale: TypeScale = TypeScale()

    def to_json(self) -> dict[str, Any]:
        """``theme.json`` as a dict (accents as a list)."""
        return self.model_dump(mode="json")


def load_theme(source: str | Path | dict[str, Any]) -> Theme:
    """A theme from ``theme.json``: a path, the JSON text or the parsed dict."""
    if isinstance(source, Path):
        source = source.read_text(encoding="utf-8")
    data = json.loads(source) if isinstance(source, str) else source
    return Theme.model_validate(data)


def default_theme() -> Theme:
    """The built-in neutral theme (``default.json``, id ``default``)."""
    return load_theme(DEFAULT_THEME_PATH)
