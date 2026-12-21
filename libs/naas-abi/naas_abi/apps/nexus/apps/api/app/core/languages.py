"""The languages the Nexus web app speaks (#2138): what an account's ``language``,
an organization's ``default_language`` and the configuration's
``tenant.default_language`` may name.

One list, ``languages.json`` at the root of the Nexus app (``apps/nexus/languages.json``),
read here and by the web app (``apps/web/src/i18n/config.ts``). It ships in the
``naas-abi`` wheel (package data) and in the web image (copied next to ``apps/web``).
The web app has one catalog per language (``apps/web/messages/<code>.json``). The API
does not translate its own messages: it only keeps the choice.
"""

from __future__ import annotations

import json
from pathlib import Path

LANGUAGES_FILE = Path(__file__).resolve().parents[4] / "languages.json"

SUPPORTED_LANGUAGES: tuple[str, ...] = tuple(
    entry["code"] for entry in json.loads(LANGUAGES_FILE.read_text(encoding="utf-8"))
)


def valid_language(code: object) -> bool:
    """Whether ``code`` is a language the web app has (``en``, ``fr``)."""
    return isinstance(code, str) and code in SUPPORTED_LANGUAGES


def language_error() -> str:
    """The validation message of a language that is not supported."""
    return f"language is one of {', '.join(SUPPORTED_LANGUAGES)}"
