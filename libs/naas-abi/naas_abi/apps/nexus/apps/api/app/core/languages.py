"""The languages the Nexus web app speaks (#2138): what an account's ``language``,
an organization's ``default_language`` and the configuration's
``tenant.default_language`` may name.

The web app lists the same codes in ``apps/web/src/i18n/config.ts`` (``LANGUAGES``),
with one catalog per language (``apps/web/messages/<code>.json``); a web test
(``src/i18n/config.test.ts``) fails when the two lists differ. The API does not
translate its own messages: it only keeps the choice.
"""

from __future__ import annotations

SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "fr")


def valid_language(code: object) -> bool:
    """Whether ``code`` is a language the web app has (``en``, ``fr``)."""
    return isinstance(code, str) and code in SUPPORTED_LANGUAGES


def language_error() -> str:
    """The validation message of a language that is not supported."""
    return f"language is one of {', '.join(SUPPORTED_LANGUAGES)}"
