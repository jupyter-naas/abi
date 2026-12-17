from __future__ import annotations

from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.core import config
from naas_abi.apps.nexus.apps.api.app.services import secrets_crypto


@pytest.fixture
def secret_key(monkeypatch: pytest.MonkeyPatch):
    def use(key: str) -> None:
        monkeypatch.setattr(config, "settings", SimpleNamespace(secrets_encryption_key=key))

    return use


def test_key_is_read_at_call_time_not_at_import(secret_key) -> None:
    secret_key("first-key")
    ciphertext = secrets_crypto.encrypt_secret_value("sk-live")

    secret_key("second-key")

    assert secrets_crypto.try_decrypt_secret_value(ciphertext) is None


def test_reencrypt_moves_a_legacy_ciphertext_to_the_current_key(secret_key) -> None:
    secret_key("change-me-in-production")
    legacy = secrets_crypto.encrypt_secret_value("sk-live")

    secret_key("new-strong-key")
    rotated = secrets_crypto.reencrypt_secret_value(legacy, ["change-me-in-production"])

    assert rotated is not None
    assert secrets_crypto.decrypt_secret_value(rotated) == "sk-live"


def test_reencrypt_leaves_current_ciphertexts_alone(secret_key) -> None:
    secret_key("new-strong-key")
    current = secrets_crypto.encrypt_secret_value("sk-live")

    assert secrets_crypto.reencrypt_secret_value(current, ["change-me-in-production"]) is None


def test_reencrypt_ignores_values_no_old_key_can_open(secret_key) -> None:
    secret_key("some-other-key")
    foreign = secrets_crypto.encrypt_secret_value("sk-live")

    secret_key("new-strong-key")

    assert secrets_crypto.reencrypt_secret_value(foreign, ["change-me-in-production"]) is None


# -- bound to its row (#904, Bn7) ------------------------------------------------


def test_a_bound_value_opens_for_its_row_alone(secret_key) -> None:
    secret_key("new-strong-key")
    sealed = secrets_crypto.encrypt_secret_value("sk-live", bound_to="secret:ws-1:s1")

    assert secrets_crypto.decrypt_secret_value(sealed, bound_to="secret:ws-1:s1") == "sk-live"
    # Copied into another row, or another workspace's, it opens for nobody.
    for other in ("secret:ws-1:s2", "secret:ws-2:s1", None):
        assert secrets_crypto.try_decrypt_secret_value(sealed, bound_to=other) is None
    secret_key("another-key")
    assert secrets_crypto.try_decrypt_secret_value(sealed, bound_to="secret:ws-1:s1") is None


def test_an_unbound_value_is_bound_at_its_next_re_encryption(secret_key) -> None:
    secret_key("new-strong-key")
    unbound = secrets_crypto.encrypt_secret_value("sk-live")

    bound = secrets_crypto.reencrypt_secret_value(unbound, [], bound_to="secret:ws-1:s1")

    assert bound is not None and bound != unbound
    assert secrets_crypto.decrypt_secret_value(bound, bound_to="secret:ws-1:s1") == "sk-live"
    # Bound, it stays as it is.
    assert secrets_crypto.reencrypt_secret_value(bound, [], bound_to="secret:ws-1:s1") is None


def test_a_bound_value_moves_from_an_old_key_still_bound(secret_key) -> None:
    secret_key("the-old-key")
    sealed = secrets_crypto.encrypt_secret_value("sk-live", bound_to="secret:ws-1:s1")

    secret_key("new-strong-key")
    moved = secrets_crypto.reencrypt_secret_value(
        sealed, ["the-old-key"], bound_to="secret:ws-1:s1"
    )

    assert moved is not None
    assert secrets_crypto.decrypt_secret_value(moved, bound_to="secret:ws-1:s1") == "sk-live"
    assert secrets_crypto.try_decrypt_secret_value(moved, bound_to="secret:ws-1:s2") is None
