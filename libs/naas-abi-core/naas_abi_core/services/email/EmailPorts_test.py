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


def test_line_breaks_at_the_edge_of_a_part_are_trimmed():
    # Pasted lists and textareas carry CR/LF between addresses: that is no
    # header injection, a line break inside an address is.
    assert resolve_recipients("a@example.com,\r\nb@example.com\n") == [
        "a@example.com",
        "b@example.com",
    ]
    assert resolve_recipients(None, ["\r\n c@example.com \t"]) == ["c@example.com"]


@pytest.mark.parametrize(
    "value", ["user@bücher.de", "jörg@example.com", "user@xn--bcher-kva.de"]
)
def test_internationalized_addresses_are_refused_in_unicode_only(value):
    # Decided for #921: no SMTPUTF8. A Unicode address is refused; its
    # punycode (ASCII) host is a plain address.
    if value.isascii():
        assert resolve_recipients(value) == [value]
    else:
        with pytest.raises(InvalidRecipient):
            resolve_recipients(value)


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
