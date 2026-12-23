"""Slides base templates: what a new deck starts from.

A base template is a theme, and the base layouts (``apps/nexus/slides``) with any
layouts of its own. ABI ships one, ``abi/default``: the base layouts on the workspace's
own theme, derived from its organization's branding (#2203), else the built-in one. A deploy
adds others with ``slides_template_sources``: a directory of ``<stem>/theme.json``
folders, each with optional ``<stem>/layouts/<id>/`` (served as ``<namespace>/<stem>``).
``slides_default_template_id`` picks the template of a plain New, and
``slides_hidden_template_ids`` leaves some out of the picker, as Documents does.

A new deck is ``deck.json`` (a cover holding its title, on the template's theme) and
``deck.html``, its render: the HTML tools of the agent and the editor work on it
until they move to ``deck.json`` (#2206, #2207).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.config import (
    ABI_SLIDES_TEMPLATE_NAMESPACE,
    settings,
)
from naas_abi.apps.nexus.slides.render import render_deck_html
from naas_abi.apps.nexus.slides.spec import LAYOUTS_DIR
from naas_abi.apps.nexus.slides.theme import Theme, css_variables, default_theme, load_theme

logger = logging.getLogger(__name__)

THEME_FILE = "theme.json"
LAYOUTS = "layouts"
DEFAULT_STEM = "default"
DEFAULT_TEMPLATE_ID = f"{ABI_SLIDES_TEMPLATE_NAMESPACE}/{DEFAULT_STEM}"
_STEM_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
TEMPLATE_REF_RE = re.compile(
    r"^(?:(?P<namespace>[a-z0-9]+(?:-[a-z0-9]+)*)/)?"
    r"(?P<stem>[a-z0-9]+(?:-[a-z0-9]+)*)$"
)


class UnknownTemplateError(LookupError):
    """No base template has this id."""


@dataclass(frozen=True)
class SlidesTemplate:
    id: str
    source: str
    origin: str
    theme: Theme
    layouts_dir: Path | None = None
    description: str = ""

    @property
    def name(self) -> str:
        return self.theme.name

    @property
    def theme_id(self) -> str:
        return self.theme.id


def _builtin() -> SlidesTemplate:
    return SlidesTemplate(
        id=DEFAULT_TEMPLATE_ID,
        source=ABI_SLIDES_TEMPLATE_NAMESPACE,
        origin="naas_abi.apps.nexus.slides",
        theme=default_theme(),
        description="The base layouts on the organization's theme.",
    )


def _from_source(namespace: str, directory: Path) -> list[SlidesTemplate]:
    found = []
    try:
        folders = sorted(p for p in directory.iterdir() if p.is_dir())
    except OSError:
        return []
    for folder in folders:
        if not _STEM_RE.match(folder.name) or not (folder / THEME_FILE).is_file():
            continue
        try:
            raw = json.loads((folder / THEME_FILE).read_text(encoding="utf-8"))
            theme = load_theme(raw)
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Slides template %s/%s is unreadable: %s", namespace, folder.name, exc)
            continue
        layouts = folder / LAYOUTS
        found.append(
            SlidesTemplate(
                id=f"{namespace}/{folder.name}",
                source=namespace,
                origin=str(folder),
                theme=theme,
                layouts_dir=layouts if layouts.is_dir() else None,
                description=str(raw.get("description") or ""),
            )
        )
    return found


def list_templates() -> list[SlidesTemplate]:
    """ABI's own template, then each configured source's, in order."""
    templates = [_builtin()]
    for entry in getattr(settings, "slides_template_sources", None) or []:
        directory = Path(entry.path).expanduser()
        try:
            usable = directory.is_dir()
        except OSError:
            usable = False
        if not usable:
            # Warn, do not raise: losing one source must not take the picker down.
            logger.warning(
                "Slides template source '%s' is not a directory: %s", entry.namespace, directory
            )
            continue
        templates.extend(_from_source(entry.namespace, directory))
    return templates


def _aliases(template_id: str) -> set[str]:
    """Qualified id and bare stem, so that config and old decks can name either."""
    raw = (template_id or "").strip()
    if not raw:
        return set()
    aliases = {raw}
    if "/" in raw:
        aliases.add(raw.split("/", 1)[1])
    else:
        aliases.add(f"{ABI_SLIDES_TEMPLATE_NAMESPACE}/{raw}")
    return aliases


def find_template(template_id: str) -> SlidesTemplate:
    match = TEMPLATE_REF_RE.fullmatch((template_id or "").strip())
    if not match:
        raise UnknownTemplateError(template_id)
    namespace, stem = match.group("namespace"), match.group("stem")
    for template in list_templates():
        t_namespace, t_stem = template.id.split("/", 1)
        if t_stem == stem and namespace in (None, t_namespace):
            return template
    raise UnknownTemplateError(template_id)


def default_template_id() -> str:
    """``slides_default_template_id`` when it names a known template, else ABI's."""
    raw = (getattr(settings, "slides_default_template_id", None) or "").strip()
    if not raw:
        return DEFAULT_TEMPLATE_ID
    try:
        return find_template(raw).id
    except UnknownTemplateError:
        logger.warning("slides_default_template_id %r is not a known template", raw)
        return DEFAULT_TEMPLATE_ID


