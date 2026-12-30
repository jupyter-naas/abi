from __future__ import annotations

import time

import pytest

from naas_abi_core.services.iam.person_name import without_emails


@pytest.mark.parametrize(
    "display_name, name",
    [
        ("Alice Martin (alice@example.com)", "Alice Martin"),
        ("Alice <alice@example.com>", "Alice"),
        ("alice@example.com", ""),
        ("<alice@example.com>", ""),
        ("'alice@example.com'", ""),
        ("Alice Martin - alice@example.com", "Alice Martin"),
        ("alice@example.com, Alice Martin", "Alice Martin"),
        ("Alice [mailto:alice@example.com] Martin", "Alice Martin"),
        ("Alice ((alice@example.com))", "Alice"),
        ("Alice (a@example.com, b@example.com)", "Alice"),
        ("Alice o'neil+x@mail.example.com", "Alice"),
        ("Alice alice\uff20example.com", "Alice"),
        ("Alice a@b@example.com", "Alice"),
        # No email: as it is.
        ("Alice Martin (Ops)", "Alice Martin (Ops)"),
        ("Alice @ Acme", "Alice @ Acme"),
        ('  Zoë "Ada" O\'Neil ', '  Zoë "Ada" O\'Neil '),
        ("", ""),
        (None, ""),
    ],
)
def test_no_email_stays_in_a_display_name(display_name: str | None, name: str):
    assert without_emails(display_name) == name


def test_a_very_long_name_is_read_in_no_time():
    began = time.monotonic()
    assert "@" not in without_emails("a" * 1_000_000 + "@example.com")
    assert time.monotonic() - began < 1
