"""The name of a person to show where their email must not be: a display name in
IAM is free text, and an identity provider may put an email in it.

One version for every service that shows a name to others (the author of a commit,
the text of a proposal). Each one then cleans the name for its own reader.
"""

from __future__ import annotations

import re

# More than any name: what is after it is not read.
_MAX_READ = 1000
# Brackets, commas and colons are around an email, not in it ("Alice <a@b.c>").
_PART = r"[^\s@\uff20<>()\[\]{},;:]+"
_EMAIL = re.compile(rf"(?:mailto:)?{_PART}(?:[@\uff20]{_PART})+", re.IGNORECASE)
_EMPTY_BRACKETS = re.compile(r"<[\s,;]*>|\([\s,;]*\)|\[[\s,;]*\]|\{[\s,;]*\}")
# What separated the email from the name, left at an end.
_SEPARATORS = " \t\r\n,;:|/-\u2013\u2014"


def without_emails(display_name: str | None) -> str:
    """``display_name`` without any email in it, nor the brackets or the separator
    that were around it: ``Alice Martin (alice@example.com)`` is ``Alice Martin``.
    Empty when it held nothing else; a name with no email is given as it is."""
    text = (display_name or "")[:_MAX_READ]
    kept, removed = _EMAIL.subn(" ", text)
    if not removed:
        return text
    empty = 1
    while empty:
        kept, empty = _EMPTY_BRACKETS.subn(" ", kept)
    kept = " ".join(kept.split()).strip(_SEPARATORS)
    return kept if any(char.isalnum() for char in kept) else ""