def picker_templates() -> list[dict[str, Any]]:
    """The rows of the template picker: hidden ones left out, the default flagged
    (the first row takes the flag when the default is hidden)."""
    hidden: set[str] = set()
    for raw in getattr(settings, "slides_hidden_template_ids", None) or []:
        hidden |= _aliases(str(raw))
    default = _aliases(default_template_id())
    rows = []
    for template in list_templates():
        if _aliases(template.id) & hidden:
            continue
        rows.append(
            {**template_record(template), "is_default": bool(_aliases(template.id) & default)}
        )
    if rows and not any(row["is_default"] for row in rows):
        rows[0]["is_default"] = True
    return rows


def template_record(template: SlidesTemplate) -> dict[str, Any]:
    """What the picker shows: its name, its colours and what a new deck holds."""
    variables = css_variables(template.theme)
    return {
        "id": template.id,
        "source": template.source,
        "origin": template.origin,
        "name": template.name,
        "description": template.description,
        "preview_bg": variables["--slide-background"],
        "preview_panel": variables["--slide-surface"],
        "preview_accent": variables["--slide-accent-1"],
        "preview_ink": variables["--slide-ink"],
        "slides": [{"index": 0, "id": "s1", "eyebrow": "", "title": "Cover"}],
        "assets": [],
    }


def on_theme(template: SlidesTemplate, theme: Theme | None) -> SlidesTemplate:
    """ABI's default template on the workspace's own theme, when it has one; any
    other template keeps its theme."""
    if template.id != DEFAULT_TEMPLATE_ID or theme is None:
        return template
    return SlidesTemplate(
        id=template.id,
        source=template.source,
        origin=template.origin,
        theme=theme,
        layouts_dir=template.layouts_dir,
        description=template.description,
    )


def starter_deck(title: str, template: SlidesTemplate) -> dict[str, Any]:
    """A new deck: its cover, holding its title."""
    return {
        "version": 1,
        "theme": template.theme_id,
        "slides": [{"id": "s1", "layout": "cover", "slots": {"title": title}}],
    }


def deck_files(deck: dict[str, Any], template: SlidesTemplate) -> dict[str, bytes]:
    """``deck.json`` and its render ``deck.html``."""
    layout_dirs = (template.layouts_dir,) if template.layouts_dir else ()
    html = render_deck_html(deck, template.theme, layout_dirs=(*layout_dirs, LAYOUTS_DIR))
    return {
        "deck.json": (json.dumps(deck, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        "deck.html": html.encode("utf-8"),
    }
