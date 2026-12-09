"""The login sealer with its key in the core secret service: made at first use
behind a claim, never written over, kept by name, sealed to the engine."""

from __future__ import annotations

import base64
import threading

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
    KEY_BYTES,
    KEY_CLAIM_ID,
    KEY_CLAIMS,
    SEALING_KEY_SECRET,
    LoginSealerAesGcmAdapter,
    SealingKeyInMemory,
    SealingKeySecretService,
    decode_key,
    encode_key,
    key_id_of,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.LoginPorts import LoginKeyNotReadyError
from naas_abi_core.services.agent_session.tests.agent_session__login_sealer__generic_test import (
    BOUND,
    GenericLoginSealerTest,
    fake_token,
)
from naas_abi_core.services.agent_session.tests.login_support import captured_logs
from naas_abi_core.services.agent_session.tests.machine_support import as_user
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentPort import CollectionSpec
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.roles import PLATFORM_ADMIN
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness
from naas_abi_core.services.secret.adaptors.secondary.dotenv_secret_secondaryadaptor import (
    DotenvSecretSecondaryAdaptor,
)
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


@pytest.fixture
def claims(tmp_path):
    """The claim store: the Document Service bound to the sessions' namespace."""
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "claims.sqlite"))
    yield DocumentService._for_engine(adapter).for_namespace(NAMESPACE)
    adapter.close()


def secret_sealer(
    claims: DocumentService, adapter: MemorySecrets | None = None
) -> LoginSealerAesGcmAdapter:
    return LoginSealerAesGcmAdapter(
        SealingKeySecretService(Secret([adapter or MemorySecrets()]), claims)
    )


class TestLoginSealerSecretServiceKey(GenericLoginSealerTest):
    @pytest.fixture
    def sealer(self, claims):
        return secret_sealer(claims)

    @pytest.fixture
    def other_key_sealer(self, tmp_path):
        adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "other.sqlite"))
        yield secret_sealer(
            DocumentService._for_engine(adapter).for_namespace(NAMESPACE)
        )
        adapter.close()


def test_the_key_is_made_once_and_kept_by_name(claims):
    adapter = MemorySecrets()
    first = secret_sealer(claims, adapter)
    sealed, key_id = first.seal(fake_token(), **BOUND)
    stored = adapter.values[SEALING_KEY_SECRET]
    assert len(decode_key(stored)) == KEY_BYTES
    assert key_id == key_id_of(decode_key(stored))
    # Another process on the same secret service reads the same key.
    second = secret_sealer(claims, adapter)
    assert second.key_id() == key_id
    assert second.open(sealed, key_id=key_id, **BOUND) == fake_token()
    second.seal(fake_token(), **BOUND)
    assert adapter.values[SEALING_KEY_SECRET] == stored  # never made again


def test_a_stored_key_that_is_not_32_bytes_is_never_replaced(claims):
    adapter = MemorySecrets()
    adapter.values[SEALING_KEY_SECRET] = base64.urlsafe_b64encode(b"short").decode()
    with pytest.raises(ValueError, match="32 bytes"):
        secret_sealer(claims, adapter).seal(fake_token(), **BOUND)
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


class RacingSecrets(MemorySecrets):
    """Its first two reads of the key wait for each other: two processes
    that both find no key. It counts the writes of the key."""

    def __init__(self) -> None:
        super().__init__()
        self.both_read = threading.Barrier(2, timeout=10)
        self.reads = 0
        self.writes = 0
        self._count = threading.Lock()

    def get(self, key, default=None):
        value = super().get(key, default)
        with self._count:
            self.reads += 1
            first_two = self.reads <= 2
        if first_two:
            assert value is None
            self.both_read.wait()
        return value

    def set(self, key, value):
        with self._count:
            self.writes += 1
        super().set(key, value)


