"""``secret:Scan``: which of these keys has its value in these texts? Keys only
come back; no value goes anywhere."""

from __future__ import annotations

import logging

import pytest
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMPorts import ResourceNotFoundError
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from naas_abi_core.services.secret.iam_catalog import CATALOG
from naas_abi_core.services.secret.Secret import (
    MAX_SCAN_CHARACTERS,
    MAX_SCAN_KEYS,
    ScanTooLarge,
    Secret,
)
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets
from naas_abi_core.services.secret.SecretPorts import InvalidSecretKey

TOKEN = "MODEL_API_KEY"
TOKEN_VALUE = "tok-value-that-stays-hidden"
PEM = "DEPLOY_KEY"
PEM_LINE = "MIIBOgIBAAJBAKj34GkxFhD9"
PEM_VALUE = f"-----BEGIN TEST KEY-----\n{PEM_LINE}\n-----END TEST KEY-----\n"
OTHER = "OTHER_KEY"
OTHER_VALUE = "other-value-not-in-any-text"
HIDDEN = "PRIVATE_KEY"
HIDDEN_VALUE = "private-value-in-the-text"
VALUES = (TOKEN_VALUE, PEM_VALUE, PEM_LINE, OTHER_VALUE, HIDDEN_VALUE)


def _service() -> tuple[Secret, IAMHarness, MemorySecrets]:
    adapter = MemorySecrets()
    adapter.values.update(
        {TOKEN: TOKEN_VALUE, PEM: PEM_VALUE, OTHER: OTHER_VALUE, HIDDEN: HIDDEN_VALUE}
    )
    iam = contract_iam()
    return wire(Secret([adapter]), iam), IAMHarness(iam), adapter


def _may(h: IAMHarness, principal_id: str, keys: tuple[str, ...], *actions: str):
    h.grant(
        principal_id,
        statement(
            "Allow",
            [f"secret:{a}" for a in actions],
            [f"abi:secret:secret/{key}" for key in keys],
        ),
    )


def _no_value_in(*outputs: object) -> None:
    for output in outputs:
        text = f"{output!s} {output!r}"
        for value in VALUES:
            assert value not in text
            for line in value.split("\n"):
                if len(line.strip()) >= 8:
                    assert line.strip() not in text


def test_scan_is_a_write_action_in_process_only():
    action = next(a for a in CATALOG.actions if a.name == "Scan")
    assert action.level == "write"
    # No NATS subject: a remote caller cannot test guesses.
    assert action.subjects == ()


def test_the_scan_finds_a_value_and_a_masking_string_and_gives_keys_only(caplog):
    secrets, h, _ = _service()
    alice = h.user("alice")
    _may(h, alice.id, (TOKEN, PEM, OTHER), "Scan")
    diff = [
        "+ ordinary line",
        f"+ token = '{TOKEN_VALUE}'",
        # One line of a PEM key is enough: it is one of the value's masking strings.
        f"+ key_line = '{PEM_LINE}'",
    ]
    caplog.set_level(logging.DEBUG)
    with h.as_(alice):
        found = secrets.scan([PEM, TOKEN, OTHER], diff)
    assert found == (PEM, TOKEN)
    _no_value_in(found, caplog.text)


def test_the_scan_finds_nothing_in_texts_without_a_value():
    secrets, h, _ = _service()
    alice = h.user("alice")
    _may(h, alice.id, (TOKEN, PEM), "Scan")
    with h.as_(alice):
        assert secrets.scan([TOKEN, PEM], ["+ nothing here", ""]) == ()
        assert secrets.scan([TOKEN], []) == ()
        assert secrets.scan([], ["anything"]) == ()
        # PEM armor alone is not the key: every key of its kind has it.
        assert secrets.scan([PEM], ["-----BEGIN TEST KEY-----"]) == ()


def test_each_key_comes_back_once_in_the_order_given():
    secrets, h, _ = _service()
    alice = h.user("alice")
    _may(h, alice.id, (TOKEN, PEM), "Scan")
    text = f"{TOKEN_VALUE} {PEM_LINE}"
    with h.as_(alice):
        assert secrets.scan([TOKEN, PEM, TOKEN], [text, text]) == (TOKEN, PEM)


