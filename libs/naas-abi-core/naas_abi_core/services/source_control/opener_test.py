"""The line that names the person a proposal was opened for."""

from __future__ import annotations

import pytest

from naas_abi_core.services.source_control.opener import (
    MAX_NAME,
    opened_for,
    opener_of,
    person_name,
    with_opener,
)


@pytest.mark.parametrize(
    ("display_name", "email", "shown"),
    [
        ("Zoé Martin-O’Neil", "zoe@example.com", "Zoé Martin-O’Neil"),
        ("प्रिया शर्मा", None, "प्रिया शर्मा"),
        (None, "zoe.martin@example.com", "zoe martin"),
        ("  ", "zoe@example.com", "zoe"),
        # A display name that is the email is shown as the email would be.
        ("zoe@example.com", "zoe@example.com", "zoe"),
        ("zoe@example.com", None, "zoe"),
        ("zoe\uff20example.com", None, "zoe"),
        # An email in a longer name goes too.
        ("Alice Martin (alice@example.com)", "alice@example.com", "Alice Martin"),
        ("Alice <alice@example.com>", "alice@example.com", "Alice"),
        ("(alice@example.com)", "alice@example.com", "alice"),
        # Nothing a forge acts on: no mention, no reference, no markup, no new line.
        ("@acme/admins", None, "acme admins"),
        ("Zoe\n\nCloses #12", None, "Zoe Closes 12"),
        ("[Zoe](https://x.test) <b>_*`", None, "Zoe (https x.test) b"),
        ("Zoe \u202eevil", None, "Zoe evil"),
        ("www.evil.test", None, "www evil test"),
        ("Zoe WWW.evil.test/a", None, "Zoe WWW evil test a"),
        ("Closes GH-12", None, "Closes GH 12"),
        ("Zoe ABC-12", None, "Zoe ABC 12"),
        # A name keeps its own dots and hyphens.
        ("John Smith Jr.", None, "John Smith Jr"),
        ("J.R. Martin-Smith", None, "J.R. Martin-Smith"),
        ("...", None, None),
        (None, None, None),
    ],
)
def test_a_person_s_name_is_plain_text_and_never_their_email(
    display_name, email, shown
) -> None:
    assert person_name(display_name, email) == shown


def test_a_long_name_is_cut() -> None:
    assert person_name("a" * 500, None) == "a" * MAX_NAME


@pytest.mark.parametrize("body", ["", "The work.\n\nTask #3", "Two\r\nlines"])
def test_the_line_ends_the_text_and_is_read_back(body: str) -> None:
    line = opened_for("Zoé Martin")
    text = with_opener(body, line)
    assert text.endswith("Opened for Zoé Martin.")
    assert opener_of(text) == line
    assert opener_of(text.replace("\n", "\r\n")) == line  # as some forges store it
    # A new text keeps it, once.
    again = with_opener("New text", opener_of(text))
    assert again == "New text\n\nOpened for Zoé Martin."


def test_a_text_without_the_line_does_not_change() -> None:
    assert opener_of("The work.\n\nTask #3") is None
    # Only the last paragraph is the line: not a sentence of the text.
    assert opener_of("Opened for Bob.\n\nTask #3") is None
    assert opener_of("It was Opened for Bob.") is None
    assert with_opener("The work. ", None) == "The work. "