def test_two_key_sources_that_find_no_key_keep_one_key(claims):
    """Two engines on one secret service and one document store, both with
    ``create=True`` at once: one claim, one write, the same key for both."""
    secrets = RacingSecrets()
    service = Secret([secrets])
    sources = [SealingKeySecretService(service, claims) for _ in range(2)]
    keys: list[bytes | None] = [None, None]
    failed: list[BaseException] = []

    def make(i: int) -> None:
        try:
            keys[i] = sources[i].current(create=True)
        except BaseException as exc:  # noqa: BLE001 - reported below
            failed.append(exc)

    threads = [threading.Thread(target=make, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert failed == []
    assert keys[0] is not None and keys[0] == keys[1]
    assert secrets.writes == 1
    assert decode_key(secrets.values[SEALING_KEY_SECRET]) == keys[0]


class Ticks:
    """A clock that moves only when a process sleeps."""

    def __init__(self, at: float = 0.0) -> None:
        self.at = at

    def now(self) -> float:
        return self.at

    def sleep(self, seconds: float) -> None:
        self.at += seconds


def _claimed(claims: DocumentService, at: float) -> None:
    claims.ensure_collection(CollectionSpec(name=KEY_CLAIMS, fields=()))
    claims.put(KEY_CLAIMS, KEY_CLAIM_ID, {"by": "another", "at": at}, if_version=0)


def test_a_claim_of_another_process_is_waited_for_and_never_written_over(claims):
    secrets = MemorySecrets()
    _claimed(claims, at=1000.0)
    ticks = Ticks()
    source = SealingKeySecretService(
        Secret([secrets]),
        claims,
        wait_seconds=1.0,
        monotonic=ticks.now,
        sleep=ticks.sleep,
        wall=lambda: 1010.0,
    )
    with pytest.raises(LoginKeyNotReadyError):
        source.current(create=True)
    assert SEALING_KEY_SECRET not in secrets.values
    assert ticks.at >= 1.0  # it waited for the holder's key


def test_the_key_of_the_claims_holder_is_read_when_it_comes(claims):
    secrets = MemorySecrets()
    _claimed(claims, at=1000.0)
    made = base64.urlsafe_b64encode(bytes(range(KEY_BYTES))).decode()
    ticks = Ticks()

    def sleep(seconds: float) -> None:
        ticks.sleep(seconds)
        secrets.values[SEALING_KEY_SECRET] = made  # the holder stores its key

    source = SealingKeySecretService(
        Secret([secrets]), claims, monotonic=ticks.now, sleep=sleep, wall=lambda: 1001.0
    )
    assert source.current(create=True) == bytes(range(KEY_BYTES))
    assert secrets.values[SEALING_KEY_SECRET] == made


def test_a_claim_with_no_key_after_the_lease_is_taken_over(claims):
    secrets = MemorySecrets()
    _claimed(claims, at=1000.0)
    ticks = Ticks()
    source = SealingKeySecretService(
        Secret([secrets]),
        claims,
        wait_seconds=1.0,
        lease_seconds=120.0,
        monotonic=ticks.now,
        sleep=ticks.sleep,
        wall=lambda: 1121.0,
    )
    key = source.current(create=True)
    assert key is not None
    assert decode_key(secrets.values[SEALING_KEY_SECRET]) == key
    assert claims.get(KEY_CLAIMS, KEY_CLAIM_ID).data["by"] != "another"
    assert ticks.at == 0.0  # an old claim is not waited for


def test_the_claim_records_the_key_id_never_the_key(claims):
    secrets = MemorySecrets()
    key = SealingKeySecretService(Secret([secrets]), claims).current(create=True)
    assert key is not None
    data = claims.get(KEY_CLAIMS, KEY_CLAIM_ID).data
    assert data["key_id"] == key_id_of(key)
    assert secrets.values[SEALING_KEY_SECRET] not in str(data)


def test_a_process_that_reads_its_secrets_only_at_start_never_writes(tmp_path, claims):
    """Two processes, each with its own dotenv adapter on one file (it reads
    the file once, when it opens). A makes the key; past the lease, B does
    not see it: the claim says the key is made, so B answers "not ready"
    and never writes; a process that starts later reads A's key."""
    env = tmp_path / ".env"
    env.write_text("")
    wall = [1000.0]
    a = SealingKeySecretService(
        Secret([DotenvSecretSecondaryAdaptor(str(env))]), claims, wall=lambda: wall[0]
    )
    b = SealingKeySecretService(
        Secret([DotenvSecretSecondaryAdaptor(str(env))]),
        claims,
        wall=lambda: wall[0],
        wait_seconds=0.2,
    )
    made = a.current(create=True)
    assert made is not None
    wall[0] += 200  # past the 120 s lease
    with captured_logs() as lines, pytest.raises(LoginKeyNotReadyError):
        b.current(create=True)
    assert any(key_id_of(made) in line for line in lines)
    assert all(encode_key(made) not in line for line in lines)
    later = SealingKeySecretService(
        Secret([DotenvSecretSecondaryAdaptor(str(env))]), claims
    )
    assert later.current(create=True) == made
    assert a.current(create=True) == made


def test_an_old_claim_with_a_key_id_is_never_taken_over(claims):
    secrets = MemorySecrets()
    claims.ensure_collection(CollectionSpec(name=KEY_CLAIMS, fields=()))
    claims.put(
        KEY_CLAIMS,
        KEY_CLAIM_ID,
        {"by": "another", "at": 1000.0, "key_id": "0123abcd"},
        if_version=0,
    )
    ticks = Ticks()
    source = SealingKeySecretService(
        Secret([secrets]),
        claims,
        monotonic=ticks.now,
        sleep=ticks.sleep,
        wall=lambda: 5000.0,
    )
    with pytest.raises(LoginKeyNotReadyError):
        source.current(create=True)
    assert SEALING_KEY_SECRET not in secrets.values
    assert claims.get(KEY_CLAIMS, KEY_CLAIM_ID).data["by"] == "another"


def test_with_no_document_service_a_key_is_read_but_never_made():
    secrets = MemorySecrets()
    source = SealingKeySecretService(Secret([secrets]))
    with pytest.raises(RuntimeError, match="claim"):
        source.current(create=True)
    assert SEALING_KEY_SECRET not in secrets.values
    secrets.values[SEALING_KEY_SECRET] = base64.urlsafe_b64encode(
        bytes(KEY_BYTES)
    ).decode()
    assert source.current(create=True) == bytes(KEY_BYTES)


def test_only_the_engine_reads_the_key(claims):
    """The prefix is sealed to the engine: a person, even the platform
    admin, gets nothing for it; the engine's sealer reads and makes it."""
    iam = contract_iam()
    h = IAMHarness(iam)
    alice, admin = h.user("alice"), h.user("root")
    h.attach(PLATFORM_ADMIN, admin.id)
    secrets = wire(Secret([MemorySecrets()]), iam)
    sealer = LoginSealerAesGcmAdapter(SealingKeySecretService(secrets, claims))
    with as_user(alice):
        sealed, key_id = sealer.seal(fake_token(), **BOUND)  # the engine's own call
    for person in (alice, admin):
        with as_user(person):
            assert secrets.get(SEALING_KEY_SECRET) is None
            assert SEALING_KEY_SECRET not in secrets.list()
    assert sealer.open(sealed, key_id=key_id, **BOUND) == fake_token()
