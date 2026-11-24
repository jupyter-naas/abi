"""Recipients are validated where they are resolved (finding Fn6 of #904)."""

import pytest

from naas_abi_core.services.email.EmailPorts import (
    InvalidRecipient,
    resolve_recipients,
)


def test_recipients_are_split_trimmed_and_deduplicated():
    assert resolve_recipients(
        "a@example.com, b@example.com", ["b@example.com", " c+tag@sub.example.org "]
    ) == ["a@example.com", "b@example.com", "c+tag@sub.example.org"]


@pytest.mark.parametrize(
    "value",
    [
        "Bob <bob@example.com>",
        '"a,b"@example.com',
        "no-at-sign",
        "a@b@example.com",
        "@example.com",
        "a@",
        "a b@example.com",
        "a@exa mple.com",
        "a@example.com\nBcc: victim@example.com",
        "a@example.com\r\n",
        "a@example.com;b@example.com",
        "a@[127.0.0.1]",
        "a@example..com",
        "a@-example.com",
    ],
)
def test_anything_but_a_bare_address_is_refused(value):
    with pytest.raises(InvalidRecipient):
        resolve_recipients(value)
    with pytest.raises(InvalidRecipient):
        resolve_recipients(None, ["ok@example.com", value])


def test_an_invalid_recipient_is_a_value_error():
    # Callers that catch ValueError for an empty list keep working.
    assert issubclass(InvalidRecipient, ValueError)
