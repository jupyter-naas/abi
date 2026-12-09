"""The login sealer with its key in the core secret service: made at first use,
kept by name, sealed to the engine."""

from __future__ import annotations

import base64

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
    KEY_BYTES,
    SEALING_KEY_SECRET,
    LoginSealerAesGcmAdapter,
    SealingKeyInMemory,
    SealingKeySecretService,
    decode_key,
    key_id_of,
)
from naas_abi_core.services.agent_session.tests.agent_session__login_sealer__generic_test import (
    BOUND,
    GenericLoginSealerTest,
    fake_token,
)
from naas_abi_core.services.agent_session.tests.machine_support import as_user
from naas_abi_core.services.iam.roles import PLATFORM_ADMIN
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.SecretPorts import ISecretAdapter


class MemorySecrets(ISecretAdapter):
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value

    def remove(self, key):
        self.values.pop(key, None)

    def list(self):
        return dict(self.values)


def secret_sealer(adapter: MemorySecrets | None = None) -> LoginSealerAesGcmAdapter:
    return LoginSealerAesGcmAdapter(
        SealingKeySecretService(Secret([adapter or MemorySecrets()]))
    )


class TestLoginSealerSecretServiceKey(GenericLoginSealerTest):
    @pytest.fixture
    def sealer(self):
        return secret_sealer()

    @pytest.fixture
    def other_key_sealer(self):
        return secret_sealer()


def test_the_key_is_made_once_and_kept_by_name():
    adapter = MemorySecrets()
    first = secret_sealer(adapter)
    sealed, key_id = first.seal(fake_token(), **BOUND)
    stored = adapter.values[SEALING_KEY_SECRET]
    assert len(decode_key(stored)) == KEY_BYTES
    assert key_id == key_id_of(decode_key(stored))
    # Another process on the same secret service reads the same key.
    second = secret_sealer(adapter)
    assert second.key_id() == key_id
    assert second.open(sealed, key_id=key_id, **BOUND) == fake_token()
    second.seal(fake_token(), **BOUND)
    assert adapter.values[SEALING_KEY_SECRET] == stored  # never made again


def test_a_stored_key_that_is_not_32_bytes_is_never_replaced():
    adapter = MemorySecrets()
    adapter.values[SEALING_KEY_SECRET] = base64.urlsafe_b64encode(b"short").decode()
    with pytest.raises(ValueError, match="32 bytes"):
        secret_sealer(adapter).seal(fake_token(), **BOUND)
    assert (
        adapter.values[SEALING_KEY_SECRET]
        == base64.urlsafe_b64encode(b"short").decode()
    )


def test_the_key_lives_under_its_own_prefix():
    with pytest.raises(ValueError):
        SealingKeySecretService(Secret([MemorySecrets()]), name="iam/sealing-key")


def test_an_in_memory_key_is_32_bytes():
    with pytest.raises(ValueError):
        SealingKeyInMemory(b"short")


def test_only_the_engine_reads_the_key():
    """The prefix is sealed to the engine: a person, even the platform
    admin, gets nothing for it; the engine's sealer reads and makes it."""
    iam = contract_iam()
    h = IAMHarness(iam)
    alice, admin = h.user("alice"), h.user("root")
    h.attach(PLATFORM_ADMIN, admin.id)
    secrets = wire(Secret([MemorySecrets()]), iam)
    sealer = LoginSealerAesGcmAdapter(SealingKeySecretService(secrets))
    with as_user(alice):
        sealed, key_id = sealer.seal(fake_token(), **BOUND)  # the engine's own call
    for person in (alice, admin):
        with as_user(person):
            assert secrets.get(SEALING_KEY_SECRET) is None
            assert SEALING_KEY_SECRET not in secrets.list()
    assert sealer.open(sealed, key_id=key_id, **BOUND) == fake_token()
