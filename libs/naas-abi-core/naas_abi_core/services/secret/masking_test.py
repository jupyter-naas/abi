"""The masking rule of the scan: the same cases as the work service's
(``work/board/domain/leaks_test.py``), so both find the same values."""

import pytest
from naas_abi_core.services.secret.masking import masking_strings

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
