"""The line that names the person a proposal was opened for, when the forge's own
account (the bot) opened it.

``SourceControlService.create_proposal`` ends the proposal's text with it. A caller that
replaces the text later keeps the line: ``with_opener(new_text, opener_of(old_text))``.
The line has the person's name, never their email, and nothing a forge acts on: no
mention (``@name``), no reference (``#12``, ``GH-12``), no link (``www.x.test`` too) and
no markup.
"""

from __future__ import annotations

import re
import unicodedata

from naas_abi_core.services.iam.person_name import without_emails

MAX_NAME = 100
# What a name keeps besides letters, their marks and digits.
_KEPT = frozenset(" .,'\u2019-()")
# What a forge makes a link or a reference of, with those signs only: the dot of a host
# (not of an initial, "J.R. Smith") and the hyphen before a number ("GH-12").
_JOINS = re.compile(r"(?<=\w\w)\.(?=\w)|(?<=\w)-(?=\d)")
_LINE = re.compile(r"(?:\A|\r?\n\r?\n)(Opened for [^\r\n]+\.)\s*\Z")


def person_name(display_name: str | None, email: str | None) -> str | None:
    """The name to show for a person: their display name without any email in it, or else
    the part of their email before the ``@``. None when nothing of it can be shown."""
    for text in (
        without_emails(display_name),
        _before_at(email),
        _before_at(display_name),  # no email in IAM, and a name that is one
    ):
        shown = _plain(text)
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


def _before_at(text: str | None) -> str:
    return re.split("[@\uff20]", text or "", maxsplit=1)[0]


def _plain(text: str) -> str:
    shown = "".join(
        char if char in _KEPT or unicodedata.category(char)[0] in "LMN" else " "
        for char in unicodedata.normalize("NFC", text)
    )
    shown = _JOINS.sub(" ", " ".join(shown.split()))
    shown = " ".join(shown.split())[:MAX_NAME].strip()
    # At least one letter or digit: punctuation alone names no one.
    return shown.rstrip(" .") if any(char.isalnum() for char in shown) else ""
