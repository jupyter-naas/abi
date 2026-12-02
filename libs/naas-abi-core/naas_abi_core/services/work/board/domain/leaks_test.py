import pytest

from naas_abi_core.services.work.board.domain.leaks import (
    held,
    listed,
    masking_strings,
    refusal,
)
from naas_abi_core.services.work.board.domain.models import SecretMasks


def test_each_secret_is_named_once_in_the_order_given_and_a_line_of_a_value_counts():
    secrets = [
        SecretMasks("TOKEN", ("t0ken_value",)),
        SecretMasks("TOKEN", ("other_value",)),
        SecretMasks("PEM", ("MIIB",)),
    ]

    assert held(["x t0ken_value y", "other_value", "MIIB"], secrets) == ["TOKEN", "PEM"]
    assert held(["nothing here"], secrets) == []


def test_an_empty_mask_never_counts():
    assert held(["anything"], [SecretMasks("EMPTY", ("",))]) == []


def test_names_are_listed_as_a_sentence_does():
    assert [listed(["A"]), listed(["A", "B"]), listed(["A", "B", "C"])] == [
        "A",
        "A and B",
        "A, B and C",
    ]


def test_a_refusal_names_the_secrets_and_says_to_refer_to_them_by_name():
    assert (
        refusal("note", ["TOKEN"])
        == "That note holds the value of TOKEN: refer to it by name."
    )
    assert (
        refusal("reply", ["A", "B"])
        == "That reply holds the values of A and B: refer to them by name."
    )


MASKS = [
    ("sk_live_123", ["sk_live_123"]),
    ("short\nlines\nonly", ["short\nlines\nonly"]),
    (
        "-----BEGIN KEY-----\nMIIBOgIBAAJBAKj34GkxFhD9\r\n  abc\n-----END KEY-----\n",
        [
            "-----BEGIN KEY-----\nMIIBOgIBAAJBAKj34GkxFhD9\r\n  abc\n-----END KEY-----\n",
            "MIIBOgIBAAJBAKj34GkxFhD9",
        ],
    ),
    (
        "-----BEGIN OPENSSH TEST KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n  -----END OPENSSH TEST KEY-----  \n",
        [
            "-----BEGIN OPENSSH TEST KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n  -----END OPENSSH TEST KEY-----  \n",
            "b3BlbnNzaC1rZXktdjEAAAAA",
        ],
    ),
    (
        "-----BEGIN CERTIFICATE-----x\n-----not armor-----\n----- BEGIN KEY-----",
        [
            "-----BEGIN CERTIFICATE-----x\n-----not armor-----\n----- BEGIN KEY-----",
            "-----BEGIN CERTIFICATE-----x",
            "----- BEGIN KEY-----",
            "-----not armor-----",
        ],
    ),
    ("repeated\nrepeated", ["repeated\nrepeated", "repeated"]),
    ("12345678\n        \n", ["12345678\n        \n", "12345678"]),
    ("one line ", ["one line ", "one line"]),
]


@pytest.mark.parametrize(("value", "masks"), MASKS, ids=lambda case: repr(case)[:30])
def test_masks(value, masks):
    assert masking_strings(value) == tuple(masks)