def test_a_key_the_caller_may_not_scan_gets_the_error_of_a_missing_key(caplog):
    secrets, h, _ = _service()
    alice = h.user("alice")
    _may(h, alice.id, (TOKEN,), "Scan")
    # alice reads HIDDEN but may not scan it: reading is not scanning.
    _may(h, alice.id, (HIDDEN,), "Get")
    caplog.set_level(logging.DEBUG)
    errors = []
    with h.as_(alice):
        for key in (HIDDEN, OTHER, "NO_SUCH_KEY"):
            with pytest.raises(ResourceNotFoundError) as caught:
                secrets.scan([TOKEN, key], [f"{TOKEN_VALUE} {HIDDEN_VALUE}"])
            errors.append(caught.value)
    # The same error for a key seen but not scannable, an unseen one and a missing one.
    assert [type(e) for e in errors] == [ResourceNotFoundError] * 3
    assert [str(e) for e in errors] == [
        f"No secret {key} to scan." for key in (HIDDEN, OTHER, "NO_SUCH_KEY")
    ]
    assert [e.__cause__ for e in errors] == [None] * 3
    _no_value_in(*errors, *(e.resource for e in errors), caplog.text)


def test_a_refused_key_fails_the_scan_before_any_value_is_read():
    secrets, h, adapter = _service()
    alice = h.user("alice")
    _may(h, alice.id, (TOKEN,), "Scan")
    read: list[str] = []
    real_get = adapter.get

    def get(key, default=None):
        read.append(key)
        return real_get(key, default)

    adapter.get = get  # type: ignore[method-assign]
    with h.as_(alice), pytest.raises(ResourceNotFoundError):
        secrets.scan([TOKEN, HIDDEN], [TOKEN_VALUE])
    assert read == []


def test_a_user_without_scan_gets_nothing():
    secrets, h, _ = _service()
    bob = h.user("bob")
    with h.as_(bob), pytest.raises(ResourceNotFoundError):
        secrets.scan([TOKEN], [TOKEN_VALUE])


def test_a_first_party_service_scans_for_the_user_it_acts_for():
    secrets, h, _ = _service()
    alice, bob = h.user("alice"), h.user("bob")
    _may(h, alice.id, (TOKEN,), "Scan")
    with h.as_(actor="api", on_behalf_of=alice):
        assert secrets.scan([TOKEN], [TOKEN_VALUE]) == (TOKEN,)
    # The user bounds it: api holds Scan everywhere, bob has none.
    with h.as_(actor="api", on_behalf_of=bob), pytest.raises(ResourceNotFoundError):
        secrets.scan([TOKEN], [TOKEN_VALUE])


@pytest.mark.parametrize("actor", ["api", "engine"])
def test_a_first_party_service_for_no_user_scans_nothing(actor, caplog):
    # api and engine hold Scan everywhere, for the user they act for: for no
    # one, a scan would test guesses on every workspace's secrets.
    secrets, _, _ = _service()
    caplog.set_level(logging.DEBUG)
    with as_service_account(actor), pytest.raises(ResourceNotFoundError) as caught:
        secrets.scan([TOKEN], [TOKEN_VALUE])
    assert str(caught.value) == f"No secret {TOKEN} to scan."
    _no_value_in(caught.value, caplog.text)
    with as_service_account(actor):
        # Nothing to scan is no error.
        assert secrets.scan([], [TOKEN_VALUE]) == ()


def test_many_short_texts_and_no_match_across_two_texts():
    secrets, h, adapter = _service()
    alice = h.user("alice")
    _may(h, alice.id, (TOKEN, "NUL_KEY"), "Scan")
    half = len(TOKEN_VALUE) // 2
    adapter.values["NUL_KEY"] = "abc\0defghijk"
    lines = [f"+ line {n}" for n in range(10_000)]
    with h.as_(alice):
        assert secrets.scan([TOKEN], [*lines, f"+ {TOKEN_VALUE}"]) == (TOKEN,)
        # A value split over two texts is in neither of them.
        assert secrets.scan([TOKEN], [TOKEN_VALUE[:half], TOKEN_VALUE[half:]]) == ()
        # Nor when the value holds the NUL that joins the texts.
        assert secrets.scan(["NUL_KEY"], ["abc", "defghijk"]) == ()
        assert secrets.scan(["NUL_KEY"], ["x abc\0defghijk"]) == ("NUL_KEY",)


