"""The ``LoginSealer`` contract: each adapter's test subclasses
``GenericLoginSealerTest`` and gives ``sealer`` (a key made at first use) and
``other_key_sealer`` (the same port with another key)."""

from __future__ import annotations

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
    LoginSealerAesGcmAdapter,
    SealingKeyInMemory,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    LoginSealer,
    LoginToken,
    LoginUnreadable,
    Sealed,
)


def fake_token(fill: str = "x") -> LoginToken:
    # Made at run time: no token-like string sits in the source.
    return LoginToken("sk-ant-" + "oat01-" + fill * 40)


BOUND = {"login_id": "l1", "owner": "alice", "kind": CLAUDE_CODE_TOKEN}


class GenericLoginSealerTest:
    @pytest.fixture
    def sealer(self) -> LoginSealer:
        raise NotImplementedError

    @pytest.fixture
    def other_key_sealer(self) -> LoginSealer:
        raise NotImplementedError

    def test_a_round_trip(self, sealer):
        assert sealer.key_id() is None  # no key until the first seal
        sealed, key_id = sealer.seal(fake_token(), **BOUND)
        assert key_id == sealer.key_id() and len(key_id) == 8
        assert sealer.open(sealed, key_id=key_id, **BOUND) == fake_token()

    def test_the_sealed_value_holds_no_token(self, sealer):
        sealed, _ = sealer.seal(fake_token(), **BOUND)
        assert fake_token().reveal() not in f"{sealed.nonce}{sealed.ciphertext}"
        assert fake_token().reveal() not in repr(sealed)
        assert "x" * 40 not in repr(fake_token())

    @pytest.mark.parametrize(
        "other",
        [
            {"login_id": "l2"},
            {"owner": "bob"},
            {"kind": "another_kind"},
        ],
    )
    def test_another_login_owner_or_kind_does_not_open(self, sealer, other):
        sealed, key_id = sealer.seal(fake_token(), **BOUND)
        with pytest.raises(LoginUnreadable):
            sealer.open(sealed, key_id=key_id, **{**BOUND, **other})

    def test_another_key_is_unreadable(self, sealer, other_key_sealer):
        sealed, key_id = sealer.seal(fake_token(), **BOUND)
        other_key_sealer.seal(fake_token("y"), **BOUND)  # makes its own key
        assert other_key_sealer.key_id() != key_id
        with pytest.raises(LoginUnreadable):
            other_key_sealer.open(sealed, key_id=key_id, **BOUND)
        # Even when told the other key's id, the ciphertext does not open.
        with pytest.raises(LoginUnreadable):
            other_key_sealer.open(sealed, key_id=other_key_sealer.key_id(), **BOUND)

    def test_a_new_nonce_for_each_write(self, sealer):
        seals = [sealer.seal(fake_token(), **BOUND)[0] for _ in range(20)]
        assert len({s.nonce for s in seals}) == 20
        assert len({s.ciphertext for s in seals}) == 20

    def test_a_changed_ciphertext_does_not_open(self, sealer):
        sealed, key_id = sealer.seal(fake_token(), **BOUND)
        flipped = sealed.ciphertext[:-2] + (
            "AA" if sealed.ciphertext[-2:] != "AA" else "BB"
        )
        with pytest.raises(LoginUnreadable):
            sealer.open(
                Sealed(nonce=sealed.nonce, ciphertext=flipped), key_id=key_id, **BOUND
            )


class TestLoginSealerInMemoryKey(GenericLoginSealerTest):
    @pytest.fixture
    def sealer(self) -> LoginSealer:
        return LoginSealerAesGcmAdapter(SealingKeyInMemory())

    @pytest.fixture
    def other_key_sealer(self) -> LoginSealer:
        return LoginSealerAesGcmAdapter(SealingKeyInMemory())
