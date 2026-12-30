"""The line that names the person a proposal was opened for, when the forge's own
account (the bot) opened it.

``SourceControlService.create_proposal`` ends the proposal's text with it. A caller that
replaces the text later keeps the line: ``with_opener(new_text, opener_of(old_text))``.
The line has the person's name, never their email, and nothing a forge acts on: no
mention (``@name``), no reference (``#12``), no link and no markup.
"""

from __future__ import annotations

import re
import unicodedata

MAX_NAME = 100
# What a name keeps besides letters, their marks and digits.
_KEPT = frozenset(" .,'\u2019-()")
_LINE = re.compile(r"(?:\A|\r?\n\r?\n)(Opened for [^\r\n]+\.)\s*\Z")


def person_name(display_name: str | None, email: str | None) -> str | None:
    """The name to show for a person: their display name, or else the part of their email
    before the ``@``. A display name that is an email counts as one. None when nothing
    of it can be shown."""
    for text in (display_name, email):
        shown = _plain(_local_part(text or ""))
        if shown:
            return shown
    return None


def opened_for(name: str) -> str:
    """The line, for a name that ``person_name`` gave."""
    return f"Opened for {name}."


def with_opener(body: str, line: str | None) -> str:
    """``body``, ended with ``line`` when there is one."""
    if line is None:
        return body
    text = body.rstrip()
    return f"{text}\n\n{line}" if text else line


def opener_of(body: str) -> str | None:
    """The line that ends ``body``, or None."""
    found = _LINE.search(body)
    return found.group(1) if found else None


def _local_part(text: str) -> str:
    """The part before the ``@`` of a text that is an email; another text as it is."""
    text = text.strip()
    return text.split("@", 1)[0] if re.fullmatch(r"[^\s@]+@[^\s@]+", text) else text


def _plain(text: str) -> str:
    shown = "".join(
        char if char in _KEPT or unicodedata.category(char)[0] in "LMN" else " "
        for char in unicodedata.normalize("NFC", text)
    )
    shown = " ".join(shown.split())[:MAX_NAME].strip()
    # At least one letter or digit: punctuation alone names no one.
    return shown.rstrip(" .") if any(char.isalnum() for char in shown) else ""
