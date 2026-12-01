import pytest

from naas_abi_core.services.work.board.domain.models import InvalidTask, SecretMasks
from naas_abi_core.services.work.board.domain.secret_guard import (
    ByteScan,
    check_file_no_secret,
    check_no_secret,
    held,
)

PEM_LINE = "MIIBOgIBAAJBAKj34GkxFhD9"
STRIPE = SecretMasks("STRIPE_KEY", ("fake-stripe-value",))
PEM = SecretMasks(
    "PEM_KEY", (f"-----BEGIN KEY-----\n{PEM_LINE}\n-----END KEY-----", PEM_LINE)
)


def test_a_text_holding_a_value_names_its_secret():
    assert held("I used fake-stripe-value to call it", [STRIPE, PEM]) == ["STRIPE_KEY"]


def test_one_line_of_a_multi_line_value_counts():
    assert held(f"the key starts with {PEM_LINE}", [STRIPE, PEM]) == ["PEM_KEY"]


def test_a_text_without_values_passes():
    assert held("Call it with $STRIPE_KEY", [STRIPE, PEM]) == []
    check_no_secret("note", "Call it with $STRIPE_KEY", [STRIPE, PEM])
    check_no_secret("note", "fake-stripe-value", [])


def test_the_refusal_names_the_secret_and_never_echoes_the_value():
    with pytest.raises(InvalidTask) as refused:
        check_no_secret("note", "key: fake-stripe-value", [STRIPE])

    assert (
        str(refused.value)
        == "That note holds the value of STRIPE_KEY: refer to it by name."
    )


def test_several_values_are_named_together():
    with pytest.raises(InvalidTask) as refused:
        check_no_secret("plan", f"fake-stripe-value and {PEM_LINE}", [STRIPE, PEM])

    assert (
        str(refused.value)
        == "That plan holds the values of STRIPE_KEY and PEM_KEY: refer to them by name."
    )
    assert "fake-stripe-value" not in str(refused.value) and PEM_LINE not in str(
        refused.value
    )


# Files agents attach: their bytes, scanned a piece at a time.


def scanned(pieces, secrets):
    scan = ByteScan(secrets)
    for piece in pieces:
        scan.feed(piece)
    return scan.held


def test_bytes_holding_a_value_as_utf_8_name_its_secret():
    assert scanned([b"<p>token: fake-stripe-value</p>"], [STRIPE, PEM]) == [
        "STRIPE_KEY"
    ]
    assert scanned([b"\x89PNG\0\0" + PEM_LINE.encode() + b"\xff"], [STRIPE, PEM]) == [
        "PEM_KEY"
    ]


def test_a_value_split_across_two_pieces_is_found():
    assert scanned([b"<p>fake-str", b"ipe-value</p>"], [STRIPE]) == ["STRIPE_KEY"]
    assert scanned([b"f", b"a", b"ke-stripe", b"-val", b"ue"], [STRIPE]) == [
        "STRIPE_KEY"
    ]


def test_bytes_without_values_pass_and_each_secret_is_named_once_in_order():
    assert scanned([b"fake-stripe-valu", b"no e"], [STRIPE]) == []
    assert scanned([], [STRIPE]) == []
    assert scanned([b"fake-stripe-value"], []) == []
    assert scanned(
        [PEM_LINE.encode(), b"fake-stripe-value", b"fake-stripe-value"], [STRIPE, PEM]
    ) == ["STRIPE_KEY", "PEM_KEY"]


def test_a_value_beyond_ascii_counts_as_utf_8():
    accented = SecretMasks("PASSPHRASE", ("crème brûlée",))

    assert scanned(
        ["la crème brûlée".encode()[:9], "la crème brûlée".encode()[9:]], [accented]
    ) == ["PASSPHRASE"]
    assert scanned(["crème brûlée".encode("latin-1")], [accented]) == []


def test_a_file_s_refusal_names_the_file_and_the_secrets_never_their_values():
    with pytest.raises(InvalidTask) as refused:
        check_file_no_secret("report.html", ["STRIPE_KEY"])
    assert str(refused.value) == (
        "report.html holds the value of STRIPE_KEY: nothing was attached. Take it out of the file, and refer to the "
        "secret by name."
    )

    with pytest.raises(
        InvalidTask,
        match=r"^dump\.txt holds the values of A, B and C: nothing was attached\. Take them out",
    ):
        check_file_no_secret("dump.txt", ["A", "B", "C"])
    check_file_no_secret("clean.txt", [])
