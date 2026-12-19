"""The widgets a workspace's Home desk can show, and the checks of a layout.

Each widget type names the feature it needs (``None``: none). The web app draws them
(``apps/web/src/lib/home-widgets.ts``); the API only keeps the layout and decides who
sees what. A layout is an ordered list of ``{id, type, size, config}``."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

from naas_abi.apps.nexus.apps.api.app.services.home_widgets.port import (
    HomeWidget,
    InvalidLayout,
)

# type -> the feature it needs (None: always offered).
WIDGET_FEATURES: dict[str, str | None] = {
    "clock": None,
    "note": None,
    "links": None,
    "conversations": "chat",
    "starred": "files",
    "apps": "apps",
}
SIZES: tuple[str, ...] = ("small", "medium", "large")
MAX_WIDGETS = 24
MAX_TITLE = 80
MAX_NOTE = 2000
MAX_LINKS = 8
MAX_URL = 2048
# The desk grid's last column and row a widget may start on.
MAX_CELL = 63
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _text(value: Any, field: str, limit: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidLayout(f"{field} must be text")
    if len(value) > limit:
        raise InvalidLayout(f"{field} is longer than {limit} characters")
    return value


def _url(value: Any) -> str:
    url = _text(value, "A link's URL", MAX_URL).strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise InvalidLayout("A link must be an http(s) URL")
    return url


def _config(kind: str, raw: Any) -> dict[str, Any]:
    raw = raw or {}
    if not isinstance(raw, Mapping):
        raise InvalidLayout("A widget's config must be an object")
    config: dict[str, Any] = {}
    title = _text(raw.get("title"), "A widget's title", MAX_TITLE).strip()
    if title:
        config["title"] = title
    if kind == "note":
        config["text"] = _text(raw.get("text"), "A note", MAX_NOTE)
    elif kind == "links":
        links = raw.get("links") or []
        if not isinstance(links, list):
            raise InvalidLayout("links must be a list")
        if len(links) > MAX_LINKS:
            raise InvalidLayout(f"A links widget holds at most {MAX_LINKS} links")
        config["links"] = []
        for link in links:
            if not isinstance(link, Mapping):
                raise InvalidLayout("A link must be an object")
            label = _text(link.get("label"), "A link's label", MAX_TITLE).strip()
            config["links"].append({"label": label, "url": _url(link.get("url"))})
    return config


def parse_widget(raw: Any) -> HomeWidget:
    """One widget of a layout, checked; ``InvalidLayout`` says what is wrong."""
    if not isinstance(raw, Mapping):
        raise InvalidLayout("A widget must be an object")
    widget_id = raw.get("id")
    if not isinstance(widget_id, str) or not _ID.match(widget_id):
        raise InvalidLayout("A widget's id must be 1 to 64 letters, digits, - or _")
    kind = raw.get("type")
    if kind not in WIDGET_FEATURES:
        raise InvalidLayout(f"Unknown widget type: {kind!r}")
    size = raw.get("size") or "small"
    if size not in SIZES:
        raise InvalidLayout(f"A widget's size is one of {', '.join(SIZES)}")
    x, y = raw.get("x"), raw.get("y")
    if x is None and y is None:
        return HomeWidget(
            id=widget_id, type=kind, size=size, config=_config(kind, raw.get("config"))
        )
    cells = (x, y)
    if any(isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= MAX_CELL for v in cells):
        raise InvalidLayout(f"A widget's x and y are whole numbers from 0 to {MAX_CELL}")
    return HomeWidget(
        id=widget_id, type=kind, size=size, config=_config(kind, raw.get("config")), x=x, y=y
    )


def parse_layout(raw: Any) -> list[HomeWidget]:
    """A whole layout, checked: a list of widgets with distinct ids."""
    if not isinstance(raw, list):
        raise InvalidLayout("A layout is a list of widgets")
    if len(raw) > MAX_WIDGETS:
        raise InvalidLayout(f"A Home desk holds at most {MAX_WIDGETS} widgets")
    widgets = [parse_widget(item) for item in raw]
    if len({w.id for w in widgets}) != len(widgets):
        raise InvalidLayout("Two widgets have the same id")
    return widgets


def usable(widget: HomeWidget, features: set[str]) -> bool:
    """Whether someone who may use ``features`` sees ``widget``."""
    needed = WIDGET_FEATURES.get(widget.type)
    return needed is None or needed in features