def test_the_scan_has_limits():
    secrets, h, _ = _service()
    alice = h.user("alice")
    _may(h, alice.id, (TOKEN,), "Scan")
    with h.as_(alice):
        with pytest.raises(ScanTooLarge):
            secrets.scan([f"K{n}" for n in range(MAX_SCAN_KEYS + 1)], ["x"])
        with pytest.raises(ScanTooLarge):
            secrets.scan(
                [TOKEN],
                [
                    "x" * (MAX_SCAN_CHARACTERS // 2),
                    "x" * (MAX_SCAN_CHARACTERS // 2 + 1),
                ],
            )
        # At the limits, it scans.
        assert secrets.scan([TOKEN], ["x" * MAX_SCAN_CHARACTERS]) == ()


def test_the_scan_refuses_bad_arguments():
    secrets, h, _ = _service()
    alice = h.user("alice")
    _may(h, alice.id, (TOKEN,), "Scan")
    with h.as_(alice):
        with pytest.raises(InvalidSecretKey):
            secrets.scan(["BAD KEY"], ["x"])
        with pytest.raises(TypeError):
            secrets.scan([TOKEN], TOKEN_VALUE)  # one string, not a list of texts
        with pytest.raises(TypeError):
            secrets.scan(TOKEN, ["x"])
        with pytest.raises(TypeError):
            secrets.scan([TOKEN], [b"bytes"])  # type: ignore[list-item]


class _NoRead(MemorySecrets):
    """A route that must not be read (a NATS client of the engine's own endpoint)."""

    def get(self, key, default=None):
        raise AssertionError("scan read the route")


def test_a_view_with_use_in_scans_on_the_engines_own_service():
    owner, h, _ = _service()
    view = Secret([_NoRead()], use_in=owner)
    alice, bob = h.user("alice"), h.user("bob")
    _may(h, alice.id, (TOKEN,), "Scan")
    with h.as_(alice):
        assert view.scan([TOKEN], [TOKEN_VALUE]) == (TOKEN,)
    with h.as_(bob), pytest.raises(ResourceNotFoundError):
        view.scan([TOKEN], [TOKEN_VALUE])


def test_without_iam_the_scan_reads_the_adapters():
    adapter = MemorySecrets()
    adapter.values[TOKEN] = TOKEN_VALUE
    secrets = Secret([adapter])
    assert secrets.scan([TOKEN], [f"x{TOKEN_VALUE}x"]) == (TOKEN,)
    with pytest.raises(ResourceNotFoundError):
        secrets.scan(["NO_SUCH_KEY"], ["x"])


def test_usable_names_the_keys_a_first_party_service_may_hand_on_for_its_user():
    """``usable``: the keys ``use`` would give a value for, without reading one
    out. For a user, those both they and the first-party service may ``Use``
    and that hold a value; for no user, or another actor, none."""
    secrets, h, _adapter = _service()
    alice, bob = h.user("alice"), h.user("bob")
    _may(h, alice.id, (TOKEN, PEM, "MISSING_KEY"), "Use")
    _may(h, bob.id, (TOKEN,), "Scan")  # Scan is not Use

    with h.as_(actor="engine", on_behalf_of=alice):
        usable = secrets.usable([TOKEN, PEM, OTHER, "MISSING_KEY", "bad key"])
    assert usable == (TOKEN, PEM)  # OTHER: not hers to use; MISSING_KEY: no value
    _no_value_in(usable)
    with h.as_(actor="engine", on_behalf_of=bob):
        assert secrets.usable([TOKEN]) == ()
    with h.as_(alice):  # the user alone, not a first-party service for her
        assert secrets.usable([TOKEN]) == ()
    with as_service_account("engine"):  # for no user
        assert secrets.usable([TOKEN]) == ()


class _Events:
    def __init__(self) -> None:
        self.published: list = []

    def emit(self, event) -> None:
        self.published.append(event)


def test_a_scan_is_recorded_by_its_keys_never_a_value_or_a_text():
    adapter = MemorySecrets()
    adapter.values.update({TOKEN: TOKEN_VALUE, OTHER: OTHER_VALUE})
    iam, events = contract_iam(), _Events()
    secrets = wire(Secret([adapter]), iam, events=events)
    h = IAMHarness(iam)
    alice = h.user("alice")
    _may(h, alice.id, (TOKEN, OTHER), "Scan")
    text = f"+ token = '{TOKEN_VALUE}' in a line of a diff"
    with h.as_(alice):
        assert secrets.scan([TOKEN, OTHER], [text]) == (TOKEN,)

    (scanned,) = events.published
    assert type(scanned).__name__ == "SecretScanned"
    assert (scanned.keys, scanned.found) == (f"{TOKEN},{OTHER}", TOKEN)
    _no_value_in(scanned.model_dump_json())
    assert text not in scanned.model_dump_json()
